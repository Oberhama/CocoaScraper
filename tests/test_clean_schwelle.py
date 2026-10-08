"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests fuer das Aufnahmekriterium von roaster_lot_clean —
              Herkunft, Menge, Preis und Jahr sind Pflicht, alles andere
              bleibt im raw-Archiv.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Beschluss vom 26.08.2026 nach der Pruefung des Crawls vom Vortag: von 1071
# Lots trugen 42 ausser dem Namen KEIN einziges Feld und 98 hoechstens eines.
# Damit laesst sich weder rechnen noch vergleichen. raw bleibt das
# vollstaendige Archiv, clean wird die Arbeitsmenge.

import pytest

from database import get_db
from extract_helpers import CLEAN_PFLICHTFELDER, fehlende_pflichtfelder


class TestFehlendePflichtfelder:
    def test_vollstaendiges_lot_wird_aufgenommen(self):
        assert fehlende_pflichtfelder("Colombia", 6.5, 2024) == []

    @pytest.mark.parametrize("werte,erwartet", [
        ((None, 6.5, 2024), ["Herkunft"]),
        (("Colombia", None, 2024), ["Preis"]),
        (("Colombia", 6.5, None), ["Jahr"]),
    ])
    def test_einzelne_luecke_wird_benannt(self, werte, erwartet):
        assert fehlende_pflichtfelder(*werte) == erwartet

    def test_mehrere_luecken_werden_alle_benannt(self):
        assert fehlende_pflichtfelder(None, None, None) == list(CLEAN_PFLICHTFELDER)

    @pytest.mark.parametrize("leer", [None, "", "   "])
    def test_leere_herkunft_zaehlt_als_fehlend(self, leer):
        assert "Herkunft" in fehlende_pflichtfelder(leer, 6.5, 2024)

    def test_null_ist_ein_gueltiger_wert_bei_zahlen(self):
        """Preis 0 ist unplausibel, aber das entscheidet der Validator — hier
        zaehlt nur, ob ueberhaupt ein Wert da ist."""
        assert fehlende_pflichtfelder("Colombia", 0.0, 0) == []

    def test_reihenfolge_ist_stabil(self):
        """Die Reihenfolge landet als Grund im Job-Summary."""
        assert fehlende_pflichtfelder(None, None, 2024) == ["Herkunft", "Preis"]

    def test_pflichtfelder_sind_genau_drei(self):
        assert CLEAN_PFLICHTFELDER == ("Herkunft", "Preis", "Jahr")

    def test_menge_entscheidet_nicht_mehr(self):
        """AENDERUNG [26.08.2026]: Der Gap-Fill-Lauf zeigte, dass volume_kg
        sich nicht beschaffen laesst — +1 bei rund 400 Versuchen. 110 Lots
        trugen Herkunft, Preis UND Jahr und scheiterten allein daran.
        """
        assert fehlende_pflichtfelder("Colombia", 6.5, 2024) == []

    def test_menge_ist_kein_parameter_mehr(self):
        """Ein Parameter, der nichts bewirkt, suggeriert eine Pruefung, die
        nicht stattfindet (vgl. F-52)."""
        import inspect

        parameter = list(inspect.signature(fehlende_pflichtfelder).parameters)
        assert "volume_kg" not in parameter
        assert parameter == ["origin_country", "price_fob", "report_year"]


