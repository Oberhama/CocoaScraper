"""
Author: rahn
Datum: 15.10.2026
Version: 1.0
Beschreibung: Dedup und Persistenz fuer Cocoa-Beschaffungsdatensaetze.
"""
# AENDERUNG [15.10.2026]: Cocoa-Persistenz aus lot_persistence.py ausgelagert,
# damit Kakao- und Kaffee-Regeln getrennt bleiben und die Dateigroesse passt.

import json
from collections.abc import Callable

from cocoa_lot_fields import COCOA_LOT_COLUMNS, COCOA_LOT_CONTENT_FIELDS
from helpers import _to_float, _url_path_is_pdf, normalize_country


def ist_cocoa_lot(lot: dict) -> bool:
    """Erkennt Kakao-Datensaetze anhand mindestens eines Inhaltsfelds."""
    return any(lot.get(feld) is not None for feld in COCOA_LOT_CONTENT_FIELDS)


def _cocoa_duplikat(conn, lot: dict, roaster_name: str) -> int | None:
    schluesselfelder = (
        "project_name",
        "lot_number",
        "report_year",
        "product_type",
        "product_source_type",
        "product_source_country",
        "product_source_region",
        "product_price_fob",
        "product_volume_kg",
        "cocoa_variety",
        "bean_source_country",
        "bean_source_countries",
        "bean_source_region",
        "bean_source_village",
        "bean_source_farm",
        "bean_sort",
        "reported_share_pct",
        "reported_product_scope",
        "label_Organic",
    )
    bedingungen = [
        "COALESCE(source_url, '') = COALESCE(?, '')",
        "COALESCE(roaster_name, '') = COALESCE(?, '')",
    ]
    bedingungen.extend(
        f"COALESCE({feld}, '') = COALESCE(?, '')" for feld in schluesselfelder
    )
    werte = [lot.get("source_url"), roaster_name]
    werte.extend(lot.get(feld) for feld in schluesselfelder)
    row = conn.execute(
        f"SELECT id FROM roaster_lot_raw WHERE {' AND '.join(bedingungen)} LIMIT 1",
        werte,
    ).fetchone()
    return row[0] if row else None


def speichere_cocoa_lot(
    conn,
    lot: dict,
    roaster_name: str,
    domain_id: int | None,
    ergaenze_vorhandenes_lot: Callable,
) -> bool:
    """Speichert Kakaoangaben ohne kaffeebezogene Qualitaetsregeln."""
    lot = dict(lot)
    country_group = lot.get("bean_source_countries")
    if country_group is not None:
        if isinstance(country_group, str):
            country_group = json.loads(country_group)
        if not isinstance(country_group, (list, tuple)) or any(
            not isinstance(country, str) for country in country_group
        ):
            raise ValueError("bean_source_countries must be a JSON array of country names")
        countries = list(dict.fromkeys(
            normalize_country(country.strip())
            for country in country_group
            if country.strip()
        ))
        lot["bean_source_countries"] = json.dumps(
            countries, ensure_ascii=False
        )
    vorhanden = _cocoa_duplikat(conn, lot, roaster_name)
    if vorhanden is not None:
        ergaenze_vorhandenes_lot(conn, vorhanden, lot)
        return False

    werte = {
        "roaster_name": roaster_name,
        "source_url": lot.get("source_url"),
        "source_type": lot.get("source_type", "llm"),
        "report_year": lot.get("report_year"),
        "project_name": lot.get("project_name"),
        "exporter_name": lot.get("exporter_name"),
        "certification_id": lot.get("certification_id"),
        "lot_number": lot.get("lot_number"),
        "processed": 1,
        **{feld: lot.get(feld) for feld in COCOA_LOT_COLUMNS},
    }
    werte["company"] = (
        lot.get("company") or roaster_name
    ).strip()
    werte["source_of_information"] = (
        lot.get("source_of_information") or lot.get("source_url")
    )
    if not werte["source_of_information_type"]:
        werte["source_of_information_type"] = (
            "company report"
            if _url_path_is_pdf(lot.get("source_url", ""))
            else "company website"
        )
    for feld, typ in (
        ("product_price_fob", "price"),
        ("product_volume_kg", "volume"),
        ("quantity", "volume"),
        ("reported_share_pct", "volume"),
    ):
        werte[feld] = _to_float(werte[feld], typ)

    spalten = tuple(werte)
    platzhalter = ", ".join("?" for _ in spalten)
    cursor = conn.execute(
        f"INSERT INTO roaster_lot_raw ({', '.join(spalten)}) "
        f"VALUES ({platzhalter})",
        tuple(werte[feld] for feld in spalten),
    )
    if domain_id is not None:
        conn.execute(
            "UPDATE roaster_lot_raw SET domain_id = ? WHERE id = ?",
            (domain_id, cursor.lastrowid),
        )
    return True
