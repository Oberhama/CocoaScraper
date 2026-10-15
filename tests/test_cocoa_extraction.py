"""
Author: rahn
Datum: 09.10.2026
Version: 1.0
Beschreibung: Tests fuer Cocoa-Extraktion, Persistenz und Clean-Uebernahme.
"""
# AENDERUNG [09.10.2026]: Deckt Cocoa-Felder und erhaltene
# Matching-/Berichtsmetadaten end-to-end ab.

import asyncio
import json

import pytest
from pydantic import ValidationError

from database import get_db
from llm_cocoa_models import CocoaLot, cocoa_lot_model_to_dict
from lot_persistence import save_lots
from routes_data import list_cocoa_lots_clean
from routes_extract import extract_roaster_data


def _cocoa_lot(**values):
    defaults = {
        "company": "Swiss Chocolate",
        "product_type": "dried cocoa beans",
        "product_source_type": "cooperative",
        "individual_transaction_reported": True,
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
    assert record["individual_transaction_reported"] is True
    assert record["bean_source_country"] == "Ivory Coast"
    assert record["label_Fairtrade"] is True
    assert record["label_EU_Organic"] is False
    assert record["project_name"] == "Cocoa Project"
    assert record["lot_number"] == "LOT-24"
    assert record["exporter_name"] == "Example Exporter"
    assert record["report_year"] == 2015
    assert record["source_of_information_type"] == "company report"
    assert record["source_of_information"] == "https://example.ch/reports/2015.pdf"


def test_cocoa_group_share_is_bounded_and_uses_one_origin_field():
    with pytest.raises(ValidationError):
        CocoaLot.model_validate(_cocoa_lot(reported_share_pct=100.1))
    with pytest.raises(ValidationError):
        CocoaLot.model_validate(_cocoa_lot(
            bean_source_countries=["Bolivia"],
            reported_share_pct=80,
        ))
    with pytest.raises(ValidationError):
        CocoaLot.model_validate({"company": "Swiss Chocolate"})
    with pytest.raises(ValidationError):
        CocoaLot.model_validate({
            "company": "Swiss Chocolate",
            "individual_transaction_reported": False,
        })
    with pytest.raises(ValidationError):
        CocoaLot.model_validate({
            "company": "Swiss Chocolate",
            "product_source_type": "other",
            "reported_share_pct": 84.2,
            "reported_product_scope": "cocoa",
        })


def test_pdf_text_extraction_drops_global_kpis_without_source(monkeypatch):
    import vision_text_extraction

    response_json = {
        "lots": [
            {
                "product_source_type": "other",
                "reported_share_pct": 84.2,
                "reported_product_scope": "cocoa",
            },
            {
                "product_source_type": "cooperative",
                "bean_source_countries": ["Ecuador", "Peru"],
                "reported_share_pct": 80,
                "reported_product_scope": "cocoa and butter",
            },
        ]
    }

    async def fake_completion(**_kwargs):
        class Message:
            content = json.dumps(response_json)

        class Choice:
            message = Message()
            finish_reason = "stop"

        class Response:
            choices = [Choice()]

        return Response()

    monkeypatch.setattr(vision_text_extraction.litellm, "acompletion", fake_completion)
    monkeypatch.setattr(
        vision_text_extraction, "litellm_argumente", lambda _model: {"model": "test"}
    )
    monkeypatch.setattr(vision_text_extraction, "_get_active_model", lambda: "test")

    lots = asyncio.run(vision_text_extraction.extract_lots_from_text(
        "report text", "https://example.ch/report.pdf", "Swiss Chocolate"
    ))

    assert len(lots) == 1
    assert json.loads(lots[0]["bean_source_countries"]) == ["Ecuador", "Peru"]
    assert lots[0]["reported_share_pct"] == 80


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
            "product_price_currency, label_EU_Organic, report_year, "
            "individual_transaction_reported "
            "FROM roaster_lot_clean"
        ).fetchone()
    assert tuple(clean) == (
        "dried cocoa beans", "Ivory Coast", "Example Farm", "CHF", 0, 2015, 1,
    )


