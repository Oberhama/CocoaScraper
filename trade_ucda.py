"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: UCDA-Konnektor (Uganda Coffee Development Authority) fuer das
              Trade-Data-Enrichment. Die UCDA publiziert oeffentlich monatliche
              Coffee-Reports (PDF) mit "Annex 4: List of Foreign Coffee Buyers"
              — den globalen Tradern (Sucafina, Olam, Louis Dreyfus, Bernhard
              Rothfos=NKG, Ecom, Volcafe ...) mit Mengen je Robusta/Arabica.
              Liefert exporter-attribuierte Flows (source='ucda') mit
              Art-Aufteilung; origin=Uganda, destination='ALL' (kein
              Zielsplit), period='YYYY-MM'. Kein USD-Wert in der Quelle
              (nur Mengen in 60-kg-Bags).
              Report-Seite (verifiziert 10.06.2026):
              ugandacoffee.go.ug/resource-center/reports/monthly-reports
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment, 5. Quelle (UCDA)

import io
import logging
import re
from urllib.parse import unquote

import pdfplumber

from constants import SACK_KG
from helpers import log_error
# AENDERUNG [30.08.2026]: F-05 — abgesicherte Abrufe mit Groessengrenze
# (httpx wird nicht mehr direkt gebraucht).
from net_utils import MAX_HTML_BYTES, MAX_PDF_BYTES, fetch_limited
from trade_models import DESTINATION_ALL, ConnectorResult, TradeFlowRecord

logger = logging.getLogger(__name__)

UCDA_BASE = "https://ugandacoffee.go.ug"
UCDA_REPORTS_PAGE = UCDA_BASE + "/resource-center/reports/monthly-reports"

# Datierte Report-Assets (neuere Reports); aeltere liegen unter opaken
# file-download-IDs ohne Monat im Pfad und werden daher ignoriert.
_PDF_LINK_RE = re.compile(r'/sites/default/files/[^"\']+\.pdf')

# Ein 60-kg-Bag (UCDA-Mengeneinheit) -> Kilogramm
# AENDERUNG [25.08.2026]: F-51 — Alias auf die SSOT in constants.py
BAG_KG = SACK_KG

REQUEST_TIMEOUT = 60.0
DOWNLOAD_TIMEOUT = 180.0

_MONTHS = {
    "january": "01", "february": "02", "march": "03", "april": "04",
    "may": "05", "june": "06", "july": "07", "august": "08",
    "september": "09", "october": "10", "november": "11", "december": "12",
}
_MONTH_RE = re.compile(
    r"(january|february|march|april|may|june|july|august|september|"
    r"october|november|december)\s+(\d{4})",
    re.IGNORECASE,
)


def _period_from_filename(url: str) -> str | None:
    """Extrahiert 'YYYY-MM' aus dem Report-Dateinamen (Monatsname + Jahr).

    Der Dateiname traegt den Berichtsmonat (z.B. '09-June 2025 Report...'),
    NICHT der Ordner (Veroeffentlichungsmonat).
    """
    filename = unquote(url.rsplit("/", 1)[-1])
    m = _MONTH_RE.search(filename)
    if not m:
        return None
    month = _MONTHS.get(m.group(1).lower())
    return f"{m.group(2)}-{month}" if month else None


def _discover_reports() -> list[tuple[str, str]]:
    """Liefert (URL, 'YYYY-MM')-Paare der datierten Monatsreports.

    Pro Monat wird nur der erste Treffer behalten (Dedup gegen
    Mehrfach-Uploads desselben Berichts).
    """
    # AENDERUNG [30.08.2026]: F-05 — auch die Report-Seite mit Groessengrenze
    # laden; vorher gab es hier GAR KEINE Pruefung.
    html = fetch_limited(
        UCDA_REPORTS_PAGE, MAX_HTML_BYTES, timeout=REQUEST_TIMEOUT
    ).decode(errors="replace")
    seen: dict[str, str] = {}
    for path in _PDF_LINK_RE.findall(html):
        period = _period_from_filename(path)
        if period and period not in seen:
            seen[period] = UCDA_BASE + path
    return [(url, period) for period, url in seen.items()]


def _parse_bags(value: str | None) -> float | None:
    """Bag-Menge '93,127' -> float; leere/unlesbare Zelle -> None."""
    if not value or not value.strip():
        return None
    try:
        return float(value.strip().replace(",", ""))
    except ValueError:
        return None


