"""
Author: rahn
Datum: 07.03.2026
Version: 1.0
Beschreibung: Datenbankschicht fuer CSCTS — SQLite-Schema und Migrationen
              fuer alle Features F-01 bis F-18.
"""

import logging
import sqlite3
import os
import json
from datetime import datetime, timezone
from contextlib import contextmanager

from db_schema import SCHEMA_SQL

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "cscts.db")


def get_connection() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    # AENDERUNG 04.05.2026: timeout=30.0 statt Default 5s (verhindert OperationalError bei Last)
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def get_db():
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _fix_broken_fks(conn):
    """Meldet Foreign Keys, die auf nicht existierende Tabellen zeigen.

    Das kann passieren, wenn Tabellen in frueheren Migrationen umbenannt
    wurden, CREATE TABLE IF NOT EXISTS das alte Schema aber stehen liess.

    AENDERUNG [25.08.2026]: F-07 des Fix-Plans — die Funktion loescht nicht
    mehr.
    Root Cause: Sie fuehrte bei JEDEM init_db() ein DROP TABLE auf jede
    Tabelle mit defektem FK-Ziel aus — ohne Backup, ohne Rueckfrage, mit
    Datenverlust als Folge. Der Name ("fix") und die Log-Zeile ("Repairing")
    verschleierten das. Angesichts des dokumentierten Datenverlust-Vorfalls
    vom 10.06.2026 (siehe CLAUDE.md, tests/conftest.py) ist eine stille
    destruktive Selbstheilung beim Serverstart nicht vertretbar.
    Neues Verhalten nach dem Fail-Fast-Prinzip aus CLAUDE.md: Problem melden
    und den Start abbrechen, damit der Nutzer mit einem Backup entscheiden
    kann. Aufraeumen ist ein bewusster, kein automatischer Schritt.

    Raises:
        RuntimeError: wenn mindestens ein FK ins Leere zeigt.
    """
    import logging

    defekte: list[str] = []
    for row in conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' AND sql IS NOT NULL"
    ).fetchall():
        table_name, ddl = row
        if "REFERENCES" not in (ddl or ""):
            continue
        for fk in conn.execute(f"PRAGMA foreign_key_list([{table_name}])").fetchall():
            ref_table = fk[2]
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (ref_table,),
            ).fetchone()
            if not exists:
                defekte.append(f"{table_name} -> {ref_table}")

    if not defekte:
        return

    meldung = (
        "Schema-Problem: Foreign Keys zeigen auf nicht existierende Tabellen "
        f"({', '.join(defekte)}). Der Start wurde abgebrochen, damit keine "
        "Daten verloren gehen. Bitte die Datenbank sichern und die betroffenen "
        "Tabellen bewusst neu anlegen."
    )
    logging.getLogger(__name__).error(meldung)
    raise RuntimeError(meldung)


def init_db():
    """Create all tables if they don't exist."""
    with get_db() as conn:
        _fix_broken_fks(conn)
        # AENDERUNG [25.08.2026]: F-56 — Tabellendefinitionen liegen in
        # db_schema.py.
        conn.executescript(SCHEMA_SQL)

        # AENDERUNG 10.06.2026: Migrationen nach db_migrations.py ausgelagert
        # (500-Zeilen-Regel). Late import vermeidet Zyklus ueber helpers.
        from db_migrations import run_migrations

        run_migrations(conn)


# -- Helper functions --


def dict_from_row(row):
    """Convert sqlite3.Row to dict."""
    if row is None:
        return None
    return dict(row)


def rows_to_list(rows):
    """Convert list of sqlite3.Row to list of dicts."""
    return [dict_from_row(r) for r in rows]


# -- Background Job Persistence --


def save_job_state(
    conn,
    job_id: str,
    job_type: str,
    status: str,
    progress_dict: dict | None = None,
    error_message: str | None = None,
):
    """Save or update background job state."""
    progress_json = json.dumps(progress_dict) if progress_dict else None
    completed_at = None
    if status in ("completed", "cancelled", "error"):
        completed_at = datetime.now(timezone.utc).isoformat()

    conn.execute(
        """INSERT INTO background_jobs (job_id, job_type, status, started_at,
                                        completed_at, progress_json, error_message)
           VALUES (?, ?, ?, COALESCE(
               (SELECT started_at FROM background_jobs WHERE job_id = ?),
               ?
           ), ?, ?, ?)
           ON CONFLICT(job_id) DO UPDATE SET
               status = excluded.status,
               completed_at = excluded.completed_at,
               progress_json = COALESCE(excluded.progress_json, progress_json),
               error_message = excluded.error_message""",
        (
            job_id,
            job_type,
            status,
            job_id,
            datetime.now(timezone.utc).isoformat(),
            completed_at,
            progress_json,
            error_message,
        ),
    )
    conn.commit()


# AENDERUNG [19.09.2026]: BH-14 des Fix-Plans vom 19.09.2026 — ein
# false_positive-Urteil wirkte nur VOR dem Crawl. Lots, die vorher schon in
# raw lagen, liefen weiter in Extraktion, Gap-Fill und Matching. Diese
# Bausteine sind die EINE Stelle, an der "Domain nicht abgelehnt" definiert
# ist; sie gelten fuer eine raw-Zeile (Spalte domain_id). Lots ohne bekannte
# Domain (manuell, Altbestand ohne Treffer) bleiben erhalten.
NICHT_ABGELEHNT_ROESTER = (
    "(domain_id IS NULL OR domain_id NOT IN "
    "(SELECT id FROM chocolate_producer_domains WHERE review_status = 'false_positive'))"
)
NICHT_ABGELEHNT_IMPORTEUR = (
    "(domain_id IS NULL OR domain_id NOT IN "
    "(SELECT id FROM importer_domains WHERE review_status = 'false_positive'))"
)


