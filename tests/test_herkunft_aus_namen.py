"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-07 (Daten) — Herkunftsland aus dem Kaffeenamen
              eines Importer-Lots ableiten, wenn die Extraktion keines lieferte.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-07 des Fix-Plans vom 19.09.2026.
# Root Cause: 1241 von 1737 Importer-Lots haben kein origin (1083 davon von
# Royalny); ohne Herkunft nehmen sie am Matching nicht teil. Die Spot-Listen
# nennen das Land aber im Namen ("Kenya AA", "Organic Colombia Huila").

import pytest

from helpers import herkunft_aus_namen


@pytest.mark.parametrize("name, land", [
    ("Kenya AA", "Kenya"),
    ("Organic Colombia Huila Asobombo", "Colombia"),
    ("Decaf Guatemala EP Royal Select Decaf", "Guatemala"),
    ("Sumatra Mandheling GR1", "Indonesia"),
    ("GUATEMALA HUEHUE TECTICTAN - LOTE ESPECIAL #2", "Guatemala"),
    ("Costa Rica Candelaria Estate - West Valley", "Costa Rica"),
    ("El Salvador Santa Ana SHG", "El Salvador"),
    ("Papua New Guinea Sigri Estate A", "Papua New Guinea"),
    ("Kolumbien Supremo", "Colombia"),
])
def test_land_im_namen(name, land):
    assert herkunft_aus_namen(name) == land


@pytest.mark.parametrize("name", [
    "Maya Royal Select SWP Decaf", "Ave del Paraiso SHB EP", "", None,
    "Brazil & Ethiopia Blend",  # zwei Laender: nicht raten
    "Abyssinia Green Coffee Beans",
])
def test_kein_oder_mehrdeutiges_land(name):
    assert herkunft_aus_namen(name) is None


def test_normalisierung_traegt_herkunft_nach():
    from database import get_db
    from routes_normalize import normalize_countries
    with get_db() as conn:
        conn.execute("DELETE FROM importer_lot_clean")
        conn.execute("DELETE FROM importer_lot_raw")
        raw_id = conn.execute(
            "INSERT INTO importer_lot_raw (importer_name, coffee_name, lot_number, parsed) "
            "VALUES ('Royalny', 'Kenya AA Nyeri', 'RNY-1', 1)").lastrowid
        conn.execute("INSERT INTO importer_lot_clean (raw_id, importer_name, coffee_name, lot_number) "
                     "VALUES (?, 'Royalny', 'Kenya AA Nyeri', 'RNY-1')", (raw_id,))
        conn.execute("INSERT INTO importer_lot_clean (importer_name, coffee_name, lot_number, origin) "
                     "VALUES ('Royalny', 'Kenya AA Kirinyaga', 'RNY-2', 'Colombia')")
    ergebnis = normalize_countries()
    with get_db() as conn:
        clean = dict(conn.execute("SELECT lot_number, origin FROM importer_lot_clean").fetchall())
        raw = conn.execute("SELECT origin FROM importer_lot_raw").fetchone()[0]
        conn.execute("DELETE FROM importer_lot_clean")
        conn.execute("DELETE FROM importer_lot_raw")
    assert clean == {"RNY-1": "Kenya", "RNY-2": "Colombia"}  # vorhandenes bleibt
    assert raw == "Kenya"
    assert ergebnis["herkunft_aus_namen"] == 2  # raw + clean
