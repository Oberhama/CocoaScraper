"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Export-Endpoints (F-14 CSV/ZIP, F-15 SQLite-Download).
              Aus routes_data.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG 10.06.2026: Neue Datei — Export-Endpoints aus routes_data.py

import io
import json
import logging
import os
import re
import sqlite3
import tempfile
import zipfile
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response, FileResponse
from starlette.background import BackgroundTask

# AENDERUNG [25.08.2026]: F-40 — Modul importieren statt den Wert kopieren,
# damit die Test-Fixture den Pfad wirksam umbiegen kann.
import database
from database import get_db
from helpers import log_audit, rows_to_csv, safe_table
from cocoa_profile_fields import COCOA_PROFILE_COLUMNS, COCOA_PROFILE_CONTENT_WHERE_SQL

router = APIRouter()
logger = logging.getLogger(__name__)

EXPORT_DIR = os.path.join(os.path.dirname(__file__), "data", "exports")

# AENDERUNG 10.06.2026: Single Source fuer exportierbare Tabellen.
# EXPORT_TABLES (Tabelle -> ZIP-Dateiname) ist der Sammel-Export; DOWNLOADABLE
# ergaenzt einzeln herunterladbare Roh-/Debug-Tabellen. Verhindert die Drift
# zwischen ZIP-Dict und Download-Whitelist (vorher zwei Hand-Listen).
EXPORT_TABLES = {
    "roaster_lot_clean": "roaster_lots.csv",
    "importer_lot_clean": "importer_lots.csv",
    "lot_match": "lot_matches.csv",
    "exporter_trade_flow": "trade_exporter_flows.csv",
    "country_trade_flow": "trade_country_flows.csv",
    "ico_indicator_price": "trade_ico_prices.csv",
    "exporter_profile": "trade_exporter_profiles.csv",
    "exporter_report": "trade_exporter_reports.csv",
}
DOWNLOADABLE_TABLES = set(EXPORT_TABLES) | {
    "roaster_lot_raw",
    "importer_lot_raw",
    "chocolate_producer_domains",
    "error_log",
    "audit_log",
}


# ── F-14/F-15: Export (CSV + SQLite) ─────────────────────────────────────────


@router.get("/api/export/csv")
def export_csv():
    """F-14: Alle Clean- und Trade-Tabellen als ZIP-Archiv herunterladen."""
    # AENDERUNG 06.05.2026: Statt Server-seitigem Schreiben direkt ZIP streamen,
    # damit der Browser einen Download ausloest (vorher: nur JSON-Antwort, kein Download).
    zip_buffer = io.BytesIO()
    exported = {}
    with get_db() as conn:
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for table, filename in EXPORT_TABLES.items():
                rows = conn.execute(f"SELECT * FROM {safe_table(table)}").fetchall()
                exported[filename] = len(rows)
                zf.writestr(filename, rows_to_csv(rows))

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_audit("csv_export", f"ZIP-Download: {exported}")
    return Response(
        content=zip_buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename=cscts_export_{timestamp}.zip"},
    )


def _lade_cocoa_zeilen() -> list:
    """Liest die bereinigten Cocoa-Beschaffungseintraege fuer den CSV-Export."""
    # AENDERUNG [02.11.2026]: Test 2 — ein Profil je Hersteller, daher nur
    # noch Jahr und ID als Metadaten.
    metadata_columns = ("id", "report_year", "source_url")
    export_columns = ("company", *COCOA_PROFILE_COLUMNS[1:], *metadata_columns)
    columns_sql = ", ".join(export_columns)
    with get_db() as conn:
        return conn.execute(
            f"SELECT {columns_sql} FROM roaster_lot_clean "
            f"WHERE ({COCOA_PROFILE_CONTENT_WHERE_SQL}) "
            "ORDER BY report_year DESC, company, id"
        ).fetchall()


# AENDERUNG [22.10.2026]: Ergebnisse je Modell im Projektordner ablegen.
# AENDERUNG [05.11.2026]: Test 2 — Schema "<Modellname>_test2_run<n>.csv"; die
# Nummer zaehlt je Modell hoch. Die Test-1-Dateien (*_run_<n>.csv) bleiben
# unberuehrt und zaehlen nicht mit.
RESULTS_DIR = os.path.join(os.path.dirname(__file__), "results")


def _modellname_fuer_dateiname() -> str:
    """Anzeigename des aktiven Extraktions-Modells, dateinamentauglich."""
    from llm_config import _get_active_model
    from lookup_data import OPENROUTER_MODELS

    model_id = _get_active_model()
    with get_db() as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = 'custom_models'"
        ).fetchone()
    try:
        eigene = json.loads(row["value"]) if row and row["value"] else []
    except ValueError:
        eigene = []
    anzeigename = next(
        (m["name"] for m in [*eigene, *OPENROUTER_MODELS] if m.get("id") == model_id),
        model_id,
    )
    name = re.sub(r"[^A-Za-z0-9]+", "_", anzeigename).strip("_")
    if not name:
        raise HTTPException(500, f"Kein Dateiname aus Modell '{model_id}' ableitbar.")
    return name


