"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Tests fuer die Phase-2-Konnektoren (Trase, CECAFE) — Aggregation
              von Shipment-Zeilen, ZIP-URL-Discovery, PDF-Parsing mit
              brasilianischem Zahlenformat und PT-Ziellandnamen.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 2

import csv
import io

from trade_cecafe import (
    _normalize_destination,
    _parse_money_br,
    _parse_sacas,
    _parse_tipo_text,
)
from trade_models import SACA_KG
from trade_trase import _ZIP_URL_RE, _aggregate_rows

# ── Trase ────────────────────────────────────────────────────────────────────

TRASE_CSV_FIXTURE = """year,state,municipality,exporter,exporter_group,country_of_destination,volume,fob
2016,MINAS GERAIS,MUZAMBINHO,STOCKLER LTDA,STOCKLER LTDA,GERMANY,10.0,40000
2016,MINAS GERAIS,MUZAMBINHO,STOCKLER LTDA,STOCKLER LTDA,GERMANY,5.0,20000
2016,SAO PAULO,SERRA NEGRA,STOCKLER LTDA,STOCKLER LTDA,JAPAN,2.5,9000
2017,MINAS GERAIS,MUZAMBINHO,STOCKLER LTDA,STOCKLER LTDA,GERMANY,8.0,30000
2016,MINAS GERAIS,PATROCINIO,UNKNOWN,UNKNOWN,GERMANY,99.0,1
"""


def _reader():
    return csv.DictReader(io.StringIO(TRASE_CSV_FIXTURE))


def test_trase_aggregates_shipments_on_upsert_key():
    records = _aggregate_rows(_reader(), "Brazil", "http://test/zip")
    # 3 Buckets: MG/Muzambinho->DE 2016 (summiert), SP->JP 2016, MG->DE 2017;
    # UNKNOWN-Exporter wird verworfen
    assert len(records) == 3
    de_2016 = next(
        r for r in records if r.period == "2016" and r.destination_country == "Germany"
        and "Muzambinho" in r.origin_region
    )
    assert de_2016.volume_kg == 15000.0  # (10+5) t -> kg
    assert de_2016.value_usd == 60000.0
    assert de_2016.origin_region == "Minas Gerais / Muzambinho"
    assert de_2016.source == "trase"


def test_trase_normalizes_destination():
    csv_text = TRASE_CSV_FIXTURE.replace("GERMANY", "UNITED STATES")
    records = _aggregate_rows(
        csv.DictReader(io.StringIO(csv_text)), "Brazil", "u"
    )
    assert any(r.destination_country == "USA" for r in records)


# AENDERUNG 10.06.2026: Platzhalter-Region -> '' (statt 'Unknown')
TRASE_PLACEHOLDER_FIXTURE = """year,state,municipality,exporter,exporter_group,country_of_destination,volume,fob
2020,UNKNOWN,UNKNOWN,COFINET SAS,COFINET SAS,GERMANY,10.0,40000
2020,ANTIOQUIA,-,COFINET SAS,COFINET SAS,GERMANY,5.0,20000
"""


def test_trase_placeholder_region_normalized():
    """'UNKNOWN'/'-' in State/Municipality werden zu leerer Region."""
    records = _aggregate_rows(
        csv.DictReader(io.StringIO(TRASE_PLACEHOLDER_FIXTURE)), "Colombia", "u"
    )
    # Zeile 1: beide Platzhalter -> region ''
    # Zeile 2: state ANTIOQUIA, municipality '-' (Platzhalter) -> region 'Antioquia'
    regions = sorted(r.origin_region for r in records)
    assert regions == ["", "Antioquia"]
    # Keine Zeile darf den Literalwert 'Unknown' tragen
    assert all(r.origin_region != "Unknown" for r in records)


def test_trase_zip_url_regex():
    html = (
        '<a href="https://resources.trase.earth/20260609/data/'
        'supply-chains/brazil_coffee_v2_5_1.zip">Download</a>'
    )
    m = _ZIP_URL_RE.search(html)
    assert m is not None
    assert m.group(0).endswith("brazil_coffee_v2_5_1.zip")


# ── CECAFE ───────────────────────────────────────────────────────────────────


def test_parse_sacas_brazilian_format():
    assert _parse_sacas("1.562.920") == 1562920.0
    assert _parse_sacas("391.970") == 391970.0
    assert _parse_sacas("0") == 0.0
    assert _parse_sacas("") is None


def test_normalize_destination_pt():
    assert _normalize_destination("ALEMANHA") == "Germany"
    assert _normalize_destination("E.U.A.") == "USA"
    assert _normalize_destination("PAISES BAIXOS (HOLANDA)") == "Netherlands"
    # Unbekannter Name bleibt erhalten (Title-Case), wird nicht verworfen
    assert _normalize_destination("ATLANTIS") == "Atlantis"


def test_saca_conversion_constant():
    assert SACA_KG == 60.0


# AENDERUNG 10.06.2026: Tests fuer die Kaffee-Art (species)

def test_trase_colombia_species_derived():
    """Kolumbien-Ursprung -> Arabica abgeleitet und gekennzeichnet."""
    records = _aggregate_rows(_reader(), "Colombia", "http://test/zip")
    assert all(r.species == "Arabica" for r in records)
    assert all("abgeleitet" in (r.source_detail or "") for r in records)


