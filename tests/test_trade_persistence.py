"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Tests fuer trade_persistence — UPSERT-Idempotenz, Preisableitung,
              Regions-Konvention und die background_jobs-CHECK-Migration.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 1

import sqlite3

import database
from database import get_db
from trade_models import (
    CountryFlowRecord,
    ExporterMatch,
    IcoPriceRecord,
    TradeFlowRecord,
    cents_lb_to_usd_kg,
    derive_price_usd_per_kg,
)
from trade_persistence import (
    upsert_country_flows,
    upsert_exporter_flows,
    upsert_ico_prices,
)


def _sample_flow(volume=1000.0, value=5000.0) -> TradeFlowRecord:
    return TradeFlowRecord(
        exporter_name_source="STOCKLER LTDA",
        source="trase",
        origin_country="Brazil",
        origin_region="Minas Gerais",
        destination_country="Germany",
        period="2023",
        period_type="year",
        volume_kg=volume,
        value_usd=value,
        source_url="http://example.test/data.csv",
    )


def _sample_match() -> ExporterMatch:
    return ExporterMatch(
        exporter_group="NKG", mapping_id=None, method="fuzzy", score=95.0
    )


def test_upsert_exporter_flow_idempotent():
    """Zweimal gleicher Record -> genau eine Zeile, Werte aktualisiert."""
    with get_db() as conn:
        conn.execute("DELETE FROM exporter_trade_flow")
        upsert_exporter_flows(conn, [(_sample_flow(), _sample_match())])
        upsert_exporter_flows(conn, [(_sample_flow(volume=2000.0), _sample_match())])
        rows = conn.execute(
            "SELECT volume_kg, price_usd_per_kg FROM exporter_trade_flow"
        ).fetchall()
    assert len(rows) == 1
    assert rows[0]["volume_kg"] == 2000.0
    # Preis wurde aus den NEUEN Werten abgeleitet: 5000/2000 = 2.5
    assert rows[0]["price_usd_per_kg"] == 2.5


def test_upsert_exporter_flow_region_distinct():
    """Unterschiedliche origin_region -> getrennte Zeilen (Teil des Keys)."""
    flow_a = _sample_flow()
    flow_b = _sample_flow()
    flow_b.origin_region = ""
    with get_db() as conn:
        conn.execute("DELETE FROM exporter_trade_flow")
        upsert_exporter_flows(conn, [(flow_a, _sample_match()), (flow_b, _sample_match())])
        count = conn.execute("SELECT COUNT(*) FROM exporter_trade_flow").fetchone()[0]
    assert count == 2


def test_price_derivation_rules():
    """USD/kg nur wenn beide Werte vorhanden und Volumen > 0."""
    assert derive_price_usd_per_kg(5000.0, 1000.0) == 5.0
    assert derive_price_usd_per_kg(None, 1000.0) is None
    assert derive_price_usd_per_kg(5000.0, None) is None
    assert derive_price_usd_per_kg(5000.0, 0.0) is None


def test_cents_lb_conversion():
    """100 US-Cents/lb = 1 USD/lb = ~2.2046 USD/kg."""
    assert abs(cents_lb_to_usd_kg(100.0) - 2.2046) < 0.001


def test_upsert_country_flow_idempotent():
    rec = CountryFlowRecord(
        reporter_country="Brazil",
        partner_country="Germany",
        flow="export",
        period="2023",
        period_type="year",
        volume_kg=1_000_000.0,
        value_usd=4_000_000.0,
    )
    with get_db() as conn:
        conn.execute("DELETE FROM country_trade_flow")
        upsert_country_flows(conn, [rec])
        upsert_country_flows(conn, [rec])
        rows = conn.execute(
            "SELECT price_usd_per_kg FROM country_trade_flow"
        ).fetchall()
    assert len(rows) == 1
    assert rows[0]["price_usd_per_kg"] == 4.0


def test_upsert_ico_prices_idempotent_and_derived():
    rec = IcoPriceRecord(
        indicator="composite", period="2025-01", price_us_cents_lb=310.12
    )
    with get_db() as conn:
        conn.execute("DELETE FROM ico_indicator_price")
        upsert_ico_prices(conn, [rec])
        upsert_ico_prices(conn, [rec])
        rows = conn.execute(
            "SELECT price_usd_per_kg FROM ico_indicator_price"
        ).fetchall()
    assert len(rows) == 1
    assert abs(rows[0]["price_usd_per_kg"] - (310.12 / 100.0 / 0.453592)) < 0.001


