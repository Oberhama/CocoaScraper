"""
Author: rahn
Datum: 05.05.2026
Version: 1.0
Beschreibung: Gap-Filling fuer roaster_lot_raw. Re-crawlt source_urls von
              Lots mit lueckenhaften Feldern und befuellt nur NULL-Werte mit
              einem konfigurierbaren (idR staerkeren) LLM-Modell.
              Vorhandene Werte werden nie ueberschrieben (COALESCE-Schutz).
"""
# AENDERUNG [26.08.2026]: Gap-Fill arbeitet auf roaster_lot_raw statt auf
# roaster_lot_clean.
# Hintergrund: In clean stehen ab sofort nur noch Lots, die Herkunft,
# Preis UND Jahr tragen (extract_helpers.fehlende_pflichtfelder; die Menge ist
# seit dem 26.08.2026 kein Pflichtfeld mehr — BH-44, Doku nachgezogen). Alles
# andere bleibt in raw. Bliebe das Gap-Filling auf clean, kaeme es an genau
# Luecken nicht mehr heran, die es schliessen soll — die unvollstaendigen Lots
# sind ja nicht dort.
# Der Kreislauf ist jetzt: crawlen -> raw, Gap-Fill fuellt Luecken in raw,
# Extraktion uebernimmt die nun vollstaendigen Lots nach clean. Ein
# zusaetzlicher Zustand ist dafuer nicht noetig: die Extraktion waehlt ohnehin
# alle raw-Zeilen, die noch nicht in clean stehen.

import asyncio
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone

from crawl4ai import AsyncWebCrawler
from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from provider_routing import pruefe_modell

from database import (
    NICHT_ABGELEHNT_ROESTER, get_db, lade_gespeicherten_job, spiegle_job_status,
)
from error_responses import melde_fehler
from pipeline_folgeschritte import fuehre_folgeschritte_aus
from gapfill_helpers import (
    _apply_gap_fill,
    ordne_lots_zu,
)
from verarbeitungsergebnis import Verarbeitungsergebnis
from helpers import log_audit, log_error, _url_path_is_pdf
from llm_config import (
    baue_browser_config,
    _get_gap_fill_model,
    _get_fallback_models,
    _build_extraction_strategy,
    _build_crawl_config,
    COFFEE_GAP_FILL_INSTRUCTION,
)
from llm_crawl import _crawl_single_page
from llm_vision import _extract_lots_from_pdf_vision
from llm_validation import CoffeeLot, CoffeeLotList, lot_model_to_dict

logger = logging.getLogger(__name__)
router = APIRouter()

# In-Memory Job-State
_gapfill_jobs: dict[str, dict] = {}
_gapfill_jobs_lock = threading.Lock()
_GAPFILL_JOB_RETENTION = timedelta(hours=1)
_GAPFILL_DONE_STATUSES = {"completed", "error", "cancelled"}

# Felder die ein Lot "lueckenhaft" machen (wird als Kandidat-Kriterium genutzt)
_PRIORITY_FIELDS = (
    "variety", "processing_method", "region", "producer",
    "altitude_masl", "price_fob", "volume_kg",
)


def _coffee_vision_lot(lot: dict, _entity_name: str) -> dict:
    return lot


# Whitelist der Felder die Gap-Fill befuellen darf (SQL-Injection-Schutz)

# AENDERUNG [19.09.2026]: BH-15 des Fix-Plans vom 19.09.2026 — gemeinsame
# Bedingung fuer Zaehlung und Auswahl der Kandidaten.
# Root Cause: Lots, die schon in roaster_lot_clean standen, waren Kandidaten.
# Die Extraktion uebernimmt aber nur raw-Zeilen, die NOCH NICHT in clean
# stehen — ein Gap-Fill auf solche Lots erreichte clean also nie. Gemessen:
# 511 von 976 Kandidaten (52 %); ihre LLM-Kosten brachten nichts.
# Enthaelt zugleich den BH-14-Filter gegen abgelehnte Domains.
_KANDIDATEN_BASIS = (
    "source_url IS NOT NULL "
    # AENDERUNG [09.10.2026]: Dieses Gap-Fill ergaenzt Kaffee-Felder; Cocoa-
    # Lots werden nicht als Kandidaten gezaehlt, bis Cocoa-Gap-Fill existiert.
    "AND company IS NULL "
    f"AND {NICHT_ABGELEHNT_ROESTER} "
    "AND id NOT IN (SELECT raw_id FROM roaster_lot_clean WHERE raw_id IS NOT NULL)"
)


