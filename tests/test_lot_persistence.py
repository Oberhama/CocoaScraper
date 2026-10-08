"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer Deduplizierung und Qualitaetsgates beim Speichern von
              Roaster- und Importer-Lots.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# lot_persistence.py lag bei 45 %, llm_importer.py bei 0 %. Beide Module
# entscheiden, welche Lots ueberhaupt in die Datenbank kommen — ein zu
# scharfes Gate verwirft still echte Daten, ein zu weites laesst Duplikate
# durch. Beides faellt ohne Test erst in der Auswertung auf.

import pytest

from database import get_db
from llm_importer import dedup_importer_lots
from lot_persistence import dedup_lots, roaster_lot_exists, save_lots


def _lot(**felder):
    basis = {
        "origin_country": "Colombia",
        "ico_number": None,
        "coffee_name": "Huila Supremo",
        "price_fob": 3.20,
    }
    basis.update(felder)
    return basis


class TestDedupLots:
    def test_leere_liste(self):
        assert dedup_lots([]) == []

    def test_identische_lots_kollabieren(self):
        assert len(dedup_lots([_lot(), _lot()])) == 1

    def test_unterschiedlicher_preis_bleibt(self):
        assert len(dedup_lots([_lot(price_fob=3.20), _lot(price_fob=4.10)])) == 2

    def test_unterschiedliche_ico_bleibt(self):
        assert len(dedup_lots([_lot(ico_number="07/1234/00042"), _lot()])) == 2

    def test_reihenfolge_bleibt_erhalten(self):
        lots = [_lot(coffee_name="A"), _lot(coffee_name="B"), _lot(coffee_name="A")]
        namen = [l["coffee_name"] for l in dedup_lots(lots)]
        assert namen == ["A", "B"]

    def test_fehlende_schluessel_werfen_nicht(self):
        assert len(dedup_lots([{}, {}])) == 1


class TestDedupImporterLots:
    def test_identische_kollabieren(self):
        lot = {"origin": "Brazil", "ico_number": "", "coffee_name": "Cerrado",
               "lot_number": "L1"}
        assert len(dedup_importer_lots([dict(lot), dict(lot)])) == 1

    def test_komplett_leere_lots_kollabieren_NICHT(self):
        """Bewusstes Verhalten: leere Schluessel sind kein Beleg fuer Gleichheit.

        Wuerden sie kollabieren, blieben von zehn unterschiedlichen Lots ohne
        Kennung genau einer uebrig.
        """
        leer = {"origin": "", "ico_number": "", "coffee_name": "", "lot_number": ""}
        assert len(dedup_importer_lots([dict(leer), dict(leer), dict(leer)])) == 3

    def test_teilweise_gefuellt_wird_dedupliziert(self):
        lot = {"origin": "", "ico_number": "", "coffee_name": "Cerrado",
               "lot_number": ""}
        assert len(dedup_importer_lots([dict(lot), dict(lot)])) == 1


