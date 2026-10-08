"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-46 — nach Crawl und Gap-Fill laufen Extraktion,
              Normalisierung und Matching automatisch.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-46 des Fix-Plans vom 19.09.2026.
# Root Cause: Die Folgeschritte waren nirgends verkettet. runFullPipeline
# endete nach der Extraktion, Normalisierung und Matching fehlten ganz, und
# ein einzelner Crawl loeste gar nichts aus. Nach dem Crawl vom 30.08.2026
# blieben so 235 Roaster-Lots, 1737 Importer-Lots und das gesamte Matching
# liegen, bis der Lauf am 19.09.2026 von Hand nachgeholt wurde.

import inspect
from pathlib import Path

from fastapi.testclient import TestClient

import pipeline_folgeschritte
from app import app

WURZEL = Path(__file__).resolve().parent.parent


def test_reihenfolge_ist_festgelegt():
    namen = [name for name, _ in pipeline_folgeschritte.FOLGESCHRITTE]
    assert namen == [
        "extract_roasters", "extract_importers",
        "normalize_units", "normalize_countries", "normalize_species",
        "match",
    ]


def test_kette_stoppt_beim_ersten_fehler(monkeypatch):
    gelaufen = []

    def ok(name):
        def schritt():
            gelaufen.append(name)
            return {"ok": True}
        return schritt

    def kaputt():
        gelaufen.append("kaputt")
        raise RuntimeError("DB gesperrt")

    monkeypatch.setattr(pipeline_folgeschritte, "FOLGESCHRITTE", (
        ("a", ok("a")), ("kaputt", kaputt), ("match", ok("match")),
    ))
    ergebnis = pipeline_folgeschritte.fuehre_folgeschritte_aus("test")
    assert gelaufen == ["a", "kaputt"], "Matching darf nicht auf halbem Stand laufen"
    assert "error" in ergebnis["kaputt"]
    assert "match" not in ergebnis
    assert ergebnis["abgebrochen_bei"] == "kaputt"


def test_endpunkt_laeuft_auf_leerer_datenbank():
    client = TestClient(app, base_url="http://127.0.0.1:8008")
    antwort = client.post("/api/pipeline/folgeschritte")
    assert antwort.status_code == 200
    daten = antwort.json()
    assert "match" in daten and "abgebrochen_bei" not in daten


def test_crawl_und_gapfill_loesen_die_folgeschritte_aus():
    import routes_gapfill
    import routes_pipeline_jobs

    assert inspect.getsource(routes_pipeline_jobs).count("fuehre_folgeschritte_aus(") == 2
    assert "fuehre_folgeschritte_aus(" in inspect.getsource(routes_gapfill)


def test_gesamt_pipeline_im_frontend_endet_mit_den_folgeschritten():
    js = (WURZEL / "static" / "js" / "pipeline.js").read_text(encoding="utf-8")
    assert "'/api/pipeline/folgeschritte'" in js
    rumpf = js[js.index("async function runFullPipeline"):]
    rumpf = rumpf[:rumpf.index("\n}\n")]
    assert "'folgeschritte'" in rumpf