# AENDERUNG [25.08.2026]: F-18 des Fix-Plans — laufenden Jobs den Abbruch
# signalisieren, bevor der Cache geleert wird.
# Root Cause: /api/reset leerte nur die Dicts, beendete aber keinen Thread.
# Der Thread lief weiter, schrieb neue Zeilen in die gerade geleerte Datenbank
# und setzte roaster_domains.crawled = 1 — nach dem "Zuruecksetzen" standen
# also wieder Daten in der DB und Domains galten als gecrawlt, obwohl ihre
# Lots geloescht waren.
def cancel_running_gapfill_jobs() -> int:
    """Setzt das Abbruch-Flag auf allen laufenden Jobs. Liefert deren Anzahl."""
    betroffen = 0
    with _gapfill_jobs_lock:
        for job in _gapfill_jobs.values():
            if job.get("status") in ("running", "pending"):
                job["cancelled"] = True
                betroffen += 1
    return betroffen


def _cleanup_old_gapfill_jobs(now: datetime | None = None) -> int:
    """Entfernt abgeschlossene In-Memory-Jobs nach Ablauf der Retention."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - _GAPFILL_JOB_RETENTION
    removed = 0
    with _gapfill_jobs_lock:
        for job_id, job in list(_gapfill_jobs.items()):
            completed_at = job.get("_completed_at")
            if not completed_at:
                continue
            try:
                dt = datetime.fromisoformat(completed_at)
            except ValueError:
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt < cutoff:
                del _gapfill_jobs[job_id]
                removed += 1
    return removed


def _is_gapfill_cancelled(job_id: str) -> bool:
    with _gapfill_jobs_lock:
        # AENDERUNG [30.08.2026]: F-18-Guard wie bei Crawl/Review — fehlt
        # der Job (Cache geleert), gilt er als abgebrochen (siehe
        # routes_validation._is_correction_cancelled).
        job = _gapfill_jobs.get(job_id)
        if job is None:
            return True
        return bool(job.get("cancelled"))


def _count_candidates(min_missing: int) -> tuple[int, int, dict[str, int]]:
    """Zaehlt Kandidaten-Lots ohne DB-Schreibzugriff.

    Returns: (candidate_count, total_lots, {field: null_count})
    """
    # NULL-Counts pro Prioritaetsfeld via SQL
    field_counts: dict[str, int] = {}
    with get_db() as conn:
        total = conn.execute(
            "SELECT COUNT(*) FROM roaster_lot_raw WHERE source_url IS NOT NULL"
            f" AND company IS NULL AND {NICHT_ABGELEHNT_ROESTER}"
        ).fetchone()[0]
        for field in _PRIORITY_FIELDS:
            cnt = conn.execute(
                f"SELECT COUNT(*) FROM roaster_lot_raw "
                f"WHERE {_KANDIDATEN_BASIS} AND {field} IS NULL"
            ).fetchone()[0]
            field_counts[field] = cnt

        # Kandidaten: min_missing Felder gleichzeitig NULL
        null_expr = " + ".join(
            f"(CASE WHEN {f} IS NULL THEN 1 ELSE 0 END)" for f in _PRIORITY_FIELDS
        )
        candidates = conn.execute(
            f"SELECT COUNT(*) FROM roaster_lot_raw "
            f"WHERE {_KANDIDATEN_BASIS} AND ({null_expr}) >= ?",
            (min_missing,),
        ).fetchone()[0]

    return candidates, total, field_counts




def _run_gapfill_thread(job_id: str, min_missing: int) -> None:
    """Hintergrundthread: Re-crawlt URLs, befuellt leere Felder."""
    def _update(patch: dict) -> None:
        if patch.get("status") in _GAPFILL_DONE_STATUSES:
            patch = {**patch, "_completed_at": datetime.now(timezone.utc).isoformat()}
        with _gapfill_jobs_lock:
            job = _gapfill_jobs.get(job_id)
            if job is not None:
                job.update(patch)
                kopie = dict(job)
        # AENDERUNG [19.09.2026]: BH-44 — Statuswechsel ueberdauern einen
        # Neustart (background_jobs), wie bei Crawl- und Trade-Jobs.
        if job is not None and "status" in patch:
            spiegle_job_status(job_id, "gap_fill", kopie)

    _update({"status": "running", "started_at": datetime.now(timezone.utc).isoformat()})

    try:
        # Kandidaten laden
        null_expr = " + ".join(
            f"(CASE WHEN {f} IS NULL THEN 1 ELSE 0 END)" for f in _PRIORITY_FIELDS
        )
        with get_db() as conn:
            rows = conn.execute(
                f"SELECT id, source_url, coffee_name, ico_number, "
                f"variety, processing_method, region, producer, "
                f"altitude_masl, price_fob, volume_kg, origin_country "
                f"FROM roaster_lot_raw "
                # AENDERUNG [19.09.2026]: BH-14/BH-15 — keine Lots abgelehnter
                # Domains (ein Gap-Fill mit Ladenpreisen haette qavashop.com
                # nach clean gebracht) und keine, die schon in clean stehen.
                f"WHERE {_KANDIDATEN_BASIS} AND ({null_expr}) >= ?",
                (min_missing,),
            ).fetchall()

            # AENDERUNG [19.09.2026]: BH-06 — Gesamtzahl der raw-Lots je URL.
            # Die Kandidaten sind nur die lueckenhaften Lots einer Seite; ob
            # der Trivialfall "ein Lot auf der Seite" vorliegt, entscheidet
            # die Gesamtzahl (siehe gapfill_helpers.ordne_lots_zu).
            lots_je_url = dict(conn.execute(
                "SELECT source_url, COUNT(*) FROM roaster_lot_raw "
                "WHERE source_url IS NOT NULL GROUP BY source_url"
            ).fetchall())

        candidates = [dict(r) for r in rows]
        total_lots = len(candidates)

        # Gruppieren nach source_url → eine URL pro Crawl
        url_to_lots: dict[str, list[dict]] = {}
        for lot in candidates:
            url = lot["source_url"]
            url_to_lots.setdefault(url, []).append(lot)

        total_urls = len(url_to_lots)
        _update({"total": total_lots, "total_urls": total_urls,
                 "processed_urls": 0, "lots_updated": 0, "lots_unchanged": 0,
                 "fields_filled": 0, "errors": 0})
        logger.info(
            "Gap-Fill: %d Kandidaten (%d unique URLs) fuer min_missing=%d",
            total_lots, total_urls, min_missing,
        )

        model = _get_gap_fill_model()
        # AENDERUNG [19.09.2026]: BH-35 — das Gap-Fill-Modell steht vorn;
        # _crawl_single_page ueberspringt den ersten Eintrag als "schon versucht".
        fallback_models = _get_fallback_models(model)
        lots_updated = 0
        lots_unchanged = 0
        fields_filled = 0
        errors = 0
        # AENDERUNG [26.08.2026]: sammelt, warum angebotene Felder NICHT
        # gefuellt wurden — sonst liest sich ein magerer Lauf wie ein
        # erfolgloser, obwohl das Modell durchaus geliefert hat.
        gesamt_ergebnis = Verarbeitungsergebnis()

        coffee_schema = CoffeeLotList.model_json_schema()
        strategy = _build_extraction_strategy(
            model=model,
            schema=coffee_schema,
            instruction=COFFEE_GAP_FILL_INSTRUCTION,
        )
        crawl_config = _build_crawl_config(strategy)

        async def _run_crawls() -> None:
            nonlocal lots_updated, lots_unchanged, fields_filled, errors
            # AENDERUNG [19.09.2026]: BH-01 — zentrale Browser-Konfiguration
            async with AsyncWebCrawler(config=baue_browser_config()) as crawler:
                for url_idx, (url, db_lots) in enumerate(url_to_lots.items()):
                    if _is_gapfill_cancelled(job_id):
                        break

                    _update({
                        "current_url": url[:100],
                        "processed_urls": url_idx,
                    })

                    try:
                        # AENDERUNG 06.05.2026: PDF-source_urls nicht via crawl4ai crawlen
                        # Root Cause: crawl4ai crasht bei PDF-URLs (ERR_ABORTED im Browser-Renderer).
                        # Stattdessen direkt _extract_lots_from_pdf_vision nutzen (pdfplumber+LLM).
                        if _url_path_is_pdf(url):
                            logger.info("Gap-Fill: PDF-URL erkannt, nutze PDF-Extraktion: %s", url)
                            extracted_lots = await _extract_lots_from_pdf_vision(
                                url, "gap-fill", modell=model, use_cocoa=False
                            )
                        else:
                            extracted_lots, _, _, _ = await _crawl_single_page(
                                crawler=crawler,
                                url=url,
                                config=crawl_config,
                                entity_name="gap-fill",
                                fallback_models=fallback_models,
                                lot_cls=CoffeeLot,
                                list_cls=CoffeeLotList,
                                lot_converter=lot_model_to_dict,
                                extraction_schema=coffee_schema,
                                extraction_instruction=COFFEE_GAP_FILL_INSTRUCTION,
                                vision_lot_mapper=_coffee_vision_lot,
                                modell=model,
                            )
                    except Exception as e:
                        logger.warning("Gap-Fill Crawl-Fehler fuer %s: %s", url, e)
                        log_error("gapfill", "crawl_error", str(e), url)
                        errors += 1
                        _update({"errors": errors})
                        continue

                    if not extracted_lots:
                        logger.info("Gap-Fill: keine Lots extrahiert fuer %s", url)
                        lots_unchanged += len(db_lots)
                    else:
                        # AENDERUNG [19.09.2026]: BH-06 — Zuordnung pro URL
                        # (1:1) statt je DB-Lot einzeln; siehe ordne_lots_zu.
                        with get_db() as conn:
                            for db_lot, match in ordne_lots_zu(
                                db_lots, extracted_lots,
                                lots_auf_seite=lots_je_url.get(url, len(db_lots)),
                            ):
                                if match is None:
                                    logger.info(
                                        "Gap-Fill: kein eindeutiger Match fuer Lot %d (URL=%s)",
                                        db_lot["id"], url,
                                    )
                                    lots_unchanged += 1
                                    continue
                                teil = _apply_gap_fill(conn, db_lot["id"], match)
                                gesamt_ergebnis.uebernimm(teil)
                                if teil.erledigt > 0:
                                    lots_updated += 1
                                    fields_filled += teil.erledigt
                                    logger.info(
                                        "Lot %d: %d Felder befuellt (model=%s)",
                                        db_lot["id"], teil.erledigt, model,
                                    )
                                else:
                                    lots_unchanged += 1

                    _update({
                        "processed_urls": url_idx + 1,
                        "lots_updated": lots_updated,
                        "lots_unchanged": lots_unchanged,
                        "fields_filled": fields_filled,
                        "errors": errors,
                    })

        asyncio.run(_run_crawls())

        status = "cancelled" if _is_gapfill_cancelled(job_id) else "completed"
        abschluss = {
            "status": status,
            "lots_updated": lots_updated,
            "lots_unchanged": lots_unchanged,
            "fields_filled": fields_filled,
        }
        # AENDERUNG [26.08.2026]: ausweisen, warum angebotene Felder nicht
        # gefuellt wurden. "bereits_belegt" heisst: das Modell hat geliefert,
        # der Wert stand aber schon da — ein magerer Lauf ist dann kein
        # erfolgloser.
        if gesamt_ergebnis.verworfen:
            abschluss["nicht_gefuellt"] = dict(gesamt_ergebnis.verworfen)
        # AENDERUNG [19.09.2026]: BH-46 — Gap-Fill schliesst Luecken in raw;
        # erst die Extraktion bringt die nun vollstaendigen Lots nach clean.
        # Vorher musste das von Hand angestossen werden und blieb liegen.
        if status == "completed" and lots_updated > 0:
            abschluss["folgeschritte"] = fuehre_folgeschritte_aus("gapfill")
        _update(abschluss)
        log_audit(
            "gapfill",
            f"Abgeschlossen: {lots_updated} aktualisiert / {lots_unchanged} unveraendert "
            f"/ {total_lots} Lots gesamt, {fields_filled} Felder befuellt "
            f"(nicht gefuellt: {dict(gesamt_ergebnis.verworfen) or 'keine'}, model={model})",
        )

    except Exception as e:
        # AENDERUNG [19.09.2026]: BH-04 — Meldung mit Referenz-ID statt str(e);
        # der volle Text steht nur im error_log (siehe error_responses).
        meldung = melde_fehler(
            "gapfill", "Das Gap-Filling ist mit einem Fehler abgebrochen.", e)
        _update({"status": "error", "error": meldung})


# ── Endpoints ────────────────────────────────────────────────────────────────

@router.get("/api/gapfill/preview")
def gapfill_preview(min_missing: int = Query(default=3, ge=1, le=7)):
    """Zaehlt Kandidaten-Lots ohne Schreibzugriff."""
    candidates, total, field_counts = _count_candidates(min_missing)
    return {
        "candidates": candidates,
        "total_lots": total,
        "min_missing": min_missing,
        "by_missing_field": field_counts,
    }


@router.post("/api/gapfill/start")
def start_gapfill(min_missing: int = Query(default=3, ge=1, le=7)):
    """Startet Gap-Fill-Hintergrundjob."""
    _cleanup_old_gapfill_jobs()

    model = _get_gap_fill_model()
    if not model:
        return JSONResponse(
            status_code=400,
            content={"error": "Kein Gap-Fill-Modell konfiguriert. Bitte in Settings setzen."},
        )

    # AENDERUNG [19.09.2026]: Modell VOR dem Start pruefen, wie es die
    # Crawl-Laeufe seit dem 26.08.2026 tun. Root Cause (Lauf vom 19.09.2026):
    # der Token des VPS-Panels war ungueltig (401); der Gap-Fill crawlte
    # 47 Seiten, jede Extraktion scheiterte, und der Job meldete errors: 0.
    hinweis = pruefe_modell(model)
    if hinweis:
        return JSONResponse(status_code=503, content={"error": hinweis, "started": False})

    candidates, _, _ = _count_candidates(min_missing)
    if candidates == 0:
        return {"message": "Keine Kandidaten gefunden.", "started": False}

    # AENDERUNG [25.08.2026]: F-41 des Fix-Plans — Doppelstart verhindern.
    # Root Cause: Anders als Crawl- und Trade-Jobs prueft dieser Endpoint
    # nicht auf einen laufenden Job. Ein Doppelklick startete zwei Threads,
    # die dieselben Kandidaten-URLs crawlen und dieselben LLM-Aufrufe bezahlen.
    # Der COALESCE-Schutz verhindert Datenschaden, die Kosten fallen aber
    # doppelt an, und die Fortschrittsanzeige verfolgt nur einen der beiden —
    # der zweite laeuft unsichtbar weiter.
    with _gapfill_jobs_lock:
        laufend = next(
            (jid for jid, j in _gapfill_jobs.items()
             if j.get("status") in ("pending", "running")),
            None,
        )
        if laufend:
            return JSONResponse(
                status_code=409,
                content={"error": "Ein Gap-Fill laeuft bereits.", "job_id": laufend},
            )
        job_id = str(uuid.uuid4())[:8]
        _gapfill_jobs[job_id] = {
            "status": "pending",
            "job_id": job_id,
            # AENDERUNG [25.08.2026]: F-46 des Fix-Plans — eindeutige Schluessel.
            # Root Cause: "total" trug im Start-Endpoint die LOT-Anzahl, im
            # Thread-Progress ebenfalls total_lots — das Frontend las es aber
            # als totalUrls und rechnete processedUrls/totalUrls. Da der Job
            # nach source_url gruppiert, ist die URL-Anzahl fast immer
            # kleiner: bei 60 Lots auf 10 URLs zeigte der Balken 10/60 = 17 %
            # statt 100 %, waehrend der Text daneben korrekt total_urls nutzte.
            "total": candidates,
            "total_lots": candidates,
            "model": model,
            "min_missing": min_missing,
        }

    t = threading.Thread(
        target=_run_gapfill_thread, args=(job_id, min_missing), daemon=True
    )
    t.start()
    log_audit("gapfill", f"Job {job_id} gestartet ({candidates} Kandidaten, model={model})")
    return {
        "job_id": job_id,
        "candidates": candidates,
        "model": model,
        "message": f"Gap-Fill gestartet ({candidates} Lots, Modell: {model}).",
    }


@router.get("/api/gapfill/{job_id}")
def gapfill_status(job_id: str):
    """Status eines laufenden Gap-Fill-Jobs."""
    with _gapfill_jobs_lock:
        job = _gapfill_jobs.get(job_id)
        # AENDERUNG [25.08.2026]: F-41 — Kopie INNERHALB des Locks.
        # Root Cause: Zurueckgegeben wurde das Dict, das der Worker-Thread
        # laufend mutiert. Waehrend FastAPI es serialisiert, kann der Thread
        # job.update(...) aufrufen — bei einem Groessenwechsel waehrend der
        # Iteration ist ein "dictionary changed size during iteration"
        # moeglich. correction_status kopiert bereits korrekt.
        if job:
            job = dict(job)
    if not job:
        # AENDERUNG [19.09.2026]: BH-44 — nach einem Neustart den gespeicherten
        # Stand liefern (mark_jobs_abandoned setzt ihn auf 'error').
        job = lade_gespeicherten_job(job_id, "gap_fill")
    if not job:
        return JSONResponse(status_code=404, content={"error": "Job nicht gefunden."})
    return job


@router.post("/api/gapfill/{job_id}/cancel")
def cancel_gapfill(job_id: str):
    """Bricht einen laufenden Gap-Fill-Job ab."""
    with _gapfill_jobs_lock:
        job = _gapfill_jobs.get(job_id)
        if not job:
            return JSONResponse(status_code=404, content={"error": "Job nicht gefunden."})
        job["cancelled"] = True
    return {"message": "Abbruch angefordert."}
