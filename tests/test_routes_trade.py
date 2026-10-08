"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Tests fuer die Trade-Endpoints — Summary, Flow-Pagination/Filter,
              Drilldown, ICO-Preise, Job-Start (gemockter Thread) und
              409-Verhalten bei Doppelstart.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 1

import pytest
from fastapi.testclient import TestClient

import routes_trade_jobs
from app import app
from database import get_db
from trade_models import ExporterMatch, TradeFlowRecord
from trade_persistence import upsert_exporter_flows


@pytest.fixture()
def client():
    with TestClient(app, base_url="http://127.0.0.1:8008") as c:
        yield c


@pytest.fixture()
def seeded_flows():
    """Mapping-Zeile + zwei Fluesse fuer eine Test-Gruppe anlegen."""
    with get_db() as conn:
        conn.execute("DELETE FROM exporter_trade_flow")
        conn.execute(
            "DELETE FROM exporter_mapping WHERE parent_importer = 'TestGroup'"
        )
        conn.execute(
            """INSERT INTO exporter_mapping
               (subsidiary_name, parent_importer, alias_brands, country)
               VALUES ('Test Sub', 'TestGroup', '', 'Brazil')"""
        )
        match = ExporterMatch(
            exporter_group="TestGroup", mapping_id=None, method="manual", score=100.0
        )
        flows = [
            TradeFlowRecord(
                exporter_name_source="Test Sub Ltda",
                source="trase",
                origin_country="Brazil",
                origin_region="Minas Gerais",
                destination_country="Germany",
                period="2023",
                period_type="year",
                volume_kg=1000.0,
                value_usd=4000.0,
            ),
            TradeFlowRecord(
                exporter_name_source="Test Sub Ltda",
                source="cecafe",
                origin_country="Brazil",
                origin_region="",
                destination_country="ALL",
                period="2024",
                period_type="year",
                volume_kg=2000.0,
            ),
        ]
        upsert_exporter_flows(conn, [(f, match) for f in flows])
    yield
    with get_db() as conn:
        conn.execute("DELETE FROM exporter_trade_flow")
        conn.execute(
            "DELETE FROM exporter_mapping WHERE parent_importer = 'TestGroup'"
        )


def test_summary_contains_group_coverage(client, seeded_flows):
    resp = client.get("/api/trade/summary")
    assert resp.status_code == 200
    groups = {g["exporter_group"]: g for g in resp.json()["groups"]}
    assert "TestGroup" in groups
    g = groups["TestGroup"]
    assert g["flow_count"] == 2
    assert g["origin_count"] == 1
    assert g["destination_count"] == 2
    assert g["latest_period"] == "2024"


# AENDERUNG 10.06.2026: Regression — mehrere Toechter duerfen die Summe
# (Volumen/Wert) NICHT vervielfachen (frueherer JOIN-Fanout-Bug)
def test_summary_volume_not_inflated_by_subsidiaries(client):
    with get_db() as conn:
        conn.execute("DELETE FROM exporter_trade_flow")
        conn.execute(
            "DELETE FROM exporter_mapping WHERE parent_importer = 'MultiSub'"
        )
        for sub in ("Sub A", "Sub B", "Sub C"):
            conn.execute(
                "INSERT INTO exporter_mapping (subsidiary_name, parent_importer) "
                "VALUES (?, 'MultiSub')",
                (sub,),
            )
        match = ExporterMatch(
            exporter_group="MultiSub", mapping_id=None, method="manual", score=100.0
        )
        flow = TradeFlowRecord(
            exporter_name_source="x",
            source="trase",
            origin_country="Brazil",
            destination_country="Germany",
            period="2023",
            period_type="year",
            volume_kg=1000.0,
            value_usd=4000.0,
        )
        upsert_exporter_flows(conn, [(flow, match)])
        conn.commit()
    try:
        resp = client.get("/api/trade/summary")
        groups = {g["exporter_group"]: g for g in resp.json()["groups"]}
        g = groups["MultiSub"]
        assert g["subsidiaries"] == 3
        assert g["flow_count"] == 1
        assert g["total_volume_kg"] == 1000.0  # NICHT 3000
        assert g["total_value_usd"] == 4000.0  # NICHT 12000
    finally:
        with get_db() as conn:
            conn.execute("DELETE FROM exporter_trade_flow")
            conn.execute(
                "DELETE FROM exporter_mapping WHERE parent_importer = 'MultiSub'"
            )
            conn.commit()


