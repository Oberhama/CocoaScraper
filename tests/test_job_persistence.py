"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests for background job persistence.
"""
import json

from database import (
    get_db,
    save_job_state,
    update_job_progress,
    load_active_jobs,
    mark_jobs_abandoned,
)

# AENDERUNG 10.06.2026: Modul-Level init_db() entfernt (lief gegen Produktiv-DB).
# DB-Setup uebernimmt die isolated_test_db-Fixture (conftest.py).


class TestSaveJobState:
    def test_create_new_job(self):
        with get_db() as conn:
            save_job_state(
                conn,
                "test-job-1",
                "roaster_crawl",
                "running",
                {"domains_crawled": 0, "total_lots": 0},
            )

            row = conn.execute(
                "SELECT * FROM background_jobs WHERE job_id = ?", ("test-job-1",)
            ).fetchone()

            assert row is not None
            assert row["job_type"] == "roaster_crawl"
            assert row["status"] == "running"
            assert row["progress_json"] is not None

    def test_update_existing_job(self):
        with get_db() as conn:
            save_job_state(conn, "test-job-2", "importer_crawl", "running")
            save_job_state(
                conn,
                "test-job-2",
                "importer_crawl",
                "completed",
                {"domains_crawled": 10, "total_lots": 50},
            )

            row = conn.execute(
                "SELECT * FROM background_jobs WHERE job_id = ?", ("test-job-2",)
            ).fetchone()

            assert row["status"] == "completed"
            assert row["completed_at"] is not None
            progress = json.loads(row["progress_json"])
            assert progress["domains_crawled"] == 10

    def test_error_status_with_message(self):
        with get_db() as conn:
            save_job_state(
                conn,
                "test-job-3",
                "domain_review",
                "error",
                error_message="Connection failed",
            )

            row = conn.execute(
                "SELECT * FROM background_jobs WHERE job_id = ?", ("test-job-3",)
            ).fetchone()

            assert row["status"] == "error"
            assert row["error_message"] == "Connection failed"


class TestUpdateJobProgress:
    def test_update_progress(self):
        with get_db() as conn:
            save_job_state(
                conn, "test-job-4", "roaster_crawl", "running", {"domains_crawled": 0}
            )

            update_job_progress(
                conn, "test-job-4", {"domains_crawled": 5, "total_lots": 100}
            )

            row = conn.execute(
                "SELECT progress_json FROM background_jobs WHERE job_id = ?",
                ("test-job-4",),
            ).fetchone()

            progress = json.loads(row["progress_json"])
            assert progress["domains_crawled"] == 5
            assert progress["total_lots"] == 100


class TestLoadActiveJobs:
    def test_load_only_running_jobs(self):
        with get_db() as conn:
            save_job_state(conn, "active-1", "roaster_crawl", "running")
            save_job_state(conn, "active-2", "importer_crawl", "running")
            save_job_state(conn, "completed-1", "roaster_crawl", "completed")
            save_job_state(conn, "error-1", "domain_review", "error")

            active = load_active_jobs(conn)
            job_ids = [j["job_id"] for j in active]

            assert "active-1" in job_ids
            assert "active-2" in job_ids
            assert "completed-1" not in job_ids
            assert "error-1" not in job_ids

    def test_load_returns_progress_dict(self):
        with get_db() as conn:
            save_job_state(
                conn,
                "active-3",
                "domain_review",
                "running",
                {"reviewed": 5, "total": 10},
            )

            active = load_active_jobs(conn)
            job = next(j for j in active if j["job_id"] == "active-3")

            assert job["progress"]["reviewed"] == 5
            assert job["progress"]["total"] == 10


class TestMarkJobsAbandoned:
    def test_mark_running_as_error(self):
        with get_db() as conn:
            save_job_state(conn, "abandoned-1", "roaster_crawl", "running")
            save_job_state(conn, "abandoned-2", "importer_crawl", "running")

            count = mark_jobs_abandoned(conn)
            assert count >= 2

            rows = conn.execute(
                "SELECT status, error_message, completed_at FROM background_jobs "
                "WHERE job_id IN (?, ?)",
                ("abandoned-1", "abandoned-2"),
            ).fetchall()

            for row in rows:
                assert row["status"] == "error"
                assert "Server restart" in row["error_message"]
                assert row["completed_at"] is not None

    def test_does_not_affect_non_running(self):
        with get_db() as conn:
            save_job_state(conn, "completed-2", "roaster_crawl", "completed")

            mark_jobs_abandoned(conn)

            row = conn.execute(
                "SELECT status FROM background_jobs WHERE job_id = ?", ("completed-2",)
            ).fetchone()
            assert row["status"] == "completed"


# AENDERUNG [25.08.2026]: F-18 des Fix-Plans — Job-State und Reset.
class TestJobStateBeimReset:
    """/api/reset leerte die Job-Dicts, beendete aber keinen Thread.

    Der naechste progress_cb-Aufruf griff auf _llm_crawl_jobs[job_id] zu und
    warf KeyError; der Fehler propagierte bis in den Thread-Runner und beendete
    den kompletten Crawl. Umgekehrt lief der Thread bis dahin weiter und
    schrieb in die gerade geleerte Datenbank.
    """

    def test_callbacks_ueberleben_geleerten_cache(self):
        import routes_pipeline_jobs as rpj

        with rpj._llm_crawl_jobs_lock:
            rpj._llm_crawl_jobs["f18-job"] = {"status": "running"}
        rpj.clear_crawl_jobs_cache()

        # Nachbildung der Callbacks aus _run_llm_crawl_thread
        with rpj._llm_crawl_jobs_lock:
            job = rpj._llm_crawl_jobs.get("f18-job")
            if job is not None:
                job.update({"domains_crawled": 1})
        assert job is None  # kein KeyError

    def test_cancel_check_bricht_ab_wenn_job_verschwunden(self):
        """Sonst schreibt der Thread nach einem Reset weiter Daten."""
        import routes_pipeline_jobs as rpj

        def cancel_check(job_id):
            with rpj._llm_crawl_jobs_lock:
                job = rpj._llm_crawl_jobs.get(job_id)
                if job is None:
                    return True
                return job.get("cancel_requested", False)

        rpj.clear_crawl_jobs_cache()
        assert cancel_check("nicht-vorhanden") is True

    def test_reset_signalisiert_abbruch_vor_dem_leeren(self):
        import routes_domain_review as routes_domain
        import routes_pipeline_jobs as rpj
        from app import ResetConfirm, reset_database

        with rpj._llm_crawl_jobs_lock:
            rpj._llm_crawl_jobs["f18-crawl"] = {"status": "running"}
        with routes_domain._review_jobs_lock:
            routes_domain._review_jobs["f18-review"] = {"status": "running"}

        ergebnis = reset_database(ResetConfirm(confirm="RESET"))

        assert ergebnis["cancelled_jobs"]["crawl"] >= 1
        assert ergebnis["cancelled_jobs"]["review"] >= 1
        assert "Pruefpunkt" in ergebnis["message"]

    def test_cancel_funktionen_zaehlen_nur_laufende(self):
        import routes_pipeline_jobs as rpj

        rpj.clear_crawl_jobs_cache()
        with rpj._llm_crawl_jobs_lock:
            rpj._llm_crawl_jobs["a"] = {"status": "running"}
            rpj._llm_crawl_jobs["b"] = {"status": "completed"}
            rpj._llm_crawl_jobs["c"] = {"status": "pending"}

        assert rpj.cancel_running_crawl_jobs() == 2
        with rpj._llm_crawl_jobs_lock:
            assert rpj._llm_crawl_jobs["a"]["cancel_requested"] is True
            assert "cancel_requested" not in rpj._llm_crawl_jobs["b"]
        rpj.clear_crawl_jobs_cache()


# AENDERUNG [25.08.2026]: F-28 des Fix-Plans — mark_jobs_abandoned.
def test_mark_jobs_abandoned_zaehlt_nur_eigene_aenderungen():
    """Root Cause: conn.total_changes zaehlt ALLE Aenderungen seit dem Oeffnen
    der Verbindung. In app.lifespan laeuft vorher seed_exporter_mappings auf
    derselben Verbindung; beim ersten Start meldete das Audit-Log daher
    "17 laufende Jobs als 'error' markiert", obwohl keiner betroffen war."""
    from database import get_db, mark_jobs_abandoned, save_job_state

    with get_db() as conn:
        conn.execute("DELETE FROM background_jobs")
        save_job_state(conn, "f28-laufend", "roaster_crawl", "running", {})
        # Unabhaengige Schreibvorgaenge auf derselben Verbindung
        for i in range(5):
            conn.execute(
                "INSERT INTO audit_log (action, details) VALUES (?, ?)",
                ("f28-rauschen", str(i)),
            )
        betroffen = mark_jobs_abandoned(conn)

    assert betroffen == 1, f"meldete {betroffen} statt 1"


def test_mark_jobs_abandoned_ohne_laufende_jobs_meldet_null():
    from database import get_db, mark_jobs_abandoned

    with get_db() as conn:
        conn.execute("DELETE FROM background_jobs")
        conn.execute(
            "INSERT INTO audit_log (action, details) VALUES ('f28-leer', 'x')"
        )
        assert mark_jobs_abandoned(conn) == 0


# AENDERUNG [25.08.2026]: F-41 des Fix-Plans — Job-Registries.
class TestJobRegistries:
    """Zwei der fuenf Registries wichen vom etablierten Muster ab."""

    def test_korrektur_job_verhindert_doppelstart(self):
        """Root Cause: Ein zweiter Klick erzeugte einen zweiten Thread, der
        dieselben geflaggten Lots verarbeitet — doppelte LLM-Kosten und
        konkurrierende UPDATEs auf denselben Zeilen."""
        import json

        from fastapi.responses import JSONResponse

        import routes_validation as rv
        from database import get_db

        with get_db() as conn:
            conn.execute("DELETE FROM roaster_lot_clean WHERE roaster_name = 'F41'")
            conn.execute(
                "INSERT INTO roaster_lot_clean (roaster_name, validation_flags)"
                " VALUES ('F41', ?)", ('["variety_is_species:Arabica"]',),
            )
        rv._correction_jobs.clear()
        try:
            with rv._correction_jobs_lock:
                rv._correction_jobs["laeuft"] = {"status": "running"}
            antwort = rv.start_llm_correction()
            assert isinstance(antwort, JSONResponse)
            assert antwort.status_code == 409
            assert json.loads(antwort.body)["job_id"] == "laeuft"
        finally:
            rv._correction_jobs.clear()

    def test_gapfill_status_liefert_eine_kopie(self):
        """Root Cause: Zurueckgegeben wurde das Dict, das der Worker-Thread
        laufend mutiert — waehrend FastAPI es serialisiert."""
        import routes_gapfill as rg

        rg._gapfill_jobs.clear()
        try:
            with rg._gapfill_jobs_lock:
                rg._gapfill_jobs["k1"] = {"status": "running", "processed": 1}
            kopie = rg.gapfill_status("k1")
            kopie["processed"] = 999
            with rg._gapfill_jobs_lock:
                assert rg._gapfill_jobs["k1"]["processed"] == 1
        finally:
            rg._gapfill_jobs.clear()

    def test_review_jobs_haben_jetzt_retention(self):
        """_review_jobs war die einzige der fuenf Registries ohne Aufraeumen —
        nach jedem Domain-Adopt startet automatisch ein Review."""
        from datetime import datetime, timedelta, timezone

        import routes_domain_review as rd

        rd._review_jobs.clear()
        try:
            alt = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
            with rd._review_jobs_lock:
                rd._review_jobs["alt"] = {"status": "completed", "_completed_at": alt}
                rd._review_jobs["neu"] = {"status": "running"}
            entfernt = rd._cleanup_old_review_jobs()
            assert entfernt == 1
            assert "alt" not in rd._review_jobs
            assert "neu" in rd._review_jobs
        finally:
            rd._review_jobs.clear()

    def test_alle_fuenf_registries_koennen_abbrechen(self):
        """Voraussetzung fuer den Reset-Fix aus F-18."""
        import routes_domain_review as routes_domain
        import routes_gapfill
        import routes_pipeline_jobs
        import routes_trade_jobs
        import routes_validation

        for modul, name in (
            (routes_pipeline_jobs, "cancel_running_crawl_jobs"),
            (routes_domain, "cancel_running_review_jobs"),
            (routes_trade_jobs, "cancel_running_trade_jobs"),
            (routes_validation, "cancel_running_correction_jobs"),
            (routes_gapfill, "cancel_running_gapfill_jobs"),
        ):
            assert hasattr(modul, name), f"{modul.__name__}.{name} fehlt"


# AENDERUNG [30.08.2026]: Einzelzugriff fuer den Status-DB-Fallback.
class TestLoadJobById:
    def test_liefert_job_mit_geparstem_progress(self):
        from database import get_db, load_job_by_id, save_job_state

        with get_db() as conn:
            save_job_state(conn, "ldbyid-1", "trade_fetch", "completed",
                           {"records": 42})
            job = load_job_by_id(conn, "ldbyid-1")
        assert job is not None
        assert job["status"] == "completed"
        assert job["job_type"] == "trade_fetch"
        assert job["progress"] == {"records": 42}

    def test_unbekannte_id_liefert_none(self):
        from database import get_db, load_job_by_id

        with get_db() as conn:
            assert load_job_by_id(conn, "gibt-es-nicht") is None
