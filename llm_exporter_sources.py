"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Auswertung der Exporteur-Quellen — PDF-Text ziehen,
              Nachhaltigkeitsberichte und Nachrichtenmeldungen auslesen.
              Aus llm_exporter_research.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# llm_exporter_research.py lag bei 513 Zeilen. Der Schnitt trennt die
# Orchestrierung (Suche -> Domain -> Profil -> Berichte -> News) von der
# Auswertung der einzelnen Quellenarten.

import asyncio
import logging
import re


import litellm

from domain_search import _brave_search, _exa_search
from helpers import is_http_url, log_error, normalize_country
from text_utils import _parse_json_lenient
from llm_config import _build_llm_config, _get_active_model
from provider_routing import litellm_argumente
from net_utils import MAX_PDF_BYTES, fetch_limited_async
from trade_models import (
    DESTINATION_ALL, MAX_PLAUSIBLE_FLOW_KG, TradeFlowRecord, normalisiere_ziel,
)
from verarbeitungsergebnis import Verarbeitungsergebnis
from llm_exporter_models import (
    ReportFinding,
    NEWS_EXTRACTION_INSTRUCTION,
    NEWS_SEARCH_QUERIES,
    NewsItemList,
    REPORT_EXTRACTION_INSTRUCTION,
)

logger = logging.getLogger(__name__)

LLM_CALL_TIMEOUT = 180  # Sekunden pro LLM-Call

PDF_TEXT_CAP = 40000  # Zeichen PDF-Text fuer den Report-Call

# AENDERUNG [30.08.2026]: Perioden-Konvention strikt pruefen ('YYYY' oder
# 'YYYY-MM', siehe trade_models.TradeFlowRecord.period). Vorher genuegte
# period[:4].isdigit() — ein LLM-'2023/05' landete als period='2023/05',
# period_type='month' in der DB und brach den Perioden-Filter in
# routes_trade._period_bounds.
_PERIOD_RE = re.compile(r"\d{4}(-(0[1-9]|1[0-2]))?")


def _search_all(queries: list[str], group: str) -> list[dict]:
    """Fuehrt Brave- und Exa-Suchen aus; fehlende Keys werden uebersprungen.

    Mindestens eine Such-API muss konfiguriert sein, sonst RuntimeError
    (Fail-Fast — ohne Suche ist keine Recherche moeglich).
    """
    results: list[dict] = []
    search_errors: list[str] = []
    for query_tpl in queries:
        query = query_tpl.format(group=group)
        for search_fn, name in ((_brave_search, "brave"), (_exa_search, "exa")):
            try:
                results.extend(search_fn(query))
            except Exception as exc:
                # HTTPException bei fehlendem Key oder API-Fehler
                search_errors.append(f"{name}: {exc}")
    if not results and search_errors:
        raise RuntimeError(
            f"Keine Such-API verfuegbar/erfolgreich: {search_errors[:2]}"
        )
    # AENDERUNG [25.08.2026]: F-36 des Fix-Plans — Suchfehler immer melden.
    # Root Cause: search_errors wurde nur ausgewertet, wenn GAR KEIN Ergebnis
    # zurueckkam. Lieferte etwa Exa Treffer, waehrend Brave mit HTTP 429
    # abwies, blieb der Fehler vollstaendig unsichtbar — die Recherche lief
    # mit halber Datenbasis weiter, ohne dass es im Runs-Tab auffiel.
    if search_errors:
        logger.warning(
            "[Exporter-Recherche] %d Suchfehler fuer '%s': %s",
            len(search_errors), group, search_errors[:3],
        )
        log_error(
            "llm_exporter_research", "search_error",
            f"{len(search_errors)} Suchfehler fuer {group}: {search_errors[:3]}",
        )
    return results


