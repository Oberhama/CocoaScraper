"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer save_importer_lots — welche Lots gespeichert werden
              und ob verworfene Lots sichtbar gemeldet werden.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.3 des Fix-Plans.
# Im Importer-Crawl am 25.08.2026 gemessen: der Job meldete "2 Lots",
# importer_lot_raw enthielt 0 Zeilen, und im Fehler-Log stand nichts. Ursache
# war der Qualitaetsfilter, der still per `continue` verwarf, waehrend der
# Aufrufer die EXTRAHIERTEN statt der GESPEICHERTEN Lots zaehlte. Genau die
# Luecke, die F-26 fuer die Roaster-Extraktion geschlossen hat — auf dem
# Crawl-Pfad war sie geblieben.

import pytest

from database import get_db
from llm_importer import save_importer_lots


@pytest.fixture(autouse=True)
def _leere_tabelle():
    yield
    with get_db() as conn:
        conn.execute("DELETE FROM importer_lot_clean")
        conn.execute("DELETE FROM importer_lot_raw")


def _zaehle():
    with get_db() as conn:
        return conn.execute("SELECT COUNT(*) FROM importer_lot_raw").fetchone()[0]


class TestRueckmeldung:
    def test_leere_liste(self):
        ergebnis = save_importer_lots([], "Testimporteur")
        assert ergebnis == {"gespeichert": 0, "verworfen": {}}

    def test_gespeicherte_lots_werden_gezaehlt(self):
        lots = [
            {"coffee_name": "Huila Supremo", "source_url": "https://x.de/1"},
            {"coffee_name": "Cerrado", "source_url": "https://x.de/2"},
        ]
        ergebnis = save_importer_lots(lots, "Testimporteur")
        assert ergebnis["gespeichert"] == 2
        assert _zaehle() == 2

    def test_zaehler_stimmt_mit_der_datenbank_ueberein(self):
        """Der Kern des Fehlers: gemeldete und gespeicherte Zahl liefen auseinander."""
        lots = [
            {"coffee_name": "Gut", "source_url": "https://x.de/a"},
            {"origin": "Brazil", "source_url": "https://x.de/b"},   # wird verworfen
            {"ico_number": "07/1234/00042", "source_url": "https://x.de/c"},
        ]
        ergebnis = save_importer_lots(lots, "Testimporteur")
        assert ergebnis["gespeichert"] == _zaehle()

    def test_verworfene_lots_werden_ausgewiesen(self):
        """'0 Lots' darf nicht mit 'nichts gefunden' verwechselt werden."""
        lots = [{"origin": "Brazil", "source_url": "https://x.de/leer"}]
        ergebnis = save_importer_lots(lots, "Testimporteur")
        assert ergebnis["gespeichert"] == 0
        assert ergebnis["verworfen"] == {"ohne_kennzeichnendes_feld": 1}
        assert _zaehle() == 0


class TestQualitaetsfilter:
    @pytest.mark.parametrize("feld,wert", [
        ("coffee_name", "Huila Supremo"),
        ("ico_number", "07/1234/00042"),
        ("volume_kg", 690.0),
        ("volume_sacks", 12),
        ("lot_number", "L-2024-007"),
    ])
    def test_ein_kennzeichnendes_feld_genuegt(self, feld, wert):
        ergebnis = save_importer_lots(
            [{feld: wert, "source_url": "https://x.de/1"}], "Testimporteur")
        assert ergebnis["gespeichert"] == 1, f"{feld} haette genuegen muessen"

    def test_nur_herkunft_reicht_nicht(self):
        """Ein Lot ohne jede Kennzeichnung ist nicht auswertbar."""
        ergebnis = save_importer_lots(
            [{"origin": "Brazil", "source_url": "https://x.de/1"}], "Testimporteur")
        assert ergebnis["gespeichert"] == 0

    def test_navigationsmuell_in_region_leert_nur_das_feld(self):
        muell = "Startseite Shop Kontakt Impressum Datenschutz AGB Versand Retouren Blog"
        assert len(muell) > 60
        save_importer_lots(
            [{"coffee_name": "Cerrado", "region": muell,
              "source_url": "https://x.de/1"}], "Testimporteur")
        with get_db() as conn:
            zeile = conn.execute(
                "SELECT region, coffee_name FROM importer_lot_raw"
                " WHERE source_url = 'https://x.de/1'").fetchone()
        assert zeile is not None, "Das Lot selbst darf nicht verworfen werden"
        assert zeile["region"] is None
        assert zeile["coffee_name"] == "Cerrado"


