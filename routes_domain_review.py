"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Domain-Reviewer — LLM-Vorpruefung entdeckter Domains als
              Hintergrund-Job, plus manuelle Review-Korrektur.
              Aus routes_domain.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# routes_domain.py lag bei 639 Zeilen und enthielt zwei klar getrennte
# Aufgaben: das CRUD fuer Roaster- und Importer-Domains und den
# LLM-Reviewer mit eigener Job-Registry, eigenem Thread und eigenen
# Status-Endpoints. Der Schnitt verlaeuft entlang dieser Grenze; das CRUD
# bleibt in routes_domain.py.

import asyncio
import threading
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator

from database import get_db, save_job_state, update_job_progress
from error_responses import melde_fehler
from helpers import log_error, log_audit

router = APIRouter()

# ──Domain Reviewer (LLM-Vorpruefung) ──────────────────

_review_jobs: dict[str, dict] = {}
_review_jobs_lock = threading.Lock()


# AENDERUNG [25.08.2026]: F-18 des Fix-Plans — laufenden Jobs den Abbruch
# signalisieren, bevor der Cache geleert wird.
# Root Cause: /api/reset leerte nur die Dicts, beendete aber keinen Thread.
# Der Thread lief weiter, schrieb neue Zeilen in die gerade geleerte Datenbank
# und setzte roaster_domains.crawled = 1 — nach dem "Zuruecksetzen" standen
# also wieder Daten in der DB und Domains galten als gecrawlt, obwohl ihre
# Lots geloescht waren.
def cancel_running_review_jobs() -> int:
    """Setzt das Abbruch-Flag auf allen laufenden Jobs. Liefert deren Anzahl."""
    betroffen = 0
    with _review_jobs_lock:
        for job in _review_jobs.values():
            if job.get("status") in ("running", "pending"):
                job["cancel_requested"] = True
                betroffen += 1
    return betroffen


# AENDERUNG [25.08.2026]: F-41 des Fix-Plans — Retention fuer Review-Jobs.
# Root Cause: _review_jobs war die einzige der fuenf Job-Registries ohne
# Aufraeummechanismus (Crawl, Korrektur, Gap-Fill und Trade raeumen nach einer
# Stunde auf). Da nach jedem Domain-Adopt automatisch ein Review startet,
# wuchs das Dict im Dauerbetrieb stetig.
_REVIEW_JOB_RETENTION = timedelta(hours=1)
_REVIEW_JOB_DONE_STATUSES = {"completed", "error", "cancelled"}


def _mark_review_job_done(job_id: str, patch: dict) -> None:
    """Aktualisiert einen Review-Job und stempelt _completed_at.

    NIMMT DIE SPERRE SELBST. Aufrufer duerfen _review_jobs_lock nicht bereits
    halten — threading.Lock ist nicht reentrant, und genau diese
    Verschachtelung hat am 26.08.2026 den Reviewer eingefroren.
    """
    with _review_jobs_lock:
        job = _review_jobs.get(job_id)
        if job is not None:
            job.update(patch)
            if patch.get("status") in _REVIEW_JOB_DONE_STATUSES:
                job["_completed_at"] = datetime.now(timezone.utc).isoformat()


