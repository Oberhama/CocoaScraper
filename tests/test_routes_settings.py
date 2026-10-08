"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Settings-API — Modellauswahl speichern, echter
              API-Key-Zustand und PDF-Stufen.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# routes_settings.py lag bei 44 %. Der Tab ist die einzige Stelle, an der sich
# das Modell umstellen laesst (Nutzerentscheidung 4), und war bis F-44 die
# Stelle, die den Key-Zustand hartkodiert als "OK" meldete.

import json

import pytest

from database import get_db
from routes_settings import (
    SettingsUpdate,
    get_pdf_stages,
    get_settings,
    update_settings,
)


@pytest.fixture(autouse=True)
def sauber():
    keys = ("llm_model", "validation_model", "vision_model", "gap_fill_model",
            "fallback_models", "custom_models")
    with get_db() as conn:
        vorher = dict(conn.execute(
            "SELECT key, value FROM app_settings WHERE key IN (?,?,?,?,?,?)",
            keys).fetchall())
    yield
    with get_db() as conn:
        for k in keys:
            conn.execute("DELETE FROM app_settings WHERE key = ?", (k,))
        for k, v in vorher.items():
            conn.execute("INSERT INTO app_settings (key, value) VALUES (?, ?)", (k, v))


class TestGetSettings:
    def test_liefert_die_erwarteten_bloecke(self):
        antwort = get_settings()
        for feld in ("settings", "available_models", "custom_models", "api_keys_set"):
            assert feld in antwort, f"{feld} fehlt"

    def test_api_key_wird_niemals_ausgeliefert(self):
        """Der Backend-Code liest den Key ausschliesslich aus der .env."""
        assert "openrouter_api_key" not in get_settings()["settings"]

    def test_key_zustand_ist_ein_boolean_kein_material(self):
        """F-44: uebertragen wird der Zustand, nicht der Schluessel."""
        zustand = get_settings()["api_keys_set"]
        assert zustand, "api_keys_set darf nicht leer sein"
        for name, wert in zustand.items():
            assert isinstance(wert, bool), f"{name} ist {type(wert).__name__}, kein bool"

    def test_key_zustand_folgt_der_umgebung(self, monkeypatch):
        monkeypatch.delenv("COMTRADE_API_KEY", raising=False)
        assert get_settings()["api_keys_set"]["comtrade_api_key"] is False
        monkeypatch.setenv("COMTRADE_API_KEY", "irgendwas")
        assert get_settings()["api_keys_set"]["comtrade_api_key"] is True

    def test_listenfelder_kommen_als_liste_zurueck(self):
        """Sonst muesste das Frontend raten, ob JSON-Text oder Liste."""
        s = get_settings()["settings"]
        assert isinstance(s["fallback_models"], list)
        assert isinstance(s["custom_models"], list)

    def test_defekter_json_wert_ergibt_leere_liste(self):
        with get_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
                ("fallback_models", "{kaputt"))
        assert get_settings()["settings"]["fallback_models"] == []


class TestUpdateSettings:
    def test_modell_wird_gespeichert(self):
        antwort = update_settings(SettingsUpdate(llm_model="anbieter/neu"))
        assert "llm_model" in antwort["updated"]
        assert get_settings()["settings"]["llm_model"] == "anbieter/neu"

    def test_aenderung_wirkt_sofort_auf_die_modellauswahl(self):
        """Die Kette, auf der Nutzerentscheidung 4 beruht."""
        from llm_config import _get_active_model

        update_settings(SettingsUpdate(llm_model="anbieter/sofort"))
        assert _get_active_model() == "anbieter/sofort"

    def test_nicht_gesetzte_felder_bleiben_unberuehrt(self):
        update_settings(SettingsUpdate(llm_model="a/b"))
        update_settings(SettingsUpdate(validation_model="c/d"))
        s = get_settings()["settings"]
        assert s["llm_model"] == "a/b"
        assert s["validation_model"] == "c/d"

    def test_listenfelder_werden_als_json_abgelegt(self):
        update_settings(SettingsUpdate(fallback_models=["x/1", "x/2"]))
        with get_db() as conn:
            roh = conn.execute(
                "SELECT value FROM app_settings WHERE key = 'fallback_models'"
            ).fetchone()["value"]
        assert json.loads(roh) == ["x/1", "x/2"]

    def test_leerer_aufruf_aendert_nichts(self):
        assert update_settings(SettingsUpdate())["updated"] == []

    def test_aenderung_wird_protokolliert(self):
        update_settings(SettingsUpdate(llm_model="anbieter/protokoll"))
        with get_db() as conn:
            treffer = conn.execute(
                "SELECT COUNT(*) FROM audit_log"
                " WHERE action = 'settings' AND details LIKE '%anbieter/protokoll%'"
            ).fetchone()[0]
        assert treffer >= 1


class TestPdfStages:
    def test_alle_stufen_werden_gemeldet(self):
        stufen = get_pdf_stages()
        for feld in ("stage1_pdfplumber", "stage2_llamaparse",
                     "stage2_key_set", "stage3_vision"):
            assert feld in stufen
            assert isinstance(stufen[feld], bool)

    def test_llamaparse_braucht_paket_UND_schluessel(self):
        """Ohne Schluessel ist das Paket allein wertlos — Stufe 2 waere inaktiv."""
        stufen = get_pdf_stages()
        if stufen["stage2_llamaparse"]:
            assert stufen["stage2_key_set"], (
                "Stufe 2 als aktiv gemeldet, obwohl kein Schluessel gesetzt ist"
            )