# AENDERUNG 10.06.2026: Tests fuer die species-Spalte (Teil des UPSERT-Keys)

def test_upsert_exporter_flow_species_distinct():
    """Unterschiedliche species -> getrennte Zeilen (Teil des Keys)."""
    flow_a = _sample_flow()
    flow_a.species = "Arabica"
    flow_b = _sample_flow()
    flow_b.species = ""
    with get_db() as conn:
        conn.execute("DELETE FROM exporter_trade_flow")
        upsert_exporter_flows(
            conn, [(flow_a, _sample_match()), (flow_b, _sample_match())]
        )
        rows = conn.execute(
            "SELECT species FROM exporter_trade_flow ORDER BY species"
        ).fetchall()
    assert [r["species"] for r in rows] == ["", "Arabica"]


def test_upsert_country_flow_species_distinct():
    """CECAFE-Tipo: gleiche Periode, verschiedene Arten -> getrennte Zeilen."""
    base = dict(
        reporter_country="Brazil",
        partner_country="ALL",
        flow="export",
        period="2026-01",
        period_type="month",
    )
    rec_a = CountryFlowRecord(**base, species="Arabica", volume_kg=100.0)
    rec_b = CountryFlowRecord(**base, species="Robusta", volume_kg=50.0)
    with get_db() as conn:
        conn.execute("DELETE FROM country_trade_flow")
        upsert_country_flows(conn, [rec_a, rec_b])
        upsert_country_flows(conn, [rec_a, rec_b])  # Idempotenz
        rows = conn.execute(
            "SELECT species, volume_kg FROM country_trade_flow ORDER BY species"
        ).fetchall()
    assert len(rows) == 2
    assert rows[0]["species"] == "Arabica"
    assert rows[1]["species"] == "Robusta"


def test_trade_species_migration(tmp_path):
    """Alt-Tabellen ohne species werden rebuilt; Daten bleiben erhalten."""
    db_file = str(tmp_path / "old_species.db")
    conn = sqlite3.connect(db_file)
    conn.execute(
        """CREATE TABLE country_trade_flow (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reporter_country TEXT NOT NULL,
            partner_country TEXT NOT NULL,
            flow TEXT NOT NULL CHECK(flow IN ('export','import')),
            hs_code TEXT NOT NULL,
            period TEXT NOT NULL,
            period_type TEXT NOT NULL CHECK(period_type IN ('year','month')),
            volume_kg REAL,
            value_usd REAL,
            price_usd_per_kg REAL,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            UNIQUE(reporter_country, partner_country, flow, hs_code, period)
        )"""
    )
    conn.execute(
        "INSERT INTO country_trade_flow (reporter_country, partner_country, "
        "flow, hs_code, period, period_type, volume_kg) "
        "VALUES ('Brazil','Germany','export','0901','2023','year',1000.0)"
    )
    conn.commit()
    conn.close()

    original_path = database.DB_PATH
    try:
        database.DB_PATH = db_file
        database.init_db()
        conn = sqlite3.connect(db_file)
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(country_trade_flow)").fetchall()}
        assert "species" in cols
        rows = conn.execute(
            "SELECT reporter_country, volume_kg, species FROM country_trade_flow"
        ).fetchall()
        assert rows == [("Brazil", 1000.0, "")]
        # Gleiche Periode mit Art jetzt zusaetzlich einfuegbar
        conn.execute(
            "INSERT INTO country_trade_flow (reporter_country, partner_country, "
            "flow, hs_code, period, period_type, species, volume_kg) "
            "VALUES ('Brazil','Germany','export','0901','2023','year','Arabica',400.0)"
        )
        conn.close()
    finally:
        database.DB_PATH = original_path


