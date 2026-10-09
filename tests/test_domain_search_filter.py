"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Ergebnisaufbereitung der Domain-Suche —
              Blocklist, Domain-Format, Deduplizierung und Drosselung.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# Ergaenzt tests/test_domain_search.py um die Funktionen, die F-33 und F-36
# eingefuehrt haben. Beide Fehler waren teuer, ohne aufzufallen: blockierte
# Domains liefen kostenpflichtig durch den LLM-Reviewer, und 429er der
# Brave-Free-Tier liessen die Recherche mit halber Datenbasis weiterlaufen.
# Die Drosselung selbst und die Grundfaelle der Filterung stehen bereits in
# tests/test_domain_search.py; hier stehen nur die dort fehlenden Faelle.

import pytest

from domain_search import (
    DOMAIN_RE,
    CHOCOLATE_PRODUCER_SEARCH_QUERIES,
    EXA_CHOCOLATE_PRODUCER_QUERIES,
    _ergebnis_aus_url,
)
from lookup_data import DOMAIN_BLOCKLIST


class TestErgebnisAusUrl:
    def test_gueltige_url_wird_uebernommen(self):
        treffer = _ergebnis_aus_url("https://roaster.de/x", "Titel", "Text", set())
        assert treffer["domain"] == "roaster.de"
        assert treffer["title"] == "Titel"
        assert treffer["url"] == "https://roaster.de/x"

    def test_grossschreibung_wird_vereinheitlicht(self):
        treffer = _ergebnis_aus_url("https://ROASTER.DE", "", "", set())
        assert treffer["domain"] == "roaster.de"

    @pytest.mark.parametrize("blockiert", sorted(DOMAIN_BLOCKLIST)[:12])
    def test_blockierte_domains_fallen_raus(self, blockiert):
        """F-33 — der Brave-Pfad kannte diese Pruefung frueher nicht."""
        assert _ergebnis_aus_url(f"https://{blockiert}/seite", "", "", set()) is None

    def test_www_variante_einer_blockierten_domain_faellt_auch_raus(self):
        beispiel = sorted(DOMAIN_BLOCKLIST)[0]
        assert _ergebnis_aus_url(f"https://www.{beispiel}/x", "", "", set()) is None

    @pytest.mark.parametrize("url", [
        "nicht mal eine url",
        "https://",
        "https://localhost/x",
        "https://192.168.0.1/x",
        "https://ohnepunkt/x",
    ])
    def test_ungueltige_ziele_fallen_raus(self, url):
        assert _ergebnis_aus_url(url, "", "", set()) is None

    def test_verschiedene_domains_kommen_beide(self):
        seen = set()
        assert _ergebnis_aus_url("https://a-roaster.de", "", "", seen) is not None
        assert _ergebnis_aus_url("https://b-roaster.de", "", "", seen) is not None

    def test_seen_wird_fortgeschrieben(self):
        seen = set()
        _ergebnis_aus_url("https://roaster.de", "", "", seen)
        assert "roaster.de" in seen


class TestDomainRegex:
    @pytest.mark.parametrize("gueltig", [
        "example.com", "sub.example.com", "example.co.uk",
        "mit-bindestrich.de", "a1.de",
    ])
    def test_gueltige_domains(self, gueltig):
        assert DOMAIN_RE.match(gueltig)

    @pytest.mark.parametrize("ungueltig", [
        "ohnepunkt", "example.", ".example.com", "example.c",
        "mit leerzeichen.de", "example.com/pfad",
    ])
    def test_ungueltige_domains(self, ungueltig):
        assert not DOMAIN_RE.match(ungueltig)


class TestSuchanfragen:
    @pytest.mark.parametrize("liste,name", [
        (CHOCOLATE_PRODUCER_SEARCH_QUERIES, "CHOCOLATE_PRODUCER_SEARCH_QUERIES"),
        (EXA_CHOCOLATE_PRODUCER_QUERIES, "EXA_CHOCOLATE_PRODUCER_QUERIES"),
    ])
    def test_listen_sind_gefuellt_und_frei_von_duplikaten(self, liste, name):
        assert liste, f"{name} ist leer"
        assert len(set(liste)) == len(liste), f"{name} enthaelt doppelte Anfragen"

    def test_suchanfragen_sind_auf_schweizer_schokolade_ausgerichtet(self):
        alle = " ".join(CHOCOLATE_PRODUCER_SEARCH_QUERIES + EXA_CHOCOLATE_PRODUCER_QUERIES)
        assert "Schweizer Schokoladenhersteller" in alle
        assert "coffee" not in alle.lower()
