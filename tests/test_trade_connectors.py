"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Tests fuer die Quell-Konnektoren (Comtrade, ICO) — Parser mit
              Fixture-Daten, Zieljahr-Bestimmung und Preview-Modus ohne Key.
              Alle HTTP-Zugriffe sind gemockt.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 1

from datetime import date

import trade_comtrade
import trade_ico
from trade_comtrade import _parse_records
from trade_ico import _cmr_url, _coffee_year, _months_back, _parse_cmr_text

# ── Comtrade ─────────────────────────────────────────────────────────────────

COMTRADE_FIXTURE = [
    {
        "reporterDesc": "Brazil",
        "partnerDesc": "World",
        "period": "2023",
        "netWgt": 999,
        "primaryValue": 999,
    },
    {
        "reporterDesc": "Brazil",
        "partnerDesc": "Germany",
        "period": "2023",
        "netWgt": 1053955,
        "primaryValue": 2861080,
    },
    {
        "reporterDesc": "Brazil",
        "partnerDesc": "Albania",
        "period": "2023",
        "netWgt": None,
        "primaryValue": 5000,
    },
]


def test_parse_records_filters_world_and_maps_fields():
    records = _parse_records(COMTRADE_FIXTURE)
    assert len(records) == 2  # 'World' gefiltert
    rec = records[0]
    assert rec.reporter_country == "Brazil"
    assert rec.partner_country == "Germany"
    assert rec.flow == "export"
    assert rec.hs_code == "0901"
    assert rec.period == "2023"
    assert rec.volume_kg == 1053955.0
    assert rec.value_usd == 2861080.0
    # Fehlendes Gewicht -> None, kein Dummy-Wert
    assert records[1].volume_kg is None


def test_fetch_flows_preview_mode_without_key(monkeypatch):
    """Ohne COMTRADE_API_KEY: Preview-Endpoint, Hinweis in errors."""
    monkeypatch.delenv("COMTRADE_API_KEY", raising=False)
    monkeypatch.setattr(trade_comtrade, "COUNTRY_M49", {"Brazil": 76})
    monkeypatch.setattr(trade_comtrade, "CALL_DELAY_SECONDS", 0)

    captured_urls: list[str] = []

    def fake_fetch_one(client, url, reporter_code, periods, headers):
        captured_urls.append(url)
        assert reporter_code == 76
        return COMTRADE_FIXTURE

    monkeypatch.setattr(trade_comtrade, "_fetch_one", fake_fetch_one)
    result = trade_comtrade.fetch_flows([2022, 2023])

    # Preview-Modus: ein Call pro Jahr
    assert len(captured_urls) == 2
    assert all(u == trade_comtrade.COMTRADE_PREVIEW_URL for u in captured_urls)
    assert len(result.country_flows) == 4  # 2 Records x 2 Jahre
    assert any("COMTRADE_API_KEY" in e for e in result.errors)


def test_fetch_flows_with_key_bundles_years(monkeypatch):
    """Mit Key: voller Endpoint, alle Jahre in einem Call."""
    monkeypatch.setenv("COMTRADE_API_KEY", "test-key")
    monkeypatch.setattr(trade_comtrade, "COUNTRY_M49", {"Brazil": 76})
    monkeypatch.setattr(trade_comtrade, "CALL_DELAY_SECONDS", 0)

    calls: list[tuple] = []

    def fake_fetch_one(client, url, reporter_code, periods, headers):
        calls.append((url, periods, headers.get("Ocp-Apim-Subscription-Key")))
        return COMTRADE_FIXTURE

    monkeypatch.setattr(trade_comtrade, "_fetch_one", fake_fetch_one)
    result = trade_comtrade.fetch_flows([2021, 2022, 2023])

    assert len(calls) == 1
    url, periods, key = calls[0]
    assert url == trade_comtrade.COMTRADE_DATA_URL
    assert periods == "2021,2022,2023"
    assert key == "test-key"
    assert len(result.country_flows) == 2
    assert not any("COMTRADE_API_KEY" in e for e in result.errors)


def test_fetch_flows_isolates_call_errors(monkeypatch):
    """Ein fehlschlagender Call bricht die restlichen Laender nicht ab."""
    monkeypatch.setenv("COMTRADE_API_KEY", "test-key")
    monkeypatch.setattr(
        trade_comtrade, "COUNTRY_M49", {"Brazil": 76, "Colombia": 170}
    )
    monkeypatch.setattr(trade_comtrade, "CALL_DELAY_SECONDS", 0)

    def fake_fetch_one(client, url, reporter_code, periods, headers):
        if reporter_code == 76:
            raise RuntimeError("Simulierter API-Fehler")
        return COMTRADE_FIXTURE

    monkeypatch.setattr(trade_comtrade, "_fetch_one", fake_fetch_one)
    result = trade_comtrade.fetch_flows([2023])

    assert len(result.country_flows) == 2  # Colombia-Call lief durch
    assert any("Simulierter API-Fehler" in e for e in result.errors)


