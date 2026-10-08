"""
Author: rahn
Datum: 27.08.2026
Version: 1.0
Beschreibung: Tests fuer den Rueckfall auf einen direkten Modellaufruf, wenn
              crawl4ais gestueckelte Extraktionsstrategie nichts findet.
"""
# AENDERUNG [27.08.2026]: Neue Datei.
# Gemessen an changeoftone.coffee/responsibility-report — einer Seite mit
# einer Lot-Tabelle von 60 Zeilen im Markdown (63 KB):
#
#   crawl4ai-Strategie, sechs Laeufe :  0, 0, 0, 0, 2, 13 Lots
#   direkter Modellaufruf, vier Laeufe: 60, 60, 60, 57 Lots
#
# Gleiche Seite, gleiches Modell (per x-rp-model als Groq/gpt-oss-120b
# belegt), gleiche Anweisung. Die Strategie stueckelt den Text; eine Tabelle
# ohne ihre Kopfzeile ist fuer das Modell keine Tabelle mehr, und es meldet
# "has_lot_data: false".
#
# Der Rueckfall muss eng bleiben: auf bildbasierten Seiten liefern BEIDE
# Textwege null, dort uebernimmt die Vision-Stufe. Ein Aufruf je leerer Seite
# waere reine Kostenvermehrung.

import asyncio

import pytest

from llm_direktextraktion import (
    MAX_ZEICHEN,
    MIN_ZEICHEN,
    extrahiere_direkt,
    lohnt_direktversuch,
)


class TestWannDerRueckfallGreift:
    def test_bei_genug_text_wird_immer_versucht(self):
        """Zwei Anlaeufe scheiterten an einer Schwelle auf die bisherige
        Lot-Zahl: erst "nur wenn nichts gefunden" (Strategie lieferte 12,
        Direktweg 60), dann "nur unter 25" (Strategie lieferte 25,
        Direktweg 60). Ihre Ausbeute sagt nichts darueber, wieviel die Seite
        hergibt."""
        assert lohnt_direktversuch("x" * 50_000) is True

    @pytest.mark.parametrize("markdown", [None, "", "kurz"])
    def test_ohne_nennenswerten_text_nicht(self, markdown):
        """Eine leere Shop-Seite hat unter 2 KB — dort ist keine Lot-Tabelle
        zu erwarten, der Aufruf waere verschenkt."""
        assert lohnt_direktversuch(markdown) is False

    def test_die_untergrenze_liegt_unter_einer_echten_berichtsseite(self):
        """Die gemessene Seite hat 63 KB; die Grenze darf sie nicht
        aussperren."""
        assert MIN_ZEICHEN < 63_000

    def test_sehr_lange_seiten_werden_ausgelassen(self):
        """Sonst sprengt der Aufruf das Kontextfenster und scheitert teuer."""
        assert lohnt_direktversuch("x" * (MAX_ZEICHEN + 1)) is False

    def test_genau_an_der_untergrenze(self):
        assert lohnt_direktversuch("x" * MIN_ZEICHEN) is True


class _Lot:
    """Minimaler Ersatz fuer CoffeeLot."""

    def __init__(self, **felder):
        self.__dict__.update(felder)

    @classmethod
    def model_validate(cls, d):
        if not d.get("coffee_name"):
            raise ValueError("kein Name")
        return cls(**d)


# AENDERUNG [19.09.2026]: BH-18 — Vertrag der echten Konverter
# (lot_model_to_dict, _importer_lot_to_dict): page_year als viertes Argument.
def _wandler(lot, url, name, page_year=None):
    return {"coffee_name": lot.coffee_name, "source_url": url, "roaster_name": name,
            "report_year": getattr(lot, "report_year", None) or page_year}


def _mit_antwort(monkeypatch, inhalt):
    import litellm

    async def fake(*a, **k):
        return type("R", (), {"choices": [
            type("C", (), {"message": type("M", (), {"content": inhalt})()})()
        ]})()

    monkeypatch.setattr(litellm, "acompletion", fake)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")