async def _llm_json_call(instruction: str, content: str, url: str) -> dict | list | None:
    """Ein LLM-Call mit JSON-Antwort (litellm, aktives Modell)."""
    # AENDERUNG [26.08.2026]: Anbieter aufloesen statt das Praefix aus der
    # crawl4ai-Konfiguration zu recyceln — dort fehlt die Basis-URL.
    try:
        # Die Aufloesung steht INNERHALB des try: fehlt der Schluessel, wirft
        # der Resolver bewusst (Fail-Fast) — mitten in einem langen Lauf soll
        # daraus aber ein behandelter Fehlschlag werden, kein Abbruch.
        aufrufargumente = litellm_argumente(_get_active_model())
        response = await asyncio.wait_for(
            litellm.acompletion(
                messages=[
                    {"role": "user", "content": instruction + "\n\n---\n\n" + content}
                ],
                **aufrufargumente,
                temperature=0.1,
                max_tokens=8000,
                response_format={"type": "json_object"},
            ),
            timeout=LLM_CALL_TIMEOUT,
        )
        raw = response.choices[0].message.content
        return _parse_json_lenient(raw, url)
    except asyncio.TimeoutError:
        logger.warning(f"[Exporter-Recherche] LLM-Timeout fuer {url}")
        log_error("llm_exporter_research", "llm_timeout",
                  f"Timeout nach {LLM_CALL_TIMEOUT}s", url)
        return None
    except Exception as exc:
        logger.error(f"[Exporter-Recherche] LLM-Call fehlgeschlagen fuer {url}: {exc}")
        log_error("llm_exporter_research", "llm_error", str(exc), url)
        return None



async def _extract_pdf_text(url: str) -> str:
    """Laedt ein PDF und extrahiert Text+Tabellen via pdfplumber."""
    import io

    import pdfplumber

    # AENDERUNG [25.08.2026]: F-05 des Fix-Plans — abgesicherter Abruf.
    # Root Cause: url stammt aus Suchergebnissen und aus links["external"] der
    # gecrawlten Firmenseite, war also extern steuerbar; resp.content lud
    # ausserdem unbegrenzt in den Speicher.
    pdf_bytes = await fetch_limited_async(url, MAX_PDF_BYTES, timeout=60.0)
    text_parts: list[str] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages[:25]:
            text_parts.append(page.extract_text() or "")
            for table in page.extract_tables():
                for row in table:
                    text_parts.append(" | ".join(str(c or "") for c in row))
    return "\n".join(text_parts)


async def _research_reports(group: str, report_urls: list[str]) -> list[dict]:
    """Wertet Berichts-PDFs aus und liefert exporter_report-Dicts."""
    reports: list[dict] = []
    model_id = _build_llm_config().provider
    for url in report_urls:
        try:
            text = await _extract_pdf_text(url)
            if not text.strip():
                reports.append({"url": url, "parse_status": "failed",
                                "report_type": "other"})
                continue
            parsed = await _llm_json_call(
                REPORT_EXTRACTION_INSTRUCTION, text[:PDF_TEXT_CAP], url
            )
            if not isinstance(parsed, dict):
                reports.append({"url": url, "parse_status": "failed",
                                "report_type": "other"})
                continue
            finding = ReportFinding.model_validate(parsed)
            valid_types = ("sustainability_report", "annual_report", "news",
                           "press_release", "other")
            reports.append({
                "url": url,
                "report_type": finding.report_type
                if finding.report_type in valid_types else "other",
                "title": finding.title,
                "published_date": finding.published_date,
                "summary": finding.summary,
                "findings": {
                    "sourcing_countries": finding.sourcing_countries,
                    "volume_statements": finding.volume_statements,
                    "farmer_programs": finding.farmer_programs,
                },
                "parse_status": "parsed",
                "model": model_id,
            })
        except Exception as exc:
            logger.warning(f"[Exporter-Recherche] Report fehlgeschlagen {url}: {exc}")
            log_error("llm_exporter_research", "report_error", str(exc), url)
            reports.append({"url": url, "parse_status": "failed",
                            "report_type": "other"})
    return reports


