"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Exporter-Mapping-CRUD und Matching-Gewichte.
              Aus routes_data.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# routes_data.py lag bei 645 Zeilen. Der Schnitt folgt der fachlichen Grenze:
# Lot-Browsing und Matching-Lauf bleiben in routes_data.py, die Verwaltung der
# Exporter-Mappings und der Matching-Gewichte ist eine eigene Aufgabe mit
# eigenem Frontend-Tab (static/js/exporters.js). Gleiches Muster wie bei
# routes_export.py und routes_normalize.py.

import math
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from database import get_db, rows_to_list
from helpers import log_audit, safe_table
from fingerprint_matching import load_fingerprint_config

router = APIRouter()


# ── Exporter-Mapping CRUD ────────────────────────────────────────────────────
# Exporter-Mapping-Verwaltung fuer Fingerprinting


class ExporterMappingInput(BaseModel):
    subsidiary_name: str
    parent_importer: str
    alias_brands: Optional[str] = ""
    country: Optional[str] = ""
    notes: Optional[str] = ""


@router.get("/api/exporter-mappings")
def list_exporter_mappings():
    """Liste aller Exporter-Mappings."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM exporter_mapping ORDER BY parent_importer, subsidiary_name"
        ).fetchall()
    return rows_to_list(rows)


@router.post("/api/exporter-mappings")
def create_exporter_mapping(data: ExporterMappingInput):
    """Neues Exporter-Mapping anlegen."""
    with get_db() as conn:
        cursor = conn.execute(
            """INSERT INTO exporter_mapping
               (subsidiary_name, parent_importer, alias_brands, country, notes)
               VALUES (?, ?, ?, ?, ?)""",
            (
                data.subsidiary_name,
                data.parent_importer,
                data.alias_brands,
                data.country,
                data.notes,
            ),
        )
        new_id = cursor.lastrowid
    log_audit(
        "exporter_mapping_create", f"{data.subsidiary_name} → {data.parent_importer}"
    )
    return {"id": new_id, "message": "Exporter-Mapping angelegt."}


# AENDERUNG [25.08.2026]: F-17 des Fix-Plans — Umbenennung zieht die
# abhaengigen Trade-Daten mit.
# Root Cause: exporter_trade_flow.exporter_group ist eine denormalisierte Kopie
# von parent_importer ohne referenzielle Kopplung (bewusst so, weil
# parent_importer nicht UNIQUE ist), es gab aber keine Pflege-Logik fuer
# Umbenennungen. Gemessen: nach PUT mit geaendertem parent_importer lieferte
# der Drilldown unter dem neuen Namen flow_count 0 und unter dem alten Namen
# HTTP 404 — die Daten lagen unerreichbar in der Tabelle und der Nutzer musste
# annehmen, sie seien weg.
_UMBENENNBARE_TABELLEN = (
    "exporter_trade_flow",
    "exporter_profile",
    "exporter_report",
)


@router.put("/api/exporter-mappings/{mapping_id}")
def update_exporter_mapping(mapping_id: int, data: ExporterMappingInput):
    """Exporter-Mapping bearbeiten; benennt abhaengige Trade-Daten mit um."""
    umbenannt: dict[str, int] = {}
    with get_db() as conn:
        existing = conn.execute(
            "SELECT parent_importer FROM exporter_mapping WHERE id = ?", (mapping_id,)
        ).fetchone()
        if not existing:
            raise HTTPException(404, f"Mapping {mapping_id} nicht gefunden.")

        alter_name = existing["parent_importer"]
        neuer_name = data.parent_importer
        if alter_name != neuer_name:
            # Traegt eine ANDERE Mapping-Zeile den alten Namen noch, gehoeren
            # die Trade-Daten weiterhin zu ihr — dann darf nicht umbenannt
            # werden, sonst wuerden fremde Daten mitgezogen.
            weitere = conn.execute(
                "SELECT COUNT(*) FROM exporter_mapping"
                " WHERE parent_importer = ? AND id != ?",
                (alter_name, mapping_id),
            ).fetchone()[0]
            if weitere:
                raise HTTPException(
                    409,
                    f"'{alter_name}' ist noch bei {weitere} weiteren Mappings als "
                    f"Mutter-Importeur gesetzt. Die Handelsdaten liessen sich "
                    f"nicht eindeutig zuordnen — bitte zuerst die anderen "
                    f"Mappings anpassen.",
                )
            for tabelle in _UMBENENNBARE_TABELLEN:
                cur = conn.execute(
                    f"UPDATE {safe_table(tabelle)} SET exporter_group = ?"
                    f" WHERE exporter_group = ?",
                    (neuer_name, alter_name),
                )
                if cur.rowcount:
                    umbenannt[tabelle] = cur.rowcount

        conn.execute(
            """UPDATE exporter_mapping
               SET subsidiary_name = ?, parent_importer = ?, alias_brands = ?,
                   country = ?, notes = ?
               WHERE id = ?""",
            (
                data.subsidiary_name,
                data.parent_importer,
                data.alias_brands,
                data.country,
                data.notes,
                mapping_id,
            ),
        )
    log_audit(
        "exporter_mapping_update",
        f"ID {mapping_id}: {data.subsidiary_name} → {data.parent_importer}"
        + (f", Trade-Daten umbenannt: {umbenannt}" if umbenannt else ""),
    )
    meldung = "Mapping aktualisiert."
    if umbenannt:
        gesamt = sum(umbenannt.values())
        meldung += f" {gesamt} abhaengige Trade-Datensaetze mit umbenannt."
    return {"message": meldung, "renamed": umbenannt}


@router.delete("/api/exporter-mappings/{mapping_id}")
def delete_exporter_mapping(mapping_id: int):
    """Exporter-Mapping loeschen — nur wenn keine Handelsstroeme darauf zeigen.

    AENDERUNG [25.08.2026]: F-17 des Fix-Plans — FK-Verletzung abfangen.
    Root Cause: exporter_trade_flow.mapping_id ist ein echter Foreign Key.
    Existierten Fluesse, scheiterte das DELETE mit einer unbehandelten
    sqlite3.IntegrityError; das Frontend zeigte nur "Fehler: Internal Server
    Error". Bewusst 409 statt mapping_id = NULL: das stille Kappen der
    Herkunft kostet Datenqualitaet, die sich spaeter nicht rekonstruieren
    laesst.
    """
    with get_db() as conn:
        existing = conn.execute(
            "SELECT id FROM exporter_mapping WHERE id = ?", (mapping_id,)
        ).fetchone()
        if not existing:
            raise HTTPException(404, f"Mapping {mapping_id} nicht gefunden.")

        verweise = conn.execute(
            "SELECT COUNT(*) FROM exporter_trade_flow WHERE mapping_id = ?",
            (mapping_id,),
        ).fetchone()[0]
        if verweise:
            raise HTTPException(
                409,
                f"{verweise} Handelsstroeme verweisen auf dieses Mapping. "
                f"Loeschen wuerde ihre Herkunft kappen — bitte zuerst die "
                f"betroffenen Trade-Daten pruefen.",
            )
        conn.execute("DELETE FROM exporter_mapping WHERE id = ?", (mapping_id,))
    log_audit("exporter_mapping_delete", f"ID {mapping_id} geloescht")
    return {"message": "Mapping geloescht."}


# ── Match-Weight Settings ────────────────────────────────────────────────────
# Signal-Gewichte + Threshold via API konfigurierbar
# Pydantic-Model + Whitelist-Validierung statt raw dict

VALID_WEIGHT_SIGNALS = {
    "name",
    "region",
    "ico",
    "exporter",
    "project",
    "lot_number",
    "cert",
}


# AENDERUNG [19.09.2026]: BH-44 — Werte pruefen statt sie ungeprueft zu
# speichern. "abc" oder -5 landeten in app_settings; beim Laden fiel das
# Matching still auf die Standardwerte zurueck.
class MatchWeightsInput(BaseModel):
    weights: Optional[dict[str, float]] = None
    threshold: Optional[float] = Field(None, ge=0, le=100)


@router.get("/api/settings/match-weights")
def get_match_weights():
    """Aktuelle Matching-Gewichte und Threshold lesen."""
    with get_db() as conn:
        config = load_fingerprint_config(conn)
    return {"weights": config.weights, "threshold": config.threshold}


@router.put("/api/settings/match-weights")
def update_match_weights(data: MatchWeightsInput):
    """Matching-Gewichte und Threshold aktualisieren.

    Erwartet: {"weights": {"name": 0.25, ...}, "threshold": 55}
    Nur die 7 bekannten Signal-Keys werden akzeptiert.
    """
    weights = data.weights or {}

    # Whitelist-Validierung: unbekannte Signal-Keys ablehnen
    unknown_keys = set(weights.keys()) - VALID_WEIGHT_SIGNALS
    if unknown_keys:
        raise HTTPException(
            status_code=400,
            detail=f"Unbekannte Signal-Keys: {', '.join(sorted(unknown_keys))}. "
            f"Erlaubt: {', '.join(sorted(VALID_WEIGHT_SIGNALS))}",
        )

    ungueltig = {k: v for k, v in weights.items()
                 if not math.isfinite(v) or not 0 <= v <= 1}
    if ungueltig:
        raise HTTPException(
            status_code=400,
            detail=f"Gewichte muessen zwischen 0 und 1 liegen: {ungueltig}",
        )

    with get_db() as conn:
        for signal, value in weights.items():
            key = f"match_weight_{signal}"
            conn.execute(
                "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
                (key, str(value)),
            )

        if data.threshold is not None:
            conn.execute(
                "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
                ("match_threshold", str(data.threshold)),
            )

    log_audit(
        "match_weights_update", f"Gewichte: {weights}, Threshold: {data.threshold}"
    )
    return {"message": "Matching-Gewichte aktualisiert."}