def test_flows_filter_and_pagination(client, seeded_flows):
    resp = client.get("/api/trade/flows", params={"exporter": "TestGroup"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2

    resp = client.get(
        "/api/trade/flows",
        params={"exporter": "TestGroup", "source": "trase"},
    )
    assert resp.json()["total"] == 1

    resp = client.get(
        "/api/trade/flows",
        params={"exporter": "TestGroup", "limit": 1, "offset": 0},
    )
    body = resp.json()
    assert body["total"] == 2
    assert len(body["rows"]) == 1


def test_exporter_detail(client, seeded_flows):
    resp = client.get("/api/trade/exporters", params={"group": "TestGroup"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["exporter_group"] == "TestGroup"
    assert body["totals"]["flow_count"] == 2
    assert body["totals"]["total_volume_kg"] == 3000.0
    assert len(body["flows_aggregated"]) == 2
    assert body["profile"] is None
    assert body["reports"] == []
    assert len(body["subsidiaries"]) == 1


def test_exporter_detail_404(client):
    resp = client.get("/api/trade/exporters", params={"group": "GibtEsNicht"})
    assert resp.status_code == 404


# AENDERUNG 10.06.2026: Regression — Gruppenname mit Slash ('Olam/ofi')
def test_exporter_detail_group_with_slash(client, seeded_flows):
    with get_db() as conn:
        conn.execute(
            "INSERT INTO exporter_mapping (subsidiary_name, parent_importer) "
            "VALUES ('Olam', 'Olam/ofi')"
        )
        conn.commit()
    try:
        resp = client.get("/api/trade/exporters", params={"group": "Olam/ofi"})
        assert resp.status_code == 200
        assert resp.json()["exporter_group"] == "Olam/ofi"
    finally:
        with get_db() as conn:
            conn.execute(
                "DELETE FROM exporter_mapping WHERE parent_importer = 'Olam/ofi'"
            )
            conn.commit()


# AENDERUNG 10.06.2026: CSV-Export der Coverage-Uebersicht + Detailtabellen
def test_export_trade_summary_csv(client, seeded_flows):
    resp = client.get("/api/export/trade/summary")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    assert "attachment" in resp.headers["content-disposition"]
    body = resp.text
    # Kopfzeile + die Test-Gruppe enthalten
    assert "exporter_group" in body
    assert "total_value_usd" in body
    assert "TestGroup" in body


def test_export_trade_detail_table_csv(client, seeded_flows):
    """Detailtabelle exporter_trade_flow ist ueber den generischen
    CSV-Download exportierbar (Whitelist)."""
    resp = client.get("/api/export/csv/download/exporter_trade_flow")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    assert "value_usd" in resp.text  # Kosten-Spalte vorhanden


def test_ico_prices_endpoint(client):
    with get_db() as conn:
        conn.execute("DELETE FROM ico_indicator_price")
        conn.execute(
            """INSERT INTO ico_indicator_price
               (indicator, period, price_us_cents_lb, price_usd_per_kg)
               VALUES ('composite', '2025-01', 310.12, 6.84)"""
        )
    resp = client.get("/api/trade/ico-prices", params={"indicator": "composite"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["rows"][0]["period"] == "2025-01"


def test_job_fetch_start_and_conflict(client, monkeypatch):
    """Job-Start liefert job_id; zweiter Start waehrend 'running' -> 409."""
    routes_trade_jobs.clear_trade_jobs_cache()

    # Thread-Funktion neutralisieren: Job bleibt im Status 'running'
    monkeypatch.setattr(
        routes_trade_jobs, "_run_trade_fetch_thread", lambda *args: None
    )

    resp = client.post("/api/trade/jobs/fetch", json={"sources": ["ico"]})
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]
    assert job_id

    resp2 = client.post("/api/trade/jobs/fetch", json={"sources": ["ico"]})
    assert resp2.status_code == 409
    assert resp2.json()["job_id"] == job_id

    status = client.get(f"/api/trade/jobs/status/{job_id}")
    assert status.status_code == 200
    assert status.json()["status"] == "running"

    cancel = client.post(f"/api/trade/jobs/cancel/{job_id}")
    assert cancel.status_code == 200

    jobs = client.get("/api/trade/jobs").json()["jobs"]
    assert any(j["job_id"] == job_id for j in jobs)

    routes_trade_jobs.clear_trade_jobs_cache()


def test_job_fetch_unknown_source(client):
    resp = client.post("/api/trade/jobs/fetch", json={"sources": ["gibtsnicht"]})
    assert resp.status_code == 422


def test_job_research_unknown_group(client):
    resp = client.post(
        "/api/trade/jobs/research", json={"exporter_group": "GibtEsNicht"}
    )
    assert resp.status_code == 404


# AENDERUNG [25.08.2026]: F-17 des Fix-Plans — Exporter-Mapping umbenennen/loeschen.
class TestExporterMappingPflege:
    """Umbenennen machte die Handelsdaten unerreichbar, Loeschen warf HTTP 500.

    Gemessen: nach PUT mit geaendertem parent_importer lieferte der Drilldown
    unter dem neuen Namen flow_count 0 und unter dem alten HTTP 404 — die
    Daten lagen unerreichbar in der Tabelle. Das DELETE scheiterte an
    exporter_trade_flow.mapping_id mit einer unbehandelten IntegrityError.
    """

    @staticmethod
    def _mapping_mit_flow(gruppe="F17Gruppe"):
        from database import get_db

        with get_db() as conn:
            conn.execute("DELETE FROM exporter_trade_flow WHERE exporter_group LIKE 'F17%'")
            conn.execute("DELETE FROM exporter_mapping WHERE parent_importer LIKE 'F17%'")
            cur = conn.execute(
                "INSERT INTO exporter_mapping (subsidiary_name, parent_importer)"
                " VALUES (?, ?)",
                (f"{gruppe} Tochter", gruppe),
            )
            mapping_id = cur.lastrowid
            conn.execute(
                """INSERT INTO exporter_trade_flow
                   (exporter_group, mapping_id, source, origin_country,
                    origin_region, destination_country, period, period_type, volume_kg)
                   VALUES (?, ?, 'trase', 'Brazil', '', 'Germany', '2023', 'year', 1000.0)""",
                (gruppe, mapping_id),
            )
        return mapping_id

    def test_umbenennen_nimmt_die_fluesse_mit(self):
        from routes_exporters import ExporterMappingInput, update_exporter_mapping
        from routes_trade import trade_exporter_detail

        mapping_id = self._mapping_mit_flow()
        ergebnis = update_exporter_mapping(
            mapping_id,
            ExporterMappingInput(subsidiary_name="F17Gruppe Tochter",
                                 parent_importer="F17Neu"),
        )
        assert ergebnis["renamed"]["exporter_trade_flow"] == 1

        detail = trade_exporter_detail(group="F17Neu")
        assert detail["totals"]["flow_count"] == 1
        assert detail["totals"]["total_volume_kg"] == 1000.0

    def test_umbenennen_bei_geteiltem_namen_wird_abgelehnt(self):
        """Sonst wuerden fremde Handelsdaten mitgezogen."""
        from fastapi import HTTPException

        from database import get_db
        from routes_exporters import ExporterMappingInput, update_exporter_mapping

        mapping_id = self._mapping_mit_flow()
        with get_db() as conn:
            conn.execute(
                "INSERT INTO exporter_mapping (subsidiary_name, parent_importer)"
                " VALUES ('F17Gruppe Zweite', 'F17Gruppe')"
            )
        with pytest.raises(HTTPException) as exc:
            update_exporter_mapping(
                mapping_id,
                ExporterMappingInput(subsidiary_name="F17Gruppe Tochter",
                                     parent_importer="F17Anders"),
            )
        assert exc.value.status_code == 409

    def test_loeschen_mit_fluessen_liefert_409_statt_500(self):
        from fastapi import HTTPException

        from routes_exporters import delete_exporter_mapping

        mapping_id = self._mapping_mit_flow()
        with pytest.raises(HTTPException) as exc:
            delete_exporter_mapping(mapping_id)
        assert exc.value.status_code == 409
        assert "Handelsstroeme" in exc.value.detail

    def test_loeschen_ohne_fluesse_funktioniert(self):
        from database import get_db
        from routes_exporters import delete_exporter_mapping

        with get_db() as conn:
            # Reihenfolge beachten: Flows referenzieren mapping_id per FK.
            conn.execute("DELETE FROM exporter_trade_flow WHERE exporter_group LIKE 'F17%'")
            conn.execute("DELETE FROM exporter_mapping WHERE parent_importer LIKE 'F17%'")
            cur = conn.execute(
                "INSERT INTO exporter_mapping (subsidiary_name, parent_importer)"
                " VALUES ('F17Frei', 'F17Frei')"
            )
            mapping_id = cur.lastrowid
        ergebnis = delete_exporter_mapping(mapping_id)
        assert "geloescht" in ergebnis["message"]


# AENDERUNG [25.08.2026]: Welle 4 — F-29 (Volumen je Quelle), F-31 (Perioden).
class TestVolumenJeQuelle:
    """Die Coverage-Tabelle summierte volume_kg quellenuebergreifend.

    Fuer eine Gruppe mit Trase-Daten UND LLM-Recherche wurde die
    Gesamtschaetzung der Recherche (destination 'ALL') zu den nach Zielland
    aufgeschluesselten Trase-Mengen addiert — die angezeigte Tonnage konnte das
    Doppelte des realen Werts betragen. Im Bestand sichtbar: ECOM hat einen
    einzigen LLM-Record ueber 3 Mio. t neben 2952 Trase-Zeilen.
    """

    @staticmethod
    def _gruppe_mit_zwei_quellen(name="F29Gruppe"):
        from database import get_db

        with get_db() as conn:
            conn.execute("DELETE FROM exporter_trade_flow WHERE exporter_group LIKE 'F29%'")
            conn.execute("DELETE FROM exporter_mapping WHERE parent_importer LIKE 'F29%'")
            conn.execute(
                "INSERT INTO exporter_mapping (subsidiary_name, parent_importer)"
                " VALUES (?, ?)", (f"{name} Tochter", name),
            )
            for quelle, ziel, volumen in (
                ("trase", "Germany", 12_000.0),
                ("trase", "Italy", 8_000.0),
                ("llm", "ALL", 500_000.0),
            ):
                conn.execute(
                    """INSERT INTO exporter_trade_flow
                       (exporter_group, source, origin_country, origin_region,
                        destination_country, period, period_type, volume_kg)
                       VALUES (?, ?, 'Brazil', '', ?, '2023', 'year', ?)""",
                    (name, quelle, ziel, volumen),
                )
        return name

    def test_summary_schluesselt_je_quelle_auf(self):
        from routes_trade import trade_summary

        name = self._gruppe_mit_zwei_quellen()
        gruppe = next(g for g in trade_summary()["groups"]
                      if g["exporter_group"] == name)

        assert gruppe["volume_by_source"] == {"trase": 20_000.0, "llm": 500_000.0}

    def test_summe_wird_nicht_mehr_als_kennzahl_angezeigt(self):
        """Die Oberflaeche darf keine quellenuebergreifende Summe zeigen."""
        import pathlib

        quelle = pathlib.Path("static/js/trade.js").read_text(encoding="utf-8")
        assert "_volumenJeQuelleText(g.volume_by_source" in quelle
        assert "Math.round(g.total_volume_kg / 1000)" not in quelle

    def test_drilldown_liefert_kennzahlen_je_quelle(self):
        from routes_trade import trade_exporter_detail

        name = self._gruppe_mit_zwei_quellen()
        detail = trade_exporter_detail(group=name)

        je_quelle = {s["source"]: s for s in detail["totals_by_source"]}
        assert je_quelle["trase"]["volume_kg"] == 20_000.0
        assert je_quelle["trase"]["flow_count"] == 2
        assert je_quelle["llm"]["volume_kg"] == 500_000.0
        assert je_quelle["llm"]["flow_count"] == 1


class TestPeriodenFilter:
    """'2023-05' > '2023' — ein Filter 2023..2023 verwarf alle Monatsdaten.

    Betroffen waren genau die zuletzt ergaenzten Quellen UCDA und CECAFE, die
    ausschliesslich Monatswerte liefern.
    """

    @staticmethod
    def _jahres_und_monatswert():
        from database import get_db

        with get_db() as conn:
            conn.execute("DELETE FROM exporter_trade_flow WHERE exporter_group = 'F31'")
            for periode, typ in (("2023", "year"), ("2023-05", "month")):
                conn.execute(
                    """INSERT INTO exporter_trade_flow
                       (exporter_group, source, origin_country, origin_region,
                        destination_country, period, period_type, volume_kg)
                       VALUES ('F31', 'trase', 'Brazil', '', 'Germany', ?, ?, 100.0)""",
                    (periode, typ),
                )

    def test_jahresfilter_findet_auch_monatswerte(self):
        from routes_trade import list_trade_flows

        self._jahres_und_monatswert()
        ergebnis = list_trade_flows(exporter="F31", period_from="2023",
                                    period_to="2023", limit=100, offset=0)
        perioden = sorted(r["period"] for r in ergebnis["rows"])

        assert perioden == ["2023", "2023-05"], f"nur {perioden} gefunden"
        assert ergebnis["total"] == 2

    def test_monatsgenauer_filter_bleibt_exakt(self):
        from routes_trade import list_trade_flows

        self._jahres_und_monatswert()
        ergebnis = list_trade_flows(exporter="F31", period_from="2023-06",
                                    period_to="2023-12", limit=100, offset=0)
        assert ergebnis["total"] == 0

    def test_period_bounds_erweitert_nur_die_obergrenze(self):
        from routes_trade import _period_bounds

        assert _period_bounds("2023", "2023") == ("2023", "2023-12")
        assert _period_bounds("2023", "2023-06") == ("2023", "2023-06")
        assert _period_bounds(None, None) == (None, None)
        assert _period_bounds("", "") == (None, None)

    def test_filterlogik_ist_nicht_mehr_dreifach(self):
        import inspect

        import routes_trade

        for fn in (routes_trade.list_trade_flows, routes_trade.list_ico_prices,
                   routes_trade.list_country_flows):
            quelle = inspect.getsource(fn)
            assert "_period_filter(" in quelle, fn.__name__
            assert 'where.append("period >= ?")' not in quelle

