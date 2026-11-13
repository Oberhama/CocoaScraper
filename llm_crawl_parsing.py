"""
Author: rahn
Datum: 27.08.2026
Version: 1.0
Beschreibung: Wertet ein fertiges Crawl4AI-Ergebnis aus — Fehlererkennung,
              JSON-Reparatur, Umwandlung in Lot-Dicts, Linkbewertung.
"""
# AENDERUNG [27.08.2026]: Aus llm_crawl.py ausgelagert (500-Zeilen-Regel).
# Die Datei lief mit dem Direkt-Rueckfall darueber. _parse_crawl_result ist in
# sich geschlossen: es sieht nur ein fertiges Ergebnis und kennt weder Crawler
# noch Modellwechsel.

import json
import logging

from llm_config import VISION_ENABLED
from helpers import log_error, _extract_year_from_url
from verarbeitungsergebnis import Verarbeitungsergebnis
from llm_crawl_errors import ist_fehlerblock

logger = logging.getLogger(__name__)


# AENDERUNG [25.08.2026]: F-13 des Fix-Plans — Parsing als eigene Funktion.
# Root Cause: Der Ausnahme-Pfad crawlte die Seite mit dem Fallback-Modell,
# pruefte das Ergebnis auf Erfolg und rief _crawl_single_page dann ERNEUT mit
# derselben URL auf, nur um das Ergebnis zu parsen. Die Seite wurde also
# zweimal geladen und zweimal durch das LLM geschickt. Der Kommentar an der
# Stelle behauptete "Recursion-free: just parse the result here" — genau das
# tat der Code nicht. Bei haeufigen Rate-Limits verdoppelte das die Kosten.
# Jetzt nutzen Haupt- und Ausnahmepfad dieselbe Parsing-Funktion.
async def _parse_crawl_result(
    result,
    url: str,
    entity_name: str,
    lot_cls,
    list_cls,
    lot_converter,
    link_score: int = 0,
    seitenergebnis: Verarbeitungsergebnis | None = None,
    vision_lot_mapper=None,
) -> tuple[list[dict], dict, str]:
    """Wertet ein fertiges Crawl4AI-Ergebnis aus.

    Args:
        seitenergebnis: Optionales Sammelobjekt. Haelt fest, ob die Seite
            ausgewertet werden KONNTE — unabhaengig davon, ob sie Lots
            enthielt.

    Returns:
        Tuple aus (Lot-Dicts, page_links, page_html).

    # AENDERUNG [26.08.2026]: Wirkung nach oben melden.
    # Root Cause: Ein Extraktionsfehler und eine Seite ohne Lots lieferten
    # beide [], {}, "" — fuer den Aufrufer nicht unterscheidbar. Deshalb
    # zaehlte crawl_all_roasters_llm eine Domain, auf der JEDE Seite mit 403
    # scheiterte, als Erfolg und markierte sie als gecrawlt; der naechste
    # Lauf uebersprang sie. Gemessen am 26.08.2026 auf heartroasters.com.
    # Dieselbe Verwechslung von Absicht und Wirkung wie bei den Zaehlern
    # (siehe verarbeitungsergebnis.py) — deshalb dieselbe Form.
    """
    if not result.success:
        logger.warning(f"Crawl failed for {url}: {result.error_message}")
        log_error("llm_scraper", "crawl_error", result.error_message or "Unknown", url)
        if seitenergebnis is not None:
            seitenergebnis.verwirf("crawl_error")
        return [], {}, ""

    # Parse LLM extraction result
    raw_content = result.extracted_content
    if not raw_content:
        logger.info(f"No extracted content from {url}")
        return [], {}, ""

    # Crawl4AI returns JSON string — may be a list or single object
    try:
        parsed = json.loads(raw_content)
    except json.JSONDecodeError as e:
        logger.warning(f"JSON parse error for {url}: {e}")
        log_error("llm_scraper", "json_error", str(e), url)
        return [], {}, ""

    # ── Detect LLM extraction errors ──
    # Crawl4AI wraps LiteLLM errors as JSON objects with "error": true
    # and a "tags": ["error"] field.  These contain error messages, not data.
    # Without this check, Pydantic validates them with defaults → 0 lots,
    # silently hiding the real problem (e.g. missing provider prefix).
    # NOTE: CoffeeLot items may have "error": false (added by Crawl4AI) —
    # only treat "error": true WITH "tags" or "content" as real errors.
    # AENDERUNG [19.09.2026]: BH-09 des Fix-Plans vom 19.09.2026 — jeden
    # Block einzeln pruefen statt nur parsed[0].
    # Root Cause: crawl4ai liefert je Chunk einen Block. War Chunk 0 ein
    # Fehler (etwa ein 429), galt die GANZE Seite als gescheitert, obwohl die
    # Chunks 1..n Lots enthielten — samt Links und Vision-Pass verworfen. War
    # ein spaeterer Chunk ein Fehler, validierte er als leere Lotliste und
    # verschwand ohne Eintrag. Jetzt: nur wenn ALLE Bloecke Fehler sind, ist
    # die Seite gescheitert; ein Teilausfall wird gemeldet, die gueltigen
    # Bloecke bleiben.
    _is_error_item = ist_fehlerblock

    if isinstance(parsed, list) and parsed:
        fehler = [d for d in parsed if _is_error_item(d)]
        if fehler and len(fehler) == len(parsed):
            first = fehler[0]
            err_msg = first.get("content", str(first))[:300]
            logger.error(f"[LLM] Extraction ERROR for {url}: {err_msg}")
            log_error("llm_scraper", "llm_extraction_error", err_msg, url)
            if seitenergebnis is not None:
                seitenergebnis.verwirf("llm_extraction_error")
            return [], {}, ""
        if fehler:
            err_msg = str(fehler[0].get("content", fehler[0]))[:300]
            logger.warning(
                f"[LLM] {len(fehler)} von {len(parsed)} Bloecken gescheitert "
                f"fuer {url}: {err_msg}"
            )
            log_error("llm_scraper", "llm_teilausfall",
                      f"{len(fehler)}/{len(parsed)} Bloecke: {err_msg}", url)
            parsed = [d for d in parsed if not _is_error_item(d)]
    elif isinstance(parsed, dict) and _is_error_item(parsed):
        err_msg = parsed.get("content", str(parsed))[:300]
        logger.error(f"[LLM] Extraction ERROR for {url}: {err_msg}")
        log_error("llm_scraper", "llm_extraction_error", err_msg, url)
        if seitenergebnis is not None:
            seitenergebnis.verwirf("llm_extraction_error")
        return [], {}, ""

    # Handle both single object and list of objects.
    #
    # Crawl4AI may return results in two formats depending on the model
    # and chunking:
    #   A) List of CoffeeLotList wrappers: [{"lots": [...], "page_type": ...}, ...]
    #   B) Flat list of CoffeeLot objects:  [{"coffee_name": ..., "origin_country": ...}, ...]
    #
    # We detect the format per item and handle both.
    page_year = None  # Page-level report year (fallback for lots without own year)

    def _is_lot_list_item(d: dict) -> bool:
        """Check if dict looks like a CoffeeLotList (has 'lots' or 'page_type' keys)."""
        return "lots" in d or "page_type" in d or "has_lot_data" in d

    def _is_lot_item(d: dict) -> bool:
        """Check if dict looks like an individual lot (Roaster or Importer)."""
        # lot_number hinzugefuegt fuer Importer-Erkennung
        return any(k in d for k in (
            "coffee_name", "origin_country", "price_fob", "region_cooperative",
            "volume_kg", "lot_number", "product_types", "bean_source_countries",
            "product_source_countries", "cocoa_volume_t", "chocolate_volume_t",
        ))

    if isinstance(parsed, list):
        all_lots_raw = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            if _is_lot_list_item(item):
                # Format A: CoffeeLotList wrapper
                # AENDERUNG [19.09.2026]: BH-10 — ein unlesbarer Block (etwa
                # "lots": "keine") verwarf ohne try die GANZE Seite samt Links.
                try:
                    lot_list = list_cls.model_validate(item)
                except Exception as exc:
                    log_error("llm_scraper", "block_unlesbar", str(exc)[:300], url)
                    continue
                if lot_list.lots:
                    all_lots_raw.extend(lot_list.lots)
                if page_year is None and getattr(lot_list, 'report_year', None):
                    page_year = getattr(lot_list, 'report_year', None)
            elif _is_lot_item(item):
                # Format B: individual CoffeeLot (Crawl4AI unwrapped the results)
                try:
                    lot = lot_cls.model_validate(item)
                    all_lots_raw.append(lot)
                    if page_year is None and getattr(lot, 'report_year', None):
                        page_year = getattr(lot, 'report_year', None)
                except Exception:
                    logger.debug(f"Skipping unparseable lot item: {str(item)[:100]}")
            else:
                # Unknown format — try as CoffeeLotList first, then CoffeeLot
                try:
                    lot_list = list_cls.model_validate(item)
                    if lot_list.lots:
                        all_lots_raw.extend(lot_list.lots)
                    if page_year is None and getattr(lot_list, 'report_year', None):
                        page_year = getattr(lot_list, 'report_year', None)
                except Exception:
                    try:
                        lot = lot_cls.model_validate(item)
                        all_lots_raw.append(lot)
                    except Exception:
                        pass
    elif isinstance(parsed, dict):
        if _is_lot_list_item(parsed):
            lot_list = list_cls.model_validate(parsed)
            all_lots_raw = lot_list.lots
            page_year = getattr(lot_list, 'report_year', None)
        elif _is_lot_item(parsed):
            lot = lot_cls.model_validate(parsed)
            all_lots_raw = [lot]
            page_year = getattr(lot, 'report_year', None)
        else:
            lot_list = list_cls.model_validate(parsed)
            all_lots_raw = lot_list.lots
            page_year = getattr(lot_list, 'report_year', None)
    else:
        logger.warning(f"Unexpected extraction result type for {url}: {type(parsed)}")
        return [], {}, ""

    # Try to extract year from URL as additional fallback
    # e.g. /2023/transparency, /transparency-report-2024, /Transparenzbericht2018.pdf
    # _extract_year_from_url statt lokalem Regex (SSOT)
    if page_year is None:
        page_year = _extract_year_from_url(url)

    # Convert Pydantic models to dicts via shared conversion function
    # lot_converter statt hardcoded lot_model_to_dict
    lots = [
        lot_converter(lot, url, entity_name, page_year=page_year)
        for lot in all_lots_raw
    ]

    # ── Vision enrichment pass ──
    # After text extraction, try vision-LLM on images/screenshots
    # to capture data in table screenshots, infographics, etc.
    # Lazy-Import: llm_vision haengt seinerseits an llm_config; ein Import
    # auf Modulebene ergaebe einen Zyklus.
    from llm_vision import _try_vision_extraction

    if VISION_ENABLED:
        vision_lots = await _try_vision_extraction(
            result=result,
            url=url,
            roaster_name=entity_name,
            text_lot_count=len(lots),
            link_score=link_score,
            use_cocoa=vision_lot_mapper is None,
        )
        # AENDERUNG [19.09.2026]: BH-07 — die Bilderkennung liefert immer das
        # Roaster-Format. Fuer Importer wandelt vision_lot_mapper es um,
        # sonst ginge das Herkunftsland verloren (origin_country != origin).
        if vision_lots and vision_lot_mapper is not None:
            vision_lots = [vision_lot_mapper(v, entity_name) for v in vision_lots]
        if vision_lots:
            lots.extend(vision_lots)
            logger.info(
                f"[Vision] +{len(vision_lots)} lots from vision "
                f"(total now: {len(lots)}) for {url}"
            )

    # Links aus Crawl-Ergebnis fuer Aufrufer zurueckgeben
    page_links = {}
    if hasattr(result, "links") and result.links:
        page_links = result.links

    # page_html fuer HTML-basierte PDF-Discovery
    page_html = getattr(result, "html", "") or ""

    logger.info(f"Extracted {len(lots)} lots from {url}")
    # Die Seite konnte ausgewertet werden — unabhaengig davon, ob sie Lots
    # enthielt. Genau diese Unterscheidung fehlte bisher.
    if seitenergebnis is not None:
        seitenergebnis.zaehle()
    return lots, page_links, page_html


# AENDERUNG [19.09.2026]: BH-08 — _guthaben_zuletzt_gemeldet stand hier als
# Ueberbleibsel der Aufteilung (F-56), gebraucht wird er nur in llm_crawl.
# Dort fehlte er; die erste 402-Antwort warf deshalb einen NameError.
