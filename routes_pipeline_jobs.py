"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Background-Job-Infrastruktur fuer LLM-Crawls (F-02 Roaster, F-07
              Importer). Thread-Runner, Job-Status/Cancel/Liste und Retention.
              Aus routes_pipeline.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG 10.06.2026: Neue Datei — Job-Endpoints aus routes_pipeline.py

import asyncio
import threading
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from database import get_db, save_job_state, update_job_progress, job_endstatus
from error_responses import melde_fehler
from pipeline_folgeschritte import fuehre_folgeschritte_aus
from helpers import log_error

router = APIRouter()


# ── F-02: LLM Crawl Background Job ──────────────────────────────────────

_llm_crawl_jobs: dict[str, dict] = {}
_llm_crawl_jobs_lock = threading.Lock()
# AENDERUNG 10.06.2026: Retention fuer abgeschlossene Crawl-Jobs (analog zu
# Correction/Gapfill-Jobs) — In-Memory-State wuchs sonst unbegrenzt bis zum Neustart.
_CRAWL_JOB_RETENTION = timedelta(hours=1)
_CRAWL_JOB_DONE_STATUSES = {"completed", "error", "cancelled"}


# AENDERUNG [25.08.2026]: F-18 des Fix-Plans — laufenden Jobs den Abbruch
# signalisieren, bevor der Cache geleert wird.
# Root Cause: /api/reset leerte nur die Dicts, beendete aber keinen Thread.
# Der Thread lief weiter, schrieb neue Zeilen in die gerade geleerte Datenbank
# und setzte roaster_domains.crawled = 1 — nach dem "Zuruecksetzen" standen
# also wieder Daten in der DB und Domains galten als gecrawlt, obwohl ihre
# Lots geloescht waren.
def cancel_running_crawl_jobs() -> int:
    """Setzt das Abbruch-Flag auf allen laufenden Jobs. Liefert deren Anzahl."""
    betroffen = 0
    with _llm_crawl_jobs_lock:
        for job in _llm_crawl_jobs.values():
            if job.get("status") in ("running", "pending"):
                job["cancel_requested"] = True
                betroffen += 1
    return betroffen


def clear_crawl_jobs_cache() -> int:
    """Clear in-memory crawl jobs and return removed count."""
    with _llm_crawl_jobs_lock:
        removed = len(_llm_crawl_jobs)
        _llm_crawl_jobs.clear()
        return removed


def _mark_crawl_job_done(job_id: str, patch: dict) -> None:
    """Aktualisiert einen Job und stempelt _completed_at fuer die Retention."""
    with _llm_crawl_jobs_lock:
        job = _llm_crawl_jobs.get(job_id)
        if job is not None:
            job.update(patch)
            if patch.get("status") in _CRAWL_JOB_DONE_STATUSES:
                job["_completed_at"] = datetime.now(timezone.utc).isoformat()