# AENDERUNG 10.06.2026: Migration des source-CHECK auf 'ucda'
def test_trade_source_ucda_migration(tmp_path):
    """Alt-DB mit species aber ohne 'ucda'-CHECK wird rebuilt; danach
    sind UCDA-Flows einfuegbar und Bestandsdaten bleiben erhalten."""
    db_file = str(tmp_path / "old_source.db")
    conn = sqlite3.connect(db_file)
    # Tabelle MIT species, aber source-CHECK OHNE 'ucda' (Zustand nach der
    # species-Migration, vor der ucda-Migration)
    conn.execute(
        """CREATE TABLE exporter_trade_flow (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exporter_group TEXT NOT NULL,
            exporter_name_source TEXT,
            mapping_id INTEGER,
            source TEXT NOT NULL CHECK(source IN ('trase','cecafe','llm')),
            origin_country TEXT NOT NULL,
            origin_region TEXT NOT NULL DEFAULT '',
            destination_country TEXT NOT NULL,
            period TEXT NOT NULL,
            period_type TEXT NOT NULL CHECK(period_type IN ('year','month')),
            species TEXT NOT NULL DEFAULT '',
            volume_kg REAL,
            value_usd REAL,
            price_usd_per_kg REAL,
            match_method TEXT CHECK(match_method IN ('exact','alias','fuzzy','manual')),
            match_score REAL,
            source_url TEXT,
            source_detail TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            UNIQUE(exporter_group, source, origin_country, origin_region,
                   destination_country, period, species)
        )"""
    )
    conn.execute(
        "INSERT INTO exporter_trade_flow (exporter_group, source, "
        "origin_country, destination_country, period, period_type, volume_kg) "
        "VALUES ('NKG','trase','Brazil','Germany','2023','year',1000.0)"
    )
    conn.commit()
    conn.close()

    original_path = database.DB_PATH
    try:
        database.DB_PATH = db_file
        database.init_db()
        conn = sqlite3.connect(db_file)
        ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='exporter_trade_flow'"
        ).fetchone()[0]
        assert "'ucda'" in ddl
        rows = conn.execute(
            "SELECT exporter_group, volume_kg FROM exporter_trade_flow"
        ).fetchall()
        assert rows == [("NKG", 1000.0)]
        # UCDA-Flow jetzt einfuegbar
        conn.execute(
            "INSERT INTO exporter_trade_flow (exporter_group, source, "
            "origin_country, destination_country, period, period_type, "
            "species, volume_kg) VALUES "
            "('NKG','ucda','Uganda','ALL','2025-06','month','Robusta',60000.0)"
        )
        conn.close()
    finally:
        database.DB_PATH = original_path


def test_background_jobs_check_migration(tmp_path):
    """Alt-DB mit 3-Werte-CHECK wird rebuilt; Daten bleiben erhalten."""
    db_file = str(tmp_path / "old_check.db")
    conn = sqlite3.connect(db_file)
    conn.execute(
        """CREATE TABLE background_jobs (
            job_id TEXT PRIMARY KEY,
            job_type TEXT NOT NULL CHECK(job_type IN
                ('roaster_crawl','importer_crawl','domain_review')),
            status TEXT NOT NULL CHECK(status IN
                ('running','completed','cancelled','error')),
            started_at TEXT NOT NULL,
            completed_at TEXT,
            progress_json TEXT,
            error_message TEXT
        )"""
    )
    conn.execute(
        "INSERT INTO background_jobs VALUES "
        "('alt1','roaster_crawl','completed','2026-01-01',NULL,NULL,NULL)"
    )
    conn.commit()
    conn.close()

    original_path = database.DB_PATH
    try:
        database.DB_PATH = db_file
        database.init_db()
        conn = sqlite3.connect(db_file)
        ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='background_jobs'"
        ).fetchone()[0]
        assert "trade_fetch" in ddl
        assert "exporter_research" in ddl
        rows = conn.execute(
            "SELECT job_id, job_type FROM background_jobs"
        ).fetchall()
        assert rows == [("alt1", "roaster_crawl")]
        # Neuer Job-Typ jetzt einfuegbar
        conn.execute(
            "INSERT INTO background_jobs (job_id, job_type, status, started_at) "
            "VALUES ('neu1','trade_fetch','running','2026-06-10')"
        )
        conn.close()
    finally:
        database.DB_PATH = original_path


# AENDERUNG [25.08.2026]: F-04 des Fix-Plans — URLs aus LLM-Antworten werden
# im Trade-Drilldown als Links gerendert und muessen daher schon beim
# Speichern ein http(s)-Schema tragen.
def test_profil_website_ohne_http_schema_wird_verworfen():
    from trade_persistence import save_exporter_profile

    with get_db() as conn:
        conn.execute("DELETE FROM exporter_profile WHERE exporter_group = 'F04Gruppe'")
        save_exporter_profile(
            conn, "F04Gruppe",
            {"website": "javascript:alert(1)", "summary": "x"},
            job_id=None, sources=[], model="test",
        )
        website = conn.execute(
            "SELECT website FROM exporter_profile WHERE exporter_group = 'F04Gruppe'"
        ).fetchone()[0]
    assert website is None


