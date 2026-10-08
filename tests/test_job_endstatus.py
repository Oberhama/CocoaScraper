"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-16 — ein Job, dessen Ergebnis einen Fehler
              meldet, endet mit Status 'error' statt 'completed'.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-16 des Fix-Plans vom 19.09.2026.
# Root Cause: Die Crawl-Laeufe und die Exporter-Recherche melden eine
# gescheiterte Vorabpruefung (Route/Schluessel ungueltig) als Ergebnis
# {"error": ...} statt als Ausnahme. Der Job-Thread setzte trotzdem
# 'completed'. Die Oberflaeche zeigte gruen "abgeschlossen: 0 Domains", und
# die Gesamt-Pipeline lief weiter.

import inspect

import pytest

from database import job_endstatus


@pytest.mark.parametrize("abgebrochen, ergebnis, erwartet", [
    (False, {"domains_crawled": 3}, "completed"),
    (False, {"error": "Route nicht erlaubt"}, "error"),
    (True, {"error": "egal"}, "cancelled"),
    (True, {}, "cancelled"),
    (False, {"error": ""}, "completed"),
    (False, None, "completed"),
])
def test_job_endstatus(abgebrochen, ergebnis, erwartet):
    assert job_endstatus(abgebrochen, ergebnis) == erwartet


def test_trade_job_mit_fehlerergebnis_endet_als_error():
    import routes_trade_jobs

    job_id = "test-bh16"
    with routes_trade_jobs._trade_jobs_lock:
        routes_trade_jobs._trade_jobs[job_id] = {"status": "running"}
    routes_trade_jobs._finish_job(
        job_id, "exporter_research", {"error": "Route nicht erlaubt", "groups_done": 0})
    with routes_trade_jobs._trade_jobs_lock:
        job = routes_trade_jobs._trade_jobs.pop(job_id)
    assert job["status"] == "error"
    assert job["error"] == "Route nicht erlaubt"


def test_crawl_jobs_nutzen_die_gemeinsame_regel():
    import routes_pipeline_jobs

    quelle = inspect.getsource(routes_pipeline_jobs)
    assert quelle.count("job_endstatus(") == 2, "Roaster- und Importer-Crawl"
