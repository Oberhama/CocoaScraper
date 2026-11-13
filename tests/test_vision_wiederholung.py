"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests fuer den Wiederholversuch des Vision-Aufrufs bei
              voruebergehenden Anbieterfehlern.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Im Vollcrawl vom 26.08.2026 gingen 17 Bildseiten allein an HTTP 504 (16x)
# und 429 (1x) verloren — Zeitueberschreitungen und Drosselung beim Anbieter,
# also Zustaende, die beim naechsten Versuch meist weg sind. Der Textpfad
# kennt eine solche Behandlung laengst (llm_crawl_errors); der Bildpfad gab
# beim ersten Fehlschlag auf.
#
# Die Abgrenzung ist der eigentliche Punkt: ein 400 (fehlerhafte Anfrage)
# oder 403 wuerde beim Wiederholen genauso scheitern und nur Zeit kosten.

import asyncio

import pytest

from llm_crawl_errors import _ist_voruebergehender_fehler


class _Fehler(Exception):
    def __init__(self, text="", status_code=None):
        super().__init__(text)
        if status_code is not None:
            self.status_code = status_code


class TestErkennung:
    @pytest.mark.parametrize("code", [429, 500, 502, 503, 504])
    def test_voruebergehende_statuscodes(self, code):
        assert _ist_voruebergehender_fehler(_Fehler(status_code=code)) is True

    @pytest.mark.parametrize("code", [400, 401, 403, 404, 413])
    def test_dauerhafte_statuscodes_nicht(self, code):
        """Ein zweiter Versuch scheitert genauso und kostet nur Zeit."""
        assert _ist_voruebergehender_fehler(_Fehler(status_code=code)) is False

    def test_der_gemessene_504_text(self):
        """Wortlaut aus dem Lauf vom 26.08.2026."""
        text = ('litellm.APIError: OpenAIException - Invalid response received '
                'from openrouter: {"error":{"message":"The operation was '
                'aborted","code":504}}')
        assert _ist_voruebergehender_fehler(_Fehler(text)) is True

    def test_der_gemessene_429_text(self):
        text = ('litellm.RateLimitError: OpenrouterException - {"error":'
                '{"message":"Provider returned error","code":429,"metadata":'
                '{"raw":"google/gemini-3.7-flash is temporarily rate-limited"')
        assert _ist_voruebergehender_fehler(_Fehler(text)) is True

    def test_der_gemessene_max_tokens_fehler_NICHT(self):
        """Der haeufigste Fehler des Laufs war ein 400 — dauerhaft, solange
        das Ziel dasselbe bleibt. Wiederholen wuerde nichts bringen."""
        text = ("litellm.BadRequestError: OpenAIException - openai error: "
                "Unsupported parameter: 'max_tokens' is not supported with "
                "this model. Use 'max_completion_tokens' instead.")
        assert _ist_voruebergehender_fehler(_Fehler(text)) is False

    def test_der_gemessene_413_NICHT(self):
        text = ("Error code: 413 - {'statusCode': 413, 'code': "
                "'FST_ERR_CTP_BODY_TOO_LARGE'}")
        assert _ist_voruebergehender_fehler(_Fehler(text)) is False

    def test_ohne_fehler(self):
        assert _ist_voruebergehender_fehler(None) is False


