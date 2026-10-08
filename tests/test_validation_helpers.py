"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Hilfsfunktionen des Validierungs-Passes —
              robustes Einlesen der validation_flags, Typpruefung der
              LLM-Korrekturwerte und Flag-Bereinigung.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# validation_helpers.py lag bei 51 %. Die drei Funktionen tragen F-12 und
# F-16: ein einziger defekter Flag-Wert legte frueher zwei Endpoints lahm, und
# ungeprueft uebernommene LLM-Werte landeten als Text in Zahlenspalten.

import json

import pytest

from validation_helpers import (
    _ALLOWED_CORRECTION_FIELDS,
    _CORRECTION_PROMPT,
    _FLAG_TO_FIELD,
    _LLM_NEEDED,
    _load_flags,
    _pruefe_korrekturwerte,
    _remaining_flags_after_correction,
)


class TestLoadFlags:
    @pytest.mark.parametrize("leer", [None, "", 0])
    def test_leere_werte_ergeben_leere_liste(self, leer):
        assert _load_flags(leer) == []

    def test_gueltige_liste(self):
        assert _load_flags('["origin_invalid:XX", "volume_suspicious"]') == [
            "origin_invalid:XX", "volume_suspicious"]

    def test_defektes_json_wirft_nicht(self):
        """F-12: eine einzige kaputte Zeile legte Auto-Fix und Uebersicht lahm."""
        assert _load_flags("{kein json") == []

    def test_dict_statt_liste_wird_verworfen(self):
        """Ein dict wuerde spaeter in f.split(':') scheitern."""
        assert _load_flags('{"a": 1}') == []

    def test_zahl_statt_liste_wird_verworfen(self):
        assert _load_flags("42") == []

    def test_nicht_string_eintraege_werden_gefiltert(self):
        assert _load_flags('["gut", 42, null, {"x": 1}]') == ["gut"]

    def test_leere_liste(self):
        assert _load_flags("[]") == []

    def test_ergebnis_ist_immer_eine_liste_von_strings(self):
        for roh in (None, "", "kaputt", '{"a":1}', "42", '["a", 1]', "[]"):
            ergebnis = _load_flags(roh)
            assert isinstance(ergebnis, list)
            assert all(isinstance(f, str) for f in ergebnis)


class TestPruefeKorrekturwerte:
    def test_none_bedeutet_feld_leeren(self):
        """Gueltige Anweisung, keine ungueltige Korrektur."""
        assert _pruefe_korrekturwerte({"variety": None}) == {"variety": None}

    def test_gueltige_zahl_wird_uebernommen(self):
        assert _pruefe_korrekturwerte({"altitude_masl": "1750"})["altitude_masl"] == 1750.0

    def test_text_ohne_zahl_wird_verworfen(self):
        """F-16: sonst landet Text in einer REAL-Spalte."""
        assert "altitude_masl" not in _pruefe_korrekturwerte(
            {"altitude_masl": "keine Ahnung"})

    def test_zahl_im_text_wird_uebernommen(self):
        """Gewollt: 'ca. 1700 m' ist eine brauchbare Angabe, kein Muell."""
        assert _pruefe_korrekturwerte(
            {"altitude_masl": "ca. 1700 m"})["altitude_masl"] == 1700.0

    def test_preis_wird_als_preis_geparst(self):
        """price_fob nutzt field_kind='price' — 3.50 ist ein Dezimalwert."""
        assert _pruefe_korrekturwerte({"price_fob": "3.50"})["price_fob"] == 3.50

    def test_nicht_text_in_textfeld_wird_verworfen(self):
        assert "variety" not in _pruefe_korrekturwerte({"variety": 42})
        assert "variety" not in _pruefe_korrekturwerte({"variety": ["Bourbon"]})

    def test_text_wird_getrimmt(self):
        assert _pruefe_korrekturwerte({"variety": "  Bourbon  "})["variety"] == "Bourbon"

    def test_leerer_text_wird_zu_none(self):
        assert _pruefe_korrekturwerte({"variety": "   "})["variety"] is None

    def test_ueberlanger_text_wird_verworfen(self):
        """Ein LLM, das statt der Sorte den halben Seitentext liefert."""
        assert "variety" not in _pruefe_korrekturwerte({"variety": "x" * 500})

    @pytest.mark.parametrize("feld,wert", [
        ("price_fob", -5),
        ("price_fob", 0),
        ("volume_kg", 0),
        ("volume_kg", -100),
        ("origin_country", "washed"),
        ("origin_country", "blend"),
    ])
    def test_harte_ungueltigkeit_wird_verworfen(self, feld, wert):
        """Die Plausibilisierung ist die zweite Schranke hinter der Typpruefung."""
        assert feld not in _pruefe_korrekturwerte({feld: wert})

    def test_unplausible_aber_zulaessige_werte_kommen_durch(self):
        """Bewusst so: F-15/F-19/F-20/F-23 haben durchgehend "behalten und
        flaggen" entschieden statt zu verwerfen. Dass das Flag dann auch
        wirklich stehenbleibt, sichert TestRemainingFlagsAfterCorrection ab.
        """
        assert _pruefe_korrekturwerte(
            {"origin_country": "Colombia", "altitude_masl": 99999}
        )["altitude_masl"] == 99999.0

    def test_gueltiges_land_kommt_durch(self):
        assert _pruefe_korrekturwerte(
            {"origin_country": "Colombia"})["origin_country"] == "Colombia"

    def test_leeres_dict(self):
        assert _pruefe_korrekturwerte({}) == {}

    def test_mehrere_felder_werden_einzeln_bewertet(self):
        """Ein schlechter Wert darf die guten nicht mitreissen."""
        geprueft = _pruefe_korrekturwerte({
            "variety": "Bourbon",
            "altitude_masl": "keine Ahnung",
        })
        assert geprueft["variety"] == "Bourbon"
        assert "altitude_masl" not in geprueft