async def _research_news(
    group: str,
) -> tuple[list[dict], list[TradeFlowRecord], dict[str, int]]:
    """News-Suche: Snippets -> NewsItems; konkrete Volumen -> LLM-Flows.

    Returns:
        (reports, flows, verworfen) — verworfen zaehlt je Grund die
        Flow-Kandidaten, die die Plausibilitaetspruefung nicht bestanden.
    """
    try:
        # AENDERUNG [30.08.2026]: _search_all laeuft synchron (httpx-Sync in
        # _brave_search/_exa_search) und blockierte den Event-Loop — das
        # 600-s-Timeout in research_all_exporters konnte waehrend der
        # Suchphase nie feuern. to_thread macht die Suche abbruchfaehig.
        results = await asyncio.to_thread(_search_all, NEWS_SEARCH_QUERIES, group)
    except RuntimeError as exc:
        logger.warning(f"[Exporter-Recherche] News-Suche uebersprungen: {exc}")
        return [], [], {}
    if not results:
        return [], [], {}

    snippets = "\n".join(
        f"- TITLE: {r.get('title','')}\n  URL: {r.get('url','')}\n  "
        f"SNIPPET: {r.get('snippet','')}"
        for r in results[:30]
    )
    parsed = await _llm_json_call(
        NEWS_EXTRACTION_INSTRUCTION,
        f"Company: {group}\n\nSearch results:\n{snippets}",
        f"news-search:{group}",
    )
    if not isinstance(parsed, dict):
        return [], [], {}
    try:
        item_list = NewsItemList.model_validate(parsed)
    except Exception:
        return [], [], {}

    model_id = _build_llm_config().provider
    reports = [
        {
            "url": item.url,
            "report_type": "news",
            "title": item.title,
            "published_date": item.published_date,
            "summary": item.summary,
            "parse_status": "parsed",
            "model": model_id,
        }
        for item in item_list.items
        if item.url
    ]
    # News mit konkretem Volumen + Ursprung werden zu LLM-Flows.
    # AENDERUNG [30.08.2026]: Plausibilitaet VOR der Aufnahme pruefen statt
    # nur die Anzeige zu heilen. Realfall: 3 Mrd. kg aus einer News-Meldung
    # (siehe trade_models.MAX_PLAUSIBLE_FLOW_KG). Jedes Verwerfen traegt
    # einen Grund; Items ohne Volumen/Ursprung sind KEIN Verwerfen — das
    # ist der Normalfall einer News ohne Flow-Daten.
    flows: list[TradeFlowRecord] = []
    ergebnis = Verarbeitungsergebnis()
    # AENDERUNG [19.09.2026]: BH-38 — mehrere Meldungen zum selben Strom
    # (gleicher UPSERT-Schluessel) ueberschrieben sich in der DB, gezaehlt
    # wurden aber alle. Die erste Meldung gilt, weitere werden begruendet
    # verworfen.
    gesehen: set[tuple] = set()
    for item in item_list.items:
        if not (item.volume_kg and item.origin_country):
            continue
        if item.volume_kg <= 0 or item.volume_kg > MAX_PLAUSIBLE_FLOW_KG:
            ergebnis.verwirf("volume_unplausibel")
            logger.warning(
                "[Exporter-Recherche] %s: News-Flow verworfen, Volumen "
                "unplausibel (%.0f kg): %s", group, item.volume_kg,
                (item.title or "")[:80],
            )
            continue
        period = item.period or (item.published_date or "")[:4]
        kandidat = period[:7] if len(period) >= 7 else period[:4]
        if not _PERIOD_RE.fullmatch(kandidat):
            ergebnis.verwirf("period_format")
            continue
        flow = (
            TradeFlowRecord(
                exporter_name_source=group,
                source="llm",
                origin_country=normalize_country(item.origin_country),
                # AENDERUNG [19.09.2026]: BH-38 — Platzhalter ("Unknown
                # Country") erkennen. Ohne Ziel meldet eine Nachricht den
                # Gesamtexport, deshalb hier weiter 'ALL'.
                destination_country=normalisiere_ziel(
                    item.destination_country, DESTINATION_ALL),
                period=kandidat,
                period_type="month" if len(kandidat) == 7 else "year",
                # AENDERUNG 10.06.2026: Art nur bei expliziter Nennung im Artikel
                species=item.species if item.species in ("Arabica", "Robusta") else "",
                volume_kg=item.volume_kg,
                # AENDERUNG [30.08.2026]: F-04 auch hier — source_url wird im
                # Drilldown als Link gerendert; exporter_report filtert
                # laengst, dieser Pfad tat es nicht.
                source_url=item.url if is_http_url(item.url) else None,
                source_detail=f"LLM-News: {(item.title or '')[:120]}",
            )
        )
        schluessel = (flow.origin_country, flow.origin_region,
                      flow.destination_country, flow.period, flow.species)
        if schluessel in gesehen:
            ergebnis.verwirf("doppelte_meldung")
            continue
        gesehen.add(schluessel)
        flows.append(flow)
        ergebnis.zaehle()
    return reports, flows, dict(ergebnis.verworfen)