class TestWiederholungImVisionAufruf:
    """Geprueft wird das VERHALTEN des Aufrufs, nicht nur die Erkennung."""

    @pytest.fixture(autouse=True)
    def _schnell(self, monkeypatch):
        import vision_llm_call

        monkeypatch.setattr(vision_llm_call, "VISION_WARTEZEIT_S", 0.0)
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")

    def _aufruf(self, monkeypatch, antworten):
        """antworten: Liste aus Exception oder Inhalt-String."""
        import litellm

        import vision_llm_call

        versuche = {"n": 0}

        async def fake(*a, **k):
            i = versuche["n"]
            versuche["n"] += 1
            wert = antworten[min(i, len(antworten) - 1)]
            if isinstance(wert, Exception):
                raise wert
            return type("R", (), {"choices": [
                type("C", (), {"message": type("M", (), {"content": wert})()})()
            ]})()

        monkeypatch.setattr(litellm, "acompletion", fake)
        lots = asyncio.run(vision_llm_call._call_vision_llm(
            ["data:image/png;base64,AAA"], "https://x.de/seite"))
        return lots, versuche["n"]

    def test_voruebergehender_fehler_wird_wiederholt(self, monkeypatch):
        lots, versuche = self._aufruf(monkeypatch, [
            _Fehler("The operation was aborted", status_code=504),
            # AENDERUNG [15.10.2026]: Gueltiger Cocoa-Datensatz im Vision-Schema.
            '{"lots": [{"coffee_name": "Huila", "origin_country": "Colombia", '
            '"product_source_types": ["cooperative"], "bean_source_countries": ["Colombia"]}]}',
        ])
        assert versuche == 2, "Der zweite Versuch fand nicht statt"
        assert len(lots) == 1, "Das Ergebnis des zweiten Versuchs ging verloren"

    def test_dauerhafter_fehler_wird_NICHT_wiederholt(self, monkeypatch):
        lots, versuche = self._aufruf(monkeypatch, [
            _Fehler("Unsupported parameter: 'max_tokens'", status_code=400)])
        assert versuche == 1, "Ein aussichtsloser Versuch wurde wiederholt"
        assert lots == []

    def test_nach_zwei_fehlschlaegen_wird_aufgegeben(self, monkeypatch):
        from database import get_db

        with get_db() as conn:
            conn.execute("DELETE FROM error_log")
        lots, versuche = self._aufruf(monkeypatch, [
            _Fehler("The operation was aborted", status_code=504)])
        assert versuche == 2
        assert lots == []
        with get_db() as conn:
            zeilen = conn.execute(
                "SELECT message FROM error_log WHERE error_type='vision_llm_error'"
            ).fetchall()
        assert zeilen, "Der endgueltige Fehlschlag wurde nicht protokolliert"
        assert "Versuchen" in zeilen[0][0], (
            "Die Meldung sollte erkennen lassen, dass wiederholt wurde"
        )

    def test_erfolg_beim_ersten_versuch_ruft_nur_einmal(self, monkeypatch):
        lots, versuche = self._aufruf(monkeypatch, [
            '{"lots": [{"coffee_name": "Huila", "origin_country": "Colombia", '
            '"product_source_types": ["cooperative"], "bean_source_countries": ["Colombia"]}]}'])
        assert versuche == 1
        assert len(lots) == 1


class TestDieAbwaegungStehtAlsKonstanteDa:
    """Ausserhalb von TestWiederholungImVisionAufruf: dessen Fixture setzt die
    Wartezeit auf 0, um die Tests schnell zu halten — ein Test der Konstanten
    haette darin seinen eigenen Gegenstand veraendert."""

    def test_versuche_und_wartezeit_sind_benannt(self):
        """Eine hartkodierte 2 waere beim naechsten Anpassen sofort
        auseinandergelaufen — und zwei Versuche sind eine Abwaegung, kein
        Naturgesetz: mehr wuerde bei einer laenger gestoerten Route den
        ganzen Crawl ausbremsen."""
        import vision_llm_call

        assert vision_llm_call.VISION_VERSUCHE >= 2
        assert vision_llm_call.VISION_WARTEZEIT_S > 0

    def test_der_aufruf_nutzt_die_konstanten(self):
        import ast
        import inspect
        import textwrap

        import vision_llm_call

        # AENDERUNG [19.09.2026]: BH-32 — die Wiederholung je Modell steckt
        # jetzt in _frage_modell; _call_vision_llm waehlt nur die Modelle.
        baum = ast.parse(textwrap.dedent(
            inspect.getsource(vision_llm_call._frage_modell)))
        namen = {k.id for k in ast.walk(baum) if isinstance(k, ast.Name)}
        assert {"VISION_VERSUCHE", "VISION_WARTEZEIT_S"} <= namen
