"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-01 — jeder Crawler-Browser entsteht ueber
              llm_config.baue_browser_config().
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-01 des Fix-Plans vom 19.09.2026.
# Hintergrund: crawl4ai startet Chromium fest mit --no-sandbox auf beliebigen
# gefundenen Seiten. Die eigentliche Abhilfe ist eine Isolation auf
# Betriebssystemebene; im Code muss dafuer aber EINE Stelle existieren, an
# der die Browser-Konfiguration entsteht. Vorher waren es vier, eine davon
# (Gap-Fill) ganz ohne Konfiguration.

import re
from pathlib import Path

WURZEL = Path(__file__).resolve().parent.parent


def test_jeder_crawler_nutzt_die_zentrale_konfiguration():
    verstoesse = []
    for datei in sorted(WURZEL.glob("*.py")):
        quelle = datei.read_text(encoding="utf-8")
        for treffer in re.finditer(r"AsyncWebCrawler\((.*?)\)\s+as", quelle, re.S):
            if "baue_browser_config()" not in treffer.group(1):
                verstoesse.append(f"{datei.name}: AsyncWebCrawler({treffer.group(1).strip()})")
    assert not verstoesse, "Browser ohne zentrale Konfiguration:\n" + "\n".join(verstoesse)


def test_keine_eigene_browserconfig_ausserhalb_llm_config():
    verstoesse = [
        d.name for d in WURZEL.glob("*.py")
        if d.name != "llm_config.py" and "BrowserConfig(" in d.read_text(encoding="utf-8")
    ]
    assert not verstoesse, f"eigene BrowserConfig in: {verstoesse}"


def test_zentrale_konfiguration_ist_kopflos_und_ohne_downloads():
    from llm_config import baue_browser_config

    konfig = baue_browser_config()
    assert konfig.headless is True
    assert konfig.accept_downloads is False
