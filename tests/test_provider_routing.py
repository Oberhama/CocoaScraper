"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests fuer die Anbieter-Aufloesung — OpenRouter als Vorgabe,
              RoutingPanel als zusaetzlicher Weg.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Bis zur Einfuehrung von provider_routing.py setzten FUENF Stellen jeweils
# selbst das Praefix "openrouter/" und reichten OPENROUTER_API_KEY durch. Ein
# zweiter Anbieter waere an jeder einzeln nachzuziehen gewesen — dieselbe
# Vervielfaeltigung, die bei den Zaehlern dreimal zum selben Fehler gefuehrt
# hat. Diese Tests halten fest, dass es nur noch EINE Stelle gibt und dass der
# bestehende Weg dabei unveraendert bleibt.

import ast
import inspect
import re
import textwrap

import pytest

import provider_routing
from provider_routing import (
    GATEWAY_PRAEFIX,
    ROUTINGPANEL_PRAEFIX,
    gateway_url,
    gateway_verfuegbar,
    ist_gateway_modell,
    ist_routingpanel_modell,
    litellm_argumente,
    loese_modell_auf,
    route_aus_modell,
    routingpanel_url,
    routingpanel_verfuegbar,
    verfuegbare_gateway_routen,
    verfuegbare_routen,
)


