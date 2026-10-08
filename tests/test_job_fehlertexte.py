"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-04 — Job-Statusmeldungen enthalten keine rohen
              Ausnahmetexte mehr, sondern eine Meldung mit Referenz-ID.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-04 des Fix-Plans vom 19.09.2026.
# Root Cause: F-39 (error_responses.melde_fehler) war nur auf die direkten
# HTTP-Antworten angewandt. Die Hintergrund-Jobs schrieben str(e) in den
# In-Memory-Status und ueber save_job_state in background_jobs; beides
# liefern die /status-Endpunkte aus — samt Pfaden, SQL-Bezeichnern und
# internen URLs.

import re
from pathlib import Path

import pytest

JOB_MODULE = [
    "routes_pipeline_jobs.py",
    "routes_domain_review.py",
    "routes_gapfill.py",
    "routes_trade_jobs.py",
    "routes_validation.py",
]
_ROH = re.compile(r'"error":\s*str\(|error_message=str\(')


@pytest.mark.parametrize("modul", JOB_MODULE)
def test_kein_roher_ausnahmetext_im_job_status(modul):
    quelle = (Path(__file__).resolve().parent.parent / modul).read_text(encoding="utf-8")
    treffer = [z.strip() for z in quelle.splitlines() if _ROH.search(z)]
    assert not treffer, f"{modul}: roher Ausnahmetext im Job-Status: {treffer}"


def test_trade_fehler_liefert_referenz_statt_pfad():
    import routes_trade_jobs

    job_id = "test-bh04"
    with routes_trade_jobs._trade_jobs_lock:
        routes_trade_jobs._trade_jobs[job_id] = {"status": "running"}
    routes_trade_jobs._fail_job(
        job_id, "trade_fetch", RuntimeError(r"no such table: C:\intern\geheim.db"))
    with routes_trade_jobs._trade_jobs_lock:
        job = routes_trade_jobs._trade_jobs.pop(job_id)
    assert job["status"] == "error"
    assert "geheim" not in job["error"]
    assert "Referenz" in job["error"]