def _parse_buyer_row(row: list, period: str, source_url: str) -> list[TradeFlowRecord]:
    """Parst eine Annex-4-Zeile in bis zu zwei Records (Robusta/Arabica).

    Erwartete Spaltenstruktur (extract_tables, leere Zellen bleiben ''):
    [position, buyer_name, prev_position, Robusta, Arabica, Total,
     Individual%, Cumulative%]
    """
    if len(row) < 8:
        return []
    position = (row[0] or "").strip()
    name = (row[1] or "").strip()
    total = _parse_bags(row[5])
    # Datenzeile nur, wenn Position numerisch, Name vorhanden und Total lesbar
    if not position.isdigit() or not name or total is None:
        return []

    records: list[TradeFlowRecord] = []
    for species, cell in (("Robusta", row[3]), ("Arabica", row[4])):
        bags = _parse_bags(cell)
        if not bags:  # leere Zelle oder 0 -> kein Record fuer diese Art
            continue
        records.append(
            TradeFlowRecord(
                exporter_name_source=name,
                source="ucda",
                origin_country="Uganda",
                origin_region="",
                destination_country=DESTINATION_ALL,
                period=period,
                period_type="month",
                species=species,
                volume_kg=round(bags * BAG_KG, 2),
                value_usd=None,
                source_url=source_url,
                source_detail="UCDA Monthly Report — Annex 4 (Foreign Buyers)",
            )
        )
    return records


def _parse_annex4(pdf_bytes: bytes, period: str, source_url: str) -> list[TradeFlowRecord]:
    """Parst die Annex-4-Tabelle (Foreign Buyers) eines Monatsreports.

    Annex 4 wird ueber den Seitenkopf 'Annex 4' erkannt und kann sich ueber
    Folgeseiten erstrecken (bis ein anderer 'Annex N'-Kopf erscheint).
    """
    records: list[TradeFlowRecord] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        start = None
        for idx, page in enumerate(pdf.pages):
            text_ns = (page.extract_text() or "").lower().replace(" ", "")
            if "annex4" in text_ns:
                start = idx
                break
        if start is None:
            return []

        for idx in range(start, len(pdf.pages)):
            page = pdf.pages[idx]
            text_ns = (page.extract_text() or "").lower().replace(" ", "")
            # Stoppen, sobald ein spaeterer Annex beginnt (Annex 5..9)
            if idx > start and re.search(r"annex[5-9]", text_ns):
                break
            for table in page.extract_tables():
                for row in table:
                    records.extend(_parse_buyer_row(row, period, source_url))
    return records


def fetch_flows(
    years: list[int],
    exporter_rows: list[dict] | None = None,
    progress_cb=None,
    cancel_check=None,
) -> ConnectorResult:
    """Laedt die UCDA-Monatsreports und liefert Foreign-Buyer-Flows.

    Args:
        years: angefragte Jahre — Reports anderer Jahre werden uebersprungen
        exporter_rows: ungenutzt (Matching uebernimmt trade_pipeline zentral)

    Returns:
        ConnectorResult mit flows (source='ucda', Art je Robusta/Arabica).
    """
    result = ConnectorResult()
    year_set = {str(y) for y in years}

    # AENDERUNG [30.08.2026]: F-05 — fetch_limited statt Shared-Client.
    # Root Cause: Die Report-PDFs (fremdgesteuerte URLs von der UCDA-Seite)
    # gingen ohne jede Groessenpruefung an pdfplumber. fetch_limited streamt
    # mit harter Grenze und prueft das Ziel (SSRF, auch bei Redirects).
    try:
        reports = _discover_reports()
    except Exception as exc:
        msg = f"UCDA-Report-Liste nicht ladbar: {exc}"
        logger.error(f"[UCDA] {msg}")
        log_error("trade_ucda", "exception", msg, UCDA_REPORTS_PAGE)
        result.errors.append(msg)
        return result

    reports = [(u, p) for u, p in reports if p.split("-")[0] in year_set]
    reports.sort(key=lambda x: x[1], reverse=True)
    if not reports:
        result.errors.append("UCDA: keine Reports in den angefragten Jahren")
        return result

    for idx, (url, period) in enumerate(reports):
        if cancel_check and cancel_check():
            result.errors.append("Abgebrochen durch Benutzer")
            break
        try:
            pdf_bytes = fetch_limited(url, MAX_PDF_BYTES,
                                      timeout=DOWNLOAD_TIMEOUT)
            records = _parse_annex4(pdf_bytes, period, url)
            if not records:
                msg = f"UCDA-Report ohne parsebare Annex-4-Tabelle: {period}"
                logger.warning(f"[UCDA] {msg} ({url})")
                log_error("trade_ucda", "parse", msg, url)
                result.errors.append(msg)
                continue
            result.flows.extend(records)
            result.source_urls.append(url)
            logger.info(f"[UCDA] {period}: {len(records)} Buyer-Flows")
        except Exception as exc:
            msg = f"UCDA {period}: {exc}"
            logger.error(f"[UCDA] {msg}")
            log_error("trade_ucda", "exception", msg, url)
            result.errors.append(msg)
        if progress_cb:
            progress_cb(
                {
                    "source": "ucda",
                    "step": f"{idx + 1}/{len(reports)}: {period}",
                    "records_fetched": len(result.flows),
                }
            )

    return result
