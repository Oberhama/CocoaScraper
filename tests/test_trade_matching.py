"""
Author: rahn
Datum: 10.06.2026
Version: 1.1
Beschreibung: Tests fuer trade_matching — Rechtsform-Stripping, exakte/Alias/
              Fuzzy-Matches und Schutz vor False-Positives.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 1

from trade_matching import match_exporter_name, strip_legal_forms

# Test-Mapping unabhaengig von Seed-Daten (Form wie load_mapping_rows)
MAPPING = [
    {
        "id": 1,
        "subsidiary_name": "NKG Stockler",
        "parent_importer": "NKG",
        "alias_brands": "Stockler",
    },
    {
        "id": 2,
        "subsidiary_name": "Volcafe",
        "parent_importer": "Volcafe",
        "alias_brands": "Genuine Origin",
    },
    {
        "id": 3,
        "subsidiary_name": "Sucafina",
        "parent_importer": "Sucafina",
        "alias_brands": "",
    },
    # AENDERUNG 10.06.2026: Zeile mit kurzem Alias fuer Wortgrenzen-Tests
    {
        "id": 4,
        "subsidiary_name": "Neumann Kaffee Gruppe",
        "parent_importer": "NKG",
        "alias_brands": "NKG,Neumann",
    },
]


def test_strip_legal_forms():
    assert strip_legal_forms("STOCKLER COMERCIAL E EXPORTADORA LTDA") == "STOCKLER"
    assert strip_legal_forms("Volcafe Ltd.") == "Volcafe"
    # Vollstaendig wegstrippbarer Name bleibt unveraendert
    assert strip_legal_forms("Trading S.A.") == "Trading S.A."


def test_exact_match_subsidiary():
    m = match_exporter_name("NKG Stockler", MAPPING)
    assert m is not None
    assert m.exporter_group == "NKG"
    assert m.method == "exact"
    assert m.mapping_id == 1


def test_exact_match_parent():
    m = match_exporter_name("nkg", MAPPING)
    assert m is not None
    assert m.exporter_group == "NKG"
    assert m.method == "exact"


def test_alias_match():
    m = match_exporter_name("Genuine Origin Coffee", MAPPING)
    assert m is not None
    assert m.exporter_group == "Volcafe"
    assert m.method == "alias"


def test_fuzzy_match_legal_longform():
    """Juristische Langform (CECAFE-Stil) muss auf die Gruppe aufloesen."""
    m = match_exporter_name("STOCKLER COMERCIAL E EXPORTADORA LTDA", MAPPING)
    assert m is not None
    assert m.exporter_group == "NKG"
    assert m.score >= 80


def test_no_false_positive():
    """Unbekannte Exporteure duerfen NICHT zugeordnet werden."""
    assert match_exporter_name("Cooxupe", MAPPING) is None
    assert match_exporter_name("Exportadora de Cafe Guaxupe", MAPPING) is None


# AENDERUNG 10.06.2026: Regression — Alias-Match nur an Wortgrenzen
def test_alias_requires_word_boundary():
    """Alias als Teilstring INNERHALB eines Wortes darf nicht matchen.

    Real-Fall: 'BOLLIGERNEUMANNMARK' (unabhaengiger Produzent Mark Bolliger,
    Peru) wurde ueber Alias 'Neumann' faelschlich NKG zugeordnet.
    """
    assert match_exporter_name("BOLLIGERNEUMANNMARK", MAPPING) is None


def test_alias_word_boundary_still_matches():
    """Alias als eigenstaendiges Wort im Namen muss weiterhin matchen."""
    m = match_exporter_name("NKG FAZENDAS BRASILEIRAS LIMITADA", MAPPING)
    assert m is not None
    assert m.exporter_group == "NKG"
    assert m.method == "alias"

    m2 = match_exporter_name("Neumann Gruppe Peru", MAPPING)
    assert m2 is not None
    assert m2.exporter_group == "NKG"


def test_empty_input():
    assert match_exporter_name(None, MAPPING) is None
    assert match_exporter_name("   ", MAPPING) is None


# AENDERUNG [30.08.2026]: Kurzreste nach dem Stripping duerfen nicht fuzzy
# matchen — token_set_ratio liefert fuer 1-3 Zeichen trivial hohe Werte.
class TestFuzzyMindestlaenge:
    def _rows(self):
        return [{"id": 1, "subsidiary_name": "Sucafina Brasil",
                 "parent_importer": "Sucafina", "alias_brands": ""}]

    def test_kurzrest_liefert_keinen_fuzzy_match(self):
        from trade_matching import match_exporter_name, strip_legal_forms

        # Nach dem Stripping bleibt nur 'Co' — ein 2-Zeichen-Rest, fuer den
        # token_set_ratio trivial hohe Werte liefert. (Ein KOMPLETT
        # weggestrippter Name faellt dagegen auf das Original zurueck und
        # ist hier nicht gemeint.)
        name = "Coffee Holding Co"
        assert len(strip_legal_forms(name)) < 4
        assert match_exporter_name(name, self._rows()) is None

    def test_normale_namen_matchen_weiterhin(self):
        from trade_matching import match_exporter_name

        treffer = match_exporter_name("Sucafina Brasil Ltda", self._rows())
        assert treffer is not None
        assert treffer.exporter_group == "Sucafina"
