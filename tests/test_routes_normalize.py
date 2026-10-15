"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Regressionstests fuer routes_normalize — Normalisierung muss
              auch die Clean-Tabellen erreichen (F-22 des Fix-Plans).
              Neue Datei; das Modul hatte zuvor 20 % Abdeckung.
"""
# AENDERUNG [25.08.2026]: Neue Datei zu F-22.

import json

from database import get_db
from routes_normalize import normalize_countries, normalize_units


def _aufraeumen():
    with get_db() as conn:
        conn.execute("DELETE FROM lot_match")
        for tabelle in ("roaster_lot_clean", "roaster_lot_raw",
                        "importer_lot_clean", "importer_lot_raw"):
            conn.execute(f"DELETE FROM {tabelle} WHERE 1=1")


def test_laender_normalisierung_erreicht_clean_tabelle():
    """Root Cause: normalize_countries schrieb nur nach *_raw.

    Da die Extraktion ausschliesslich noch nicht ueberfuehrte Roh-Zeilen liest,
    kamen die Korrekturen in roaster_lot_clean nie an. Der Nutzer bekam
    "N Laendernamen normalisiert" und sah im Daten-Explorer — der
    standardmaessig Clean anzeigt — keine Aenderung.
    """
    _aufraeumen()
    with get_db() as conn:
        conn.execute(
            "INSERT INTO roaster_lot_clean (roaster_name, origin_country)"
            " VALUES ('F22', 'Aethiopien')"
        )
        conn.execute(
            "INSERT INTO importer_lot_clean (importer_name, origin)"
            " VALUES ('F22', 'Kolumbien')"
        )

    ergebnis = normalize_countries()
    assert ergebnis["normalized"] >= 2

    with get_db() as conn:
        roaster = conn.execute(
            "SELECT origin_country FROM roaster_lot_clean WHERE roaster_name = 'F22'"
        ).fetchone()[0]
        importer = conn.execute(
            "SELECT origin FROM importer_lot_clean WHERE importer_name = 'F22'"
        ).fetchone()[0]
    assert roaster == "Ethiopia"
    assert importer == "Colombia"


def test_laender_normalisierung_wirkt_weiterhin_auf_raw():
    _aufraeumen()
    with get_db() as conn:
        conn.execute(
            "INSERT INTO roaster_lot_raw (roaster_name, origin_country)"
            " VALUES ('F22raw', 'Aethiopien')"
        )
    normalize_countries()
    with get_db() as conn:
        wert = conn.execute(
            "SELECT origin_country FROM roaster_lot_raw WHERE roaster_name = 'F22raw'"
        ).fetchone()[0]
    assert wert == "Ethiopia"


def test_einheiten_normalisierung_wirkt_auf_raw():
    _aufraeumen()
    with get_db() as conn:
        conn.execute(
            "INSERT INTO importer_lot_raw (importer_name, volume_sacks, volume_kg)"
            " VALUES ('F22u', 20, NULL)"
        )
    ergebnis = normalize_units()
    assert ergebnis["converted"] >= 1

    with get_db() as conn:
        kg = conn.execute(
            "SELECT volume_kg FROM importer_lot_raw WHERE importer_name = 'F22u'"
        ).fetchone()[0]
    assert kg == 1200.0


def test_clean_tabellen_haben_kein_volume_sacks():
    """Belegt, warum die Einheiten-Normalisierung dort nicht greifen kann.

    Der Fix-Plan sah vor, F-22 analog zu normalize_countries auch auf die
    Clean-Tabellen auszuweiten. Keine der beiden besitzt aber die Spalte
    volume_sacks — ein solcher Block wuerde mit "no such column" abbrechen.
    Dieser Test haelt die Annahme fest, damit sie nicht erneut getroffen wird.
    """
    with get_db() as conn:
        for tabelle in ("roaster_lot_clean", "importer_lot_clean"):
            spalten = {r[1] for r in conn.execute(f"PRAGMA table_info({tabelle})")}
            assert "volume_sacks" not in spalten
            assert "volume_kg" in spalten


def test_bereits_normalisierte_werte_zaehlen_nicht_erneut():
    _aufraeumen()
    with get_db() as conn:
        conn.execute(
            "INSERT INTO roaster_lot_clean (roaster_name, origin_country)"
            " VALUES ('F22ok', 'Ethiopia')"
        )
    assert normalize_countries()["normalized"] == 0


def test_kakao_laender_normalisierung_haelt_lieferant_und_bohnenursprung_getrennt():
    _aufraeumen()
    with get_db() as conn:
        conn.execute(
            "INSERT INTO roaster_lot_raw "
            "(roaster_name, product_source_country, product_source_region, "
            "bean_source_country, bean_source_region) "
            "VALUES ('Cocoa raw', 'Côte d''Ivoire', 'Sassandra', "
            "'Aethiopien', 'Sidama')"
        )
        conn.execute(
            "INSERT INTO roaster_lot_clean "
            "(roaster_name, product_source_country, product_source_region, "
            "bean_source_country, bean_source_region) "
            "VALUES ('Cocoa clean', 'Cote d''Ivoire', 'Sassandra', "
            "'Äthiopien', 'Sidama')"
        )

    ergebnis = normalize_countries()
    assert ergebnis["cocoa_normalized"] == 4
    assert ergebnis["normalized"] >= 4

    with get_db() as conn:
        raw = conn.execute(
            "SELECT product_source_country, product_source_region, "
            "bean_source_country, bean_source_region FROM roaster_lot_raw "
            "WHERE roaster_name = 'Cocoa raw'"
        ).fetchone()
        clean = conn.execute(
            "SELECT product_source_country, product_source_region, "
            "bean_source_country, bean_source_region FROM roaster_lot_clean "
            "WHERE roaster_name = 'Cocoa clean'"
        ).fetchone()

    assert tuple(raw) == ("Ivory Coast", "Sassandra", "Ethiopia", "Sidama")
    assert tuple(clean) == ("Ivory Coast", "Sassandra", "Ethiopia", "Sidama")
    assert normalize_countries()["cocoa_normalized"] == 0


def test_kakao_laendergruppe_normalisiert_laender_ohne_aufteilung():
    _aufraeumen()
    with get_db() as conn:
        conn.execute(
            "INSERT INTO roaster_lot_raw "
            "(roaster_name, bean_source_countries, reported_share_pct) "
            "VALUES (?, ?, ?)",
            ("Cocoa group", json.dumps(["Äthiopien", "Côte d'Ivoire"]), 80),
        )

    result = normalize_countries()
    assert result["cocoa_normalized"] == 1
    with get_db() as conn:
        row = conn.execute(
            "SELECT bean_source_countries, reported_share_pct "
            "FROM roaster_lot_raw WHERE roaster_name = 'Cocoa group'"
        ).fetchone()
    assert json.loads(row["bean_source_countries"]) == ["Ethiopia", "Ivory Coast"]
    assert row["reported_share_pct"] == 80
    assert normalize_countries()["cocoa_normalized"] == 0
