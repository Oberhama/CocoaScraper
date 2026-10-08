"""
Author: rahn
Datum: 07.03.2026
Version: 2.0
Beschreibung: Link-Discovery-Utilities fuer die CSCTS Crawl-Pipeline.
              Enthaelt HTTP-basierte PDF-Discovery und URL-Normalisierung.
"""
# Neue Datei — aus llm_scraper.py extrahiert (500-Zeilen-Regel)
# HTTP-basierte PDF-Discovery als Ergaenzung zu crawl4ai's result.links
# Root Cause: crawl4ai liefert nicht alle Links zuverlaessig (empirisch: 2 von 12
# PDFs auf flyingroasters.de/transparenzbericht trotz standard <a href> Tags)
#
# AENDERUNG [25.08.2026]: F-32 des Fix-Plans — Version 2.0.
# Zwei Korrekturen an einer Stelle statt zwei Kopien:
#
# 1) URL-Aufloesung war handgeschrieben und in zwei Faellen falsch:
#    - Protokollrelative Links ('//cdn.example.com/report.pdf') beginnen mit '/'
#      und wurden zu 'https://example.com//cdn.example.com/report.pdf'
#      zusammengesetzt — eine URL, die es nicht gibt. Bei CDN-gehosteten PDFs
#      ist diese Form ueblich.
#    - Dokumentrelative Links ohne fuehrenden Slash ('report.pdf',
#      '../berichte/2024.pdf') wurden schlicht uebersprungen, obwohl sie gueltig
#      und in statischen Berichtsseiten haeufig sind — also genau bei der
#      Seitensorte, fuer die diese Discovery gebaut wurde.
#    Beides loest urllib.parse.urljoin korrekt.
#
# 2) discover_pdf_links_http und extract_pdf_links_from_html waren ab der
#    href-Extraktion Zeile fuer Zeile identisch (~35 Zeilen). Ein Fix an einer
#    Stelle musste zwingend doppelt gemacht werden; wurde das vergessen,
#    drifteten die beiden Discovery-Pfade auseinander und fanden
#    unterschiedliche PDF-Mengen. Verstoss gegen die SSOT-Regel in CLAUDE.md.
#    Beide Namen bleiben erhalten, damit llm_scraper unveraendert bleibt.

import logging
import re
from urllib.parse import urljoin, urlparse, urlunparse

from helpers import _url_path_is_pdf
from net_utils import MAX_HTML_BYTES, fetch_limited_async

logger = logging.getLogger(__name__)

# Seiten-Keywords die PDF-Links enthalten koennten
PDF_PAGE_KEYWORDS = ("transparen", "report", "sourcing", "bericht", "origin")

_HREF_RE = re.compile(r'href=["\']([^"\']+)["\']')


def www_variante(start_url: str) -> str | None:
    """www-Variante einer Startseite, falls ein Rueckfall darauf sinnvoll ist.

    AENDERUNG [19.09.2026]: BH-11 des Fix-Plans vom 19.09.2026 — der
    Rueckfall hing vorher nur an "www." not in start_url. Bei Subdomains
    (shop.x.de -> www.shop.x.de) ist die www-Variante praktisch nie ein
    existierender Host. Deshalb nur fuer Hosts aus genau Name + Endung;
    Zweifelsfaelle (x.co.uk) bekommen keinen Rueckfall.
    """
    teile = urlparse(start_url)
    host = (teile.hostname or "").lower()
    if not host or host.startswith("www.") or host.count(".") != 1:
        return None
    return urlunparse(teile._replace(netloc=teile.netloc.replace(host, f"www.{host}", 1)))


def normalize_crawled_url(url: str) -> str:
    """Normalisiert URLs fuer crawled_urls-Dedup: https, kein www, kein trailing slash.

    Verhindert dass http://example.com/page und https://example.com/page
    und https://www.example.com/page als unterschiedliche URLs behandelt werden.

    AENDERUNG [25.08.2026]: F-32 des Fix-Plans — sauber parsen statt ersetzen.
    Root Cause: url.replace("http://", "https://") traf die Zeichenfolge an
    JEDER Position, also auch in Query-Parametern wie '?next=http://...'.
    Jetzt werden ausschliesslich Schema und Host normalisiert.
    """
    if not url:
        return ""
    try:
        p = urlparse(url.strip())
    except ValueError:
        return url.strip().rstrip("/")
    if not p.scheme and not p.netloc:
        # Relative Angabe — nichts zu normalisieren
        return url.strip().rstrip("/")

    schema = "https" if p.scheme in ("http", "https", "") else p.scheme
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    neu = urlunparse((schema, host, p.path, p.params, p.query, p.fragment))
    return neu.rstrip("/")


