"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Linkauswahl der Importer-Crawls und die
              Ableitung des Importeur-Namens aus der Domain.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# llm_importer_models.py lag bei 52 %. Die Namensableitung ist der zweite Zweig
# von F-24 — sie wurde zum Alias auf helpers.domain_to_display_name, und genau
# das muss geprueft bleiben, sonst driften beide Wege wieder auseinander.

import pytest

from llm_importer_models import (
    IMPORTER_RELEVANT_KEYWORDS,
    IMPORTER_SKIP_PATTERNS,
    _is_relevant_importer_link,
    _score_importer_link,
    domain_to_importer_name,
)


class TestIsRelevantImporterLink:
    DOMAIN = "importeur.de"

    def test_leerer_link(self):
        assert _is_relevant_importer_link("", self.DOMAIN) is False

    @pytest.mark.parametrize("href", ["mailto:x@y.de", "tel:+49", "javascript:void(0)"])
    def test_fremde_schemata(self, href):
        assert _is_relevant_importer_link(href, self.DOMAIN) is False

    def test_fremde_domain(self):
        assert _is_relevant_importer_link("https://andere.de/spot", self.DOMAIN) is False

    def test_www_gilt_als_dieselbe_domain(self):
        assert _is_relevant_importer_link(
            "https://www.importeur.de/spotlist", self.DOMAIN) is True

    @pytest.mark.parametrize("kw", IMPORTER_RELEVANT_KEYWORDS[:8])
    def test_relevante_stichworte_kommen_durch(self, kw):
        assert _is_relevant_importer_link(
            f"https://importeur.de/{kw}", self.DOMAIN) is True

    @pytest.mark.parametrize("skip", IMPORTER_SKIP_PATTERNS[:8])
    def test_skip_muster_werden_uebersprungen(self, skip):
        href = f"https://importeur.de{skip}"
        if any(k in href.lower() for k in IMPORTER_RELEVANT_KEYWORDS):
            pytest.skip(f"{skip} enthaelt selbst ein Relevanz-Stichwort")
        assert _is_relevant_importer_link(href, self.DOMAIN) is False

    @pytest.mark.parametrize("endung", [".jpg", ".png", ".css", ".js", ".zip"])
    def test_assets_fallen_raus(self, endung):
        assert _is_relevant_importer_link(
            f"https://importeur.de/spot{endung}", self.DOMAIN) is False


class TestScoreImporterLink:
    def test_ohne_treffer_null(self):
        assert _score_importer_link("https://importeur.de/impressum") == 0

    def test_pdf_zuschlag(self):
        ohne = _score_importer_link("https://importeur.de/liste")
        mit = _score_importer_link("https://importeur.de/liste.pdf")
        assert mit == ohne + 15

    def test_spotlist_wiegt_schwer(self):
        assert _score_importer_link("https://importeur.de/spot-list") >= 20

    def test_aktualitaet_gibt_punkte(self):
        ohne = _score_importer_link("https://importeur.de/liste")
        mit = _score_importer_link("https://importeur.de/current-liste")
        assert mit > ohne

    def test_beste_seite_gewinnt(self):
        kandidaten = [
            "https://importeur.de/impressum",
            "https://importeur.de/team",
            "https://importeur.de/current-spot-list.pdf",
        ]
        assert max(kandidaten, key=_score_importer_link) == \
            "https://importeur.de/current-spot-list.pdf"


class TestDomainToImporterName:
    @pytest.mark.parametrize("domain,erwartet", [
        ("importeur.de", "Importeur"),
        ("www.importeur.de", "Importeur"),
        ("https://www.importeur.de", "Importeur"),
        ("shop.importeur.de", "Importeur"),
        ("green-coffee.de", "Green Coffee"),
    ])
    def test_lesbarer_name(self, domain, erwartet):
        assert domain_to_importer_name(domain) == erwartet

    @pytest.mark.parametrize("kaputt", [
        "www.foo.de", "shop.foo.de", "https://www.foo.de",
    ])
    def test_keine_geruestnamen_mehr(self, kaputt):
        """F-24: frueher entstanden hier 'Www', 'Shop' und 'Https://Www'."""
        assert domain_to_importer_name(kaputt) not in ("Www", "Shop", "Https://Www")

    def test_mehrteilige_tld(self):
        assert domain_to_importer_name("example.co.uk") == "Example"

    def test_ist_ein_alias_auf_die_gemeinsame_funktion(self):
        """Sonst driften Roaster- und Importer-Namen wieder auseinander."""
        from helpers import domain_to_display_name

        for d in ("www.foo.de", "shop.bar.co.uk", "https://baz-kaffee.de/x"):
            assert domain_to_importer_name(d) == domain_to_display_name(d)


class TestSkipMusterUndBewertung:
    """Dieselbe Korrektur wie auf der Roaster-Seite (25.08.2026).

    Dort war belegt, dass ein allgemeines Stichwort alle Skip-Muster aushebelt
    und der Host die Bewertung verfaelscht. Hier war beides latent gleich
    gebaut.
    """

    @pytest.mark.parametrize("pfad", [
        "/cart/rohkaffee",
        "/account/green-coffee",
        "/blog/rohkaffee-aktuell",
        "/login?next=/available-coffee",
    ])
    def test_allgemeines_stichwort_hebt_das_skip_muster_nicht_auf(self, pfad):
        assert _is_relevant_importer_link(f"https://x.de{pfad}", "x.de") is False

    @pytest.mark.parametrize("pfad", [
        "/blog/spot-list-2024",
        "/news/aktuelles-angebot",
        "/press/preisliste",
    ])
    def test_spezifisches_stichwort_hebt_es_weiterhin_auf(self, pfad):
        assert _is_relevant_importer_link(f"https://x.de{pfad}", "x.de") is True

    def test_ueberschreibende_stichworte_sind_eine_echte_teilmenge(self):
        from llm_importer_models import IMPORTER_SKIP_OVERRIDE_KEYWORDS

        assert set(IMPORTER_SKIP_OVERRIDE_KEYWORDS) < set(IMPORTER_RELEVANT_KEYWORDS)

    def test_warenbezeichnungen_gehoeren_nicht_dazu(self):
        """rohkaffee/green-coffee benennen die Ware, nicht das Angebot — auf
        der Website eines Rohkaffee-Importeurs stehen sie ueberall."""
        from llm_importer_models import IMPORTER_SKIP_OVERRIDE_KEYWORDS

        for allgemein in ("rohkaffee", "green-coffee", "current", "aktuell",
                          "available"):
            assert allgemein not in IMPORTER_SKIP_OVERRIDE_KEYWORDS, allgemein

    @pytest.mark.parametrize("pfad", ["/impressum", "/kontakt", "/team"])
    def test_host_mit_stichwort_erhoeht_die_punktzahl_nicht(self, pfad):
        mit = _score_importer_link(f"https://green-coffee-traders.com{pfad}")
        ohne = _score_importer_link(f"https://mueller-import.de{pfad}")
        assert mit == ohne == 0, f"Host beeinflusst die Bewertung ({mit} vs {ohne})"

    def test_echte_angebotsseite_hebt_sich_ab(self):
        seiten = ["/impressum", "/team", "/current-spot-list.pdf"]
        beste = max(seiten,
                    key=lambda p: _score_importer_link(f"https://green-coffee-traders.com{p}"))
        assert beste == "/current-spot-list.pdf"