def job_endstatus(abgebrochen: bool, ergebnis: dict | None) -> str:
    """Endstatus eines Hintergrund-Jobs aus Abbruch-Flag und Ergebnis.

    AENDERUNG [19.09.2026]: BH-16 des Fix-Plans vom 19.09.2026 — neue
    Funktion. Die Laeufe melden eine gescheiterte Vorabpruefung als
    Ergebnis {"error": ...}; der Job-Thread setzte trotzdem 'completed', und
    die Oberflaeche zeigte einen Erfolg ("abgeschlossen: 0 Domains"). Eine
    Regel fuer alle Job-Typen, damit sie nicht auseinanderlaufen.
    """
    if abgebrochen:
        return "cancelled"
    if isinstance(ergebnis, dict) and ergebnis.get("error"):
        return "error"
    return "completed"


def update_job_progress(conn, job_id: str, progress_dict: dict):
    """Update progress payload for a running job."""
    conn.execute(
        "UPDATE background_jobs SET progress_json = ? WHERE job_id = ?",
        (json.dumps(progress_dict), job_id),
    )
    conn.commit()


def load_active_jobs(conn) -> list[dict]:
    """Load jobs currently marked as running."""
    rows = conn.execute(
        """SELECT job_id, job_type, status, started_at, progress_json, error_message
           FROM background_jobs
           WHERE status = 'running'
           ORDER BY started_at DESC"""
    ).fetchall()
    result = []
    for row in rows:
        job = dict_from_row(row)
        if job["progress_json"]:
            try:
                job["progress"] = json.loads(job["progress_json"])
            except json.JSONDecodeError:
                job["progress"] = {}
        else:
            job["progress"] = {}
        result.append(job)
    return result


# AENDERUNG [30.08.2026]: Einzelzugriff fuer den Status-DB-Fallback in
# routes_trade_jobs — nach der 1h-In-Memory-Retention antwortete der
# Status-Endpoint 404, obwohl die Zeile hier noch liegt.
def load_job_by_id(conn, job_id: str) -> dict | None:
    """Laedt einen Job aus background_jobs; progress_json wird geparst."""
    row = conn.execute(
        """SELECT job_id, job_type, status, started_at, completed_at,
                  progress_json, error_message
           FROM background_jobs WHERE job_id = ?""",
        (job_id,),
    ).fetchone()
    if row is None:
        return None
    job = dict_from_row(row)
    if job["progress_json"]:
        try:
            job["progress"] = json.loads(job["progress_json"])
        except json.JSONDecodeError:
            job["progress"] = {}
    else:
        job["progress"] = {}
    return job


def mark_jobs_abandoned(conn):
    """Mark running jobs as error after server restart.

    AENDERUNG [25.08.2026]: F-28 des Fix-Plans — cursor.rowcount statt
    conn.total_changes.
    Root Cause: total_changes zaehlt ALLE Zeilenaenderungen seit dem Oeffnen
    der Verbindung, nicht die des eigenen Statements. In app.lifespan laeuft
    auf derselben Verbindung vorher seed_exporter_mappings(); beim ersten
    Start meldete das Audit-Log daher "17 laufende Jobs als 'error' markiert",
    obwohl kein einziger Job betroffen war. Wer nach einem Absturz im
    Audit-Log nachsieht, bekam eine erfundene Zahl.
    """
    cur = conn.execute(
        """UPDATE background_jobs
           SET status = 'error',
               completed_at = ?,
               error_message = 'Server restart - job abandoned'
           WHERE status = 'running'""",
        (datetime.now(timezone.utc).isoformat(),),
    )
    betroffen = cur.rowcount
    conn.commit()
    return betroffen


# AENDERUNG [19.09.2026]: BH-44 des Fix-Plans vom 19.09.2026.
# Root Cause: Gap-Fill- und Korrektur-Jobs lebten nur im Speicher; die
# CHECK-Constraint von background_jobs kannte ihre Typen nicht. Nach einem
# Neustart war ihr Status weg (404), obwohl Crawl- und Trade-Jobs ihn
# behalten. Beide Module spiegeln jetzt jeden Statuswechsel hierher.
def spiegle_job_status(job_id: str, job_type: str, job: dict) -> None:
    """Speichert den Status eines Speicher-Jobs in background_jobs."""
    status = "running" if job.get("status") == "pending" else job.get("status")
    if status not in ("running", "completed", "cancelled", "error"):
        return
    fortschritt = {k: v for k, v in job.items() if not str(k).startswith("_")}
    try:
        with get_db() as conn:
            save_job_state(conn, job_id, job_type, status, fortschritt, job.get("error"))
    except Exception as e:
        # Der Job selbst laeuft weiter; nur die Nachverfolgung nach einem
        # Neustart fehlt dann.
        logging.getLogger(__name__).warning(
            "[Jobs] Status von %s (%s) nicht gespeichert: %s", job_id, job_type, e)


def lade_gespeicherten_job(job_id: str, job_type: str) -> dict | None:
    """Letzter gespeicherter Stand eines Jobs, im Format des Speicher-Jobs."""
    with get_db() as conn:
        job = load_job_by_id(conn, job_id)
    if not job or job.get("job_type") != job_type:
        return None
    return {**(job.get("progress") or {}), "job_id": job_id,
            "status": job["status"], "error": job.get("error_message")}
