"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Extraktions-Endpoints (F-05 Roaster raw->clean, F-08 Spot-List-
              Parsing, F-09 Importer raw->clean) inkl. Coffee-Name-Enrichment
              und semantischer Deduplizierung.
              Aus routes_pipeline.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG 10.06.2026: Neue Datei — Extraktions-Endpoints aus routes_pipeline.py

import json as _json
import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse


from database import (
    NICHT_ABGELEHNT_IMPORTEUR, NICHT_ABGELEHNT_ROESTER, dict_from_row, get_db,
)
from error_responses import melde_fehler
from helpers import log_error, log_audit, normalize_country, sackgewicht_kg
from text_utils import _normalize_producer, split_region_cooperative
from llm_species import derive_species
from llm_validation import detect_ico_numbers
from lot_validator import validate_lot
from waehrung import in_usd
# AENDERUNG [25.08.2026]: F-56 — Anreicherung und Dedup liegen jetzt in
# extract_helpers.py.
from extract_helpers import (
    _enrich_coffee_name,
    _semantic_dedup_clean,
    fehlende_pflichtfelder,
)

router = APIRouter()
logger = logging.getLogger(__name__)




@router.post("/api/extract/roasters")
def extract_roaster_data():
    """F-05: Process roaster_lot_raw -> roaster_lot_clean.

    Pipeline: quality gates, normalization, insert, semantic dedup.
    """
    try:
        with get_db() as conn:
            rows = conn.execute(
                # AENDERUNG [25.08.2026]: F-25b — bereits deduplizierte
                # Roh-Zeilen ausschliessen, sonst laeuft der Kreislauf weiter.
                "SELECT * FROM roaster_lot_raw"
                " WHERE processed = 1"
                "   AND COALESCE(dedup_skipped, 0) = 0"
                "   AND id NOT IN (SELECT raw_id FROM roaster_lot_clean"
                "                  WHERE raw_id IS NOT NULL)"
                # AENDERUNG [19.09.2026]: BH-14 — keine Lots abgelehnter Domains
                f"   AND {NICHT_ABGELEHNT_ROESTER}"
            ).fetchall()

            if not rows:
                return {"message": "Keine neuen Roaster-Daten.", "extracted": 0}

            extracted = 0
            skipped = 0
            skipped_reasons: dict[str, int] = {}

            for row in rows:
                r = dict_from_row(row)

                if not r.get("roaster_name"):
                    log_error(
                        "F-05",
                        "validation",
                        "roaster_name missing",
                        r.get("source_url"),
                        conn=conn,
                    )
                    skipped += 1
                    skipped_reasons["no_roaster_name"] = (
                        skipped_reasons.get("no_roaster_name", 0) + 1
                    )
                    continue

                # AENDERUNG [25.08.2026]: F-09 — URL-Gate ersatzlos entfernt,
                # siehe Begruendung bei _is_report_url weiter oben.

                # F-12: Unit conversion (sacks -> kg)
                volume_kg = r.get("volume_kg")
                if not volume_kg and r.get("volume_sacks"):
                    try:
                        # AENDERUNG [19.09.2026]: BH-48 — Sackgewicht je Land
                        volume_kg = float(r["volume_sacks"]) * sackgewicht_kg(
                            r.get("origin_country"))
                    except (ValueError, TypeError):
                        volume_kg = None

                # F-13: Country normalization
                origin = normalize_country(r.get("origin_country", "") or "")

                # Producer normalization (accent + OCR correction)
                producer = _normalize_producer(r.get("producer"))

                # region + cooperative separat aus Raw lesen
                raw_region = r.get("region") or ""
                raw_coop = r.get("cooperative") or ""
                # Fallback: region_cooperative splitten falls neue Spalten leer
                if not raw_region and r.get("region_cooperative"):
                    raw_region, raw_coop = split_region_cooperative(
                        r.get("region_cooperative")
                    )
                    raw_region = raw_region or ""
                    raw_coop = raw_coop or ""

                # coffee_name enrichment
                raw_coffee = r.get("coffee_name") or ""
                if raw_coffee.strip().lower() in ("none", ""):
                    raw_coffee = ""
                if raw_region.strip().lower() in ("none", ""):
                    raw_region = ""

                if raw_coffee:
                    coffee_name = _enrich_coffee_name(
                        raw_coffee, origin, raw_region, r["id"]
                    )
                elif origin and raw_region:
                    coffee_name = f"{origin} - {raw_region}"
                elif origin:
                    coffee_name = origin
                else:
                    coffee_name = f"Lot {r['id']}"

                # Ursprungsvarietaet automatisch ableiten
                species = derive_species(r.get("variety"))

                # AENDERUNG [19.09.2026]: BH-21 — Preis vor der Pruefung nach
                # USD umrechnen (EZB-Jahreskurs des Berichtsjahres). Die
                # Preisgrenzen in validate_lot gelten fuer USD/kg; ein EUR-Preis
                # wurde bisher ungeprueft als USD uebernommen.
                preis_usd, waehrungs_flag = in_usd(
                    r.get("price_fob"), r.get("price_currency"), r.get("report_year"))
                # Waehrung des Preises in clean: USD nach erfolgreicher
                # Umrechnung, sonst die Originalwaehrung (dann steht ein
                # price_currency_unconverted-Flag daneben).
                preis_waehrung = (
                    r.get("price_currency")
                    if waehrungs_flag and waehrungs_flag.startswith("price_currency_unconverted")
                    else ("USD" if r.get("price_currency") else None)
                )

                try:
                    # AENDERUNG 05.05.2026: Plausibilitaetspruefung vor INSERT
                    val_corrections, val_flags = validate_lot(
                        origin_country=origin,
                        altitude_masl=r.get("altitude_masl"),
                        volume_kg=volume_kg,
                        price_fob=preis_usd,
                        variety=r.get("variety"),
                        processing_method=r.get("processing_method"),
                        report_year=r.get("report_year"),
                        # AENDERUNG [25.08.2026]: F-19 — Region mitgeben, damit
                        # ein Widerspruch zum Herkunftsland sichtbar wird.
                        region=raw_region or None,
                    )
                    origin = val_corrections.get("origin_country", origin)
                    altitude_clean = val_corrections.get("altitude_masl", r.get("altitude_masl"))
                    volume_clean = val_corrections.get("volume_kg", volume_kg)
                    price_clean = val_corrections.get("price_fob", preis_usd)
                    variety_clean = val_corrections.get("variety", r.get("variety"))
                    processing_clean = val_corrections.get("processing_method", r.get("processing_method"))
                    year_clean = val_corrections.get("report_year", r.get("report_year"))
                    if waehrungs_flag:
                        val_flags = [*(val_flags or []), waehrungs_flag]
                    flags_json = _json.dumps(val_flags) if val_flags else None

                    # region + cooperative als separate Spalten
                    # Backward compat: region_cooperative weiterhin befuellen
                    rc_compat = (
                        f"{raw_region}, {raw_coop}"
                        if raw_region and raw_coop
                        else (raw_region or raw_coop or None)
                    )
                    # AENDERUNG [26.08.2026]: clean nimmt nur auswertbare
                    # Lots auf; alles andere bleibt im raw-Archiv und wartet
                    # auf das Gap-Filling. Begruendung in extract_helpers.
                    fehlt = fehlende_pflichtfelder(origin, price_clean, year_clean)
                    if fehlt:
                        skipped += 1
                        grund = "unvollstaendig:" + "+".join(fehlt)
                        skipped_reasons[grund] = skipped_reasons.get(grund, 0) + 1
                        continue

                    cur = conn.execute(
                        """INSERT OR IGNORE INTO roaster_lot_clean
                           (raw_id, roaster_name, origin_country,
                            region_cooperative, region, cooperative,
                            volume_kg, price_fob, source_url, ico_number, variety,
                            processing_method, producer, coffee_name, report_year,
                            project_name, exporter_name, certification_id, species,
                            cultivation_system, organic_status, altitude_masl,
                            validation_flags, lot_number, price_currency)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            r["id"],
                            r["roaster_name"],
                            origin,
                            rc_compat,
                            raw_region or None,
                            raw_coop or None,
                            volume_clean,
                            price_clean,
                            r.get("source_url"),
                            r.get("ico_number"),
                            variety_clean,
                            processing_clean,
                            producer,
                            coffee_name,
                            year_clean,
                            r.get("project_name"),
                            r.get("exporter_name"),
                            r.get("certification_id"),
                            species,
                            r.get("cultivation_system"),
                            r.get("organic_status"),
                            altitude_clean,
                            flags_json,
                            # AENDERUNG [25.08.2026]: F-10 — lot_number durchreichen
                            r.get("lot_number"),
                            preis_waehrung,
                        ),
                    )
                    # AENDERUNG [25.08.2026]: F-26 des Fix-Plans — nur echte
                    # Einfuegungen zaehlen. Root Cause: INSERT OR IGNORE
                    # verwarf Zeilen wegen der UNIQUE-Constraint auf raw_id,
                    # der Zaehler stieg trotzdem. Die Oberflaeche meldete
                    # "50 Lots extrahiert", obwohl nur 30 Zeilen entstanden —
                    # ein stiller Datenverlust war so nicht vom Normalbetrieb
                    # zu unterscheiden.
                    if cur.rowcount:
                        extracted += 1
                    else:
                        skipped += 1
                        skipped_reasons["duplicate_raw_id"] = (
                            skipped_reasons.get("duplicate_raw_id", 0) + 1
                        )
                except Exception as e:
                    log_error(
                        "F-05",
                        "db_insert_error",
                        f"Failed to insert lot {r['id']}: {e}",
                        r.get("source_url"),
                        conn=conn,
                    )
                    skipped += 1

            # AENDERUNG [25.08.2026]: F-25a — Dedup-Fehler darf die bereits
            # erfolgreiche Extraktion nicht zurueckrollen.
            try:
                dedup_deleted = _semantic_dedup_clean(conn)
            except Exception as e:
                dedup_deleted = 0
                logger.exception("Semantische Dedup fehlgeschlagen")
                log_error("F-05", "dedup_error", str(e), conn=conn)

        skip_detail = (
            ", ".join(f"{k}={v}" for k, v in skipped_reasons.items())
            if skipped_reasons
            else "none"
        )
        log_audit(
            "extract_roasters",
            f"Extracted {extracted}, skipped {skipped} ({skip_detail}), dedup removed {dedup_deleted}",
        )
        return {
            "message": f"{extracted} Roaster-Lots extrahiert und normalisiert.",
            "extracted": extracted,
            "skipped": skipped,
            "skipped_reasons": skipped_reasons,
            "dedup_removed": dedup_deleted,
        }

    except Exception as e:
        # AENDERUNG [25.08.2026]: F-39 — generalisierte Meldung
        return JSONResponse(
            status_code=500,
            content={"error": melde_fehler(
                "F-05", "Extraktion fehlgeschlagen.", e)},
        )


# ══════════════════════════════════════════════════════════════════════════════
# F-08: Importer Spot List Parsing
# ══════════════════════════════════════════════════════════════════════════════


@router.post("/api/parse/spotlist")
def parse_spotlists():
    """F-08: Parse raw importer spot list data."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM importer_lot_raw WHERE parsed = 0"
        ).fetchall()
        if not rows:
            return {"message": "Keine unverarbeiteten Spot-Lists.", "parsed": 0}

        parsed = 0
        for row in rows:
            r = dict_from_row(row)

            volume_sacks = r.get("volume_sacks")
            if volume_sacks is not None:
                try:
                    float(volume_sacks)
                except (ValueError, TypeError):
                    log_error(
                        "F-08",
                        "validation",
                        f"Ungültiges Zahlenformat für stock: {volume_sacks}",
                        conn=conn,
                    )
                    conn.execute(
                        "UPDATE importer_lot_raw SET volume_sacks = NULL WHERE id = ?",
                        (r["id"],),
                    )

            if r.get("coffee_name") and not r.get("ico_number"):
                detected = detect_ico_numbers(r["coffee_name"])
                if detected:
                    conn.execute(
                        "UPDATE importer_lot_raw SET ico_number = ? WHERE id = ?",
                        (detected[0], r["id"]),
                    )

            conn.execute(
                "UPDATE importer_lot_raw SET parsed = 1 WHERE id = ?", (r["id"],)
            )
            parsed += 1

    log_audit("parse_spotlists", f"Parsed {parsed} spot list entries")
    return {"message": f"{parsed} Spot-List-Eintraege geparst.", "parsed": parsed}


