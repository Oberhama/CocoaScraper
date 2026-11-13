"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-32 — der Bildpfad wechselt bei unbrauchbarem
              Modell, weicht auf max_completion_tokens aus und meldet
              abgeschnittene Antworten.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-32 des Fix-Plans vom 19.09.2026.
# Root Cause: vision_llm_call versuchte zweimal DASSELBE Modell. Im error_log
# stehen 148 vision_llm_error, davon 56x "Unsupported parameter: 'max_tokens'
# ... Use 'max_completion_tokens' instead" — ein unpassendes Ziel legte den
# Hauptdatenweg lahm. Abgeschnittene Antworten (finish_reason "length")
# fielen gar nicht auf.

import asyncio
import json

import vision_llm_call

# AENDERUNG [15.10.2026]: Testantwort enthaelt die jetzt erforderliche Cocoa-Quelle.
_ANTWORT = {"lots": [{
    "coffee_name": "Huila",
    "origin_country": "Colombia",
    "product_source_types": ["cooperative"],
    "bean_source_countries": ["Colombia"],
}]}


def _antwort(finish_reason="stop"):
    class Msg:
        content = json.dumps(_ANTWORT)

    class Wahl:
        message = Msg()

    Wahl.finish_reason = finish_reason

    class Antwort:
        choices = [Wahl()]
    return Antwort()


def _vorbereiten(monkeypatch, verhalten, fallback=None):
    aufrufe = []

    async def fake(**kwargs):
        aufrufe.append(kwargs)
        return verhalten(kwargs)

    monkeypatch.setattr(vision_llm_call.litellm, "acompletion", fake)
    monkeypatch.setattr(vision_llm_call, "litellm_argumente", lambda m: {"model": m})
    monkeypatch.setattr(vision_llm_call, "_get_vision_model", lambda: "haupt")
    monkeypatch.setattr(vision_llm_call, "_get_vision_fallback_models", lambda: fallback or [])
    monkeypatch.setattr(vision_llm_call, "VISION_WARTEZEIT_S", 0)
    return aufrufe


def _lauf():
    return asyncio.run(vision_llm_call._call_vision_llm(["data:image/png;base64,AA=="],
                                                        "https://r.de/bericht"))


def test_max_tokens_fehler_wird_mit_max_completion_tokens_wiederholt(monkeypatch):
    def verhalten(kwargs):
        if "max_tokens" in kwargs:
            raise RuntimeError("Unsupported parameter: 'max_tokens' is not supported with "
                               "this model. Use 'max_completion_tokens' instead.")
        return _antwort()

    aufrufe = _vorbereiten(monkeypatch, verhalten)
    assert len(_lauf()) == 1
    assert "max_completion_tokens" in aufrufe[-1] and "max_tokens" not in aufrufe[-1]


def test_unbrauchbares_modell_wechselt_auf_fallback(monkeypatch):
    def verhalten(kwargs):
        if kwargs["model"] == "haupt":
            raise RuntimeError("NotFoundError: This model is unavailable")
        return _antwort()

    aufrufe = _vorbereiten(monkeypatch, verhalten, fallback=["ersatz"])
    assert len(_lauf()) == 1
    assert [a["model"] for a in aufrufe] == ["haupt", "ersatz"]


def test_ohne_fallback_kein_versteckter_rueckfall(monkeypatch):
    def verhalten(kwargs):
        raise RuntimeError("NotFoundError: This model is unavailable")

    aufrufe = _vorbereiten(monkeypatch, verhalten)
    assert _lauf() == []
    assert [a["model"] for a in aufrufe] == ["haupt"]


def test_abgeschnittene_antwort_wird_gemeldet(monkeypatch):
    gemeldet = []
    monkeypatch.setattr(vision_llm_call, "log_error",
                        lambda modul, typ, text, url=None: gemeldet.append(typ))
    _vorbereiten(monkeypatch, lambda kwargs: _antwort(finish_reason="length"))
    _lauf()
    assert "vision_abgeschnitten" in gemeldet
