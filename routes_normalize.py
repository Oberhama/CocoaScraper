"""
Author: rahn
Datum: 10.03.2026
Version: 1.0
Beschreibung: Normalisierungs-Endpoints (F-12, F-13, F-14) fuer Batch-Korrekturen
              von Einheiten, Laendernamen und Ursprungsvarietaet.
"""
# Aus routes_data.py ausgelagert (Dateigroessen-Limit)

import json
import logging

from fastapi import APIRouter


from database import get_db, dict_from_row
from helpers import (
    herkunft_aus_namen, log_audit, normalize_country, sackgewicht_kg, safe_table,
)
from llm_species import derive_species
from cocoa_lot_fields import COCOA_LOT_CONTENT_WHERE_SQL

logger = logging.getLogger(__name__)

router = APIRouter(tags=["normalize"])


def _normalize_cocoa_countries(conn) -> int:
    """Normalisiert Kakao-Lieferanten- und Bohnenherkunftslaender."""
    normalized = 0
    for table in ("roaster_lot_raw", "roaster_lot_clean"):
        for column in ("product_source_country", "bean_source_country"):
            rows = conn.execute(
                f"SELECT id, {column} FROM {table} "
                f"WHERE ({COCOA_LOT_CONTENT_WHERE_SQL}) AND {column} IS NOT NULL"
            ).fetchall()
            for row in rows:
                country = normalize_country(row[column])
                if country != row[column]:
                    conn.execute(
                        f"UPDATE {table} SET {column} = ? WHERE id = ?",
                        (country, row["id"]),
                    )
                    normalized += 1
        rows = conn.execute(
            f"SELECT id, bean_source_countries FROM {table} "
            f"WHERE ({COCOA_LOT_CONTENT_WHERE_SQL}) "
            "AND bean_source_countries IS NOT NULL"
        ).fetchall()
        for row in rows:
            countries = json.loads(row["bean_source_countries"])
            if not isinstance(countries, list) or any(
                not isinstance(country, str) for country in countries
            ):
                raise ValueError(
                    f"Ungueltige bean_source_countries-Liste in "
                    f"{table}.id={row['id']}"
                )
            canonical = list(dict.fromkeys(
                normalize_country(country) for country in countries
            ))
            if canonical != countries:
                conn.execute(
                    f"UPDATE {table} SET bean_source_countries = ? WHERE id = ?",
                    (json.dumps(canonical, ensure_ascii=False), row["id"]),
                )
                normalized += 1
    return normalized


@router.post("/api/normalize/cocoa-countries")
def normalize_cocoa_countries():
    """Normalisiert Kakao-Herkunftslaender, ohne Kaffee-Altbestand anzufassen."""
    with get_db() as conn:
        normalized = _normalize_cocoa_countries(conn)
    log_audit("cocoa_country_normalization", f"{normalized} cocoa country values")
    return {
        "message": f"{normalized} Kakao-Laenderwerte normalisiert.",
        "normalized": normalized,
    }


# ── F-12: Einheiten-Normalisierung (Saecke → kg) ────────────────────────────

@router.post("/api/normalize/units")
def normalize_units():
    """F-12: volume_sacks -> volume_kg (Sackgewicht je Herkunftsland, BH-48)."""
    converted = 0
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, volume_sacks, origin_country AS herkunft FROM roaster_lot_raw "
            "WHERE volume_sacks IS NOT NULL AND (volume_kg IS NULL OR volume_kg = 0)"
        ).fetchall()
        for row in rows:
            r = dict_from_row(row)
            kg = r["volume_sacks"] * sackgewicht_kg(r["herkunft"])  # BH-48
            conn.execute("UPDATE roaster_lot_raw SET volume_kg = ? WHERE id = ?", (kg, r["id"]))
            converted += 1

        rows = conn.execute(
            "SELECT id, volume_sacks, origin AS herkunft FROM importer_lot_raw "
            "WHERE volume_sacks IS NOT NULL AND (volume_kg IS NULL OR volume_kg = 0)"
        ).fetchall()
        for row in rows:
            r = dict_from_row(row)
            kg = r["volume_sacks"] * sackgewicht_kg(r["herkunft"])  # BH-48
            conn.execute("UPDATE importer_lot_raw SET volume_kg = ? WHERE id = ?", (kg, r["id"]))
            converted += 1

        # AENDERUNG [25.08.2026]: F-22 des Fix-Plans — bewusst KEINE
        # Clean-Tabellen hier.
        # Der Plan sah vor, die Einheiten-Normalisierung analog zu
        # normalize_countries auf die Clean-Tabellen auszuweiten. Beim
        # Umsetzen zeigte sich: WEDER roaster_lot_clean NOCH
        # importer_lot_clean besitzt eine Spalte volume_sacks (nur die
        # Roh-Tabellen haben sie). Die Umrechnung Saecke -> kg kann dort also
        # gar nicht stattfinden; ein entsprechender Block wuerde zur Laufzeit
        # mit "no such column: volume_sacks" abbrechen.
        # F-22 wirkt fuer die Clean-Tabellen daher ausschliesslich ueber
        # normalize_countries.

    log_audit("unit_normalization_batch", f"Converted {converted} entries from sacks to kg")
    return {"message": f"{converted} Eintraege von Saecken in kg konvertiert.", "converted": converted}