class TestQualitaetsgates:
    """save_lots gegen die Temp-DB aus conftest."""

    def _zaehle_raw(self):
        with get_db() as conn:
            return conn.execute("SELECT COUNT(*) FROM roaster_lot_raw").fetchone()[0]

    @pytest.fixture(autouse=True)
    def _aufraeumen(self):
        yield
        with get_db() as conn:
            conn.execute("DELETE FROM roaster_lot_clean")
            conn.execute("DELETE FROM roaster_lot_raw")

    def test_lot_nur_mit_land_wird_verworfen(self):
        """Ein Lot ohne Preis, ICO, Namen und Volumen traegt keine Information."""
        vorher = self._zaehle_raw()
        save_lots([{"origin_country": "Colombia", "source_url": "https://x.de/a"}],
                  "Testroester")
        assert self._zaehle_raw() == vorher

    # AENDERUNG [19.09.2026]: BH-20 — ein Name allein genuegt nicht mehr
    # (siehe test_name_allein_braucht_ein_lotmerkmal). Die 108 raw-Lots, die
    # nur Name und Land trugen, waren fast ausnahmslos Shop-Artikel.
    @pytest.mark.parametrize("feld,wert", [
        ("price_fob", 3.2),
        ("ico_number", "07/1234/00042"),
        ("volume_kg", 690.0),
        ("volume_sacks", 12),
    ])
    def test_ein_einziges_nutzfeld_genuegt(self, feld, wert):
        vorher = self._zaehle_raw()
        save_lots([{"origin_country": "Colombia", "source_url": "https://x.de/b",
                    feld: wert}], "Testroester")
        assert self._zaehle_raw() == vorher + 1, f"{feld} haette genuegen muessen"

    # AENDERUNG [19.09.2026]: BH-20 des Fix-Plans vom 19.09.2026.
    # Root Cause: Ein coffee_name allein reichte zum Speichern. Auf Shop-Seiten
    # machte die Bilderkennung so aus Produktlisten "Lots" (qavashop.com:
    # "Colombian Santa Monica 250g"). Gemessen: 148 raw-Lots ohne Preis,
    # Menge und ICO; echte Berichtslots darunter tragen einen Produzenten
    # (changeoftone: 9 von 10), Shop-Artikel nur Name, Land, Region.
    @pytest.mark.parametrize("merkmal,wert", [
        ("producer", "Marysabel Caballero"),
        ("report_year", 2024),
        ("lot_number", "L-42"),
    ])
    def test_name_mit_lotmerkmal_wird_gespeichert(self, merkmal, wert):
        vorher = self._zaehle_raw()
        save_lots([{"coffee_name": "Huila", "origin_country": "Colombia",
                    "source_url": "https://x.de/m", merkmal: wert}], "Testroester")
        assert self._zaehle_raw() == vorher + 1

    def test_name_allein_braucht_ein_lotmerkmal(self):
        vorher = self._zaehle_raw()
        ergebnis = save_lots([{"coffee_name": "Colombian Santa Monica 250g",
                               "origin_country": "Colombia", "region": "Huila",
                               "source_url": "https://shop.example/single-origin"}],
                             "Testroester")
        assert self._zaehle_raw() == vorher
        assert ergebnis["verworfen"] == {"ohne_lotmerkmal": 1}

    def test_navigationsmuell_in_region_wird_geleert_nicht_verworfen(self):
        """Das Lot bleibt erhalten — nur das unbrauchbare Feld faellt weg."""
        muell = "Startseite Shop Kontakt Impressum Datenschutz AGB Versand Retouren Blog"
        assert len(muell) > 60
        save_lots([{"origin_country": "Peru", "coffee_name": "Cajamarca", "price_fob": 7.0,
                    "region": muell, "source_url": "https://x.de/c"}], "Testroester")
        with get_db() as conn:
            zeile = conn.execute(
                "SELECT region, coffee_name FROM roaster_lot_raw"
                " WHERE source_url = 'https://x.de/c'").fetchone()
        assert zeile is not None, "Das Lot selbst darf nicht verworfen werden"
        assert zeile["region"] is None
        assert zeile["coffee_name"] == "Cajamarca"

    def test_duplikat_wird_beim_zweiten_speichern_uebersprungen(self):
        lot = {"origin_country": "Kenya", "coffee_name": "Nyeri AA",
               "source_url": "https://x.de/d"}
        save_lots([dict(lot)], "Testroester")
        nach_erstem = self._zaehle_raw()
        save_lots([dict(lot)], "Testroester")
        assert self._zaehle_raw() == nach_erstem


class TestRoasterLotExists:
    @pytest.fixture(autouse=True)
    def _aufraeumen(self):
        yield
        with get_db() as conn:
            conn.execute("DELETE FROM roaster_lot_clean")
            conn.execute("DELETE FROM roaster_lot_raw")

    def test_ohne_ico_nummer_wird_das_duplikat_trotzdem_erkannt(self):
        """F-27: SQLite behandelt NULL in UNIQUE-Indizes als stets verschieden.

        Genau deshalb reichte die Constraint nicht und die Handerfassung
        meldete bei jedem Doppelklick "hinzugefuegt".
        """
        # AENDERUNG [19.09.2026]: BH-20 — report_year als Lot-Merkmal, damit
        # das Lot die Mindestdaten-Regel besteht (Anliegen hier: F-27).
        lot = {"origin_country": "Ethiopia", "coffee_name": "Yirgacheffe",
               "ico_number": None, "source_url": "https://x.de/e", "report_year": 2024}
        save_lots([dict(lot)], "Testroester")
        with get_db() as conn:
            assert roaster_lot_exists(conn, lot, "Testroester") is True

    def test_anderes_lot_gilt_nicht_als_duplikat(self):
        with get_db() as conn:
            assert roaster_lot_exists(
                conn,
                {"origin_country": "Brazil", "coffee_name": "Neu",
                 "source_url": "https://x.de/unbekannt"},
                "Testroester") is False


