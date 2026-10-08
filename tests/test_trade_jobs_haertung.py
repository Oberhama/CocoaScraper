"""
Author: rahn
Datum: 30.08.2026
Version: 1.0
Beschreibung: Tests fuer die Haertung der Trade-Jobs und -Endpoints (W1.4/W1.8
              des Fixplans vom 30.08.2026) — F-18-Guard, Status-DB-Fallback,
              sichtbare Persistenzfehler, Perioden-Sortierung.
              Aus test_routes_trade.py ausgelagert (500-Zeilen-Regel).
"""
import pytest
from fastapi.testclient import TestClient

import routes_trade_jobs
from app import app
from database import get_db


@pytest.fixture()
def client():
    with TestClient(app, base_url="http://127.0.0.1:8008") as c:
        yield c

# AENDERUNG [30.08.2026]: W1.4 des Fixplans — F-18-Guard, Status-DB-Fallback
# und sichtbare Persistenzfehler in den Trade-Jobs.
class TestTradeJobHaertung:
    def test_cancel_check_bricht_ab_wenn_job_geleert_wurde(self):
        """F-18: Cache geleert (z.B. /api/reset) -> Thread muss abbrechen."""
        cancel_check = routes_trade_jobs._make_cancel_check("weg-geleert")
        with routes_trade_jobs._trade_jobs_lock:
            routes_trade_jobs._trade_jobs.pop("weg-geleert", None)
        assert cancel_check() is True

    def test_cancel_check_laufender_job_ohne_abbruchwunsch(self):
        with routes_trade_jobs._trade_jobs_lock:
            routes_trade_jobs._trade_jobs["lebt"] = {"status": "running"}
        try:
            assert routes_trade_jobs._make_cancel_check("lebt")() is False
        finally:
            with routes_trade_jobs._trade_jobs_lock:
                routes_trade_jobs._trade_jobs.pop("lebt", None)

    def test_status_faellt_auf_db_zurueck(self, client):
        """Nach der 1h-Retention muss der Status aus background_jobs kommen."""
        from database import get_db, save_job_state

        with get_db() as conn:
            save_job_state(conn, "db-fallback-1", "trade_fetch", "completed",
                           {"records": 7})
        routes_trade_jobs.clear_trade_jobs_cache()
        resp = client.get("/api/trade/jobs/status/db-fallback-1")
        assert resp.status_code == 200
        daten = resp.json()
        assert daten["status"] == "completed"
        assert daten["job_type"] == "fetch"
        assert daten["progress"] == {"records": 7}

    def test_status_unbekannter_job_bleibt_404(self, client):
        resp = client.get("/api/trade/jobs/status/voellig-unbekannt")
        assert resp.status_code == 404

    def test_persistenzfehler_wird_gewarnt_statt_geschluckt(self, caplog, monkeypatch):
        import logging as _logging

        def kaputte_db():
            raise RuntimeError("DB weg")

        monkeypatch.setattr(routes_trade_jobs, "get_db", kaputte_db)
        with routes_trade_jobs._trade_jobs_lock:
            routes_trade_jobs._trade_jobs["warn-1"] = {"status": "running"}
        try:
            cb = routes_trade_jobs._make_progress_cb("warn-1")
            with caplog.at_level(_logging.WARNING, logger="routes_trade_jobs"):
                cb({"step": "1/2"})  # darf nicht werfen
            assert any("nicht persistiert" in r.message for r in caplog.records)
        finally:
            with routes_trade_jobs._trade_jobs_lock:
                routes_trade_jobs._trade_jobs.pop("warn-1", None)


# AENDERUNG [30.08.2026]: W1.8 — ORDER BY mischte '2023-05' vor '2023'.
def test_flows_sortierung_gruppiert_jahr_und_monate(client):
    from trade_models import ExporterMatch, TradeFlowRecord
    from trade_persistence import upsert_exporter_flows

    match = ExporterMatch(exporter_group="SortGrp", mapping_id=None,
                          method="manual", score=100.0)
    with get_db() as conn:
        conn.execute("DELETE FROM exporter_trade_flow")
        flows = [
            TradeFlowRecord(source="llm", origin_country="Brazil",
                            destination_country="ALL", period="2022",
                            period_type="year", volume_kg=1.0),
            TradeFlowRecord(source="llm", origin_country="Brazil",
                            destination_country="ALL", period="2023-05",
                            period_type="month", volume_kg=1.0),
            TradeFlowRecord(source="llm", origin_country="Brazil",
                            destination_country="ALL", period="2023",
                            period_type="year", volume_kg=1.0),
        ]
        upsert_exporter_flows(conn, [(f, match) for f in flows])

    resp = client.get("/api/trade/flows")
    assert resp.status_code == 200
    perioden = [r["period"] for r in resp.json()["rows"]]
    assert perioden == ["2023", "2023-05", "2022"]

    with get_db() as conn:
        conn.execute("DELETE FROM exporter_trade_flow")