def _naechste_run_nummer(ordner: str, modellname: str) -> int:
    """Hoechste vorhandene run_<n> dieses Modells plus eins."""
    muster = re.compile(rf"^{re.escape(modellname)}_test2_run(\d+)\.csv$")
    nummern = [
        int(m.group(1)) for m in map(muster.match, os.listdir(ordner)) if m
    ]
    return max(nummern, default=0) + 1


@router.post("/api/export/cocoa/save")
def speichere_cocoa_csv():
    """Legt die Cocoa-Tabelle als results/<Modell>_test2_run<n>.csv im Projekt ab."""
    rows = _lade_cocoa_zeilen()
    if not rows:
        raise HTTPException(400, "Keine Kakao-Eintraege zum Speichern vorhanden.")
    modellname = _modellname_fuer_dateiname()
    os.makedirs(RESULTS_DIR, exist_ok=True)
    # AENDERUNG [22.10.2026]: Semikolon als Trennzeichen und UTF-16 (mit BOM).
    inhalt = rows_to_csv(rows, delimiter=";")
    # Modus "x" schliesst ein Ueberschreiben aus, falls zwei Klicks gleichzeitig
    # dieselbe Nummer vergeben wuerden; dann wird die naechste Nummer versucht.
    run = _naechste_run_nummer(RESULTS_DIR, modellname)
    while True:
        dateiname = f"{modellname}_test2_run{run}.csv"
        try:
            with open(os.path.join(RESULTS_DIR, dateiname), "x",
                      encoding="utf-16", newline="") as f:
                f.write(inhalt)
            break
        except FileExistsError:
            run += 1
    log_audit("cocoa_csv_save", f"{dateiname}: {len(rows)} cocoa sourcing records")
    return {
        "filename": dateiname,
        "path": os.path.join("results", dateiname),
        "rows": len(rows),
        "run": run,
    }


@router.get("/api/export/cocoa.csv")
def export_cocoa_csv():
    """Exportiert ausschliesslich Cocoa-Beschaffungseintraege als CSV."""
    rows = _lade_cocoa_zeilen()
    log_audit("cocoa_csv_export", f"{len(rows)} cocoa sourcing records")
    return Response(
        content=rows_to_csv(rows),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="cocoa_sourcing.csv"'
        },
    )


@router.get("/api/export/csv/download/{table}")
def download_csv(table: str):
    """Download a single table as CSV."""
    if table not in DOWNLOADABLE_TABLES:
        raise HTTPException(400, f"Table '{table}' not allowed for export.")

    with get_db() as conn:
        rows = conn.execute(f"SELECT * FROM {safe_table(table)}").fetchall()

    return Response(
        content=rows_to_csv(rows),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={table}.csv"},
    )


@router.get("/api/export/sqlite")
def export_sqlite():
    """F-15: Download the SQLite database file.

    AENDERUNG [25.08.2026]: F-40 des Fix-Plans — konsistente Kopie ausliefern.
    Root Cause 1 (WAL): Im WAL-Modus (database.py:25) stehen die zuletzt
    committeten Transaktionen in cscts.db-wal, nicht in cscts.db. Ein
    FileResponse auf die Hauptdatei lieferte damit eine Datenbank OHNE die
    frisch geschriebenen Lots — ohne jede Fehlermeldung. Zusaetzlich konnte
    die Datei mitten in einem Checkpoint gelesen werden, was eine
    inkonsistente Kopie ergibt.
    Root Cause 2 (DB_PATH): `from database import DB_PATH` kopiert den WERT
    beim Import. Die Test-Fixture in tests/conftest.py biegt database.DB_PATH
    um — routes_export.DB_PATH zeigte danach weiterhin auf data/cscts.db. Ein
    Test fuer diesen Endpoint haette also die PRODUKTIV-Datenbank ausgeliefert.
    Angesichts des dokumentierten Datenverlust-Vorfalls vom 10.06.2026 wird
    der Pfad jetzt zur Laufzeit gelesen — so macht es database.get_connection()
    bereits richtig.
    """
    if not os.path.exists(database.DB_PATH):
        raise HTTPException(404, "Datenbank nicht gefunden.")

    # sqlite3.Connection.backup() erzeugt eine in sich konsistente Kopie
    # inklusive aller WAL-Inhalte, auch waehrend Hintergrundjobs schreiben.
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    try:
        with get_db() as quelle:
            ziel = sqlite3.connect(tmp.name)
            try:
                quelle.backup(ziel)
            finally:
                ziel.close()
    except Exception:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
        raise

    return FileResponse(
        tmp.name,
        media_type="application/x-sqlite3",
        filename="cscts.db",
        # Temp-Datei nach dem Ausliefern entfernen
        background=BackgroundTask(_loesche_datei, tmp.name),
    )


def _loesche_datei(pfad: str) -> None:
    """Entfernt die temporaere Export-Kopie nach dem Download."""
    try:
        os.unlink(pfad)
    except OSError as exc:
        logger.warning("Temp-Export nicht geloescht (%s): %s", pfad, exc)
