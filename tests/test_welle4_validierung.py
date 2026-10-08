"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer Welle 4 des Fix-Plans vom 19.09.2026 — kleine
              Befunde in Validierung und Feldpruefung (BH-33, BH-34, BH-37).
"""
# AENDERUNG [19.09.2026]: Neue Datei — Welle 4 des Fix-Plans vom 19.09.2026.

import pytest

from lot_validator import validate_lot


# ── BH-33: mehrdeutige Regionen ──────────────────────────────────────────────
# Root Cause: validate_lot schlug die Region direkt in REGION_TO_COUNTRY nach
# und ignorierte AMBIGUOUS_REGIONS. Bolivien/La Paz bekam ein
# country_region_mismatch, und der Korrektur-Pass konnte das Land auf
# Honduras "korrigieren".
def test_mehrdeutige_region_erzeugt_keinen_widerspruch():
    _, flags = validate_lot(origin_country="Bolivia", region="La Paz")
    assert not any(f.startswith("country_region_mismatch") for f in flags)


def test_eindeutige_region_meldet_den_widerspruch_weiter():
    _, flags = validate_lot(origin_country="Ethiopia", region="Huehuetenango")
    assert any(f.startswith("country_region_mismatch") for f in flags)


# ── BH-34: Produktfilter und Umlaute ─────────────────────────────────────────
# Root Cause: Die Begriffe stehen in Umschrift ("muehle"), die Seiten aber in
# echten Umlauten ("Kaffeemühle"). Die Zeichenklasse [a-zaeoeuess] enthielt
# weder ä/ö/ü noch ß.
@pytest.mark.parametrize("bezeichnung", [
    "Kaffeemühle Comandante", "Siebträger 58 mm", "Milchaufschäumer",
    "KAFFEEMÜHLE", "Tasse aus Porzellan",
])
def test_umlaute_werden_erkannt(bezeichnung):
    from product_filter import ist_kein_kaffee_artikel
    assert ist_kein_kaffee_artikel(bezeichnung)


def test_kaffee_mit_umlaut_bleibt_kaffee():
    from product_filter import ist_kein_kaffee_artikel
    assert not ist_kein_kaffee_artikel("Äthiopien Guji Natural")
    assert not ist_kein_kaffee_artikel("Brasilien Süd Minas")


# ── BH-37: Laender- und Sammelbegriffe als Wortteil ──────────────────────────
# Root Cause: _detect_variety erkannte "colombia", "mixed", "various" auch als
# WORTTEIL. "Colombia Washed" im Aufbereitungsfeld wanderte so vollstaendig
# in die Varietaet, die Aufbereitung ging verloren.
def test_aufbereitung_mit_laendernamen_bleibt_aufbereitung():
    from llm_field_checks import _cross_validate_lot_fields
    variety, processing, *_ = _cross_validate_lot_fields(None, "Colombia Washed", None, None)
    assert variety is None
    assert processing == "Colombia Washed"


def test_sorte_colombia_als_ganzer_wert_bleibt_erkannt():
    from llm_field_checks import _detect_variety
    assert _detect_variety("Colombia") == "Colombia"
    assert _detect_variety("Caturra + Colombia") == "Caturra + Colombia"
    assert _detect_variety("Java Washed") is None


# ── BH-36: eine Jahreserkennung fuer URLs ────────────────────────────────────
# Root Cause: llm_vision suchte (20[1-3]\d) ohne Ziffernschutz ("?v=1720231"
# ergab 2023), helpers nahm den ERSTEN Treffer — ein WordPress-Uploadpfad
# /2026/05/ schlug so "report-2023.pdf".
@pytest.mark.parametrize("url, jahr", [
    ("https://r.de/wp-content/uploads/2026/05/report-2023.pdf", 2023),
    ("https://r.de/wp-content/uploads/2026/05/bericht.pdf", None),
    ("https://r.de/bericht.pdf?v=1720231", None),
    ("https://r.de/2024/transparency", 2024),
    ("https://r.de/Transparenzbericht2018.pdf", 2018),
    ("https://r.de/bericht2023.pdf?t=123", 2023),
    ("https://r.de/20241234567/x.pdf", None),
])
def test_jahr_aus_url(url, jahr):
    from helpers import _extract_year_from_url
    assert _extract_year_from_url(url) == jahr


def test_vision_nutzt_die_gemeinsame_funktion():
    import inspect
    import llm_vision
    assert "20[1-3]" not in inspect.getsource(llm_vision)


# ── BH-48: Sackgewicht je Herkunftsland ──────────────────────────────────────
@pytest.mark.parametrize("land, kg", [
    ("Colombia", 70.0), ("Kolumbien", 70.0), ("Honduras", 69.0), ("Peru", 69.0),
    ("Brazil", 60.0), ("Ethiopia", 60.0), (None, 60.0), ("", 60.0),
])
def test_sackgewicht_je_land(land, kg):
    from helpers import sackgewicht_kg
    assert sackgewicht_kg(land) == kg


def test_einheiten_normalisierung_nutzt_das_sackgewicht():
    from database import get_db
    from routes_normalize import normalize_units
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_lot_raw")
        conn.execute("INSERT INTO roaster_lot_raw (roaster_name, coffee_name, origin_country, "
                     "volume_sacks, source_url) VALUES ('R', 'Huila', 'Colombia', 10, 'https://r.de/a')")
    normalize_units()
    with get_db() as conn:
        kg = conn.execute("SELECT volume_kg FROM roaster_lot_raw").fetchone()[0]
        conn.execute("DELETE FROM roaster_lot_raw")
    assert kg == 700.0
