"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Background-Job-Endpoints fuer das Trade-Data-Enrichment —
              Strukturdaten-Fetch (Comtrade/ICO/Trase/CECAFE, job_type
              'trade_fetch') und LLM-Exporter-Recherche (job_type
              'exporter_research'). Muster analog routes_pipeline_jobs.py:
              In-Memory-State + DB-Persistenz, Start/Status/Cancel/Liste,
              1h-Retention fuer abgeschlossene Jobs.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 1

import asyncio
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from database import get_db, load_job_by_id, save_job_state, update_job_progress, job_endstatus
from error_responses import melde_fehler
from helpers import log_error

logger = logging.getLogger(__name__)

router = APIRouter()

_trade_jobs: dict[str, dict] = {}
_trade_jobs_lock = threading.Lock()
_TRADE_JOB_RETENTION = timedelta(hours=1)
_TRADE_JOB_DONE_STATUSES = {"completed", "error", "cancelled"}

# job_type (intern) -> background_jobs.job_type (DB-CHECK)
_JOB_DB_TYPES = {"fetch": "trade_fetch", "research": "exporter_research"}


class TradeFetchInput(BaseModel):
    sources: Optional[list[str]] = None  # None = alle registrierten Quellen
    years_back: int = 5


class TradeResearchInput(BaseModel):
    exporter_group: Optional[str] = None  # None = alle Gruppen


# AENDERUNG [25.08.2026]: F-18 des Fix-Plans — laufenden Jobs den Abbruch
# signalisieren, bevor der Cache geleert wird.
# Root Cause: /api/reset leerte nur die Dicts, beendete aber keinen Thread.
# Der Thread lief weiter, schrieb neue Zeilen in die gerade geleerte Datenbank
# und setzte roaster_domains.crawled = 1 — nach dem "Zuruecksetzen" standen
# also wieder Daten in der DB und Domains galten als gecrawlt, obwohl ihre
# Lots geloescht waren.
def cancel_running_trade_jobs() -> int:
    """Setzt das Abbruch-Flag auf allen laufenden Jobs. Liefert deren Anzahl."""
    betroffen = 0
    with _trade_jobs_lock:
        for job in _trade_jobs.values():
            if job.get("status") in ("running", "pending"):
                job["cancel_requested"] = True
                betroffen += 1
    return betroffen


def clear_trade_jobs_cache() -> int:
    """In-Memory-Trade-Jobs leeren (fuer /api/reset)."""
    with _trade_jobs_lock:
        removed = len(_trade_jobs)
        _trade_jobs.clear()
        return removed


def _mark_trade_job_done(job_id: str, patch: dict) -> None:
    """Aktualisiert einen Job und stempelt _completed_at fuer die Retention."""
    with _trade_jobs_lock:
        job = _trade_jobs.get(job_id)
        if job is not None:
            job.update(patch)
            if patch.get("status") in _TRADE_JOB_DONE_STATUSES:
                job["_completed_at"] = datetime.now(timezone.utc).isoformat()


