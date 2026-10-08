"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Rebuild-Migrationen der Trade-Tabellen — species-Spalte und
              UCDA-Quelle im CHECK-Constraint.
              Aus db_migrations.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# db_migrations.py lag bei 505 Zeilen. Diese beiden Migrationen sind von
# anderer Art als die uebrigen: sie bauen Tabellen komplett neu auf, weil sich
# UNIQUE-Schluessel und CHECK-Constraints nicht additiv aendern lassen. Sie
# brauchen deshalb mehr Sorgfalt und stehen jetzt fuer sich.

import logging

logger = logging.getLogger(__name__)


# AENDERUNG 10.06.2026: Rebuild-Migration fuer die species-Spalte
def _trade_species_migration(conn):
    """Fuegt species in exporter_trade_flow/country_trade_flow ein (Rebuild).

    species ist Teil des UNIQUE-Keys ('' = von der Quelle nicht angegeben) —
    ein ALTER TABLE ADD COLUMN reicht daher nicht. Bestehende Zeilen werden
    mit species='' uebernommen. Die Indexe legt der _indexes-Block in
    run_migrations() direkt danach wieder an.
    """
    log = logging.getLogger(__name__)

    cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(exporter_trade_flow)").fetchall()}
    if cols and "species" not in cols:
        conn.execute(
            """CREATE TABLE exporter_trade_flow_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                exporter_group TEXT NOT NULL,
                exporter_name_source TEXT,
                mapping_id INTEGER,
                source TEXT NOT NULL CHECK(source IN ('trase','cecafe','llm','ucda')),
                origin_country TEXT NOT NULL,
                origin_region TEXT NOT NULL DEFAULT '',
                destination_country TEXT NOT NULL,
                period TEXT NOT NULL,
                period_type TEXT NOT NULL CHECK(period_type IN ('year','month')),
                species TEXT NOT NULL DEFAULT '',
                volume_kg REAL,
                value_usd REAL,
                price_usd_per_kg REAL,
                match_method TEXT CHECK(match_method IN ('exact','alias','fuzzy','manual')),
                match_score REAL,
                source_url TEXT,
                source_detail TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (mapping_id) REFERENCES exporter_mapping(id),
                UNIQUE(exporter_group, source, origin_country, origin_region,
                       destination_country, period, species)
            )"""
        )
        conn.execute(
            """INSERT INTO exporter_trade_flow_new
               (id, exporter_group, exporter_name_source, mapping_id, source,
                origin_country, origin_region, destination_country, period,
                period_type, species, volume_kg, value_usd, price_usd_per_kg,
                match_method, match_score, source_url, source_detail,
                created_at, updated_at)
               SELECT id, exporter_group, exporter_name_source, mapping_id,
                      source, origin_country, origin_region,
                      destination_country, period, period_type, '',
                      volume_kg, value_usd, price_usd_per_kg, match_method,
                      match_score, source_url, source_detail,
                      created_at, updated_at
               FROM exporter_trade_flow"""
        )
        conn.execute("DROP TABLE exporter_trade_flow")
        conn.execute(
            "ALTER TABLE exporter_trade_flow_new RENAME TO exporter_trade_flow"
        )
        log.info("Migration: exporter_trade_flow rebuilt (species im UNIQUE-Key)")

    cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(country_trade_flow)").fetchall()}
    if cols and "species" not in cols:
        conn.execute(
            """CREATE TABLE country_trade_flow_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reporter_country TEXT NOT NULL,
                partner_country TEXT NOT NULL,
                flow TEXT NOT NULL CHECK(flow IN ('export','import')),
                hs_code TEXT NOT NULL,
                period TEXT NOT NULL,
                period_type TEXT NOT NULL CHECK(period_type IN ('year','month')),
                species TEXT NOT NULL DEFAULT '',
                volume_kg REAL,
                value_usd REAL,
                price_usd_per_kg REAL,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now')),
                UNIQUE(reporter_country, partner_country, flow, hs_code,
                       period, species)
            )"""
        )
        conn.execute(
            """INSERT INTO country_trade_flow_new
               (id, reporter_country, partner_country, flow, hs_code, period,
                period_type, species, volume_kg, value_usd, price_usd_per_kg,
                created_at, updated_at)
               SELECT id, reporter_country, partner_country, flow, hs_code,
                      period, period_type, '', volume_kg, value_usd,
                      price_usd_per_kg, created_at, updated_at
               FROM country_trade_flow"""
        )
        conn.execute("DROP TABLE country_trade_flow")
        conn.execute(
            "ALTER TABLE country_trade_flow_new RENAME TO country_trade_flow"
        )
        log.info("Migration: country_trade_flow rebuilt (species im UNIQUE-Key)")


