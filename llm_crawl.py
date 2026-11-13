"""
Author: rahn
Datum: 07.03.2026
Version: 1.0
Beschreibung: Per-Page-Crawl-Logik fuer die CSCTS LLM-Extraktionspipeline.
              Verarbeitet einzelne Seiten mit Crawl4AI, erkennt Rate-Limits,
              fuehrt Modell-Fallback durch und parst Ergebnisse.
"""
# Neue Datei — Refactoring Phase 5
# Single-Page-Crawl-Logik aus llm_scraper.py extrahiert

import asyncio
import logging
import time

from crawl4ai import AsyncWebCrawler, CrawlerRunConfig

from helpers import log_error, log_audit
from lot_persistence import vereinige_lots
from llm_cocoa_models import (
    CocoaProfile,
    CocoaProfileList,
    cocoa_profile_to_dict,
)
from llm_config import (
    MAX_MODEL_RETRIES,
    _get_fallback_models,
    _build_extraction_strategy,
    _build_crawl_config,
)

logger = logging.getLogger(__name__)

# AENDERUNG [25.08.2026]: F-56 — Fehlererkennung in
# llm_crawl_errors.py.
from llm_crawl_parsing import _parse_crawl_result
from llm_direktextraktion import extrahiere_direkt, lohnt_direktversuch
from verarbeitungsergebnis import Verarbeitungsergebnis
from llm_crawl_errors import (  # noqa: E402
    _ist_guthaben_erschoepft,
    _ist_modell_unbrauchbar,
    _modellwechsel_noetig,
    nur_fehlerbloecke,
)

# Timeout fuer einzelne Seiten (Seitenladung + LLM-Extraktion)
PAGE_CRAWL_TIMEOUT = 180  # Sekunden


_GUTHABEN_MELDEABSTAND_S = 60.0
# AENDERUNG [19.09.2026]: BH-08 des Fix-Plans vom 19.09.2026 — der Zeitpunkt
# der letzten Meldung gehoert in DIESES Modul. Er stand nur in
# llm_crawl_parsing; `global` in _melde_guthaben_erschoepft griff ins Leere,
# und die erste 402-Antwort warf einen NameError, der die bis dahin
# gesammelten Lots der Domain mitnahm.
_guthaben_zuletzt_gemeldet = 0.0


def _melde_guthaben_erschoepft(url: str, fehler: Exception) -> None:
    """Protokolliert ein erschoepftes Guthaben unmissverstaendlich."""
    global _guthaben_zuletzt_gemeldet
    jetzt = time.monotonic()
    if jetzt - _guthaben_zuletzt_gemeldet < _GUTHABEN_MELDEABSTAND_S:
        return
    _guthaben_zuletzt_gemeldet = jetzt
    logger.error(
        "[LLM] GUTHABEN ERSCHOEPFT — der Anbieter lehnt weitere Anfragen ab. "
        "Ein Modellwechsel hilft nicht; der Lauf liefert ab hier nichts mehr. "
        "Zuletzt bei %s: %s", url, str(fehler)[:200],
    )
    log_error("llm_crawl", "guthaben_erschoepft",
              f"Anbieter lehnt weitere Anfragen ab: {str(fehler)[:300]}", url)


