"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Export-Endpoints — ZIP-Sammelexport, Einzeltabelle
              und die konsistente SQLite-Kopie.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# routes_export.py lag bei 47 %. F-40 hat hier zwei Fehler behoben, die beide
# nur bei genauem Hinsehen auffielen: eine WAL-unvollstaendige Kopie und ein
# DB_PATH, den die Test-Fixture nicht umbiegen konnte. Der zweite ist der
# gefaehrlichere — ein Test fuer diesen Endpoint haette die PRODUKTIV-Datenbank
# ausgeliefert (Datenverlust-Vorfall 10.06.2026).

import io
import sqlite3
import zipfile

import pytest

import database
from database import get_db
from routes_export import (
    DOWNLOADABLE_TABLES,
    EXPORT_TABLES,
    download_csv,
    export_cocoa_csv,
    export_csv,
    export_sqlite,
)


class TestPfadSicherheit:
    def test_der_export_liest_den_pfad_zur_laufzeit(self):
        """F-40: `from database import DB_PATH` kopierte den Wert beim Import.

        Ohne diese Eigenschaft wuerde der Test unten gegen data/cscts.db
        laufen statt gegen die Temp-Datenbank.
        """
        import routes_export

        assert not hasattr(routes_export, "DB_PATH"), (
            "routes_export haelt wieder eine eigene Kopie des Pfades"
        )

    def test_fixture_hat_den_pfad_wirklich_umgebogen(self):
        assert "cscts.db" not in database.DB_PATH or "Temp" in database.DB_PATH or \
               "tmp" in database.DB_PATH.lower(), (
            f"DB_PATH zeigt auf {database.DB_PATH} — Tests duerfen nie gegen die "
            f"Produktivdatenbank laufen"
        )


class TestExportCsv:
    def test_zip_enthaelt_jede_konfigurierte_tabelle(self):
        antwort = export_csv()
        with zipfile.ZipFile(io.BytesIO(antwort.body)) as zf:
            enthalten = set(zf.namelist())
        assert enthalten == set(EXPORT_TABLES.values())

    def test_antwort_ist_ein_download(self):
        antwort = export_csv()
        assert antwort.media_type == "application/zip"
        assert "attachment" in antwort.headers["content-disposition"]

    def test_jede_datei_hat_eine_kopfzeile(self):
        with get_db() as conn:
            conn.execute(
                "INSERT INTO roaster_lot_clean (roaster_name, origin_country,"
                " coffee_name, source_url) VALUES (?, ?, ?, ?)",
                ("Exportroester", "Peru", "Cajamarca", "https://x.de/export"))
        try:
            antwort = export_csv()
            with zipfile.ZipFile(io.BytesIO(antwort.body)) as zf:
                inhalt = zf.read("roaster_lots.csv").decode("utf-8")
            assert "roaster_name" in inhalt.splitlines()[0]
            assert "Exportroester" in inhalt
        finally:
            with get_db() as conn:
                conn.execute("DELETE FROM roaster_lot_clean"
                             " WHERE source_url = 'https://x.de/export'")

    def test_cocoa_csv_enthaelt_nur_kakao_beschaffungseintraege(self):
        with get_db() as conn:
            conn.execute(
                "INSERT INTO roaster_lot_clean (company, roaster_name, origin_country,"
                " coffee_name, product_type, bean_source_country, source_url)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("Kakaohersteller", "Kakaohersteller", "Ghana", "Altbestand", None, None,
                 "https://x.de/cocoa-export-legacy"),
            )
            conn.execute(
                "INSERT INTO roaster_lot_clean (company, roaster_name, origin_country,"
                " coffee_name, product_type, bean_source_country, source_url)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("Schokoladenhaus", "Schokoladenhaus", None, None, "cocoa_beans", "Ghana",
                 "https://x.de/cocoa-export-current"),
            )
        try:
            antwort = export_cocoa_csv()
            inhalt = antwort.body.decode("utf-8")
            assert antwort.media_type == "text/csv"
            assert "Schokoladenhaus" in inhalt
            assert "Kakaohersteller" not in inhalt
            assert "coffee_name" not in inhalt.splitlines()[0]
        finally:
            with get_db() as conn:
                conn.execute(
                    "DELETE FROM roaster_lot_clean WHERE source_url IN (?, ?)",
                    ("https://x.de/cocoa-export-legacy",
                     "https://x.de/cocoa-export-current"),
                )

    def test_export_wird_protokolliert(self):
        export_csv()
        with get_db() as conn:
            assert conn.execute(
                "SELECT COUNT(*) FROM audit_log WHERE action = 'csv_export'"
            ).fetchone()[0] >= 1


class TestDownloadCsv:
    @pytest.mark.parametrize("tabelle", sorted(DOWNLOADABLE_TABLES))
    def test_erlaubte_tabellen_liefern_csv(self, tabelle):
        antwort = download_csv(tabelle)
        assert antwort.media_type == "text/csv"
        assert f"filename={tabelle}.csv" in antwort.headers["content-disposition"]

    @pytest.mark.parametrize("verboten", [
        "app_settings", "sqlite_master", "roaster_lot_raw; DROP TABLE x", "",
    ])
    def test_nicht_freigegebene_tabellen_werden_abgelehnt(self, verboten):
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as fehler:
            download_csv(verboten)
        assert fehler.value.status_code == 400

    def test_whitelist_enthaelt_alle_zip_tabellen(self):
        """Sonst laesst sich eine Tabelle sammeln, aber nicht einzeln laden."""
        assert set(EXPORT_TABLES) <= DOWNLOADABLE_TABLES


class TestExportSqlite:
    def test_kopie_ist_lesbar_und_vollstaendig(self):
        """F-40: im WAL-Modus fehlten der Hauptdatei die letzten Transaktionen."""
        with get_db() as conn:
            conn.execute(
                "INSERT INTO roaster_lot_clean (roaster_name, origin_country,"
                " coffee_name, source_url) VALUES (?, ?, ?, ?)",
                ("WalTest", "Kenya", "Nyeri", "https://x.de/wal"))

        antwort = export_sqlite()
        try:
            kopie = sqlite3.connect(antwort.path)
            try:
                treffer = kopie.execute(
                    "SELECT COUNT(*) FROM roaster_lot_clean"
                    " WHERE source_url = 'https://x.de/wal'").fetchone()[0]
            finally:
                kopie.close()
            assert treffer == 1, (
                "Die frisch geschriebene Zeile fehlt in der Kopie — genau der "
                "WAL-Fehler aus F-40"
            )
        finally:
            with get_db() as conn:
                conn.execute("DELETE FROM roaster_lot_clean"
                             " WHERE source_url = 'https://x.de/wal'")

    def test_kopie_traegt_das_vollstaendige_schema(self):
        antwort = export_sqlite()
        kopie = sqlite3.connect(antwort.path)
        try:
            tabellen = {z[0] for z in kopie.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        finally:
            kopie.close()
        assert set(EXPORT_TABLES) <= tabellen

    def test_temp_datei_wird_nach_dem_download_entfernt(self):
        import os

        from routes_export import _loesche_datei

        antwort = export_sqlite()
        assert os.path.exists(antwort.path)
        _loesche_datei(antwort.path)
        assert not os.path.exists(antwort.path)

    def test_loeschen_einer_fehlenden_datei_wirft_nicht(self):
        from routes_export import _loesche_datei

        _loesche_datei("gibt-es-nicht-12345.db")
