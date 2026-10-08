"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-28 — Laendernamen aller Quellen landen in einer
              Schreibweise; unbekannte Herkunft wird geflaggt.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-28 des Fix-Plans vom 19.09.2026.
# Root Cause: CECAFE bildete Namen nur ueber eine eigene Tabelle ab (Rest:
# .title()), Comtrade-Namen wie "United Rep. of Tanzania" kannte COUNTRY_MAP
# nicht, und normalize_country gab Unbekanntes unveraendert zurueck. In den
# Daten standen so rund 50 Doppelnamen ("Chipre"/"Cyprus", "Tanzânia"/
# "Tanzania"), und "Duromina" (eine Waschstation) galt als Herkunftsland.

import pytest

from helpers import normalize_country


@pytest.mark.parametrize("roh, erwartet", [
    ("Chipre", "Cyprus"),
    ("Emir.Arabes Unidos", "United Arab Emirates"),
    ("Rep. Dominicana", "Dominican Republic"),
    ("Dominican Rep.", "Dominican Republic"),
    ("United Rep. of Tanzania", "Tanzania"),
    ("Tanzânia", "Tanzania"),
    ("Bolivia (Plurinational State of)", "Bolivia"),
    ("Costa Do Marfim", "Ivory Coast"),
    ("Côte d'Ivoire", "Ivory Coast"),
    ("Letonia (Latvia)", "Latvia"),
    ("Trinidad And Tobago", "Trinidad and Tobago"),
    ("Dem. Rep. of the Congo", "DR Congo"),
    ("Sumatra", "Indonesia"),
])
def test_varianten_werden_vereinheitlicht(roh, erwartet):
    assert normalize_country(roh) == erwartet


def test_cecafe_nutzt_die_gemeinsame_normalisierung():
    from trade_cecafe import _normalize_destination

    assert _normalize_destination("CHIPRE") == "Cyprus"
    assert _normalize_destination("SINGAPURA") == "Singapore"


def test_unbekannte_herkunft_wird_geflaggt():
    from lot_validator import validate_lot

    _, flags = validate_lot(origin_country="Duromina")
    assert any(f.startswith("origin_unknown") for f in flags)
    _, flags = validate_lot(origin_country="Ethiopia")
    assert not any(f.startswith("origin_unknown") for f in flags)
