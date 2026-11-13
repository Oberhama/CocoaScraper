"""
Author: rahn
Datum: 07.03.2026
Version: 2.0
Beschreibung: LLM-basierter Scraper fuer Roaster-Transparenzberichte.
              Orchestriert Multi-Page-Crawling mit Crawl4AI + OpenRouter.
              Delegiert an llm_crawl.py, llm_vision.py, llm_config.py.
"""
# Refactoring Phase 5, SSOT-Fix, HTTP-Discovery, Budgets, Timeouts

import asyncio
import logging

from crawl4ai import (
    AsyncWebCrawler,
    CrawlerRunConfig,
    CacheMode,
)

# AENDERUNG 10.06.2026: dedup_lots/save_lots aus lot_persistence (Refactoring)
from helpers import (
    DOMAIN_BLOCKLIST, domain_to_roaster_name,
    _url_path_is_pdf,
)
from lot_persistence import dedup_lots
from link_utils import (
    normalize_crawled_url, discover_pdf_links_http, www_variante,
    extract_pdf_links_from_html, PDF_PAGE_KEYWORDS,
)
from verarbeitungsergebnis import Verarbeitungsergebnis
from llm_config import (
    baue_browser_config,
    _get_fallback_models,
    _build_extraction_strategy,
    _build_crawl_config,
)
from llm_crawl import _crawl_single_page
from llm_vision import _extract_lots_from_pdf_vision
# AENDERUNG [25.08.2026]: F-56 — Grenzwerte und Linkbewertung in
# scraper_links.py.
from scraper_links import (
    LINK_DISCOVERY_TIMEOUT,
    MAX_HTML_PAGES_PER_DOMAIN,
    MAX_HTTP_DISCOVERY,
    MAX_PDFS_PER_DOMAIN,
    MIN_RELEVANCE_SCORE,
    _is_relevant_link,
    _score_link,
)

logger = logging.getLogger(__name__)


# ── Domain-level crawl orchestration ─────────────────────────────────────────

