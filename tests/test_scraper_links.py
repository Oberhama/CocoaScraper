"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Linkauswahl des Roaster-Crawls — welche Seiten
              einer Domain angefasst werden und in welcher Reihenfolge.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# scraper_links.py hatte 0 % Abdeckung (vorher Teil von llm_scraper.py, das
# insgesamt ungetestet war). Die Auswahl entscheidet, welche Seiten ueberhaupt
# an das LLM gehen — ein Fehler hier kostet unmittelbar Daten oder Geld, ohne
# dass irgendetwas rot wird.

import pytest

from scraper_links import (
    DOMAIN_CRAWL_TIMEOUT,
    LINK_DISCOVERY_TIMEOUT,
    MAX_HTML_PAGES_PER_DOMAIN,
    MAX_PDFS_PER_DOMAIN,
    RELEVANT_PATH_KEYWORDS,
    SKIP_PATH_PATTERNS,
    _is_relevant_link,
    _score_link,
)


class TestIsRelevantLink:
    DOMAIN = "roaster.de"

    @pytest.mark.parametrize("href", [
        "https://roaster.de/transparency-report-2024",
        "https://roaster.de/sourcing",
        "/green-coffee/lots",
        "https://roaster.de/transparenz",
        "https://roaster.de/herkunft/kolumbien",
    ])
    def test_relevante_pfade_werden_genommen(self, href):
        assert _is_relevant_link(href, self.DOMAIN) is True

    @pytest.mark.parametrize("href", ["", None])
    def test_leerer_link(self, href):
        assert _is_relevant_link(href, self.DOMAIN) is False

    @pytest.mark.parametrize("href", [
        "mailto:info@roaster.de",
        "tel:+4930123456",
        "javascript:void(0)",
    ])
    def test_fremde_schemata_werden_verworfen(self, href):
        """Auch der Ausgangspunkt von F-04: nichts ausser http(s) anfassen."""
        assert _is_relevant_link(href, self.DOMAIN) is False

    def test_fremde_domain_wird_verworfen(self):
        assert _is_relevant_link("https://andere.de/sourcing", self.DOMAIN) is False

    def test_www_gilt_als_dieselbe_domain(self):
        assert _is_relevant_link("https://www.roaster.de/sourcing", self.DOMAIN) is True

    @pytest.mark.parametrize("href", [
        "https://roaster.de/cart",
        "https://roaster.de/checkout",
        "https://roaster.de/account",
        "https://roaster.de/pages/privacy",
    ])
    def test_shop_und_konto_pfade_werden_uebersprungen(self, href):
        assert _is_relevant_link(href, self.DOMAIN) is False

    def test_relevanz_schlaegt_skip_muster(self):
        """/blog/ steht auf der Skip-Liste, /blog/transparency-2024 nicht.

        Das ist Absicht: viele Roester veroeffentlichen ihren
        Transparenzbericht als Blogbeitrag. Faellt diese Ausnahme weg,
        verschwindet eine ganze Quellenklasse lautlos.
        """
        assert _is_relevant_link("https://roaster.de/blog/", self.DOMAIN) is False
        assert _is_relevant_link(
            "https://roaster.de/blog/transparency-2024", self.DOMAIN) is True

    @pytest.mark.parametrize("endung", [
        ".jpg", ".jpeg", ".png", ".gif", ".svg", ".css", ".js",
        ".ico", ".webp", ".mp3", ".mp4", ".zip",
    ])
    def test_assets_werden_verworfen(self, endung):
        assert _is_relevant_link(f"https://roaster.de/sourcing{endung}",
                                 self.DOMAIN) is False

    def test_grossschreibung_im_pfad_stoert_nicht(self):
        assert _is_relevant_link("https://roaster.de/SOURCING", self.DOMAIN) is True

    def test_relativer_pfad_ohne_domain(self):
        assert _is_relevant_link("/report/2024", self.DOMAIN) is True


