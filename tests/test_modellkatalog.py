"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests fuer den Modellkatalog und den Live-Abgleich gegen
              OpenRouter.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# OPENROUTER_MODELS war seit dem 06.03.2026 unveraendert. Bei der Pruefung am
# 26.08.2026 existierten ELF der neunzehn Eintraege bei OpenRouter nicht mehr.
# Das Auswahlmenue der Oberflaeche bot sie unveraendert an — genau so wurde
# llm_model auf 'openai/gpt-oss-120b:free' gestellt, ein Modell, das es nur
# noch ohne :free gibt. Jeder folgende Aufruf waere gescheitert.
#
# Die Tests hier pruefen die Form des Katalogs OHNE Netzzugriff. Der
# tatsaechliche Abgleich ist ein Endpoint auf Abruf, damit weder Tests noch
# Anwendungsstart von OpenRouter abhaengen.

import pytest

from lookup_data import OPENROUTER_MODELS


class TestKatalogForm:
    def test_katalog_ist_nicht_leer(self):
        assert OPENROUTER_MODELS

    @pytest.mark.parametrize("feld", ["id", "name", "free", "ctx"])
    def test_jeder_eintrag_hat_alle_felder(self, feld):
        fehlend = [m.get("id", "?") for m in OPENROUTER_MODELS if feld not in m]
        assert not fehlend, f"{feld} fehlt bei: {fehlend}"

    def test_kennungen_sind_eindeutig(self):
        ids = [m["id"] for m in OPENROUTER_MODELS]
        doppelt = {i for i in ids if ids.count(i) > 1}
        assert not doppelt, f"Mehrfach im Katalog: {sorted(doppelt)}"

    def test_kennungen_haben_die_form_anbieter_modell(self):
        falsch = [m["id"] for m in OPENROUTER_MODELS if "/" not in m["id"]]
        assert not falsch, f"Keine gueltige OpenRouter-Kennung: {falsch}"

    def test_free_flag_passt_zum_namenssuffix(self):
        """Ein Modell mit :free muss als gratis gefuehrt sein und umgekehrt.

        Genau diese Verwechslung fuehrte zum Ausfall: gewaehlt wurde die
        :free-Variante eines Modells, das es nur noch kostenpflichtig gibt.
        """
        for m in OPENROUTER_MODELS:
            assert m["free"] == m["id"].endswith(":free"), (
                f"{m['id']}: free={m['free']}, Suffix sagt etwas anderes"
            )

    def test_kontextgroessen_sind_plausibel(self):
        for m in OPENROUTER_MODELS:
            assert 8_000 <= m["ctx"] <= 10_000_000, f"{m['id']}: ctx={m['ctx']}"

    def test_es_gibt_kostenlose_und_kostenpflichtige(self):
        """Ohne kostenlose Modelle haette die Fallback-Rotation bei 429 nichts,
        worauf sie ausweichen koennte (llm_config._get_free_models)."""
        gratis = [m for m in OPENROUTER_MODELS if m["free"]]
        bezahlt = [m for m in OPENROUTER_MODELS if not m["free"]]
        assert len(gratis) >= 3, "Zu wenige kostenlose Modelle fuer den Fallback"
        assert bezahlt, "Kein kostenpflichtiges Modell im Katalog"

    def test_die_zurueckgezogenen_modelle_sind_raus(self):
        """Die elf Eintraege, die am 26.08.2026 nicht mehr existierten."""
        entfernt = {
            "nousresearch/hermes-3-llama-3.1-405b:free",
            "qwen/qwen3-coder:free",
            "openai/gpt-oss-120b:free",
            "qwen/qwen3-next-80b-a3b-instruct:free",
            "meta-llama/llama-3.3-70b-instruct:free",
            "stepfun/step-3.5-flash:free",
            "nvidia/nemotron-3-nano-30b-a3b:free",
            "google/gemma-3-27b-it:free",
            "mistralai/mistral-small-3.1-24b-instruct:free",
            "openai/gpt-oss-20b:free",
            "z-ai/glm-4.5-air:free",
        }
        noch_drin = {m["id"] for m in OPENROUTER_MODELS} & entfernt
        assert not noch_drin, f"Zurueckgezogene Modelle wieder im Katalog: {sorted(noch_drin)}"

    def test_der_startwert_steht_im_katalog(self):
        """Sonst bietet die Oberflaeche das Modell nicht an, mit dem sie startet."""
        from constants import DEFAULT_LLM_MODEL

        assert DEFAULT_LLM_MODEL in {m["id"] for m in OPENROUTER_MODELS}


