"""
Author: rahn
Datum: 07.03.2026
Version: 2.0
Beschreibung: Daten-Explorer, Matching und Mapping-Endpoints (F-10/F-11, F-18).
              Lot-Browsing mit Pagination, Fuzzy-Matching, Exporter-Mappings.
              Export-Endpoints in routes_export.py.
"""
# Neue Datei — Refactoring Phase 8
# Daten-Endpoints aus app.py extrahiert
# AENDERUNG 10.06.2026: Export nach routes_export.py, Lot-Endpoints paginiert

import sqlite3
from typing import Literal, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel


from database import get_db, rows_to_list, dict_from_row
from helpers import log_audit, sackgewicht_kg
from llm_validation import detect_ico_numbers
from fingerprint_matching import run_fingerprint_matching, load_fingerprint_config
from lot_persistence import roaster_lot_exists
from cocoa_profile_fields import (
    COCOA_PROFILE_CONTENT_FIELDS,
    COCOA_PROFILE_CONTENT_WHERE_SQL,
)

router = APIRouter()


# ── Pydantic Models ──────────────────────────────────────────────────────────


# region + cooperative als separate Felder
class ManualLotInput(BaseModel):
    roaster_name: Optional[str] = None
    origin_country: Optional[str] = None
    region: Optional[str] = None
    cooperative: Optional[str] = None
    region_cooperative: Optional[str] = None  # DEPRECATED — backward compat
    volume_kg: Optional[float] = None
    volume_sacks: Optional[float] = None
    price_fob: Optional[float] = None
    source_url: Optional[str] = None
    # AENDERUNG [19.09.2026]: BH-42 — dieselben Werte wie die CHECK-Constraint
    # in db_schema; ein anderer Wert wurde vorher als "Duplikat" gemeldet.
    source_type: Literal["pdf", "html", "llm"] = "html"
    ico_number: Optional[str] = None
    coffee_name: Optional[str] = None
    # AENDERUNG [19.09.2026]: BH-42 — ohne Jahr erreicht ein Lot clean nie
    # (Pflichtfelder Herkunft, Preis, Jahr).
    report_year: Optional[int] = None


class ManualImporterLotInput(BaseModel):
    importer_name: Optional[str] = None
    coffee_name: Optional[str] = None
    lot_number: Optional[str] = None
    origin: Optional[str] = None
    region: Optional[str] = None
    cooperative: Optional[str] = None
    region_cooperative: Optional[str] = None  # DEPRECATED — backward compat
    warehouse_location: Optional[str] = None
    stock_available: Optional[float] = None
    volume_kg: Optional[float] = None
    volume_sacks: Optional[float] = None
    ico_number: Optional[str] = None


class IcoInput(BaseModel):
    text: str


# ── F-10/F-11: Multi-Signal Fingerprint Matching ─────────────────────────────
# Altes 2-Signal-Matching durch 7-Signal-Fingerprinting ersetzt
@router.post("/api/match")
def run_matching():
    """F-10/F-11: Multi-Signal-Fingerprint-Matching zwischen Roaster- und Importer-Lots."""
    with get_db() as conn:
        config = load_fingerprint_config(conn)
        matches = run_fingerprint_matching(conn, config)

        if not matches:
            return {
                "message": "Keine Matches gefunden oder nicht genug Daten.",
                "matches": 0,
            }

    return {
        "message": f"{len(matches)} Matches berechnet.",
        "matches": len(matches),
        "config": {
            "weights": config.weights,
            "threshold": config.threshold,
        },
    }


# ── F-12/F-13 verschoben nach routes_normalize.py (10.03.2026) ───────────────

# AENDERUNG 10.06.2026: Export-Endpoints (F-14/F-15) nach routes_export.py
# ausgelagert (500-Zeilen-Regel).

# ── F-18: ICO Number Detection ───────────────────────────────────────────────


@router.post("/api/detect/ico")
def detect_ico(input: IcoInput):
    """F-18: Detect ICO numbers in provided text."""
    numbers = detect_ico_numbers(input.text)
    return {"ico_numbers": numbers, "count": len(numbers)}