class TestScoreLink:
    def test_ohne_treffer_null(self):
        assert _score_link("https://roaster.de/impressum") == 0

    def test_schluesselwort_zaehlt(self):
        assert _score_link("https://roaster.de/sourcing") == 10

    def test_pdf_bekommt_zuschlag(self):
        ohne = _score_link("https://roaster.de/report")
        mit = _score_link("https://roaster.de/report.pdf")
        assert mit == ohne + 15

    def test_transparenz_wiegt_am_schwersten(self):
        """'transparen' trifft zusaetzlich zum Pfad-Keyword."""
        assert _score_link("https://roaster.de/transparency") >= 30

    def test_jahreszahl_gibt_punkte(self):
        ohne = _score_link("https://roaster.de/report")
        mit = _score_link("https://roaster.de/report-2024")
        assert mit == ohne + 5

    def test_linktext_und_kontext_zaehlen_mit(self):
        nur_href = _score_link("https://roaster.de/x")
        mit_text = _score_link("https://roaster.de/x", text="Sourcing Report 2023")
        assert mit_text > nur_href

    def test_rangfolge_ist_sinnvoll(self):
        """Der eigentliche Zweck: die beste Seite muss oben landen."""
        kandidaten = [
            "https://roaster.de/impressum",
            "https://roaster.de/kontakt",
            "https://roaster.de/coffee",
            "https://roaster.de/transparency-report-2024.pdf",
        ]
        beste = max(kandidaten, key=lambda h: _score_link(h))
        assert beste == "https://roaster.de/transparency-report-2024.pdf"


class TestGrenzwerte:
    def test_grenzwerte_sind_plausibel(self):
        assert 0 < MAX_HTML_PAGES_PER_DOMAIN <= 100
        assert 0 < MAX_PDFS_PER_DOMAIN <= 50
        assert LINK_DISCOVERY_TIMEOUT < DOMAIN_CRAWL_TIMEOUT

    def test_listen_ueberschneiden_sich_nicht_versehentlich(self):
        """Ein Wort in beiden Listen machte das Skip-Muster wirkungslos."""
        doppelt = [kw for kw in RELEVANT_PATH_KEYWORDS
                   if any(kw == skip.strip("/") for skip in SKIP_PATH_PATTERNS)]
        assert not doppelt, f"In beiden Listen: {doppelt}"


class TestSkipMusterHaeltGegenAllgemeineStichworte:
    """Der am 25.08.2026 an libertybeanscoffee.com beobachtete Fall.

    Das Stichwort 'coffee' hob alle 26 Skip-Muster auf. Der Crawl verbrauchte
    sein Seitenbudget auf vier /product/-Seiten, /my-account, /blog und
    /start-a-fundraiser — und lieferte null Lots.
    """

    DOMAIN = "libertybeanscoffee.com"

    @pytest.mark.parametrize("pfad", [
        "/product/almond-amaretto-flavored-coffee",
        "/products/green-coffee-sampler",
        "/collections/flavored-coffee",
        "/cart/coffee",
        "/checkout/coffee-order",
        "/shop/coffee",
        "/account/my-coffee",
        "/login?next=/coffee",
        "/gift-card-coffee",
    ])
    def test_allgemeines_stichwort_hebt_das_skip_muster_nicht_mehr_auf(self, pfad):
        assert _is_relevant_link(f"https://{self.DOMAIN}{pfad}", self.DOMAIN) is False

    @pytest.mark.parametrize("pfad", [
        "/blog/transparency-report-2024",
        "/blogs/our-sourcing-2023",
        "/news/traceability-update",
        "/press/herkunft-report",
        "/blog/green-coffee-report",
    ])
    def test_spezifisches_stichwort_hebt_es_weiterhin_auf(self, pfad):
        """Transparenzberichte liegen oft unter /blog/ oder /news/ — diese
        Ausnahme ist der Grund, warum es sie ueberhaupt gibt."""
        assert _is_relevant_link(f"https://{self.DOMAIN}{pfad}", self.DOMAIN) is True

    def test_ueberschreibende_stichworte_sind_eine_echte_teilmenge(self):
        from scraper_links import SKIP_OVERRIDE_KEYWORDS

        assert set(SKIP_OVERRIDE_KEYWORDS) < set(RELEVANT_PATH_KEYWORDS), (
            "Die ueberschreibenden Stichworte muessen eine ECHTE Teilmenge sein — "
            "sonst ist die Einschraenkung wirkungslos"
        )

    def test_coffee_gehoert_nicht_dazu(self):
        from scraper_links import SKIP_OVERRIDE_KEYWORDS

        assert "coffee" not in SKIP_OVERRIDE_KEYWORDS, (
            "Genau dieses Stichwort hat die Skip-Liste ausgehebelt"
        )


