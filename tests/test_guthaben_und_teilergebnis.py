"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-08 — erschoepftes Guthaben loest keinen
              NameError aus, und Teil-Lots einer Domain gehen bei einer
              Ausnahme nicht verloren.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-08 des Fix-Plans vom 19.09.2026.
# Root Cause 1: llm_crawl._melde_guthaben_erschoepft erklaert
# `global _guthaben_zuletzt_gemeldet`, die Variable war aber nur in
# llm_crawl_parsing definiert. Die erste 402-Antwort warf einen NameError.
# Der Test test_meldung_ist_gedrosselt setzte das Attribut vorher selbst und
# verdeckte den Fehler.
# Root Cause 2: Der Lauf rettete partial_lots nur beim Timeout. Jede andere
# Ausnahme (etwa der NameError oben) verwarf alle bis dahin gefundenen Lots
# der Domain.

import asyncio
import importlib

import pytest

from database import get_db


def test_guthaben_meldung_im_frisch_geladenen_modul():
    import llm_crawl

    frisch = importlib.reload(llm_crawl)
    try:
        frisch._melde_guthaben_erschoepft("https://x.de/1", RuntimeError("requires more credits"))
    except NameError as exc:  # pragma: no cover — genau der Fehler von BH-08
        pytest.fail(f"NameError bei erschoepftem Guthaben: {exc}")
    assert frisch._guthaben_zuletzt_gemeldet > 0


@pytest.fixture
def roester_domain():
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_domains")
        conn.execute("DELETE FROM roaster_lot_raw")
        cur = conn.execute(
            "INSERT INTO roaster_domains (domain_url, crawled) VALUES ('teilroester.de', 0)")
        domain_id = cur.lastrowid
    yield domain_id
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_domains")
        conn.execute("DELETE FROM roaster_lot_raw")


@pytest.fixture
def importer_domain():
    with get_db() as conn:
        conn.execute("DELETE FROM importer_domains")
        conn.execute("DELETE FROM importer_lot_raw")
        cur = conn.execute(
            "INSERT INTO importer_domains (domain_url, crawled) VALUES ('teilimporter.de', 0)")
        domain_id = cur.lastrowid
    yield domain_id
    with get_db() as conn:
        conn.execute("DELETE FROM importer_domains")
        conn.execute("DELETE FROM importer_lot_raw")


def _anzahl(tabelle: str) -> int:
    with get_db() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {tabelle}").fetchone()[0]


def test_roester_teil_lots_ueberleben_eine_ausnahme(monkeypatch, roester_domain):
    import scraper_lauf

    async def crawl_mit_ausnahme(domain_url, cancel_check=None, partial_lots_out=None,
                                 seitenergebnis=None):
        partial_lots_out.append({
            "coffee_name": "Huila Supremo", "origin_country": "Colombia",
            "price_fob": 7.4, "report_year": 2024,
            "source_url": "https://teilroester.de/bericht",
        })
        raise RuntimeError("Anbieter antwortet nicht mehr")

    monkeypatch.setattr(scraper_lauf, "pruefe_modell", lambda m: None)
    monkeypatch.setattr(scraper_lauf, "crawl_domain_llm", crawl_mit_ausnahme)
    summary = asyncio.run(scraper_lauf.crawl_all_roasters_llm())

    assert _anzahl("roaster_lot_raw") == 1, "Teil-Lot ging mit der Ausnahme verloren"
    assert summary["total_lots"] == 1
    assert summary["domains_failed"] == 1
    with get_db() as conn:
        crawled = conn.execute("SELECT crawled FROM roaster_domains WHERE id = ?",
                               (roester_domain,)).fetchone()[0]
    assert crawled == 0, "Domain mit Ausnahme darf nicht als erledigt gelten"


def test_importer_teil_lots_ueberleben_eine_ausnahme(monkeypatch, importer_domain):
    import importer_lauf

    async def crawl_mit_ausnahme(domain_url, cancel_check=None, partial_lots_out=None,
                                 seitenergebnis=None):
        partial_lots_out.append({
            "coffee_name": "Colombia Huila", "origin": "Colombia",
            "lot_number": "L-1", "source_url": "https://teilimporter.de/spot",
            "source_type": "html",
        })
        raise RuntimeError("Anbieter antwortet nicht mehr")

    monkeypatch.setattr(importer_lauf, "pruefe_modell", lambda m: None)
    monkeypatch.setattr(importer_lauf, "crawl_domain_importer", crawl_mit_ausnahme)
    summary = asyncio.run(importer_lauf.crawl_all_importers_llm())

    assert _anzahl("importer_lot_raw") == 1, "Teil-Lot ging mit der Ausnahme verloren"
    assert summary["total_lots"] == 1
    assert summary["domains_failed"] == 1
