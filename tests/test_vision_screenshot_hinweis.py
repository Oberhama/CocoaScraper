"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-20 — der Screenshot-Rueckfall der Bilderkennung
              laeuft nur auf Seiten mit Hinweis auf Herkunftsdaten.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-20 des Fix-Plans vom 19.09.2026.
# Root Cause: Die Startseite hat link_score 20 und gilt damit immer als
# relevant; mit weniger als 3 Text-Lots lief der Screenshot durch die
# Bilderkennung — auf Shop-Startseiten las sie so Produktlisten als Lots
# (qavashop.com: 19 "Lots" wie "Colombian Santa Monica 250g").

import asyncio
import base64

import llm_vision


class _Seite:
    def __init__(self, markdown: str):
        self.media = {}
        self.screenshot = base64.b64encode(b"PNG-DATEN").decode()
        self.markdown = markdown


def _lauf(monkeypatch, url: str, markdown: str) -> list[str]:
    aufrufe = []

    async def fake_vision(bilder, url_, kontext="", *, lot_cls, instruction):
        aufrufe.append(url_)
        return []

    monkeypatch.setattr(llm_vision, "_call_vision_llm", fake_vision)
    monkeypatch.setattr(llm_vision, "bild_auf_budget_bringen", lambda daten, budget: daten)
    monkeypatch.setattr(llm_vision, "VISION_ENABLED", True)
    asyncio.run(llm_vision._try_vision_extraction(
        _Seite(markdown), url, "Shop", text_lot_count=0, link_score=20))
    return aufrufe


def test_shop_startseite_ohne_hinweis_geht_nicht_an_die_bilderkennung(monkeypatch):
    assert _lauf(monkeypatch, "https://qavashop.com",
                 "Espresso Machines | Grinders | Colombian Santa Monica 250g | Cart") == []


def test_seite_mit_transparenzbericht_geht_an_die_bilderkennung(monkeypatch):
    assert _lauf(monkeypatch, "https://roester.de",
                 "Unser Transparenzbericht 2024: FOB-Preise je Lot") == ["https://roester.de"]


def test_hinweis_in_der_url_genuegt(monkeypatch):
    url = "https://roester.de/pages/sourcing"
    assert _lauf(monkeypatch, url, "") == [url]