class TestBewertungIgnoriertDenHost:
    """Der zweite Befund vom 25.08.2026: _score_link bewertete die ganze URL.

    Weil der Domainname libertybeanscoffee.com selbst 'coffee' enthaelt,
    bekam JEDE Seite dieser Domain 10 Punkte — auch /cart und /impressum.
    Alle 13 gecrawlten Seiten lagen gleichauf, die Reihenfolge war Zufall.
    """

    @pytest.mark.parametrize("pfad", ["/impressum", "/my-account", "/kontakt"])
    def test_host_mit_stichwort_erhoeht_die_punktzahl_nicht(self, pfad):
        mit = _score_link(f"https://libertybeanscoffee.com{pfad}")
        ohne = _score_link(f"https://roesterei-mueller.de{pfad}")
        assert mit == ohne == 0, (
            f"Der Host darf die Bewertung nicht beeinflussen ({mit} vs {ohne})"
        )

    def test_echte_seite_hebt_sich_weiterhin_ab(self):
        """Der Zweck der Bewertung: die beste Seite muss oben landen."""
        seiten = ["/impressum", "/my-account", "/our-story",
                  "/product/flavored-coffee", "/transparency-report-2024.pdf"]
        beste = max(seiten, key=lambda p: _score_link(f"https://libertybeanscoffee.com{p}"))
        assert beste == "/transparency-report-2024.pdf"

    def test_alle_belanglosen_seiten_liegen_bei_null(self):
        """Vorher lagen genau diese Seiten alle bei 10."""
        for pfad in ["/wholesale", "/start-a-fundraiser", "/private-label",
                     "/our-story", "/my-account", "/liberty-legacy",
                     "/liberty-circle"]:
            assert _score_link(f"https://libertybeanscoffee.com{pfad}") == 0, pfad

    def test_linktext_und_umgebung_zaehlen_weiterhin(self):
        assert _score_link("https://roesterei-mueller.de/x",
                           text="Sourcing Report 2024") > 0

    def test_pdf_erkennung_nutzt_weiterhin_die_ganze_url(self):
        """Die Endung steht im Pfad, kann aber von einer Query begleitet sein."""
        assert _score_link("https://x.de/bericht.pdf") >= 15
        assert _score_link("https://x.de/bericht.pdf?v=2") >= 15


class TestLotNurAlsEigenstaendigesWort:
    @pytest.mark.parametrize("pfad", ["/pilot-programm", "/ballot", "/culotte"])
    def test_teilwort_zaehlt_nicht(self, pfad):
        assert _score_link(f"https://roesterei-mueller.de{pfad}") == 0, pfad

    @pytest.mark.parametrize("pfad", ["/lot-42", "/our-lots", "/green-coffee/lot/7"])
    def test_echtes_vorkommen_zaehlt(self, pfad):
        assert _score_link(f"https://roesterei-mueller.de{pfad}") > 0, pfad


class TestSkipMusterTrifftAuchDenBlankenPfad:
    """Dritter Befund vom 25.08.2026.

    Die Muster '/blog/' und '/shop/' verglichen als reine Teilzeichenkette und
    verfehlten '/blog' und '/shop' ohne Schraegstrich — gerade die
    Uebersichtsseiten, die am haeufigsten verlinkt sind. Beide wurden im Lauf
    gecrawlt und lieferten null Lots.
    """

    @pytest.mark.parametrize("pfad", [
        "/blog", "/blogs", "/shop", "/store", "/news", "/press",
        "/collections", "/products", "/product", "/checkout",
    ])
    def test_blanker_pfad_wird_ebenfalls_uebersprungen(self, pfad):
        assert _is_relevant_link(f"https://x.de{pfad}", "x.de") is False

    @pytest.mark.parametrize("pfad", ["/blog/", "/shop/", "/news/"])
    def test_mit_schraegstrich_weiterhin(self, pfad):
        assert _is_relevant_link(f"https://x.de{pfad}", "x.de") is False

    def test_unterseite_mit_spezifischem_stichwort_bleibt_erlaubt(self):
        assert _is_relevant_link(
            "https://x.de/blog/transparency-report-2024", "x.de") is True

    def test_aehnlich_beginnender_pfad_wird_nicht_mitgefangen(self):
        """'/blogger-relations' faengt mit '/blog' an, ist aber nicht '/blog'."""
        assert _is_relevant_link("https://x.de/blogger-relations", "x.de") is True
        assert _is_relevant_link("https://x.de/shopping-guide-sourcing", "x.de") is True