def _lauf(monkeypatch, inhalt):
    _mit_antwort(monkeypatch, inhalt)
    return asyncio.run(extrahiere_direkt(
        "x" * 10_000, "https://x.de/bericht", "Testroester", _wandler, _Lot))


class TestDieAuswertung:
    def test_lots_aus_einem_objekt_mit_lots_schluessel(self, monkeypatch):
        lots = _lauf(monkeypatch, '{"lots": [{"coffee_name": "Huila"}, '
                                  '{"coffee_name": "Sidamo"}]}')
        assert [l["coffee_name"] for l in lots] == ["Huila", "Sidamo"]

    def test_lots_als_blosse_liste(self, monkeypatch):
        lots = _lauf(monkeypatch, '[{"coffee_name": "Huila"}]')
        assert len(lots) == 1

    def test_einzelnes_objekt(self, monkeypatch):
        assert len(_lauf(monkeypatch, '{"coffee_name": "Huila"}')) == 1

    def test_ein_unbrauchbarer_eintrag_nimmt_die_uebrigen_nicht_mit(self, monkeypatch):
        """Sonst kostet ein einziger Ausreisser die ganze Seite."""
        lots = _lauf(monkeypatch, '{"lots": [{"coffee_name": "Huila"}, '
                                  '{"kein_name": true}, {"coffee_name": "Kenia"}]}')
        assert [l["coffee_name"] for l in lots] == ["Huila", "Kenia"]

    def test_unbrauchbare_antwort_liefert_leer(self, monkeypatch):
        assert _lauf(monkeypatch, "kein json") == []

    def test_leere_antwort_liefert_leer(self, monkeypatch):
        assert _lauf(monkeypatch, "") == []


class TestDerRueckfallDarfNieSchaden:
    def test_ein_fehler_liefert_leer_statt_zu_werfen(self, monkeypatch):
        """Der Aufrufer soll durch den Versuch nie schlechter dastehen als
        ohne ihn — sonst reisst der Rueckfall eine Seite mit, die vorher
        wenigstens nichts kostete."""
        import litellm

        async def wirft(*a, **k):
            raise RuntimeError("Anbieter weg")

        monkeypatch.setattr(litellm, "acompletion", wirft)
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
        ergebnis = asyncio.run(extrahiere_direkt(
            "x" * 10_000, "https://x.de", "T", _wandler, _Lot))
        assert ergebnis == []

    def test_fehlender_schluessel_wirft_nicht(self, monkeypatch):
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
        monkeypatch.delenv("ROUTINGPANEL_TOKEN", raising=False)
        ergebnis = asyncio.run(extrahiere_direkt(
            "x" * 10_000, "https://x.de", "T", _wandler, _Lot))
        assert ergebnis == []


class TestDieVerdrahtung:
    """Ohne sie nuetzt der Rueckfall nichts."""

    def test_crawl_single_page_ruft_ihn_auf(self):
        import ast
        import inspect
        import textwrap

        import llm_crawl

        baum = ast.parse(textwrap.dedent(inspect.getsource(llm_crawl._crawl_single_page)))
        namen = {k.func.id for k in ast.walk(baum)
                 if isinstance(k, ast.Call) and isinstance(k.func, ast.Name)}
        assert {"lohnt_direktversuch", "extrahiere_direkt"} <= namen, (
            "Der Rueckfall ist nicht mehr verdrahtet"
        )


# AENDERUNG [19.09.2026]: BH-35 — der Direktweg nutzt das Modell, mit dem die
# Domain gerade funktioniert, nicht stets das Vorgabemodell.
def test_uebergebenes_modell_wird_verwendet(monkeypatch):
    import litellm

    gesehen = {}

    async def fake(*a, **k):
        gesehen["model"] = k.get("model")
        return type("R", (), {"choices": [
            type("C", (), {"message": type("M", (), {"content": "[]"})()})()
        ]})()

    monkeypatch.setattr(litellm, "acompletion", fake)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    asyncio.run(extrahiere_direkt("x" * 10_000, "https://x.de/b", "R", _wandler, _Lot,
                                  modell="openai/ausweich-modell"))
    assert "ausweich-modell" in gesehen["model"]
