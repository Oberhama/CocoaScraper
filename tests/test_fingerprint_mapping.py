"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer Exporter-Aufloesung, Zertifikatsabgleich und die
              Frage, ob aus einer Region auf ein Land geschlossen werden darf.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# fingerprint_mapping.py lag bei 35 %. AMBIGUOUS_REGIONS ist das Herzstueck von
# F-19: steht eine Region faelschlich NICHT auf dieser Liste, ueberschreibt die
# Inferenz das vom LLM gelesene Herkunftsland — und der Rohwert existiert
# danach nirgends mehr.

import pytest

from database import get_db
from fingerprint_mapping import (
    AMBIGUOUS_REGIONS,
    EXPORTER_SEED,
    REGION_TO_COUNTRY,
    match_certification,
    region_ist_eindeutig,
    resolve_exporter,
    seed_exporter_mappings,
)


class TestMatchCertification:
    @pytest.mark.parametrize("a,b", [
        (None, "FLO-1234"), ("FLO-1234", None), (None, None),
        ("", "FLO-1234"), ("   ", "FLO-1234"),
    ])
    def test_fehlende_werte_ergeben_null(self, a, b):
        assert match_certification(a, b) == 0.0

    def test_exakter_treffer(self):
        assert match_certification("FLO-1234", "FLO-1234") == 1.0

    def test_gross_klein_und_leerzeichen_egal(self):
        assert match_certification("  flo-1234 ", "FLO-1234") == 1.0

    def test_teiltreffer(self):
        assert match_certification("FLO-1234", "FLO-1234-EXT") == 0.5

    def test_teiltreffer_ist_symmetrisch(self):
        assert match_certification("FLO-1234-EXT", "FLO-1234") == 0.5

    def test_kein_treffer(self):
        assert match_certification("FLO-1234", "RA-9999") == 0.0

    def test_rueckgabe_liegt_immer_zwischen_null_und_eins(self):
        for a, b in (("A", "A"), ("A", "AB"), ("A", "B"), (None, "A")):
            assert 0.0 <= match_certification(a, b) <= 1.0


class TestRegionIstEindeutig:
    @pytest.mark.parametrize("leer", [None, "", "   "])
    def test_leere_region_erlaubt_keinen_schluss(self, leer):
        assert region_ist_eindeutig(leer) is False

    @pytest.mark.parametrize("region", sorted(AMBIGUOUS_REGIONS))
    def test_mehrdeutige_regionen_erlauben_keinen_schluss(self, region):
        assert region_ist_eindeutig(region) is False

    def test_gross_klein_und_leerzeichen_egal(self):
        assert region_ist_eindeutig("  Amazonas  ") is False

    @pytest.mark.parametrize("region", ["Yirgacheffe", "Huila", "Nyeri"])
    def test_eindeutige_regionen(self, region):
        assert region_ist_eindeutig(region) is True

    def test_keine_mehrdeutige_region_ist_inferierbar(self):
        """Die eigentliche Schutzeigenschaft aus F-19.

        Vier Eintraege (san juan, san jose, concepcion, la union) stehen
        vorsorglich auf der Liste, ohne in REGION_TO_COUNTRY zu stehen — sie
        wirken erst, wenn jemand die Region spaeter ergaenzt. Das ist Absicht
        und kein Fehler, deshalb wird hier die Wirkung geprueft und nicht die
        Deckungsgleichheit der beiden Mengen.
        """
        durchgerutscht = [r for r in AMBIGUOUS_REGIONS if region_ist_eindeutig(r)]
        assert not durchgerutscht, (
            f"Inferenz waere erlaubt fuer: {durchgerutscht}"
        )

    def test_vorsorgliche_eintraege_sind_bekannt(self):
        """Haelt fest, welche Eintraege heute noch keine Wirkung haben."""
        ohne_mapping = {r for r in AMBIGUOUS_REGIONS if r not in REGION_TO_COUNTRY}
        assert ohne_mapping == {"san juan", "san jose", "concepcion", "la union"}, (
            f"Der Bestand hat sich geaendert: {sorted(ohne_mapping)} — bitte pruefen, "
            f"ob die Region in REGION_TO_COUNTRY aufgenommen wurde."
        )

    def test_mappingschluessel_sind_kleingeschrieben(self):
        falsch = [k for k in REGION_TO_COUNTRY if k != k.lower()]
        assert not falsch, f"Nie erreichbare Schluessel: {falsch}"


class TestResolveExporter:
    @pytest.fixture(autouse=True)
    def _mapping(self):
        with get_db() as conn:
            seed_exporter_mappings(conn)
        yield
        with get_db() as conn:
            conn.execute("DELETE FROM exporter_mapping")

    @pytest.mark.parametrize("leer", [None, "", "   "])
    def test_leerer_name(self, leer):
        with get_db() as conn:
            assert resolve_exporter(leer, conn) is None

    def test_bekannte_tochter_wird_auf_die_mutter_abgebildet(self):
        eintrag = EXPORTER_SEED[0]
        with get_db() as conn:
            assert resolve_exporter(eintrag["subsidiary_name"], conn) == eintrag["parent_importer"]

    def test_unbekannter_name_ergibt_none(self):
        with get_db() as conn:
            assert resolve_exporter("Voellig Unbekannt GmbH 9912", conn) is None

    def test_seed_ist_idempotent(self):
        with get_db() as conn:
            vorher = conn.execute("SELECT COUNT(*) FROM exporter_mapping").fetchone()[0]
            seed_exporter_mappings(conn)
            assert conn.execute(
                "SELECT COUNT(*) FROM exporter_mapping").fetchone()[0] == vorher


class TestExporterSeed:
    def test_jeder_eintrag_hat_die_pflichtfelder(self):
        for eintrag in EXPORTER_SEED:
            assert eintrag.get("subsidiary_name"), eintrag
            assert eintrag.get("parent_importer"), eintrag

    def test_keine_doppelten_tochternamen(self):
        namen = [e["subsidiary_name"].lower() for e in EXPORTER_SEED]
        doppelt = {n for n in namen if namen.count(n) > 1}
        assert not doppelt, f"Mehrfach im Seed: {sorted(doppelt)}"
