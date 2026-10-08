"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-09 und BH-19 — Fehlerbloecke im Ergebnis von
              crawl4ai werden einzeln behandelt und loesen den Modellwechsel aus.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-09 und BH-19 des Fix-Plans vom
# 19.09.2026.
# crawl4ai verarbeitet eine Seite in Chunks und legt einen gescheiterten
# LLM-Aufruf als {"error": true, "tags": ["error"], "content": "..."} in die
# Ergebnisliste — mit success=True.
# BH-09 Root Cause: Geprueft wurde nur parsed[0]. War Chunk 0 ein Fehler,
#   galt die GANZE Seite als gescheitert, auch wenn die Chunks 1..n Lots
#   lieferten. War ein spaeterer Chunk ein Fehler, verschwand er still.
# BH-19 Root Cause: Die Fehlererkennung las nur error_message bzw. den
#   Ausnahmetext. Stand "model is unavailable" oder "429" nur im Fehlerblock,
#   wurde nicht gewechselt, und jede Seite scheiterte erneut. Beleg im
#   error_log: 12x "is unavailable", 1x 410, 3x "route not allowed" — ohne
#   einen einzigen Wechsel.

import asyncio
import json

import pytest

from llm_crawl_errors import (
    _is_rate_limit_error,
    _ist_modell_unbrauchbar,
    _modellwechsel_noetig,
    ist_fehlerblock,
    nur_fehlerbloecke,
)


class _Ergebnis:
    def __init__(self, extracted_content=None, error_message=None, success=True):
        self.success = success
        self.extracted_content = extracted_content
        self.error_message = error_message
        self.links = {}
        self.html = ""


def _block(text: str) -> dict:
    return {"error": True, "tags": ["error"], "content": text}


_LOTLISTE = {"lots": [{"coffee_name": "Huila", "origin_country": "Colombia",
                       "price_fob": 7.4}],
             "page_type": "transparency_report", "has_lot_data": True}


class TestFehlerblockErkennung:
    def test_block_und_nutzdaten(self):
        assert ist_fehlerblock(_block("boom")) is True
        assert ist_fehlerblock({"coffee_name": "X", "error": False}) is False

    def test_nur_fehlerbloecke(self):
        assert nur_fehlerbloecke(json.dumps([_block("a"), _block("b")])) is True
        assert nur_fehlerbloecke(json.dumps([_block("a"), _LOTLISTE])) is False
        assert nur_fehlerbloecke(json.dumps([_LOTLISTE])) is False
        assert nur_fehlerbloecke("kein json") is False


class TestModellwechselAusFehlerblock:
    @pytest.mark.parametrize("text", [
        "litellm.NotFoundError: This model is unavailable for free",
        "litellm.BadRequestError: model has reached end of life (410)",
        "Error code: 403 - route not allowed for this token",
    ])
    def test_unbrauchbares_modell_im_block(self, text):
        ergebnis = _Ergebnis(json.dumps([_block(text)]))
        assert _ist_modell_unbrauchbar(ergebnis) is True
        assert _modellwechsel_noetig(ergebnis) is True

    def test_rate_limit_code_im_block(self):
        ergebnis = _Ergebnis(json.dumps([_block('litellm.RateLimitError: {"code":429}')]))
        assert _is_rate_limit_error(ergebnis) is True

    def test_429_in_nutzdaten_bleibt_ein_datenwert(self):
        """F-13 darf nicht aufweichen: 429 in einem Lot ist kein Fehler."""
        ergebnis = _Ergebnis(json.dumps([{"coffee_name": "Geisha", "volume_kg": 429}]))
        assert _is_rate_limit_error(ergebnis) is False
        assert _modellwechsel_noetig(ergebnis) is False


def _parse(inhalt) -> list[dict]:
    from llm_crawl_parsing import _parse_crawl_result
    from llm_validation import CoffeeLot, CoffeeLotList, lot_model_to_dict

    lots, _, _ = asyncio.run(_parse_crawl_result(
        _Ergebnis(json.dumps(inhalt)), "https://example.com/bericht", "Testroester",
        CoffeeLot, CoffeeLotList, lot_model_to_dict, 0,
    ))
    return lots


class TestTeilausfallBeimParsen:
    def test_fehler_in_chunk_0_verwirft_die_seite_nicht(self, monkeypatch):
        monkeypatch.setattr("llm_crawl_parsing.VISION_ENABLED", False)
        assert len(_parse([_block("429 upstream"), _LOTLISTE])) == 1

    def test_fehler_in_spaeterem_chunk_wird_gemeldet(self, monkeypatch):
        gemeldet = []
        monkeypatch.setattr("llm_crawl_parsing.VISION_ENABLED", False)
        monkeypatch.setattr("llm_crawl_parsing.log_error",
                            lambda modul, typ, text, url=None: gemeldet.append(typ))
        assert len(_parse([_LOTLISTE, _block("boom")])) == 1
        assert "llm_teilausfall" in gemeldet

    def test_nur_fehlerbloecke_bleiben_ein_seitenfehler(self, monkeypatch):
        monkeypatch.setattr("llm_crawl_parsing.VISION_ENABLED", False)
        assert _parse([_block("a"), _block("b")]) == []