@router.post("/api/detect/ico/scan")
def scan_ico_numbers():
    """F-18: Scan all lots for ICO numbers and update records."""
    updated = 0
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, roaster_name, region_cooperative, region FROM roaster_lot_raw WHERE ico_number IS NULL"
        ).fetchall()
        for row in rows:
            r = dict_from_row(row)
            text = " ".join(
                filter(
                    None,
                    [
                        r.get("roaster_name"),
                        r.get("region") or r.get("region_cooperative"),
                    ],
                )
            )
            detected = detect_ico_numbers(text)
            if detected:
                conn.execute(
                    "UPDATE roaster_lot_raw SET ico_number = ? WHERE id = ?",
                    (detected[0], r["id"]),
                )
                updated += 1

        rows = conn.execute(
            "SELECT id, coffee_name, lot_number FROM importer_lot_raw WHERE ico_number IS NULL"
        ).fetchall()
        for row in rows:
            r = dict_from_row(row)
            text = " ".join(filter(None, [r.get("coffee_name"), r.get("lot_number")]))
            detected = detect_ico_numbers(text)
            if detected:
                conn.execute(
                    "UPDATE importer_lot_raw SET ico_number = ? WHERE id = ?",
                    (detected[0], r["id"]),
                )
                updated += 1

    log_audit("ico_scan", f"Updated {updated} records with detected ICO numbers")
    return {
        "message": f"{updated} ICO-Nummern erkannt und aktualisiert.",
        "updated": updated,
    }


# ── Data browsing endpoints ──────────────────────────────────────────────────


# AENDERUNG 10.06.2026: Limit/Offset-Pagination fuer alle Lot-Endpoints.
# Root Cause: Endpoints lieferten ALLE Zeilen — Daten-Explorer wurde bei
# grossen Datenmengen traege. Antwortformat analog zu /api/matches.
_LOT_TABLES = {
    ("roaster", "raw"): ("roaster_lot_raw", "extraction_ts"),
    ("roaster", "clean"): ("roaster_lot_clean", "extraction_ts"),
    ("importer", "raw"): ("importer_lot_raw", "created_at"),
    ("importer", "clean"): ("importer_lot_clean", "created_at"),
}