def _cleanup_old_review_jobs(now: datetime | None = None) -> int:
    """Entfernt abgeschlossene Review-Jobs nach Ablauf der Retention."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - _REVIEW_JOB_RETENTION
    removed = 0
    with _review_jobs_lock:
        for job_id, job in list(_review_jobs.items()):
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
                del _review_jobs[job_id]
                removed += 1
    return removed


def clear_review_jobs_cache() -> int:
    """Clear in-memory review jobs and return removed count."""
    with _review_jobs_lock:
        removed = len(_review_jobs)
        _review_jobs.clear()
        return removed


def _run_review_thread(job_id: str):
    """Run domain review in a separate thread with its own event loop."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        from llm_review import review_all_unreviewed

        def progress_callback(current, total, domain_url, verdict):
            progress = {
                "reviewed": current,
                "total": total,
                "current_domain": domain_url,
                "last_verdict": verdict,
            }
            with _review_jobs_lock:
                # AENDERUNG [25.08.2026]: F-18 — Job kann durch /api/reset
                # bereits geleert sein; ohne Guard KeyError im Thread.
                job = _review_jobs.get(job_id)
                if job is not None:
                    job.update(progress)
            try:
                with get_db() as conn:
                    update_job_progress(conn, job_id, progress)
            except Exception:
                pass

        def cancel_check() -> bool:
            with _review_jobs_lock:
                # AENDERUNG [25.08.2026]: F-18 — fehlt der Job, wurde er
                # geleert (z.B. durch /api/reset). Richtiger Rueckgabewert ist
                # True (abbrechen), sonst schreibt der Thread weiter in die
                # gerade geleerte Datenbank.
                job = _review_jobs.get(job_id)
                if job is None:
                    return True
                return job.get("cancel_requested", False)

        result = loop.run_until_complete(
            review_all_unreviewed(
                progress_callback=progress_callback,
                cancel_check=cancel_check,
            )
        )

        # AENDERUNG [26.08.2026]: Sperre NICHT ueber den Helferaufruf halten.
        # Root Cause: _mark_review_job_done nimmt _review_jobs_lock selbst.
        # threading.Lock ist nicht reentrant — der Arbeitsthread blockierte
        # hier auf einer Sperre, die er selbst hielt, und gab sie nie wieder
        # frei. Folge im Lauf vom 26.08.2026: die Schleife meldete 144/144
        # geprueft, der Job blieb dauerhaft auf "running", und JEDER Zugriff
        # auf /api/review/status, /cancel und /start blockierte unbegrenzt.
        # Ein weiterer Review liess sich bis zum Serverneustart nicht starten.
        # Die Urteile selbst gingen nicht verloren — sie werden je Domain
        # geschrieben, nicht am Ende.
        #
        # Behoben durch kurze kritische Abschnitte statt einer reentranten
        # Sperre: RLock haette den Fall verdeckt, statt die Verschachtelung
        # zu beseitigen.
        with _review_jobs_lock:
            job = _review_jobs.get(job_id)
            final_status = (
                "cancelled"
                if job is None or job.get("cancel_requested")
                else "completed"
            )

        # AENDERUNG [25.08.2026]: F-18 — Guard analog zu den uebrigen Zugriffen
        _mark_review_job_done(job_id, {"status": final_status, **result})

        with _review_jobs_lock:
            job = _review_jobs.get(job_id) or {}
            progress = {
                k: job.get(k, 0)
                for k in ["reviewed", "total", "current_domain", "last_verdict"]
            }
        try:
            with get_db() as conn:
                save_job_state(conn, job_id, "domain_review", final_status, progress)
        except Exception:
            pass

    except Exception as e:
        # AENDERUNG [26.08.2026]: ebenfalls ohne aeussere Sperre — derselbe
        # Deadlock haette jeden Fehler waehrend des Reviews eingefroren.
        # AENDERUNG [19.09.2026]: BH-04 — Meldung mit Referenz-ID statt str(e);
        # der volle Text steht nur im error_log (siehe error_responses).
        meldung = melde_fehler(
            "domain_review", "Der Domain-Review ist mit einem Fehler abgebrochen.", e)
        _mark_review_job_done(job_id, {"status": "error", "error": meldung})
        try:
            with get_db() as conn:
                save_job_state(
                    conn, job_id, "domain_review", "error", error_message=meldung
                )
        except Exception:
            pass
        log_error("domain_review", "background_error", str(e))
    finally:
        loop.close()


def _start_review_job() -> dict:
    """Start review background job. Returns {job_id, status} or {error, job_id} if already running."""
    # AENDERUNG [25.08.2026]: F-41 — abgelaufene Jobs vor dem Start aufraeumen
    _cleanup_old_review_jobs()
    with _review_jobs_lock:
        for jid, job in _review_jobs.items():
            if job.get("status") == "running":
                return {"error": "Ein Review laeuft bereits.", "job_id": jid}
        job_id = str(uuid.uuid4())[:8]
        _review_jobs[job_id] = {
            "status": "running",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "total": 0,
            "reviewed": 0,
            "current_domain": "",
            "last_verdict": "",
        }
    with get_db() as conn:
        save_job_state(
            conn,
            job_id,
            "domain_review",
            "running",
            {"reviewed": 0, "total": 0, "current_domain": "", "last_verdict": ""},
        )
    thread = threading.Thread(target=_run_review_thread, args=(job_id,), daemon=True)
    thread.start()
    return {"job_id": job_id, "status": "started"}


@router.post("/api/review/start")
def start_review():
    """Start domain review as background job (manueller Button)."""
    return _start_review_job()


@router.get("/api/review/status/{job_id}")
def review_status(job_id: str):
    """Poll review job progress."""
    with _review_jobs_lock:
        job = _review_jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Review-Job nicht gefunden")
        return {"job_id": job_id, **job}


@router.post("/api/review/cancel/{job_id}")
def cancel_review(job_id: str):
    """Cancel a running review job."""
    with _review_jobs_lock:
        job = _review_jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Review-Job nicht gefunden")
        if job.get("status") != "running":
            return {"message": "Job laeuft nicht mehr"}
        job["cancel_requested"] = True
        return {"message": "Abbruch angefordert"}