class TestRueckmeldungVonSaveLots:
    """save_lots meldet, was tatsaechlich gespeichert wurde.

    Root Cause: Die Funktion verwarf Lots an drei Stellen per `continue` und
    meldete nichts zurueck; der Aufrufer zaehlte `total_lots += len(lots)` —
    also die EXTRAHIERTEN Lots. Gemessen im Roaster-Crawl vom 25.08.2026 nach
    zehn Domains: 312 gemeldet, 275 in roaster_lot_raw. 37 Lots (12 %)
    erschienen im Fortschritt, ohne je in der Datenbank zu landen.
    Dieselbe Luecke wie zuvor auf der Importer-Seite.
    """

    @pytest.fixture(autouse=True)
    def _aufraeumen(self):
        yield
        with get_db() as conn:
            conn.execute("DELETE FROM roaster_lot_clean")
            conn.execute("DELETE FROM roaster_lot_raw")

    def _zaehle(self):
        with get_db() as conn:
            return conn.execute("SELECT COUNT(*) FROM roaster_lot_raw").fetchone()[0]

    def test_leere_liste(self):
        assert save_lots([], "Testroester") == {"gespeichert": 0, "verworfen": {}}

    def test_gespeicherte_lots_werden_gezaehlt(self):
        lots = [
            # AENDERUNG [19.09.2026]: BH-20 — report_year als Lot-Merkmal
            {"origin_country": "Peru", "coffee_name": "A", "source_url": "https://x.de/1",
             "report_year": 2024},
            {"origin_country": "Peru", "coffee_name": "B", "source_url": "https://x.de/2",
             "report_year": 2024},
        ]
        assert save_lots(lots, "Testroester")["gespeichert"] == 2

    def test_zaehler_stimmt_mit_der_datenbank_ueberein(self):
        """Der Kern des Fehlers: gemeldete und gespeicherte Zahl liefen auseinander."""
        lots = [
            {"origin_country": "Peru", "coffee_name": "Gut", "source_url": "https://x.de/a"},
            {"origin_country": "Peru", "source_url": "https://x.de/b"},   # verworfen
            {"origin_country": "Peru", "ico_number": "07/1234/1", "source_url": "https://x.de/c"},
        ]
        assert save_lots(lots, "Testroester")["gespeichert"] == self._zaehle()

    def test_verworfene_lots_werden_ausgewiesen(self):
        ergebnis = save_lots(
            [{"origin_country": "Peru", "source_url": "https://x.de/leer"}], "Testroester")
        assert ergebnis["gespeichert"] == 0
        assert ergebnis["verworfen"] == {"ohne_kennzeichnendes_feld": 1}

    def test_duplikat_wird_als_solches_gemeldet(self):
        # AENDERUNG [19.09.2026]: BH-20 — report_year als Lot-Merkmal
        lot = {"origin_country": "Kenya", "coffee_name": "Nyeri",
               "source_url": "https://x.de/dup", "report_year": 2024}
        assert save_lots([dict(lot)], "Testroester")["gespeichert"] == 1
        zweites = save_lots([dict(lot)], "Testroester")
        assert zweites["gespeichert"] == 0
        assert zweites["verworfen"] == {"duplikat": 1}

    def test_navigationsmuell_verwirft_das_lot_nicht(self):
        muell = "Startseite Shop Kontakt Impressum Datenschutz AGB Versand Retouren Blog"
        ergebnis = save_lots(
            # AENDERUNG [19.09.2026]: BH-20 — report_year als Lot-Merkmal
            [{"origin_country": "Peru", "coffee_name": "Cajamarca", "region": muell,
              "source_url": "https://x.de/muell", "report_year": 2024}], "Testroester")
        assert ergebnis["gespeichert"] == 1, "Nur das Feld faellt weg, nicht das Lot"

    def test_beide_speicherwege_melden_dasselbe_format(self):
        """Roaster und Importer duerfen hier nicht auseinanderlaufen."""
        from llm_importer import save_importer_lots

        r = save_lots([], "X")
        i = save_importer_lots([], "X")
        assert r.keys() == i.keys() == {"gespeichert", "verworfen"}


