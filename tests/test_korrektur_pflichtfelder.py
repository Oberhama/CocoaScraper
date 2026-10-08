"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-22 — der LLM-Korrektur-Pass leert keine
              Pflichtfelder, normalisiert Laender und bricht an unerwarteten
              Antwortformen nicht ab.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-22 des Fix-Plans vom 19.09.2026.
# Root Cause: _pruefe_korrekturwerte liess None fuer jedes Feld zu ("Feld
# leeren") — auch fuer origin_country und price_fob, die Pflichtfelder von
# clean. Laender wurden ohne normalize_country geschrieben. Der Thread lud
# weder region noch price_fob (die Nachpruefung country_region_mismatch lief
# mit region=None ins Leere), beschriftete das Land im Prompt als "roaster:"
# und brach ab, wenn confidence als Text kam.

import inspect

import routes_validation
from validation_helpers import _konfidenz, _pruefe_korrekturwerte


def test_pflichtfelder_duerfen_nicht_geleert_werden():
    assert _pruefe_korrekturwerte({"origin_country": None, "price_fob": None}) == {}


def test_nicht_pflichtfelder_duerfen_geleert_werden():
    assert _pruefe_korrekturwerte({"variety": None}) == {"variety": None}


def test_land_wird_normalisiert():
    assert _pruefe_korrekturwerte({"origin_country": "Kolumbien"}) == {
        "origin_country": "Colombia"}


def test_konfidenz_wird_robust_gelesen():
    assert _konfidenz({"confidence": "0.8"}) == 0.8
    assert _konfidenz({"confidence": "hoch"}) == 0.0
    assert _konfidenz({}) == 0.0
    assert _konfidenz(None) == 0.0


def test_thread_laedt_region_und_beschriftet_richtig():
    quelle = inspect.getsource(routes_validation._run_correction_thread)
    auswahl = quelle[quelle.index("SELECT"):quelle.index("FROM roaster_lot_clean")]
    for spalte in ("region", "price_fob", "report_year"):
        assert spalte in auswahl
    assert 'f"roaster: {lot.get(\'origin_country\')}' not in quelle
    assert "_konfidenz(result)" in quelle