# ══════════════════════════════════════════════════════════════════════════════
# F-09: Importer Data Extraction
# ══════════════════════════════════════════════════════════════════════════════


@router.post("/api/extract/importers")
def extract_importer_data():
    """F-09: Process importer_lot_raw -> importer_lot_clean."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM importer_lot_raw WHERE parsed = 1 AND id NOT IN (SELECT raw_id FROM importer_lot_clean WHERE raw_id IS NOT NULL)"
            # AENDERUNG [19.09.2026]: BH-14 — keine Lots abgelehnter Domains
            f" AND {NICHT_ABGELEHNT_IMPORTEUR}"
        ).fetchall()

        if not rows:
            return {"message": "Keine neuen Importer-Daten.", "extracted": 0}

        extracted = 0
        skipped_reasons: dict[str, int] = {}
        for row in rows:
            r = dict_from_row(row)

            volume_kg = r.get("volume_kg")
            volume_sacks = r.get("volume_sacks")
            if not volume_kg and volume_sacks:
                try:
                    # AENDERUNG [19.09.2026]: BH-48 — Sackgewicht je Land
                    volume_kg = float(volume_sacks) * sackgewicht_kg(r.get("origin"))
                    log_audit(
                        "unit_normalization",
                        f"Converted {volume_sacks} sacks to {volume_kg} kg (importer raw_id={r['id']})",
                        conn=conn,
                    )
                except (TypeError, ValueError):
                    volume_kg = None
                    log_audit(
                        "unit_normalization",
                        f"Invalid volume_sacks value {volume_sacks!r}; skipped kg conversion (importer raw_id={r['id']})",
                        conn=conn,
                    )

            origin = normalize_country(r.get("origin", ""))

            # region + cooperative separat
            imp_region = r.get("region") or ""
            imp_coop = r.get("cooperative") or ""
            if not imp_region and r.get("region_cooperative"):
                imp_region, imp_coop = split_region_cooperative(
                    r.get("region_cooperative")
                )
                imp_region = imp_region or ""
                imp_coop = imp_coop or ""
            imp_rc_compat = (
                f"{imp_region}, {imp_coop}"
                if imp_region and imp_coop
                else (imp_region or imp_coop or None)
            )

            cur = conn.execute(
                """INSERT OR IGNORE INTO importer_lot_clean
                   (raw_id, importer_name, coffee_name, lot_number, origin,
                    region_cooperative, region, cooperative,
                    warehouse_location, volume_kg, ico_number,
                    project_name, certification_id, organic_status, altitude_masl,
                    source_url)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    r["id"],
                    r["importer_name"],
                    r.get("coffee_name"),
                    r.get("lot_number"),
                    origin,
                    imp_rc_compat,
                    imp_region or None,
                    imp_coop or None,
                    r.get("warehouse_location"),
                    volume_kg,
                    r.get("ico_number"),
                    r.get("project_name"),
                    r.get("certification_id"),
                    r.get("organic_status"),
                    r.get("altitude_masl"),
                    r.get("source_url"),
                ),
            )
            # AENDERUNG [25.08.2026]: F-26 — auch hier nur echte Einfuegungen
            # zaehlen; skipped_reasons fehlte in diesem Endpoint komplett.
            if cur.rowcount:
                extracted += 1
            else:
                skipped_reasons["duplicate_raw_id"] = (
                    skipped_reasons.get("duplicate_raw_id", 0) + 1
                )

    skip_detail = (
        ", ".join(f"{k}={v}" for k, v in skipped_reasons.items())
        if skipped_reasons
        else "none"
    )
    log_audit(
        "extract_importers",
        f"Extracted {extracted} importer lots, skipped ({skip_detail})",
    )
    return {
        "message": f"{extracted} Importer-Lots extrahiert.",
        "extracted": extracted,
        "skipped_reasons": skipped_reasons,
    }
