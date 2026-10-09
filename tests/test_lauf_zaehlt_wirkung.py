"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests dafuer, dass ein Crawl-Lauf die WIRKUNG zaehlt und nicht
              die blosse Erreichbarkeit einer Domain.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Am 26.08.2026 wurde waehrend eines laufenden Crawls die eingestellte
# Panel-Route aus dem RoutingPanel entfernt. Ab da beantwortete das Panel
# JEDE Extraktion mit HTTP 403. Der Crawl lief weiter, markierte Domains als
# gecrawlt und meldete "0 fehlgeschlagen" — heartroasters.com stand als
# erledigt in der Datenbank, obwohl keine einzige Seite ausgewertet werden
# konnte. Der naechste Lauf haette sie uebersprungen.
#
# Root Cause: domains_failed zaehlte nur Timeouts und Ausnahmen. Ein
# Extraktionsfehler und eine Seite ohne Lots lieferten beide dasselbe leere
# Ergebnis. Gezaehlt wurde, ob die Domain ERREICHBAR war, nicht ob etwas
# ausgewertet werden konnte — dieselbe Verwechslung von Absicht und Wirkung
# wie bei den Lot-Zaehlern (siehe verarbeitungsergebnis.py).

import asyncio

import pytest

from database import get_db
from verarbeitungsergebnis import Verarbeitungsergebnis


@pytest.fixture
def eine_domain():
    with get_db() as conn:
        conn.execute("DELETE FROM chocolate_producer_domains")
        conn.execute("DELETE FROM error_log")
        cur = conn.execute(
            "INSERT INTO chocolate_producer_domains (domain_url, crawled) VALUES ('testroester.de', 0)")
        domain_id = cur.lastrowid
    yield domain_id
    with get_db() as conn:
        conn.execute("DELETE FROM chocolate_producer_domains")


def _lauf(monkeypatch, seiten_ergebnis: Verarbeitungsergebnis, lots=None):
    """Laesst den Lauf mit einem vorgegebenen Seitenergebnis durchlaufen."""
    import scraper_lauf

    async def fake_crawl(domain_url, cancel_check=None, partial_lots_out=None,
                         seitenergebnis=None):
        if seitenergebnis is not None:
            seitenergebnis.uebernimm(seiten_ergebnis)
        return lots or []

    monkeypatch.setattr(scraper_lauf, "pruefe_modell", lambda m: None)
    monkeypatch.setattr(scraper_lauf, "crawl_domain_llm", fake_crawl)
    return asyncio.run(scraper_lauf.crawl_all_roasters_llm())


def _crawled(domain_id) -> int:
    with get_db() as conn:
        return conn.execute(
            "SELECT crawled FROM chocolate_producer_domains WHERE id = ?", (domain_id,)
        ).fetchone()[0]


class TestDomainOhneAuswertbareSeite:
    """Der konkrete Fall vom 26.08.2026."""

    def test_gilt_als_fehlgeschlagen(self, monkeypatch, eine_domain):
        gescheitert = Verarbeitungsergebnis()
        gescheitert.verwirf("llm_extraction_error", 7)
        summary = _lauf(monkeypatch, gescheitert)
        assert summary["domains_failed"] == 1, (
            "Eine Domain, auf der keine Seite ausgewertet werden konnte, "
            "wurde wieder als Erfolg gezaehlt"
        )
        assert summary["domains_crawled"] == 0

    def test_wird_NICHT_als_gecrawlt_markiert(self, monkeypatch, eine_domain):
        """Sonst ueberspringt der naechste Lauf sie, und der Ausfall wird
        dauerhaft."""
        gescheitert = Verarbeitungsergebnis()
        gescheitert.verwirf("llm_extraction_error", 3)
        _lauf(monkeypatch, gescheitert)
        assert _crawled(eine_domain) == 0

    def test_der_grund_steht_im_fehler_log(self, monkeypatch, eine_domain):
        gescheitert = Verarbeitungsergebnis()
        gescheitert.verwirf("llm_extraction_error", 3)
        _lauf(monkeypatch, gescheitert)
        with get_db() as conn:
            zeilen = conn.execute(
                "SELECT message FROM error_log"
                " WHERE error_type = 'domain_ohne_auswertbare_seite'").fetchall()
        assert zeilen, "Der Ausfall wurde nicht protokolliert"
        assert "llm_extraction_error" in zeilen[0][0]

    def test_der_grund_steht_in_der_bilanz(self, monkeypatch, eine_domain):
        """Getrennt von skipped_lots: dort steht, warum gefundene Lots nicht
        gespeichert wurden, hier, warum Seiten gar nicht auswertbar waren."""
        gescheitert = Verarbeitungsergebnis()
        gescheitert.verwirf("llm_extraction_error", 3)
        summary = _lauf(monkeypatch, gescheitert)
        assert "llm_extraction_error" in summary.get("skipped_pages", {}), (
            f"Die Bilanz nennt den Grund nicht: {summary.get('skipped_pages')}"
        )


class TestGesundeDomainsBleibenErfolgreich:
    def test_seiten_ohne_lots_sind_kein_fehlschlag(self, monkeypatch, eine_domain):
        """Ein Roester ohne Transparenzangaben ist der NORMALFALL — die
        Seiten waren auswertbar, sie enthielten nur nichts."""
        ok = Verarbeitungsergebnis()
        ok.zaehle(5)
        summary = _lauf(monkeypatch, ok)
        assert summary["domains_crawled"] == 1
        assert summary["domains_failed"] == 0
        assert _crawled(eine_domain) == 1

    def test_teilweise_gescheiterte_seiten_sind_kein_fehlschlag(self, monkeypatch, eine_domain):
        """Solange EINE Seite auswertbar war, ist die Domain erledigt."""
        gemischt = Verarbeitungsergebnis()
        gemischt.zaehle(2)
        gemischt.verwirf("llm_extraction_error", 4)
        summary = _lauf(monkeypatch, gemischt)
        assert summary["domains_crawled"] == 1
        assert summary["domains_failed"] == 0
        assert _crawled(eine_domain) == 1

    def test_die_teilausfaelle_werden_trotzdem_ausgewiesen(self, monkeypatch, eine_domain):
        gemischt = Verarbeitungsergebnis()
        gemischt.zaehle(2)
        gemischt.verwirf("llm_extraction_error", 4)
        summary = _lauf(monkeypatch, gemischt)
        assert "llm_extraction_error" in summary.get("skipped_pages", {})

    def test_domain_ganz_ohne_seiten_gilt_nicht_als_fehlschlag(self, monkeypatch, eine_domain):
        """Eine geblockte Domain liefert gar keine Seiten — betrachtet == 0.
        Daraus laesst sich kein Ausfall ableiten, sonst wuerde jede
        Blocklist-Domain als Fehler gezaehlt."""
        leer = Verarbeitungsergebnis()
        summary = _lauf(monkeypatch, leer)
        assert summary["domains_failed"] == 0
