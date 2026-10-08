"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Trade-Orchestrierung — Jahresfenster,
              Exporter-Zuordnung und das Zusammenfuehren kollidierender
              Records vor dem UPSERT.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# trade_pipeline.py lag bei 45 %. _match_and_pair ist die Stelle, an der im
# Trase-Lauf rund 3 % der Records verlorengingen: mehrere Toechter loesen auf
# dieselbe Gruppe und denselben UPSERT-Key auf, und der UPSERT ueberschrieb
# das Volumen, statt es zu summieren. Ein Verlust, den man in der Auswertung
# nicht sieht — die Zahlen sind einfach zu niedrig.

from datetime import date

import pytest

from trade_models import TradeFlowRecord
from trade_pipeline import CONNECTORS, DEFAULT_YEARS_BACK, _match_and_pair, _years_range


def _record(**felder):
    basis = dict(
        source="trase",
        exporter_name_source="Sucafina Brasil Ltda",
        origin_country="Brazil",
        # Konvention aus trade_models: '' bedeutet "nicht spezifiziert",
        # nicht None — beide Felder sind Teil des UPSERT-Schluessels.
        origin_region="",
        destination_country="Germany",
        period="2024",
        period_type="year",
        volume_kg=1000.0,
        value_usd=5000.0,
        species="",
    )
    basis.update(felder)
    return TradeFlowRecord(**basis)


class _Treffer:
    """Minimaler Ersatz fuer das Ergebnis von match_exporter_name."""

    def __init__(self, gruppe, methode="exact", score=100):
        self.exporter_group = gruppe
        self.method = methode
        self.score = score
        self.mapping_id = 1


def _stelle_matcher(monkeypatch, abbildung):
    """Bildet Quellnamen ueber `abbildung` ab; None bedeutet 'kein Treffer'."""
    import trade_pipeline

    monkeypatch.setattr(
        trade_pipeline, "match_exporter_name",
        lambda name, rows: (_Treffer(abbildung[name]) if abbildung.get(name) else None),
    )


class TestYearsRange:
    def test_enthaelt_das_laufende_jahr(self):
        assert date.today().year in _years_range(5)

    def test_laenge(self):
        assert len(_years_range(5)) == 6  # N zurueck plus laufendes Jahr

    def test_aufsteigend_sortiert(self):
        jahre = _years_range(3)
        assert jahre == sorted(jahre)

    def test_null_jahre_zurueck(self):
        assert _years_range(0) == [date.today().year]

    def test_standardwert_ist_gesetzt(self):
        assert DEFAULT_YEARS_BACK >= 1