def _cleanup_old_crawl_jobs(now: datetime | None = None) -> int:
    """Entfernt abgeschlossene In-Memory-Crawl-Jobs nach Ablauf der Retention."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - _CRAWL_JOB_RETENTION
    removed = 0
    with _llm_crawl_jobs_lock:
        for job_id, job in list(_llm_crawl_jobs.items()):
            completed_at = job.get("_completed_at")
            if not completed_at:
                continue
            try:
                completed_dt = datetime.fromisoformat(completed_at)
            except ValueError:
                continue
            if completed_dt.tzinfo is None:
                completed_dt = completed_dt.replace(tzinfo=timezone.utc)
            if completed_dt < cutoff:
                del _llm_crawl_jobs[job_id]
                removed += 1
    return removed


def _run_llm_crawl_thread(job_id: str):
    """Roaster LLM-Crawl in eigenem Thread mit Event-Loop."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        from scraper_lauf import crawl_all_roasters_llm

        def progress_cb(crawled, total, lots, failed=0, current_domain=""):
            progress = {
                "domains_crawled": crawled,
                "domains_total": total,
                "total_lots": lots,
                "domains_failed": failed,
                "current_domain": current_domain,
            }
            with _llm_crawl_jobs_lock:
                # AENDERUNG [25.08.2026]: F-18 — Job kann durch /api/reset
                # bereits geleert sein; ohne Guard KeyError im Thread.
                job = _llm_crawl_jobs.get(job_id)
                if job is not None:
                    job.update(progress)
            try:
                with get_db() as conn:
                    update_job_progress(conn, job_id, progress)
            except Exception:
                pass

        def cancel_check():
            with _llm_crawl_jobs_lock:
                # AENDERUNG [25.08.2026]: F-18 — fehlt der Job, wurde er
                # geleert (z.B. durch /api/reset). Richtiger Rueckgabewert ist
                # True (abbrechen), sonst schreibt der Thread weiter in die
                # gerade geleerte Datenbank.
                job = _llm_crawl_jobs.get(job_id)
                if job is None:
                    return True
                return job.get("cancel_requested", False)

        result = loop.run_until_complete(
            crawl_all_roasters_llm(
                progress_callback=progress_cb, cancel_check=cancel_check
            )
        )
        with _llm_crawl_jobs_lock:
            job = _llm_crawl_jobs.get(job_id)
            # AENDERUNG [19.09.2026]: BH-16 — ein Ergebnis mit "error"
            # (gescheiterte Vorabpruefung) endet als 'error', nicht als Erfolg.
            final_status = job_endstatus(
                job is None or bool(job.get("cancel_requested")), result)
        # AENDERUNG [19.09.2026]: BH-46 — nach einem erfolgreichen Crawl die
        # Folgeschritte (Extraktion, Normalisierung, Matching) anstossen,
        # solange der Job noch als laufend gilt.
        if final_status == "completed":
            result["folgeschritte"] = fuehre_folgeschritte_aus("roaster_crawl")
        # _completed_at fuer Retention-Cleanup stempeln (Merge VOR Progress-Auslesen)
        _mark_crawl_job_done(job_id, {"status": final_status, **result})
        with _llm_crawl_jobs_lock:
            job = _llm_crawl_jobs.get(job_id) or {}
            progress = {
                k: job.get(k, 0)
                for k in [
                    "domains_crawled",
                    "domains_total",
                    "total_lots",
                    "domains_failed",
                    "current_domain",
                ]
            }
        try:
            with get_db() as conn:
                save_job_state(conn, job_id, "roaster_crawl", final_status, progress)
        except Exception:
            pass
    except Exception as e:
        # AENDERUNG [19.09.2026]: BH-04 — Meldung mit Referenz-ID statt str(e);
        # der volle Text steht nur im error_log (siehe error_responses).
        meldung = melde_fehler(
            "pipeline_jobs", "Der Roaster-Crawl ist mit einem Fehler abgebrochen.", e)
        _mark_crawl_job_done(job_id, {"status": "error", "error": meldung})
        try:
            with get_db() as conn:
                save_job_state(
                    conn, job_id, "roaster_crawl", "error", error_message=meldung
                )
        except Exception:
            pass
        log_error("llm_crawl_bg", "background_error", str(e))
    finally:
        loop.close()


@router.post("/api/crawl/roasters/llm")
def crawl_roasters_llm():
    """Starte Roaster LLM-Crawl als Background-Job."""
    _cleanup_old_crawl_jobs()
    job_id = None
    try:
        with _llm_crawl_jobs_lock:
            running_job_id = next(
                (
                    jid
                    for jid, job in _llm_crawl_jobs.items()
                    if job.get("status") == "running"
                    and job.get("job_type", "roaster") == "roaster"
                ),
                None,
            )
            if running_job_id:
                return JSONResponse(
                    status_code=409,
                    content={
                        "error": "Ein Roaster-Crawl laeuft bereits.",
                        "job_id": running_job_id,
                    },
                )
            job_id = str(uuid.uuid4())[:8]
            _llm_crawl_jobs[job_id] = {
                "status": "running",
                "job_type": "roaster",
                "started_at": datetime.now(timezone.utc).isoformat(),
                "domains_total": 0,
                "domains_crawled": 0,
                "domains_failed": 0,
                "total_lots": 0,
                "current_domain": "",
                "errors": [],
            }
        with get_db() as conn:
            save_job_state(
                conn,
                job_id,
                "roaster_crawl",
                "running",
                {
                    "domains_crawled": 0,
                    "domains_total": 0,
                    "total_lots": 0,
                    "domains_failed": 0,
                    "current_domain": "",
                },
            )
        thread = threading.Thread(
            target=_run_llm_crawl_thread, args=(job_id,), daemon=True
        )
        thread.start()
        return {"job_id": job_id, "status": "started"}
    except Exception as e:
        if job_id is not None:
            with _llm_crawl_jobs_lock:
                _llm_crawl_jobs.pop(job_id, None)
        log_error("llm_crawl", "start_error", str(e))
        return JSONResponse(
            status_code=500,
            content={"error": melde_fehler(
                "llm_crawl", "Roaster-Crawl konnte nicht gestartet werden.", e)},
        )