class TestLadenartikelWerdenAussortiert:
    """Gefunden bei der Pruefung des Crawls vom 25.08.2026.

    Der Qualitaetsfilter liess jeden Datensatz mit einem coffee_name durch.
    Auf Shop-Startseiten extrahierte das Modell dadurch Waagen, Abonnements
    und Probierpakete als Kaffeepartien — 26 von 1071 Lots.
    """

    @pytest.fixture(autouse=True)
    def _aufraeumen(self):
        yield
        with get_db() as conn:
            conn.execute("DELETE FROM roaster_lot_clean")
            conn.execute("DELETE FROM roaster_lot_raw")

    @pytest.mark.parametrize("name", [
        "Timemore Black Mirror Coffee Scale",
        "Hario V60 Drip Coffee Scale",
        "Coffee of the Month Subscription",
        "Free Shipping Sample Pack 3x100g",
        "The Fermentation Project Tasting Set",
        "Geschenkgutschein 50 EUR",
        "Kaffeemuehle Comandante C40",
    ])
    def test_ladenartikel_werden_verworfen(self, name):
        """Die real aufgetretenen Faelle."""
        ergebnis = save_lots(
            [{"coffee_name": name, "origin_country": "Peru",
              "source_url": "https://x.de/shop"}], "Testroester")
        assert ergebnis["gespeichert"] == 0
        assert ergebnis["verworfen"] == {"kein_kaffee_artikel": 1}

    @pytest.mark.parametrize("name", [
        "Blend washed",
        "Espresso di Fenice",
        "Los Pirineos Pacamara",
        "Ethiopia Yirgacheffe CHELBESA Natural",
        "Colombia El Diviso",
        "Burundi, Izuba washed (Ryamukona und Mugoyi)",
    ])
    def test_echte_partien_kommen_weiterhin_durch(self, name):
        """Der Filter muss eng bleiben: ein Blend kann eine echte gehandelte
        Partie sein — Quijote Kaffee fuehrt 'Blend washed' mit Herkunft,
        Kooperative und FOB-Preis im Transparenzbericht."""
        ergebnis = save_lots(
            [{"coffee_name": name, "origin_country": "Peru", "price_fob": 6.5,
              "source_url": f"https://x.de/{abs(hash(name))}"}], "Testroester")
        assert ergebnis["gespeichert"] == 1, f"{name} faelschlich verworfen"

    def test_leerer_name_ist_kein_ladenartikel(self):
        from product_filter import ist_kein_kaffee_artikel

        for leer in (None, "", "   "):
            assert ist_kein_kaffee_artikel(leer) is False

    def test_beide_speicherwege_filtern_gleich(self):
        """Roaster und Importer duerfen hier nicht auseinanderlaufen."""
        from llm_importer import save_importer_lots

        artikel = {"coffee_name": "Hario V60 Drip Coffee Scale",
                   "source_url": "https://x.de/geraet"}
        assert save_lots([dict(artikel)], "X")["verworfen"] == {"kein_kaffee_artikel": 1}
        assert save_importer_lots([dict(artikel)], "X")["verworfen"] == {"kein_kaffee_artikel": 1}


