"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: ICO-Konnektor fuer das Trade-Data-Enrichment. Die ICO publiziert
              Indikatorpreise (Composite + 4 Gruppen, US-Cents/lb) als Tabelle
              im monatlichen Coffee Market Report (CMR, PDF). Jeder CMR
              enthaelt 12 Monatsmittel; fuer 5 Jahre Historie werden die
              Dezember-Reports der Vorjahre plus der neueste Report geparst.
              URL-Muster (verifiziert 10.06.2026, stabil seit cy2020-21):
              http://www.ico.org/documents/cy{KJ}/cmr-{MM}{YY}-e.pdf
              Kaffeejahr KJ laeuft Okt-Sep (z.B. cy2025-26).
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 1

import io
import logging
import re
from datetime import date

import httpx
import pdfplumber

from helpers import log_error
# AENDERUNG [30.08.2026]: F-05 vollstaendig — fetch_limited statt Volllast.
# Root Cause: client.get lud den kompletten Body in den Speicher, und die
# Groessenpruefung lief erst DANACH (sogar vor dem 404-Check). fetch_limited
# streamt, bricht beim Ueberschreiten der Grenze ab und prueft das Ziel
# (SSRF, auch bei Redirects).
from net_utils import MAX_PDF_BYTES, fetch_limited
from trade_models import ConnectorResult, IcoPriceRecord

logger = logging.getLogger(__name__)

# URL-Template; {cy} = Kaffeejahr "2025-26", {mm}{yy} = Berichtsmonat "1225"
# AENDERUNG [25.08.2026]: F-37 des Fix-Plans — https statt http.
# Root Cause: Die Monatsberichte wurden unverschluesselt geladen und
# anschliessend ungeprueft an pdfplumber uebergeben. Wer im Netzwerkpfad
# sitzt (offenes WLAN, kompromittierter Router), konnte den Inhalt
# austauschen und damit sowohl gefaelschte Preisdaten in
# ico_indicator_price einschleusen als auch eine praeparierte PDF an den
# Parser liefern. follow_redirects war zwar gesetzt, der ERSTE Request
# blieb aber ungeschuetzt.
ICO_CMR_URL_TEMPLATE = "https://www.ico.org/documents/cy{cy}/cmr-{mm}{yy}-e.pdf"

REQUEST_TIMEOUT = 30.0

_MONTHS = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}

# Zeile der Monatsmittel-Tabelle: "Jan-25 310.12 351.93 354.47 339.18 245.29 ..."
# Spalten 1-5 = Composite, Colombian Milds, Other Milds, Brazilian Naturals,
# Robustas (Spalten 6-7 = Futures NY/London, werden ignoriert).
# Volatilitaets-Zeilen (Prozentwerte) matchen nicht, da '%' kein \s ist.
_PRICE_ROW_RE = re.compile(
    r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)-(\d{2})\s+"
    r"([\d,]+\.?\d*)\s+([\d,]+\.?\d*)\s+([\d,]+\.?\d*)\s+"
    r"([\d,]+\.?\d*)\s+([\d,]+\.?\d*)"
)

_INDICATOR_ORDER = (
    "composite",
    "colombian_milds",
    "other_milds",
    "brazilian_naturals",
    "robustas",
)


def _coffee_year(year: int, month: int) -> str:
    """Kaffeejahr (Okt-Sep) fuer einen Kalendermonat, z.B. (2025,12)->'2025-26'."""
    if month >= 10:
        start = year
    else:
        start = year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def _cmr_url(year: int, month: int) -> str:
    """CMR-Download-URL fuer einen Berichtsmonat."""
    return ICO_CMR_URL_TEMPLATE.format(
        cy=_coffee_year(year, month), mm=f"{month:02d}", yy=str(year)[-2:]
    )


def _parse_cmr_text(text: str, source_url: str) -> list[IcoPriceRecord]:
    """Parst die Indikatorpreis-Tabelle (Table 1) aus dem Seitentext.

    Nur der Abschnitt zwischen 'Table 1:' und 'Table 2:' wird ausgewertet,
    damit die Preisdifferential-Tabelle (gleiches Zeilenformat) nicht
    faelschlich mitgelesen wird.
    """
    records: list[IcoPriceRecord] = []
    if "Table 1:" not in text:
        return records
    section = text.split("Table 1:", 1)[1]
    if "Table 2:" in section:
        section = section.split("Table 2:", 1)[0]
    for line in section.splitlines():
        m = _PRICE_ROW_RE.match(line.strip())
        if not m:
            continue
        month_num = _MONTHS[m.group(1)]
        year_full = 2000 + int(m.group(2))
        period = f"{year_full}-{month_num:02d}"
        values = [float(m.group(i).replace(",", "")) for i in range(3, 8)]
        # AENDERUNG [25.08.2026]: F-52/V-02 — strict=True dokumentiert die
        # Invariante: der Regex liefert genau 5 Gruppen (range(3,8)) und
        # _INDICATOR_ORDER hat 5 Eintraege. Weicht das je ab, soll es
        # auffallen statt still zu kuerzen.
        for indicator, value in zip(_INDICATOR_ORDER, values, strict=True):
            records.append(
                IcoPriceRecord(
                    indicator=indicator,
                    period=period,
                    price_us_cents_lb=value,
                    source_url=source_url,
                )
            )
    return records


def _parse_cmr_pdf(pdf_bytes: bytes, source_url: str) -> list[IcoPriceRecord]:
    """Extrahiert Seitentexte aus dem CMR-PDF und parst die Preistabelle."""
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            if "Table 1:" not in text:
                continue
            return _parse_cmr_text(text, source_url)
    return []