# Generische Status/Cancel-Endpoints fuer Roaster+Importer
@router.get("/api/crawl/llm/status/{job_id}")
@router.get("/api/crawl/roasters/llm/status/{job_id}")
def crawl_llm_status(job_id: str):
    """Poll LLM crawl job progress (Roaster oder Importer)."""
    with _llm_crawl_jobs_lock:
        job = _llm_crawl_jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return {"job_id": job_id, **job}


@router.post("/api/crawl/llm/cancel/{job_id}")
@router.post("/api/crawl/roasters/llm/cancel/{job_id}")
def cancel_llm_crawl(job_id: str):
    """Cancel eines laufenden LLM-Crawl-Jobs (Roaster oder Importer)."""
    from fastapi import HTTPException

    with _llm_crawl_jobs_lock:
        job = _llm_crawl_jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        if job.get("status") != "running":
            return {"message": "Job laeuft nicht mehr.", "status": job.get("status")}
        job["cancel_requested"] = True
        return {"message": "Abbruch angefordert.", "job_id": job_id}


@router.get("/api/crawl/jobs")
def list_crawl_jobs():
    """Alle LLM-Crawl-Jobs fuer den Runs-Tab (neueste zuerst)."""
    _cleanup_old_crawl_jobs()
    fields = [
        "status",
        "started_at",
        "domains_total",
        "domains_crawled",
        "domains_failed",
        "total_lots",
        "current_domain",
    ]
    with _llm_crawl_jobs_lock:
        result = [
            {"job_id": jid, **{f: job.get(f, "") for f in fields}}
            for jid, job in _llm_crawl_jobs.items()
        ]
    result.sort(key=lambda j: j.get("started_at") or "", reverse=True)
    return {"jobs": result}



# ══════════════════════════════════════════════════════════════════════════════
# F-07: Importer LLM-Crawl (Background Job)
# ══════════════════════════════════════════════════════════════════════════════

# Stub durch echten LLM-Crawl-Endpoint ersetzt


