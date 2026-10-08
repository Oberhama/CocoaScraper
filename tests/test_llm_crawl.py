"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Regressionstests fuer llm_crawl — 429-Erkennung und der
              doppelte Crawl im Ausnahmepfad (F-13 des Fix-Plans).
              Neue Datei; das Modul hatte zuvor 6 % Abdeckung.
"""
# AENDERUNG [25.08.2026]: Neue Datei zu F-13.

import asyncio

import pytest

# AENDERUNG [25.08.2026]: F-56 — die Fehlererkennung liegt jetzt in
# llm_crawl_errors.py; _parse_crawl_result bleibt in llm_crawl.
from llm_crawl_errors import _is_rate_limit_error


class _FakeResult:
    """Minimaler Ersatz fuer ein Crawl4AI-Ergebnisobjekt."""

    def __init__(self, success=True, extracted_content=None, error_message=None,
                 links=None, html=""):
        self.success = success
        self.extracted_content = extracted_content
        self.error_message = error_message
        self.links = links or {}
        self.html = html


# ── F-13: 429-Erkennung ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "inhalt",
    [
        '[{"coffee_name":"Geisha","volume_kg":4290,"price_fob":8.5}]',
        '[{"altitude_masl": 1429}]',
        '[{"ico_number": "12/4290/1"}]',
        '[{"volume_kg": 429}]',
    ],
)
def test_ziffernfolge_429_in_nutzdaten_ist_kein_rate_limit(inhalt):
    """Root Cause: "429" wurde im JSON-ERGEBNIS gesucht, nicht in einer
    Fehlermeldung. Jede Zahl mit dieser Ziffernfolge loeste einen falschen
    Alarm aus — ein korrektes Fallback-Ergebnis wurde dann verworfen und bis
    zu drei weitere Modelle unnoetig angefragt."""
    assert _is_rate_limit_error(_FakeResult(extracted_content=inhalt)) is False


@pytest.mark.parametrize(
    "meldung",
    [
        "HTTP 429 Too Many Requests",
        "status_code=429",
        "Error code: 429 - rate limit exceeded",
        "RateLimitError: quota exceeded",
        "resource_exhausted",
    ],
)
def test_echte_rate_limit_meldungen_werden_erkannt(meldung):
    assert _is_rate_limit_error(_FakeResult(success=False, error_message=meldung)) is True


def test_rate_limit_aus_ausnahme_wird_erkannt():
    assert _is_rate_limit_error(error=Exception("HTTP 429 Too Many Requests")) is True
    assert _is_rate_limit_error(error=Exception("Connection reset")) is False


def test_eindeutige_phrase_im_inhalt_zaehlt_weiterhin():
    """Eine durchgereichte Fehlermeldung im Inhalt bleibt erkennbar —
    im Gegensatz zum nackten Statuscode kann 'rate limit' dort nicht aus
    Lot-Daten stammen."""
    result = _FakeResult(extracted_content='[{"error": true, "content": "rate limit"}]')
    assert _is_rate_limit_error(result) is True


def test_leeres_ergebnis_ist_kein_rate_limit():
    assert _is_rate_limit_error(_FakeResult()) is False
    assert _is_rate_limit_error() is False


# ── F-13: kein doppelter Crawl mehr ─────────────────────────────────────────


def test_parsing_ist_eine_eigene_funktion():
    """Der Ausnahmepfad muss das vorliegende Ergebnis parsen koennen, ohne
    _crawl_single_page erneut aufzurufen (vorher: Seite zweimal geladen und
    zweimal durch das LLM geschickt)."""
    import inspect

    import llm_crawl

    assert hasattr(llm_crawl, "_parse_crawl_result")
    quelle = inspect.getsource(llm_crawl._crawl_single_page)
    # Genau ein Vorkommen = nur die eigene def-Zeile, kein Selbstaufruf.
    assert quelle.count("_crawl_single_page(") == 1, (
        "rekursiver Aufruf noch vorhanden — doppelter Crawl nicht behoben"
    )
    assert "_parse_crawl_result(" in quelle


def test_parse_crawl_result_liefert_lots():
    from llm_crawl import _parse_crawl_result
    from llm_validation import CoffeeLot, CoffeeLotList, lot_model_to_dict

    result = _FakeResult(
        extracted_content=(
            '[{"lots": [{"coffee_name": "Huila", "origin_country": "Colombia",'
            ' "price_fob": 6.5}], "page_type": "transparency_report",'
            ' "has_lot_data": true, "report_year": 2024}]'
        ),
        links={"internal": [{"href": "https://example.com/a"}]},
        html="<html></html>",
    )
    lots, links, html = asyncio.run(
        _parse_crawl_result(
            result, "https://example.com/bericht", "Testroester",
            CoffeeLot, CoffeeLotList, lot_model_to_dict, 20,
        )
    )
    assert len(lots) == 1
    assert lots[0]["coffee_name"] == "Huila"
    assert lots[0]["price_fob"] == 6.5
    assert lots[0]["report_year"] == 2024
    assert links["internal"][0]["href"] == "https://example.com/a"
    assert html == "<html></html>"


def test_parse_crawl_result_erkennt_llm_fehlerobjekt():
    """Crawl4AI verpackt LiteLLM-Fehler als {"error": true, "tags": [...]}."""
    from llm_crawl import _parse_crawl_result
    from llm_validation import CoffeeLot, CoffeeLotList, lot_model_to_dict

    result = _FakeResult(
        extracted_content='[{"error": true, "tags": ["error"], "content": "boom"}]'
    )
    lots, links, html = asyncio.run(
        _parse_crawl_result(
            result, "https://example.com/x", "Testroester",
            CoffeeLot, CoffeeLotList, lot_model_to_dict, 0,
        )
    )
    assert lots == []
