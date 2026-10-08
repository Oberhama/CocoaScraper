"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die botanische Artableitung aus der Varietaet.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# llm_species.py lag bei 45 %. Die Art landet in roaster_lot_clean.species und
# ist ein Auswertungsfeld; eine falsche Ableitung faellt nirgends auf.

import pytest

from llm_species import VARIETY_TO_SPECIES, derive_species


class TestDeriveSpecies:
    @pytest.mark.parametrize("leer", [None, "", "   "])
    def test_leer_ergibt_none(self, leer):
        assert derive_species(leer) is None

    @pytest.mark.parametrize("varietaet,art", [
        ("Bourbon", "Arabica"),
        ("Geisha", "Arabica"),
        ("Castillo", "Arabica"),
        ("74110", "Arabica"),
    ])
    def test_bekannte_arabica_varietaeten(self, varietaet, art):
        assert derive_species(varietaet) == art

    def test_gross_klein_egal(self):
        assert derive_species("BOURBON") == derive_species("bourbon")

    def test_umschliessende_leerzeichen(self):
        assert derive_species("  Caturra  ") == "Arabica"

    @pytest.mark.parametrize("trenner", [",", "+", "&", "/"])
    def test_mehrere_varietaeten_erste_erkannte_gewinnt(self, trenner):
        assert derive_species(f"Bourbon{trenner}Caturra") == "Arabica"

    def test_unbekannte_erste_varietaet_wird_uebersprungen(self):
        """Sonst faellt eine ganze Zeile aus, weil vorn Muell steht."""
        assert derive_species("Unbekanntes Zeug, Bourbon") == "Arabica"

    def test_unbekannte_varietaet_ergibt_none(self):
        """Kein Rateversuch — None ist ehrlicher als eine falsche Art."""
        assert derive_species("Phantasiesorte XY") is None

    def test_robusta_wird_nicht_als_arabica_gemeldet(self):
        robusta = [v for v, a in VARIETY_TO_SPECIES.items() if a == "Robusta"]
        assert robusta, "Keine Robusta-Varietaeten in der Tabelle"
        assert derive_species(robusta[0]) == "Robusta"

    def test_tabelle_kennt_nur_gueltige_arten(self):
        assert set(VARIETY_TO_SPECIES.values()) <= {"Arabica", "Robusta", "Liberica"}

    def test_tabellenschluessel_sind_kleingeschrieben(self):
        """derive_species schlaegt mit .lower() nach — Grossbuchstaben waeren tot."""
        falsch = [k for k in VARIETY_TO_SPECIES if k != k.lower()]
        assert not falsch, f"Nie erreichbare Schluessel: {falsch}"
