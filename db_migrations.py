"""
Author: rahn
Datum: 10.06.2026
Version: 1.1
Beschreibung: Additive Schema-Migrationen fuer CSCTS (ALTER TABLE ADD COLUMN,
              Backfills, Indexe). Aus database.py ausgelagert (500-Zeilen-Regel).
              Wird von database.init_db() nach dem CREATE-TABLE-Block aufgerufen.
"""
# AENDERUNG 10.06.2026: Neue Datei — Migrationsblock aus database.init_db()

import logging
from urllib.parse import urlparse


# AENDERUNG [25.08.2026]: F-56 — die beiden Rebuild-Migrationen der
# Trade-Tabellen liegen in db_migrations_trade.py.
from db_migrations_trade import (
    _cecafe_altzeilen_bereinigen,
    _trade_altlasten_bereinigen,
    _trade_source_ucda_migration,
    _trade_species_migration,
)
from cocoa_profile_fields import COCOA_PROFILE_COLUMN_TYPES


def run_migrations(conn):
    """Fuehrt alle additiven Schema-Migrationen auf einer offenen Connection aus."""
    # AENDERUNG [09.10.2026]: Cocoa-Lieferkettenfelder additiv in bestehende
    # Kaffee-Datenbanken aufnehmen, ohne vorhandene Lot-Daten umzuschreiben.
    for table in ("roaster_lot_raw", "roaster_lot_clean"):
        cols = {
            row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for name, column_type in COCOA_PROFILE_COLUMN_TYPES:
            if name not in cols:
                conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN {name} {column_type}"
                )
                logging.getLogger(__name__).info(
                    "Migration: Added cocoa column '%s' to %s", name, table
                )

    # ── Schema migrations ──
    # ALTER TABLE ADD COLUMN for existing tables that predate newer fields.
    # CREATE TABLE IF NOT EXISTS won't add new columns to already-existing tables.
    _migrate_cols = ["variety", "processing_method", "producer"]
    for table in ("roaster_lot_raw", "roaster_lot_clean"):
        cols = {
            r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for col in _migrate_cols:
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
                logging.getLogger(__name__).info(
                    "Migration: Added '%s' column to %s", col, table
                )

    # source_url/source_type fuer Importer-LLM-Crawl
    _importer_raw_cols = {"source_url": "TEXT", "source_type": "TEXT"}
    cols = {
        r[1] for r in conn.execute("PRAGMA table_info(importer_lot_raw)").fetchall()
    }
    for col, col_type in _importer_raw_cols.items():
        if col not in cols:
            conn.execute(
                f"ALTER TABLE importer_lot_raw ADD COLUMN {col} {col_type}"
            )
            logging.getLogger(__name__).info(
                "Migration: Added '%s' column to importer_lot_raw", col
            )

    # AENDERUNG 04.05.2026: source_url fuer Quellen-Anzeige in importer_lot_clean
    cols = {
        r[1] for r in conn.execute("PRAGMA table_info(importer_lot_clean)").fetchall()
    }
    if "source_url" not in cols:
        conn.execute("ALTER TABLE importer_lot_clean ADD COLUMN source_url TEXT")
        logging.getLogger(__name__).info(
            "Migration: Added 'source_url' column to importer_lot_clean"
        )

    # Fingerprint-Felder fuer Roaster-Lots
    # AENDERUNG [25.08.2026]: F-10 des Fix-Plans — lot_number ergaenzt.
    # Root Cause: Die 7-Signal-Matching-Engine vergleicht seit ihrer Einfuehrung
    # roaster.lot_number gegen importer.lot_number, die Spalte wurde fuer die
    # Roaster-Seite aber nie angelegt. In _compute_match gilt ein Signal schon
    # als "aktiv", wenn EINE Seite Daten hat — sobald das Importer-Lot eine
    # lot_number trug, ging dessen Gewicht (0.05) mit dem Score 0.0 in den
    # Nenner ein. Gemessen an einem sonst identischen Paar: 100.0 -> 88.89.
    # Das Signal konnte per Konstruktion nie positiv beitragen, wurde in den
    # Einstellungen aber als konfigurierbares Gewicht angeboten.
    _fp_roaster_cols = ["project_name", "exporter_name", "certification_id",
                        "lot_number"]
    for table in ("roaster_lot_raw", "roaster_lot_clean"):
        cols = {
            r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for col in _fp_roaster_cols:
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
                logging.getLogger(__name__).info(
                    "Migration: Added '%s' column to %s", col, table
                )

    # AENDERUNG [25.08.2026]: F-25b des Fix-Plans — dedup_skipped.
    # Markiert Roh-Zeilen, deren Clean-Zeile vom semantischen Dedup entfernt
    # wurde. Ohne diese Markierung waehlt extract_roaster_data sie bei jedem
    # Lauf erneut aus, fuegt sie ein und loescht sie wieder (im
    # Produktivbestand 387 von 1187 Zeilen pro Aufruf).
    cols = {
        r[1] for r in conn.execute("PRAGMA table_info(roaster_lot_raw)").fetchall()
    }
    if "dedup_skipped" not in cols:
        conn.execute(
            "ALTER TABLE roaster_lot_raw ADD COLUMN dedup_skipped INTEGER DEFAULT 0"
        )
        logging.getLogger(__name__).info(
            "Migration: Added 'dedup_skipped' column to roaster_lot_raw"
        )

    # resolved_importer fuer Exporter-Resolution
    cols = {
        r[1]
        for r in conn.execute("PRAGMA table_info(roaster_lot_clean)").fetchall()
    }
    if "resolved_importer" not in cols:
        conn.execute(
            "ALTER TABLE roaster_lot_clean ADD COLUMN resolved_importer TEXT"
        )
        logging.getLogger(__name__).info(
            "Migration: Added 'resolved_importer' to roaster_lot_clean"
        )

    # Fingerprint-Felder fuer Importer-Lots
    _fp_importer_cols = ["project_name", "certification_id"]
    for table in ("importer_lot_raw", "importer_lot_clean"):
        cols = {
            r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for col in _fp_importer_cols:
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
                logging.getLogger(__name__).info(
                    "Migration: Added '%s' column to %s", col, table
                )

    # Erweiterte Score-Spalten fuer lot_match
    _match_new_cols = {
        "ico_score": "REAL",
        "exporter_score": "REAL",
        "project_score": "REAL",
        "lot_number_score": "REAL",
        "cert_score": "REAL",
        "match_signals": "TEXT",
    }
    cols = {r[1] for r in conn.execute("PRAGMA table_info(lot_match)").fetchall()}
    for col, col_type in _match_new_cols.items():
        if col not in cols:
            conn.execute(f"ALTER TABLE lot_match ADD COLUMN {col} {col_type}")
            logging.getLogger(__name__).info(
                "Migration: Added '%s' to lot_match", col
            )

    # species-Feld fuer Ursprungsvarietaet (Arabica/Robusta)
    for table in ("roaster_lot_raw", "roaster_lot_clean"):
        cols = {
            r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if "species" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN species TEXT")
            logging.getLogger(__name__).info(
                "Migration: Added 'species' to %s", table
            )

    # Anbaumethoden-Felder (cultivation_system, organic_status, altitude_masl)
    _farming_cols = {
        "cultivation_system": "TEXT",
        "organic_status": "TEXT",
        "altitude_masl": "REAL",
    }
    for table in ("roaster_lot_raw", "roaster_lot_clean"):
        cols = {
            r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for col, col_type in _farming_cols.items():
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
                logging.getLogger(__name__).info(
                    "Migration: Added '%s' to %s", col, table
                )
    _farming_imp = {"organic_status": "TEXT", "altitude_masl": "REAL"}
    for table in ("importer_lot_raw", "importer_lot_clean"):
        cols = {
            r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for col, col_type in _farming_imp.items():
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
                logging.getLogger(__name__).info(
                    "Migration: Added '%s' to %s", col, table
                )

    # region + cooperative als separate Spalten (aus region_cooperative)
    _region_split_cols = {"region": "TEXT", "cooperative": "TEXT"}
    for table in (
        "roaster_lot_raw",
        "roaster_lot_clean",
        "importer_lot_raw",
        "importer_lot_clean",
    ):
        cols = {
            r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for col, col_type in _region_split_cols.items():
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
                logging.getLogger(__name__).info(
                    "Migration: Added '%s' column to %s", col, table
                )

    # Backfill: bestehende region_cooperative-Daten aufteilen
    # AENDERUNG [25.08.2026]: F-53 des Fix-Plans — nur noch einmal ausfuehren.
    # Root Cause: Der Backfill lief bei JEDEM Serverstart: vier
    # Volltabellen-Scans plus ein UPDATE je Treffer. Zeilen, deren
    # region_cooperative nur Leerzeichen enthaelt, liefern (None, None) und
    # wurden deshalb bei jedem Start erneut verarbeitet — der Backfill kam nie
    # zum Ende. Ein Marker in app_settings beendet das; zusaetzlich schliesst
    # die WHERE-Klausel leere Werte aus.
    marker = conn.execute(
        "SELECT value FROM app_settings WHERE key = 'backfill_region_done'"
    ).fetchone()
    if marker and marker[0] == "1":
        _region_backfill_uebersprungen = True
    else:
        _region_backfill_uebersprungen = False
        _backfill_region_cooperative(conn)

    _weitere_migrationen(conn)
    _migrate_chocolate_producer_domains(conn)


def _backfill_region_cooperative(conn):
    """Teilt bestehende region_cooperative-Werte einmalig in region+cooperative."""
    from text_utils import split_region_cooperative

    for table in (
        "roaster_lot_raw",
        "roaster_lot_clean",
        "importer_lot_raw",
        "importer_lot_clean",
    ):
        rows_to_split = conn.execute(
            f"SELECT id, region_cooperative FROM {table} "
            f"WHERE region_cooperative IS NOT NULL"
            f"  AND TRIM(region_cooperative) != ''"
            f"  AND region IS NULL"
        ).fetchall()
        for row in rows_to_split:
            region_val, coop_val = split_region_cooperative(row[1])
            conn.execute(
                f"UPDATE {table} SET region = ?, cooperative = ? WHERE id = ?",
                (region_val, coop_val, row[0]),
            )
        if rows_to_split:
            logging.getLogger(__name__).info(
                "Migration: Backfilled %d rows in %s (region/cooperative)",
                len(rows_to_split),
                table,
            )

    conn.execute(
        "INSERT OR REPLACE INTO app_settings (key, value, updated_at)"
        " VALUES ('backfill_region_done', '1', datetime('now'))"
    )


def _weitere_migrationen(conn):
    """Fortsetzung von run_migrations (nach dem einmaligen Backfill)."""

    # Review-Spalten fuer Domain-Vorpruefung (LLM-Reviewer)
    _review_cols = {
        "review_status": "TEXT",  # NULL, 'approved', 'false_positive'
        "review_reason": "TEXT",
        "review_ts": "TEXT",
        "review_model": "TEXT",
        "domain_title": "TEXT",
    }
    for table in ("chocolate_producer_domains", "importer_domains"):
        cols = {
            r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for col, col_type in _review_cols.items():
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
                logging.getLogger(__name__).info(
                    "Migration: Added '%s' column to %s", col, table
                )

    # AENDERUNG 05.05.2026: validation_flags fuer regelbasierte Plausibilitaetspruefung
    _vf_cols = conn.execute(
        "PRAGMA table_info(roaster_lot_clean)"
    ).fetchall()
    _vf_col_names = {r[1] for r in _vf_cols}
    if "validation_flags" not in _vf_col_names:
        conn.execute(
            "ALTER TABLE roaster_lot_clean ADD COLUMN validation_flags TEXT"
        )
        logging.getLogger(__name__).info(
            "Migration: Added 'validation_flags' to roaster_lot_clean"
        )

    # AENDERUNG 10.06.2026: background_jobs-CHECK um Trade-Job-Typen erweitern.
    # SQLite kann CHECK-Constraints nicht per ALTER aendern -> Tabellen-Rebuild.
    # Guard: nur migrieren, wenn das bestehende DDL 'trade_fetch' noch nicht kennt.
    _bg_ddl_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='background_jobs'"
    ).fetchone()
    # AENDERUNG [19.09.2026]: BH-44 — Guard auf die zuletzt ergaenzten Typen
    # (gap_fill, correction); ein Rebuild nimmt alle Typen zugleich auf.
    if _bg_ddl_row and "'correction'" not in (_bg_ddl_row[0] or ""):
        conn.execute(
            """CREATE TABLE background_jobs_new (
                job_id TEXT PRIMARY KEY,
                job_type TEXT NOT NULL CHECK(job_type IN
                    ('roaster_crawl','importer_crawl','domain_review',
                     'trade_fetch','exporter_research','gap_fill','correction')),
                status TEXT NOT NULL CHECK(status IN ('running','completed','cancelled','error')),
                started_at TEXT NOT NULL,
                completed_at TEXT,
                progress_json TEXT,
                error_message TEXT
            )"""
        )
        conn.execute("INSERT INTO background_jobs_new SELECT * FROM background_jobs")
        conn.execute("DROP TABLE background_jobs")
        conn.execute("ALTER TABLE background_jobs_new RENAME TO background_jobs")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_bg_jobs_status ON background_jobs(status)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_bg_jobs_type ON background_jobs(job_type)"
        )
        logging.getLogger(__name__).info(
            "Migration: background_jobs rebuilt (job_type-CHECK um gap_fill/correction erweitert)"
        )

    # AENDERUNG 10.06.2026: species-Spalte als Teil des UPSERT-Keys in den
    # Trade-Flow-Tabellen. SQLite kann UNIQUE-Constraints nicht per ALTER
    # erweitern -> Tabellen-Rebuild (Muster wie background_jobs oben).
    # Guard: nur migrieren, wenn die species-Spalte noch fehlt.
    _trade_species_migration(conn)

    # AENDERUNG 10.06.2026: neue Flow-Quelle 'ucda' im source-CHECK ergaenzen
    # (Rebuild, da SQLite CHECK-Constraints nicht per ALTER aendern kann).
    _trade_source_ucda_migration(conn)

    # AENDERUNG [19.09.2026]: BH-26 — CECAFE-Altzeilen nach F-30 entfernen
    _cecafe_altzeilen_bereinigen(conn)
    _trade_altlasten_bereinigen(conn)

    # Performance Indexes
    _indexes = [
        "CREATE INDEX IF NOT EXISTS idx_etf_group ON exporter_trade_flow(exporter_group)",
        "CREATE INDEX IF NOT EXISTS idx_etf_period ON exporter_trade_flow(period)",
        "CREATE INDEX IF NOT EXISTS idx_ctf_reporter ON country_trade_flow(reporter_country)",
        "CREATE INDEX IF NOT EXISTS idx_chocolate_producer_domains_crawled ON chocolate_producer_domains(crawled)",
        "CREATE INDEX IF NOT EXISTS idx_chocolate_producer_domains_review ON chocolate_producer_domains(review_status)",
        "CREATE INDEX IF NOT EXISTS idx_importer_domains_crawled ON importer_domains(crawled)",
        "CREATE INDEX IF NOT EXISTS idx_importer_domains_review ON importer_domains(review_status)",
        "CREATE INDEX IF NOT EXISTS idx_rlc_origin ON roaster_lot_clean(origin_country)",
        "CREATE INDEX IF NOT EXISTS idx_rlc_roaster ON roaster_lot_clean(roaster_name)",
        "CREATE INDEX IF NOT EXISTS idx_ilc_origin ON importer_lot_clean(origin)",
        "CREATE INDEX IF NOT EXISTS idx_ilc_importer ON importer_lot_clean(importer_name)",
        "CREATE INDEX IF NOT EXISTS idx_match_confidence ON lot_match(confidence_level)",
        "CREATE INDEX IF NOT EXISTS idx_match_score ON lot_match(match_score)",
    ]
    for idx_sql in _indexes:
        conn.execute(idx_sql)

    # AENDERUNG [19.09.2026]: BH-02 des Fix-Plans vom 19.09.2026.
    # Aeltere Installationen trugen den OpenRouter-Schluessel in app_settings
    # (bis 10.06.2026). Gelesen wird er nirgends mehr (routes_settings entfernt
    # ihn nur aus der Antwort), er ginge aber ueber /api/export/sqlite mit
    # hinaus. Idempotent: loescht nichts, wenn die Zeile fehlt.
    conn.execute("DELETE FROM app_settings WHERE key = 'openrouter_api_key'")

    _domain_id_migration(conn)
    _waehrung_migration(conn)


def _host_ohne_www(url: str | None) -> str:
    """Host einer URL oder Domain, klein und ohne fuehrendes 'www.'."""
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _migrate_chocolate_producer_domains(conn):
    """Kopiert bisherige Roaster-Domains verlustfrei in die aktive Producer-Tabelle."""
    legacy = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    if "roaster_domains" not in legacy:
        return

    producer_cols = {
        row[1] for row in conn.execute(
            "PRAGMA table_info(chocolate_producer_domains)"
        )
    }
    legacy_cols = {
        row[1] for row in conn.execute("PRAGMA table_info(roaster_domains)")
    }
    fields = (
        "id", "domain_url", "crawled", "created_at", "review_status",
        "review_reason", "review_ts", "review_model", "domain_title",
    )
    target_fields = [field for field in fields if field in producer_cols]
    select_fields = [
        field if field in legacy_cols else "NULL AS " + field
        for field in target_fields
    ]
    conn.execute(
        "INSERT OR IGNORE INTO chocolate_producer_domains "
        f"({', '.join(target_fields)}) SELECT {', '.join(select_fields)} "
        "FROM roaster_domains"
    )
    logging.getLogger(__name__).info(
        "Migration: Roaster-Domains in Chocolate-Producer-Domains uebernommen"
    )


def _domain_id_migration(conn):
    """raw-Tabellen erhalten domain_id; Altbestand wird ueber den Host zugeordnet.

    AENDERUNG [19.09.2026]: BH-14 des Fix-Plans vom 19.09.2026.
    Root Cause: Ein false_positive-Urteil wirkte nur VOR dem Crawl. Die raw-
    Tabellen kannten ihre Domain nicht (nur roaster_name bzw. source_url),
    Extraktion, Gap-Fill und Matching konnten den Review-Status also nicht
    pruefen. Idempotent: die Spalte wird nur angelegt, wenn sie fehlt; der
    Nachtrag betrifft nur Zeilen mit domain_id IS NULL.
    """
    for raw_tabelle, domain_tabelle in (("roaster_lot_raw", "chocolate_producer_domains"),
                                        ("importer_lot_raw", "importer_domains")):
        spalten = {r[1] for r in conn.execute(f"PRAGMA table_info({raw_tabelle})")}
        if "domain_id" not in spalten:
            conn.execute(f"ALTER TABLE {raw_tabelle} ADD COLUMN domain_id INTEGER")
            logging.getLogger(__name__).info(
                "Migration: Added 'domain_id' to %s", raw_tabelle)
        host_zu_id = {
            _host_ohne_www(url): domain_id
            for domain_id, url in conn.execute(f"SELECT id, domain_url FROM {domain_tabelle}")
        }
        offen = conn.execute(
            f"SELECT id, source_url FROM {raw_tabelle} "
            "WHERE domain_id IS NULL AND source_url IS NOT NULL"
        ).fetchall()
        zuordnung = [
            (host_zu_id[_host_ohne_www(url)], lot_id)
            for lot_id, url in offen if _host_ohne_www(url) in host_zu_id
        ]
        if zuordnung:
            conn.executemany(
                f"UPDATE {raw_tabelle} SET domain_id = ? WHERE id = ?", zuordnung)
        conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{raw_tabelle}_domain "
                     f"ON {raw_tabelle}(domain_id)")


def _waehrung_migration(conn):
    """roaster_lot_raw/-clean erhalten price_currency (ISO-Code des Preises).

    AENDERUNG [19.09.2026]: BH-21 des Fix-Plans vom 19.09.2026. Die Waehrung
    wurde nirgends gespeichert; EUR-Preise landeten als USD. NULL heisst wie
    bisher: keine Waehrung erkannt, als USD behandelt. Idempotent.
    """
    for tabelle in ("roaster_lot_raw", "roaster_lot_clean"):
        spalten = {r[1] for r in conn.execute(f"PRAGMA table_info({tabelle})")}
        if "price_currency" not in spalten:
            conn.execute(f"ALTER TABLE {tabelle} ADD COLUMN price_currency TEXT")
            logging.getLogger(__name__).info(
                "Migration: Added 'price_currency' to %s", tabelle)