class TestMatchAndPair:
    def test_leere_eingabe(self):
        unmatched = []
        assert _match_and_pair([], [], unmatched) == []
        assert unmatched == []

    def test_treffer_wird_gepaart(self, monkeypatch):
        _stelle_matcher(monkeypatch, {"Sucafina Brasil Ltda": "Sucafina"})
        unmatched = []
        ergebnis = _match_and_pair([_record()], [], unmatched)
        assert len(ergebnis) == 1
        rec, match = ergebnis[0]
        assert match.exporter_group == "Sucafina"
        assert rec.volume_kg == 1000.0
        assert unmatched == []

    def test_ohne_treffer_wird_nichts_persistiert(self, monkeypatch):
        """Kein Raten — der Record faellt heraus und wird ausgewiesen."""
        _stelle_matcher(monkeypatch, {})
        unmatched = []
        assert _match_and_pair([_record()], [], unmatched) == []
        assert unmatched == ["Sucafina Brasil Ltda"]

    def test_kollision_summiert_statt_zu_ueberschreiben(self, monkeypatch):
        """Der eigentliche Datenverlust: zwei Toechter, ein UPSERT-Key."""
        _stelle_matcher(monkeypatch, {
            "Sucafina Brasil Ltda": "Sucafina",
            "Sucafina Trading SA": "Sucafina",
        })
        flows = [
            _record(exporter_name_source="Sucafina Brasil Ltda", volume_kg=1000.0,
                    value_usd=5000.0),
            _record(exporter_name_source="Sucafina Trading SA", volume_kg=500.0,
                    value_usd=2500.0),
        ]
        ergebnis = _match_and_pair(flows, [], [])
        assert len(ergebnis) == 1, "Beide Records gehoeren auf denselben Schluessel"
        rec = ergebnis[0][0]
        assert rec.volume_kg == 1500.0
        assert rec.value_usd == 7500.0

    def test_quellnamen_werden_fuer_die_pruefspur_zusammengefuehrt(self, monkeypatch):
        _stelle_matcher(monkeypatch, {
            "Sucafina Brasil Ltda": "Sucafina",
            "Sucafina Trading SA": "Sucafina",
        })
        flows = [
            _record(exporter_name_source="Sucafina Brasil Ltda"),
            _record(exporter_name_source="Sucafina Trading SA"),
        ]
        quelle = _match_and_pair(flows, [], [])[0][0].exporter_name_source
        assert "Sucafina Brasil Ltda" in quelle
        assert "Sucafina Trading SA" in quelle

    def test_quellnamen_werden_begrenzt(self, monkeypatch):
        """Sonst waechst das Feld bei vielen Toechtern unbegrenzt."""
        namen = [f"Tochter {i} GmbH" for i in range(60)]
        _stelle_matcher(monkeypatch, {n: "Gruppe" for n in namen})
        flows = [_record(exporter_name_source=n) for n in namen]
        quelle = _match_and_pair(flows, [], [])[0][0].exporter_name_source
        assert len(quelle) <= 500

    def test_verschiedene_arten_bleiben_getrennt(self, monkeypatch):
        """UCDA liefert Robusta und Arabica desselben Kaeufers — nicht summieren."""
        _stelle_matcher(monkeypatch, {"Kyagalanyi Coffee Ltd": "Volcafe"})
        flows = [
            _record(exporter_name_source="Kyagalanyi Coffee Ltd", species="Robusta",
                    volume_kg=1000.0),
            _record(exporter_name_source="Kyagalanyi Coffee Ltd", species="Arabica",
                    volume_kg=500.0),
        ]
        ergebnis = _match_and_pair(flows, [], [])
        assert len(ergebnis) == 2
        assert {r[0].volume_kg for r in ergebnis} == {1000.0, 500.0}

    def test_verschiedene_ziellaender_bleiben_getrennt(self, monkeypatch):
        _stelle_matcher(monkeypatch, {"Sucafina Brasil Ltda": "Sucafina"})
        flows = [
            _record(destination_country="Germany"),
            _record(destination_country="Italy"),
        ]
        assert len(_match_and_pair(flows, [], [])) == 2

    def test_verschiedene_perioden_bleiben_getrennt(self, monkeypatch):
        _stelle_matcher(monkeypatch, {"Sucafina Brasil Ltda": "Sucafina"})
        flows = [_record(period="2023"), _record(period="2024")]
        assert len(_match_and_pair(flows, [], [])) == 2

    def test_fehlende_volumen_bleiben_none(self, monkeypatch):
        """Kein stilles 0.0 — das waere eine erfundene Zahl."""
        _stelle_matcher(monkeypatch, {"A": "Gruppe", "B": "Gruppe"})
        flows = [
            _record(exporter_name_source="A", volume_kg=None, value_usd=None),
            _record(exporter_name_source="B", volume_kg=None, value_usd=None),
        ]
        rec = _match_and_pair(flows, [], [])[0][0]
        assert rec.volume_kg is None
        assert rec.value_usd is None

    def test_ein_vorhandenes_volumen_setzt_sich_durch(self, monkeypatch):
        _stelle_matcher(monkeypatch, {"A": "Gruppe", "B": "Gruppe"})
        flows = [
            _record(exporter_name_source="A", volume_kg=None),
            _record(exporter_name_source="B", volume_kg=750.0),
        ]
        assert _match_and_pair(flows, [], [])[0][0].volume_kg == 750.0

    def test_leerer_quellname_wird_nicht_als_unmatched_gezaehlt(self, monkeypatch):
        """Ein leerer Name ist keine verpasste Zuordnung, sondern fehlende Angabe."""
        _stelle_matcher(monkeypatch, {})
        unmatched = []
        _match_and_pair([_record(exporter_name_source="")], [], unmatched)
        assert unmatched == []