def _cleanup_old_trade_jobs(now: datetime | None = None) -> int:
    """Entfernt abgeschlossene In-Memory-Jobs nach Ablauf der Retention."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - _TRADE_JOB_RETENTION
    removed = 0
    with _trade_jobs_lock:
        for job_id, job in list(_trade_jobs.items()):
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
                del _trade_jobs[job_id]
                removed += 1
    return removed


def _make_progress_cb(job_id: str):
    """Progress-Callback: In-Memory-Update + DB-Persistenz."""

    def progress_cb(progress: dict):
        with _trade_jobs_lock:
            if job_id in _trade_jobs:
                _trade_jobs[job_id]["progress"] = progress
        try:
            with get_db() as conn:
                update_job_progress(conn, job_id, progress)
        except Exception as exc:
            # AENDERUNG [30.08.2026]: sichtbar machen statt still schlucken.
            # Bewusst NUR logger, kein log_error — das schriebe erneut in die
            # gerade ausgefallene DB (Muster: helpers._schreibe_log).
            logger.warning(
                "[Trade-Jobs] Fortschritt fuer %s nicht persistiert: %s",
                job_id, exc,
            )

    return progress_cb


def _make_cancel_check(job_id: str):
    def cancel_check():
        with _trade_jobs_lock:
            # AENDERUNG [30.08.2026]: F-18-Guard wie bei Crawl/Review
            # (routes_pipeline_jobs.py) — fehlt der Job, wurde der Cache
            # geleert (z.B. durch /api/reset). Richtiger Rueckgabewert ist
            # True (abbrechen), sonst schreibt der Thread weiter in die
            # gerade geleerte Datenbank. Vorher lieferte diese Stelle False.
            job = _trade_jobs.get(job_id)
            if job is None:
                return True
            return bool(job.get("cancel_requested"))

    return cancel_check


def _finish_job(job_id: str, db_type: str, result: dict):
    """Gemeinsamer Abschluss: Status bestimmen, In-Memory + DB aktualisieren."""
    with _trade_jobs_lock:
        cancelled = _trade_jobs.get(job_id, {}).get("cancel_requested", False)
    # AENDERUNG [19.09.2026]: BH-16 — ein Ergebnis mit "error" (etwa die
    # gescheiterte Modellpruefung der Exporter-Recherche) endet als 'error';
    # trade.js zeigt dann job.error statt eines gruenen "abgeschlossen".
    final_status = job_endstatus(cancelled, result)
    abschluss = {"status": final_status, "summary": result}
    if final_status == "error":
        abschluss["error"] = result["error"]
    _mark_trade_job_done(job_id, abschluss)
    try:
        with get_db() as conn:
            save_job_state(conn, job_id, db_type, final_status, result)
    except Exception as exc:
        # AENDERUNG [30.08.2026]: sichtbar machen statt still schlucken —
        # sonst bleibt der Job in background_jobs ewig auf 'running', ohne
        # dass irgendwo etwas auftaucht. Nur logger, kein log_error (s.o.).
        logger.warning(
            "[Trade-Jobs] Endstatus '%s' fuer %s nicht persistiert: %s",
            final_status, job_id, exc,
        )


def _fail_job(job_id: str, db_type: str, exc: Exception):
    """Gemeinsame Fehlerbehandlung fuer Job-Threads."""
    # AENDERUNG [19.09.2026]: BH-04 — Meldung mit Referenz-ID statt str(e);
    # der volle Text steht nur im error_log (siehe error_responses).
    meldung = melde_fehler(
        "trade_jobs", "Der Trade-Job ist mit einem Fehler abgebrochen.", exc)
    _mark_trade_job_done(job_id, {"status": "error", "error": meldung})
    try:
        with get_db() as conn:
            save_job_state(conn, job_id, db_type, "error", error_message=meldung)
    except Exception as persist_exc:
        # AENDERUNG [30.08.2026]: sichtbar machen statt still schlucken (s.o.).
        logger.warning(
            "[Trade-Jobs] Fehlerstatus fuer %s nicht persistiert: %s",
            job_id, persist_exc,
        )
    log_error("trade_jobs", "background_error", str(exc))


def _run_trade_fetch_thread(job_id: str, sources: list[str] | None, years_back: int):
    """Strukturdaten-Fetch in eigenem Thread (synchron, reine HTTP-Calls)."""
    try:
        from trade_pipeline import run_trade_fetch

        result = run_trade_fetch(
            sources=sources,
            years_back=years_back,
            progress_callback=_make_progress_cb(job_id),
            cancel_check=_make_cancel_check(job_id),
        )
        _finish_job(job_id, "trade_fetch", result)
    except Exception as e:
        _fail_job(job_id, "trade_fetch", e)


def _run_research_thread(job_id: str, exporter_group: str | None):
    """LLM-Exporter-Recherche in eigenem Thread mit Event-Loop (Crawl4AI)."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        from llm_exporter_research import research_all_exporters

        result = loop.run_until_complete(
            research_all_exporters(
                progress_callback=_make_progress_cb(job_id),
                cancel_check=_make_cancel_check(job_id),
                only_group=exporter_group,
                job_id=job_id,
            )
        )
        _finish_job(job_id, "exporter_research", result)
    except Exception as e:
        _fail_job(job_id, "exporter_research", e)
    finally:
        loop.close()


def _start_job(job_type: str, thread_target, thread_args: tuple, label: str):
    """Gemeinsamer Job-Start: 409-Check, Init, DB-Persistenz, Thread."""
    _cleanup_old_trade_jobs()
    db_type = _JOB_DB_TYPES[job_type]
    job_id = None
    try:
        with _trade_jobs_lock:
            running_job_id = next(
                (
                    jid
                    for jid, job in _trade_jobs.items()
                    if job.get("status") == "running"
                    and job.get("job_type") == job_type
                ),
                None,
            )
            if running_job_id:
                return JSONResponse(
                    status_code=409,
                    content={
                        "error": f"Ein {label} laeuft bereits.",
                        "job_id": running_job_id,
                    },
                )
            job_id = str(uuid.uuid4())[:8]
            _trade_jobs[job_id] = {
                "status": "running",
                "job_type": job_type,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "progress": {},
            }
        with get_db() as conn:
            save_job_state(conn, job_id, db_type, "running", {})
        thread = threading.Thread(
            target=thread_target, args=(job_id, *thread_args), daemon=True
        )
        thread.start()
        return {"job_id": job_id, "status": "started"}
    except Exception as e:
        if job_id is not None:
            with _trade_jobs_lock:
                _trade_jobs.pop(job_id, None)
        log_error("trade_jobs", "start_error", str(e))
        return JSONResponse(
            status_code=500,
            content={"error": melde_fehler(
                "trade_jobs", f"{label} konnte nicht gestartet werden.", e)},
        )


