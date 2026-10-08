"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-29 — Datumsangaben, Lotnummern und Siebgrade
              gelten nicht als ICO-Nummer.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-29 des Fix-Plans vom 19.09.2026.
# Root Cause: Das klassische ICO-Muster \d{1,3}/\d{1,4}/\d{1,5} passt auch
# auf Datumsangaben ("Harvest 12/05/2024"), und die Muster fuer
# alphanumerische Kennungen auf "LOT-118" oder "PB2023". Die ICO-Nummer ist
# Teil des UNIQUE-Schluessels und das staerkste Matching-Signal — eine
# falsche Nummer erzeugt Fehltreffer.

import pytest

from llm_field_checks import _validate_ico_number
from llm_validation import detect_ico_numbers


@pytest.mark.parametrize("wert", [
    "12/05/2024", "01/03/2024", "31-12-2023", "5/7/2021",
    "LOT-118", "Lot-42", "L-2024", "NR-123",
    "PB2023", "AA2024", "AB2022",
])
def test_kein_ico(wert):
    assert _validate_ico_number(wert) is None


@pytest.mark.parametrize("wert", [
    "12/1234/12345", "3/0001/0123", "07/1234/00042", "16CM0017", "CM0017", "CO-123",
    "002/1234/0123",
])
def test_echte_ico_bleiben(wert):
    assert _validate_ico_number(wert) == wert.upper()


def test_freitext_ohne_datum():
    assert detect_ico_numbers("Harvest 12/05/2024, ICO 12/1234/12345") == ["12/1234/12345"]