def _pdf_links_aus_markup(
    markup: str,
    page_url: str,
    domain_clean: str,
    crawled_urls: set,
    is_relevant_link_fn,
    score_link_fn,
) -> list[tuple[int, str]]:
    """Gemeinsamer Kern beider Discovery-Wege.

    Extrahiert href-Attribute, loest sie gegen page_url auf, filtert auf PDFs
    der eigenen Domain und bewertet sie.

    Returns: Liste von (score, url) Tupeln.
    """
    if not markup:
        return []

    results: list[tuple[int, str]] = []
    seen_paths: set[str] = set()

    for roh_href in _HREF_RE.findall(markup):
        if ".pdf" not in roh_href.lower():
            continue

        # urljoin behandelt absolute, protokollrelative, wurzelrelative und
        # dokumentrelative Formen korrekt.
        try:
            href = urljoin(page_url, roh_href)
        except ValueError:
            continue
        if not href.lower().startswith(("http://", "https://")):
            continue

        if not _url_path_is_pdf(href):
            continue

        # Dedup ueber Path (Query-Params ignorieren)
        pdf_path = urlparse(href).path.lower()
        if pdf_path in seen_paths:
            continue
        seen_paths.add(pdf_path)

        # Bereits gecrawlt?
        if normalize_crawled_url(href) in crawled_urls:
            continue

        if is_relevant_link_fn(href, domain_clean):
            results.append((score_link_fn(href, ""), href))

    return results


async def discover_pdf_links_http(
    page_url: str,
    domain_clean: str,
    crawled_urls: set,
    is_relevant_link_fn,
    score_link_fn,
) -> list[tuple[int, str]]:
    """Findet PDF-Links auf einer Seite via einfachem HTTP-Request.

    Ergaenzt crawl4ai's result.links — zuverlaessiger fuer statische HTML-Seiten.
    crawl4ai liefert result.links nicht immer vollstaendig (empirisch: 2 von 12
    PDFs auf flyingroasters.de/transparenzbericht).

    Args:
        page_url: URL der zu scannenden Seite
        domain_clean: Normalisierte Domain (ohne www.)
        crawled_urls: Set bereits gecrawlter (normalisierter) URLs
        is_relevant_link_fn: Filterfunktion (href, domain) -> bool
        score_link_fn: Scoring-Funktion (href, text) -> int

    Returns: Liste von (score, url) Tupeln fuer gefundene PDF-Links.
    """
    # AENDERUNG [19.09.2026]: BH-03 des Fix-Plans vom 19.09.2026 — asynchron
    # ueber net_utils statt requests.get.
    # Root Cause: Der synchrone Abruf folgte Redirects ohne Zielpruefung
    # (blindes SSRF-GET auf interne Adressen), las ohne Groessengrenze und
    # blockierte den Event-Loop des Crawls: bei 40 Shop-Links bis zu 40 x 15 s,
    # in denen weder DOMAIN_CRAWL_TIMEOUT noch der Abbruch greifen konnten.
    # Fehlerstatus (403/429 …) meldet fetch_limited_async als HTTPStatusError
    # und landet unten im Warn-Log — sichtbar wie bisher.
    try:
        roh = await fetch_limited_async(
            page_url, MAX_HTML_BYTES, timeout=15.0,
            headers={"User-Agent": "Mozilla/5.0 (compatible; CSCTS/1.0)"},
        )
        results = _pdf_links_aus_markup(
            roh.decode("utf-8", errors="replace"), page_url, domain_clean,
            crawled_urls, is_relevant_link_fn, score_link_fn,
        )
        if results:
            logger.info(
                f"[HTTP-Discovery] {len(results)} PDF-Links auf {page_url}"
            )
        return results
    except Exception as e:
        logger.warning(f"[HTTP-Discovery] Fehler bei {page_url}: {e}")
        return []


def extract_pdf_links_from_html(
    html_content: str,
    page_url: str,
    domain_clean: str,
    crawled_urls: set,
    is_relevant_link_fn,
    score_link_fn,
) -> list[tuple[int, str]]:
    """Extrahiert PDF-Links aus bereits geladenem HTML (crawl4ai result.html).

    Gleiche Logik wie discover_pdf_links_http(), aber ohne separaten
    HTTP-Request. Nutzt das bereits von crawl4ai geladene HTML, um
    Rate-Limiting zu vermeiden.

    # Root Cause: HTTP-Discovery machte separaten Request der durch Rate-Limiting
    # fehlschlug — nur 6 von 12 PDFs auf flyingroasters.de/transparenzbericht

    Args:
        html_content: Bereits geladenes HTML (z.B. crawl4ai result.html)
        page_url: URL der Seite (fuer relative URL-Aufloesung)
        domain_clean: Normalisierte Domain (ohne www.)
        crawled_urls: Set bereits gecrawlter (normalisierter) URLs
        is_relevant_link_fn: Filterfunktion (href, domain) -> bool
        score_link_fn: Scoring-Funktion (href, text) -> int

    Returns: Liste von (score, url) Tupeln fuer gefundene PDF-Links.
    """
    results = _pdf_links_aus_markup(
        html_content, page_url, domain_clean, crawled_urls,
        is_relevant_link_fn, score_link_fn,
    )
    if results:
        logger.info(
            f"[HTML-Discovery] {len(results)} PDF-Links in HTML von {page_url}"
        )
    return results
