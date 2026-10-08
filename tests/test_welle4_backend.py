"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer Welle 4 des Fix-Plans vom 19.09.2026 — kleine
              Backend-Befunde (BH-42, BH-43, BH-44).
"""
# AENDERUNG [19.09.2026]: Neue Datei — Welle 4 des Fix-Plans vom 19.09.2026.

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import app
from database import get_db


@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:8008")


@pytest.fixture
def leer():
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_raw")
    yield
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_raw")


# ── BH-42: manuelle Lots ─────────────────────────────────────────────────────
# Root Cause: ManualLotInput kannte kein report_year — ein manuelles Lot
# erreichte clean nie (Pflichtfelder Herkunft, Preis, Jahr). Ein ungueltiger
# source_type verletzte die CHECK-Constraint, INSERT OR IGNORE schluckte das,
# und die Antwort lautete "Duplikat".
def test_manuelles_lot_traegt_das_jahr(leer):
    from routes_data import ManualLotInput, add_roaster_lot
    antwort = add_roaster_lot(ManualLotInput(
        roaster_name="R", origin_country="Colombia", price_fob=7.0,
        report_year=2024, coffee_name="Huila", source_url="https://r.de/x"))
    assert antwort["duplicate"] is False
    with get_db() as conn:
        assert conn.execute("SELECT report_year FROM roaster_lot_raw").fetchone()[0] == 2024


def test_ungueltiger_quelltyp_wird_abgelehnt():
    from routes_data import ManualLotInput
    with pytest.raises(ValidationError):
        ManualLotInput(roaster_name="R", source_type="excel")


def test_echtes_duplikat_bleibt_duplikat(leer):
    from routes_data import ManualLotInput, add_roaster_lot
    lot = ManualLotInput(roaster_name="R", origin_country="Kenya", coffee_name="AA",
                         source_url="https://r.de/y", report_year=2024)
    add_roaster_lot(lot)
    assert add_roaster_lot(lot)["duplicate"] is True


# ── BH-44: Audit-Limit ───────────────────────────────────────────────────────
def test_audit_limit_muss_positiv_sein(client):
    assert client.get("/api/audit?limit=-1").status_code == 422
    assert client.get("/api/audit?limit=5").status_code == 200


# ── BH-44: zweiter Name fuer dieselbe ICO-Partie ─────────────────────────────
def test_gleiche_ico_partie_ist_duplikat_kein_db_fehler(leer):
    from lot_persistence import save_lots
    basis = {"source_url": "https://r.de/bericht", "origin_country": "Colombia",
             "ico_number": "03/1234/0567", "price_fob": 7.0, "report_year": 2024}
    ergebnis = save_lots([{**basis, "coffee_name": "Huila Supremo"},
                          {**basis, "coffee_name": "Finca La Paz"}], "R")
    assert ergebnis["verworfen"] == {"duplikat_ico": 1}
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM roaster_lot_raw").fetchone()[0] == 1


# ── BH-44: Matching-Gewichte pruefen ─────────────────────────────────────────
@pytest.mark.parametrize("nutzlast", [
    {"weights": {"name": 5}}, {"weights": {"name": -0.1}},
    {"weights": {"name": "abc"}}, {"threshold": 150},
])
def test_ungueltige_gewichte_werden_abgelehnt(client, nutzlast):
    assert client.put("/api/settings/match-weights", json=nutzlast).status_code in (400, 422)


# ── BH-44: Gap-Fill- und Korrektur-Jobs ueberdauern einen Neustart ────────────
@pytest.mark.parametrize("typ, pfad", [("gap_fill", "/api/gapfill/"),
                                       ("correction", "/api/validate/correct/")])
def test_job_status_nach_neustart_abrufbar(client, typ, pfad):
    from database import mark_jobs_abandoned, spiegle_job_status
    spiegle_job_status("neustart1", typ, {"status": "running", "job_id": "neustart1",
                                          "total": 3, "_intern": object()})
    with get_db() as conn:
        mark_jobs_abandoned(conn)
    antwort = client.get(pfad + "neustart1")
    assert antwort.status_code == 200
    daten = antwort.json()
    assert daten["status"] == "error" and daten["total"] == 3
    with get_db() as conn:
        conn.execute("DELETE FROM background_jobs WHERE job_id = 'neustart1'")


def test_migration_erweitert_die_job_typen():
    from database import save_job_state
    with get_db() as conn:
        save_job_state(conn, "typtest", "gap_fill", "running")
        conn.execute("DELETE FROM background_jobs WHERE job_id = 'typtest'")


# ── BH-43: Domain-Suche meldet Konfigurations- und Einzelfehler ──────────────
def test_fehlender_suchschluessel_wird_gemeldet():
    from fastapi import HTTPException
    from routes_domain import _run_domain_search

    def ohne_schluessel(q):
        raise HTTPException(status_code=503, detail="BRAVE_API_KEY nicht konfiguriert.")

    with pytest.raises(HTTPException) as info:
        _run_domain_search("roaster_domains", ["a", "b"], ohne_schluessel, 0, "t")
    assert info.value.status_code == 503


def test_einzelne_gescheiterte_anfrage_steht_in_der_antwort():
    from fastapi import HTTPException
    from routes_domain import _run_domain_search

    def teils(q):
        if q == "b":
            raise HTTPException(status_code=502, detail="Brave Fehler")
        return [{"domain": "roester.de"}]

    antwort = _run_domain_search("roaster_domains", ["a", "b"], teils, 0, "t")
    assert antwort["total"] == 1
    assert antwort["fehler"] == ["b: Brave Fehler"]


def test_manuelle_ico_partie_unter_anderem_namen_ist_duplikat(leer):
    from routes_data import ManualLotInput, add_roaster_lot
    basis = dict(roaster_name="R", origin_country="Kenya", ico_number="11/0123/0456",
                 source_url="https://r.de/z", report_year=2024)
    add_roaster_lot(ManualLotInput(**basis, coffee_name="Nyeri AA"))
    assert add_roaster_lot(ManualLotInput(**basis, coffee_name="Othaya"))["duplicate"] is True


# ── Startpruefung des Modells (Befund aus dem Gap-Fill-Lauf vom 19.09.2026) ──
# Ein ungueltiger Panel-Token (401) liess den Gap-Fill 47 Seiten ins Leere
# laufen, der Job meldete errors: 0. Gap-Fill und Korrektur pruefen das Modell
# jetzt vor dem Start, wie die Crawl-Laeufe.
@pytest.mark.parametrize("modul, pfad", [("routes_gapfill", "/api/gapfill/start?min_missing=1"),
                                         ("routes_validation", "/api/validate/correct")])
def test_start_bricht_bei_unbrauchbarem_modell_ab(client, monkeypatch, modul, pfad):
    import importlib
    mod = importlib.import_module(modul)
    monkeypatch.setattr(mod, "pruefe_modell", lambda m: "VPS-Panel nicht erreichbar (401)")
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute("INSERT INTO roaster_lot_clean (roaster_name, validation_flags) "
                     "VALUES ('R', '[\"x\"]')")
    try:
        antwort = client.post(pfad)
        assert antwort.status_code == 503
        assert "401" in antwort.json()["error"]
    finally:
        with get_db() as conn:
            conn.execute("DELETE FROM roaster_lot_clean")
