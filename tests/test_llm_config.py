"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Modellauswahl — Vorrang der Oberflaechen-
              Einstellung vor Umgebungsvariable und Startwert, sowie die
              Fallback-Rotation bei 429.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# llm_config.py lag bei 43 %. Nutzerentscheidung 4 des Fix-Plans lautet: das
# Modell wird waehrend der Testphase haeufig gewechselt und muss ueber die
# Oberflaeche einstellbar bleiben. Genau diese Kette — app_settings schlaegt
# .env schlaegt constants.DEFAULT_LLM_MODEL — war bisher ungetestet.

import json

import pytest

from constants import DEFAULT_LLM_MODEL
from database import get_db
from llm_config import (
    LLM_MODEL_DEFAULT,
    MAX_MODEL_RETRIES,
    _get_active_model,
    _get_custom_models,
    _get_fallback_models,
    _get_free_models,
    _get_gap_fill_model,
    _get_setting,
    _get_validation_model,
    _get_vision_model,
)
from lookup_data import OPENROUTER_MODELS


def _setze(key, value):
    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
            (key, value))


def _loesche(key):
    with get_db() as conn:
        conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))


@pytest.fixture
def sauber():
    """Setzt die betroffenen Schluessel vor und nach dem Test zurueck."""
    keys = ("llm_model", "validation_model", "gap_fill_model", "vision_model",
            "fallback_models", "custom_models")
    with get_db() as conn:
        vorher = {k: v for k, v in conn.execute(
            "SELECT key, value FROM app_settings WHERE key IN "
            "(?, ?, ?, ?, ?, ?)", keys).fetchall()}
    for k in keys:
        _loesche(k)
    yield
    for k in keys:
        _loesche(k)
    for k, v in vorher.items():
        _setze(k, v)


class TestActiveModel:
    def test_ohne_einstellung_gilt_der_startwert(self, sauber):
        assert _get_active_model() == LLM_MODEL_DEFAULT

    def test_oberflaeche_schlaegt_startwert(self, sauber):
        """Nutzerentscheidung 4 — das ist der ganze Zweck der Einstellung."""
        _setze("llm_model", "anbieter/testmodell")
        assert _get_active_model() == "anbieter/testmodell"

    def test_leerer_wert_faellt_auf_den_startwert_zurueck(self, sauber):
        _setze("llm_model", "")
        assert _get_active_model() == LLM_MODEL_DEFAULT

    def test_startwert_ist_deepseek(self):
        """Haelt die dokumentierte Ausgangslage fest (Nutzerentscheidung 4)."""
        assert "deepseek" in DEFAULT_LLM_MODEL.lower()


class TestGetSetting:
    def test_unbekannter_schluessel(self, sauber):
        assert _get_setting("gibt-es-nicht") is None

    def test_vorgabewert(self, sauber):
        assert _get_setting("gibt-es-nicht", "vorgabe") == "vorgabe"

    def test_gesetzter_wert(self, sauber):
        _setze("llm_model", "x/y")
        assert _get_setting("llm_model") == "x/y"


class TestAbgeleiteteModelle:
    def test_validierung_faellt_auf_das_hauptmodell_zurueck(self, sauber):
        _setze("llm_model", "haupt/modell")
        assert _get_validation_model() == "haupt/modell"

    def test_eigenes_validierungsmodell_gewinnt(self, sauber):
        _setze("llm_model", "haupt/modell")
        _setze("validation_model", "pruef/modell")
        assert _get_validation_model() == "pruef/modell"

    def test_gapfill_faellt_auf_das_hauptmodell_zurueck(self, sauber):
        _setze("llm_model", "haupt/modell")
        assert _get_gap_fill_model() == "haupt/modell"

    def test_eigenes_gapfill_modell_gewinnt(self, sauber):
        _setze("gap_fill_model", "luecken/modell")
        assert _get_gap_fill_model() == "luecken/modell"

    def test_vision_hat_ein_eigenes_standardmodell(self, sauber):
        """Vision faellt NICHT auf das Hauptmodell zurueck — das kann keine Bilder."""
        assert _get_vision_model()
        _setze("vision_model", "seh/modell")
        assert _get_vision_model() == "seh/modell"


class TestFallbackModelle:
    def test_ohne_einstellung_kommen_die_freien_modelle(self, sauber):
        assert _get_fallback_models() == _get_free_models()

    # AENDERUNG [19.09.2026]: BH-35 — das primaere Modell steht vorn, weil
    # _crawl_single_page mit [1:] den bereits gescheiterten Versuch
    # ueberspringt. Ohne es ging das erste Nutzer-Modell verloren.
    def test_eigene_liste_gewinnt(self, sauber):
        _setze("fallback_models", json.dumps(["a/b", "c/d"]))
        assert _get_fallback_models() == [_get_active_model(), "a/b", "c/d"]

    def test_eigenes_primaermodell_des_gapfill(self, sauber):
        _setze("fallback_models", json.dumps(["a/b", "gap/modell"]))
        assert _get_fallback_models("gap/modell") == ["gap/modell", "a/b"]

    def test_roester_und_importer_nutzen_die_einstellung(self):
        import inspect
        import llm_importer
        import llm_scraper
        for modul in (llm_scraper, llm_importer):
            quelle = inspect.getsource(modul)
            assert "_get_fallback_models(" in quelle
            assert "_get_free_models()" not in quelle

    def test_defekte_liste_faellt_zurueck_statt_zu_werfen(self, sauber):
        _setze("fallback_models", "{kein json")
        assert _get_fallback_models() == _get_free_models()

    def test_leere_liste_faellt_zurueck(self, sauber):
        """Eine leere Fallback-Liste haette jeden 429 sofort toedlich gemacht."""
        _setze("fallback_models", "[]")
        assert _get_fallback_models() == _get_free_models()

    def test_aktives_modell_steht_bei_der_rotation_vorn(self, sauber):
        frei = [m["id"] for m in OPENROUTER_MODELS if m.get("free")]
        if len(frei) < 2:
            pytest.skip("Weniger als zwei freie Modelle konfiguriert")
        _setze("llm_model", frei[1])
        assert _get_free_models()[0] == frei[1]

    def test_bezahlmodell_wird_vorangestellt(self, sauber):
        _setze("llm_model", "anbieter/bezahlt")
        liste = _get_free_models()
        assert liste[0] == "anbieter/bezahlt"
        assert len(liste) > 1, "Ohne freie Nachfolger gaebe es keinen Fallback"


class TestCustomModels:
    def test_ohne_einstellung_leer(self, sauber):
        assert _get_custom_models() == []

    def test_gueltige_liste(self, sauber):
        _setze("custom_models", json.dumps([{"id": "x/y", "name": "Test"}]))
        assert _get_custom_models() == [{"id": "x/y", "name": "Test"}]

    def test_eintraege_ohne_id_werden_verworfen(self, sauber):
        _setze("custom_models", json.dumps([{"name": "ohne id"}, {"id": "gut/x"}]))
        assert _get_custom_models() == [{"id": "gut/x"}]

    def test_defekter_wert_wirft_nicht(self, sauber):
        _setze("custom_models", "kein json")
        assert _get_custom_models() == []


def test_retry_grenze_ist_gesetzt():
    assert MAX_MODEL_RETRIES >= 1
