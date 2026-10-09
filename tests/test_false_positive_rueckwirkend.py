"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-14 — ein false_positive-Urteil wirkt auch auf
              Lots, die vor dem Urteil gecrawlt wurden.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-14 des Fix-Plans vom 19.09.2026.
# Root Cause: Das Review-Urteil wirkte nur als Filter VOR dem Crawl. Wurde
# eine Domain erst danach als false_positive eingestuft, blieben ihre Lots in
# raw, und weder Extraktion noch Gap-Fill noch Matching prueften den Status.
# Beleg: 25 raw-Lots von qavashop.com (Maschinen-Shop), roastmarket.de und
# tracextech.com, gecrawlt am 26.08. um 16:18-17:08, Urteil um 19:30. Dass
# clean davon frei war, lag nur an fehlenden Pflichtfeldern — ein Gap-Fill
# mit Ladenpreisen haette sie nach clean gebracht.

import pytest

from database import get_db
from db_migrations import run_migrations


@pytest.fixture
def zwei_domains():
    with get_db() as conn:
        for tabelle in ("roaster_lot_clean", "roaster_lot_raw", "chocolate_producer_domains",
                        "importer_lot_clean", "importer_lot_raw", "importer_domains"):
            conn.execute(f"DELETE FROM {tabelle}")
        ok = conn.execute("INSERT INTO chocolate_producer_domains (domain_url, review_status, crawled) "
                          "VALUES ('echter-roester.de', 'approved', 1)").lastrowid
        fp = conn.execute("INSERT INTO chocolate_producer_domains (domain_url, review_status, crawled) "
                          "VALUES ('www.maschinenshop.com', 'false_positive', 1)").lastrowid
    yield ok, fp
    with get_db() as conn:
        for tabelle in ("roaster_lot_clean", "roaster_lot_raw", "chocolate_producer_domains"):
            conn.execute(f"DELETE FROM {tabelle}")


def _vollstaendiges_lot(url: str, name: str) -> dict:
    return {"coffee_name": name, "origin_country": "Colombia", "price_fob": 7.4,
            "report_year": 2024, "source_url": url}


def test_save_lots_schreibt_die_domain_id(zwei_domains):
    from lot_persistence import save_lots

    ok, _ = zwei_domains
    save_lots([_vollstaendiges_lot("https://echter-roester.de/bericht", "Huila")],
              "Echter Roester", domain_id=ok)
    with get_db() as conn:
        assert conn.execute("SELECT domain_id FROM roaster_lot_raw").fetchone()[0] == ok


def test_migration_traegt_domain_id_ueber_den_host_nach(zwei_domains):
    ok, fp = zwei_domains
    with get_db() as conn:
        conn.execute("INSERT INTO roaster_lot_raw (roaster_name, coffee_name, source_url, "
                     "processed) VALUES ('X', 'A', 'https://maschinenshop.com/p/1', 1)")
        conn.execute("INSERT INTO roaster_lot_raw (roaster_name, coffee_name, source_url, "
                     "processed) VALUES ('Y', 'B', 'https://www.echter-roester.de/b', 1)")
        run_migrations(conn)
        zuordnung = dict(conn.execute(
            "SELECT coffee_name, domain_id FROM roaster_lot_raw").fetchall())
    assert zuordnung == {"A": fp, "B": ok}


def test_extraktion_uebergeht_abgelehnte_domains(zwei_domains):
    from lot_persistence import save_lots
    from routes_extract import extract_roaster_data

    ok, fp = zwei_domains
    save_lots([_vollstaendiges_lot("https://echter-roester.de/b", "Huila")], "Echt",
              domain_id=ok)
    save_lots([_vollstaendiges_lot("https://maschinenshop.com/p", "Espresso 250g Colombia")],
              "Shop", domain_id=fp)
    extract_roaster_data()
    with get_db() as conn:
        namen = [r[0] for r in conn.execute("SELECT coffee_name FROM roaster_lot_clean")]
    assert namen == ["Huila"]


def test_gapfill_kandidaten_ohne_abgelehnte_domains():
    import routes_gapfill
    from database import NICHT_ABGELEHNT_ROESTER

    # Seit BH-15 steckt der Filter im gemeinsamen Baustein _KANDIDATEN_BASIS.
    assert NICHT_ABGELEHNT_ROESTER in routes_gapfill._KANDIDATEN_BASIS


def test_matching_uebergeht_abgelehnte_domains():
    import inspect

    import fingerprint_matching

    quelle = inspect.getsource(fingerprint_matching)
    assert "NICHT_ABGELEHNT_ROESTER" in quelle
    assert "NICHT_ABGELEHNT_IMPORTEUR" in quelle
