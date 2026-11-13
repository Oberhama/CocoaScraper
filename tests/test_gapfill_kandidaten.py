"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-15 — Gap-Fill waehlt nur Lots, die noch nicht in
              roaster_lot_clean stehen.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-15 des Fix-Plans vom 19.09.2026.
# Root Cause: Die Kandidatenabfrage schloss Lots in clean nicht aus. Die
# Extraktion uebernimmt aber nur raw-Zeilen, die noch NICHT in clean stehen —
# ein Gap-Fill auf solche Lots erreicht clean also nie. Gemessen: 511 von 976
# Kandidaten (52 %) standen bereits in clean; ihre LLM-Kosten brachten nichts.

import inspect

import pytest

from database import get_db


@pytest.fixture
def zwei_luckenhafte_lots():
    with get_db() as conn:
        for tabelle in ("roaster_lot_clean", "roaster_lot_raw", "roaster_domains"):
            conn.execute(f"DELETE FROM {tabelle}")
        ids = []
        for name in ("schon_in_clean", "nur_in_raw"):
            ids.append(conn.execute(
                "INSERT INTO roaster_lot_raw (roaster_name, coffee_name, origin_country, "
                "source_url, processed) VALUES ('R', ?, 'Colombia', 'https://r.de/b', 1)",
                (name,)).lastrowid)
        conn.execute("INSERT INTO roaster_lot_clean (raw_id, roaster_name, coffee_name, "
                     "origin_country) VALUES (?, 'R', 'schon_in_clean', 'Colombia')",
                     (ids[0],))
    yield
    with get_db() as conn:
        for tabelle in ("roaster_lot_clean", "roaster_lot_raw"):
            conn.execute(f"DELETE FROM {tabelle}")


def test_lots_in_clean_sind_keine_kandidaten(zwei_luckenhafte_lots):
    from routes_gapfill import _count_candidates

    kandidaten, gesamt, _ = _count_candidates(min_missing=3)
    assert gesamt == 2
    assert kandidaten == 1


def test_cocoa_profile_sind_keine_kaffee_gapfill_kandidaten():
    from routes_gapfill import _count_candidates

    vorher = _count_candidates(min_missing=1)
    with get_db() as conn:
        raw_id = conn.execute(
            "INSERT INTO roaster_lot_raw "
            "(company, roaster_name, bean_source_countries, source_url, processed) "
            "VALUES ('Chocolate Co.', 'Chocolate Co.', '[\"Ghana\"]', "
            "'https://r.de/report.pdf', 1)"
        ).lastrowid
    try:
        assert _count_candidates(min_missing=1) == vorher
    finally:
        with get_db() as conn:
            conn.execute("DELETE FROM roaster_lot_raw WHERE id = ?", (raw_id,))


def test_zaehlung_und_auswahl_nutzen_dieselbe_bedingung():
    import routes_gapfill

    from database import NICHT_ABGELEHNT_ROESTER

    assert "roaster_lot_clean" in routes_gapfill._KANDIDATEN_BASIS
    assert NICHT_ABGELEHNT_ROESTER in routes_gapfill._KANDIDATEN_BASIS
    quelle = inspect.getsource(routes_gapfill)
    assert quelle.count("{_KANDIDATEN_BASIS}") >= 3, (
        "Feldzaehlung, Kandidatenzaehlung und Kandidatenwahl")
