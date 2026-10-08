"""
Author: rahn
Datum: 07.03.2026
Version: 2.0
Beschreibung: Pipeline-Endpoints fuer Rescrape-Reset und Report-Parsing
              (F-03/F-04). Background-Jobs in routes_pipeline_jobs.py,
              Extraktion in routes_extract.py.
"""
# AENDERUNG 10.06.2026: Job- und Extraktions-Endpoints ausgelagert
# (500-Zeilen-Regel) — routes_pipeline_jobs.py + routes_extract.py

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from database import get_db, dict_from_row
from error_responses import melde_fehler
from helpers import log_error, log_audit
from llm_validation import detect_ico_numbers
from pipeline_folgeschritte import fuehre_folgeschritte_aus
from routes_domain_review import cancel_running_review_jobs
from routes_gapfill import cancel_running_gapfill_jobs
from routes_pipeline_jobs import cancel_running_crawl_jobs
from routes_trade_jobs import cancel_running_trade_jobs
from routes_validation import cancel_running_correction_jobs

router = APIRouter()
logger = logging.getLogger(__name__)


# AENDERUNG [19.09.2026]: BH-23 des Fix-Plans vom 19.09.2026 — EINE Stelle,
# die allen laufenden Hintergrund-Jobs den Abbruch signalisiert.
# Root Cause: Den Abbruch (F-18) gab es nur in app.reset_database. Das
# Nachscrapen leerte die Lot-Tabellen, waehrend ein Crawl-Thread weiter in sie
# schrieb und Domains auf crawled = 1 setzte. Reset und Nachscrapen nutzen
# jetzt dieselbe Liste; eine neue Job-Art muss nur hier ergaenzt werden.
def beende_laufende_jobs() -> dict[str, int]:
    """Setzt das Abbruch-Flag auf allen laufenden Jobs; Anzahl je Job-Art."""
    return {
        "crawl": cancel_running_crawl_jobs(),
        "review": cancel_running_review_jobs(),
        "trade": cancel_running_trade_jobs(),
        "correction": cancel_running_correction_jobs(),
        "gapfill": cancel_running_gapfill_jobs(),
    }


