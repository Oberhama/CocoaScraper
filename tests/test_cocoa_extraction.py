"""
Author: rahn
Datum: 02.11.2026
Version: 2.0
Beschreibung: Tests fuer das Cocoa-Herstellerprofil: Schema, Zusammenfassung,
              Persistenz (ein Profil je Hersteller) und Clean-Uebernahme.
"""
# AENDERUNG [09.10.2026]: Deckt Cocoa-Felder end-to-end ab.
# AENDERUNG [02.11.2026]: Test 2 — Umstellung von Lots auf ein Profil je
# Hersteller (Tonnen, Label-Paare, JSON-Listen).

import asyncio
import json

import pytest
from pydantic import ValidationError

from cocoa_profile_merge import fasse_profile_zusammen
from database import get_db
from llm_cocoa_models import CocoaProfile, cocoa_profile_to_dict
from lot_persistence import dedup_lots, save_lots
from routes_data import list_cocoa_profiles_clean
from routes_extract import extract_roaster_data

URL = "https://example.ch/nachhaltigkeit"


def _profil(**values):
    defaults = {
        "company": "Swiss Chocolate",
        "product_types": ["dried cocoa beans", "cocoa butter"],
        "product_source_types": ["cooperative"],
        "bean_source_countries": ["Côte d'Ivoire", "Ghana"],
        "cocoa_volume_t": 1200,
        "label_Fairtrade_cocoa_pct": 40,
        "label_Fairtrade_company": True,
        "label_EU_Organic_company": False,
        "report_year": 2023,
    }
    defaults.update(values)
    return defaults


def _leere_tabellen():
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute("DELETE FROM roaster_lot_raw")


def test_schema_und_konverter_legen_listen_und_label_paare_ab():
    profil = CocoaProfile.model_validate(_profil())
    daten = cocoa_profile_to_dict(
        profil, "https://example.ch/reports/2023.pdf", "Swiss Chocolate"
    )

    assert json.loads(daten["bean_source_countries"]) == ["Ivory Coast", "Ghana"]
    assert json.loads(daten["product_types"]) == ["dried cocoa beans", "cocoa butter"]
    assert daten["cocoa_volume_t"] == 1200
    assert daten["label_Fairtrade_cocoa_pct"] == 40
    assert daten["label_Fairtrade_company"] == 1
    assert daten["label_EU_Organic_company"] == 0
    assert daten["report_year"] == 2023
    assert json.loads(daten["source_of_information_type"]) == ["company report"]
    assert json.loads(daten["source_of_information"]) == [
        "https://example.ch/reports/2023.pdf"
    ]


def test_prozent_und_tonnen_sind_begrenzt_und_inhalt_ist_pflicht():
    with pytest.raises(ValidationError):
        CocoaProfile.model_validate(_profil(label_Fairtrade_cocoa_pct=100.1))
    with pytest.raises(ValidationError):
        CocoaProfile.model_validate(_profil(cocoa_volume_t=-1))
    with pytest.raises(ValidationError):
        CocoaProfile.model_validate({"company": "Swiss Chocolate"})
    with pytest.raises(ValidationError):
        CocoaProfile.model_validate({"reported_product_scope": "cocoa"})


def test_zusammenfassung_vereinigt_listen_und_waehlt_neuestes_jahr():
    alt = cocoa_profile_to_dict(CocoaProfile.model_validate(_profil(
        bean_source_countries=["Ghana", "Peru"], cocoa_volume_t=900,
        label_Fairtrade_cocoa_pct=30, report_year=2021,
    )), URL + "/alt", "Swiss Chocolate")
    neu = cocoa_profile_to_dict(CocoaProfile.model_validate(_profil(
        bean_source_countries=["ghana", "Ecuador"], cocoa_volume_t=1200,
        label_Fairtrade_company=False, report_year=2023,
    )), URL + "/neu", "Swiss Chocolate")

    ergebnis = fasse_profile_zusammen([alt, neu])

    assert len(ergebnis) == 1
    profil = ergebnis[0]
    assert json.loads(profil["bean_source_countries"]) == ["Ghana", "Peru", "Ecuador"]
    assert profil["cocoa_volume_t"] == 1200
    assert profil["label_Fairtrade_cocoa_pct"] == 40
    assert profil["label_Fairtrade_company"] == 1
    assert profil["report_year"] == 2023
    assert json.loads(profil["source_of_information"]) == [URL + "/alt", URL + "/neu"]
    assert fasse_profile_zusammen([]) == []