class TestRemainingFlagsAfterCorrection:
    def test_ohne_korrektur_bleiben_alle_flags(self):
        flags = ["origin_invalid:XX", "volume_suspicious"]
        assert _remaining_flags_after_correction(flags, {}) == flags

    def test_korrigiertes_feld_raeumt_sein_flag_ab(self):
        """F-16-Vorlaeufer: sonst geht dasselbe Lot bei jedem Lauf erneut ans LLM."""
        assert _remaining_flags_after_correction(
            ["origin_invalid:XX"], {"origin_country": "Colombia"}) == []

    def test_flag_mit_zusatzinfo_wird_ebenfalls_erkannt(self):
        assert _remaining_flags_after_correction(
            ["variety_maybe_region:Huila"], {"variety": "Bourbon"}) == []

    def test_nicht_llm_flags_bleiben_immer_erhalten(self):
        """price_suspicious gehoert nicht in den Korrektur-Pass."""
        assert _remaining_flags_after_correction(
            ["price_suspicious"], {"price_fob": 3.5}) == ["price_suspicious"]

    def test_korrektur_eines_anderen_feldes_laesst_das_flag_stehen(self):
        assert _remaining_flags_after_correction(
            ["origin_invalid:XX"], {"variety": "Bourbon"}) == ["origin_invalid:XX"]

    def test_leere_flagliste(self):
        assert _remaining_flags_after_correction([], {"variety": "Bourbon"}) == []


class TestNachpruefungDesKorrigiertenStandes:
    """Welle 6.2: ein Flag darf nur verschwinden, wenn der neue Wert es aufloest."""

    LOT = {
        "origin_country": "Colombia",
        "altitude_masl": 1400.0,
        "volume_kg": None,
        "price_fob": None,
        "variety": None,
        "processing_method": None,
        "region": None,
    }
    FLAG = "altitude_out_of_range:1400m_for_Colombia_(expected_1200-2200m)"

    def test_plausible_korrektur_raeumt_das_flag_ab(self):
        rest = _remaining_flags_after_correction(
            [self.FLAG], {"altitude_masl": 1800.0}, self.LOT)
        assert rest == []

    def test_unsinnige_korrektur_behaelt_das_flag(self):
        """Sonst steht das Lot dauerhaft mit 99999 m und ohne jeden Hinweis da —
        der Korrektur-Pass laeuft nur ueber geflaggte Zeilen und saehe es nie
        wieder an.
        """
        rest = _remaining_flags_after_correction(
            [self.FLAG], {"altitude_masl": 99999.0}, self.LOT)
        assert any(f.startswith("altitude_out_of_range") for f in rest)
        assert "99999" in rest[0], "Das Flag soll den NEUEN Wert nennen"

    def test_neue_probleme_werden_ergaenzt(self):
        """Eine Korrektur kann ein Problem an anderer Stelle erzeugen."""
        rest = _remaining_flags_after_correction(
            [], {"volume_kg": 999_999_999.0}, self.LOT)
        assert any(f.startswith("volume_suspicious") for f in rest)

    def test_ohne_lot_stand_bleibt_das_alte_verhalten(self):
        """Die Nachpruefung braucht den Ausgangsstand, um Felder zusammenzufuehren."""
        assert _remaining_flags_after_correction(
            [self.FLAG], {"altitude_masl": 99999.0}) == []

    def test_kein_flag_wird_doppelt_aufgenommen(self):
        rest = _remaining_flags_after_correction(
            [self.FLAG], {"altitude_masl": 99999.0}, self.LOT)
        schluessel = [f.split(":")[0] for f in rest]
        assert len(schluessel) == len(set(schluessel))


class TestNachschlagetabellen:
    def test_jedes_llm_flag_hat_ein_zielfeld(self):
        """Ohne Zuordnung wird das Flag nach der Korrektur nie abgeraeumt."""
        ohne = _LLM_NEEDED - set(_FLAG_TO_FIELD)
        assert not ohne, f"Flags ohne Feld-Zuordnung: {sorted(ohne)}"

    def test_jedes_zielfeld_ist_beschreibbar(self):
        """Sonst verwirft die Whitelist die Korrektur, die gerade erlaubt wurde."""
        fremd = set(_FLAG_TO_FIELD.values()) - _ALLOWED_CORRECTION_FIELDS
        assert not fremd, f"Zielfelder ausserhalb der Whitelist: {sorted(fremd)}"

    def test_prompt_nennt_die_platzhalter(self):
        for platzhalter in ("{", "}"):
            assert platzhalter in _CORRECTION_PROMPT

    def test_prompt_verlangt_json(self):
        assert "JSON" in _CORRECTION_PROMPT.upper()

    def test_whitelist_ist_nicht_leer(self):
        assert _ALLOWED_CORRECTION_FIELDS

    def test_whitelist_enthaelt_keine_gefaehrlichen_spaltennamen(self):
        """Die Felder gehen in ein UPDATE — nur bekannte Spalten sind erlaubt."""
        for feld in _ALLOWED_CORRECTION_FIELDS:
            assert feld.replace("_", "").isalnum(), f"Verdaechtiger Spaltenname: {feld}"


def test_flags_lassen_sich_zurueckschreiben():
    """Der Rundweg, den der Korrektur-Thread geht: laden, kuerzen, ablegen."""
    roh = json.dumps(["origin_invalid:XX", "price_suspicious"])
    flags = _load_flags(roh)
    rest = _remaining_flags_after_correction(flags, {"origin_country": "Peru"})
    assert _load_flags(json.dumps(rest)) == ["price_suspicious"]
