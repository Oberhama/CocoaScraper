"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-10 — ein einzelnes Feld mit falschem Typ verwirft
              nicht mehr das ganze Lot.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-10 des Fix-Plans vom 19.09.2026.
# Root Cause: CoffeeLot/ImporterLot deklarieren strenge Typen. Liefert das
# Modell "lot_number": 42, "volume_kg": "1,200", "report_year": "2023/24"
# oder "altitude_masl": "1400-1700", wirft model_validate einen
# ValidationError — und das GANZE Lot geht verloren, ohne Zaehler. Die
# Bilderkennung (Hauptdatenweg) hat kein erzwungenes Schema, dort ist das
# der Normalfall.

import pytest

from llm_importer_models import ImporterLot, ImporterLotList
from llm_validation import CoffeeLot, CoffeeLotList


@pytest.mark.parametrize("feld, eingabe, erwartet", [
    ("lot_number", 42, "42"),
    ("ico_number", 12345, "12345"),
    ("coffee_name", 2024, "2024"),
    ("volume_kg", "1,200", 1200.0),
    ("volume_kg", "1.200 kg", 1200.0),
    ("volume_sacks", "20 bags", 20.0),
    ("price_fob", "7,45", 7.45),
    ("price_fob", "3.05 $/lb", round(3.05 * 2.2046, 4)),
    ("report_year", "2023/24", 2023),
    ("report_year", "Ernte 2022", 2022),
    ("report_year", 2024.0, 2024),
    ("altitude_masl", "1400-1700", 1550.0),
    ("altitude_masl", "1.800 m", 1800.0),
])
def test_feldtyp_wird_angeglichen(feld, eingabe, erwartet):
    lot = CoffeeLot.model_validate({"coffee_name": "Huila", feld: eingabe})
    wert = getattr(lot, feld)
    if isinstance(erwartet, float):
        assert wert == pytest.approx(erwartet)
    else:
        assert wert == erwartet


@pytest.mark.parametrize("feld, eingabe", [
    ("volume_kg", "unbekannt"),
    ("price_fob", "auf Anfrage"),
    ("report_year", "letztes Jahr"),
    ("altitude_masl", {"von": 1400}),
    ("producer", ["a", "b"]),
    ("price_fob", True),
])
def test_unlesbares_feld_wird_none_statt_lotverlust(feld, eingabe):
    lot = CoffeeLot.model_validate({"coffee_name": "Huila", feld: eingabe})
    assert lot.coffee_name == "Huila"
    assert getattr(lot, feld) is None


def test_liste_behaelt_alle_lots():
    liste = CoffeeLotList.model_validate({
        "report_year": "2023/24",
        "lots": [
            {"coffee_name": "A", "lot_number": 1},
            {"coffee_name": "B", "volume_kg": "2.500"},
            {"coffee_name": "C", "altitude_masl": "1500-1700 masl"},
        ],
    })
    assert [lot.coffee_name for lot in liste.lots] == ["A", "B", "C"]
    assert liste.report_year == 2023


def test_importer_modelle_sind_ebenso_tolerant():
    liste = ImporterLotList.model_validate({"lots": [
        {"coffee_name": "Colombia Huila", "lot_number": 118, "volume_sacks": "20"},
    ]})
    (lot,) = liste.lots
    assert isinstance(lot, ImporterLot)
    assert lot.lot_number == "118"
    assert lot.volume_sacks == 20.0


def test_gueltige_werte_bleiben_unveraendert():
    lot = CoffeeLot.model_validate({
        "coffee_name": "Huila", "price_fob": 7.4, "volume_kg": 1200,
        "report_year": 2024, "lot_number": "L-42",
    })
    assert (lot.price_fob, lot.volume_kg, lot.report_year, lot.lot_number) == (
        7.4, 1200.0, 2024, "L-42")