@pytest.fixture
def mit_schluesseln(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("ROUTINGPANEL_TOKEN", "rp-test")
    monkeypatch.delenv("ROUTINGPANEL_URL", raising=False)


class TestErkennung:
    @pytest.mark.parametrize("modell,erwartet", [
        ("routingpanel:vision", True),
        ("routingpanel:free@mix", True),
        ("google/gemini-3.7-flash", False),
        ("openrouter/google/gemini-3.7-flash", False),
        ("", False),
        (None, False),
    ])
    def test_praefix_entscheidet(self, modell, erwartet):
        assert ist_routingpanel_modell(modell) is erwartet

    def test_routenname_ohne_praefix(self):
        assert route_aus_modell("routingpanel:vision") == "vision"

    def test_fremdes_modell_bleibt_unveraendert(self):
        assert route_aus_modell("google/gemini-3.7-flash") == "google/gemini-3.7-flash"

    def test_route_darf_einen_doppelpunkt_enthalten(self):
        """Panel-Routen duerfen ':' tragen — nur das ERSTE Praefix faellt weg."""
        assert route_aus_modell("routingpanel:free:mix") == "free:mix"


class TestOpenRouterBleibtDieVorgabe:
    def test_ohne_praefix_geht_es_an_openrouter(self, mit_schluesseln):
        a = loese_modell_auf("google/gemini-3.7-flash")
        assert a.anbieter == "openrouter"
        assert a.litellm_modell == "openrouter/google/gemini-3.7-flash"
        assert a.api_base is None
        assert a.api_key == "sk-or-test"

    def test_bereits_praefigiertes_modell_wird_nicht_doppelt_praefigiert(self, mit_schluesseln):
        a = loese_modell_auf("openrouter/google/gemini-3.7-flash")
        assert a.litellm_modell == "openrouter/google/gemini-3.7-flash"
        assert a.modellname == "google/gemini-3.7-flash"

    def test_fehlender_schluessel_scheitert_sofort(self, monkeypatch):
        """Fail-Fast statt eines Aufrufs, der erst beim Anbieter mit 401 endet."""
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
        with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY"):
            loese_modell_auf("google/gemini-3.7-flash")

    def test_chat_url_zeigt_auf_openrouter(self, mit_schluesseln):
        a = loese_modell_auf("google/gemini-3.7-flash")
        assert a.chat_url == "https://openrouter.ai/api/v1/chat/completions"


class TestRoutingPanel:
    def test_route_wird_zum_openai_modell(self, mit_schluesseln):
        """LiteLLM braucht "openai/" plus api_base — sonst fragt es bei OpenAI
        selbst an, nicht beim Panel."""
        a = loese_modell_auf("routingpanel:vision")
        assert a.anbieter == "routingpanel"
        assert a.litellm_modell == "openai/vision"
        assert a.api_base == "http://127.0.0.1:8080/v1"
        assert a.api_key == "rp-test"
        assert a.modellname == "vision"

    def test_url_ist_ueberschreibbar(self, mit_schluesseln, monkeypatch):
        """Das Panel laeuft heute lokal; auf einem Server aendert sich nur die
        Umgebungsvariable, kein Code."""
        monkeypatch.setenv("ROUTINGPANEL_URL", "https://panel.example.org/v1/")
        assert routingpanel_url() == "https://panel.example.org/v1"
        assert loese_modell_auf("routingpanel:vision").api_base \
            == "https://panel.example.org/v1"

    def test_chat_url_zeigt_auf_das_panel(self, mit_schluesseln):
        assert loese_modell_auf("routingpanel:vision").chat_url \
            == "http://127.0.0.1:8080/v1/chat/completions"

    def test_ohne_token_ist_der_weg_nicht_waehlbar(self, monkeypatch):
        monkeypatch.delenv("ROUTINGPANEL_TOKEN", raising=False)
        assert routingpanel_verfuegbar() is False
        with pytest.raises(RuntimeError, match="ROUTINGPANEL_TOKEN"):
            loese_modell_auf("routingpanel:vision")

    def test_kopfzeilen_tragen_den_token(self, mit_schluesseln):
        assert loese_modell_auf("routingpanel:vision").kopfzeilen["Authorization"] \
            == "Bearer rp-test"


class TestLitellmArgumente:
    def test_openrouter_ohne_api_base(self, mit_schluesseln):
        """api_base=None behandelt LiteLLM je nach Version unterschiedlich —
        der Schluessel darf gar nicht erst auftauchen."""
        argumente = litellm_argumente("google/gemini-3.7-flash")
        assert argumente == {"model": "openrouter/google/gemini-3.7-flash",
                             "api_key": "sk-or-test"}
        assert "api_base" not in argumente

    def test_panel_mit_api_base(self, mit_schluesseln):
        assert litellm_argumente("routingpanel:vision") == {
            "model": "openai/vision",
            "api_key": "rp-test",
            "api_base": "http://127.0.0.1:8080/v1",
        }


class TestRoutenabfrage:
    def _mit_antwort(self, monkeypatch, nutzlast):
        import io
        import json
        import urllib.request

        class FakeAntwort(io.StringIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        monkeypatch.setattr(urllib.request, "urlopen",
                            lambda *a, **k: FakeAntwort(json.dumps(nutzlast)))

    def test_routen_werden_gelesen(self, mit_schluesseln, monkeypatch):
        self._mit_antwort(monkeypatch, {"data": [{"id": "vision"}, {"id": "free@mix"}]})
        assert verfuegbare_routen() == ["vision", "free@mix"]

    def test_ohne_token_keine_abfrage(self, monkeypatch):
        """Sonst liefe bei jedem Oeffnen des Einstellungs-Tabs eine sinnlose
        Anfrage ins Leere."""
        monkeypatch.delenv("ROUTINGPANEL_TOKEN", raising=False)
        import urllib.request

        def darf_nicht_aufgerufen_werden(*a, **k):
            raise AssertionError("Abfrage ohne Token")

        monkeypatch.setattr(urllib.request, "urlopen", darf_nicht_aufgerufen_werden)
        assert verfuegbare_routen() == []

    def test_nicht_erreichbares_panel_liefert_leere_liste(self, mit_schluesseln, monkeypatch):
        """Der Katalog muss ohne laufendes Panel benutzbar bleiben."""
        import urllib.request

        def wirft(*a, **k):
            raise OSError("Panel nicht erreichbar")

        monkeypatch.setattr(urllib.request, "urlopen", wirft)
        assert verfuegbare_routen() == []

    def test_eintraege_ohne_id_werden_uebersprungen(self, mit_schluesseln, monkeypatch):
        self._mit_antwort(monkeypatch, {"data": [{"id": "vision"}, {}, {"id": ""}]})
        assert verfuegbare_routen() == ["vision"]


class TestKeineStelleBautDasPraefixMehrSelbst:
    """Die eigentliche Absicherung: der Grund fuer dieses Modul war die
    fuenffache Wiederholung, nicht das Panel."""

    _DATEIEN = ("llm_config.py", "llm_review.py", "vision_llm_call.py",
                "llm_exporter_sources.py", "routes_settings.py")

    def _ohne_kommentare(self, datei):
        with open(datei, encoding="utf-8") as f:
            quelle = f.read()
        return "\n".join(re.sub(r"#.*$", "", z) for z in quelle.splitlines())

    @pytest.mark.parametrize("datei", _DATEIEN)
    def test_kein_handgebautes_openrouter_praefix(self, datei):
        assert 'f"openrouter/{' not in self._ohne_kommentare(datei), (
            f"{datei} setzt das Praefix wieder selbst statt provider_routing zu nutzen"
        )

    @pytest.mark.parametrize("datei", _DATEIEN)
    def test_kein_direkter_griff_zum_openrouter_schluessel(self, datei):
        """Der Schluesselname gehoert nur noch in den Resolver — ausser fuer die
        reine Ja/Nein-Anzeige im Einstellungs-Tab.

        Geprueft wird der SYNTAXBAUM: die Begruendungen in den Kommentaren
        nennen den Namen ausdruecklich und wuerden eine Textsuche stets
        ausloesen.
        """
        with open(datei, encoding="utf-8") as f:
            baum = ast.parse(f.read())
        for knoten in ast.walk(baum):
            if isinstance(knoten, ast.Constant) and knoten.value == "OPENROUTER_API_KEY":
                assert datei == "routes_settings.py", (
                    f"{datei} greift wieder direkt auf OPENROUTER_API_KEY zu"
                )

    def test_die_openrouter_url_steht_nur_im_resolver(self):
        """Der Modelltest schickte eine Panel-Route mit dem OpenRouter-Key an
        OpenRouter — er haette eine Route gemeldet, die es dort nicht gibt."""
        assert "openrouter.ai/api/v1/chat/completions" not in \
            self._ohne_kommentare("routes_settings.py")


class TestVorgabenSindKeineHeimlichenFallbacks:
    def test_die_panel_url_ist_benannt(self):
        """CLAUDE.md verbietet versteckte Fallback-Werte — die Vorgabe steht
        als benannte Konstante da und ist per Umgebung ueberschreibbar."""
        assert provider_routing._ROUTINGPANEL_URL_VORGABE.startswith("http")
        assert ROUTINGPANEL_PRAEFIX == "routingpanel:"
        # AENDERUNG [30.08.2026]: gilt genauso fuer das VPS-Panel — dessen
        # Vorgabe-URL muss zudem verschluesselt sein (oeffentliches Netz).
        assert provider_routing._GATEWAY_URL_VORGABE.startswith("https://")
        assert GATEWAY_PRAEFIX == "gateway:"

    def test_der_resolver_hat_keinen_stillen_schluessel_fallback(self):
        """Ein leerer Schluessel als Rueckfallwert wuerde erst beim Anbieter
        auffallen — geprueft wird der Syntaxbaum, nicht der Text."""
        baum = ast.parse(textwrap.dedent(inspect.getsource(loese_modell_auf)))
        raises = [k for k in ast.walk(baum) if isinstance(k, ast.Raise)]
        assert len(raises) >= 2, "Beide Anbieter muessen bei fehlendem Schluessel abbrechen"


# AENDERUNG [30.08.2026]: Zweite Panel-Instanz auf dem VPS (Praefix "gateway:",
# Env LLM_GATEWAY_URL/LLM_GATEWAY_TOKEN gemaess Anbindungs-Anleitung).
class TestGateway:
    @pytest.fixture
    def mit_gateway_token(self, monkeypatch):
        monkeypatch.setenv("LLM_GATEWAY_TOKEN", "rp_test")
        monkeypatch.delenv("LLM_GATEWAY_URL", raising=False)

    @pytest.mark.parametrize("modell,erwartet", [
        ("gateway:standard", True),
        ("gateway:free@mix", True),
        ("routingpanel:vision", False),
        ("google/gemini-3.7-flash", False),
        (None, False),
    ])
    def test_praefix_entscheidet(self, modell, erwartet):
        assert ist_gateway_modell(modell) is erwartet

    def test_routenname_ohne_praefix(self):
        assert route_aus_modell("gateway:standard") == "standard"

    def test_route_wird_zum_openai_modell(self, mit_gateway_token):
        a = loese_modell_auf("gateway:standard")
        assert a.anbieter == "gateway"
        assert a.litellm_modell == "openai/standard"
        assert a.api_base == "https://routingpanel.geodev.ch/v1"
        assert a.api_key == "rp_test"
        assert a.modellname == "standard"
        assert a.ist_panel is True
        assert a.ist_routingpanel is False

    def test_url_ist_ueberschreibbar(self, mit_gateway_token, monkeypatch):
        monkeypatch.setenv("LLM_GATEWAY_URL", "https://anderes.example.org/v1/")
        assert gateway_url() == "https://anderes.example.org/v1"
        assert loese_modell_auf("gateway:standard").api_base \
            == "https://anderes.example.org/v1"

    def test_chat_url_zeigt_auf_das_vps_panel(self, mit_gateway_token):
        assert loese_modell_auf("gateway:standard").chat_url \
            == "https://routingpanel.geodev.ch/v1/chat/completions"

    def test_ohne_token_ist_der_weg_nicht_waehlbar(self, monkeypatch):
        monkeypatch.delenv("LLM_GATEWAY_TOKEN", raising=False)
        assert gateway_verfuegbar() is False
        with pytest.raises(RuntimeError, match="LLM_GATEWAY_TOKEN"):
            loese_modell_auf("gateway:standard")

    def test_kopfzeilen_tragen_den_gateway_token(self, mit_gateway_token):
        assert loese_modell_auf("gateway:standard").kopfzeilen["Authorization"] \
            == "Bearer rp_test"

    def test_beide_instanzen_sind_unabhaengig(self, mit_gateway_token, monkeypatch):
        """Gateway-Token gesetzt, lokales Panel nicht — nur der eine Weg geht."""
        monkeypatch.delenv("ROUTINGPANEL_TOKEN", raising=False)
        assert loese_modell_auf("gateway:standard").anbieter == "gateway"
        with pytest.raises(RuntimeError, match="ROUTINGPANEL_TOKEN"):
            loese_modell_auf("routingpanel:vision")

    def test_litellm_argumente_mit_api_base(self, mit_gateway_token):
        assert litellm_argumente("gateway:standard") == {
            "model": "openai/standard",
            "api_key": "rp_test",
            "api_base": "https://routingpanel.geodev.ch/v1",
        }


class TestGatewayRoutenabfrage:
    def _mit_antwort(self, monkeypatch, nutzlast, gesehen):
        import io
        import json
        import urllib.request

        class FakeAntwort(io.StringIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(anfrage, timeout=None):
            gesehen.append(anfrage)
            return FakeAntwort(json.dumps(nutzlast))

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    def test_routen_kommen_vom_vps_panel_mit_gateway_token(self, monkeypatch):
        monkeypatch.setenv("LLM_GATEWAY_TOKEN", "rp_test")
        gesehen = []
        self._mit_antwort(monkeypatch, {"data": [{"id": "standard"}]}, gesehen)
        assert verfuegbare_gateway_routen() == ["standard"]
        anfrage = gesehen[0]
        assert anfrage.full_url == "https://routingpanel.geodev.ch/v1/models"
        assert anfrage.get_header("Authorization") == "Bearer rp_test"

    def test_ohne_token_keine_abfrage(self, monkeypatch):
        monkeypatch.delenv("LLM_GATEWAY_TOKEN", raising=False)
        import urllib.request

        def darf_nicht_aufgerufen_werden(*a, **k):
            raise AssertionError("Abfrage ohne Token")

        monkeypatch.setattr(urllib.request, "urlopen", darf_nicht_aufgerufen_werden)
        assert verfuegbare_gateway_routen() == []

    def test_nicht_erreichbares_panel_liefert_leere_liste(self, monkeypatch):
        monkeypatch.setenv("LLM_GATEWAY_TOKEN", "rp_test")
        import urllib.request

        def wirft(*a, **k):
            raise OSError("VPS-Panel nicht erreichbar")

        monkeypatch.setattr(urllib.request, "urlopen", wirft)
        assert verfuegbare_gateway_routen() == []


class TestVorabpruefungGateway:
    """pruefe_modell haelt eine gateway:-Route gegen die Liste des VPS-Panels."""

    def _mit_routen(self, monkeypatch, routen):
        monkeypatch.setattr(
            provider_routing, "_routen_abfragen",
            lambda basis, token, timeout: routen,
        )

    def test_freigegebene_route_ist_in_ordnung(self, monkeypatch):
        monkeypatch.setenv("LLM_GATEWAY_TOKEN", "rp_test")
        self._mit_routen(monkeypatch, ["standard", "vision"])
        assert provider_routing.pruefe_modell("gateway:standard") is None

    def test_entfernte_route_wird_benannt(self, monkeypatch):
        monkeypatch.setenv("LLM_GATEWAY_TOKEN", "rp_test")
        self._mit_routen(monkeypatch, ["vision"])
        hinweis = provider_routing.pruefe_modell("gateway:standard")
        assert "standard" in hinweis
        assert "VPS-Panel" in hinweis

    def test_nicht_erreichbares_panel_wird_benannt(self, monkeypatch):
        monkeypatch.setenv("LLM_GATEWAY_TOKEN", "rp_test")

        def wirft(basis, token, timeout):
            raise OSError("keine Verbindung")

        monkeypatch.setattr(provider_routing, "_routen_abfragen", wirft)
        hinweis = provider_routing.pruefe_modell("gateway:standard")
        assert "nicht erreichbar" in hinweis
        assert "routingpanel.geodev.ch" in hinweis

    def test_fehlender_token_wird_zuerst_gemeldet(self, monkeypatch):
        monkeypatch.delenv("LLM_GATEWAY_TOKEN", raising=False)
        hinweis = provider_routing.pruefe_modell("gateway:standard")
        assert "LLM_GATEWAY_TOKEN" in hinweis