# AENDERUNG [25.08.2026]: F-34 des Fix-Plans — 'pending' zum Zuruecksetzen.
# Ohne diese Moeglichkeit liess sich ein Fehlurteil (etwa aus einem
# Netzwerkfehler waehrend des Reviews) nur per direktem DB-Zugriff korrigieren.
# 'pending' setzt review_status zurueck auf NULL; der naechste Review-Lauf
# nimmt die Domain dann wieder auf.
REVIEW_STATUS_ZURUECKSETZEN = "pending"


class ReviewOverride(BaseModel):
    review_status: str
    review_reason: str = ""

    @field_validator("review_status")
    @classmethod
    def validate_status(cls, v):
        erlaubt = ("approved", "false_positive", REVIEW_STATUS_ZURUECKSETZEN)
        if v not in erlaubt:
            raise ValueError(
                f"review_status muss einer von {erlaubt} sein"
            )
        return v


# AENDERUNG [25.08.2026]: F-11 des Fix-Plans — Domain-Typ ist jetzt Teil des
# Pfades.
# Root Cause: roaster_domains und importer_domains haben getrennte
# AUTOINCREMENT-Sequenzen, dieselbe id existiert also in beiden Tabellen. Der
# alte Endpoint kannte nur die id, durchsuchte beide Tabellen in fester
# Reihenfolge (roaster zuerst) und kehrte beim ersten Treffer zurueck. Ein
# Klick auf das Review-Badge im Importer-Tab setzte damit die gleichnamige
# Roaster-Domain auf false_positive — die wurde still vom Crawl ausgeschlossen
# (llm_scraper filtert auf review_status IS NULL OR 'approved'), waehrend die
# eigentlich gemeinte Importer-Domain unveraendert blieb. Die Oberflaeche
# meldete Erfolg.
_REVIEW_TABELLEN = {
    "roaster": "roaster_domains",
    "importer": "importer_domains",
}


@router.put("/api/review/{domain_type}/{domain_id}")
def override_review(domain_type: str, domain_id: int, body: ReviewOverride):
    """Manueller Override des Review-Status einer Domain.

    Args:
        domain_type: 'roaster' oder 'importer' — ohne diese Angabe ist die id
                     ueber beide Tabellen hinweg nicht eindeutig.
    """
    table = _REVIEW_TABELLEN.get(domain_type)
    if table is None:
        raise HTTPException(
            status_code=400,
            detail=f"Ungueltiger domain_type '{domain_type}'. "
                   f"Erlaubt: {', '.join(sorted(_REVIEW_TABELLEN))}",
        )

    with get_db() as conn:
        row = conn.execute(
            f"SELECT id FROM {table} WHERE id = ?", (domain_id,)
        ).fetchone()
        if not row:
            raise HTTPException(
                status_code=404,
                detail=f"Domain {domain_id} in {domain_type}-Domains nicht gefunden",
            )
        # 'pending' schreibt NULL — sonst wuerde der Crawl-Filter
        # (review_status IS NULL OR 'approved') die Domain weiterhin
        # ausschliessen.
        zu_setzen = (
            None if body.review_status == REVIEW_STATUS_ZURUECKSETZEN
            else body.review_status
        )
        conn.execute(
            f"""UPDATE {table}
                SET review_status = ?, review_reason = ?, review_ts = ?, review_model = 'manual'
                WHERE id = ?""",
            (
                zu_setzen,
                body.review_reason,
                datetime.now(timezone.utc).isoformat(),
                domain_id,
            ),
        )
        log_audit(
            "review_override",
            f"Domain {domain_id} ({table}) manuell auf {body.review_status} gesetzt",
            conn=conn,
        )
    return {
        "message": "Review-Status aktualisiert",
        "review_status": body.review_status,
    }


# Alte Route bewusst erhalten, aber ohne Ratespiel: sie meldet klar, dass der
# Typ fehlt, statt stillschweigend die falsche Tabelle zu treffen.
@router.put("/api/review/{domain_id}")
def override_review_ohne_typ(domain_id: int, body: ReviewOverride):
    """Veraltete Route ohne Domain-Typ — liefert 400 mit Hinweis."""
    raise HTTPException(
        status_code=400,
        detail=(
            "Diese Route ist veraltet: die Domain-ID ist ueber roaster_domains "
            "und importer_domains hinweg nicht eindeutig. Bitte "
            f"PUT /api/review/<roaster|importer>/{domain_id} verwenden."
        ),
    )
