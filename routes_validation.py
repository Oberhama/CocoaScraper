"""
Author: rahn
Datum: 05.05.2026
Version: 1.0
Beschreibung: LLM-gestuetzter Korrektur-Pass fuer geflaggte roaster_lot_clean-Eintraege.
              Liest source_url, fragt zweites Modell nach korrekten Feldwerten,
              schreibt Korrekturen zurueck und bereinigt validation_flags.
"""

import json
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from database import get_db, lade_gespeicherten_job, spiegle_job_status
from error_responses import melde_fehler
from helpers import log_audit
from llm_config import _get_validation_model
from provider_routing import pruefe_modell
# AENDERUNG [25.08.2026]: F-16 — LLM-Korrekturen muessen die
# Plausibilisierung ebenfalls bestehen
# AENDERUNG [25.08.2026]: F-56 — Hilfsfunktionen und Nachschlagetabellen
# liegen jetzt in validation_helpers.py.
from validation_helpers import (
    _ALLOWED_CORRECTION_FIELDS,
    _CORRECTION_PROMPT,
    _LLM_NEEDED,
    _call_llm_correction,
    _fetch_source,
    _konfidenz,
    _load_flags,
    _pruefe_korrekturwerte,
    _remaining_flags_after_correction,
)
# AENDERUNG [25.08.2026]: F-05 des Fix-Plans — abgesicherte Abrufe

logger = logging.getLogger(__name__)
router = APIRouter()

# In-Memory Job-State (analog zu crawl-Jobs)
_correction_jobs: dict[str, dict] = {}
_correction_jobs_lock = threading.Lock()
# AENDERUNG 05.05.2026: Abgeschlossene Jobs nach Retention aus dem Speicher entfernen.
_CORRECTION_JOB_RETENTION = timedelta(hours=1)
_CORRECTION_JOB_DONE_STATUSES = {"completed", "error", "cancelled"}


# AENDERUNG [25.08.2026]: F-18 des Fix-Plans — laufenden Jobs den Abbruch
# signalisieren, bevor der Cache geleert wird.
# Root Cause: /api/reset leerte nur die Dicts, beendete aber keinen Thread.
# Der Thread lief weiter, schrieb neue Zeilen in die gerade geleerte Datenbank
# und setzte roaster_domains.crawled = 1 — nach dem "Zuruecksetzen" standen
# also wieder Daten in der DB und Domains galten als gecrawlt, obwohl ihre
# Lots geloescht waren.
def cancel_running_correction_jobs() -> int:
    """Setzt das Abbruch-Flag auf allen laufenden Jobs. Liefert deren Anzahl."""
    betroffen = 0
    with _correction_jobs_lock:
        for job in _correction_jobs.values():
            if job.get("status") in ("running", "pending"):
                job["cancelled"] = True
                betroffen += 1
    return betroffen