# AENDERUNG 10.06.2026: Rebuild-Migration fuer die Flow-Quelle 'ucda'
def _trade_source_ucda_migration(conn):
    """Ergaenzt 'ucda' im source-CHECK von exporter_trade_flow (Rebuild).

    SQLite kann CHECK-Constraints nicht per ALTER aendern. Guard: nur
    migrieren, wenn das bestehende DDL 'ucda' noch nicht kennt (Tabelle
    existiert bereits und enthaelt die species-Spalte aus der vorherigen
    Migration). Bestehende Zeilen bleiben unveraendert erhalten.
    """
    log = logging.getLogger(__name__)
    ddl_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' "
        "AND name='exporter_trade_flow'"
    ).fetchone()
    if not ddl_row or "'ucda'" in (ddl_row[0] or ""):
        return

    conn.execute(
        """CREATE TABLE exporter_trade_flow_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exporter_group TEXT NOT NULL,
            exporter_name_source TEXT,
            mapping_id INTEGER,
            source TEXT NOT NULL CHECK(source IN ('trase','cecafe','llm','ucda')),
            origin_country TEXT NOT NULL,
            origin_region TEXT NOT NULL DEFAULT '',
            destination_country TEXT NOT NULL,
            period TEXT NOT NULL,
            period_type TEXT NOT NULL CHECK(period_type IN ('year','month')),
            species TEXT NOT NULL DEFAULT '',
            volume_kg REAL,
            value_usd REAL,
            price_usd_per_kg REAL,
            match_method TEXT CHECK(match_method IN ('exact','alias','fuzzy','manual')),
            match_score REAL,
            source_url TEXT,
            source_detail TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (mapping_id) REFERENCES exporter_mapping(id),
            UNIQUE(exporter_group, source, origin_country, origin_region,
                   destination_country, period, species)
        )"""
    )
    conn.execute(
        """INSERT INTO exporter_trade_flow_new
           SELECT id, exporter_group, exporter_name_source, mapping_id, source,
                  origin_country, origin_region, destination_country, period,
                  period_type, species, volume_kg, value_usd, price_usd_per_kg,
                  match_method, match_score, source_url, source_detail,
                  created_at, updated_at
           FROM exporter_trade_flow"""
    )
    conn.execute("DROP TABLE exporter_trade_flow")
    conn.execute(
        "ALTER TABLE exporter_trade_flow_new RENAME TO exporter_trade_flow"
    )
    log.info("Migration: exporter_trade_flow rebuilt (source-CHECK um 'ucda')")


# AENDERUNG [19.09.2026]: BH-26 des Fix-Plans vom 19.09.2026.
# Root Cause: F-30 (25.08.2026) stellte CECAFE-Roestkaffee auf HS 090121 und
# loeslichen Kaffee auf 2101 um, liess die vorher unter 0901 gespeicherten
# Zeilen aber stehen. Beide Fassungen zaehlten mit (32 Zeilen, 2025-01 bis
# 2026-04; Roasted 2025 doppelt mit 58.702 Sack). Geloescht wird eine
# Altzeile NUR, wenn die korrigierte Zeile fuer dieselbe Relation und
# Periode existiert — ohne Gegenstueck bleibt sie, damit nichts verloren geht.
# Idempotent: ein zweiter Lauf findet nichts mehr.
_CECAFE_NEUER_CODE = {"Roasted": "090121", "Soluble": "2101"}


def _cecafe_altzeilen_bereinigen(conn):
    """Entfernt CECAFE-Altzeilen (Roasted/Soluble unter 0901) mit Gegenstueck."""
    geloescht = 0
    for species, neuer_code in _CECAFE_NEUER_CODE.items():
        geloescht += conn.execute(
            """DELETE FROM country_trade_flow
               WHERE hs_code = '0901' AND species = ?
                 AND EXISTS (
                   SELECT 1 FROM country_trade_flow neu
                   WHERE neu.hs_code = ? AND neu.species = country_trade_flow.species
                     AND neu.period = country_trade_flow.period
                     AND neu.reporter_country = country_trade_flow.reporter_country
                     AND neu.partner_country = country_trade_flow.partner_country
                     AND neu.flow = country_trade_flow.flow)""",
            (species, neuer_code),
        ).rowcount
    if geloescht:
        logger.info("Migration: %d CECAFE-Altzeilen (HS 0901 Roasted/Soluble) entfernt",
                    geloescht)


# AENDERUNG [19.09.2026]: BH-38 des Fix-Plans vom 19.09.2026 — Datenaltlasten.
# 1. Ein LLM-Flow ueber 3 Mrd. kg (ECOM, 10.06.2026) stammt aus der Zeit vor
#    der Plausibilitaetspruefung; neu wuerde er bei der Aufnahme verworfen.
#    Grenze wortgleich zu trade_models.MAX_PLAUSIBLE_FLOW_KG (Migrationen sind
#    eingefroren; ein Import von trade_models zoege helpers/database in die
#    Migrationskette).
# 2. Trase-Zeilen mit dem Ziel "Unknown Country" erhalten den Marker UNKNOWN
#    (trade_models.DESTINATION_UNKNOWN). Kollidiert der neue Schluessel mit
#    einer vorhandenen Zeile, bleibt die alte stehen und wird gemeldet.
# Idempotent: ein zweiter Lauf findet nichts mehr.
_ALTLAST_MAX_FLOW_KG = 1_000_000_000


def _trade_altlasten_bereinigen(conn):
    """Entfernt unplausible LLM-Flows, vereinheitlicht unbekannte Ziele."""
    geloescht = conn.execute(
        "DELETE FROM exporter_trade_flow WHERE source = 'llm' AND volume_kg > ?",
        (_ALTLAST_MAX_FLOW_KG,),
    ).rowcount
    umbenannt = conn.execute(
        "UPDATE OR IGNORE exporter_trade_flow SET destination_country = 'UNKNOWN' "
        "WHERE source = 'trase' AND lower(destination_country) LIKE '%unknown%' "
        "AND destination_country <> 'UNKNOWN'"
    ).rowcount
    uebrig = conn.execute(
        "SELECT COUNT(*) FROM exporter_trade_flow WHERE source = 'trase' "
        "AND lower(destination_country) LIKE '%unknown%' "
        "AND destination_country <> 'UNKNOWN'"
    ).fetchone()[0]
    if geloescht or umbenannt:
        logger.info("Migration: %d unplausible LLM-Flows entfernt, %d Trase-Ziele "
                    "auf UNKNOWN gesetzt", geloescht, umbenannt)
    if uebrig:
        logger.warning("Migration: %d Trase-Zeilen mit unbekanntem Ziel kollidieren "
                       "mit einer vorhandenen UNKNOWN-Zeile und bleiben stehen", uebrig)
