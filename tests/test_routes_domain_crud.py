"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer das Domain-CRUD — Normalisierung, Formatpruefung,
              Duplikate und die Trennung echter Datenbankfehler von Duplikaten.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# routes_domain.py lag bei 29 %. Die Normalisierung (F-24) und die
# Fehlertrennung (F-48) waren zwar gefixt, aber nur indirekt getestet.

import sqlite3

import pytest

from db_migrations import _migrate_chocolate_producer_domains
from database import get_db
from routes_domain import (
    DomainInput,
    _normalisiere_domain,
    add_chocolate_producer_domains,
    delete_chocolate_producer_domain,
    list_chocolate_producer_domains,
)


class _GestoerteVerbindung:
    """Reicht alles an die echte Verbindung durch — ausser dem INSERT."""

    def __init__(self, echt):
        self._echt = echt

    def execute(self, sql, *args, **kwargs):
        if "INSERT INTO chocolate_producer_domains" in sql:
            raise sqlite3.OperationalError("database is locked")
        return self._echt.execute(sql, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._echt, name)


def _mit_gestoertem_insert(monkeypatch, modul, aufruf):
    """Fuehrt `aufruf` aus, waehrend das Producer-Domain-INSERT scheitert."""
    from contextlib import contextmanager

    echtes_get_db = modul.get_db

    @contextmanager
    def gestoert():
        with echtes_get_db() as conn:
            yield _GestoerteVerbindung(conn)

    monkeypatch.setattr(modul, "get_db", gestoert)
    try:
        return aufruf()
    finally:
        monkeypatch.undo()


@pytest.fixture(autouse=True)
def _kein_echter_review(monkeypatch):
    """Verhindert, dass die CRUD-Tests echte Review-Threads starten.

    AENDERUNG [26.08.2026]: add_roaster_domains startet nach jedem
    erfolgreichen Anlegen automatisch einen Review-Job — und der laeuft in
    einem echten Thread mit Netz- und Modellaufrufen (routes_domain.py:134,
    routes_domain_review.py:206).
    Ohne diese Absicherung hinterliess jeder dieser Tests einen lebenden
    Thread. Einzeln fiel das nicht auf; im Gesamtlauf blockierte spaeter
    tests/test_security.py beim Reset, weil reset_database ->
    cancel_running_review_jobs auf die Job-Sperre wartete, die ein solcher
    Thread gerade hielt. Die Suite blieb reproduzierbar bei 52 % stehen.
    Geprueft wird hier das CRUD, nicht der Reviewer — der hat eigene Tests.
    """
    import routes_domain

    monkeypatch.setattr(routes_domain, "_start_review_job",
                        lambda: {"status": "skipped"})


@pytest.fixture(autouse=True)
def _leere_domains():
    yield
    with get_db() as conn:
        conn.execute("DELETE FROM chocolate_producer_domains")


class TestNormalisiereDomain:
    @pytest.mark.parametrize("eingabe,erwartet", [
        ("example.com", "example.com"),
        ("EXAMPLE.COM", "example.com"),
        ("  example.com  ", "example.com"),
        ("www.example.com", "example.com"),
        ("https://example.com", "example.com"),
        ("http://www.example.com", "example.com"),
        ("https://www.example.com/pfad/tief", "example.com"),
        ("example.com:8080", "example.com"),
        ("example.com?utm=x", "example.com"),
        ("example.com.", "example.com"),
        ("https://www.example.co.uk/x?y=1", "example.co.uk"),
    ])
    def test_kanonische_form(self, eingabe, erwartet):
        assert _normalisiere_domain(eingabe) == erwartet

    def test_varianten_kollabieren_auf_denselben_wert(self):
        """Der eigentliche Zweck aus F-24 — sonst stehen sie doppelt in der Tabelle."""
        varianten = ["foo.com", "www.foo.com", "https://foo.com",
                     "https://www.foo.com/index.html", "FOO.COM"]
        assert len({_normalisiere_domain(v) for v in varianten}) == 1


