"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-25 — Gap-Fill schreibt keine Werte, die einen
              neuen Widerspruch erzeugen.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-25 des Fix-Plans vom 19.09.2026.
# Root Cause: _apply_gap_fill schrieb jeden angebotenen Wert ohne
# Plausibilitaetspruefung. Die Neuextraktion von HRL-2020.pdf meldete selbst
# "Country mismatch Ethiopia vs Huehuetenango" — trotzdem stehen seitdem
# CUEVA (Ethiopia/Huehuetenango) und SHANTAWENE (Guatemala/Cauca) in raw.

import pytest

from database import get_db
from gapfill_helpers import _apply_gap_fill


@pytest.fixture
def lot_in_aethiopien():
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_raw")
        lot_id = conn.execute(
            "INSERT INTO roaster_lot_raw (roaster_name, coffee_name, origin_country, "
            "source_url, processed) VALUES ('HRL', 'CUEVA', 'Ethiopia', 'https://h.de/2020.pdf', 1)"
        ).lastrowid
    yield lot_id
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_raw")


def _zeile(lot_id):
    with get_db() as conn:
        return dict(conn.execute(
            "SELECT region, producer FROM roaster_lot_raw WHERE id = ?", (lot_id,)).fetchone())


def test_widerspruechliche_region_wird_nicht_geschrieben(lot_in_aethiopien):
    with get_db() as conn:
        ergebnis = _apply_gap_fill(conn, lot_in_aethiopien,
                                   {"region": "Huehuetenango", "producer": "Familie X"})
    assert _zeile(lot_in_aethiopien) == {"region": None, "producer": "Familie X"}
    assert ergebnis.verworfen.get("widerspruch") == 1
    assert ergebnis.erledigt == 1


def test_passende_region_wird_geschrieben(lot_in_aethiopien):
    with get_db() as conn:
        _apply_gap_fill(conn, lot_in_aethiopien, {"region": "Sidama"})
    assert _zeile(lot_in_aethiopien)["region"] == "Sidama"


# AENDERUNG [19.09.2026]: BH-21 — ein nachgetragener Preis bringt seine
# Waehrung mit.
def test_nachgetragener_preis_behaelt_seine_waehrung(lot_in_aethiopien):
    with get_db() as conn:
        ergebnis = _apply_gap_fill(conn, lot_in_aethiopien,
                                   {"price_fob": 8.5, "price_currency": "EUR"})
        zeile = conn.execute("SELECT price_fob, price_currency FROM roaster_lot_raw "
                             "WHERE id = ?", (lot_in_aethiopien,)).fetchone()
    assert (zeile[0], zeile[1]) == (8.5, "EUR")
    assert ergebnis.erledigt == 1
