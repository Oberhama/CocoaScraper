"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-07 — Vision-Lots im Importer-Crawl behalten das
              Herkunftsland.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-07 des Fix-Plans vom 19.09.2026.
# Root Cause: _parse_crawl_result haengt die Lots der Bilderkennung an die
# Text-Lots an. Die Bilderkennung liefert immer das Roaster-Format
# (origin_country), save_importer_lots liest aber "origin". Beleg in der DB:
# 1210 von 1210 Importer-Lots mit source_type='llm' hatten origin = NULL —
# 70 % aller Importer-Lots, fuer das Matching unbrauchbar.

import asyncio

import llm_vision
from llm_importer_models import (
    ImporterLot,
    ImporterLotList,
    _importer_lot_to_dict,
    _vision_lot_zu_importer_dict,
)


class _FakeResult:
    def __init__(self, extracted_content):
        self.success = True
        self.extracted_content = extracted_content
        self.error_message = None
        self.links = {}
        self.html = ""


_VISION_LOT = {
    "source_url": "https://royalny.com/spot",
    "roaster_name": "Royalny",
    "source_type": "llm",
    "coffee_name": "Colombia Huila Supremo",
    "origin_country": "Colombia",
    "region": "Huila",
    "cooperative": "Coop X",
    "region_cooperative": "Huila, Coop X",
    "lot_number": "12345",
    "volume_kg": 4200.0,
    "ico_number": "3/0001/0123",
    "altitude_masl": 1700.0,
    "price_fob": 7.5,
    "report_year": 2026,
}


class TestUmwandlungDesVisionFormats:
    def test_herkunft_und_felder_werden_uebernommen(self):
        d = _vision_lot_zu_importer_dict(_VISION_LOT, "Royalny")
        assert d["origin"] == "Colombia"
        assert d["importer_name"] == "Royalny"
        assert d["region"] == "Huila"
        assert d["cooperative"] == "Coop X"
        assert d["lot_number"] == "12345"
        assert d["volume_kg"] == 4200.0
        assert d["ico_number"] == "3/0001/0123"
        assert d["source_type"] == "llm"  # Herkunft des Datensatzes bleibt sichtbar

    def test_roaster_felder_ohne_importer_spalte_fallen_weg(self):
        d = _vision_lot_zu_importer_dict(_VISION_LOT, "Royalny")
        assert "origin_country" not in d
        assert "roaster_name" not in d
        assert "price_fob" not in d  # importer_lot_* hat keine Preisspalte

    def test_gleiche_schluessel_wie_der_text_konverter(self):
        """Beide Wege muessen dieselben Spalten liefern, sonst liest
        save_importer_lots bei einem der beiden ins Leere."""
        text = _importer_lot_to_dict(
            ImporterLot(coffee_name="X", origin_country="Peru"), "https://a.b/c", "Imp")
        vision = _vision_lot_zu_importer_dict(_VISION_LOT, "Imp")
        assert set(vision) == set(text)


def test_parse_crawl_result_wandelt_vision_lots_um(monkeypatch):
    from llm_crawl_parsing import _parse_crawl_result

    async def _vision(**_kw):
        return [dict(_VISION_LOT)]

    monkeypatch.setattr(llm_vision, "_try_vision_extraction", _vision)
    monkeypatch.setattr("llm_crawl_parsing.VISION_ENABLED", True)

    result = _FakeResult('[{"lots": [], "page_type": "spot_list", "has_lot_data": false}]')
    lots, _, _ = asyncio.run(_parse_crawl_result(
        result, "https://royalny.com/spot", "Royalny",
        ImporterLot, ImporterLotList, _importer_lot_to_dict, 20,
        vision_lot_mapper=_vision_lot_zu_importer_dict,
    ))
    assert len(lots) == 1
    assert lots[0]["origin"] == "Colombia"


def test_importer_crawl_gibt_den_umwandler_mit():
    """Die Kette muss bis zum Importer-Crawl reichen, nicht nur im Parser."""
    import inspect

    import llm_importer

    assert "vision_lot_mapper=_vision_lot_zu_importer_dict" in inspect.getsource(llm_importer)
