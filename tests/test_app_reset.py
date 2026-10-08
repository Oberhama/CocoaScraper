"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests for /api/reset behavior.
"""
from app import reset_database, ResetConfirm
from database import get_db, save_job_state
import routes_domain_review as routes_domain
import routes_pipeline_jobs

# AENDERUNG 10.06.2026: Modul-Level init_db() entfernt — lief beim Import gegen
# die Produktiv-DB, bevor die conftest-Fixture den DB-Pfad umbiegen konnte.
# init_db() uebernimmt jetzt die isolated_test_db-Fixture (conftest.py).


def test_reset_clears_background_jobs_and_job_caches():
    with get_db() as conn:
        save_job_state(conn, "reset-job-1", "roaster_crawl", "running", {"done": 1})

    routes_pipeline_jobs._llm_crawl_jobs["reset-crawl"] = {"status": "running"}
    routes_domain._review_jobs["reset-review"] = {"status": "running"}

    # AENDERUNG [25.08.2026]: F-01 — /api/reset verlangt eine Bestaetigung.
    result = reset_database(ResetConfirm(confirm="RESET"))

    assert "deleted" in result
    assert "background_jobs" in result["deleted"]
    assert result["deleted"]["in_memory_crawl_jobs"] >= 1
    assert result["deleted"]["in_memory_review_jobs"] >= 1

    with get_db() as conn:
        remaining = conn.execute("SELECT COUNT(*) FROM background_jobs").fetchone()[0]
    assert remaining == 0
    assert len(routes_pipeline_jobs._llm_crawl_jobs) == 0
    assert len(routes_domain._review_jobs) == 0
