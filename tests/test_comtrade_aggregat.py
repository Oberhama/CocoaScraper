"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-12 — Comtrade liefert je Reporter/Partner/Jahr
              genau den Aggregatwert.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-12 des Fix-Plans vom 19.09.2026.
# Root Cause (Verdacht, hohe Konfidenz): Ohne Aggregat-Filter (motCode=0,
# customsCode=C00, partner2Code=0) liefert die API mehrere
# Aufschluesselungszeilen je Reporter/Partner/Jahr. _parse_records nahm sie
# alle, und der Upsert behielt die letzte. Beleg in der DB: Brazil -> Germany
# 2021 = 20 kg, 2022 = 404 Mio. kg, 2024 = 1,58 Mio. kg.

import httpx

import trade_comtrade
from trade_comtrade import _parse_records


def _zeile(kg, mot=0, zoll="C00", partner2=0, partner="Germany", jahr=2021):
    return {"reporterDesc": "Brazil", "partnerDesc": partner, "period": jahr,
            "netWgt": kg, "primaryValue": kg * 3, "motCode": mot,
            "customsCode": zoll, "partner2Code": partner2}


def test_aufschluesselungszeilen_werden_verworfen():
    records = _parse_records([
        _zeile(20, mot=2100),            # nur Seefracht-Anteil
        _zeile(1_500, zoll="C01"),       # nur ein Zollverfahren
        _zeile(9_000, partner2=276),     # zweiter Partner
        _zeile(250_000_000),             # das Aggregat
    ])
    assert [r.volume_kg for r in records] == [250_000_000.0]


def test_doppelter_schluessel_ueberschreibt_nicht_still():
    records = _parse_records([_zeile(250_000_000), _zeile(20)])
    assert len(records) == 1
    assert records[0].volume_kg == 250_000_000.0


def test_zeilen_ohne_aufschluesselungsfelder_bleiben():
    """Aeltere Antworten ohne motCode/customsCode muessen weiter lesbar sein."""
    alt = {"reporterDesc": "Brazil", "partnerDesc": "Germany", "period": 2021,
           "netWgt": 5.0, "primaryValue": 10.0}
    assert len(_parse_records([alt])) == 1


def test_anfrage_verlangt_das_aggregat():
    gesehen = {}

    class _Client:
        def get(self, url, params=None, headers=None, timeout=None):
            gesehen.update(params)
            return httpx.Response(200, json={"data": []},
                                  request=httpx.Request("GET", url))

    trade_comtrade._fetch_one(_Client(), "https://x", 76, "2021", {})
    assert gesehen["motCode"] == 0
    assert gesehen["customsCode"] == "C00"
    assert gesehen["partner2Code"] == 0


def test_volle_preview_antwort_wird_als_abgeschnitten_gemeldet(monkeypatch):
    monkeypatch.delenv("COMTRADE_API_KEY", raising=False)
    monkeypatch.setattr(trade_comtrade, "COUNTRY_M49", {"Brazil": 76})
    monkeypatch.setattr(trade_comtrade, "CALL_DELAY_SECONDS", 0)
    voll = [_zeile(1.0, partner=f"Land {i}") for i in range(trade_comtrade.PREVIEW_LIMIT)]
    monkeypatch.setattr(trade_comtrade, "_fetch_one", lambda *a, **kw: voll)
    ergebnis = trade_comtrade.fetch_flows([2021])
    assert any("abgeschnitten" in e for e in ergebnis.errors)
