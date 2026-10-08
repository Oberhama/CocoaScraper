"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-47 — ein Roaster-Lot passt nur zu einem
              Importer-Angebot aus derselben Zeit.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-47 des Fix-Plans vom 19.09.2026.
# Root Cause: Das Matching kannte keine Zeit. Im Lauf vom 19.09.2026 verbanden
# 28 von 58 Matches Roaster-Lots aus 2019-2022 mit Spot-Angeboten, die 2026
# gecrawlt wurden — etwa "HONDURAS MARCALA" (Hot Roasted Love 2021) mit
# "Honduras SHG Cams Marcala EP" (Royal NY, aktuelle Spot-Liste).
# Importer-Lots tragen kein eigenes Jahr; Stellvertreter ist das Crawl-Datum
# der raw-Zeile (Spot-Listen sind Momentaufnahmen), nicht created_at von
# clean — das ist das Extraktionsdatum.

import inspect

from fingerprint_matching import FingerprintConfig, _compute_match


def _paar(roestjahr, angebot):
    roaster = {"id": 1, "coffee_name": "Honduras Marcala", "region": "Marcala",
               "report_year": roestjahr}
    importer = {"id": 2, "coffee_name": "Honduras Marcala", "region": "Marcala",
                "importer_name": "Royalny", "angebot_datum": angebot}
    return roaster, importer


def test_fuenf_jahre_auseinander_ist_kein_match():
    assert _compute_match(*_paar(2021, "2026-08-30 17:14:21"), FingerprintConfig()) is None


def test_ein_jahr_auseinander_ist_moeglich():
    assert _compute_match(*_paar(2025, "2026-08-30"), FingerprintConfig()) is not None


def test_ohne_jahr_bleibt_das_matching_moeglich():
    assert _compute_match(*_paar(None, "2026-08-30"), FingerprintConfig()) is not None


def test_angebotsdatum_kommt_aus_der_raw_zeile():
    import fingerprint_matching

    quelle = inspect.getsource(fingerprint_matching.run_fingerprint_matching)
    assert "angebot_datum" in quelle and "importer_lot_raw" in quelle