def _list_lots_paginated(entity: str, stage: str, limit: int, offset: int) -> dict:
    """Gemeinsame paginierte Lot-Abfrage (Tabellen-Whitelist via _LOT_TABLES)."""
    table, order_col = _LOT_TABLES[(entity, stage)]
    with get_db() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM {table} ORDER BY {order_col} DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
    return {
        "rows": rows_to_list(rows),
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/api/lots/roaster/raw")
def list_roaster_lots_raw(
    limit: int = Query(500, ge=1, le=5000), offset: int = Query(0, ge=0)
):
    return _list_lots_paginated("roaster", "raw", limit, offset)


@router.get("/api/lots/roaster/clean")
def list_roaster_lots_clean(
    limit: int = Query(500, ge=1, le=5000), offset: int = Query(0, ge=0)
):
    return _list_lots_paginated("roaster", "clean", limit, offset)

# AENDERUNG [15.10.2026]: Separater paginierter Explorer-Endpunkt fuer
# Cocoa-Beschaffungseintraege; Kaffee-Lots bleiben aus der Ansicht ausgeschlossen.
# AENDERUNG [02.11.2026]: Funktion list_cocoa_lots_clean -> list_cocoa_profiles_clean
# (Route bleibt aus Kompatibilitaet).
@router.get("/api/lots/cocoa/clean")
def list_cocoa_profiles_clean(
    limit: int = Query(500, ge=1, le=5000), offset: int = Query(0, ge=0)
):
    """Listet paginierte Kakao-Herstellerprofile ohne Kaffee-Lots."""
    bedingung = COCOA_PROFILE_CONTENT_WHERE_SQL
    with get_db() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM roaster_lot_clean WHERE {bedingung}"
        ).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM roaster_lot_clean WHERE {bedingung} "
            "ORDER BY extraction_ts DESC, id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
    return {
        "rows": rows_to_list(rows),
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/api/lots/importer/raw")
def list_importer_lots_raw(
    limit: int = Query(500, ge=1, le=5000), offset: int = Query(0, ge=0)
):
    return _list_lots_paginated("importer", "raw", limit, offset)


@router.get("/api/lots/importer/clean")
def list_importer_lots_clean(
    limit: int = Query(500, ge=1, le=5000), offset: int = Query(0, ge=0)
):
    return _list_lots_paginated("importer", "clean", limit, offset)


# Limit/Offset-Paginierung + total_count fuer Frontend
@router.get("/api/matches")
def list_matches(
    min_score: float = Query(0, ge=0, le=100),
    confidence: Optional[str] = None,
    limit: int = Query(200, ge=1, le=5000),
    offset: int = Query(0, ge=0),
):
    with get_db() as conn:
        where = "WHERE m.match_score >= ?"
        params: list = [min_score]
        if confidence:
            where += " AND m.confidence_level = ?"
            params.append(confidence)
        count_sql = f"""SELECT COUNT(*) FROM lot_match m
            JOIN roaster_lot_clean rc ON m.roaster_lot_id = rc.id
            JOIN importer_lot_clean ic ON m.importer_lot_id = ic.id {where}"""
        total = conn.execute(count_sql, params).fetchone()[0]
        # Erweiterte Score-Spalten + match_signals fuer Fingerprinting
        # region + cooperative separate Spalten im Match-Query
        query = f"""SELECT m.*, rc.roaster_name, rc.coffee_name as roaster_coffee, rc.origin_country,
                   rc.region as roaster_region, rc.cooperative as roaster_cooperative,
                   rc.volume_kg as roaster_volume_kg,
                   rc.ico_number as roaster_ico, rc.resolved_importer,
                   ic.importer_name, ic.coffee_name as importer_coffee, ic.origin as importer_origin,
                   ic.region as importer_region, ic.cooperative as importer_cooperative,
                   ic.volume_kg as importer_volume_kg,
                   ic.lot_number, ic.ico_number as importer_ico
            FROM lot_match m
            JOIN roaster_lot_clean rc ON m.roaster_lot_id = rc.id
            JOIN importer_lot_clean ic ON m.importer_lot_id = ic.id
            {where} ORDER BY m.match_score DESC LIMIT ? OFFSET ?"""
        params.extend([limit, offset])
        rows = conn.execute(query, params).fetchall()
    return {
        "rows": rows_to_list(rows),
        "total": total,
        "limit": limit,
        "offset": offset,
    }


# AENDERUNG [25.08.2026]: F-47 des Fix-Plans — Gesamtzahl mitliefern.
# Root Cause: Der Endpoint lieferte eine nackte Liste; data.js setzte
# error-count auf rows.length. Ab 100 Fehlern zeigte der Fehler-Tab dauerhaft
# "100" — ob 100 oder 12.000 Fehler vorlagen, war an der Oberflaeche nicht
# mehr unterscheidbar. Das Antwortformat entspricht jetzt den uebrigen
# Listen-Endpoints ({rows, total, limit, offset}).
@router.get("/api/errors")
def list_errors(
    module: Optional[str] = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    where = "WHERE module = ?" if module else ""
    params: list = [module] if module else []
    with get_db() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM error_log {where}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM error_log {where} ORDER BY timestamp DESC"
            f" LIMIT ? OFFSET ?",
            params + [limit, offset],
        ).fetchall()
    return {
        "rows": rows_to_list(rows),
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/api/audit")
# AENDERUNG [19.09.2026]: BH-44 — limit=-1 lieferte die ganze Tabelle
def list_audit(limit: int = Query(100, ge=1, le=1000)):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_log ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
    return rows_to_list(rows)


# ── Manual data entry ─────────────────────────────────────────────────────────


@router.post("/api/lots/roaster/add")
def add_roaster_lot(lot: ManualLotInput):
    """Manually add a roaster lot."""
    with get_db() as conn:
        volume_kg = lot.volume_kg
        if not volume_kg and lot.volume_sacks:
            volume_kg = lot.volume_sacks * sackgewicht_kg(lot.origin_country)  # BH-48

        # region + cooperative separat
        rc_compat = lot.region_cooperative
        if not rc_compat:
            if lot.region and lot.cooperative:
                rc_compat = f"{lot.region}, {lot.cooperative}"
            else:
                rc_compat = lot.region or lot.cooperative
        # AENDERUNG [25.08.2026]: F-27 des Fix-Plans — NULL-sichere Vorabpruefung.
        # Die UNIQUE-Constraint greift bei fehlender ico_number nie (SQLite
        # behandelt NULL-Werte im Index als verschieden), der Regelfall der
        # Handerfassung erzeugte also stille Doppelerfassungen.
        if roaster_lot_exists(conn, {
            "source_url": lot.source_url,
            "roaster_name": lot.roaster_name,
            "origin_country": lot.origin_country,
            "ico_number": lot.ico_number,
            "coffee_name": lot.coffee_name,
        }):
            return {
                "message": "Duplikat: Dieser Roaster-Lot existiert bereits.",
                "duplicate": True,
            }
        # AENDERUNG [19.09.2026]: BH-42 — plain INSERT: die Duplikatpruefung
        # steht oben ausdruecklich; OR IGNORE verschluckte auch Verletzungen
        # der CHECK-Constraint und meldete sie als Duplikat.
        try:
            _manuelles_lot_einfuegen(conn, lot, rc_compat, volume_kg)
        except sqlite3.IntegrityError as e:
            # UNIQUE(source_url, roaster_name, origin_country, ico_number):
            # dieselbe ICO-Partie unter anderem Namen ist ein Duplikat.
            if "UNIQUE" not in str(e):
                raise
            return {
                "message": "Duplikat: Dieser Roaster-Lot existiert bereits.",
                "duplicate": True,
            }
    log_audit("manual_roaster_lot", f"Added roaster lot: {lot.roaster_name}")
    return {"message": "Roaster-Lot hinzugefuegt.", "duplicate": False}


def _manuelles_lot_einfuegen(conn, lot: ManualLotInput, rc_compat, volume_kg) -> None:
    """Schreibt ein manuell erfasstes Roaster-Lot nach roaster_lot_raw."""
    conn.execute(
        """INSERT INTO roaster_lot_raw
           (roaster_name, origin_country, region_cooperative, region, cooperative,
            volume_kg, volume_sacks,
            price_fob, source_url, source_type, ico_number, coffee_name,
            report_year, processed)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)""",
        (
            lot.roaster_name,
            lot.origin_country,
            rc_compat,
            lot.region,
            lot.cooperative,
            volume_kg,
            lot.volume_sacks,
            lot.price_fob,
            lot.source_url,
            lot.source_type,
            lot.ico_number,
            lot.coffee_name,
            lot.report_year,
        ),
    )


@router.post("/api/lots/importer/add")
def add_importer_lot(lot: ManualImporterLotInput):
    """Manually add an importer lot."""
    with get_db() as conn:
        volume_kg = lot.volume_kg
        if not volume_kg and lot.volume_sacks:
            volume_kg = lot.volume_sacks * sackgewicht_kg(lot.origin)  # BH-48

        # region + cooperative separat
        rc_compat = lot.region_cooperative
        if not rc_compat:
            if lot.region and lot.cooperative:
                rc_compat = f"{lot.region}, {lot.cooperative}"
            else:
                rc_compat = lot.region or lot.cooperative
        # AENDERUNG [25.08.2026]: F-27 des Fix-Plans — dieselbe NULL-Falle.
        # UNIQUE(importer_name, lot_number) greift nicht, wenn lot_number
        # fehlt; ohne Lot-Nummer erfasste Lots liessen sich beliebig oft
        # doppelt anlegen.
        vorhanden = conn.execute(
            """SELECT 1 FROM importer_lot_raw
               WHERE COALESCE(importer_name, '') = COALESCE(?, '')
               AND COALESCE(lot_number, '') = COALESCE(?, '')
               AND COALESCE(coffee_name, '') = COALESCE(?, '')
               AND COALESCE(origin, '') = COALESCE(?, '')
               LIMIT 1""",
            (lot.importer_name, lot.lot_number, lot.coffee_name, lot.origin),
        ).fetchone()
        if vorhanden:
            return {
                "message": "Duplikat: Dieser Importer-Lot existiert bereits.",
                "duplicate": True,
            }
        cursor = conn.execute(
            """INSERT OR IGNORE INTO importer_lot_raw
               (importer_name, coffee_name, lot_number, origin,
                region_cooperative, region, cooperative,
                warehouse_location, stock_available, volume_kg, volume_sacks, ico_number, parsed)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)""",
            (
                lot.importer_name,
                lot.coffee_name,
                lot.lot_number,
                lot.origin,
                rc_compat,
                lot.region,
                lot.cooperative,
                lot.warehouse_location,
                lot.stock_available,
                volume_kg,
                lot.volume_sacks,
                lot.ico_number,
            ),
        )
        if cursor.rowcount == 0:
            return {
                "message": "Duplikat: Dieser Importer-Lot existiert bereits.",
                "duplicate": True,
            }
    log_audit("manual_importer_lot", f"Added importer lot: {lot.importer_name}")
    return {"message": "Importer-Lot hinzugefuegt.", "duplicate": False}
