"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-21 — Preise in fremder Waehrung werden erkannt und
              mit dem EZB-Jahreskurs nach USD umgerechnet.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-21 des Fix-Plans vom 19.09.2026.
# Root Cause: Der Prompt sagte "If prices are listed in EUR, note them as-is
# (we'll handle conversion later)" — die Umrechnung gab es nirgends, und es
# gab kein Feld fuer die Waehrung. Ein deutscher Bericht mit 8,50 EUR/kg
# landete als price_fob = 8.5 und wurde als USD ausgewertet.

import pytest

from waehrung import in_usd, normalisiere_waehrung


@pytest.mark.parametrize("roh, erwartet", [
    ("€", "EUR"), ("EUR", "EUR"), ("Euro", "EUR"), ("eur/kg", "EUR"),
    ("$", "USD"), ("US$", "USD"), ("usd", "USD"),
    ("£", "GBP"), ("GBP", "GBP"), ("CHF", "CHF"), ("NOK", "NOK"),
    ("kr", None), ("", None), (None, None),
])
def test_waehrung_wird_erkannt(roh, erwartet):
    assert normalisiere_waehrung(roh) == erwartet


def test_usd_bleibt_unveraendert():
    assert in_usd(7.4, "USD", 2022) == (7.4, None)
    assert in_usd(7.4, None, 2022) == (7.4, None)


def test_eur_mit_ezb_jahreskurs():
    betrag, flag = in_usd(8.5, "EUR", 2022)
    assert betrag == pytest.approx(8.5 * 1.0530, abs=1e-3)
    assert flag == "price_converted:EUR@1.0530"


def test_gbp_ueber_den_euro_kreuzkurs():
    betrag, _ = in_usd(10.0, "GBP", 2022)
    assert betrag == pytest.approx(10.0 * 1.0530 / 0.8528, abs=1e-2)


def test_jahr_ohne_jahreskurs_nimmt_den_vorjahreskurs_und_sagt_es():
    betrag, flag = in_usd(8.5, "EUR", 2026)
    assert betrag == pytest.approx(8.5 * 1.1300, abs=1e-3)
    assert flag == "price_converted:EUR@1.1300:kurs_2025"


def test_unbekannte_waehrung_wird_nicht_umgerechnet_aber_geflaggt():
    assert in_usd(40.0, "BRL", 2022) == (40.0, "price_currency_unconverted:BRL")


def test_ohne_jahr_wird_nicht_geraten():
    assert in_usd(8.5, "EUR", None) == (8.5, "price_currency_unconverted:EUR:ohne_jahr")


def test_extraktion_liefert_die_waehrung():
    from llm_validation import CoffeeLot, lot_model_to_dict

    lot = CoffeeLot.model_validate({"coffee_name": "Huila", "price_fob": "8,50",
                                    "price_currency": "€"})
    assert lot_model_to_dict(lot, "https://r.de/b", "R")["price_currency"] == "EUR"


class TestUebernahmeNachClean:
    """Durchstich: ein EUR-Preis in raw steht in clean als USD mit Flag."""

    @pytest.fixture(autouse=True)
    def _aufraeumen(self):
        yield
        from database import get_db
        with get_db() as conn:
            conn.execute("DELETE FROM roaster_lot_clean")
            conn.execute("DELETE FROM roaster_lot_raw")

    def _extrahiere(self, **felder):
        import json
        from database import get_db
        from routes_extract import extract_roaster_data

        basis = {"roaster_name": "Testroester", "coffee_name": "Huila Supremo",
                 "origin_country": "Colombia", "price_fob": 8.5, "report_year": 2022,
                 "source_url": "https://x.de/bericht", "processed": 1}
        basis.update(felder)
        with get_db() as conn:
            conn.execute(
                f"INSERT INTO roaster_lot_raw ({', '.join(basis)}) "
                f"VALUES ({', '.join('?' for _ in basis)})", tuple(basis.values()))
        extract_roaster_data()
        with get_db() as conn:
            zeile = conn.execute("SELECT price_fob, price_currency, validation_flags "
                                 "FROM roaster_lot_clean").fetchone()
        return zeile[0], zeile[1], json.loads(zeile[2] or "[]")

    def test_eur_wird_umgerechnet(self):
        preis, waehrung, flags = self._extrahiere(price_currency="EUR")
        assert preis == pytest.approx(8.95, abs=0.01)
        assert waehrung == "USD"
        assert "price_converted:EUR@1.0530" in flags

    def test_ohne_waehrung_bleibt_alles_wie_bisher(self):
        preis, waehrung, flags = self._extrahiere()
        assert preis == 8.5 and waehrung is None
        assert not any(f.startswith("price_") and "currency" in f or f.startswith("price_converted")
                       for f in flags)

    def test_unbekannte_waehrung_bleibt_erkennbar(self):
        preis, waehrung, flags = self._extrahiere(price_currency="BRL", price_fob=20.0)
        assert waehrung == "BRL"
        assert "price_currency_unconverted:BRL" in flags


# AENDERUNG [19.09.2026]: Befund aus der Crawl-Stichprobe vom 19.09.2026 —
# hofroester.at: der Neu-Crawl trug in vorhandene Lots den Preis nach
# (BH-13), die Waehrung aber nicht; die Euro-Preise galten als USD.
def test_nachgetragener_preis_bringt_seine_waehrung_mit():
    from database import get_db
    from lot_persistence import save_lots

    basis = {"source_url": "https://h.at/bericht.pdf", "origin_country": "Peru",
             "coffee_name": "Peru CENFROCAFE", "report_year": 2024}
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_raw")
    save_lots([basis], "Hofroester")
    save_lots([{**basis, "price_fob": 6.95, "price_currency": "EUR"}], "Hofroester")
    with get_db() as conn:
        zeilen = conn.execute("SELECT price_fob, price_currency FROM roaster_lot_raw").fetchall()
        conn.execute("DELETE FROM roaster_lot_raw")
    assert [tuple(z) for z in zeilen] == [(6.95, "EUR")]


def test_vorhandener_preis_behaelt_seine_waehrung():
    from database import get_db
    from lot_persistence import save_lots

    basis = {"source_url": "https://h.at/b2.pdf", "origin_country": "Peru",
             "coffee_name": "Peru X", "report_year": 2024, "price_fob": 7.0}
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_raw")
    save_lots([{**basis, "price_currency": "USD"}], "R")
    save_lots([{**basis, "price_currency": "EUR", "producer": "Coop"}], "R")
    with get_db() as conn:
        waehrung = conn.execute("SELECT price_currency FROM roaster_lot_raw").fetchone()[0]
        conn.execute("DELETE FROM roaster_lot_raw")
    assert waehrung == "USD"


def test_neu_crawl_traegt_waehrung_bei_gleichem_preis_nach():
    """Altbestand vor BH-21: Preis da, Waehrung fehlt — derselbe Preis erneut
    gelesen bringt die Waehrung; ein anderer Preis aendert nichts."""
    from database import get_db
    from lot_persistence import save_lots

    basis = {"source_url": "https://hrl.de/2023.pdf", "origin_country": "Brazil",
             "coffee_name": "CAVALO", "report_year": 2023, "price_fob": 6.65}
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_raw")
    save_lots([basis], "HRL")
    save_lots([{**basis, "price_currency": "EUR"}], "HRL")
    with get_db() as conn:
        zeilen = [tuple(z) for z in conn.execute(
            "SELECT price_fob, price_currency FROM roaster_lot_raw")]
        conn.execute("DELETE FROM roaster_lot_raw")
    assert zeilen == [(6.65, "EUR")]