async def _crawl_single_page(
    crawler: AsyncWebCrawler,
    url: str,
    config: CrawlerRunConfig,
    entity_name: str,
    fallback_models: list[str] | None = None,
    link_score: int = 0,
    # Generische Parameter fuer Roaster+Importer-Unterstuetzung
    lot_cls=None,
    list_cls=None,
    lot_converter=None,
    extraction_schema: dict | None = None,
    extraction_instruction: str | None = None,
    seitenergebnis: Verarbeitungsergebnis | None = None,
    vision_lot_mapper=None,
    modell: str | None = None,
) -> tuple[list[dict], str | None, dict, str]:
    """Crawl a single page and extract lots via LLM.

    If the active model returns 429, automatically retries with the next
    free model from fallback_models (up to MAX_MODEL_RETRIES attempts).

    After text extraction, runs a vision enrichment pass if VISION_ENABLED
    and the page is relevant (based on link_score and extracted lot count).

    # Drittes Rueckgabe-Element page_links hinzugefuegt
    # Viertes Rueckgabe-Element page_html hinzugefuegt
    # lot_cls/list_cls/lot_converter fuer Importer-Unterstuetzung

    Args:
        crawler: AsyncWebCrawler instance.
        url: Page URL to crawl.
        config: CrawlerRunConfig with extraction strategy.
        entity_name: Roaster or importer name (fuer Lot-Zuordnung).
        fallback_models: Ordered list of fallback model IDs for 429 retries.
        link_score: Relevance score of this link (fuer Vision-Trigger).
        lot_cls: Pydantic model for individual lots. Default: CoffeeLot.
        list_cls: Pydantic model for lot list wrapper. Default: CoffeeLotList.
        lot_converter: Function(lot, url, entity_name, page_year) → dict. Default: lot_model_to_dict.
        extraction_schema: JSON schema for fallback extraction strategy. Default: CoffeeLotList schema.
        extraction_instruction: Prompt for fallback extraction. Default: EXTRACTION_INSTRUCTION.
        vision_lot_mapper: Function(lot_dict, entity_name) -> dict fuer die
            Lots der Bilderkennung (BH-07). Default: None = Roaster-Format.

    Returns:
        Tuple of (lots list, working_model_id or None, page_links dict, page_html str).
    """
    # Defaults fuer Roaster-Kompatibilitaet
    if lot_cls is None:
        lot_cls = CocoaProfile
    if list_cls is None:
        list_cls = CocoaProfileList
    if lot_converter is None:
        lot_converter = cocoa_profile_to_dict
    # Scheme-Validierung als Safety Net vor crawler.arun
    if not url.startswith(("http://", "https://")):
        logger.warning(f"[LLM] Ueberspringe nicht-HTTP URL: {url[:80]}")
        return [], None, {}, ""

    # Track which model ultimately worked (None = primary config worked)
    working_model = None

    try:
        # Page-Level Timeout damit haengende Seiten den Crawl nicht blockieren
        try:
            result = await asyncio.wait_for(
                crawler.arun(url=url, config=config),
                timeout=PAGE_CRAWL_TIMEOUT,
            )
        except asyncio.TimeoutError:
            logger.warning(f"[LLM] Seiten-Timeout nach {PAGE_CRAWL_TIMEOUT}s: {url}")
            log_error("llm_crawl", "page_timeout", f"Timeout nach {PAGE_CRAWL_TIMEOUT}s", url)
            return [], None, {}, ""

        # ── Rate-limit detection & fallback ──
        # Crawl4AI may report success=True even when the LLM call failed,
        # wrapping the error as JSON in extracted_content (e.g. [{"error": true, ...}]).
        # We must detect this so the fallback mechanism kicks in.
        # AENDERUNG [19.09.2026]: BH-09 — gescheitert nur, wenn ALLE Bloecke
        # Fehler sind. Vorher genuegte ein Fehler in Block 0, und die Lots der
        # uebrigen Chunks gingen verloren; Teilausfaelle meldet der Parser.
        crawl_ok = bool(result.success and result.extracted_content
                        and not nur_fehlerbloecke(result.extracted_content))

        if not crawl_ok and _modellwechsel_noetig(result):
            models_to_try = (fallback_models or _get_fallback_models())[1:]  # Skip active model (already tried)
            models_to_try = models_to_try[:MAX_MODEL_RETRIES]

            for fallback_model in models_to_try:
                # AENDERUNG [25.08.2026]: Welle 6.3 — Grund benennen statt
                # pauschal "Rate-limited" zu melden. Bei einem weggefallenen
                # Modell stand vorher 98 Mal "429" im Audit-Log, obwohl es
                # keinen einzigen 429 gab — die Fehlersuche lief damit in die
                # voellig falsche Richtung.
                grund = ("Modell unbrauchbar" if _ist_modell_unbrauchbar(result)
                         else "Rate-Limit")
                logger.warning(
                    f"[LLM] {grund} bei {url} — wechsle auf: {fallback_model}"
                )
                log_audit("model_fallback", f"{grund} bei {url}, versuche {fallback_model}")

                try:
                    # schema/instruction fuer Importer-Fallback
                    fb_strategy = _build_extraction_strategy(
                        model=fallback_model,
                        schema=extraction_schema,
                        instruction=extraction_instruction,
                    )
                    fb_config = _build_crawl_config(fb_strategy)
                    # Timeout auch fuer Fallback-Aufrufe
                    result = await asyncio.wait_for(
                        crawler.arun(url=url, config=fb_config),
                        timeout=PAGE_CRAWL_TIMEOUT,
                    )

                    # Check for wrapped LLM errors in fallback too
                    # AENDERUNG [19.09.2026]: BH-09 — wie oben, alle Bloecke
                    fb_ok = bool(result.success and result.extracted_content
                                 and not nur_fehlerbloecke(result.extracted_content))

                    if fb_ok:
                        if not _modellwechsel_noetig(result):
                            working_model = fallback_model
                            logger.info(f"[LLM] Fallback model {fallback_model} succeeded for {url}")
                            break
                    if _modellwechsel_noetig(result):
                        logger.warning(f"[LLM] Fallback {fallback_model} also rate-limited, trying next...")
                        continue
                except asyncio.TimeoutError:
                    logger.warning(f"[LLM] Fallback-Timeout nach {PAGE_CRAWL_TIMEOUT}s: {url}")
                    continue
                except Exception as fb_err:
                    if _modellwechsel_noetig(error=fb_err):
                        logger.warning(f"[LLM] Fallback {fallback_model} raised 429: {fb_err}")
                        continue
                    logger.error(f"[LLM] Fallback {fallback_model} failed: {fb_err}")
                    break  # Non-rate-limit error — stop trying

        lots, page_links, page_html = await _parse_crawl_result(
            result, url, entity_name, lot_cls, list_cls, lot_converter, link_score,
            seitenergebnis=seitenergebnis, vision_lot_mapper=vision_lot_mapper,
        )

        # AENDERUNG [27.08.2026]: zweiter Weg bei inhaltsreichen Seiten.
        # Messreihe im Kopf von llm_direktextraktion.py: gestueckelt 0 bis 13
        # Lots, in einem Stueck 57 bis 60 — gleiche Seite, gleiches Modell.
        markdown = str(getattr(result, "markdown", "") or "")
        if lohnt_direktversuch(markdown):
            # AENDERUNG [19.09.2026]: BH-35 — dasselbe Modell wie der Crawl
            # (nach einem Wechsel das funktionierende), nicht das Vorgabemodell.
            direkte = await extrahiere_direkt(
                markdown, url, entity_name, lot_converter, lot_cls,
                instruction=extraction_instruction,
                modell=working_model or modell,
            )
            # AENDERUNG [19.09.2026]: BH-17 — vereinigen statt "mehr Lots
            # gewinnt". Die Strategie-Lots enthalten auch die Lots der
            # Bilderkennung; der Direktweg liest nur den Text. Der Vergleich
            # der Anzahl warf die Bild-Lots weg, sobald der Direktweg mehr fand.
            if direkte:
                if not lots and seitenergebnis is not None:
                    # Die Seite WAR auswertbar — nur nicht auf dem ersten Weg.
                    seitenergebnis.zaehle()
                lots = vereinige_lots(lots, direkte)

        return lots, working_model, page_links, page_html

    except Exception as e:
        # AENDERUNG [26.08.2026]: erschoepftes Guthaben sichtbar machen.
        # Ohne diese Meldung laeuft der Crawl stundenlang weiter und scheitert
        # auf jeder Seite gleich — im Job-Summary sieht das aus wie "nichts
        # gefunden". Ein Modellwechsel hilft nicht: alle Ziele der Route
        # haengen am selben Anbieter.
        if _ist_guthaben_erschoepft(error=e):
            _melde_guthaben_erschoepft(url, e)
            return [], None, {}, ""
        # Check if the top-level exception is a rate limit
        if _modellwechsel_noetig(error=e):
            models_to_try = (fallback_models or _get_fallback_models())[1:]
            models_to_try = models_to_try[:MAX_MODEL_RETRIES]
            for fallback_model in models_to_try:
                logger.warning(
                    f"[LLM] Exception 429 on {url} — trying fallback: {fallback_model}"
                )
                try:
                    # schema/instruction fuer Importer-Fallback
                    fb_strategy = _build_extraction_strategy(
                        model=fallback_model,
                        schema=extraction_schema,
                        instruction=extraction_instruction,
                    )
                    fb_config = _build_crawl_config(fb_strategy)
                    # Timeout auch fuer Exception-Fallback
                    result = await asyncio.wait_for(
                        crawler.arun(url=url, config=fb_config),
                        timeout=PAGE_CRAWL_TIMEOUT,
                    )
                    if result.success and result.extracted_content:
                        if not _modellwechsel_noetig(result):
                            # AENDERUNG [25.08.2026]: F-13 — das bereits
                            # vorliegende Ergebnis wird jetzt direkt geparst.
                            # Vorher rief diese Stelle _crawl_single_page erneut
                            # auf und lud dieselbe Seite ein zweites Mal durch
                            # das LLM ("Recursion-free" stand im Kommentar, war
                            # es aber nicht).
                            logger.info(
                                f"[LLM] Fallback {fallback_model} succeeded after exception"
                            )
                            lots, page_links, page_html = await _parse_crawl_result(
                                result, url, entity_name,
                                lot_cls, list_cls, lot_converter, link_score,
                                seitenergebnis=seitenergebnis,
                                vision_lot_mapper=vision_lot_mapper,
                            )
                            return lots, fallback_model, page_links, page_html
                except asyncio.TimeoutError:
                    logger.warning(f"[LLM] Fallback-Timeout nach {PAGE_CRAWL_TIMEOUT}s: {url}")
                    continue
                except Exception as fb_err:
                    if _modellwechsel_noetig(error=fb_err):
                        continue
                    break

        logger.error(f"Error crawling {url}: {e}", exc_info=True)
        log_error("llm_scraper", "exception", str(e), url)
        return [], None, {}, ""