# Schrittweite beim Rueckwaertslauf: jeder Report enthaelt 12 Monatsmittel,
# 11 Monate Schritt ergibt 1 Monat Ueberlappung (Lueckenschutz)
BACKWARD_STEP_MONTHS = 11
MAX_BACKWARD_STEPS = 4  # Sicherheitslimit fuer den Rueckwaertslauf


def _months_back(year: int, month: int, steps: int) -> tuple[int, int]:
    """Geht N Monate zurueck."""
    idx = year * 12 + (month - 1) - steps
    return idx // 12, idx % 12 + 1


def fetch_flows(
    years: list[int],
    exporter_rows: list[dict] | None = None,
    progress_cb=None,
    cancel_check=None,
) -> ConnectorResult:
    """Holt ICO-Indikatorpreise fuer die angefragten Jahre.

    Zwei kombinierte Strategien (Ueberlappungen loest der UPSERT):
    1. Dezember-Report je vergangenem Jahr — deckt das jeweilige
       Kalenderjahr ab. Einzelne Jahrgaenge (verifiziert: Dez 2024) sind
       reine Grafik-Reports ohne Texttabelle und schlagen mit klarer
       Fehlermeldung fehl.
    2. Neuesten verfuegbaren Report finden und in 11-Monats-Schritten
       rueckwaerts laden — fuellt Luecken (z.B. 2024), da jeder Report
       die 12 zurueckliegenden Monatsmittel enthaelt.

    Args:
        years: Jahre, deren Monatsmittel geladen werden sollen
        exporter_rows: ungenutzt (Konnektor-Vertrag)

    Returns:
        ConnectorResult mit ico_prices.
    """
    result = ConnectorResult()
    today = date.today()
    min_year = min(years)

    def _load_report(year: int, month: int) -> bool:
        """Laedt und parst einen CMR; True bei Erfolg."""
        url = _cmr_url(year, month)
        try:
            # AENDERUNG [30.08.2026]: fetch_limited streamt mit harter
            # Groessengrenze; vorher lag der komplette Body im Speicher,
            # BEVOR Groesse und Status geprueft wurden.
            try:
                pdf_bytes = fetch_limited(url, MAX_PDF_BYTES,
                                          timeout=REQUEST_TIMEOUT)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    # Report (noch) nicht publiziert — kein Fehler.
                    # fetch_limited wirft via raise_for_status; dieser
                    # Sonderweg MUSS erhalten bleiben, sonst fuellt jeder
                    # fehlende Monatsreport die errors-Liste.
                    logger.info(f"[ICO] CMR nicht gefunden (404): {url}")
                    return False
                raise
            records = _parse_cmr_pdf(pdf_bytes, url)
            if not records:
                msg = (
                    f"ICO-CMR ohne parsebare Preistabelle "
                    f"(Grafik-Format): {url}"
                )
                logger.warning(f"[ICO] {msg}")
                log_error("trade_ico", "parse", msg, url)
                result.errors.append(msg)
                return False
            result.ico_prices.extend(records)
            result.source_urls.append(url)
            return True
        except Exception as exc:
            msg = f"ICO-CMR {year}-{month:02d}: {exc}"
            logger.error(f"[ICO] {msg}")
            log_error("trade_ico", "exception", msg, url)
            result.errors.append(msg)
            return False

    december_reports = [(y, 12) for y in sorted(years) if y < today.year]
    total_steps = len(december_reports) + 1 + MAX_BACKWARD_STEPS

    def _report_progress(step: int):
        if progress_cb:
            progress_cb(
                {
                    "source": "ico",
                    "step": f"{step}/{total_steps} Reports",
                    "records_fetched": len(result.ico_prices),
                }
            )

    # AENDERUNG [30.08.2026]: kein Shared-Client mehr — fetch_limited bringt
    # seinen eigenen (Redirect-geprueften) Client mit.
    # 1. Dezember-Reports der vergangenen Jahre
    step = 0
    for year, month in december_reports:
        if cancel_check and cancel_check():
            result.errors.append("Abgebrochen durch Benutzer")
            break
        step += 1
        _load_report(year, month)
        _report_progress(step)

    # 2. Neuesten verfuegbaren Report finden (max 4 Monate zurueck)
    latest: tuple[int, int] | None = None
    y, m = today.year, today.month
    if not (cancel_check and cancel_check()):
        for _ in range(4):
            y, m = _months_back(y, m, 1)
            if _load_report(y, m):
                latest = (y, m)
                break
        step += 1
        _report_progress(step)

    # 3. Rueckwaertslauf zum Fuellen juengerer Luecken
    if latest:
        y, m = latest
        for _ in range(MAX_BACKWARD_STEPS):
            if cancel_check and cancel_check():
                result.errors.append("Abgebrochen durch Benutzer")
                break
            y, m = _months_back(y, m, BACKWARD_STEP_MONTHS)
            if y < min_year:
                break
            # Dezember-Reports wurden in Schritt 1 bereits geladen
            if (y, m) in december_reports:
                continue
            step += 1
            _load_report(y, m)
            _report_progress(step)

    # Nur Monate der angefragten Jahre behalten (CMR enthaelt auch Randmonate);
    # Duplikate (12-Monats-Fenster ueberlappen) eliminiert der UPSERT.
    year_set = {str(y) for y in years}
    result.ico_prices = [
        r for r in result.ico_prices if r.period.split("-")[0] in year_set
    ]
    return result