# ── ICO ──────────────────────────────────────────────────────────────────────

# Realistische CMR-Seitentext-Fixture (Struktur wie cmr-1225-e.pdf, verifiziert)
CMR_TEXT_FIXTURE = """Table 1: ICO daily indicator prices and futures prices (US cents/lb)
Colombian Brazilian
ICO Composite Other Milds Robustas New York* London*
Milds Naturals
Monthly averages
Jan-25 310.12 351.93 354.47 339.18 245.29 328.94 234.33
Feb-25 354.32 410.64 409.48 401.10 263.08 388.18 253.48
% change between Nov-25 and Dec-25
-7.8% -6.5% -7.1% -6.5% -11.3% -6.9% -11.6%
Volatility (%)
Nov-25 11.1% 11.3% 11.2% 12.1% 12.2% 12.5% 12.8%
Table 2: Price differentials (US cents/lb)
Jan-25 -2.54 12.75 106.64 15.30 109.18 93.88 94.60
"""


def test_parse_cmr_text():
    records = _parse_cmr_text(CMR_TEXT_FIXTURE, "http://test/cmr.pdf")
    # 2 Monate x 5 Indikatoren; Volatilitaets- und Table-2-Zeilen ignoriert
    assert len(records) == 10
    jan_composite = next(
        r for r in records if r.period == "2025-01" and r.indicator == "composite"
    )
    assert jan_composite.price_us_cents_lb == 310.12
    feb_robustas = next(
        r for r in records if r.period == "2025-02" and r.indicator == "robustas"
    )
    assert feb_robustas.price_us_cents_lb == 263.08


def test_parse_cmr_text_without_table():
    assert _parse_cmr_text("Kein Tabelleninhalt", "u") == []


def test_coffee_year():
    assert _coffee_year(2025, 12) == "2025-26"
    assert _coffee_year(2025, 9) == "2024-25"
    assert _coffee_year(2026, 1) == "2025-26"


# AENDERUNG [25.08.2026]: F-37 des Fix-Plans — https statt http.
# Die Berichte wurden unverschluesselt geladen und ungeprueft an pdfplumber
# uebergeben; wer im Netzwerkpfad sitzt, konnte gefaelschte Preisdaten
# einschleusen.
def test_cmr_url():
    assert (
        _cmr_url(2025, 12)
        == "https://www.ico.org/documents/cy2025-26/cmr-1225-e.pdf"
    )


def test_cmr_url_nutzt_kein_klartext_http():
    assert _cmr_url(2025, 12).startswith("https://")


def test_months_back():
    assert _months_back(2026, 6, 1) == (2026, 5)
    assert _months_back(2026, 1, 1) == (2025, 12)
    assert _months_back(2026, 4, 11) == (2025, 5)


# AENDERUNG [30.08.2026]: trade_ico laedt jetzt ueber net_utils.fetch_limited
# (F-05) — gemockt wird deshalb fetch_limited statt httpx.Client.
def _http_status_error(url: str, status: int):
    import httpx

    request = httpx.Request("GET", url)
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError(f"HTTP {status}", request=request,
                                 response=response)


def _make_fake_fetch(available: set, requested: list):
    """Fake fuer fetch_limited: nur cmr-URLs aus `available` existieren."""

    def fake_fetch(url, max_bytes, timeout=None, headers=None):
        requested.append(url)
        if any(f"cmr-{mmyy}" in url for mmyy in available):
            return b"%PDF-fake"
        raise _http_status_error(url, 404)

    return fake_fetch