# ── Nachscrapen: Domains zuruecksetzen + Lot-Daten loeschen ──────────────
@router.post("/api/pipeline/rescrape")
def rescrape_reset(scope: str = "all"):
    """Setzt Domains auf crawled=0 und loescht Lots fuer erneutes Crawlen."""
    valid_scopes = ("all", "roaster", "importer")
    if scope not in valid_scopes:
        return JSONResponse(
            status_code=400,
            content={
                "error": "Ungueltiger scope. Erlaubte Werte: all, roaster, importer.",
                "scope": scope,
                "allowed_scopes": list(valid_scopes),
            },
        )

    # AENDERUNG [19.09.2026]: BH-23 — laufende Jobs zuerst anhalten. Sie
    # beenden sich am naechsten Pruefpunkt (cancel_check).
    abgebrochen = beende_laufende_jobs()
    try:
        with get_db() as conn:
            stats = {}
            # AENDERUNG 04.05.2026: lot_match zuerst loeschen (FK-Constraint-Fix)
            # lot_match referenziert roaster_lot_clean + importer_lot_clean per FOREIGN KEY.
            # Bei PRAGMA foreign_keys=ON schlaegt DELETE auf Lots fehl solange Matches existieren.
            if scope == "all":
                n_match = conn.execute("SELECT COUNT(*) FROM lot_match").fetchone()[0]
                conn.execute("DELETE FROM lot_match")
                stats["lot_match"] = {"deleted": n_match}
            elif scope == "roaster":
                n_match = conn.execute(
                    "SELECT COUNT(*) FROM lot_match"
                    " WHERE roaster_lot_id IN (SELECT id FROM roaster_lot_clean)"
                ).fetchone()[0]
                conn.execute(
                    "DELETE FROM lot_match"
                    " WHERE roaster_lot_id IN (SELECT id FROM roaster_lot_clean)"
                )
                stats["lot_match"] = {"deleted": n_match}
            elif scope == "importer":
                n_match = conn.execute(
                    "SELECT COUNT(*) FROM lot_match"
                    " WHERE importer_lot_id IN (SELECT id FROM importer_lot_clean)"
                ).fetchone()[0]
                conn.execute(
                    "DELETE FROM lot_match"
                    " WHERE importer_lot_id IN (SELECT id FROM importer_lot_clean)"
                )
                stats["lot_match"] = {"deleted": n_match}

            if scope in ("roaster", "all"):
                n_dom = conn.execute(
                    "SELECT COUNT(*) FROM roaster_domains WHERE crawled=1"
                ).fetchone()[0]
                conn.execute("UPDATE roaster_domains SET crawled=0")
                n_clean = conn.execute(
                    "SELECT COUNT(*) FROM roaster_lot_clean"
                ).fetchone()[0]
                conn.execute("DELETE FROM roaster_lot_clean")
                n_raw = conn.execute(
                    "SELECT COUNT(*) FROM roaster_lot_raw"
                ).fetchone()[0]
                conn.execute("DELETE FROM roaster_lot_raw")
                stats["roaster"] = {
                    "domains_reset": n_dom,
                    "raw_deleted": n_raw,
                    "clean_deleted": n_clean,
                }
            if scope in ("importer", "all"):
                n_dom = conn.execute(
                    "SELECT COUNT(*) FROM importer_domains WHERE crawled=1"
                ).fetchone()[0]
                conn.execute("UPDATE importer_domains SET crawled=0")
                n_clean = conn.execute(
                    "SELECT COUNT(*) FROM importer_lot_clean"
                ).fetchone()[0]
                conn.execute("DELETE FROM importer_lot_clean")
                n_raw = conn.execute(
                    "SELECT COUNT(*) FROM importer_lot_raw"
                ).fetchone()[0]
                conn.execute("DELETE FROM importer_lot_raw")
                stats["importer"] = {
                    "domains_reset": n_dom,
                    "raw_deleted": n_raw,
                    "clean_deleted": n_clean,
                }
            log_audit(
                "rescrape_reset",
                f"Domains+Lots zurueckgesetzt (scope={scope}): {stats}",
                conn=conn,
            )
        return {"message": "Nachscrapen vorbereitet", "scope": scope, "stats": stats,
                "abgebrochene_jobs": abgebrochen}
    except Exception as e:
        # AENDERUNG 04.05.2026: HTTP 500 statt 200+error — api() wirft nur bei !res.ok
        # AENDERUNG [25.08.2026]: F-39 — generalisierte Meldung
        return JSONResponse(
            status_code=500,
            content={"error": melde_fehler(
                "rescrape", "Nachscrapen konnte nicht vorbereitet werden.", e)},
        )


# AENDERUNG [19.09.2026]: BH-46 des Fix-Plans vom 19.09.2026 — Folgeschritte
# (Extraktion, Normalisierung, Matching) als ein Aufruf; genutzt von der
# Gesamt-Pipeline im Frontend. Crawl- und Gap-Fill-Jobs rufen sie selbst auf.
@router.post("/api/pipeline/folgeschritte")
def pipeline_folgeschritte():
    """Fuehrt Extraktion, Normalisierung und Matching nacheinander aus."""
    ergebnisse = fuehre_folgeschritte_aus("manuell")
    if "abgebrochen_bei" in ergebnisse:
        return JSONResponse(status_code=500, content=ergebnisse)
    return ergebnisse


# ══════════════════════════════════════════════════════════════════════════════
# F-03/F-04: Report Parsing
# ══════════════════════════════════════════════════════════════════════════════


@router.post("/api/parse/reports")
def parse_reports():
    """Parse PDF/HTML reports — marks raw lots as processed."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM roaster_lot_raw WHERE processed = 0"
        ).fetchall()
        if not rows:
            return {"message": "Keine unverarbeiteten Reports.", "parsed": 0}

        parsed = 0
        for row in rows:
            r = dict_from_row(row)
            ico = r.get("ico_number") or ""
            if r.get("coffee_name"):
                detected = detect_ico_numbers(r["coffee_name"] + " " + ico)
                if detected and not ico:
                    conn.execute(
                        "UPDATE roaster_lot_raw SET ico_number = ? WHERE id = ?",
                        (detected[0], r["id"]),
                    )

            if not r.get("roaster_name"):
                log_error(
                    "F-03" if r.get("source_type") == "pdf" else "F-04",
                    "validation",
                    "Roaster name missing",
                    r.get("source_url"),
                    conn=conn,
                )
                continue

            conn.execute(
                "UPDATE roaster_lot_raw SET processed = 1 WHERE id = ?", (r["id"],)
            )
            parsed += 1

    log_audit("parse_reports", f"Parsed {parsed} reports")
    return {"message": f"{parsed} Reports geparst.", "parsed": parsed}
