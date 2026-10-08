"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Tests fuer die LLM-Exporter-Recherche (Phase 3) — Domain-Auswahl,
              Link-Scoring, Report-URL-Sammlung und News-zu-Flow-Konvertierung.
              Alle Such- und LLM-Zugriffe sind gemockt.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 3

import asyncio

import llm_exporter_research as research
# AENDERUNG [25.08.2026]: F-56 — _search_all, _llm_json_call und die
# Quellenauswertung liegen jetzt in llm_exporter_sources. Gepatcht wird
# dort, wo die Funktion AUFGERUFEN wird; ein Patch auf den nach
# llm_exporter_research reimportierten Namen bliebe wirkungslos.
import llm_exporter_sources as sources
from llm_exporter_models import is_report_link, score_profile_link
from llm_exporter_research import (
    _collect_report_urls,
    _pick_official_domain,
    _select_profile_links,
)

# ── Domain-Auswahl ───────────────────────────────────────────────────────────


def test_pick_official_domain_prefers_name_match():
    results = [
        {"domain": "perfectdailygrind.com", "url": "http://a"},
        {"domain": "sucafina.com", "url": "http://b"},
        {"domain": "randomcoffee.example", "url": "http://c"},
    ]
    assert _pick_official_domain(results, "Sucafina") == "sucafina.com"


def test_pick_official_domain_skips_press_and_socials():
    results = [
        {"domain": "linkedin.com", "url": "http://a"},
        {"domain": "dailycoffeenews.com", "url": "http://b"},
    ]
    assert _pick_official_domain(results, "NKG") is None


# ── Link-Heuristiken ─────────────────────────────────────────────────────────


def test_score_profile_link():
    assert score_profile_link("https://x.com/about-us", "About us") > 0
    assert score_profile_link("https://x.com/sustainability", "") > 0
    assert score_profile_link("https://x.com/shop/espresso", "Buy") <= 0
    assert score_profile_link("https://x.com/contact", "") == -1


def test_is_report_link():
    assert is_report_link("https://x.com/sustainability-report-2024.pdf", "")
    assert is_report_link("https://x.com/files/doc.pdf", "Annual Report 2023")
    assert not is_report_link("https://x.com/report-2024", "Report")  # kein PDF
    assert not is_report_link("https://x.com/menu.pdf", "Lunch menu")


def test_select_profile_links_filters_and_ranks():
    links = {
        "internal": [
            {"href": "https://sucafina.com/about", "text": "About"},
            {"href": "https://sucafina.com/contact", "text": "Contact"},
            {"href": "https://other.com/about", "text": "About"},  # fremde Domain
            {"href": "https://sucafina.com/sustainability", "text": "Impact"},
            {"href": "https://sucafina.com/about", "text": "About"},  # Duplikat
        ]
    }
    selected = _select_profile_links(links, "sucafina.com")
    assert "https://sucafina.com/about" in selected
    assert "https://sucafina.com/sustainability" in selected
    assert all("other.com" not in u and "/contact" not in u for u in selected)


def test_collect_report_urls_dedup_and_cap():
    search_results = [
        {"url": "https://x.com/sustainability-report.pdf", "title": "Report"},
        {"url": "https://x.com/page", "title": "Nicht-PDF"},
    ]
    links = {
        "internal": [
            {"href": "https://x.com/annual-report-2023.pdf", "text": ""},
            {"href": "https://x.com/sustainability-report.pdf", "text": ""},  # dup
        ],
        "external": [],
    }
    urls = _collect_report_urls(search_results, links)
    assert len(urls) == 2
    assert len(urls) <= research.MAX_REPORT_PDFS


# ── News -> LLM-Flows ────────────────────────────────────────────────────────


def test_research_news_converts_volume_items_to_flows(monkeypatch):
    fixture_items = {
        "items": [
            {
                "title": "NKG verschifft 5000 t aus Brasilien",
                "url": "https://news.example/deal",
                "published_date": "2025-03-10",
                "summary": "Grosser Deal.",
                "origin_country": "Brazil",
                "destination_country": "Germany",
                "volume_kg": 5000000.0,
                "period": "2025-03",
            },
            {
                # Ohne Volumen -> nur News-Report, kein Flow
                "title": "NKG eroeffnet Buero",
                "url": "https://news.example/office",
                "published_date": "2025-01-01",
                "summary": "Neues Buero.",
            },
        ]
    }

    monkeypatch.setattr(sources, "_search_all", lambda q, g: [{"title": "t", "url": "u", "snippet": "s"}])

    async def fake_llm(instruction, content, url):
        return fixture_items

    monkeypatch.setattr(sources, "_llm_json_call", fake_llm)

    class FakeConfig:
        provider = "openrouter/test-model"

    monkeypatch.setattr(sources, "_build_llm_config", lambda: FakeConfig())

    reports, flows, verworfen = asyncio.run(sources._research_news("NKG"))

    assert len(reports) == 2
    assert all(r["report_type"] == "news" for r in reports)
    assert len(flows) == 1
    assert verworfen == {}
    flow = flows[0]
    assert flow.source == "llm"
    assert flow.origin_country == "Brazil"
    assert flow.destination_country == "Germany"
    assert flow.period == "2025-03"
    assert flow.period_type == "month"
    assert flow.volume_kg == 5000000.0