@router.post("/api/trade/jobs/fetch")
def start_trade_fetch(body: TradeFetchInput):
    """Startet den Strukturdaten-Fetch (Comtrade/ICO/...) als Background-Job."""
    # Quellen vorab validieren — Fail-Fast statt Fehler erst im Thread
    from trade_pipeline import CONNECTORS

    if body.sources:
        unknown = [s for s in body.sources if s not in CONNECTORS]
        if unknown:
            raise HTTPException(
                status_code=422,
                detail=f"Unbekannte Quellen: {unknown}. "
                f"Verfuegbar: {sorted(CONNECTORS.keys())}",
            )
    if body.years_back < 1 or body.years_back > 20:
        raise HTTPException(status_code=422, detail="years_back muss 1-20 sein")
    return _start_job(
        "fetch",
        _run_trade_fetch_thread,
        (body.sources, body.years_back),
        "Trade-Daten-Fetch",
    )


@router.post("/api/trade/jobs/research")
def start_trade_research(body: TradeResearchInput):
    """Startet die LLM-Exporter-Recherche als Background-Job."""
    if body.exporter_group:
        with get_db() as conn:
            row = conn.execute(
                "SELECT 1 FROM exporter_mapping WHERE parent_importer = ? LIMIT 1",
                (body.exporter_group,),
            ).fetchone()
        if not row:
            raise HTTPException(
                status_code=404,
                detail=f"Exporter-Gruppe '{body.exporter_group}' nicht gefunden",
            )
    return _start_job(
        "research",
        _run_research_thread,
        (body.exporter_group,),
        "Exporter-Recherche",
    )


@router.get("/api/trade/jobs/status/{job_id}")
def trade_job_status(job_id: str):
    """Poll des Job-Fortschritts."""
    with _trade_jobs_lock:
        job = _trade_jobs.get(job_id)
        if job:
            return {"job_id": job_id, **job}

    # AENDERUNG [30.08.2026]: DB-Fallback nach der 1h-Retention.
    # Root Cause: Der Endpoint las nur den In-Memory-Cache; eine Stunde nach
    # Abschluss antwortete er 404, obwohl background_jobs die Zeile hat —
    # der Runs-Tab meldete dann faelschlich "Job nicht mehr im Speicher".
    with get_db() as conn:
        db_job = load_job_by_id(conn, job_id)
    if not db_job:
        raise HTTPException(status_code=404, detail="Job not found")
    db_zu_intern = {v: k for k, v in _JOB_DB_TYPES.items()}
    return {
        "job_id": job_id,
        "status": db_job["status"],
        "job_type": db_zu_intern.get(db_job["job_type"], db_job["job_type"]),
        "started_at": db_job["started_at"],
        "progress": db_job["progress"],
        "error": db_job.get("error_message"),
    }


@router.post("/api/trade/jobs/cancel/{job_id}")
def cancel_trade_job(job_id: str):
    """Abbruch eines laufenden Trade-Jobs anfordern."""
    with _trade_jobs_lock:
        job = _trade_jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        if job.get("status") != "running":
            return {"message": "Job laeuft nicht mehr.", "status": job.get("status")}
        job["cancel_requested"] = True
        return {"message": "Abbruch angefordert.", "job_id": job_id}


@router.get("/api/trade/jobs")
def list_trade_jobs():
    """Alle Trade-Jobs (neueste zuerst)."""
    _cleanup_old_trade_jobs()
    with _trade_jobs_lock:
        result = [
            {
                "job_id": jid,
                "status": job.get("status"),
                "job_type": job.get("job_type"),
                "started_at": job.get("started_at"),
                "progress": job.get("progress", {}),
                "summary": job.get("summary"),
                "error": job.get("error"),
            }
            for jid, job in _trade_jobs.items()
        ]
    result.sort(key=lambda j: j.get("started_at") or "", reverse=True)
    return {"jobs": result}
