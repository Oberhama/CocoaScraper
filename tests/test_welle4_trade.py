"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-38 (Welle 4 des Fix-Plans vom 19.09.2026) —
              Trade-Kleinbefunde: Zielmarker, doppelte News-Flows,
              Alias-Reihenfolge, Summen je Periodentyp.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-38 des Fix-Plans vom 19.09.2026.

import asyncio

import pytest

import llm_exporter_sources as sources
from trade_models import DESTINATION_ALL, DESTINATION_UNKNOWN, normalisiere_ziel


@pytest.mark.parametrize("roh", ["", None, "Unknown Country", "N/A", "Others",
                                 "not specified", "-", "unbekannt"])
def test_platzhalter_ziele(roh):
    assert normalisiere_ziel(roh, DESTINATION_UNKNOWN) == DESTINATION_UNKNOWN
    assert normalisiere_ziel(roh, DESTINATION_ALL) == DESTINATION_ALL


def test_echtes_ziel_wird_normalisiert():
    assert normalisiere_ziel("Deutschland", DESTINATION_UNKNOWN) == "Germany"


def test_doppelte_news_meldung_zaehlt_einmal(monkeypatch):
    meldung = {"title": "NKG 5000 t", "url": "https://n.example/a", "published_date": "2025-03-10",
               "origin_country": "Brazil", "destination_country": "Germany",
               "volume_kg": 5_000_000.0, "period": "2025-03"}
    items = {"items": [meldung, {**meldung, "url": "https://n.example/b"},
                       {**meldung, "destination_country": "Unknown Country"}]}
    monkeypatch.setattr(sources, "_search_all", lambda q, g: [{"title": "t"}])

    async def fake_llm(*a):
        return items

    monkeypatch.setattr(sources, "_llm_json_call", fake_llm)
    monkeypatch.setattr(sources, "_build_llm_config",
                        lambda: type("C", (), {"provider": "x/y"})())
    _, flows, verworfen = asyncio.run(sources._research_news("NKG"))
    assert [f.destination_country for f in flows] == ["Germany", DESTINATION_ALL]
    assert verworfen == {"doppelte_meldung": 1}


def test_exakter_treffer_schlaegt_frueheren_alias():
    from trade_matching import match_exporter_name
    zeilen = [
        {"id": 1, "subsidiary_name": "Olam Food Ingredients", "parent_importer": "OFI",
         "alias_brands": "Volcafe Trading"},
        {"id": 2, "subsidiary_name": "Volcafe Trading", "parent_importer": "ED&F Man",
         "alias_brands": ""},
    ]
    treffer = match_exporter_name("Volcafe Trading", zeilen)
    assert (treffer.exporter_group, treffer.method) == ("ED&F Man", "exact")


def test_alias_bleibt_wenn_kein_exakter_treffer():
    from trade_matching import match_exporter_name
    zeilen = [{"id": 1, "subsidiary_name": "Olam", "parent_importer": "OFI",
               "alias_brands": "Outspan"}]
    assert match_exporter_name("Outspan Brasil", zeilen).method == "alias"


def test_drilldown_trennt_jahres_und_monatswerte():
    from database import get_db
    from routes_trade import trade_exporter_detail
    from trade_models import ExporterMatch, TradeFlowRecord
    from trade_persistence import upsert_exporter_flows

    gruppe = "PeriodenTest"
    match = ExporterMatch(exporter_group=gruppe, mapping_id=None, method="manual", score=100.0)
    flows = [TradeFlowRecord(exporter_name_source=gruppe, source="llm", origin_country="Brazil",
                             destination_country="ALL", period=p, period_type=t, volume_kg=v)
             for p, t, v in (("2024", "year", 1000.0), ("2024-05", "month", 100.0))]
    with get_db() as conn:
        conn.execute("DELETE FROM exporter_trade_flow WHERE exporter_group = ?", (gruppe,))
        conn.execute("DELETE FROM exporter_mapping WHERE parent_importer = ?", (gruppe,))
        conn.execute("INSERT INTO exporter_mapping (subsidiary_name, parent_importer, "
                     "alias_brands, country) VALUES (?, ?, '', 'Brazil')", (gruppe, gruppe))
        upsert_exporter_flows(conn, [(f, match) for f in flows])
    try:
        zeilen = trade_exporter_detail(group=gruppe)["totals_by_source"]
        assert sorted((z["period_type"], z["volume_kg"]) for z in zeilen) == [
            ("month", 100.0), ("year", 1000.0)]
    finally:
        with get_db() as conn:
            conn.execute("DELETE FROM exporter_trade_flow WHERE exporter_group = ?", (gruppe,))
            conn.execute("DELETE FROM exporter_mapping WHERE parent_importer = ?", (gruppe,))


def test_migration_bereinigt_trade_altlasten():
    from database import get_db
    from db_migrations_trade import _trade_altlasten_bereinigen

    def flow(ziel, quelle, menge, periode):
        return ("AltTest", quelle, "Brazil", "", ziel, periode, "year", "", menge)

    with get_db() as conn:
        conn.execute("DELETE FROM exporter_trade_flow WHERE exporter_group = 'AltTest'")
        conn.executemany(
            "INSERT INTO exporter_trade_flow (exporter_group, source, origin_country, "
            "origin_region, destination_country, period, period_type, species, volume_kg) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [flow("ALL", "llm", 3e9, "2026"), flow("ALL", "llm", 5e6, "2025"),
             flow("Unknown Country", "trase", 1000.0, "2023")])
        _trade_altlasten_bereinigen(conn)
        _trade_altlasten_bereinigen(conn)  # idempotent
        zeilen = sorted(tuple(z) for z in conn.execute(
            "SELECT source, destination_country, volume_kg FROM exporter_trade_flow "
            "WHERE exporter_group = 'AltTest'").fetchall())
        conn.execute("DELETE FROM exporter_trade_flow WHERE exporter_group = 'AltTest'")
    assert zeilen == [("llm", "ALL", 5e6), ("trase", "UNKNOWN", 1000.0)]
