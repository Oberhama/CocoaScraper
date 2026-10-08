"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-13 — Namensvarianten desselben Lots werden als
              Duplikat erkannt, verschiedene Lots gleichen Namens bleiben.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-13 des Fix-Plans vom 19.09.2026.
# Root Cause: dedup_lots, roaster_lot_exists und _semantic_dedup_clean
# verglichen coffee_name ZEICHENGLEICH. Text- und Bildpass oder zwei Crawls
# schreiben denselben Namen leicht verschieden ("Caballero - Geisha Washed"
# / "Caballero Geisha Washed"), beide landeten in clean: 43 ueberzaehlige
# Zeilen (5,7 %), 42 davon mit identischem Preis. Umgekehrt verwarf save_lots
# ein Lot mit ANDEREM Preis als "duplikat" — das zuerst gespeicherte, oft
# aermere Lot gewann.

import pytest

from database import get_db
from text_utils import normalisiere_lotname


@pytest.mark.parametrize("a, b", [
    ("Caballero - Geisha Washed", "Caballero Geisha Washed"),
    ("Los Pirineos - Gesha", "Los Pirineos Geisha"),
    ("FABIO Taza dorada", "Fabio Taza Dorada"),
    ("Café Ñuñoa", "Cafe Nunoa"),
    ("  Huila  Supremo ", "Huila Supremo"),
])
def test_varianten_ergeben_denselben_schluessel(a, b):
    assert normalisiere_lotname(a) == normalisiere_lotname(b)


@pytest.mark.parametrize("a, b", [
    ("Caballero Geisha Washed", "Caballero Geisha Natural"),
    ("Kiawamururu AB", "Kiawamururu PB"),
])
def test_verschiedene_lots_bleiben_verschieden(a, b):
    assert normalisiere_lotname(a) != normalisiere_lotname(b)


def test_leerer_name():
    assert normalisiere_lotname(None) == ""
    assert normalisiere_lotname("") == ""


def test_dedup_lots_erkennt_namensvarianten():
    from lot_persistence import dedup_lots

    lots = [
        {"coffee_name": "Caballero - Geisha Washed", "origin_country": "Honduras",
         "price_fob": 44.09},
        {"coffee_name": "Caballero Geisha Washed", "origin_country": "Honduras",
         "price_fob": 44.09},
    ]
    assert len(dedup_lots(lots)) == 1


@pytest.fixture
def leer():
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute("DELETE FROM roaster_lot_raw")
    yield
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute("DELETE FROM roaster_lot_raw")


def _lot(name, preis=None, jahr=2022):
    return {"coffee_name": name, "origin_country": "Honduras", "price_fob": preis,
            "report_year": jahr, "source_url": "https://tw.no/2022"}


def _raw() -> list[tuple]:
    with get_db() as conn:
        return conn.execute(
            "SELECT coffee_name, price_fob FROM roaster_lot_raw ORDER BY id").fetchall()


def test_namensvariante_ist_beim_speichern_ein_duplikat(leer):
    from lot_persistence import save_lots

    save_lots([_lot("Caballero - Geisha Washed", 44.09)], "Timwendelboe")
    ergebnis = save_lots([_lot("Caballero Geisha Washed", 44.09)], "Timwendelboe")
    assert ergebnis["verworfen"].get("duplikat") == 1
    assert len(_raw()) == 1


def test_duplikat_ergaenzt_leere_felder_statt_verworfen_zu_werden(leer):
    from lot_persistence import save_lots

    save_lots([_lot("Caballero Geisha Washed", None)], "Timwendelboe")
    save_lots([_lot("Caballero - Geisha Washed", 44.09)], "Timwendelboe")
    assert [tuple(z) for z in _raw()] == [("Caballero Geisha Washed", 44.09)]


def test_gleicher_name_mit_anderem_preis_ist_ein_anderes_lot(leer):
    """Quijote fuehrt mehrere 'Blend washed' verschiedener Kooperativen."""
    from lot_persistence import save_lots

    save_lots([_lot("Blend washed", 6.94)], "Quijote")
    save_lots([_lot("Blend washed", 7.45)], "Quijote")
    assert len(_raw()) == 2


def _clean(*zeilen):
    with get_db() as conn:
        for name, preis in zeilen:
            conn.execute(
                "INSERT INTO roaster_lot_clean (roaster_name, coffee_name, origin_country, "
                "report_year, price_fob) VALUES ('Timwendelboe', ?, 'Honduras', 2022, ?)",
                (name, preis))


def test_clean_dedup_fasst_namensvarianten_zusammen(leer):
    from extract_helpers import _semantic_dedup_clean

    _clean(("Caballero - Geisha Washed", 44.09), ("Caballero Geisha Washed", 44.09))
    with get_db() as conn:
        assert _semantic_dedup_clean(conn) == 1
        assert conn.execute("SELECT COUNT(*) FROM roaster_lot_clean").fetchone()[0] == 1


def test_clean_dedup_laesst_lots_mit_anderem_preis_stehen(leer):
    from extract_helpers import _semantic_dedup_clean

    _clean(("Blend washed", 6.94), ("Blend washed", 7.45))
    with get_db() as conn:
        assert _semantic_dedup_clean(conn) == 0
        assert conn.execute("SELECT COUNT(*) FROM roaster_lot_clean").fetchone()[0] == 2
