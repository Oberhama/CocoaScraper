"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests fuer die Vorabpruefung des eingestellten Modells vor
              einem langen Lauf.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Der Lauf vom 26.08.2026: eingestellt war 'routingpanel:free@mix'. Die Route
# wurde waehrend des Laufs aus dem Panel genommen. Ab da beantwortete das
# Panel JEDE Extraktion mit 403 "route not allowed" — der Crawl lief weiter,
# markierte Domains als erledigt und meldete null Fehler. Vier Domains waren
# verloren, bevor es auffiel.
#
# Geprueft wurde bis dahin nur, ob ein SCHLUESSEL vorliegt. Dass die Route
# ueberhaupt noch existiert, hat niemand gefragt — dieselbe Lektion wie beim
# Modellkatalog, wo elf von neunzehn Eintraegen verschwunden waren: was
# ausserhalb verwaltet wird, veraltet.

import pytest

from provider_routing import pruefe_modell


@pytest.fixture
def mit_schluesseln(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("ROUTINGPANEL_TOKEN", "rp-test")
    monkeypatch.delenv("ROUTINGPANEL_URL", raising=False)


# AENDERUNG [30.08.2026]: _routen_abfragen traegt jetzt basis_url und token
# als Parameter (gemeinsame Abfrage fuer lokales und VPS-Panel).
def _routen(monkeypatch, liste):
    monkeypatch.setattr("provider_routing._routen_abfragen",
                        lambda basis, token, timeout: liste)


def _panel_weg(monkeypatch, fehler="Connection refused"):
    def wirft(basis, token, timeout):
        raise OSError(fehler)

    monkeypatch.setattr("provider_routing._routen_abfragen", wirft)


class TestFehlenderSchluessel:
    def test_ohne_openrouter_schluessel(self, monkeypatch):
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
        assert "OPENROUTER_API_KEY" in pruefe_modell("google/gemini-3.7-flash")

    def test_ohne_panel_token(self, monkeypatch):
        monkeypatch.delenv("ROUTINGPANEL_TOKEN", raising=False)
        assert "ROUTINGPANEL_TOKEN" in pruefe_modell("routingpanel:vision")


class TestOpenRouterModelleWerdenNichtUeberDasNetzGeprueft:
    def test_gueltiges_modell_ist_sofort_in_ordnung(self, mit_schluesseln, monkeypatch):
        """Ein zweiter Netzaufruf vor jedem Lauf waere Aufwand ohne neuen
        Erkenntniswert — dafuer gibt es den Katalogabgleich auf Knopfdruck."""
        def darf_nicht(*args, **kwargs):
            raise AssertionError("Panel wurde fuer ein OpenRouter-Modell befragt")

        monkeypatch.setattr("provider_routing._routen_abfragen", darf_nicht)
        assert pruefe_modell("google/gemini-3.7-flash") is None


class TestPanelRouteWirdGegenDieListeGehalten:
    def test_vorhandene_route_ist_in_ordnung(self, mit_schluesseln, monkeypatch):
        _routen(monkeypatch, ["vision", "groq"])
        assert pruefe_modell("routingpanel:vision") is None

    def test_entfernte_route_wird_gemeldet(self, mit_schluesseln, monkeypatch):
        """Genau der Fall vom 26.08.2026."""
        _routen(monkeypatch, ["vision", "groq"])
        meldung = pruefe_modell("routingpanel:free@mix")
        assert meldung is not None
        assert "free@mix" in meldung

    def test_die_meldung_nennt_die_verfuegbaren_routen(self, mit_schluesseln, monkeypatch):
        """Sonst weiss der Nutzer, dass etwas fehlt, aber nicht was er
        stattdessen waehlen kann."""
        _routen(monkeypatch, ["vision", "groq"])
        meldung = pruefe_modell("routingpanel:free@mix")
        assert "vision" in meldung and "groq" in meldung

    def test_leere_routenliste_wird_verstaendlich_gemeldet(self, mit_schluesseln, monkeypatch):
        _routen(monkeypatch, [])
        assert "keine" in pruefe_modell("routingpanel:vision")


class TestNichtErreichbaresPanelIstEtwasAnderes:
    """Betriebsproblem und Konfigurationsfrage verlangen verschiedene
    Antworten — eine gemeinsame leere Liste haette beides vermengt."""

    def test_meldung_nennt_die_adresse(self, mit_schluesseln, monkeypatch):
        _panel_weg(monkeypatch)
        meldung = pruefe_modell("routingpanel:vision")
        assert "nicht erreichbar" in meldung
        assert "127.0.0.1:8080" in meldung

    def test_meldung_unterscheidet_sich_von_der_entfernten_route(self, mit_schluesseln,
                                                                 monkeypatch):
        _panel_weg(monkeypatch)
        weg = pruefe_modell("routingpanel:vision")
        _routen(monkeypatch, ["groq"])
        fehlt = pruefe_modell("routingpanel:vision")
        assert weg != fehlt
        assert "freigegeben" in fehlt

    def test_verfuegbare_routen_bleibt_ohne_panel_benutzbar(self, mit_schluesseln, monkeypatch):
        """Der Einstellungs-Tab soll sich auch ohne Panel oeffnen lassen."""
        from provider_routing import verfuegbare_routen

        _panel_weg(monkeypatch)
        assert verfuegbare_routen() == []


class TestDieLaeufePruefenVorDemStart:
    """Ohne diese Verdrahtung nuetzt die Pruefung nichts."""

    @pytest.mark.parametrize("modul,funktion", [
        ("scraper_lauf", "crawl_all_roasters_llm"),
        ("importer_lauf", "crawl_all_importers_llm"),
        ("llm_exporter_research", "research_all_exporters"),
    ])
    def test_jeder_einstieg_ruft_die_pruefung(self, modul, funktion):
        import ast
        import importlib
        import inspect
        import textwrap

        m = importlib.import_module(modul)
        baum = ast.parse(textwrap.dedent(inspect.getsource(getattr(m, funktion))))
        aufrufe = {
            k.func.id for k in ast.walk(baum)
            if isinstance(k, ast.Call) and isinstance(k.func, ast.Name)
        }
        assert "pruefe_modell" in aufrufe, (
            f"{modul}.{funktion} startet ohne Vorabpruefung des Modells"
        )

    def test_der_roaster_crawl_bricht_mit_der_meldung_ab(self, monkeypatch):
        import asyncio

        import scraper_lauf

        monkeypatch.setattr(scraper_lauf, "pruefe_modell",
                            lambda m: "Route 'free@mix' ist nicht freigegeben.")
        ergebnis = asyncio.run(scraper_lauf.crawl_all_roasters_llm())
        assert ergebnis["domains_crawled"] == 0
        assert "free@mix" in ergebnis["error"]

    def test_das_vision_modell_bricht_den_lauf_NICHT_ab(self, monkeypatch):
        """Ohne Bildpfad bleibt der Textpfad brauchbar — der Lauf soll
        weiterlaufen, der Ausfall aber EINMAL deutlich im Fehler-Log stehen
        statt siebzehnmal Seite fuer Seite.
        """
        import asyncio

        import scraper_lauf
        from database import get_db

        with get_db() as conn:
            conn.execute("DELETE FROM error_log WHERE error_type = 'vision_modell_unbrauchbar'")

        def nur_vision_kaputt(modell):
            return "Route 'vision' ist nicht freigegeben." if "vision" in modell else None

        monkeypatch.setattr(scraper_lauf, "pruefe_modell", nur_vision_kaputt)
        monkeypatch.setattr(scraper_lauf, "_get_vision_model", lambda: "routingpanel:vision")
        ergebnis = asyncio.run(scraper_lauf.crawl_all_roasters_llm())

        assert "error" not in ergebnis or "vision" not in str(ergebnis.get("error", ""))
        with get_db() as conn:
            treffer = conn.execute(
                "SELECT COUNT(*) FROM error_log WHERE error_type = 'vision_modell_unbrauchbar'"
            ).fetchone()[0]
        assert treffer == 1, "Der Vision-Ausfall wurde nicht vorab protokolliert"
