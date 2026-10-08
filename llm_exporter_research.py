"""
Author: rahn
Datum: 10.06.2026
Version: 1.1
Beschreibung: LLM-Exporter-Recherche fuer das Trade-Data-Enrichment. Pro
              Exporter-Gruppe: (1) Brave/Exa-Suche nach offizieller Website,
              Berichten und News, (2) Crawl der offiziellen Seiten als
              Markdown (Crawl4AI), (3) EIN konsolidierender LLM-Call fuer das
              Firmenprofil, (4) Berichts-PDFs via pdfplumber + LLM auswerten,
              (5) News-Snippets zu NewsItems; Items mit konkreten Volumen
              werden zusaetzlich als Flow (source='llm') persistiert.
              Orchestrierung analog crawl_all_importers_llm (importer_lauf.py).
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 3

import asyncio
import json
import logging
import re
from urllib.parse import urlparse

from crawl4ai import AsyncWebCrawler, CacheMode, CrawlerRunConfig

from database import get_db
from helpers import log_audit, log_error
from llm_config import _build_llm_config, _get_active_model, baue_browser_config
from provider_routing import pruefe_modell
# AENDERUNG [25.08.2026]: F-05 des Fix-Plans — abgesicherte Abrufe
# AENDERUNG [25.08.2026]: F-56 — Quellenauswertung in
# llm_exporter_sources.py.
from llm_exporter_sources import (
    _llm_json_call,
    _research_news,
    _research_reports,
    _search_all,
)
from llm_exporter_models import (
    ExporterProfile,
    NON_OFFICIAL_DOMAINS,
    PROFILE_EXTRACTION_INSTRUCTION,
    PROFILE_SEARCH_QUERIES,
    REPORT_SEARCH_QUERIES,
    is_report_link,
    score_profile_link,
)
from trade_models import ExporterMatch
from trade_persistence import (
    save_exporter_profile,
    upsert_exporter_flows,
    upsert_exporter_reports,
)

logger = logging.getLogger(__name__)

GROUP_RESEARCH_TIMEOUT = 600  # Sekunden pro Exporter-Gruppe
MAX_PROFILE_PAGES = 4  # Homepage + beste interne Links
MAX_REPORT_PDFS = 3  # Berichts-PDFs pro Gruppe (Kosten/Laufzeit)
PAGE_MARKDOWN_CAP = 20000  # Zeichen pro Seite fuer den Profil-Call
TOTAL_MARKDOWN_CAP = 60000  # Zeichen gesamt fuer den Profil-Call
PAGE_TIMEOUT_MS = 45000


def _pick_official_domain(results: list[dict], group: str) -> str | None:
    """Waehlt die wahrscheinlichste offizielle Firmendomain aus Suchergebnissen.

    Presse-/Verzeichnis-Domains werden ausgeschlossen. Die Domain MUSS einen
    Namensbestandteil der Gruppe enthalten, sonst wird keine gewaehlt.

    AENDERUNG [19.09.2026]: BH-27 des Fix-Plans vom 19.09.2026.
    Root Cause: Ohne Namenstreffer gewann das bestplatzierte Nicht-Presse-
    Ergebnis, und der Gruppenname wurde nur an Leerzeichen/Bindestrichen
    getrennt ("Olam/ofi" blieb ein Wort). In den Profilen standen so
    Schluter -> covoyacoffee.com und reddit.com, Olam/ofi -> covoyacoffee.com;
    die Profile wurden aus fremden Firmenseiten gebaut. Keine Domain ist
    besser als eine falsche — der Aufrufer meldet das als Fehler.
    """
    tokens = [t for t in re.split(r"[^0-9a-z]+", group.lower()) if len(t) >= 3]
    best_domain, best_score = None, -1
    for rank, item in enumerate(results):
        domain = (item.get("domain") or "").lower()
        if not domain or domain in NON_OFFICIAL_DOMAINS:
            continue
        if any(domain == d or domain.endswith("." + d) for d in NON_OFFICIAL_DOMAINS):
            continue
        if not any(tok in domain.replace("-", "") for tok in tokens):
            continue
        score = max(0, 20 - rank)  # fruehe Treffer bevorzugen
        if score > best_score:
            best_score, best_domain = score, domain
    return best_domain


async def _crawl_markdown(crawler: AsyncWebCrawler, url: str) -> tuple[str, dict]:
    """Crawlt eine Seite und liefert (Markdown-Text, Link-Dict)."""
    config = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,
        page_timeout=PAGE_TIMEOUT_MS,
        verbose=False,
        excluded_tags=["nav", "footer", "header", "aside", "script", "style"],
        remove_overlay_elements=True,
    )
    try:
        result = await asyncio.wait_for(
            crawler.arun(url=url, config=config), timeout=PAGE_TIMEOUT_MS / 1000 + 30
        )
        if not result.success:
            logger.info(f"[Exporter-Recherche] Crawl fehlgeschlagen: {url}")
            return "", {}
        markdown = str(getattr(result, "markdown", "") or "")
        links = result.links if getattr(result, "links", None) else {}
        return markdown, links
    except asyncio.TimeoutError:
        logger.warning(f"[Exporter-Recherche] Seiten-Timeout: {url}")
        return "", {}
    except Exception as exc:
        logger.warning(f"[Exporter-Recherche] Crawl-Fehler {url}: {exc}")
        return "", {}


def _select_profile_links(links: dict, domain: str) -> list[str]:
    """Waehlt die besten internen Links fuer den Profil-Crawl aus."""
    scored: list[tuple[int, str]] = []
    seen: set[str] = set()
    for link in links.get("internal", []):
        href = link.get("href") or ""
        text = link.get("text") or ""
        if not href.startswith(("http://", "https://")):
            continue
        if urlparse(href).netloc.lower().removeprefix("www.") != domain:
            continue
        clean = href.split("#")[0].rstrip("/")
        if clean in seen:
            continue
        seen.add(clean)
        score = score_profile_link(href, text)
        if score > 0:
            scored.append((score, href))
    scored.sort(key=lambda t: -t[0])
    return [href for _, href in scored[: MAX_PROFILE_PAGES - 1]]


def _collect_report_urls(search_results: list[dict], links: dict) -> list[str]:
    """Sammelt Berichts-PDF-URLs aus Suchergebnissen und Seiten-Links."""
    urls: list[str] = []
    seen: set[str] = set()
    for item in search_results:
        url = item.get("url") or ""
        if is_report_link(url, item.get("title") or "") and url not in seen:
            seen.add(url)
            urls.append(url)
    for link in links.get("internal", []) + links.get("external", []):
        href = link.get("href") or ""
        if is_report_link(href, link.get("text") or "") and href not in seen:
            seen.add(href)
            urls.append(href)
    return urls[:MAX_REPORT_PDFS]


async def research_exporter_group(
    group: str, job_id: str | None = None, cancel_check=None
) -> dict:
    """Recherchiert eine Exporter-Gruppe: Profil, Berichte, News.

    Returns:
        Summary-Dict: profile_saved, reports, news, llm_flows, errors.
    """
    summary = {"group": group, "profile_saved": False, "reports": 0,
               "news": 0, "llm_flows": 0, "errors": []}

    # 1. Suche: offizielle Website + Berichte
    # AENDERUNG [30.08.2026]: _search_all ist synchron (httpx-Sync) und
    # blockierte den Event-Loop — das 600-s-Timeout je Gruppe in
    # research_all_exporters konnte ausgerechnet in der Suchphase nie feuern,
    # in der ein haengender HTTP-Call am wahrscheinlichsten ist. to_thread
    # gibt den Loop frei. (Bewusste Abgrenzung: die pdfplumber-Extraktion in
    # _extract_pdf_text blockiert ebenfalls, ist aber CPU-gebunden und durch
    # die 25-Seiten-Grenze beschraenkt — nicht Teil dieses Fixes.)
    try:
        profile_results = await asyncio.to_thread(
            _search_all, PROFILE_SEARCH_QUERIES, group
        )
        report_results = await asyncio.to_thread(
            _search_all, REPORT_SEARCH_QUERIES, group
        )
    except RuntimeError as exc:
        summary["errors"].append(str(exc))
        return summary

    domain = _pick_official_domain(profile_results, group)
    if not domain:
        summary["errors"].append("Keine offizielle Domain identifiziert")

    # 2. Profil-Seiten als Markdown crawlen
    page_texts: list[str] = []
    homepage_links: dict = {}
    if domain:
        # AENDERUNG [19.09.2026]: BH-01 — zentrale Browser-Konfiguration
        async with AsyncWebCrawler(config=baue_browser_config()) as crawler:
            homepage = f"https://{domain}"
            md, homepage_links = await _crawl_markdown(crawler, homepage)
            if md:
                page_texts.append(f"PAGE: {homepage}\n{md[:PAGE_MARKDOWN_CAP]}")
            for href in _select_profile_links(homepage_links, domain):
                if cancel_check and cancel_check():
                    break
                md, _ = await _crawl_markdown(crawler, href)
                if md:
                    page_texts.append(f"PAGE: {href}\n{md[:PAGE_MARKDOWN_CAP]}")

    # AENDERUNG [30.08.2026]: Domain identifiziert, aber keine Seite crawlebar
    # — das war bisher unsichtbar: kein Profil, kein Fehler, der Lauf meldete
    # Erfolg mit profile_saved=False. Jetzt steht der Grund im Summary.
    if domain and not page_texts:
        summary["errors"].append(
            f"Domain {domain} identifiziert, aber keine Seite crawlebar — "
            f"kein Profil erstellt"
        )

    # 3. Konsolidierter Profil-Call
    sources = [t.split("\n", 1)[0].replace("PAGE: ", "") for t in page_texts]
    model_id = _build_llm_config().provider
    if page_texts:
        combined = "\n\n====\n\n".join(page_texts)[:TOTAL_MARKDOWN_CAP]
        parsed = await _llm_json_call(
            PROFILE_EXTRACTION_INSTRUCTION, combined, f"profile:{group}"
        )
        if isinstance(parsed, dict):
            try:
                profile = ExporterProfile.model_validate(parsed)
                profile_dict = profile.model_dump()
                profile_dict["website"] = profile_dict.get("website") or (
                    f"https://{domain}" if domain else None
                )
                with get_db() as conn:
                    save_exporter_profile(
                        conn, group, profile_dict, job_id, sources, model_id
                    )
                summary["profile_saved"] = True
            except Exception as exc:
                summary["errors"].append(f"Profil-Validierung: {exc}")
        else:
            summary["errors"].append("Profil-LLM-Call ohne verwertbares JSON")

    # 4. Berichts-PDFs
    report_urls = _collect_report_urls(report_results, homepage_links)
    if report_urls and not (cancel_check and cancel_check()):
        reports = await _research_reports(group, report_urls)
        if reports:
            with get_db() as conn:
                upsert_exporter_reports(conn, group, reports)
            summary["reports"] = len(
                [r for r in reports if r.get("parse_status") == "parsed"]
            )

    # 5. News + LLM-Flows
    if not (cancel_check and cancel_check()):
        news_reports, llm_flows, flow_verworfen = await _research_news(group)
        # AENDERUNG [30.08.2026]: verworfene Flow-Kandidaten sichtbar machen —
        # ohne diesen Eintrag saehe ein Lauf mit lauter unplausiblen Volumina
        # genauso aus wie einer ohne Flow-Daten (siehe verarbeitungsergebnis.py).
        for grund, anzahl in flow_verworfen.items():
            summary["errors"].append(
                f"{anzahl} News-Flow(s) verworfen ({grund})"
            )
        if news_reports:
            with get_db() as conn:
                upsert_exporter_reports(conn, group, news_reports)
            summary["news"] = len(news_reports)
        if llm_flows:
            match = ExporterMatch(
                exporter_group=group, mapping_id=None, method="manual", score=100.0
            )
            with get_db() as conn:
                upsert_exporter_flows(conn, [(f, match) for f in llm_flows])
            summary["llm_flows"] = len(llm_flows)

    return summary


async def research_all_exporters(
    progress_callback=None, cancel_check=None,
    only_group: str | None = None, job_id: str | None = None,
) -> dict:
    """Recherchiert alle (oder eine) Exporter-Gruppen nacheinander."""
    # AENDERUNG [26.08.2026]: Route beim Start pruefen, nicht nur den Schluessel.
    # Root Cause aus dem Lauf vom 26.08.2026: die eingestellte Panel-Route
    # wurde waehrend des Laufs entfernt. Ab da antwortete das Panel auf JEDE
    # Extraktion mit 403; der Crawl lief weiter und meldete null Fehler.
    hinweis = pruefe_modell(_get_active_model())
    if hinweis:
        return {"error": hinweis, "groups_done": 0}

    with get_db() as conn:
        if only_group:
            groups = [only_group]
        else:
            rows = conn.execute(
                "SELECT DISTINCT parent_importer FROM exporter_mapping "
                "ORDER BY parent_importer COLLATE NOCASE"
            ).fetchall()
            groups = [r["parent_importer"] for r in rows]

    summary = {"groups_total": len(groups), "groups_done": 0, "profiles": 0,
               "reports": 0, "news": 0, "llm_flows": 0, "errors": []}
    log_audit("exporter_research_start", f"Starte Recherche: {len(groups)} Gruppen")

    for _idx, group in enumerate(groups):
        if cancel_check and cancel_check():
            log_audit("exporter_research_cancelled",
                      f"Abbruch nach {summary['groups_done']} Gruppen")
            break
        if progress_callback:
            progress_callback({
                "groups_done": summary["groups_done"],
                "groups_total": len(groups),
                "current_group": group,
                "profiles": summary["profiles"],
                "reports": summary["reports"],
            })
        try:
            result = await asyncio.wait_for(
                research_exporter_group(group, job_id=job_id, cancel_check=cancel_check),
                timeout=GROUP_RESEARCH_TIMEOUT,
            )
            summary["profiles"] += 1 if result.get("profile_saved") else 0
            summary["reports"] += result.get("reports", 0)
            summary["news"] += result.get("news", 0)
            summary["llm_flows"] += result.get("llm_flows", 0)
            for err in result.get("errors", []):
                summary["errors"].append(f"{group}: {err}")
        except asyncio.TimeoutError:
            msg = f"{group}: Timeout nach {GROUP_RESEARCH_TIMEOUT}s"
            logger.warning(f"[Exporter-Recherche] {msg}")
            log_error("llm_exporter_research", "group_timeout", msg)
            summary["errors"].append(msg)
        except Exception as exc:
            msg = f"{group}: {exc}"
            logger.error(f"[Exporter-Recherche] {msg}", exc_info=True)
            log_error("llm_exporter_research", "group_error", msg)
            summary["errors"].append(msg)
        finally:
            # AENDERUNG [30.08.2026]: groups_done zaehlt ABGEARBEITETE
            # Gruppen, auch die mit Timeout oder Fehler. Vorher stand der
            # Fortschrittsbalken bei jeder fehlgeschlagenen Gruppe still,
            # obwohl der Lauf laengst weiter war.
            summary["groups_done"] += 1

    if progress_callback:
        progress_callback({
            "groups_done": summary["groups_done"],
            "groups_total": len(groups),
            "current_group": "",
            "profiles": summary["profiles"],
            "reports": summary["reports"],
        })
    log_audit("exporter_research_complete", json.dumps(summary, ensure_ascii=False)[:500])
    return summary
