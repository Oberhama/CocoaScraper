"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Regressionstests fuer domain_search — Blocklist-Filterung in
              beiden Suchpfaden (F-33 des Fix-Plans).
              Neue Datei; das Modul hatte zuvor 20 % Abdeckung.
"""
# AENDERUNG [25.08.2026]: Neue Datei zu F-33.

from domain_search import _ergebnis_aus_url


def test_blockierte_domains_werden_verworfen():
    """Root Cause: Der Blocklist-Check wurde beim Hinzufuegen der Exa-Suche
    eingebaut, im aelteren Brave-Pfad aber nicht nachgezogen. Brave lieferte
    damit Instagram, Facebook & Co. in der Trefferliste; sie liessen sich
    uebernehmen und wurden vom LLM-Reviewer kostenpflichtig geprueft, bevor
    sie aussortiert wurden."""
    for url in ("https://www.facebook.com/kaffee",
                "https://instagram.com/roaster",
                "https://www.youtube.com/watch?v=1"):
        assert _ergebnis_aus_url(url, "T", "S", set()) is None, url


def test_echte_roester_domain_kommt_durch():
    eintrag = _ergebnis_aus_url(
        "https://www.nordicroasters.com/transparenz", "Titel", "Auszug", set()
    )
    assert eintrag is not None
    assert eintrag["domain"] == "nordicroasters.com"
    assert eintrag["title"] == "Titel"
    assert eintrag["snippet"] == "Auszug"


def test_www_praefix_wird_entfernt():
    eintrag = _ergebnis_aus_url("https://www.example.com/x", "", "", set())
    assert eintrag["domain"] == "example.com"


def test_duplikate_werden_uebersprungen():
    gesehen = set()
    assert _ergebnis_aus_url("https://example.com/a", "", "", gesehen) is not None
    assert _ergebnis_aus_url("https://example.com/b", "", "", gesehen) is None


def test_ungueltige_eingaben():
    gesehen = set()
    assert _ergebnis_aus_url("kein-url", "", "", gesehen) is None
    assert _ergebnis_aus_url("", "", "", gesehen) is None
    assert _ergebnis_aus_url("https://localhost:8008/x", "", "", gesehen) is None


def test_beide_suchpfade_nutzen_dieselbe_filterung():
    """Sonst driften sie wieder auseinander."""
    import inspect

    import domain_search

    for fn in (domain_search._brave_search, domain_search._exa_search):
        quelle = inspect.getsource(fn)
        assert "_ergebnis_aus_url(" in quelle, fn.__name__
        assert "DOMAIN_BLOCKLIST" not in quelle, (
            f"{fn.__name__} filtert wieder selbst"
        )


# AENDERUNG [25.08.2026]: F-36 des Fix-Plans — Rate-Limit-Drosselung.
class TestBraveDrosselung:
    """Die Drosselung lag im Aufrufer, nicht in der Suchfunktion.

    Die Domain-Discovery hielt sich mit time.sleep(1.1) an das
    1-Request-pro-Sekunde-Limit der Brave-Free-Tier, die Exporter-Recherche
    (llm_exporter_research._search_all) umging sie vollstaendig: dort laufen
    pro Gruppe alle Profil-, Report- und News-Queries in schneller Folge.
    """

    def test_zweiter_aufruf_wartet(self, monkeypatch):
        import time

        import domain_search

        monkeypatch.setattr(domain_search, "_brave_letzter_aufruf", 0.0)
        domain_search._brave_drosseln()          # setzt den Zeitstempel
        start = time.monotonic()
        domain_search._brave_drosseln()          # muss warten
        dauer = time.monotonic() - start

        assert dauer >= domain_search.BRAVE_MIN_ABSTAND_S - 0.05, (
            f"nur {dauer:.2f}s gewartet"
        )

    def test_drosselung_sitzt_in_der_suchfunktion(self):
        """Sonst gilt sie wieder nur fuer einen der beiden Aufrufer."""
        import inspect

        import domain_search

        quelle = inspect.getsource(domain_search._brave_search)
        assert "_brave_drosseln()" in quelle

    def test_aufrufer_drosselt_nicht_mehr_selbst(self):
        import inspect

        import routes_domain

        quelle = inspect.getsource(routes_domain._run_domain_search)
        assert "time.sleep" not in quelle, "doppelte Drosselung"


def test_suchfehler_werden_gemeldet():
    """Root Cause: search_errors wurde nur ausgewertet, wenn GAR KEIN Ergebnis
    zurueckkam. Lieferte Exa Treffer, waehrend Brave mit 429 abwies, blieb der
    Fehler vollstaendig unsichtbar."""
    import inspect

    import llm_exporter_research

    quelle = inspect.getsource(llm_exporter_research._search_all)
    assert "if search_errors:" in quelle
    assert "log_error(" in quelle