def _run_importer_crawl_thread(job_id: str):
    """Importer LLM-Crawl in eigenem Thread mit Event-Loop."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        from importer_lauf import crawl_all_importers_llm

        def progress_cb(crawled, total, lots, failed=0, current_domain=""):
            progress = {
                "domains_crawled": crawled,
                "domains_total": total,
                "total_lots": lots,
                "domains_failed": failed,
                "current_domain": current_domain,
            }
            with _llm_crawl_jobs_lock:
                # AENDERUNG [25.08.2026]: F-18 — Job kann durch /api/reset
                # bereits geleert sein; ohne Guard KeyError im Thread.
                job = _llm_crawl_jobs.get(job_id)
                if job is not None:
                    job.update(progress)
            try:
                with get_db() as conn:
                    update_job_progress(conn, job_id, progress)
            except Exception:
                pass

        def cancel_check():
            with _llm_crawl_jobs_lock:
                # AENDERUNG [25.08.2026]: F-18 — fehlt der Job, wurde er
                # geleert (z.B. durch /api/reset). Richtiger Rueckgabewert ist
                # True (abbrechen), sonst schreibt der Thread weiter in die
                # gerade geleerte Datenbank.
                job = _llm_crawl_jobs.get(job_id)
                if job is None:
                    return True
                return job.get("cancel_requested", False)

        result = loop.run_until_complete(
            crawl_all_importers_llm(
                progress_callback=progress_cb, cancel_check=cancel_check
            )
        )
        with _llm_crawl_jobs_lock:
            job = _llm_crawl_jobs.get(job_id)
            # AENDERUNG [19.09.2026]: BH-16 — ein Ergebnis mit "error"
            # (gescheiterte Vorabpruefung) endet als 'error', nicht als Erfolg.
            final_status = job_endstatus(
                job is None or bool(job.get("cancel_requested")), result)
        # AENDERUNG [19.09.2026]: BH-46 — nach einem erfolgreichen Crawl die
        # Folgeschritte (Extraktion, Normalisierung, Matching) anstossen,
        # solange der Job noch als laufend gilt.
        if final_status == "completed":
            result["folgeschritte"] = fuehre_folgeschritte_aus("importer_crawl")
        # _completed_at fuer Retention-Cleanup stempeln (Merge VOR Progress-Auslesen)
        _mark_crawl_job_done(job_id, {"status": final_status, **result})
        with _llm_crawl_jobs_lock:
            job = _llm_crawl_jobs.get(job_id) or {}
            progress = {
                k: job.get(k, 0)
                for k in [
                    "domains_crawled",
                    "domains_total",
                    "total_lots",
                    "domains_failed",
                    "current_domain",
                ]
            }
        try:
            with get_db() as conn:
                save_job_state(conn, job_id, "importer_crawl", final_status, progress)
        except Exception:
            pass
    except Exception as e:
        # AENDERUNG [19.09.2026]: BH-04 — Meldung mit Referenz-ID statt str(e);
        # der volle Text steht nur im error_log (siehe error_responses).
        meldung = melde_fehler(
            "pipeline_jobs", "Der Importer-Crawl ist mit einem Fehler abgebrochen.", e)
        _mark_crawl_job_done(job_id, {"status": "error", "error": meldung})
        try:
            with get_db() as conn:
                save_job_state(
                    conn, job_id, "importer_crawl", "error", error_message=meldung
                )
        except Exception:
            pass
        log_error("importer_crawl_bg", "background_error", str(e))
    finally:
        loop.close()


@router.post("/api/crawl/importers")
def crawl_importers_llm():
    """F-07: Starte Importer LLM-Crawl als Background-Job."""
    _cleanup_old_crawl_jobs()
    job_id = None
    try:
        with _llm_crawl_jobs_lock:
            running_job_id = next(
                (
                    jid
                    for jid, job in _llm_crawl_jobs.items()
                    if job.get("status") == "running"
                    and job.get("job_type") == "importer"
                ),
                None,
            )
            if running_job_id:
                return JSONResponse(
                    status_code=409,
                    content={
                        "error": "Ein Importer-Crawl laeuft bereits.",
                        "job_id": running_job_id,
                    },
                )
            job_id = str(uuid.uuid4())[:8]
            _llm_crawl_jobs[job_id] = {
                "status": "running",
                "job_type": "importer",
                "started_at": datetime.now(timezone.utc).isoformat(),
                "domains_total": 0,
                "domains_crawled": 0,
                "domains_failed": 0,
                "total_lots": 0,
                "current_domain": "",
                "errors": [],
            }
        with get_db() as conn:
            save_job_state(
                conn,
                job_id,
                "importer_crawl",
                "running",
                {
                    "domains_crawled": 0,
                    "domains_total": 0,
                    "total_lots": 0,
                    "domains_failed": 0,
                    "current_domain": "",
                },
            )
        thread = threading.Thread(
            target=_run_importer_crawl_thread, args=(job_id,), daemon=True
        )
        thread.start()
        return {"job_id": job_id, "status": "started"}
    except Exception as e:
        if job_id is not None:
            with _llm_crawl_jobs_lock:
                _llm_crawl_jobs.pop(job_id, None)
        log_error("importer_crawl", "start_error", str(e))
        return JSONResponse(
            status_code=500,
            content={"error": melde_fehler(
                "importer_crawl", "Importer-Crawl konnte nicht gestartet werden.", e)},
        )


