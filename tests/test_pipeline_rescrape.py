"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests for pipeline endpoint error responses.
"""
import json

import pytest
from fastapi.responses import JSONResponse

import routes_pipeline
import routes_pipeline_jobs
import routes_extract


@pytest.fixture(autouse=True)
def clear_crawl_jobs():
    with routes_pipeline_jobs._llm_crawl_jobs_lock:
        routes_pipeline_jobs._llm_crawl_jobs.clear()
    yield
    with routes_pipeline_jobs._llm_crawl_jobs_lock:
        routes_pipeline_jobs._llm_crawl_jobs.clear()


def test_rescrape_reset_rejects_invalid_scope_before_db(monkeypatch):
    def fail_get_db():
        raise AssertionError("get_db should not be called for invalid scope")

    monkeypatch.setattr(routes_pipeline, "get_db", fail_get_db)

    response = routes_pipeline.rescrape_reset(scope="invalid")
    body = json.loads(response.body)

    assert response.status_code == 400
    assert body == {
        "error": "Ungueltiger scope. Erlaubte Werte: all, roaster, importer.",
        "scope": "invalid",
        "allowed_scopes": ["all", "roaster", "importer"],
    }


def test_crawl_roasters_llm_running_job_returns_409():
    with routes_pipeline_jobs._llm_crawl_jobs_lock:
        routes_pipeline_jobs._llm_crawl_jobs["roaster-job"] = {
            "status": "running",
            "job_type": "roaster",
        }

    response = routes_pipeline_jobs.crawl_roasters_llm()
    body = json.loads(response.body)

    assert isinstance(response, JSONResponse)
    assert response.status_code == 409
    assert body == {
        "error": "Ein Roaster-Crawl laeuft bereits.",
        "job_id": "roaster-job",
    }


# AENDERUNG [25.08.2026]: F-39 des Fix-Plans — Semantik bewusst geaendert.
# Die Endpoints reichten den rohen Ausnahmetext an den Client durch; der wurde
# dort als Toast angezeigt. SQLite-Fehler enthalten Tabellen- und
# Spaltennamen, Datei- und httpx-Fehler absolute Pfade. Jetzt geht der
# Volltext in error_log und ins Server-Log, der Client bekommt eine fachliche
# Meldung mit Referenz-ID.
def test_crawl_roasters_llm_start_exception_returns_500(monkeypatch):
    def fail_get_db():
        raise RuntimeError("db offline")

    monkeypatch.setattr(routes_pipeline_jobs, "get_db", fail_get_db)
    monkeypatch.setattr(routes_pipeline_jobs, "log_error", lambda *args, **kwargs: None)

    response = routes_pipeline_jobs.crawl_roasters_llm()
    body = json.loads(response.body)

    assert isinstance(response, JSONResponse)
    assert response.status_code == 500
    assert body["error"].startswith("Roaster-Crawl konnte nicht gestartet werden.")
    assert "db offline" not in body["error"], "Rohtext geht wieder an den Client"
    assert "Referenz" in body["error"]
    assert routes_pipeline_jobs._llm_crawl_jobs == {}


def test_extract_roaster_data_exception_returns_500(monkeypatch):
    def fail_get_db():
        raise RuntimeError("db offline")

    monkeypatch.setattr(routes_extract, "get_db", fail_get_db)
    monkeypatch.setattr(routes_extract, "log_error", lambda *args, **kwargs: None)

    response = routes_extract.extract_roaster_data()
    body = json.loads(response.body)

    assert isinstance(response, JSONResponse)
    assert response.status_code == 500
    assert body["error"].startswith("Extraktion fehlgeschlagen.")
    assert "db offline" not in body["error"], "Rohtext geht wieder an den Client"


def test_crawl_importers_llm_running_job_returns_409():
    with routes_pipeline_jobs._llm_crawl_jobs_lock:
        routes_pipeline_jobs._llm_crawl_jobs["importer-job"] = {
            "status": "running",
            "job_type": "importer",
        }

    response = routes_pipeline_jobs.crawl_importers_llm()
    body = json.loads(response.body)

    assert isinstance(response, JSONResponse)
    assert response.status_code == 409
    assert body == {
        "error": "Ein Importer-Crawl laeuft bereits.",
        "job_id": "importer-job",
    }


def test_crawl_importers_llm_start_exception_returns_500(monkeypatch):
    def fail_get_db():
        raise RuntimeError("db offline")

    monkeypatch.setattr(routes_pipeline_jobs, "get_db", fail_get_db)
    monkeypatch.setattr(routes_pipeline_jobs, "log_error", lambda *args, **kwargs: None)

    response = routes_pipeline_jobs.crawl_importers_llm()
    body = json.loads(response.body)

    assert isinstance(response, JSONResponse)
    assert response.status_code == 500
    assert body["error"].startswith("Importer-Crawl konnte nicht gestartet werden.")
    assert "db offline" not in body["error"]
    assert routes_pipeline_jobs._llm_crawl_jobs == {}


# AENDERUNG [25.08.2026]: F-02 des Fix-Plans — rescrape_reset rief log_audit
# innerhalb des offenen get_db()-Blocks auf. Der Endpoint hing dadurch rund
# 30 Sekunden und schrieb den Audit-Eintrag trotzdem nicht.
def test_rescrape_reset_ist_schnell_und_schreibt_audit_eintrag():
    import time
    from database import get_db

    with get_db() as conn:
        conn.execute("DELETE FROM audit_log WHERE action = 'rescrape_reset'")

    start = time.monotonic()
    result = routes_pipeline.rescrape_reset(scope="all")
    dauer = time.monotonic() - start

    assert not isinstance(result, JSONResponse), f"Fehlerantwort: {result}"
    assert dauer < 1.0, f"rescrape_reset brauchte {dauer:.1f}s (erwartet < 1s)"

    with get_db() as conn:
        eintraege = conn.execute(
            "SELECT details FROM audit_log WHERE action = 'rescrape_reset'"
        ).fetchall()
    assert len(eintraege) == 1, "Audit-Eintrag fehlt (ging vorher im Timeout verloren)"
    assert "scope=all" in eintraege[0][0]