def _cleanup_old_jobs(now: datetime | None = None) -> int:
    """Entfernt abgeschlossene In-Memory-Jobs nach Ablauf der Retention."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - _CORRECTION_JOB_RETENTION
    removed = 0
    with _correction_jobs_lock:
        for job_id, job in list(_correction_jobs.items()):
            completed_at = job.get("_completed_at")
            if not completed_at:
                continue
            try:
                completed_dt = datetime.fromisoformat(completed_at)
            except ValueError:
                logger.warning("Ungueltiger _completed_at-Wert fuer Job %s", job_id)
                continue
            if completed_dt.tzinfo is None:
                completed_dt = completed_dt.replace(tzinfo=timezone.utc)
            if completed_dt < cutoff:
                del _correction_jobs[job_id]
                removed += 1
    return removed


def _is_correction_cancelled(job_id: str) -> bool:
    """Prueft den Abbruchstatus eines Korrektur-Jobs threadsicher."""
    with _correction_jobs_lock:
        # AENDERUNG [30.08.2026]: F-18-Guard wie bei Crawl/Review — fehlt
        # der Job (Cache geleert), gilt er als abgebrochen, sonst schriebe
        # der Thread weiter in die gerade geleerte Datenbank.
        job = _correction_jobs.get(job_id)
        if job is None:
            return True
        return bool(job.get("cancelled"))


# AENDERUNG 05.05.2026: LLM gibt manchmal Kurznamen zurueck (z.B. "processing" statt "processing_method")
# Mapping: LLM-Feldname → echter DB-Spaltenname
_FIELD_ALIAS = {
    "processing": "processing_method",
    "process": "processing_method",
    "country": "origin_country",
    "origin": "origin_country",
    "volume": "volume_kg",
    "altitude": "altitude_masl",
}

def _run_correction_thread(job_id: str) -> None:
    """Hintergrundthread: iteriert geflaggte Lots und korrigiert via LLM."""
    def _update(patch: dict) -> None:
        # AENDERUNG 05.05.2026: Terminale Jobs fuer Retention-Cleanup markieren.
        if patch.get("status") in _CORRECTION_JOB_DONE_STATUSES:
            patch = {**patch, "_completed_at": datetime.now(timezone.utc).isoformat()}
        with _correction_jobs_lock:
            job = _correction_jobs.get(job_id)
            if job is not None:
                job.update(patch)
                kopie = dict(job)
        # AENDERUNG [19.09.2026]: BH-44 — Statuswechsel ueberdauern einen
        # Neustart (background_jobs), wie bei Crawl- und Trade-Jobs.
        if job is not None and "status" in patch:
            spiegle_job_status(job_id, "correction", kopie)

    _update({"status": "running", "started_at": datetime.now(timezone.utc).isoformat()})

    try:
        with get_db() as conn:
            rows = conn.execute(
                # AENDERUNG [19.09.2026]: BH-22 — region/price_fob/report_year
                # mitladen. Ohne region lief die Nachpruefung von
                # country_region_mismatch mit None ins Leere.
                "SELECT id, source_url, origin_country, region, variety, "
                "processing_method, volume_kg, price_fob, report_year, "
                "altitude_masl, validation_flags "
                "FROM roaster_lot_clean WHERE validation_flags IS NOT NULL"
            ).fetchall()

        candidates = []
        for r in rows:
            # AENDERUNG [25.08.2026]: F-12 — gemeinsame Lesefunktion (SSOT)
            flags = _load_flags(r["validation_flags"], r["id"])
            if not flags:
                continue
            flag_keys = {f.split(":")[0] for f in flags}
            if flag_keys & _LLM_NEEDED:
                candidates.append(dict(r))

        total = len(candidates)
        _update({"total": total, "processed": 0, "corrected": 0, "errors": 0})
        logger.info("LLM-Korrektur: %d Lots zu pruefen", total)

        # URLs gruppieren um doppelte Fetches zu vermeiden
        url_cache: dict[str, str] = {}
        corrected_count = 0

        for idx, lot in enumerate(candidates):
            if _is_correction_cancelled(job_id):
                break

            url = lot.get("source_url") or ""
            if url not in url_cache:
                url_cache[url] = _fetch_source(url)
            source_text = url_cache[url]

            flags = _load_flags(lot["validation_flags"], lot.get("id"))
            flag_keys = {f.split(":")[0] for f in flags}
            relevant_flags = [f for f in flags if f.split(":")[0] in _LLM_NEEDED]

            # AENDERUNG [19.09.2026]: BH-22 — das Land war als "roaster:"
            # beschriftet, die Region fehlte ganz.
            lot_summary = (
                f"origin_country: {lot.get('origin_country')} | "
                f"region: {lot.get('region')} | "
                f"price_fob: {lot.get('price_fob')} | "
                f"report_year: {lot.get('report_year')} | "
                f"variety: {lot.get('variety')} | "
                f"processing: {lot.get('processing_method')} | "
                f"volume_kg: {lot.get('volume_kg')} | "
                f"altitude_masl: {lot.get('altitude_masl')}"
            )
            prompt = _CORRECTION_PROMPT.format(
                lot_summary=lot_summary,
                flag_list="\n".join(f"- {f}" for f in relevant_flags),
                source_excerpt=source_text or "[keine Quelle verfuegbar]",
            )

            result = _call_llm_correction(prompt)
            # AENDERUNG [19.09.2026]: BH-22 — robust gegen confidence als Text
            # und corrections, die kein Objekt sind.
            raw_corrections = result.get("corrections") if isinstance(result, dict) else None
            if _konfidenz(result) >= 0.6 and isinstance(raw_corrections, dict):
                # AENDERUNG 05.05.2026: Feldnamen normalisieren + Whitelist pruefen
                # AENDERUNG [25.08.2026]: F-16 — zusaetzlich die WERTE pruefen.
                corrections = _pruefe_korrekturwerte(
                    {
                        _FIELD_ALIAS.get(k, k): v
                        for k, v in raw_corrections.items()
                        if _FIELD_ALIAS.get(k, k) in _ALLOWED_CORRECTION_FIELDS
                    },
                    lot.get("id"),
                )
                if corrections:
                    # AENDERUNG 10.06.2026: Bereinigung ueber _FLAG_TO_FIELD-Mapping
                    # AENDERUNG [25.08.2026]: Welle 6.2 — den Lot-Stand
                    # mitgeben, damit Flags nur verschwinden, wenn der neue
                    # Wert sie tatsaechlich aufloest.
                    remaining_flags = _remaining_flags_after_correction(
                        flags, corrections, dict(lot)
                    )
                    # Korrekturen + Flag-Update schreiben
                    set_parts = ", ".join(f"{k} = ?" for k in corrections)
                    set_values = list(corrections.values())
                    flags_json = json.dumps(remaining_flags) if remaining_flags else None
                    with get_db() as conn:
                        conn.execute(
                            f"UPDATE roaster_lot_clean SET {set_parts}, "
                            f"validation_flags = ? WHERE id = ?",
                            set_values + [flags_json, lot["id"]],
                        )
                    corrected_count += 1
                    logger.info(
                        "Lot %d korrigiert: %s (confidence=%.2f)",
                        lot["id"], corrections, _konfidenz(result)
                    )

            _update({"processed": idx + 1, "corrected": corrected_count,
                     "current_lot_id": lot["id"]})

        status = "cancelled" if _is_correction_cancelled(job_id) else "completed"
        _update({"status": status, "processed": total})
        log_audit("llm_correction", f"Abgeschlossen: {corrected_count}/{total} Lots korrigiert")

    except Exception as e:
        # AENDERUNG [19.09.2026]: BH-04 — Meldung mit Referenz-ID statt str(e);
        # der volle Text steht nur im error_log (siehe error_responses).
        meldung = melde_fehler(
            "validation", "Der Korrektur-Pass ist mit einem Fehler abgebrochen.", e)
        _update({"status": "error", "error": meldung})


# Flags die regelbasiert ohne LLM behoben werden koennen
_AUTO_FIXABLE_FLAGS = {"variety_is_species", "variety_is_grade", "processing_normalized"}


# ── Endpoints ────────────────────────────────────────────────────────────────

@router.post("/api/validate/correct")
def start_llm_correction():
    """Startet LLM-Korrektur-Pass fuer alle geflaggten Lots."""
    _cleanup_old_jobs()
    # Ein laufender Job ist der massgebliche Zustand, auch wenn Modell-
    # konfiguration oder Datenbestand waehrenddessen geaendert wurden.
    with _correction_jobs_lock:
        laufend = next(
            (jid for jid, job in _correction_jobs.items()
             if job.get("status") in ("pending", "running")),
            None,
        )
    if laufend:
        return JSONResponse(
            status_code=409,
            content={"error": "Eine LLM-Korrektur laeuft bereits.",
                     "job_id": laufend},
        )

    with get_db() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM roaster_lot_clean WHERE validation_flags IS NOT NULL"
        ).fetchone()[0]
    if count == 0:
        return {"message": "Keine geflaggten Lots vorhanden.", "started": False}

    # AENDERUNG [19.09.2026]: Modell vor dem Start pruefen (siehe
    # routes_gapfill.start_gapfill) — sonst laeuft der Pass bei ungueltigem
    # Token durch alle geflaggten Lots und korrigiert still nichts.
    hinweis = pruefe_modell(_get_validation_model())
    if hinweis:
        return JSONResponse(status_code=503, content={"error": hinweis, "started": False})

    # AENDERUNG [25.08.2026]: F-41 des Fix-Plans — Doppelstart verhindern.
    # Root Cause: Crawl- und Trade-Jobs pruefen konsequent auf einen bereits
    # laufenden Job (409). Dieser Endpoint tat das nicht: ein zweiter Klick
    # erzeugte einen zweiten Thread, der dieselben geflaggten Lots verarbeitet
    # — mit doppelten LLM-Kosten und konkurrierenden UPDATEs auf denselben
    # Zeilen (letzter Schreiber gewinnt). Der Frontend-Button schuetzt nicht
    # gegen einen zweiten Browser-Tab.
    with _correction_jobs_lock:
        laufend = next(
            (jid for jid, j in _correction_jobs.items()
             if j.get("status") in ("pending", "running")),
            None,
        )
        if laufend:
            return JSONResponse(
                status_code=409,
                content={"error": "Eine LLM-Korrektur laeuft bereits.",
                         "job_id": laufend},
            )
        job_id = str(uuid.uuid4())[:8]
        _correction_jobs[job_id] = {"status": "pending", "job_id": job_id, "total": count}

    t = threading.Thread(target=_run_correction_thread, args=(job_id,), daemon=True)
    t.start()
    log_audit("llm_correction", f"Job {job_id} gestartet ({count} geflaggte Lots)")
    return {"job_id": job_id, "flagged_lots": count, "message": "LLM-Korrektur gestartet."}


@router.get("/api/validate/correct/{job_id}")
def correction_status(job_id: str):
    """Status eines laufenden Korrektur-Jobs."""
    _cleanup_old_jobs()
    with _correction_jobs_lock:
        job = _correction_jobs.get(job_id)
        if job:
            job = dict(job)
    if not job:
        # AENDERUNG [19.09.2026]: BH-44 — nach einem Neustart den gespeicherten
        # Stand liefern (mark_jobs_abandoned setzt ihn auf 'error').
        job = lade_gespeicherten_job(job_id, "correction")
    if not job:
        return JSONResponse(status_code=404, content={"error": "Job nicht gefunden."})
    return job


@router.post("/api/validate/autofix")
def run_auto_fix():
    """Regelbasierter Auto-Fix: bereinigt Flags ohne LLM (variety_is_species/grade, processing_normalized)."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, validation_flags FROM roaster_lot_clean WHERE validation_flags IS NOT NULL"
        ).fetchall()

    fixed_lots = 0
    fixed_flags = 0
    # AENDERUNG [25.08.2026]: F-12 — defekte Flag-Werte sichtbar machen
    skipped_invalid = 0

    with get_db() as conn:
        for r in rows:
            flags = _load_flags(r["validation_flags"], r["id"])
            if not flags:
                # AENDERUNG [25.08.2026]: F-12 — defekten Wert nicht dauerhaft
                # mitschleppen, sondern auf NULL setzen und sichtbar zaehlen.
                if r["validation_flags"]:
                    conn.execute(
                        "UPDATE roaster_lot_clean SET validation_flags = NULL WHERE id = ?",
                        (r["id"],),
                    )
                    skipped_invalid += 1
                continue
            flag_keys = {f.split(":")[0] for f in flags}
            if not (flag_keys & _AUTO_FIXABLE_FLAGS):
                continue

            updates: dict = {}
            remaining_flags = []

            for flag in flags:
                key = flag.split(":")[0]
                if key in ("variety_is_species", "variety_is_grade"):
                    updates["variety"] = None
                    fixed_flags += 1
                elif key == "processing_normalized":
                    # Format: processing_normalized:old->new
                    parts = flag.split(":")
                    if len(parts) >= 2 and "->" in parts[1]:
                        canonical = parts[1].split("->")[1]
                        updates["processing_method"] = canonical
                        fixed_flags += 1
                    else:
                        remaining_flags.append(flag)
                else:
                    remaining_flags.append(flag)

            if not updates:
                continue

            set_parts = ", ".join(f"{k} = ?" for k in updates)
            set_values = list(updates.values())
            flags_json = json.dumps(remaining_flags) if remaining_flags else None
            conn.execute(
                f"UPDATE roaster_lot_clean SET {set_parts}, validation_flags = ? WHERE id = ?",
                set_values + [flags_json, r["id"]],
            )
            fixed_lots += 1

    log_audit(
        "auto_fix",
        f"Auto-Fix: {fixed_flags} Flags in {fixed_lots} Lots bereinigt, "
        f"{skipped_invalid} defekte Flag-Werte bereinigt",
    )
    meldung = f"{fixed_lots} Lots korrigiert ({fixed_flags} Flags bereinigt)."
    if skipped_invalid:
        meldung += f" {skipped_invalid} defekte Flag-Werte entfernt."
    return {
        "fixed_lots": fixed_lots,
        "fixed_flags": fixed_flags,
        "skipped_invalid": skipped_invalid,
        "message": meldung,
    }


@router.get("/api/validate/flags/summary")
def flags_summary():
    """Zusammenfassung aller gesetzten validation_flags."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT validation_flags FROM roaster_lot_clean WHERE validation_flags IS NOT NULL"
        ).fetchall()
    counts: dict[str, int] = {}
    ungueltig = 0
    for r in rows:
        flags = _load_flags(r["validation_flags"])
        if not flags and r["validation_flags"]:
            ungueltig += 1
            continue
        for f in flags:
            key = f.split(":")[0]
            counts[key] = counts.get(key, 0) + 1
    total_flagged = len(rows)
    # AENDERUNG [25.08.2026]: F-12 — defekte Werte ausweisen statt verschwinden
    # zu lassen (vorher brach der Endpoint hier komplett mit HTTP 500 ab).
    return {
        "total_flagged_lots": total_flagged,
        "flag_counts": counts,
        "invalid_flag_rows": ungueltig,
    }
