"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Regressionstests fuer routes_domain — Review-Override mit
              Domain-Typ (F-11 des Fix-Plans).
"""
# AENDERUNG [25.08.2026]: Neue Datei zu F-11.

import pytest
from fastapi import HTTPException

from database import get_db
from routes_domain_review import (
    ReviewOverride, override_review, override_review_ohne_typ)


@pytest.fixture
def domains_mit_gleicher_id():
    """Legt in beiden Tabellen je eine Domain mit derselben ID an.

    Genau diese Konstellation entsteht im Normalbetrieb, weil beide Tabellen
    eigene AUTOINCREMENT-Sequenzen haben.
    """
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_domains WHERE domain_url LIKE 'f11-%'")
        conn.execute("DELETE FROM importer_domains WHERE domain_url LIKE 'f11-%'")
        conn.execute(
            "INSERT INTO roaster_domains (id, domain_url) VALUES (9911, 'f11-roaster.test')"
        )
        conn.execute(
            "INSERT INTO importer_domains (id, domain_url) VALUES (9911, 'f11-importer.test')"
        )
    yield 9911
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_domains WHERE id = 9911")
        conn.execute("DELETE FROM importer_domains WHERE id = 9911")


def _status(tabelle: str, domain_id: int):
    with get_db() as conn:
        row = conn.execute(
            f"SELECT review_status FROM {tabelle} WHERE id = ?", (domain_id,)
        ).fetchone()
    return row["review_status"] if row else "FEHLT"


def test_importer_override_trifft_nur_importer(domains_mit_gleicher_id):
    """Root Cause: Der alte Endpoint durchsuchte beide Tabellen in fester
    Reihenfolge (roaster zuerst) und brach beim ersten Treffer ab. Ein Klick
    im Importer-Tab setzte damit die Roaster-Domain auf false_positive und
    schloss sie still vom Crawl aus."""
    domain_id = domains_mit_gleicher_id
    override_review("importer", domain_id, ReviewOverride(review_status="false_positive"))

    assert _status("importer_domains", domain_id) == "false_positive"
    assert _status("roaster_domains", domain_id) is None, (
        "Roaster-Domain wurde faelschlich mitgeaendert"
    )


def test_roaster_override_trifft_nur_roaster(domains_mit_gleicher_id):
    domain_id = domains_mit_gleicher_id
    override_review("roaster", domain_id, ReviewOverride(review_status="false_positive"))

    assert _status("roaster_domains", domain_id) == "false_positive"
    assert _status("importer_domains", domain_id) is None


def test_unbekannter_typ_wird_abgelehnt(domains_mit_gleicher_id):
    with pytest.raises(HTTPException) as exc:
        override_review("kaffee", domains_mit_gleicher_id,
                        ReviewOverride(review_status="approved"))
    assert exc.value.status_code == 400
    assert "domain_type" in exc.value.detail


def test_unbekannte_id_liefert_404():
    with pytest.raises(HTTPException) as exc:
        override_review("roaster", 999999, ReviewOverride(review_status="approved"))
    assert exc.value.status_code == 404


def test_alte_route_raet_nicht_mehr():
    """Sie liefert einen klaren Hinweis statt die falsche Tabelle zu treffen."""
    with pytest.raises(HTTPException) as exc:
        override_review_ohne_typ(1, ReviewOverride(review_status="approved"))
    assert exc.value.status_code == 400
    assert "veraltet" in exc.value.detail


def test_ungueltiger_status_wird_abgelehnt():
    with pytest.raises(ValueError):
        ReviewOverride(review_status="vielleicht")


def test_frontend_reicht_domain_typ_durch():
    """Ohne den Typ im Aufruf waere der Backend-Fix wirkungslos."""
    import pathlib

    quelle = pathlib.Path("static/js/domains.js").read_text(encoding="utf-8")
    assert "toggleReviewStatus(domainId, newStatus, domainType)" in quelle
    assert "'/api/review/' + domainType + '/' + domainId" in quelle
    assert "toggleReviewStatus(domId, 'false_positive', domType)" in quelle
    assert "toggleReviewStatus(domId, 'approved', domType)" in quelle


# AENDERUNG [25.08.2026]: F-34 des Fix-Plans — Review zuruecksetzen.
def test_review_laesst_sich_zuruecksetzen(domains_mit_gleicher_id):
    """Ohne diese Moeglichkeit liess sich ein Fehlurteil (etwa aus einem
    Netzwerkfehler waehrend des Reviews) nur per direktem DB-Zugriff
    korrigieren — die Domain blieb dauerhaft vom Crawl ausgeschlossen."""
    domain_id = domains_mit_gleicher_id
    override_review("roaster", domain_id,
                    ReviewOverride(review_status="false_positive"))
    assert _status("roaster_domains", domain_id) == "false_positive"

    override_review("roaster", domain_id, ReviewOverride(review_status="pending"))
    assert _status("roaster_domains", domain_id) is None, (
        "review_status wurde nicht auf NULL zurueckgesetzt"
    )


def test_pending_ist_ein_gueltiger_status():
    from routes_domain_review import REVIEW_STATUS_ZURUECKSETZEN

    assert ReviewOverride(review_status=REVIEW_STATUS_ZURUECKSETZEN)
    with pytest.raises(ValueError):
        ReviewOverride(review_status="irgendwas")


def test_frontend_bietet_zuruecksetzen_an():
    import pathlib

    quelle = pathlib.Path("static/js/domains.js").read_text(encoding="utf-8")
    assert "toggleReviewStatus(domId, 'pending', domType)" in quelle
    assert "Review zuruecksetzen" in quelle