class TestConnectorRegistrierung:
    def test_alle_fuenf_quellen_sind_registriert(self):
        assert set(CONNECTORS) == {"comtrade", "ico", "trase", "cecafe", "ucda"}

    @pytest.mark.parametrize("name", sorted(CONNECTORS))
    def test_jeder_konnektor_ist_aufrufbar(self, name):
        assert callable(CONNECTORS[name])

    @pytest.mark.parametrize("name", sorted(CONNECTORS))
    def test_jeder_konnektor_haelt_den_vertrag_ein(self, name):
        """Der Vertrag aus trade_models: (years, exporter_rows, progress_cb, cancel_check)."""
        import inspect

        parameter = list(inspect.signature(CONNECTORS[name]).parameters)
        for pflicht in ("years", "exporter_rows", "progress_cb", "cancel_check"):
            assert pflicht in parameter, f"{name} fehlt Parameter {pflicht}"


# AENDERUNG [30.08.2026]: W1.5 des Fixplans — Fetch- vs. Persist-Fehler
# unterscheidbar, Zaehler melden die Wirkung statt pauschal 0.
class TestFehlerphasenImSummary:
    def _fake_connector(self, monkeypatch, result=None, raise_exc=None):
        import trade_pipeline
        from trade_models import ConnectorResult, IcoPriceRecord

        if result is None:
            result = ConnectorResult(ico_prices=[
                IcoPriceRecord(indicator="composite", period="2025-01",
                               price_us_cents_lb=250.0),
            ])

        def connector(years, exporter_rows=None, progress_cb=None,
                      cancel_check=None):
            if raise_exc is not None:
                raise raise_exc
            return result

        monkeypatch.setattr(trade_pipeline, "CONNECTORS", {"ico": connector})
        return result

    def test_persist_fehler_nennt_phase_und_behaelt_fetched(self, monkeypatch):
        import trade_pipeline

        self._fake_connector(monkeypatch)

        def kaputter_upsert(conn, records):
            raise RuntimeError("UPSERT kaputt")

        monkeypatch.setattr(trade_pipeline, "upsert_ico_prices", kaputter_upsert)
        summary = trade_pipeline.run_trade_fetch(sources=["ico"])
        assert summary["records_by_source"]["ico"] == 1  # geholt wurde ja
        assert summary["upserted_by_source"]["ico"] == 0
        assert any("Phase persist" in e for e in summary["errors"])

    def test_fetch_fehler_nennt_phase_fetch(self, monkeypatch):
        import trade_pipeline

        self._fake_connector(monkeypatch, raise_exc=RuntimeError("Netz weg"))
        summary = trade_pipeline.run_trade_fetch(sources=["ico"])
        assert summary["records_by_source"]["ico"] == 0
        assert summary["upserted_by_source"]["ico"] == 0
        assert any("Phase fetch" in e for e in summary["errors"])

    def test_erfolgsfall_zaehlt_wirkung(self, monkeypatch):
        import trade_pipeline

        self._fake_connector(monkeypatch)
        summary = trade_pipeline.run_trade_fetch(sources=["ico"])
        assert summary["records_by_source"]["ico"] == 1
        assert summary["upserted_by_source"]["ico"] == 1
        assert summary["errors"] == []
