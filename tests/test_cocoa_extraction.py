"""
Author: rahn
Datum: 09.10.2026
Version: 1.0
Beschreibung: Tests fuer Cocoa-Extraktion, Persistenz und Clean-Uebernahme.
"""
# AENDERUNG [09.10.2026]: Deckt Cocoa-Felder und erhaltene
# Matching-/Berichtsmetadaten end-to-end ab.

from database import get_db
from llm_cocoa_models import CocoaLot, cocoa_lot_model_to_dict
from lot_persistence import save_lots
from routes_extract import extract_roaster_data


def _cocoa_lot(**values):
    defaults = {
        "company": "Swiss Chocolate",
        "product_type": "dried cocoa beans",
        "product_source_type": "cooperative",
        "product_price_fob": 12.5,
        "product_price_currency": "CHF",
        "product_volume_kg": 2500,
        "product_source_country": "Côte d'Ivoire",
        "product_source_region": "Sassandra",
        "quantity": 2400,
        "bean_source_world_region": "Africa",
        "bean_source_country": "Côte d'Ivoire",
        "bean_source_region": "Sassandra",
        "bean_source_village": "Example Village",
        "bean_source_farm": "Example Farm",
        "bean_sort": "Grade 1",
        "label_Fairtrade": True,
        "label_EU_Organic": False,
        "source_of_information_type": "company report",
        "project_name": "Cocoa Project",
        "lot_number": "LOT-24",
        "exporter_name": "Example Exporter",
        "report_year": 2015,
    }
    defaults.update(values)
    return defaults


def test_cocoa_schema_and_converter_preserve_report_fields():
    lot = CocoaLot.model_validate(_cocoa_lot())
    record = cocoa_lot_model_to_dict(
        lot, "https://example.ch/reports/2015.pdf", "Swiss Chocolate"
    )

    assert record["company"] == "Swiss Chocolate"
    assert record["bean_source_country"] == "Ivory Coast"
    assert record["label_Fairtrade"] is True
    assert record["label_EU_Organic"] is False
    assert record["project_name"] == "Cocoa Project"
    assert record["lot_number"] == "LOT-24"
    assert record["exporter_name"] == "Example Exporter"
    assert record["report_year"] == 2015
    assert record["source_of_information_type"] == "company report"
    assert record["source_of_information"] == "https://example.ch/reports/2015.pdf"


def test_cocoa_fields_are_saved_and_copied_to_clean():
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute("DELETE FROM roaster_lot_raw")

    record = cocoa_lot_model_to_dict(
        CocoaLot.model_validate(_cocoa_lot()),
        "https://example.ch/reports/2015.pdf",
        "Swiss Chocolate",
    )
    result = save_lots([record], "Swiss Chocolate")
    assert result["gespeichert"] == 1

    with get_db() as conn:
        raw = conn.execute(
            "SELECT product_type, product_price_fob, label_Fairtrade, "
            "project_name, lot_number, exporter_name, report_year "
            "FROM roaster_lot_raw"
        ).fetchone()
    assert tuple(raw) == (
        "dried cocoa beans", 12.5, 1, "Cocoa Project", "LOT-24",
        "Example Exporter", 2015,
    )

    cleaned = extract_roaster_data()
    assert cleaned["extracted"] == 1
    with get_db() as conn:
        clean = conn.execute(
            "SELECT product_type, product_source_country, bean_source_farm, "
            "product_price_currency, label_EU_Organic, report_year "
            "FROM roaster_lot_clean"
        ).fetchone()
    assert tuple(clean) == (
        "dried cocoa beans", "Ivory Coast", "Example Farm", "CHF", 0, 2015,
    )


def test_cocoa_clean_dedup_uses_cocoa_source_fields():
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute("DELETE FROM roaster_lot_raw")

    url = "https://example.ch/reports/2015.pdf"
    records = [
        cocoa_lot_model_to_dict(
            CocoaLot.model_validate(_cocoa_lot(bean_source_farm=farm)),
            url,
            "Swiss Chocolate",
        )
        for farm in ("Farm A", "Farm B")
    ]
    assert save_lots(records, "Swiss Chocolate")["gespeichert"] == 2
    assert extract_roaster_data()["extracted"] == 2

    with get_db() as conn:
        rows = conn.execute(
            "SELECT bean_source_farm FROM roaster_lot_clean ORDER BY bean_source_farm"
        ).fetchall()
    assert [row[0] for row in rows] == ["Farm A", "Farm B"]