async def crawl_domain_llm(domain_url: str, cancel_check=None,
                           partial_lots_out: list = None,
                           seitenergebnis: Verarbeitungsergebnis | None = None
                           ) -> list[dict]:
    """Crawl a single domain using Crawl4AI + LLM extraction.

    Args:
        cancel_check: callable() -> bool, True = Abbruch.
        partial_lots_out: Mutable list — wird parallel befuellt fuer Timeout-Rettung.
        seitenergebnis: Optionales Sammelobjekt. Haelt fest, wie viele Seiten
            ausgewertet werden KONNTEN und wie viele daran scheiterten.
            Ohne diese Angabe ist eine Domain, auf der jede Extraktion
            fehlschlug, von einer ohne Fundstellen nicht zu unterscheiden.
    """
    # Normalize domain
    domain_clean = domain_url.strip().lower().replace("www.", "")
    if domain_clean in DOMAIN_BLOCKLIST:
        logger.info(f"Skipping blocklisted domain: {domain_clean}")
        return []

    # Build full URL
    if not domain_url.startswith("http"):
        start_url = f"https://{domain_url}"
    else:
        start_url = domain_url

    roaster_name = domain_to_roaster_name(domain_clean)
    extraction_strategy = _build_extraction_strategy()
    # AENDERUNG [19.09.2026]: BH-11 — der www-Rueckfall liest das Ergebnis der
    # Startseite; ohne Sammelobjekt des Aufrufers zaehlt ein lokales.
    if seitenergebnis is None:
        seitenergebnis = Verarbeitungsergebnis()

    config = _build_crawl_config(extraction_strategy)
    # AENDERUNG [19.09.2026]: BH-35 — Einstellung fallback_models beachten
    fallback_models = _get_fallback_models()

    all_lots = []
    crawled_urls = set()

    # Inkrementelle Sammlung fuer Timeout-Rettung
    def _collect(new_lots):
        all_lots.extend(new_lots)
        if partial_lots_out is not None:
            partial_lots_out.extend(new_lots)

    current_model = None  # bei 429 wird auf Fallback gewechselt

    # AENDERUNG [19.09.2026]: BH-01 — zentrale Browser-Konfiguration
    async with AsyncWebCrawler(config=baue_browser_config()) as crawler:
        # ── Step 1: Crawl homepage ──
        logger.info(f"[LLM] Crawling homepage: {start_url}")
        # AENDERUNG [19.09.2026]: BH-11 — eigenes Ergebnis fuer die Startseite,
        # damit der Rueckfall an ERREICHBARKEIT haengt, nicht an "keine Lots".
        startseite = Verarbeitungsergebnis()
        homepage_lots, working, _, _ = await _crawl_single_page(
            crawler, start_url, config, roaster_name, fallback_models,
            link_score=20,  # Homepage of a relevant domain is always relevant
            seitenergebnis=startseite, modell=current_model,
        )
        seitenergebnis.uebernimm(startseite)

        # www-Fallback
        # AENDERUNG [19.09.2026]: BH-11 des Fix-Plans vom 19.09.2026.
        # Root Cause: Der Rueckfall lief bei jeder Startseite OHNE LOTS — dem
        # Normalfall — und setzte start_url auf die www-Variante, auch wenn
        # dieser Host nicht existierte. Die Link-Discovery lief dann ins Leere
        # (16 belegte crawl_error-Faelle), und LLM-/Vision-Aufrufe verdoppelten
        # sich. Jetzt: nur wenn die Startseite nicht auswertbar war, nur fuer
        # Hosts ohne Subdomain, und start_url wechselt nur bei Erfolg.
        www_url = www_variante(start_url) if startseite.erledigt == 0 else None
        if www_url:
            logger.info(f"[LLM] Startseite nicht erreichbar, versuche www-Variante: {www_url}")
            www_ergebnis = Verarbeitungsergebnis()
            homepage_lots, working, _, _ = await _crawl_single_page(
                crawler, www_url, config, roaster_name, fallback_models,
                link_score=20,
                seitenergebnis=www_ergebnis, modell=current_model,
            )
            seitenergebnis.uebernimm(www_ergebnis)
            if www_ergebnis.erledigt > 0:
                start_url = www_url
                logger.info(f"[LLM] Wechsle zu www-Variante fuer Link-Discovery: {start_url}")

        _collect(homepage_lots)
        crawled_urls.add(normalize_crawled_url(start_url))

        if working:
            current_model = working
            logger.info(f"[LLM] Switching to working model for domain: {current_model}")
            extraction_strategy = _build_extraction_strategy(model=current_model)
            config = _build_crawl_config(extraction_strategy)

        try:
            # link_config mit verbose=False, page_timeout, Timeout-Wrapper
            link_config = CrawlerRunConfig(
                cache_mode=CacheMode.BYPASS,
                verbose=False,
                page_timeout=45000,
            )
            try:
                link_result = await asyncio.wait_for(
                    crawler.arun(url=start_url, config=link_config),
                    timeout=LINK_DISCOVERY_TIMEOUT,
                )
            except asyncio.TimeoutError:
                logger.warning(f"[LLM] Link-Discovery-Timeout nach {LINK_DISCOVERY_TIMEOUT}s: {start_url}")
                link_result = None

            if link_result and link_result.success and link_result.links:
                internal_links = link_result.links.get("internal", [])

                scored_links = []
                for link in internal_links:
                    href = link.get("href", "")
                    if not href or normalize_crawled_url(href) in crawled_urls:
                        continue
                    if not _is_relevant_link(href, domain_clean):
                        continue
                    score = _score_link(
                        href,
                        link.get("text", ""),
                        link.get("context", ""),
                    )
                    if score < MIN_RELEVANCE_SCORE:
                        continue
                    scored_links.append((score, href))

                scored_links.sort(key=lambda x: x[0], reverse=True)
                top_links = scored_links[:]  # Budget per HTML/PDF-Zaehler in Loop

                logger.info(
                    f"[LLM] Found {len(internal_links)} internal links, "
                    f"{len(scored_links)} relevant, crawling top {len(top_links)}"
                )

                # Proaktive HTTP-Discovery VOR Crawl-Loop
                # AENDERUNG [19.09.2026]: BH-03 — asynchron und gedeckelt.
                # Vorher lief fuer JEDEN passenden Link ein blockierender
                # Abruf; ein Shop mit vielen "origin"-Links hielt den Crawl
                # minutenlang an. Die bestbewerteten Links kommen zuerst.
                proactive_count = 0
                discovery_links = [
                    _ph for _ps, _ph in sorted(scored_links, reverse=True)
                    if any(kw in _ph.lower() for kw in PDF_PAGE_KEYWORDS)
                ][:MAX_HTTP_DISCOVERY]
                for _ph in discovery_links:
                    http_pdfs = await discover_pdf_links_http(
                        _ph, domain_clean, crawled_urls,
                        _is_relevant_link, _score_link,
                    )
                    for ps, ph in http_pdfs:
                        if normalize_crawled_url(ph) not in crawled_urls:
                            top_links.append((ps, ph))
                            proactive_count += 1
                if proactive_count:
                    top_links.sort(key=lambda x: x[0], reverse=True)
                    logger.info(
                        f"[HTTP-Discovery/Proaktiv] {proactive_count} PDFs "
                        f"vorab entdeckt (total: {len(top_links)} in Queue)"
                    )

                # Separate Zaehler fuer HTML und PDF
                html_pages_crawled = 1  # Homepage bereits gezaehlt
                pdfs_processed = 0

                while top_links:
                    # Budget-Check: beide Limits pruefen
                    if html_pages_crawled >= MAX_HTML_PAGES_PER_DOMAIN and pdfs_processed >= MAX_PDFS_PER_DOMAIN:
                        logger.info(f"[LLM] Beide Budgets erschoepft: HTML={html_pages_crawled}, PDF={pdfs_processed}")
                        break

                    # Abbruch-Pruefung in URL-Schleife
                    if cancel_check and cancel_check():
                        logger.info(f"[LLM] Domain-Crawl abgebrochen: {domain_url}")
                        break

                    score, href = top_links.pop(0)
                    is_pdf = _url_path_is_pdf(href)

                    # Budget fuer diesen Link-Typ pruefen
                    if is_pdf and pdfs_processed >= MAX_PDFS_PER_DOMAIN:
                        continue
                    if not is_pdf and html_pages_crawled >= MAX_HTML_PAGES_PER_DOMAIN:
                        continue

                    if normalize_crawled_url(href) in crawled_urls:
                        continue
                    crawled_urls.add(normalize_crawled_url(href))

                    if is_pdf:
                        pdfs_processed += 1
                    else:
                        html_pages_crawled += 1

                    logger.info(
                        f"[LLM] Queue: html={html_pages_crawled}/{MAX_HTML_PAGES_PER_DOMAIN}, "
                        f"pdf={pdfs_processed}/{MAX_PDFS_PER_DOMAIN}, "
                        f"remaining={len(top_links)}, score={score}, "
                        f"url=...{href[-50:]}"
                    )

                    # AENDERUNG 05.05.2026: VISION_ENABLED-Gate entfernt
                    # PDF-Pipeline laeuft nun eigenstaendig (pdfplumber Stage 1 benoetigt kein Vision).
                    # _extract_lots_from_pdf_vision() regelt intern welche Stages verfuegbar sind.
                    if is_pdf:
                        logger.info(f"[LLM] PDF link detected (score={score}): {href}")
                        # AENDERUNG [19.09.2026]: BH-35 — das auf dieser
                        # Domain funktionierende Modell, nicht das Vorgabemodell
                        pdf_lots = await _extract_lots_from_pdf_vision(
                            href, roaster_name, modell=current_model
                        )
                        _collect(pdf_lots)
                        continue

                    logger.info(f"[LLM] Crawling subpage (score={score}): {href}")
                    # page_html fuer HTML-basierte PDF-Discovery
                    page_lots, working, page_links, page_html = await _crawl_single_page(
                        crawler, href, config, roaster_name, fallback_models,
                        link_score=score,
                        seitenergebnis=seitenergebnis, modell=current_model,
                    )
                    _collect(page_lots)

                    # PDF-Links aus gecrawlter Seite in Queue aufnehmen (kein Extra-Request)
                    # Beide Link-Listen (internal + external) pruefen
                    # crawl4ai kann same-domain Links als external klassifizieren
                    if page_links:
                        all_pl = page_links.get("internal", []) + page_links.get("external", [])
                        for pl in all_pl:
                            pl_href = pl.get("href", "")
                            if not pl_href or normalize_crawled_url(pl_href) in crawled_urls:
                                continue
                            if _url_path_is_pdf(pl_href) and _is_relevant_link(pl_href, domain_clean):
                                pl_score = _score_link(pl_href, pl.get("text", ""))
                                top_links.append((pl_score, pl_href))
                        top_links.sort(key=lambda x: x[0], reverse=True)

                    # PDF-Links aus result.html statt HTTP-Request
                    if page_html and any(kw in href.lower() for kw in PDF_PAGE_KEYWORDS):
                        html_pdfs = extract_pdf_links_from_html(
                            page_html, href, domain_clean, crawled_urls,
                            _is_relevant_link, _score_link,
                        )
                        added_count = 0
                        for ps, ph in html_pdfs:
                            if normalize_crawled_url(ph) not in crawled_urls:
                                top_links.append((ps, ph))
                                added_count += 1
                        if html_pdfs:
                            top_links.sort(key=lambda x: x[0], reverse=True)
                            logger.info(
                                f"[HTML-Discovery] {len(html_pdfs)} gefunden, "
                                f"{added_count} neu zur Queue (total: {len(top_links)})"
                            )

                    # Update config if fallback model worked on this subpage
                    if working and working != current_model:
                        current_model = working
                        logger.info(f"[LLM] Switched to fallback model: {current_model}")
                        extraction_strategy = _build_extraction_strategy(model=current_model)
                        config = _build_crawl_config(extraction_strategy)

                    # 2-level discovery fuer High-Score-Seiten
                    # AENDERUNG 05.05.2026: PDF-URLs ueberspringen — crawl4ai crasht auf PDF-Bytes
                    # Root Cause: quijote *.pdf?t=* wurden an Browser-Renderer gerouted → crawl_error
                    if score >= 30 and html_pages_crawled < MAX_HTML_PAGES_PER_DOMAIN and not _url_path_is_pdf(href):
                        try:
                            # Timeout gegen haengende 2-Level-Discovery
                            sub_result = await asyncio.wait_for(
                                crawler.arun(url=href, config=link_config),
                                timeout=LINK_DISCOVERY_TIMEOUT,
                            )
                            if sub_result.success and sub_result.links:
                                # internal + external pruefen
                                sub_all = (sub_result.links.get("internal", [])
                                           + sub_result.links.get("external", []))
                                for sub_link in sub_all:
                                    sub_href = sub_link.get("href", "")
                                    if not sub_href or normalize_crawled_url(sub_href) in crawled_urls:
                                        continue
                                    if not _is_relevant_link(sub_href, domain_clean):
                                        continue
                                    sub_score = _score_link(
                                        sub_href,
                                        sub_link.get("text", ""),
                                        sub_link.get("context", ""),
                                    )
                                    if sub_score >= 10:
                                        top_links.append((sub_score, sub_href))
                                top_links.sort(key=lambda x: x[0], reverse=True)
                                logger.info(
                                    f"[LLM] 2-level discovery from {href}: "
                                    f"added links, {len(top_links)} remaining"
                                )
                        except Exception as e:
                            logger.warning(f"2-level link discovery failed for {href}: {e}")

        except Exception as e:
            logger.warning(f"Link discovery failed for {start_url}: {e}")

    unique_lots = dedup_lots(all_lots)
    logger.info(
        f"[LLM] Domain {domain_clean}: {len(all_lots)} Seitenprofile → "
        f"{len(unique_lots)} Profil(e) nach Zusammenfuehrung"
    )

    return unique_lots