def test_research_news_without_search_api(monkeypatch):
    def raise_runtime(q, g):
        raise RuntimeError("Keine Such-API")

    monkeypatch.setattr(sources, "_search_all", raise_runtime)
    reports, flows, verworfen = asyncio.run(sources._research_news("NKG"))
    assert reports == []
    assert flows == []
    assert verworfen == {}


# AENDERUNG [30.08.2026]: Plausibilitaets- und Formatpruefungen der LLM-Flows.
def _news_umgebung(monkeypatch, items: list[dict]):
    """Mockt Suche, LLM-Call und Modell-Config fuer _research_news."""
    monkeypatch.setattr(
        sources, "_search_all",
        lambda q, g: [{"title": "t", "url": "u", "snippet": "s"}],
    )

    async def fake_llm(instruction, content, url):
        return {"items": items}

    monkeypatch.setattr(sources, "_llm_json_call", fake_llm)

    class FakeConfig:
        provider = "openrouter/test-model"

    monkeypatch.setattr(sources, "_build_llm_config", lambda: FakeConfig())


def test_research_news_verwirft_unplausibles_volumen(monkeypatch):
    _news_umgebung(monkeypatch, [{
        "title": "Rekordexport", "url": "https://news.example/rekord",
        "published_date": "2025-03-10", "origin_country": "Brazil",
        "volume_kg": 3_000_000_000.0, "period": "2025",
    }])
    reports, flows, verworfen = asyncio.run(sources._research_news("ECOM"))
    assert flows == []
    assert verworfen == {"volume_unplausibel": 1}
    assert len(reports) == 1  # die News selbst bleibt erhalten


def test_research_news_verwirft_kaputtes_periodenformat(monkeypatch):
    _news_umgebung(monkeypatch, [{
        "title": "Deal", "url": "https://news.example/deal",
        "published_date": "irgendwann", "origin_country": "Brazil",
        "volume_kg": 5000.0, "period": "2023/05",
    }])
    reports, flows, verworfen = asyncio.run(sources._research_news("NKG"))
    assert flows == []
    assert verworfen == {"period_format": 1}


# AENDERUNG [30.08.2026]: Fortschritt zaehlt ABGEARBEITETE Gruppen — auch
# fehlgeschlagene. Vorher stand groups_done bei jedem Fehler still.
def test_groups_done_zaehlt_auch_fehlgeschlagene_gruppen(monkeypatch):
    monkeypatch.setattr(research, "pruefe_modell", lambda m: None)

    async def kaputt(group, job_id=None, cancel_check=None):
        raise RuntimeError("absichtlich kaputt")

    monkeypatch.setattr(research, "research_exporter_group", kaputt)
    summary = asyncio.run(research.research_all_exporters(only_group="TestGrp"))
    assert summary["groups_total"] == 1
    assert summary["groups_done"] == 1
    assert any("absichtlich kaputt" in e for e in summary["errors"])


# AENDERUNG [30.08.2026]: Domain gefunden, aber keine Seite crawlebar — das
# war bisher unsichtbar (kein Profil UND kein Fehler im Summary).
def test_domain_ohne_crawlebare_seite_meldet_fehler(monkeypatch):
    monkeypatch.setattr(
        research, "_search_all",
        lambda queries, group: [
            {"domain": "sucafina.com", "url": "https://sucafina.com"}
        ],
    )

    class FakeCrawler:
        def __init__(self, config=None):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(research, "AsyncWebCrawler", FakeCrawler)

    async def leerer_crawl(crawler, url):
        return "", {}

    monkeypatch.setattr(research, "_crawl_markdown", leerer_crawl)

    async def keine_news(group):
        return [], [], {}

    monkeypatch.setattr(research, "_research_news", keine_news)

    class FakeConfig:
        provider = "openrouter/test-model"

    monkeypatch.setattr(research, "_build_llm_config", lambda: FakeConfig())

    summary = asyncio.run(research.research_exporter_group("Sucafina"))
    assert summary["profile_saved"] is False
    assert any("keine Seite crawlebar" in e for e in summary["errors"])


def test_research_news_filtert_source_url_ohne_http(monkeypatch):
    _news_umgebung(monkeypatch, [{
        "title": "Deal", "url": "javascript:alert(1)",
        "published_date": "2025-03-10", "origin_country": "Brazil",
        "volume_kg": 5000.0, "period": "2025-03",
    }])
    reports, flows, verworfen = asyncio.run(sources._research_news("NKG"))
    assert len(flows) == 1
    assert flows[0].source_url is None
    assert verworfen == {}


# AENDERUNG [19.09.2026]: BH-27 des Fix-Plans vom 19.09.2026.
# Root Cause: Ohne Namenstreffer gewann das bestplatzierte Nicht-Presse-
# Ergebnis, und "Olam/ofi" wurde nur an Leerzeichen/Bindestrichen getrennt.
# In den Profilen standen so Schluter -> covoyacoffee.com und reddit.com,
# Olam/ofi -> covoyacoffee.com.


def test_ohne_namenstreffer_keine_domain():
    results = [{"domain": "covoyacoffee.com"}, {"domain": "reddit.com"}]
    assert _pick_official_domain(results, "Schluter") is None


def test_gruppenname_mit_schraegstrich():
    results = [{"domain": "covoyacoffee.com"}, {"domain": "ofi.com"}]
    assert _pick_official_domain(results, "Olam/ofi") == "ofi.com"


def test_reddit_ist_keine_firmendomain():
    assert _pick_official_domain([{"domain": "reddit.com"}], "Reddit Coffee") is None