class TestDuplikate:
    def test_zweites_speichern_wird_als_duplikat_gemeldet(self):
        lot = {"coffee_name": "Nyeri AA", "lot_number": "L1",
               "source_url": "https://x.de/dup"}
        assert save_importer_lots([dict(lot)], "Testimporteur")["gespeichert"] == 1
        zweites = save_importer_lots([dict(lot)], "Testimporteur")
        assert zweites["gespeichert"] == 0
        assert zweites["verworfen"] == {"duplikat": 1}
        assert _zaehle() == 1

    def test_duplikat_innerhalb_desselben_aufrufs(self):
        lot = {"coffee_name": "Nyeri AA", "source_url": "https://x.de/dup"}
        ergebnis = save_importer_lots([dict(lot), dict(lot)], "Testimporteur")
        assert ergebnis["gespeichert"] == 1
        assert ergebnis["verworfen"].get("duplikat") == 1

    def test_ohne_lot_nummer_greift_die_pruefung_trotzdem(self):
        """SQLite behandelt NULL in UNIQUE-Indizes als stets verschieden —
        die COALESCE-Pruefung faengt das ab (analog F-27)."""
        lot = {"coffee_name": "Yirgacheffe", "lot_number": None,
               "source_url": "https://x.de/nulldup"}
        save_importer_lots([dict(lot)], "Testimporteur")
        assert save_importer_lots([dict(lot)], "Testimporteur")["gespeichert"] == 0

    def test_anderer_importeur_ist_kein_duplikat(self):
        lot = {"coffee_name": "Nyeri AA", "source_url": "https://x.de/geteilt"}
        save_importer_lots([dict(lot)], "Importeur A")
        assert save_importer_lots([dict(lot)], "Importeur B")["gespeichert"] == 1
        assert _zaehle() == 2


class TestConstraintUndVorabpruefungStimmenUeberein:
    """Welle 6.3: die Vorabpruefung muss dieselben Spalten pruefen wie die
    UNIQUE-Constraint der Tabelle — sonst faellt der INSERT in den
    except-Zweig und das Lot ist weg.
    """

    def test_gleiche_lotnummer_anderer_kaffeename_ist_ein_duplikat(self):
        """Der real aufgetretene Fall (festcoffeemission.com, 3 verlorene Lots).

        UNIQUE(importer_name, lot_number) verbietet das; die alte Pruefung
        verglich zusaetzlich coffee_name und source_url und liess es durch.
        """
        save_importer_lots(
            [{"coffee_name": "Variante A", "lot_number": "L-77",
              "source_url": "https://x.de/preise"}], "Testimporteur")
        zweites = save_importer_lots(
            [{"coffee_name": "Variante B", "lot_number": "L-77",
              "source_url": "https://x.de/andere-seite"}], "Testimporteur")

        assert zweites["gespeichert"] == 0
        assert zweites["verworfen"] == {"duplikat": 1}, (
            "Muss als Duplikat erkannt werden, nicht als Datenbankfehler"
        )
        assert "db_fehler" not in zweites["verworfen"], (
            "Die IntegrityError darf gar nicht erst entstehen"
        )
        assert _zaehle() == 1

    def test_kein_db_fehler_mehr_bei_gleicher_lotnummer(self):
        lots = [
            {"coffee_name": f"Kaffee {i}", "lot_number": "L-99",
             "source_url": f"https://x.de/{i}"}
            for i in range(5)
        ]
        ergebnis = save_importer_lots(lots, "Testimporteur")
        assert ergebnis["verworfen"].get("db_fehler") is None
        assert ergebnis["gespeichert"] == 1
        assert ergebnis["verworfen"]["duplikat"] == 4

    def test_gleiche_lotnummer_anderer_importeur_bleibt_erlaubt(self):
        """Die Constraint gilt je Importeur — zwei Haeuser duerfen dieselbe
        Lot-Nummer fuehren."""
        lot = {"coffee_name": "Huila", "lot_number": "L-42",
               "source_url": "https://x.de/1"}
        assert save_importer_lots([dict(lot)], "Importeur A")["gespeichert"] == 1
        assert save_importer_lots([dict(lot)], "Importeur B")["gespeichert"] == 1
        assert _zaehle() == 2

    def test_ohne_lotnummer_greift_weiterhin_die_breite_pruefung(self):
        """Bei NULL feuert die Constraint nicht (SQLite behandelt NULL als
        stets verschieden) — dort ist die breite Pruefung der einzige Schutz."""
        lot = {"coffee_name": "Ohne Nummer", "lot_number": None,
               "source_url": "https://x.de/ohne"}
        assert save_importer_lots([dict(lot)], "Testimporteur")["gespeichert"] == 1
        assert save_importer_lots([dict(lot)], "Testimporteur")["gespeichert"] == 0

    def test_ohne_lotnummer_bleiben_verschiedene_kaffees_erhalten(self):
        """Die breite Pruefung darf nicht zu scharf werden."""
        ergebnis = save_importer_lots([
            {"coffee_name": "Kaffee A", "source_url": "https://x.de/liste"},
            {"coffee_name": "Kaffee B", "source_url": "https://x.de/liste"},
        ], "Testimporteur")
        assert ergebnis["gespeichert"] == 2
