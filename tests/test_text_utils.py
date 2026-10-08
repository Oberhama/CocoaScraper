"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Textaufbereitung — Reparatur abgeschnittener
              LLM-JSON-Antworten, Produzenten-Normalisierung und die Zerlegung
              kombinierter Region/Kooperative-Angaben.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# text_utils.py lag bei 11 % Abdeckung. _parse_json_lenient steht am Ende
# JEDES LLM-Aufrufs im Projekt (llm_vision, llm_review, llm_exporter_sources):
# schlaegt die Reparatur fehl, ist der komplette Crawl-Ertrag einer Seite weg,
# und zwar still — die Funktion liefert None, kein Fehler.

import json

import pytest

from text_utils import (
    _count_json_nesting,
    _normalize_producer,
    _parse_json_lenient,
    _strip_accents,
    split_region_cooperative,
)


class TestCountJsonNesting:
    def test_ausgeglichen(self):
        assert _count_json_nesting('{"a": [1, 2]}') == (0, 0)

    def test_offene_klammern(self):
        assert _count_json_nesting('{"a": [1, 2') == (1, 1)

    def test_klammern_in_strings_zaehlen_nicht(self):
        """Der Root Cause der frueheren Reparatur: naives Zaehlen ueber Strings."""
        assert _count_json_nesting('{"name": "Finca {La Paz}"}') == (0, 0)

    def test_maskierte_anfuehrungszeichen(self):
        assert _count_json_nesting('{"name": "sagt \\"hallo\\""}') == (0, 0)

    def test_maskierter_backslash_beendet_die_maskierung(self):
        assert _count_json_nesting('{"pfad": "C:\\temp"}') == (0, 0)


class TestParseJsonLenient:
    @pytest.mark.parametrize("roh", [None, "", "   ", "\n\t "])
    def test_leere_eingabe_ergibt_none(self, roh):
        """LLMs liefern gelegentlich content=None; json.loads wuerfe TypeError."""
        assert _parse_json_lenient(roh) is None

    def test_sauberes_objekt(self):
        assert _parse_json_lenient('{"a": 1}') == {"a": 1}

    def test_sauberes_array(self):
        assert _parse_json_lenient('[1, 2, 3]') == [1, 2, 3]

    def test_markdown_zaun_wird_entfernt(self):
        roh = '```json\n{"lots": []}\n```'
        assert _parse_json_lenient(roh) == {"lots": []}

    def test_markdown_zaun_ohne_sprachangabe(self):
        assert _parse_json_lenient('```\n{"a": 1}\n```') == {"a": 1}

    def test_abgeschnittenes_array_wird_repariert(self):
        """Der Hauptfall: max_tokens erreicht, letztes Objekt unvollstaendig."""
        roh = '[{"name": "Lot A"}, {"name": "Lot B"}, {"name": "Lot C'
        ergebnis = _parse_json_lenient(roh)
        assert isinstance(ergebnis, list)
        assert len(ergebnis) == 2
        assert ergebnis[0]["name"] == "Lot A"

    def test_reparatur_erhaelt_die_vollstaendigen_eintraege(self):
        roh = '{"lots": [{"coffee_name": "Huila"}, {"coffee_name": "Nari'
        ergebnis = _parse_json_lenient(roh)
        assert ergebnis is not None
        lots = ergebnis["lots"] if isinstance(ergebnis, dict) else ergebnis
        assert lots[0]["coffee_name"] == "Huila"

    def test_voelliger_unsinn_ergibt_none(self):
        assert _parse_json_lenient("Es tut mir leid, ich kann das nicht.") is None

    def test_reparatur_liefert_gueltiges_json(self):
        """Das Ergebnis muss serialisierbar sein, sonst bricht es spaeter."""
        roh = '[{"a": 1}, {"b": 2}, {"c'
        ergebnis = _parse_json_lenient(roh)
        assert json.loads(json.dumps(ergebnis)) == ergebnis


class TestStripAccents:
    @pytest.mark.parametrize("eingabe,erwartet", [
        ("Elías", "Elias"),
        ("Muñoz", "Munoz"),
        ("Müller", "Muller"),
        ("São Paulo", "Sao Paulo"),
        ("Ohne", "Ohne"),
    ])
    def test_diakritika_entfernt(self, eingabe, erwartet):
        assert _strip_accents(eingabe) == erwartet


class TestNormalizeProducer:
    @pytest.mark.parametrize("leer", [None, "", "   "])
    def test_leer_ergibt_none(self, leer):
        assert _normalize_producer(leer) is None

    def test_akzentvarianten_treffen_denselben_wert(self):
        """Der Zweck der Funktion: OCR-Varianten duerfen nicht fragmentieren."""
        assert _normalize_producer("Elías Roa") == _normalize_producer("Elias Roa")

    def test_gross_klein_egal(self):
        assert _normalize_producer("elias roa") == _normalize_producer("Elias Roa")

    def test_unbekannter_name_bleibt_erhalten(self):
        """Kein stiller Verlust — nur Akzente fallen weg."""
        assert _normalize_producer("  Finca Nueva  ") == "Finca Nueva"


class TestSplitRegionCooperative:
    @pytest.mark.parametrize("leer", [None, "", "   "])
    def test_leer(self, leer):
        assert split_region_cooperative(leer) == (None, None)

    def test_bekannte_region_allein(self):
        region, coop = split_region_cooperative("Huila")
        assert region == "Huila"
        assert coop is None

    def test_region_komma_kooperative(self):
        region, coop = split_region_cooperative("Huila, Coocentral")
        assert (region, coop) == ("Huila", "Coocentral")

    def test_kooperative_komma_region_wird_gedreht(self):
        """Die Reihenfolge in der Quelle ist nicht verlaesslich."""
        region, coop = split_region_cooperative("Coocentral, Huila")
        assert (region, coop) == ("Huila", "Coocentral")

    @pytest.mark.parametrize("trenner", [", ", " / ", " - "])
    def test_alle_trennzeichen(self, trenner):
        region, coop = split_region_cooperative(f"Huila{trenner}Coocentral")
        assert region == "Huila"
        assert coop == "Coocentral"

    def test_zwei_bekannte_regionen_bleiben_zusammen(self):
        region, coop = split_region_cooperative("Huila, Narino")
        assert coop is None
        assert region == "Huila, Narino"

    def test_unbekannte_kombination_erster_teil_gilt_als_region(self):
        region, coop = split_region_cooperative("Alpha, Beta")
        assert (region, coop) == ("Alpha", "Beta")

    def test_unbekannter_einzelwert_bleibt_region(self):
        """Historisch stand dort meist eine Region — kein Verwerfen."""
        assert split_region_cooperative("Irgendwo") == ("Irgendwo", None)

    def test_nur_beim_ersten_trenner_geteilt(self):
        region, coop = split_region_cooperative("Huila, Coocentral, Sektion 3")
        assert region == "Huila"
        assert coop == "Coocentral, Sektion 3"