class TestAddChocolateProducerDomains:
    def test_leere_eingabe_wird_abgelehnt(self):
        with pytest.raises(ValueError):
            DomainInput(domains="   ")

    def test_einzelne_domain(self):
        ergebnis = add_chocolate_producer_domains(DomainInput(domains="producer.de"))
        assert ergebnis["inserted"] == 1
        assert ergebnis["total_received"] == 1

    def test_mehrere_zeilen(self):
        ergebnis = add_chocolate_producer_domains(
            DomainInput(domains="a-producer.de\nb-producer.de\nc-producer.de"))
        assert ergebnis["inserted"] == 3

    def test_leerzeilen_werden_ignoriert(self):
        ergebnis = add_chocolate_producer_domains(DomainInput(domains="a.de\n\n  \nb.de\n"))
        assert ergebnis["total_received"] == 2
        assert ergebnis["inserted"] == 2

    def test_ungueltiges_format_wird_gemeldet_nicht_gespeichert(self):
        ergebnis = add_chocolate_producer_domains(DomainInput(domains="kein domain name"))
        assert ergebnis["inserted"] == 0
        assert ergebnis["invalid"] == ["kein domain name"]

    def test_duplikat_wird_als_duplikat_gemeldet(self):
        add_chocolate_producer_domains(DomainInput(domains="doppelt.de"))
        ergebnis = add_chocolate_producer_domains(DomainInput(domains="doppelt.de"))
        assert ergebnis["inserted"] == 0
        assert ergebnis["duplicates"] == ["doppelt.de"]

    def test_www_variante_gilt_als_duplikat(self):
        """F-24: ohne Normalisierung waeren das zwei Zeilen."""
        add_chocolate_producer_domains(DomainInput(domains="einmal.de"))
        ergebnis = add_chocolate_producer_domains(DomainInput(domains="https://www.einmal.de/x"))
        assert ergebnis["duplicates"] == ["einmal.de"]

    def test_echter_datenbankfehler_gilt_NICHT_als_duplikat(self, monkeypatch):
        """F-48: der Nutzer darf nicht 'Duplikat' lesen, wenn nichts gespeichert wurde.

        Simuliert wird der Fall, den der frueher pauschale `except Exception`
        verschluckte: eine gesperrte Datenbank bei paralleler Nutzung.
        """
        import routes_domain

        ergebnis = _mit_gestoertem_insert(
            monkeypatch, routes_domain,
            lambda: routes_domain.add_chocolate_producer_domains(DomainInput(domains="gestoert.de")),
        )
        assert ergebnis["duplicates"] == []
        assert ergebnis["errors"] == ["gestoert.de"]
        assert ergebnis["inserted"] == 0

    def test_datenbankfehler_landet_im_fehlerlog(self, monkeypatch):
        import routes_domain

        _mit_gestoertem_insert(
            monkeypatch, routes_domain,
            lambda: routes_domain.add_chocolate_producer_domains(
                DomainInput(domains="protokolliert.de")),
        )
        with get_db() as conn:
            treffer = conn.execute(
                "SELECT COUNT(*) FROM error_log WHERE message LIKE '%protokolliert.de%'"
            ).fetchone()[0]
        assert treffer >= 1, "Ohne Eintrag im Fehler-Log ist der Ausfall unsichtbar"

    def test_legacy_domains_werden_idempotent_migriert(self):
        with get_db() as conn:
            conn.execute("DELETE FROM chocolate_producer_domains")
            conn.execute("DELETE FROM roaster_domains")
            conn.execute(
                "INSERT INTO roaster_domains (id, domain_url, crawled) "
                "VALUES (9912, 'migration-test.ch', 1)"
            )
            _migrate_chocolate_producer_domains(conn)
            _migrate_chocolate_producer_domains(conn)
            rows = conn.execute(
                "SELECT id, domain_url, crawled FROM chocolate_producer_domains"
            ).fetchall()
            assert [(row["id"], row["domain_url"], row["crawled"])
                    for row in rows] == [(9912, "migration-test.ch", 1)]
            conn.execute("DELETE FROM chocolate_producer_domains WHERE id = 9912")
            conn.execute("DELETE FROM roaster_domains WHERE id = 9912")


class TestListeUndLoeschen:
    def test_liste_ist_anfangs_leer(self):
        assert list_chocolate_producer_domains() == []

    def test_angelegte_domain_erscheint_in_der_liste(self):
        add_chocolate_producer_domains(DomainInput(domains="sichtbar.de"))
        assert any(z["domain_url"] == "sichtbar.de" for z in list_chocolate_producer_domains())

    def test_loeschen_entfernt_die_zeile(self):
        add_chocolate_producer_domains(DomainInput(domains="fluechtig.de"))
        eintrag = next(z for z in list_chocolate_producer_domains()
                       if z["domain_url"] == "fluechtig.de")
        delete_chocolate_producer_domain(eintrag["id"])
        assert not any(z["domain_url"] == "fluechtig.de" for z in list_chocolate_producer_domains())


def test_active_domain_api_replaces_roaster_and_importer_routes():
    from app import app

    pfade = set(app.openapi()["paths"])
    assert "/api/chocolate-producer-domains" in pfade
    assert "/api/search/chocolate-producer-domains" in pfade
    assert "/api/roaster-domains" not in pfade
    assert "/api/importer-domains" not in pfade
    assert "/api/search/importer-domains" not in pfade
