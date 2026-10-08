"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Regressionstests fuer link_utils — URL-Aufloesung und
              Normalisierung (F-32 des Fix-Plans).
              Neue Datei; das Modul hatte zuvor 0 % Abdeckung.
"""
# AENDERUNG [25.08.2026]: Neue Datei zu F-32.

import httpx
import asyncio

import respx

from link_utils import (
    discover_pdf_links_http,
    extract_pdf_links_from_html,
    normalize_crawled_url,
)


def _alles_relevant(href, domain):
    return True


def _score(href, text=""):
    return 10


HTML_MIT_ALLEN_FORMEN = """
<html><body>
  <a href="https://example.com/absolut.pdf">absolut</a>
  <a href="//cdn.example.com/protokollrelativ.pdf">protokollrelativ</a>
  <a href="/wurzel.pdf">wurzelrelativ</a>
  <a href="berichte/dokument.pdf">dokumentrelativ</a>
  <a href="../eltern/alt.pdf">eltern-relativ</a>
  <a href="/keine-pdf.html">kein PDF</a>
</body></html>
"""


def _gefundene_urls(html, seite="https://example.com/transparenz/index.html"):
    treffer = extract_pdf_links_from_html(
        html, seite, "example.com", set(), _alles_relevant, _score
    )
    return sorted(url for _score_, url in treffer)


# ── F-32: URL-Aufloesung ────────────────────────────────────────────────────


def test_alle_link_formen_werden_absolut_aufgeloest():
    """Root Cause: Die Aufloesung war handgeschrieben und kannte nur zwei
    Faelle. Protokollrelative Links ('//cdn...') beginnen mit '/' und wurden zu
    'https://example.com//cdn.example.com/...' zusammengesetzt; dokumentrelative
    Links ohne fuehrenden Slash wurden schlicht uebersprungen — obwohl genau
    die in statischen Berichtsseiten haeufig sind."""
    urls = _gefundene_urls(HTML_MIT_ALLEN_FORMEN)
    assert "https://example.com/absolut.pdf" in urls
    assert "https://cdn.example.com/protokollrelativ.pdf" in urls
    assert "https://example.com/wurzel.pdf" in urls
    assert "https://example.com/transparenz/berichte/dokument.pdf" in urls
    assert "https://example.com/eltern/alt.pdf" in urls


def test_keine_kaputte_verkettung_bei_protokollrelativ():
    urls = _gefundene_urls(HTML_MIT_ALLEN_FORMEN)
    assert not any("//cdn.example.com" in u.replace("https://cdn", "") for u in urls)
    assert not any(u.count("example.com") > 1 for u in urls)


def test_nicht_pdf_links_werden_ignoriert():
    urls = _gefundene_urls(HTML_MIT_ALLEN_FORMEN)
    assert all(u.endswith(".pdf") for u in urls)


def test_dedup_ueber_pfad_ignoriert_query():
    html = """
      <a href="/bericht.pdf?t=1">a</a>
      <a href="/bericht.pdf?t=2">b</a>
      <a href="/anderer.pdf">c</a>
    """
    assert len(_gefundene_urls(html)) == 2


def test_bereits_gecrawlte_urls_werden_uebersprungen():
    bereits = {normalize_crawled_url("https://example.com/wurzel.pdf")}
    treffer = extract_pdf_links_from_html(
        HTML_MIT_ALLEN_FORMEN, "https://example.com/t/index.html",
        "example.com", bereits, _alles_relevant, _score,
    )
    assert all("wurzel.pdf" not in url for _s, url in treffer)


def test_leeres_markup():
    assert extract_pdf_links_from_html(
        "", "https://example.com/", "example.com", set(), _alles_relevant, _score
    ) == []


# ── F-32: beide Wege liefern dasselbe ───────────────────────────────────────


@respx.mock
def test_http_und_html_variante_stimmen_ueberein():
    """Root Cause: Beide Funktionen waren ab der href-Extraktion Zeile fuer
    Zeile identisch. Ein Fix an einer Stelle musste doppelt gemacht werden;
    wurde das vergessen, fanden die beiden Wege unterschiedliche PDF-Mengen."""
    seite = "https://example.com/transparenz/index.html"
    respx.get(seite).mock(
        return_value=httpx.Response(200, text=HTML_MIT_ALLEN_FORMEN)
    )
    # discover_pdf_links_http nutzt requests, nicht httpx — daher direkt
    # gegen dieselbe Kernfunktion pruefen.
    from link_utils import _pdf_links_aus_markup

    ueber_kern = sorted(
        u for _s, u in _pdf_links_aus_markup(
            HTML_MIT_ALLEN_FORMEN, seite, "example.com", set(),
            _alles_relevant, _score,
        )
    )
    assert ueber_kern == _gefundene_urls(HTML_MIT_ALLEN_FORMEN)


def test_http_variante_meldet_fehler_statt_zu_werfen():
    treffer = asyncio.run(discover_pdf_links_http(
        "https://nicht-erreichbar.invalid/x", "nicht-erreichbar.invalid",
        set(), _alles_relevant, _score,
    ))
    assert treffer == []


# ── BH-03 (19.09.2026): Abruf nur noch ueber net_utils ─────────────────────
# Root Cause: discover_pdf_links_http rief requests.get synchron auf —
# ohne SSRF-Pruefung (Redirects auf interne Ziele wurden verfolgt), ohne
# Groessengrenze und blockierend im Event-Loop des Crawls.


@respx.mock
def test_http_variante_findet_pdfs_ueber_den_abgesicherten_weg():
    seite = "http://8.8.8.8/transparenz/index.html"
    respx.get(seite).mock(return_value=httpx.Response(200, text=HTML_MIT_ALLEN_FORMEN))
    treffer = asyncio.run(discover_pdf_links_http(
        seite, "8.8.8.8", set(), _alles_relevant, _score,
    ))
    assert treffer, "keine PDF-Links gefunden"


def test_http_variante_ruft_keine_internen_ziele_ab():
    treffer = asyncio.run(discover_pdf_links_http(
        "http://127.0.0.1/admin", "127.0.0.1", set(), _alles_relevant, _score,
    ))
    assert treffer == []


def test_http_variante_ist_asynchron():
    """Ein synchroner Abruf blockiert den Crawl-Event-Loop; Timeout und
    Abbruch der Domain greifen dann nicht."""
    import inspect

    assert inspect.iscoroutinefunction(discover_pdf_links_http)


# ── F-32: normalize_crawled_url ─────────────────────────────────────────────


def test_schema_und_www_werden_normalisiert():
    assert normalize_crawled_url("http://example.com/a") == "https://example.com/a"
    assert normalize_crawled_url("https://www.example.com/a") == "https://example.com/a"
    assert normalize_crawled_url("https://example.com/a/") == "https://example.com/a"


def test_query_parameter_bleiben_unangetastet():
    """Root Cause: url.replace('http://', 'https://') traf die Zeichenfolge an
    jeder Position — also auch in Query-Parametern wie '?next=http://...'."""
    url = "https://example.com/a?next=http://intern.example/x"
    assert normalize_crawled_url(url).endswith("next=http://intern.example/x")


def test_www_im_pfad_bleibt_erhalten():
    url = "https://example.com/www.fremde-seite.de/bericht"
    assert "www.fremde-seite.de" in normalize_crawled_url(url)


def test_leere_eingabe():
    assert normalize_crawled_url("") == ""
