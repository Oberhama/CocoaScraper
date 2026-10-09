"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-23 — das Nachscrapen beendet laufende Jobs, bevor
              es Lots loescht.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-23 des Fix-Plans vom 19.09.2026.
# Root Cause: Den Abbruch laufender Jobs (F-18) gab es nur in /api/reset.
# /api/pipeline/rescrape leerte die Lot-Tabellen, waehrend ein Crawl-Thread
# weiter in sie schrieb und Domains auf crawled = 1 setzte — nach dem
# "Nachscrapen" standen wieder halbe Daten da und Domains galten als erledigt.

import inspect

import routes_pipeline
import routes_pipeline_jobs


def test_rescrape_bricht_laufende_crawls_ab():
    job_id = "test-bh23"
    with routes_pipeline_jobs._llm_crawl_jobs_lock:
        routes_pipeline_jobs._llm_crawl_jobs[job_id] = {"status": "running"}
    try:
        antwort = routes_pipeline.rescrape_reset("producer")
        with routes_pipeline_jobs._llm_crawl_jobs_lock:
            assert routes_pipeline_jobs._llm_crawl_jobs[job_id].get("cancel_requested") is True
        assert antwort["abgebrochene_jobs"]["crawl"] == 1
    finally:
        with routes_pipeline_jobs._llm_crawl_jobs_lock:
            routes_pipeline_jobs._llm_crawl_jobs.pop(job_id, None)


def test_reset_und_rescrape_nutzen_dieselbe_funktion():
    """Die Liste der abzubrechenden Job-Arten steht an EINER Stelle."""
    import app

    assert "beende_laufende_jobs(" in inspect.getsource(app.reset_database)
    assert "beende_laufende_jobs(" in inspect.getsource(routes_pipeline.rescrape_reset)