class TestPruefEndpoint:
    """Der Endpoint selbst spricht mit OpenRouter — hier wird die Auswertung
    mit einer vorgegebenen Antwort geprueft, ohne Netz."""

    def _mit_antwort(self, monkeypatch, modelle):
        import io
        import json
        import urllib.request

        class FakeAntwort(io.StringIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(*args, **kwargs):
            return FakeAntwort(json.dumps({"data": modelle}))

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    def _gratis(self, mid):
        return {"id": mid, "pricing": {"prompt": "0", "completion": "0"}}

    def _bezahlt(self, mid):
        return {"id": mid, "pricing": {"prompt": "0.1", "completion": "0.2"}}

    def test_vollstaendiger_katalog_meldet_nichts(self, monkeypatch):
        from routes_settings import check_models

        antwort = [
            self._gratis(m["id"]) if m["free"] else self._bezahlt(m["id"])
            for m in OPENROUTER_MODELS
        ]
        self._mit_antwort(monkeypatch, antwort)
        ergebnis = check_models()
        assert ergebnis["nicht_mehr_vorhanden"] == []
        assert ergebnis["abweichende_angaben"] == []

    def test_fehlendes_modell_wird_gemeldet(self, monkeypatch):
        from routes_settings import check_models

        antwort = [
            self._gratis(m["id"]) if m["free"] else self._bezahlt(m["id"])
            for m in OPENROUTER_MODELS[1:]
        ]
        self._mit_antwort(monkeypatch, antwort)
        assert OPENROUTER_MODELS[0]["id"] in check_models()["nicht_mehr_vorhanden"]

    def test_verlorene_gratisstufe_wird_gemeldet(self, monkeypatch):
        """Der reale Fall: das Modell existiert, aber nicht mehr kostenlos."""
        from routes_settings import check_models

        gratis_modell = next(m for m in OPENROUTER_MODELS if m["free"])
        antwort = []
        for m in OPENROUTER_MODELS:
            antwort.append(self._bezahlt(m["id"]) if m["id"] == gratis_modell["id"]
                           else (self._gratis(m["id"]) if m["free"]
                                 else self._bezahlt(m["id"])))
        self._mit_antwort(monkeypatch, antwort)
        abweichend = check_models()["abweichende_angaben"]
        assert any(a["id"] == gratis_modell["id"] for a in abweichend), abweichend

    def test_eingestellte_modelle_werden_mitgeprueft(self, monkeypatch):
        """Sie muessen nicht aus dem Katalog stammen (custom_models) und
        koennen ebenso veralten."""
        from routes_settings import check_models

        self._mit_antwort(monkeypatch, [self._gratis("irgendwas/anderes")])
        ergebnis = check_models()
        assert "eingestellte_modelle" in ergebnis
        for eintrag in ergebnis["eingestellte_modelle"].values():
            assert "vorhanden" in eintrag

    def test_netzfehler_gibt_eine_verstaendliche_meldung(self, monkeypatch):
        import urllib.request

        from fastapi import HTTPException

        from routes_settings import check_models

        def fake_urlopen(*a, **k):
            raise OSError("Keine Verbindung")

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
        with pytest.raises(HTTPException) as fehler:
            check_models()
        assert fehler.value.status_code == 500
        assert "OpenRouter" in fehler.value.detail
