"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-24 — Matching-Signale zaehlen nur, wenn beide
              Seiten Daten haben; "high" braucht ein Partie-Signal;
              resolved_importer folgt dem aktuellen Mapping.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-24 des Fix-Plans vom 19.09.2026.
# Root Cause 1: Ein Signal galt als aktiv, sobald EINE Seite Daten hatte.
#   importer_name ist immer gesetzt, das Exporter-Signal zaehlte also stets
#   mit Score 0, solange resolved_importer fehlte (bei allen Lots). Name- und
#   Regionstreffer ergaben so hoechstens 72,7; "high" war ohne ICO-Boost
#   unerreichbar.
# Root Cause 2: resolve_exporters_for_lots loeste nur leere Werte auf; nach
#   einer Mapping-Aenderung blieb der alte Wert fuer immer stehen.
# Root Cause 3: Rechtsformen ("OLAM SC") verhinderten die Aufloesung
#   (fuzz 73 gegen "Olam", Schwelle 80).

import pytest

from database import get_db
from fingerprint_matching import FingerprintConfig, _compute_match


def _paar(**zusatz_importer):
    roaster = {"id": 1, "coffee_name": "Finca El Paraiso Geisha", "region": "Huila"}
    importer = {"id": 2, "coffee_name": "Finca El Paraiso Geisha", "region": "Huila",
                "importer_name": "Royalny", "lot_number": "RNY-118"}
    importer.update(zusatz_importer)
    return roaster, importer


def test_einseitige_signale_druecken_den_score_nicht():
    match = _compute_match(*_paar(), FingerprintConfig())
    assert match["match_score"] == 100.0


def test_ohne_partie_signal_hoechstens_medium():
    match = _compute_match(*_paar(), FingerprintConfig())
    assert match["confidence_level"] == "medium"


# AENDERUNG [19.09.2026]: Nachtrag nach dem Match-Lauf vom 19.09.2026 — mit
# nur beidseitigen Signalen hob die Umverteilung reine Regionstreffer auf
# 70-89 Punkte (33 "medium", z. B. "Organic Ki-Saya Chiapas" gegen zehn
# verschiedene Chiapas-Partien eines Importeurs). Eine Gegend benennt keine
# Partie: ohne Partie-Signal "medium" nur bei nahezu gleichem Namen.
def test_regionstreffer_mit_aehnlichem_namen_bleibt_low():
    roaster = {"id": 1, "coffee_name": "Organic Ki-Saya Chiapas", "region": "Chiapas"}
    importer = {"id": 2, "coffee_name": "Organic Mexico Altura Chiapas",
                "region": "Chiapas", "importer_name": "Royalny"}
    match = _compute_match(roaster, importer, FingerprintConfig())
    assert match is not None and match["confidence_level"] == "low"


def test_mit_partie_signal_high():
    roaster, importer = _paar(ico_number="12/1234/12345")
    roaster["ico_number"] = "12/1234/12345"
    assert _compute_match(roaster, importer, FingerprintConfig())["confidence_level"] == "high"


def test_nur_ein_aktives_signal_hoechstens_low():
    roaster = {"id": 1, "coffee_name": "Huila Supremo"}
    importer = {"id": 2, "coffee_name": "Huila Supremo", "importer_name": "X"}
    match = _compute_match(roaster, importer, FingerprintConfig())
    assert match is not None and match["confidence_level"] == "low"


@pytest.fixture
def mapping_und_lot():
    with get_db() as conn:
        conn.execute("DELETE FROM lot_match")
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute("DELETE FROM exporter_mapping")
        conn.execute("INSERT INTO exporter_mapping (subsidiary_name, parent_importer) "
                     "VALUES ('Olam Coffee', 'Olam')")
        lot_id = conn.execute(
            "INSERT INTO roaster_lot_clean (roaster_name, coffee_name, exporter_name, "
            "resolved_importer) VALUES ('R', 'X', 'OLAM SC', 'Veraltet')").lastrowid
    yield lot_id
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_clean")
        conn.execute("DELETE FROM exporter_mapping")


def test_rechtsform_verhindert_die_aufloesung_nicht():
    from fingerprint_mapping import resolve_exporter

    with get_db() as conn:
        conn.execute("DELETE FROM exporter_mapping")
        conn.execute("INSERT INTO exporter_mapping (subsidiary_name, parent_importer) "
                     "VALUES ('Olam Coffee', 'Olam')")
        try:
            assert resolve_exporter("OLAM SC", conn) == "Olam"
        finally:
            conn.execute("DELETE FROM exporter_mapping")


def test_aufloesung_folgt_dem_aktuellen_mapping(mapping_und_lot):
    from fingerprint_mapping import resolve_exporters_for_lots

    with get_db() as conn:
        resolve_exporters_for_lots(conn)
        assert conn.execute("SELECT resolved_importer FROM roaster_lot_clean WHERE id = ?",
                            (mapping_und_lot,)).fetchone()[0] == "Olam"
        conn.execute("DELETE FROM exporter_mapping")
        resolve_exporters_for_lots(conn)
        assert conn.execute("SELECT resolved_importer FROM roaster_lot_clean WHERE id = ?",
                            (mapping_und_lot,)).fetchone()[0] is None