def test_aggregated_cocoa_country_group_fields_round_trip():
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute("DELETE FROM roaster_lot_raw")

    url = "https://example.ch/reports/2023.pdf"
    sourcing_groups = [
        {
            "supplier_type": "cooperative",
            "countries": ["Ecuador", "Peru", "Dominican Republic", "Bolivia"],
            "share": 80,
            "scope": "cocoa and butter",
            "fairtrade": True,
            "organic": True,
        },
        {
            "supplier_type": "trader",
            "countries": ["Ivory Coast", "Ghana"],
            "share": 20,
            "scope": "conventional cocoa",
            "fairtrade": None,
            "organic": None,
        },
    ]
    records = []
    for group in sourcing_groups:
        lot = CocoaLot.model_validate(_cocoa_lot(
            individual_transaction_reported=False,
            product_type=None,
            product_source_type=group["supplier_type"],
            product_price_fob=None,
            product_price_currency=None,
            product_volume_kg=None,
            product_source_country=None,
            product_source_region=None,
            quantity=None,
            bean_source_country=None,
            bean_source_countries=group["countries"],
            bean_source_world_region=None,
            bean_source_region=None,
            bean_source_village=None,
            bean_source_farm=None,
            cocoa_variety=None,
            bean_sort=None,
            reported_share_pct=group["share"],
            reported_product_scope=group["scope"],
            label_Fairtrade=group["fairtrade"],
            label_Organic=group["organic"],
            label_EU_Organic=None,
            project_name=None,
            lot_number=None,
            exporter_name=None,
            report_year=2023,
        ))
        records.append(cocoa_lot_model_to_dict(lot, url, "Swiss Chocolate"))
    assert [json.loads(record["bean_source_countries"]) for record in records] == [
        ["Ecuador", "Peru", "Dominican Republic", "Bolivia"],
        ["Ivory Coast", "Ghana"],
    ]
    assert save_lots(records, "Swiss Chocolate")["gespeichert"] == 2
    assert extract_roaster_data()["extracted"] == 2

    with get_db() as conn:
        raw = conn.execute(
            "SELECT bean_source_country, bean_source_countries, "
            "reported_share_pct, reported_product_scope, label_Fairtrade, "
            "label_Organic FROM roaster_lot_raw ORDER BY reported_share_pct DESC"
        ).fetchall()
        clean = conn.execute(
            "SELECT bean_source_country, bean_source_countries, "
            "reported_share_pct, reported_product_scope, label_Fairtrade, "
            "label_Organic FROM roaster_lot_clean ORDER BY reported_share_pct DESC"
        ).fetchall()
    expected = [
        (
            None, '["Ecuador", "Peru", "Dominican Republic", "Bolivia"]',
            80.0, "cocoa and butter", 1, 1,
        ),
        (
            None, '["Ivory Coast", "Ghana"]', 20.0,
            "conventional cocoa", None, None,
        ),
    ]
    assert [tuple(row) for row in raw] == expected
    assert [tuple(row) for row in clean] == expected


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


def test_cocoa_clean_endpoint_returns_only_cocoa_entries():
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute(
            "INSERT INTO roaster_lot_clean (roaster_name, coffee_name) "
            "VALUES ('Coffee producer', 'Coffee lot')"
        )
        conn.execute(
            "INSERT INTO roaster_lot_clean "
            "(roaster_name, company, bean_source_countries, "
            "individual_transaction_reported) "
            "VALUES ('Swiss Chocolate', 'Swiss Chocolate', '[\"Ivory Coast\"]', NULL)"
        )

    result = list_cocoa_lots_clean(limit=1, offset=0)
    assert result["total"] == 1
    assert len(result["rows"]) == 1
    assert result["rows"][0]["bean_source_countries"] == '["Ivory Coast"]'
    assert result["rows"][0]["individual_transaction_reported"] is None
