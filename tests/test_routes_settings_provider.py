"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests fuer die Anbieterauswahl im Einstellungs-Tab —
              Panel-Routen im Menue, Modelltest und Katalogpruefung.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Der Einstellungs-Tab ist die einzige Stelle, an der sich der Anbieter
# umstellen laesst. Bis zu diesem Umbau schickte er JEDE Auswahl mit dem
# OpenRouter-Schluessel an OpenRouter — eine RoutingPanel-Route waere dort als
# unbekanntes Modell abgelehnt worden, und der Modelltest haette damit das
# Gegenteil dessen gemeldet, wozu er da ist.

import json

import pytest

from database import get_db
from routes_settings import SettingsUpdate, get_settings, update_settings


@pytest.fixture(autouse=True)
def sauber():
    """Der Einstellungswert wird hier bewusst veraendert — danach zurueck."""
    keys = ("llm_model", "validation_model", "vision_model", "gap_fill_model")
    with get_db() as conn:
        vorher = dict(conn.execute(
            "SELECT key, value FROM app_settings WHERE key IN (?,?,?,?)", keys
        ).fetchall())
    yield
    with get_db() as conn:
        for k in keys:
            conn.execute("DELETE FROM app_settings WHERE key = ?", (k,))
        for k, v in vorher.items():
            conn.execute("INSERT INTO app_settings (key, value) VALUES (?, ?)", (k, v))


class _FakeAntwort:
    """Minimale requests-Antwort fuer den Modelltest."""

    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


def _antwort_mit(inhalt, finish="stop", denk_tokens=None):
    nutzung = {}
    if denk_tokens is not None:
        nutzung = {"completion_tokens_details": {"reasoning_tokens": denk_tokens}}
    return _FakeAntwort(200, {
        "choices": [{"message": {"content": inhalt}, "finish_reason": finish}],
        "usage": nutzung,
    })


class TestRoutingPanelImEinstellungsTab:
    def test_get_settings_meldet_den_panel_block(self):
        antwort = get_settings()
        assert "routingpanel" in antwort
        for feld in ("konfiguriert", "url", "routen"):
            assert feld in antwort["routingpanel"]

    def test_ohne_token_ist_der_block_leer_und_die_seite_oeffnet_trotzdem(self):
        """conftest entfernt den Token — genau der Zustand eines Rechners ohne
        Panel. Der Einstellungs-Tab darf dabei nicht scheitern."""
        panel = get_settings()["routingpanel"]
        assert panel["konfiguriert"] is False
        assert panel["routen"] == []

    def test_panel_routen_kommen_mit_praefix(self, monkeypatch):
        """Ohne Praefix waere die Auswahl nicht von einem OpenRouter-Modell zu
        unterscheiden — und der Resolver wuerde sie dorthin schicken."""
        monkeypatch.setenv("ROUTINGPANEL_TOKEN", "rp-test")
        monkeypatch.setattr("routes_settings.verfuegbare_routen",
                            lambda timeout=10.0: ["vision", "free@mix"])
        routen = get_settings()["routingpanel"]["routen"]
        assert [r["id"] for r in routen] == ["routingpanel:vision",
                                             "routingpanel:free@mix"]
        assert [r["route"] for r in routen] == ["vision", "free@mix"]

    def test_eine_panel_route_ist_speicherbar(self):
        update_settings(SettingsUpdate(llm_model="routingpanel:vision"))
        assert get_settings()["settings"]["llm_model"] == "routingpanel:vision"


class TestModelltestFolgtDemAnbieter:
    def _modell(self, wert):
        update_settings(SettingsUpdate(llm_model=wert))

    def test_panel_route_geht_an_das_panel(self, monkeypatch):
        """Root Cause vor dem Fix: Endpoint und Schluessel standen fest
        verdrahtet."""
        import requests

        from routes_settings import test_model_connection

        monkeypatch.setenv("ROUTINGPANEL_TOKEN", "rp-test")
        self._modell("routingpanel:vision")
        gesehen = {}

        def fake_post(url, headers=None, json=None, timeout=None):
            gesehen.update(url=url, headers=headers, nutzlast=json)
            return _antwort_mit("OK")

        monkeypatch.setattr(requests, "post", fake_post)
        ergebnis = test_model_connection()

        assert ergebnis["success"] is True
        assert ergebnis["anbieter"] == "routingpanel"
        assert gesehen["url"] == "http://127.0.0.1:8080/v1/chat/completions"
        assert gesehen["headers"]["Authorization"] == "Bearer rp-test"
        assert gesehen["nutzlast"]["model"] == "vision", \
            "Das Praefix darf nicht mitgeschickt werden"

    def test_gewoehnliches_modell_geht_weiterhin_an_openrouter(self, monkeypatch):
        import requests

        from routes_settings import test_model_connection

        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
        self._modell("google/gemini-3.7-flash")
        gesehen = {}

        def fake_post(url, headers=None, json=None, timeout=None):
            gesehen.update(url=url, nutzlast=json)
            return _antwort_mit("OK")

        monkeypatch.setattr(requests, "post", fake_post)
        assert test_model_connection()["anbieter"] == "openrouter"
        assert gesehen["url"] == "https://openrouter.ai/api/v1/chat/completions"
        assert gesehen["nutzlast"]["model"] == "google/gemini-3.7-flash"

    def test_fehlender_schluessel_wird_gemeldet_statt_aufzurufen(self, monkeypatch):
        from routes_settings import test_model_connection

        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
        self._modell("google/gemini-3.7-flash")
        ergebnis = test_model_connection()
        assert ergebnis["success"] is False
        assert "OPENROUTER_API_KEY" in ergebnis["error"]

    def test_leere_antwort_gilt_NICHT_als_erfolg(self, monkeypatch):
        """Gemessen am 26.08.2026 ueber die Route 'vision': max_tokens=16 wurde
        vollstaendig von reasoning_tokens aufgebraucht, content blieb None —
        und der Test meldete Erfolg. Dieselbe Verwechslung von Absicht und
        Wirkung wie bei den Zaehlern (vgl. verarbeitungsergebnis.py).
        """
        import requests

        from routes_settings import test_model_connection

        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
        self._modell("google/gemini-3.7-flash")
        monkeypatch.setattr(requests, "post", lambda *a, **k: _antwort_mit(
            None, finish="length", denk_tokens=12))
        ergebnis = test_model_connection()
        assert ergebnis["success"] is False
        assert "length" in ergebnis["error"]
        assert "12" in ergebnis["error"]

    def test_das_token_budget_reicht_fuer_denkende_modelle(self):
        """16 Tokens waren bei denkenden Modellen komplett verbraucht, bevor
        ein einziges Zeichen Antwort entstand."""
        import inspect

        from routes_settings import test_model_connection

        assert '"max_tokens": 256' in inspect.getsource(test_model_connection)