# ── F-13: Laendernamen-Normalisierung ────────────────────────────────────────

@router.post("/api/normalize/countries")
def normalize_countries():
    """F-13: Normalize all country names to canonical English form."""
    normalized = 0
    cocoa_normalized = 0
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, origin_country FROM roaster_lot_raw WHERE origin_country IS NOT NULL"
        ).fetchall()
        for row in rows:
            r = dict_from_row(row)
            canonical = normalize_country(r["origin_country"])
            if canonical != r["origin_country"]:
                conn.execute("UPDATE roaster_lot_raw SET origin_country = ? WHERE id = ?",
                             (canonical, r["id"]))
                normalized += 1

        rows = conn.execute(
            "SELECT id, origin FROM importer_lot_raw WHERE origin IS NOT NULL"
        ).fetchall()
        for row in rows:
            r = dict_from_row(row)
            canonical = normalize_country(r["origin"])
            if canonical != r["origin"]:
                conn.execute("UPDATE importer_lot_raw SET origin = ? WHERE id = ?",
                             (canonical, r["id"]))
                normalized += 1

        cocoa_normalized = _normalize_cocoa_countries(conn)

        # AENDERUNG [25.08.2026]: F-22 des Fix-Plans — auch die Clean-Tabellen.
        # normalize_species (weiter unten) macht das laengst richtig; die
        # beiden aelteren Funktionen wurden nie nachgezogen.
        for tabelle, spalte in (
            ("roaster_lot_clean", "origin_country"),
            ("importer_lot_clean", "origin"),
        ):
            rows = conn.execute(
                f"SELECT id, {spalte} FROM {safe_table(tabelle)}"
                f" WHERE {spalte} IS NOT NULL"
            ).fetchall()
            for row in rows:
                r = dict_from_row(row)
                canonical = normalize_country(r[spalte])
                if canonical != r[spalte]:
                    conn.execute(
                        f"UPDATE {safe_table(tabelle)} SET {spalte} = ? WHERE id = ?",
                        (canonical, r["id"]),
                    )
                    normalized += 1

        # AENDERUNG [19.09.2026]: BH-07 — fehlende Importer-Herkunft aus dem
        # Lotnamen, nur wenn er genau ein Land nennt (helpers.herkunft_aus_namen).
        # Vorhandene Werte werden nie ueberschrieben; laeuft als Folgeschritt
        # nach jeder Extraktion und ist damit auch fuer neue Lots wirksam.
        aus_namen = 0
        for tabelle in ("importer_lot_raw", "importer_lot_clean"):
            rows = conn.execute(
                f"SELECT id, coffee_name FROM {safe_table(tabelle)}"
                " WHERE (origin IS NULL OR origin = '') AND coffee_name IS NOT NULL"
            ).fetchall()
            for row in rows:
                land = herkunft_aus_namen(row["coffee_name"])
                if land:
                    conn.execute(
                        f"UPDATE {safe_table(tabelle)} SET origin = ? WHERE id = ?",
                        (land, row["id"]))
                    aus_namen += 1

    log_audit("country_normalization_batch",
              f"{normalized} Kaffee-/Importer-Laendernamen, "
              f"{cocoa_normalized} Kakao-Laendernamen normalisiert, "
              f"{aus_namen} Herkuenfte aus Lotnamen ergaenzt")
    return {"message": f"{normalized + cocoa_normalized} Laendernamen normalisiert, "
                       f"{aus_namen} Herkuenfte aus dem Lotnamen uebernommen.",
            "normalized": normalized + cocoa_normalized,
            "cocoa_normalized": cocoa_normalized,
            "herkunft_aus_namen": aus_namen}


# ── F-14: Ursprungsvarietaet ableiten (Arabica/Robusta/Liberica) ─────────────

@router.post("/api/normalize/species")
def normalize_species():
    """F-14: Leitet die botanische Ursprungsart aus dem variety-Feld ab."""
    derived = 0
    with get_db() as conn:
        # Roaster-Clean: Haupt-Ziel fuer Normalisierung
        rows = conn.execute(
            "SELECT id, variety FROM roaster_lot_clean "
            "WHERE variety IS NOT NULL AND variety != '' "
            "AND (species IS NULL OR species = '')"
        ).fetchall()
        for row in rows:
            r = dict_from_row(row)
            species = derive_species(r["variety"])
            if species:
                conn.execute("UPDATE roaster_lot_clean SET species = ? WHERE id = ?",
                             (species, r["id"]))
                derived += 1

        # Roaster-Raw: Gleiche Ableitung fuer Konsistenz
        rows = conn.execute(
            "SELECT id, variety FROM roaster_lot_raw "
            "WHERE variety IS NOT NULL AND variety != '' "
            "AND (species IS NULL OR species = '')"
        ).fetchall()
        for row in rows:
            r = dict_from_row(row)
            species = derive_species(r["variety"])
            if species:
                conn.execute("UPDATE roaster_lot_raw SET species = ? WHERE id = ?",
                             (species, r["id"]))
                derived += 1

    log_audit("species_normalization", f"Derived species for {derived} lots")
    return {"message": f"{derived} Lots: Ursprungsvarietaet abgeleitet.", "derived": derived}