class TestFilterUnterscheidetWortgrenzeUndKompositum:
    """Beim Testen des Filters sofort aufgefallen — zwei gegenlaeufige Fallen.

    Zu locker: "Mugoyi" (ein echter Partiename) enthaelt "mug".
    Zu streng : "Kaffeemuehle" enthaelt "muehle", aber im Deutschen werden
                Zusammensetzungen zusammengeschrieben.
    Deshalb zwei Listen mit unterschiedlicher Pruefung.
    """

    @pytest.mark.parametrize("name", [
        "Burundi, Izuba washed (Ryamukona und Mugoyi)",
        "Finca La Prensa",
        "Gachatha Espresso",
        "Colombia El Diviso",
    ])
    def test_eigennamen_mit_zufaelliger_zeichenfolge_kommen_durch(self, name):
        from product_filter import ist_kein_kaffee_artikel

        assert ist_kein_kaffee_artikel(name) is False, name

    @pytest.mark.parametrize("name", [
        "Kaffeemuehle Comandante C40",
        "Kaffeewaage digital",
        "Geschenkgutschein 50 EUR",
        "Milchaufschaeumer Set",
    ])
    def test_deutsche_zusammensetzungen_werden_erkannt(self, name):
        from product_filter import ist_kein_kaffee_artikel

        assert ist_kein_kaffee_artikel(name) is True, name

    @pytest.mark.parametrize("name", ["Coffee Mug", "Coffee Mugs", "Digital Scale"])
    def test_plural_wird_mitgefangen(self, name):
        from product_filter import ist_kein_kaffee_artikel

        assert ist_kein_kaffee_artikel(name) is True, name

    def test_beide_listen_sind_ueberschneidungsfrei(self):
        from product_filter import KEIN_KAFFEE_TEILWORT, KEIN_KAFFEE_WORTGRENZE

        doppelt = set(KEIN_KAFFEE_WORTGRENZE) & set(KEIN_KAFFEE_TEILWORT)
        assert not doppelt, f"In beiden Listen: {sorted(doppelt)}"

    def test_wortgrenzen_liste_enthaelt_nur_kurze_einzelwoerter(self):
        """Mehrteilige Begriffe gehoeren in die Teilwort-Liste — dort sind sie
        lang genug, dass ein Zufallstreffer ausgeschlossen ist."""
        from product_filter import KEIN_KAFFEE_WORTGRENZE

        mehrteilig = [b for b in KEIN_KAFFEE_WORTGRENZE if " " in b]
        assert not mehrteilig, f"Mehrteilig in der Wortgrenzen-Liste: {mehrteilig}"


# AENDERUNG [21.09.2026]: Befund aus dem Neu-Crawl von hotroastedlove.de.
# Root Cause: Die Qualitaetspruefung verlangte EINES von Preis, ICO, Name oder
# Menge. Die Bilderkennung lieferte fuer den Bericht 2021 fuenfzehn Zeilen mit
# Preis, Menge und Jahr, aber OHNE Namen und OHNE Herkunft. Solche Zeilen sind
# keinem Lot zuzuordnen (die Dublettenpruefung greift nicht, sie legen sich als
# Doppel neben die vorhandenen Lots) und erreichen clean nie, weil die Herkunft
# dort Pflichtfeld ist.
def test_lot_ohne_name_und_herkunft_wird_verworfen():
    from database import get_db
    from lot_persistence import save_lots

    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_raw")
    ergebnis = save_lots([{"source_url": "https://hrl.de/2021.pdf", "price_fob": 13.5,
                           "price_currency": "EUR", "volume_kg": 120.0, "report_year": 2021}],
                         "HRL")
    with get_db() as conn:
        anzahl = conn.execute("SELECT COUNT(*) FROM roaster_lot_raw").fetchone()[0]
        conn.execute("DELETE FROM roaster_lot_raw")
    assert anzahl == 0
    assert ergebnis["verworfen"] == {"nicht_zuordenbar": 1}


def test_herkunft_allein_genuegt_zur_zuordnung():
    """Ein Lot mit Herkunft und Preis bleibt erhalten — es ist auswertbar."""
    from database import get_db
    from lot_persistence import save_lots

    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_raw")
    save_lots([{"source_url": "https://hrl.de/2021.pdf", "origin_country": "Brazil",
                "price_fob": 13.5, "report_year": 2021}], "HRL")
    with get_db() as conn:
        anzahl = conn.execute("SELECT COUNT(*) FROM roaster_lot_raw").fetchone()[0]
        conn.execute("DELETE FROM roaster_lot_raw")
    assert anzahl == 1