def test_dedup_lots_fasst_cocoa_teilprofile_zu_einem_profil_zusammen():
    seite_1 = cocoa_profile_to_dict(CocoaProfile.model_validate(
        {"bean_source_countries": ["Ghana"]}), URL + "/1", "Swiss Chocolate")
    seite_2 = cocoa_profile_to_dict(CocoaProfile.model_validate(
        {"bean_source_countries": ["Peru"], "chocolate_volume_t": 5000}),
        URL + "/2", "Swiss Chocolate")

    ergebnis = dedup_lots([seite_1, seite_2])

    assert len(ergebnis) == 1
    assert json.loads(ergebnis[0]["bean_source_countries"]) == ["Ghana", "Peru"]
    assert ergebnis[0]["chocolate_volume_t"] == 5000


def test_pdf_textextraktion_liefert_ein_profil(monkeypatch):
    import vision_text_extraction

    antwort = {"lots": [{
        "bean_source_countries": ["Ecuador", "Peru"],
        "label_Fairtrade_cocoa_pct": 80,
        "reported_product_scope": "cocoa and butter",
    }]}

    async def fake_completion(**_kwargs):
        class Message:
            content = json.dumps(antwort)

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
    assert lots[0]["label_Fairtrade_cocoa_pct"] == 80


def test_profil_wird_gespeichert_aktualisiert_und_nach_clean_uebernommen():
    _leere_tabellen()
    erstes = cocoa_profile_to_dict(
        CocoaProfile.model_validate(_profil()), URL, "Swiss Chocolate"
    )
    assert save_lots([erstes], "Swiss Chocolate")["gespeichert"] == 1

    with get_db() as conn:
        raw = conn.execute(
            "SELECT cocoa_volume_t, label_Fairtrade_cocoa_pct, "
            "label_Fairtrade_company, report_year FROM roaster_lot_raw"
        ).fetchone()
    assert tuple(raw) == (1200, 40, 1, 2023)
    assert extract_roaster_data()["extracted"] == 1

    # Zweiter Crawl: dieselbe Domain ergaenzt das Profil, keine neue Zeile.
    zweites = cocoa_profile_to_dict(CocoaProfile.model_validate({
        "bean_source_countries": ["Peru"], "chocolate_volume_t": 4000,
        "report_year": 2023,
    }), URL + "/2", "Swiss Chocolate")
    ergebnis = save_lots([zweites], "Swiss Chocolate")
    assert ergebnis["gespeichert"] == 0

    with get_db() as conn:
        for tabelle in ("roaster_lot_raw", "roaster_lot_clean"):
            zeilen = conn.execute(
                f"SELECT bean_source_countries, chocolate_volume_t, cocoa_volume_t "
                f"FROM {tabelle}"
            ).fetchall()
            assert len(zeilen) == 1
            assert json.loads(zeilen[0]["bean_source_countries"]) == [
                "Peru", "Ivory Coast", "Ghana",
            ]
            assert zeilen[0]["chocolate_volume_t"] == 4000
            assert zeilen[0]["cocoa_volume_t"] == 1200


def test_cocoa_clean_endpoint_liefert_nur_profile():
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute(
            "INSERT INTO roaster_lot_clean (roaster_name, coffee_name) "
            "VALUES ('Coffee producer', 'Coffee lot')"
        )
        conn.execute(
            "INSERT INTO roaster_lot_clean "
            "(roaster_name, company, bean_source_countries) "
            "VALUES ('Swiss Chocolate', 'Swiss Chocolate', '[\"Ivory Coast\"]')"
        )

    result = list_cocoa_profiles_clean(limit=1, offset=0)
    assert result["total"] == 1
    assert result["rows"][0]["bean_source_countries"] == '["Ivory Coast"]'