def test_profil_website_mit_http_schema_bleibt_erhalten():
    from trade_persistence import save_exporter_profile

    with get_db() as conn:
        conn.execute("DELETE FROM exporter_profile WHERE exporter_group = 'F04Gut'")
        save_exporter_profile(
            conn, "F04Gut",
            {"website": "https://example.com", "summary": "x"},
            job_id=None, sources=[], model="test",
        )
        website = conn.execute(
            "SELECT website FROM exporter_profile WHERE exporter_group = 'F04Gut'"
        ).fetchone()[0]
    assert website == "https://example.com"


def test_report_ohne_http_schema_wird_nicht_gespeichert():
    from trade_persistence import upsert_exporter_reports

    with get_db() as conn:
        conn.execute("DELETE FROM exporter_report WHERE exporter_group = 'F04Gruppe'")
        ergebnis = upsert_exporter_reports(conn, "F04Gruppe", [
            {"url": "javascript:alert(1)", "report_type": "news",
             "parse_status": "found"},
            {"url": "https://example.com/bericht.pdf", "report_type": "news",
             "parse_status": "found"},
        ])
        urls = [r[0] for r in conn.execute(
            "SELECT url FROM exporter_report WHERE exporter_group = 'F04Gruppe'")]
    assert ergebnis["upserted"] == 1
    assert ergebnis["verworfen"] == {"url_ohne_http": 1}
    assert urls == ["https://example.com/bericht.pdf"]


# AENDERUNG [30.08.2026]: Ein fehlgeschlagener Re-Parse darf einen bereits
# erfolgreich geparsten Bericht nicht mit NULL ueberschreiben.
def test_failed_reparse_zerstoert_geparsten_bericht_nicht():
    from trade_persistence import upsert_exporter_reports

    url = "https://example.com/report.pdf"
    geparst = {
        "url": url, "report_type": "sustainability_report",
        "title": "Nachhaltigkeitsbericht 2024", "summary": "Kernaussagen ...",
        "findings": [{"volume_kg": 1000}], "parse_status": "parsed",
        "model": "test-modell",
    }
    with get_db() as conn:
        conn.execute("DELETE FROM exporter_report WHERE exporter_group = 'ReparseGrp'")
        upsert_exporter_reports(conn, "ReparseGrp", [geparst])

        # 1) failed-Nachschub (nur url + status, wie _research_reports im
        #    Fehlerfall liefert) — Zeile bleibt unveraendert.
        ergebnis = upsert_exporter_reports(conn, "ReparseGrp", [
            {"url": url, "parse_status": "failed"},
        ])
        zeile = conn.execute(
            "SELECT title, summary, findings_json, parse_status, model"
            " FROM exporter_report WHERE exporter_group = 'ReparseGrp'"
        ).fetchone()
    assert ergebnis["upserted"] == 0
    assert ergebnis["verworfen"] == {"failed_ueberschreibt_parsed_nicht": 1}
    assert zeile["title"] == "Nachhaltigkeitsbericht 2024"
    assert zeile["summary"] == "Kernaussagen ..."
    assert zeile["findings_json"] is not None
    assert zeile["parse_status"] == "parsed"
    assert zeile["model"] == "test-modell"


def test_neuer_parsed_stand_ueberschreibt_regulaer():
    from trade_persistence import upsert_exporter_reports

    url = "https://example.com/report2.pdf"
    with get_db() as conn:
        conn.execute("DELETE FROM exporter_report WHERE exporter_group = 'ReparseGrp2'")
        upsert_exporter_reports(conn, "ReparseGrp2", [
            {"url": url, "parse_status": "parsed", "title": "Alt"},
        ])
        ergebnis = upsert_exporter_reports(conn, "ReparseGrp2", [
            {"url": url, "parse_status": "parsed", "title": "Neu"},
        ])
        titel = conn.execute(
            "SELECT title FROM exporter_report WHERE exporter_group = 'ReparseGrp2'"
        ).fetchone()[0]
    assert ergebnis["upserted"] == 1
    assert titel == "Neu"


def test_failed_darf_found_fortschreiben():
    from trade_persistence import upsert_exporter_reports

    url = "https://example.com/report3.pdf"
    with get_db() as conn:
        conn.execute("DELETE FROM exporter_report WHERE exporter_group = 'ReparseGrp3'")
        upsert_exporter_reports(conn, "ReparseGrp3", [
            {"url": url, "parse_status": "found", "title": "Gefunden"},
        ])
        ergebnis = upsert_exporter_reports(conn, "ReparseGrp3", [
            {"url": url, "parse_status": "failed"},
        ])
        status = conn.execute(
            "SELECT parse_status FROM exporter_report WHERE exporter_group = 'ReparseGrp3'"
        ).fetchone()[0]
    assert ergebnis["upserted"] == 1
    assert status == "failed"