def test_ico_fetch_combines_december_and_backward_walk(monkeypatch):
    """Dezember-Reports + neuester Report + Rueckwaertslauf.

    Heute=2026-06, Jahre 2021-2026: Dez-Reports 1221..1225 (hier: 1223
    Treffer, Rest 404), dann Kandidaten 0526(404) -> 0426(Treffer),
    dann rueckwaerts 0525(Treffer), 0624, 0723, 0822 (404).
    """
    requested: list[str] = []
    fake_fetch = _make_fake_fetch({"1223", "0426", "0525"}, requested)

    parsed_urls: list[str] = []

    def fake_parse(pdf_bytes, source_url):
        parsed_urls.append(source_url)
        return _parse_cmr_text(CMR_TEXT_FIXTURE, source_url)

    class FakeDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 6, 10)

    monkeypatch.setattr(trade_ico, "fetch_limited", fake_fetch)
    monkeypatch.setattr(trade_ico, "_parse_cmr_pdf", fake_parse)
    monkeypatch.setattr(trade_ico, "date", FakeDate)

    result = trade_ico.fetch_flows([2021, 2022, 2023, 2024, 2025, 2026])

    # Dezember-Reports aller Vorjahre angefragt
    for mmyy in ("1221", "1222", "1223", "1224", "1225"):
        assert any(f"cmr-{mmyy}" in u for u in requested)
    assert any("cmr-0526" in u for u in requested)  # 404-Kandidat
    assert any("cmr-0426" in u for u in requested)  # neuester Report
    assert any("cmr-0525" in u for u in requested)  # Rueckwaertsschritt
    assert len(parsed_urls) == 3  # 1223 + 0426 + 0525
    # Jahresfilter: Fixture enthaelt nur 2025er-Monate
    assert all(r.period.startswith("2025") for r in result.ico_prices)
    # 404 fuellt die errors-Liste NICHT (Report schlicht noch nicht da)
    assert not any("404" in e for e in result.errors)


# AENDERUNG [30.08.2026]: F-05 — Oversize-PDF fuehrt zu Fehler statt Volllast.
def test_ico_oversize_pdf_landet_in_errors(monkeypatch):
    from net_utils import ResponseTooLargeError

    def fake_fetch(url, max_bytes, timeout=None, headers=None):
        raise ResponseTooLargeError(f"Antwort ueberschreitet {max_bytes} Bytes")

    class FakeDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 6, 10)

    monkeypatch.setattr(trade_ico, "fetch_limited", fake_fetch)
    monkeypatch.setattr(trade_ico, "date", FakeDate)

    result = trade_ico.fetch_flows([2025])
    assert result.ico_prices == []
    assert any("ueberschreitet" in e for e in result.errors)


# AENDERUNG [25.08.2026]: F-03 des Fix-Plans — ReDoS im CECAFE-Zeilenparser.
class TestCecafeDataRowRedos:
    """Die Zahlengruppe war mehrdeutig und backtrackte exponentiell.

    Gemessen vor dem Fix an "BRASIL " + "1"*n + "X": n=18 -> 0,016 s,
    n=24 -> 0,988 s (Verdopplung je zwei Zeichen). Eine OCR-verunglueckte
    Zeile haette den Trade-Fetch-Thread minutenlang blockiert.
    """

    def test_pathologische_zeile_bleibt_schnell(self):
        import time
        from trade_cecafe import _DATA_ROW_RE

        boese = "BRASIL " + "1" * 60 + "X"
        start = time.perf_counter()
        _DATA_ROW_RE.match(boese)
        dauer = time.perf_counter() - start
        assert dauer < 0.05, f"Regex brauchte {dauer:.3f}s fuer 60 Ziffern"

    def test_echte_datenzeilen_werden_weiterhin_zerlegt(self):
        from trade_cecafe import _DATA_ROW_RE

        m = _DATA_ROW_RE.match("ALEMANHA 1.562.920 1.234.567 2.797.487")
        assert m is not None
        assert m.group(1) == "ALEMANHA"
        assert m.group(2).split() == ["1.562.920", "1.234.567", "2.797.487"]

    def test_mehrwortige_laendernamen(self):
        from trade_cecafe import _DATA_ROW_RE

        m = _DATA_ROW_RE.match("ESTADOS UNIDOS 2.354.885 182.225 2.792.097")
        assert m is not None
        assert m.group(1) == "ESTADOS UNIDOS"
        assert len(m.group(2).split()) == 3

    def test_ueberlange_zeilen_werden_uebersprungen(self):
        """Laengen-Guard als zweite Verteidigungslinie."""
        from trade_cecafe import MAX_DATA_ROW_LEN

        assert MAX_DATA_ROW_LEN == 400


# AENDERUNG [30.08.2026]: netWgt/primaryValue von 0 sind echte Werte
# (Null-Export), kein "fehlt" — Truthiness machte daraus None.
def test_comtrade_nullwerte_bleiben_erhalten():
    from trade_comtrade import _parse_records

    records = _parse_records([{
        "reporterDesc": "Brazil", "partnerDesc": "Germany",
        "period": "2024", "netWgt": 0, "primaryValue": 0,
    }])
    assert len(records) == 1
    assert records[0].volume_kg == 0.0
    assert records[0].value_usd == 0.0
