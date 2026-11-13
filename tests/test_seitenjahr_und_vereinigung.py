"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-17 und BH-18 — das Berichtsjahr der Antworthuelle
              geht nicht verloren, und zwei Extraktionswege werden vereinigt
              statt dass der groessere den kleineren verdraengt.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-17/BH-18 des Fix-Plans vom 19.09.2026.
# BH-18 Root Cause: Direktextraktion, PDF-Text- und Bildpfad lasen nur die
#   Lots aus {"report_year": 2023, "lots": [...]}. Das Jahr der Huelle ging
#   verloren; ohne Jahr in der URL scheiterte das Lot am Aufnahmekriterium
#   von clean (177 raw-Lots ohne Jahr). Nur _parse_crawl_result reichte es
#   weiter.
# BH-17 Root Cause: "Das bessere Ergebnis gewinnt" verglich nur die ANZAHL.
#   Text-Strategie + Bild (5 Lots) gegen Direktextraktion (60 Lots) lesen
#   aber verschiedene Quellen derselben Seite — die 5 Bild-Lots gingen
#   verloren. Dasselbe bei den PDF-Stufen (Text gegen Bild).

import asyncio
import inspect
import json

import pytest

from llm_validation import seitenjahr_aus_huelle


@pytest.mark.parametrize("huelle, erwartet", [
    ({"report_year": 2023, "lots": []}, 2023),
    ({"report_year": "2023/24", "lots": []}, 2023),
    ({"lots": []}, None),
    ([{"coffee_name": "X"}], None),
    (None, None),
])
def test_seitenjahr_aus_huelle(huelle, erwartet):
    assert seitenjahr_aus_huelle(huelle) == erwartet


def _llm_antwortet(monkeypatch, modul, inhalt: dict):
    async def fake(**kwargs):
        class Msg:
            content = json.dumps(inhalt)

        class Wahl:
            message = Msg()
            finish_reason = "stop"

        class Antwort:
            choices = [Wahl()]
        return Antwort()

    monkeypatch.setattr(modul.litellm, "acompletion", fake)
    monkeypatch.setattr(modul, "litellm_argumente", lambda m: {"model": "x"})


_HUELLE = {"report_year": 2023, "lots": [
    # AENDERUNG [15.10.2026]: PDF-/Vision-Standard ist CocoaLot; der
    # CoffeeLot-Zusatz bleibt fuer den separaten Gap-Fill-Test erhalten.
    {
        "coffee_name": "Huila", "origin_country": "Colombia", "price_fob": 7.4,
        "product_source_types": ["cooperative"], "bean_source_countries": ["Colombia"],
    },
]}
_URL_OHNE_JAHR = "https://roester.de/transparenz"


def test_direktextraktion_uebernimmt_das_seitenjahr(monkeypatch):
    import llm_direktextraktion
    from llm_validation import CoffeeLot, lot_model_to_dict

    _llm_antwortet(monkeypatch, llm_direktextraktion, _HUELLE)
    monkeypatch.setattr(llm_direktextraktion, "_get_active_model", lambda: "x")
    lots = asyncio.run(llm_direktextraktion.extrahiere_direkt(
        "text " * 1000, _URL_OHNE_JAHR, "Roester", lot_model_to_dict, CoffeeLot))
    assert [lot.get("report_year") for lot in lots] == [2023]


def test_pdf_textpfad_uebernimmt_das_seitenjahr(monkeypatch):
    import llm_vision
    import vision_text_extraction

    _llm_antwortet(monkeypatch, vision_text_extraction, _HUELLE)
    monkeypatch.setattr(vision_text_extraction, "_get_active_model", lambda: "x")
    lots = asyncio.run(llm_vision._extract_lots_from_text(
        "Tabelle ...", _URL_OHNE_JAHR, "Roester"))
    assert [lot.get("report_year") for lot in lots] == [2023]


def test_pdf_textpfad_gapfill_bewaht_kaffee_schema(monkeypatch):
    import llm_vision
    import vision_text_extraction

    _llm_antwortet(monkeypatch, vision_text_extraction, _HUELLE)
    monkeypatch.setattr(vision_text_extraction, "_get_active_model", lambda: "x")
    lots = asyncio.run(llm_vision._extract_lots_from_text(
        "Tabelle ...", _URL_OHNE_JAHR, "Roester", use_cocoa=False))
    assert lots[0]["coffee_name"] == "Huila"
    assert lots[0]["origin_country"] == "Colombia"


def test_bildpfad_uebernimmt_das_seitenjahr(monkeypatch):
    import vision_llm_call

    _llm_antwortet(monkeypatch, vision_llm_call, _HUELLE)
    monkeypatch.setattr(vision_llm_call, "_get_vision_model", lambda: "x")
    lots = asyncio.run(vision_llm_call._call_vision_llm(["data:image/png;base64,AA=="],
                                                        _URL_OHNE_JAHR))
    assert [lot.report_year for lot in lots] == [2023]


def test_eigenes_lotjahr_hat_vorrang(monkeypatch):
    import vision_llm_call

    huelle = {"report_year": 2023, "lots": [{
        "coffee_name": "Huila", "report_year": 2021,
        "product_source_types": ["cooperative"], "bean_source_countries": ["Colombia"],
    }]}
    _llm_antwortet(monkeypatch, vision_llm_call, huelle)
    monkeypatch.setattr(vision_llm_call, "_get_vision_model", lambda: "x")
    lots = asyncio.run(vision_llm_call._call_vision_llm(["data:image/png;base64,AA=="],
                                                        _URL_OHNE_JAHR))
    assert [lot.report_year for lot in lots] == [2021]


def test_direktweg_und_strategie_werden_vereinigt():
    import llm_crawl

    quelle = inspect.getsource(llm_crawl._crawl_single_page)
    assert "if len(direkte) > len(lots)" not in quelle
    assert "vereinige_lots(" in quelle


def test_pdf_stufen_werden_vereinigt():
    import llm_vision

    quelle = inspect.getsource(llm_vision._extract_lots_from_pdf_vision)
    assert "vereinige_lots(" in quelle


def test_vereinige_lots_behaelt_beide_quellen():
    from lot_persistence import vereinige_lots

    text = [{"coffee_name": "Huila", "origin_country": "Colombia", "price_fob": 7.4}]
    bild = [{"coffee_name": "HUILA", "origin_country": "Colombia", "price_fob": 7.4},
            {"coffee_name": "Sidamo", "origin_country": "Ethiopia", "price_fob": 6.1}]
    namen = [lot["coffee_name"] for lot in vereinige_lots(text, bild)]
    assert namen == ["Huila", "Sidamo"]