class TestExtraktionNimmtNurVollstaendigeLotsAuf:
    """Der Durchstich: raw behaelt alles, clean nur das Auswertbare."""

    @pytest.fixture(autouse=True)
    def _aufraeumen(self):
        yield
        with get_db() as conn:
            conn.execute("DELETE FROM roaster_lot_clean")
            conn.execute("DELETE FROM roaster_lot_raw")

    def _lege_raw_an(self, **felder):
        basis = {
            "roaster_name": "Testroester", "coffee_name": "Huila Supremo",
            "origin_country": "Colombia", "volume_kg": 690.0,
            "price_fob": 6.5, "report_year": 2024,
            "source_url": "https://x.de/bericht", "processed": 1,
        }
        basis.update(felder)
        spalten = ", ".join(basis)
        platzhalter = ", ".join("?" for _ in basis)
        with get_db() as conn:
            conn.execute(
                f"INSERT INTO roaster_lot_raw ({spalten}) VALUES ({platzhalter})",
                tuple(basis.values()))

    def _extrahiere(self):
        from routes_extract import extract_roaster_data
        return extract_roaster_data()

    def _zaehle(self, tabelle):
        with get_db() as conn:
            return conn.execute(f"SELECT COUNT(*) FROM {tabelle}").fetchone()[0]

    def test_vollstaendiges_lot_kommt_nach_clean(self):
        self._lege_raw_an()
        ergebnis = self._extrahiere()
        assert ergebnis["extracted"] == 1
        assert self._zaehle("roaster_lot_clean") == 1

    @pytest.mark.parametrize("luecke", [
        {"price_fob": None}, {"report_year": None}, {"origin_country": None},
    ])
    def test_unvollstaendiges_lot_bleibt_in_raw(self, luecke):
        self._lege_raw_an(source_url="https://x.de/luecke", **luecke)
        ergebnis = self._extrahiere()
        assert ergebnis["extracted"] == 0
        assert self._zaehle("roaster_lot_raw") == 1, "raw darf nichts verlieren"
        assert self._zaehle("roaster_lot_clean") == 0

    def test_fehlende_menge_haelt_ein_lot_NICHT_mehr_zurueck(self):
        """Die Entscheidung vom 26.08.2026 — sie kostete zuvor 110 Lots."""
        self._lege_raw_an(source_url="https://x.de/ohne-menge", volume_kg=None)
        assert self._extrahiere()["extracted"] == 1
        assert self._zaehle("roaster_lot_clean") == 1

    def test_der_grund_wird_ausgewiesen(self):
        """Sonst sieht 'nicht uebernommen' aus wie 'nichts gefunden'."""
        self._lege_raw_an(price_fob=None, report_year=None)
        gruende = self._extrahiere()["skipped_reasons"]
        assert any(g.startswith("unvollstaendig:") for g in gruende), gruende
        assert any("Preis" in g and "Jahr" in g for g in gruende), gruende

    def test_nachgetragene_felder_fuehren_zur_uebernahme(self):
        """Der Kreislauf, auf dem die ganze Loesung beruht: Gap-Fill traegt in
        raw nach, der naechste Extraktionslauf uebernimmt.
        """
        self._lege_raw_an(source_url="https://x.de/spaeter", price_fob=None)
        assert self._extrahiere()["extracted"] == 0

        # Das tut das Gap-Filling — jetzt auf roaster_lot_raw.
        with get_db() as conn:
            conn.execute("UPDATE roaster_lot_raw SET price_fob = 7.25"
                         " WHERE source_url = 'https://x.de/spaeter'")

        assert self._extrahiere()["extracted"] == 1, (
            "Nach dem Nachtragen muss das Lot uebernommen werden"
        )
        assert self._zaehle("roaster_lot_clean") == 1

    def test_wiederholte_laeufe_erzeugen_keine_duplikate(self):
        self._lege_raw_an()
        assert self._extrahiere()["extracted"] == 1
        assert self._extrahiere()["extracted"] == 0
        assert self._zaehle("roaster_lot_clean") == 1


class TestGapFillArbeitetAufRaw:
    """Ohne diese Umstellung kaeme das Nachscrapen an die unvollstaendigen
    Lots nicht mehr heran — sie stehen ja nicht mehr in clean."""

    def test_kein_zugriff_mehr_auf_clean(self):
        """Geprueft wird der CODE, nicht die Kommentare — dort steht clean
        weiterhin, weil die Umstellung dort begruendet ist."""
        import inspect
        import re

        import routes_gapfill

        quelle = inspect.getsource(routes_gapfill)
        ohne_kommentar = " ".join(
            re.sub(r"#.*$", "", z) for z in quelle.splitlines()
        )
        # AENDERUNG [19.09.2026]: BH-15 — Gap-Fill LIEST clean jetzt, aber nur
        # um Lots auszuschliessen, die dort schon stehen (vorher 52 % der
        # Kandidaten, fuer die Extraktion unerreichbar). Das Anliegen dieses
        # Tests bleibt: Gap-Fill arbeitet auf raw und schreibt nie in clean.
        assert "UPDATE roaster_lot_clean" not in ohne_kommentar, (
            "Gap-Fill schreibt in clean statt in raw"
        )
        assert "FROM roaster_lot_clean WHERE raw_id IS NOT NULL" in ohne_kommentar
        assert "FROM roaster_lot_raw" in ohne_kommentar

    def test_alle_befuellbaren_felder_gibt_es_in_raw(self):
        from gapfill_helpers import _GAP_FILLABLE_FIELDS
        from routes_gapfill import _PRIORITY_FIELDS

        with get_db() as conn:
            spalten = {r[1] for r in conn.execute("PRAGMA table_info(roaster_lot_raw)")}
        fehlt = (set(_GAP_FILLABLE_FIELDS) | set(_PRIORITY_FIELDS)) - spalten
        assert not fehlt, f"Gap-Fill wuerde auf fehlende Spalten schreiben: {sorted(fehlt)}"

    def test_die_pflichtfelder_sind_auch_befuellbar(self):
        """Sonst koennte das Nachscrapen die Luecken gar nicht schliessen."""
        from gapfill_helpers import _GAP_FILLABLE_FIELDS

        for feld in ("origin_country", "price_fob", "report_year"):
            assert feld in _GAP_FILLABLE_FIELDS, feld