class TestKatalogpruefungTrenntDieAnbieter:
    def _pruefe(self, monkeypatch, openrouter_modelle, panel_routen):
        import io
        import urllib.request

        from routes_settings import check_models

        class FakeAntwort(io.StringIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        nutzlast = {"data": [
            {"id": m, "pricing": {"prompt": "0", "completion": "0"}}
            for m in openrouter_modelle
        ]}
        monkeypatch.setattr(urllib.request, "urlopen",
                            lambda *a, **k: FakeAntwort(json.dumps(nutzlast)))
        monkeypatch.setattr("routes_settings.verfuegbare_routen",
                            lambda timeout=10.0: panel_routen)
        return check_models()

    def test_panel_modell_wird_gegen_die_routen_geprueft(self, monkeypatch):
        """Ohne diese Trennung meldete die Pruefung jedes eingestellte
        Panel-Modell als 'nicht mehr vorhanden' — eine Falschmeldung genau an
        der Stelle, die Falschmeldungen aufdecken soll."""
        update_settings(SettingsUpdate(llm_model="routingpanel:vision"))
        ergebnis = self._pruefe(monkeypatch, [], ["vision"])
        eintrag = ergebnis["eingestellte_modelle"]["llm_model"]
        assert eintrag["anbieter"] == "routingpanel"
        assert eintrag["vorhanden"] is True

    def test_abgeschaltete_route_wird_gemeldet(self, monkeypatch):
        update_settings(SettingsUpdate(llm_model="routingpanel:geloescht"))
        ergebnis = self._pruefe(monkeypatch, [], ["vision"])
        assert ergebnis["eingestellte_modelle"]["llm_model"]["vorhanden"] is False

    def test_openrouter_modell_wird_weiterhin_dort_geprueft(self, monkeypatch):
        update_settings(SettingsUpdate(llm_model="google/gemini-3.7-flash"))
        ergebnis = self._pruefe(monkeypatch, ["google/gemini-3.7-flash"], ["vision"])
        eintrag = ergebnis["eingestellte_modelle"]["llm_model"]
        assert eintrag["anbieter"] == "openrouter"
        assert eintrag["vorhanden"] is True

    def test_die_routen_werden_mit_ausgewiesen(self, monkeypatch):
        ergebnis = self._pruefe(monkeypatch, [], ["vision", "groq"])
        assert ergebnis["routingpanel_routen"] == ["groq", "vision"]


# AENDERUNG [30.08.2026]: zweite Panel-Instanz auf dem VPS ("gateway:").
class TestGatewayImEinstellungsTab:
    def test_get_settings_meldet_den_gateway_block(self):
        antwort = get_settings()
        assert "gateway" in antwort
        for feld in ("konfiguriert", "url", "routen"):
            assert feld in antwort["gateway"]

    def test_ohne_token_ist_der_block_leer_und_die_seite_oeffnet_trotzdem(self):
        gateway = get_settings()["gateway"]
        assert gateway["konfiguriert"] is False
        assert gateway["routen"] == []

    def test_gateway_routen_kommen_mit_praefix(self, monkeypatch):
        monkeypatch.setenv("LLM_GATEWAY_TOKEN", "rp_test")
        monkeypatch.setattr("routes_settings.verfuegbare_gateway_routen",
                            lambda timeout=10.0: ["standard", "vision"])
        routen = get_settings()["gateway"]["routen"]
        assert [r["id"] for r in routen] == ["gateway:standard", "gateway:vision"]
        assert [r["route"] for r in routen] == ["standard", "vision"]

    def test_eine_gateway_route_ist_speicherbar(self):
        update_settings(SettingsUpdate(llm_model="gateway:standard"))
        assert get_settings()["settings"]["llm_model"] == "gateway:standard"
        # aufraeumen, damit andere Tests nicht mit einer Panel-Route starten
        update_settings(SettingsUpdate(llm_model="google/gemini-3.7-flash"))
