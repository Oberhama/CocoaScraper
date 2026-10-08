"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Regressionstests fuer routes_extract — Extraktions-Gate (F-09),
              Dedup-Kreislauf und FK-Abbruch (F-25) sowie die Zaehler (F-26).
              Neue Datei; das Modul hatte zuvor 16 % Abdeckung.
"""
# AENDERUNG [25.08.2026]: Neue Datei zu F-09, F-25 und F-26.

import pytest

from database import get_db
from routes_extract import extract_roaster_data


@pytest.fixture(autouse=True)
def leere_lot_tabellen():
    with get_db() as conn:
        conn.execute("DELETE FROM lot_match")
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute("DELETE FROM roaster_lot_raw")
    yield
    with get_db() as conn:
        conn.execute("DELETE FROM lot_match")
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute("DELETE FROM roaster_lot_raw")


def _raw_lot(**felder):
    """Legt eine Roh-Zeile an und liefert deren id."""
    # AENDERUNG [26.08.2026]: Die Vorlage traegt jetzt alle vier Pflichtfelder
    # (Herkunft, Menge, Preis, Jahr). Seit dem Beschluss vom 26.08.2026 nimmt
    # roaster_lot_clean nur noch vollstaendige Lots auf; ohne diese Werte
    # pruefen die Tests unten sonst versehentlich die neue Schwelle statt
    # dessen, wofuer sie geschrieben wurden (F-09 Quelltypen, F-25 Dedup-
    # Kreislauf, F-26 Zaehler). Die Schwelle selbst prueft
    # tests/test_clean_schwelle.py.
    werte = {
        "roaster_name": "Testroester",
        "origin_country": "Colombia",
        "coffee_name": "Huila Especial",
        "volume_kg": 690.0,
        "price_fob": 6.5,
        "report_year": 2024,
        "source_url": "https://example.com/transparenz",
        "source_type": "html",
        "processed": 1,
    }
    werte.update(felder)
    spalten = ", ".join(werte)
    platzhalter = ", ".join("?" for _ in werte)
    with get_db() as conn:
        cur = conn.execute(
            f"INSERT INTO roaster_lot_raw ({spalten}) VALUES ({platzhalter})",
            tuple(werte.values()),
        )
        return cur.lastrowid


def _clean_anzahl() -> int:
    with get_db() as conn:
        return conn.execute("SELECT COUNT(*) FROM roaster_lot_clean").fetchone()[0]


# ── F-09: manuelle und PDF-Lots werden nicht mehr verworfen ─────────────────


@pytest.mark.parametrize("source_type", ["html", "pdf", "llm"])
def test_alle_quelltypen_werden_uebernommen(source_type):
    """Root Cause: Das Gate liess nur source_type 'llm' oder URLs nach dem
    Muster /\\d{4}-transparency-report durch. Manuell erfasste Lots ('html')
    und ueber den PDF-Pfad gespeicherte ('pdf') landeten nie in
    roaster_lot_clean — der Nutzer bekam beim Anlegen eine Erfolgsmeldung und
    beim Extrahieren "0 Lots extrahiert"."""
    _raw_lot(source_type=source_type, coffee_name=f"Lot {source_type}")
    ergebnis = extract_roaster_data()
    assert ergebnis["extracted"] == 1, f"{source_type} wurde verworfen"
    assert _clean_anzahl() == 1


def test_beliebige_quell_url_wird_akzeptiert():
    """Das alte Muster verlangte '/JJJJ-transparency-report' in der URL."""
    _raw_lot(source_url="https://example.com/unsere-kaffees", source_type="html")
    assert extract_roaster_data()["extracted"] == 1


def test_lot_ohne_roaster_name_wird_weiterhin_uebersprungen():
    _raw_lot(roaster_name=None)
    ergebnis = extract_roaster_data()
    assert ergebnis["extracted"] == 0
    assert ergebnis["skipped_reasons"].get("no_roaster_name") == 1


# ── F-25: Dedup-Kreislauf und FK ────────────────────────────────────────────


def test_dedup_laeuft_nicht_in_einen_kreislauf():
    """Root Cause: Der Dedup loeschte die Clean-Zeile, ohne das im Rohbestand
    zu vermerken. Die Auswahl waehlte dieselben Zeilen beim naechsten Lauf
    erneut aus, fuegte sie ein und loeschte sie wieder — im Produktivbestand
    387 von 1187 Zeilen bei JEDEM Aufruf."""
    for i in range(3):
        _raw_lot(source_url=f"https://example.com/seite-{i}", report_year=2024)

    erster = extract_roaster_data()
    assert erster["extracted"] == 3
    assert erster["dedup_removed"] == 2
    assert _clean_anzahl() == 1

    zweiter = extract_roaster_data()
    assert zweiter["extracted"] == 0, "Kreislauf laeuft weiter"
    assert zweiter.get("dedup_removed", 0) == 0
    assert _clean_anzahl() == 1


def test_dedup_markiert_die_rohzeilen():
    for i in range(2):
        _raw_lot(source_url=f"https://example.com/s-{i}", report_year=2024)
    extract_roaster_data()

    with get_db() as conn:
        markiert = conn.execute(
            "SELECT COUNT(*) FROM roaster_lot_raw WHERE dedup_skipped = 1"
        ).fetchone()[0]
    assert markiert == 1


def test_dedup_scheitert_nicht_an_bestehenden_matches():
    """Root Cause: lot_match.roaster_lot_id ist ein FK auf roaster_lot_clean.
    Bei foreign_keys=ON scheiterte das DELETE des Dedups, der IntegrityError
    wurde als HTTP 500 gemeldet — nachdem die Transaktion und damit die
    gesamte erfolgreiche Extraktion zurueckgerollt war."""
    _raw_lot(source_url="https://example.com/a", report_year=2024)
    extract_roaster_data()

    with get_db() as conn:
        clean_id = conn.execute("SELECT id FROM roaster_lot_clean").fetchone()[0]
        conn.execute(
            "INSERT INTO importer_lot_clean (importer_name) VALUES ('X')"
        )
        imp_id = conn.execute("SELECT id FROM importer_lot_clean").fetchone()[0]
        conn.execute(
            "INSERT INTO lot_match (roaster_lot_id, importer_lot_id, match_score,"
            " confidence_level) VALUES (?, ?, 90.0, 'high')",
            (clean_id, imp_id),
        )

    # Zweite, semantisch gleiche Zeile erzwingt einen Dedup-Loeschvorgang
    _raw_lot(source_url="https://example.com/b", report_year=2024,
             price_fob=6.5, volume_kg=1200)
    ergebnis = extract_roaster_data()

    assert "error" not in ergebnis, f"Extraktion abgebrochen: {ergebnis}"
    assert _clean_anzahl() == 1


# ── F-26: Zaehler ───────────────────────────────────────────────────────────


def test_zaehler_meldet_nur_echte_einfuegungen():
    """INSERT OR IGNORE verwarf Zeilen an der UNIQUE-Constraint auf raw_id,
    der Zaehler stieg trotzdem — 'N extrahiert' passte nicht zur Datenlage."""
    raw_id = _raw_lot()
    assert extract_roaster_data()["extracted"] == 1

    # Clean-Zeile entfernen, aber dedup_skipped NICHT setzen: die Roh-Zeile
    # wird erneut ausgewaehlt, der INSERT OR IGNORE greift aber nicht mehr.
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute(
            "INSERT INTO roaster_lot_clean (raw_id, roaster_name) VALUES (?, 'Anders')",
            (raw_id,),
        )

    ergebnis = extract_roaster_data()
    assert ergebnis["extracted"] == 0
    assert ergebnis["message"].startswith("Keine neuen")


def test_importer_extraktion_meldet_skip_gruende():
    """skipped_reasons fehlte in diesem Endpoint komplett."""
    from routes_extract import extract_importer_data

    with get_db() as conn:
        conn.execute("DELETE FROM importer_lot_clean")
        conn.execute("DELETE FROM importer_lot_raw")
        conn.execute(
            "INSERT INTO importer_lot_raw (importer_name, coffee_name, parsed)"
            " VALUES ('Imp', 'Lot A', 1)"
        )
    ergebnis = extract_importer_data()
    assert ergebnis["extracted"] == 1
    assert "skipped_reasons" in ergebnis


# ── F-27: NULL-sichere Duplikatserkennung manueller Lots ────────────────────


def test_manuelles_lot_ohne_ico_wird_als_duplikat_erkannt():
    """Root Cause: Die UNIQUE-Constraint umfasst ico_number. In SQLite gelten
    NULL-Werte im Index als verschieden — beim Regelfall der Handerfassung
    (ohne ICO-Nummer) griff sie also nie. Ein Doppelklick auf das Formular
    erzeugte stille Doppelerfassungen."""
    from routes_data import ManualLotInput, add_roaster_lot

    eingabe = ManualLotInput(
        roaster_name="Handerfassung",
        origin_country="Colombia",
        coffee_name="Huila Lot",
        price_fob=6.5,
        source_url="https://example.com/transparenz",
    )
    erst = add_roaster_lot(eingabe)
    zweit = add_roaster_lot(eingabe)

    assert erst["duplicate"] is False
    assert zweit["duplicate"] is True, "Duplikat nicht erkannt"

    with get_db() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM roaster_lot_raw WHERE roaster_name = 'Handerfassung'"
        ).fetchone()[0]
    assert n == 1, f"{n} Zeilen statt 1"


def test_unterschiedliche_manuelle_lots_bleiben_getrennt():
    from routes_data import ManualLotInput, add_roaster_lot

    basis = dict(roaster_name="Handerfassung", origin_country="Colombia",
                 source_url="https://example.com/t")
    add_roaster_lot(ManualLotInput(coffee_name="Lot A", **basis))
    zweit = add_roaster_lot(ManualLotInput(coffee_name="Lot B", **basis))
    assert zweit["duplicate"] is False

    with get_db() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM roaster_lot_raw WHERE roaster_name = 'Handerfassung'"
        ).fetchone()[0]
    assert n == 2


def test_manuelles_importer_lot_ohne_lotnummer():
    """UNIQUE(importer_name, lot_number) greift ohne lot_number ebenfalls nie."""
    from routes_data import ManualImporterLotInput, add_importer_lot

    with get_db() as conn:
        # Reihenfolge beachten: importer_lot_clean.raw_id ist ein FK.
        conn.execute("DELETE FROM importer_lot_clean")
        conn.execute("DELETE FROM importer_lot_raw")

    eingabe = ManualImporterLotInput(
        importer_name="Testimporteur", coffee_name="Spot Lot", origin="Brazil"
    )
    assert add_importer_lot(eingabe)["duplicate"] is False
    assert add_importer_lot(eingabe)["duplicate"] is True

    with get_db() as conn:
        n = conn.execute("SELECT COUNT(*) FROM importer_lot_raw").fetchone()[0]
    assert n == 1
