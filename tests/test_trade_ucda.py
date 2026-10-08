"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Tests fuer den UCDA-Konnektor — Annex-4-Zeilenparser (inkl.
              leerer Arabica-Zelle), Monats-Erkennung aus Dateinamen,
              URL-Discovery-Regex und species-Split.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment, Quelle UCDA

from trade_ucda import (
    BAG_KG,
    _PDF_LINK_RE,
    _parse_bags,
    _parse_buyer_row,
    _period_from_filename,
)


def test_period_from_filename():
    cases = {
        "/sites/default/files/2025-07/09-June%202025%20Report%20pptx%281%29.pdf": "2025-06",
        "/sites/default/files/2024-08/July%202024.pdf": "2024-07",
        "/sites/default/files/2025-01/December%202024.pdf": "2024-12",
        "/sites/default/files/2025-03/05-February%202025%20Report.pdf": "2025-02",
    }
    for url, expected in cases.items():
        assert _period_from_filename(url) == expected


def test_period_from_filename_no_month():
    assert _period_from_filename("/sites/default/files/x/Report.pdf") is None


def test_pdf_link_regex():
    html = (
        'href="/sites/default/files/2025-07/09-June%202025%20Report.pdf" '
        'href="/file-download/download/public/929"'
    )
    matches = _PDF_LINK_RE.findall(html)
    assert matches == ["/sites/default/files/2025-07/09-June%202025%20Report.pdf"]


def test_parse_bags():
    assert _parse_bags("93,127") == 93127.0
    assert _parse_bags("640") == 640.0
    assert _parse_bags("") is None
    assert _parse_bags(None) is None
    assert _parse_bags("  ") is None


def test_parse_buyer_row_both_species():
    """Zeile mit Robusta UND Arabica -> zwei Records."""
    row = ["1", "Sucafina SA", "1", "93,127", "30,158", "123,285", "12.16", "12.16"]
    recs = _parse_buyer_row(row, "2025-06", "http://t/r.pdf")
    assert len(recs) == 2
    by_species = {r.species: r for r in recs}
    assert by_species["Robusta"].volume_kg == 93127 * BAG_KG
    assert by_species["Arabica"].volume_kg == 30158 * BAG_KG
    for r in recs:
        assert r.source == "ucda"
        assert r.origin_country == "Uganda"
        assert r.destination_country == "ALL"
        assert r.period == "2025-06"
        assert r.period_type == "month"
        assert r.value_usd is None
        assert r.exporter_name_source == "Sucafina SA"


def test_parse_buyer_row_only_robusta():
    """Leere Arabica-Zelle -> nur ein Robusta-Record (kein Raten)."""
    row = ["13", "Eldegyla Co", "12", "12,950", "", "12,950", "1.28", "59.40"]
    recs = _parse_buyer_row(row, "2025-06", "http://t/r.pdf")
    assert len(recs) == 1
    assert recs[0].species == "Robusta"
    assert recs[0].volume_kg == 12950 * BAG_KG


def test_parse_buyer_row_only_arabica():
    """Nur Arabica befuellt -> ein Arabica-Record."""
    row = ["23", "AgriEvolve", "23", "", "7,260", "7,260", "0.72", "88.77"]
    recs = _parse_buyer_row(row, "2025-06", "http://t/r.pdf")
    assert len(recs) == 1
    assert recs[0].species == "Arabica"
    assert recs[0].volume_kg == 7260 * BAG_KG


def test_parse_buyer_row_skips_non_data():
    """Kopf-/Rauschzeilen (keine numerische Position) -> kein Record."""
    assert _parse_buyer_row(
        ["", "Robusta", "Arabical", "Total Individual", "Cumulative"],
        "2025-06", "u",
    ) == []
    assert _parse_buyer_row(["Total", "907,058", "107,004"], "2025-06", "u") == []
    # Zeile ohne lesbares Total
    assert _parse_buyer_row(
        ["1", "Foo Ltd", "1", "x", "y", "z", "1.0", "1.0"], "2025-06", "u"
    ) == []


# AENDERUNG [30.08.2026]: F-05 — Report-PDFs laufen jetzt ueber fetch_limited;
# ein Oversize-Report wird gemeldet statt ungeprueft an pdfplumber zu gehen.
def test_ucda_oversize_report_landet_in_errors(monkeypatch):
    import trade_ucda
    from net_utils import ResponseTooLargeError

    seiten_html = (
        '<a href="/sites/default/files/09-June 2025 Report.pdf">Juni</a>'
    )

    def fake_fetch(url, max_bytes, timeout=None, headers=None):
        if url == trade_ucda.UCDA_REPORTS_PAGE:
            return seiten_html.encode()
        raise ResponseTooLargeError(f"Antwort ueberschreitet {max_bytes} Bytes")

    monkeypatch.setattr(trade_ucda, "fetch_limited", fake_fetch)
    result = trade_ucda.fetch_flows([2025])
    assert result.flows == []
    assert any("ueberschreitet" in e for e in result.errors)