def test_trase_brazil_species_empty():
    """Brasilien hat Mischproduktion -> keine Ableitung, species bleibt ''."""
    records = _aggregate_rows(_reader(), "Brazil", "http://test/zip")
    assert all(r.species == "" for r in records)
    assert all("abgeleitet" not in (r.source_detail or "") for r in records)


def test_parse_money_br():
    assert _parse_money_br("1.059.380.646,92") == 1059380646.92
    assert _parse_money_br("47.283.577,62") == 47283577.62
    assert _parse_money_br("") is None


CECAFE_TIPO_FIXTURE = """Exportações Brasileiras de Café
Relatório Mensal x Tipo de Café
MÊS ARÁBICA CONILLON SOLÚVEL TORRADO TOTAL
01/2026 Sacas 2.354.885 182.225 252.638 2.349 2.792.097
Receita 1.059.380.646,92 47.283.577,62 70.769.834,57 1.612.074,64 1.179.046.133,76
02/2026 Sacas 2.069.721 0 329.278 3.934 2.633.488
Receita 912.627.835,21 0,00 92.613.987,01 2.525.465,31 1.066.289.436,19
Sacas 8.983.695 1.283.657 1.337.557 14.259 11.619.168
Receita 1.971.000.000,00 105.805.726,27 163.383.821,58 4.137.539,95 2.245.335.569,95
"""


def test_parse_tipo_text():
    """Tipo-Bericht: je Monat ein Record pro Art mit Volumen und Erloes."""
    records = _parse_tipo_text(CECAFE_TIPO_FIXTURE, "http://test/tipo.pdf")
    # 01/2026: 4 Arten; 02/2026: 3 (CONILLON=0 entfaellt);
    # Summenblock ohne Periodenpraefix wird ignoriert
    assert len(records) == 7
    jan_arabica = next(
        r for r in records if r.period == "2026-01" and r.species == "Arabica"
    )
    assert jan_arabica.reporter_country == "Brazil"
    assert jan_arabica.partner_country == "ALL"
    assert jan_arabica.period_type == "month"
    assert jan_arabica.volume_kg == 2354885 * SACA_KG
    assert jan_arabica.value_usd == 1059380646.92
    jan_robusta = next(
        r for r in records if r.period == "2026-01" and r.species == "Robusta"
    )
    assert jan_robusta.volume_kg == 182225 * SACA_KG
    assert jan_robusta.value_usd == 47283577.62
    feb_species = {r.species for r in records if r.period == "2026-02"}
    assert feb_species == {"Arabica", "Soluble", "Roasted"}


# AENDERUNG [25.08.2026]: F-30 des Fix-Plans — Warennummer je Produktform.
class TestTipoWarennummern:
    """Der Tipo-Parser speicherte ALLE Kategorien unter hs_code '0901'.

    Loeslicher Kaffee ist HS 2101.11, Roestkaffee HS 0901.21. Diese Records
    mischten sich damit unbemerkt unter die Comtrade-Rohkaffee-Referenz, die
    ebenfalls '0901' fuehrt — jede Auswertung ueber hs_code='0901' fuer
    Brasilien enthielt also Nicht-Rohkaffee.
    """

    TEXT = (
        "01/2026 Sacas ARABICA CONILLON SOLUVEL TORRADO TOTAL\n"
        "01/2026 Sacas 2.354.885 182.225 252.638 2.349 2.792.097\n"
    )

    def _records(self):
        from trade_cecafe import _parse_tipo_text

        return {r.species: r for r in
                _parse_tipo_text(self.TEXT, "https://example.com/tipo.pdf")}

    def test_loeslicher_kaffee_bekommt_2101(self):
        assert self._records()["Soluble"].hs_code == "2101"

    def test_roestkaffee_bekommt_090121(self):
        assert self._records()["Roasted"].hs_code == "090121"

    def test_rohkaffee_bleibt_0901(self):
        recs = self._records()
        assert recs["Arabica"].hs_code == "0901"
        assert recs["Robusta"].hs_code == "0901"

    def test_rohkaffee_auswertung_enthaelt_keine_produktformen(self):
        """Der eigentliche Zweck: nach hs_code filtern trennt jetzt sauber."""
        recs = list(self._records().values())
        roh = [r for r in recs if r.hs_code == "0901"]
        assert {r.species for r in roh} == {"Arabica", "Robusta"}

    def test_alle_tipo_zeilen_tragen_all_als_ziel(self):
        """Konvention: 'ALL' = Gesamtexport, nie mit Zielzeilen summierbar."""
        from trade_models import DESTINATION_ALL

        assert all(r.partner_country == DESTINATION_ALL
                   for r in self._records().values())


# AENDERUNG [30.08.2026]: F-05 — Oversize-PDF fuehrt zu Fehlermeldung statt
# Volllast in den Speicher (fetch_limited streamt mit harter Grenze).
def test_cecafe_oversize_pdf_landet_in_errors(monkeypatch):
    import trade_cecafe
    from net_utils import ResponseTooLargeError

    def fake_fetch(url, max_bytes, timeout=None, headers=None):
        raise ResponseTooLargeError(f"Antwort ueberschreitet {max_bytes} Bytes")

    monkeypatch.setattr(trade_cecafe, "fetch_limited", fake_fetch)
    result = trade_cecafe.fetch_flows([2026])
    assert result.country_flows == []
    assert len(result.errors) == len(
        trade_cecafe.CECAFE_PDF_URLS + trade_cecafe.CECAFE_TIPO_PDF_URLS
    )
    assert all("ueberschreitet" in e for e in result.errors)
