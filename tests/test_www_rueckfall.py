"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-11 — der www-Rueckfall ersetzt keine
              funktionierende Startseite mehr.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-11 des Fix-Plans vom 19.09.2026.
# Root Cause: Der Rueckfall lief, sobald die Startseite KEINE LOTS hatte —
# der Normalfall einer Startseite. Er crawlte dann https://www.<domain> und
# setzte start_url darauf, auch wenn dieser Host nicht existierte; die
# Link-Discovery lief danach ins Leere. Bei Subdomains (shop.x.de ->
# www.shop.x.de) war er immer falsch. Beleg: 16 crawl_error-Eintraege fuer
# www-Varianten, deren Startseite ohne www fehlerfrei war.

import asyncio

import pytest

from link_utils import www_variante


@pytest.mark.parametrize("start, erwartet", [
    ("https://roastmarket.de", "https://www.roastmarket.de"),
    ("https://roastmarket.de/", "https://www.roastmarket.de/"),
    ("https://www.roastmarket.de", None),
    ("https://shop.coffeeness.de", None),
    ("https://ir.caravela.coffee", None),
    ("https://example.co.uk", None),  # im Zweifel kein Rueckfall
])
def test_www_variante(start, erwartet):
    assert www_variante(start) == erwartet


class _FakeCrawler:
    def __init__(self, *a, **kw):
        self.aufrufe = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def arun(self, url, config=None):
        self.aufrufe.append(url)

        class _Ergebnis:
            success = False
            error_message = "kein Netz im Test"
            links = {}
            html = ""
        return _Ergebnis()


def _crawl(monkeypatch, startseite_erfolgreich: bool, www_erfolgreich: bool):
    import llm_scraper

    aufgerufen = []
    crawler = _FakeCrawler()

    async def fake_single_page(crawler_, url, config, entity, fallback=None,
                               link_score=0, seitenergebnis=None, **kw):
        aufgerufen.append(url)
        ok = www_erfolgreich if "://www." in url else startseite_erfolgreich
        if seitenergebnis is not None:
            if ok:
                seitenergebnis.zaehle()
            else:
                seitenergebnis.verwirf("crawl_error")
        return [], None, {}, ""

    monkeypatch.setattr(llm_scraper, "_build_extraction_strategy", lambda **kw: None)
    monkeypatch.setattr(llm_scraper, "_build_crawl_config", lambda strategie: None)
    monkeypatch.setattr(llm_scraper, "AsyncWebCrawler", lambda *a, **kw: crawler)
    monkeypatch.setattr(llm_scraper, "_crawl_single_page", fake_single_page)
    asyncio.run(llm_scraper.crawl_domain_llm("roastmarket.de"))
    return aufgerufen, crawler.aufrufe


def test_funktionierende_startseite_ohne_lots_loest_keinen_rueckfall_aus(monkeypatch):
    seiten, _ = _crawl(monkeypatch, startseite_erfolgreich=True, www_erfolgreich=True)
    assert not any("://www." in u for u in seiten), seiten


def test_gescheiterte_startseite_versucht_www(monkeypatch):
    seiten, link_abrufe = _crawl(monkeypatch, startseite_erfolgreich=False,
                                 www_erfolgreich=True)
    assert "https://www.roastmarket.de" in seiten
    assert link_abrufe and all("://www." in u for u in link_abrufe), link_abrufe


def test_gescheiterte_www_variante_wird_nicht_uebernommen(monkeypatch):
    seiten, link_abrufe = _crawl(monkeypatch, startseite_erfolgreich=False,
                                 www_erfolgreich=False)
    assert "https://www.roastmarket.de" in seiten
    assert link_abrufe and not any("://www." in u for u in link_abrufe), link_abrufe


def test_importer_crawl_nutzt_dieselbe_regel():
    """Beide Crawler muessen dieselbe Regel nutzen, sonst driften sie."""
    import inspect

    import llm_importer

    quelle = inspect.getsource(llm_importer.crawl_domain_importer)
    assert "www_variante(start_url)" in quelle
    assert '"www." not in start_url' not in quelle
