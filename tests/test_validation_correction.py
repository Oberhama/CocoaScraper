"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Flag-Bereinigung im LLM-Korrektur-Pass (routes_validation).
"""
from validation_helpers import _remaining_flags_after_correction


class TestRemainingFlagsAfterCorrection:
    """Flags muessen ueber das _FLAG_TO_FIELD-Mapping entfernt werden.

    Regressionstest: Der fruehere Substring-Vergleich entfernte korrigierte
    Flags nie (z.B. 'origin_country' kommt in 'origin_invalid:...' nicht vor),
    wodurch Lots bei jedem Lauf erneut ans LLM geschickt wurden.
    """

    def test_origin_flag_removed_after_correction(self):
        flags = [
            "origin_invalid:not_a_country:Decaf",
            "price_suspicious:very_high:55_per_kg",
        ]
        remaining = _remaining_flags_after_correction(
            flags, {"origin_country": "Ethiopia"}
        )
        assert remaining == ["price_suspicious:very_high:55_per_kg"]

    def test_altitude_flags_removed(self):
        flags = ["altitude_out_of_range:9000m_for_Kenya_(expected_1400-2300m)"]
        remaining = _remaining_flags_after_correction(flags, {"altitude_masl": 1800.0})
        assert remaining == []

    def test_volume_flag_removed(self):
        flags = ["volume_suspicious:very_large:500000kg"]
        remaining = _remaining_flags_after_correction(flags, {"volume_kg": 5000.0})
        assert remaining == []

    def test_variety_flags_removed(self):
        flags = ["variety_maybe_region:Gayo", "variety_contains_processing:Washed Bourbon"]
        remaining = _remaining_flags_after_correction(flags, {"variety": "Bourbon"})
        assert remaining == []

    def test_uncorrected_flags_remain(self):
        flags = ["variety_maybe_region:Gayo", "processing_unknown:Roasted"]
        remaining = _remaining_flags_after_correction(flags, {"origin_country": "Peru"})
        assert remaining == flags

    def test_non_llm_flags_always_remain(self):
        # volume_invalid ist nicht LLM-korrigierbar und darf nie entfernt werden
        flags = ["volume_invalid:non_positive:-5"]
        remaining = _remaining_flags_after_correction(flags, {"volume_kg": 100.0})
        assert remaining == flags

    def test_empty_corrections_keep_all_flags(self):
        flags = ["origin_invalid:not_a_country:Blend"]
        assert _remaining_flags_after_correction(flags, {}) == flags


# AENDERUNG [25.08.2026]: F-12 des Fix-Plans — defekte validation_flags.
class TestDefekteFlagsWerfenNichtMehr:
    """Eine einzige Zeile mit ungueltigem JSON legte zwei Endpoints lahm.

    Gemessen: INSERT mit validation_flags='kaputt-kein-json' liess
    POST /api/validate/autofix und GET /api/validate/flags/summary mit
    HTTP 500 abbrechen. Da app.js beim Seitenwechsel loadValidationSummary()
    aufruft, war der komplette Normalisierungs-Tab unbenutzbar.
    """

    @staticmethod
    def _lots_anlegen():
        from database import get_db

        with get_db() as conn:
            conn.execute("DELETE FROM roaster_lot_clean WHERE roaster_name LIKE 'F12%'")
            conn.execute(
                "INSERT INTO roaster_lot_clean (roaster_name, variety, validation_flags)"
                " VALUES ('F12-gut', 'Arabica', ?)",
                ('["variety_is_species:Arabica"]',),
            )
            conn.execute(
                "INSERT INTO roaster_lot_clean (roaster_name, validation_flags)"
                " VALUES ('F12-kaputt', 'kaputt-kein-json')",
            )
            conn.execute(
                "INSERT INTO roaster_lot_clean (roaster_name, validation_flags)"
                " VALUES ('F12-dict', '{\"kein\": \"array\"}')",
            )

    def test_flags_summary_liefert_ergebnis_statt_500(self):
        from routes_validation import flags_summary

        self._lots_anlegen()
        ergebnis = flags_summary()
        assert ergebnis["invalid_flag_rows"] >= 2
        assert "variety_is_species" in ergebnis["flag_counts"]

    def test_autofix_bereinigt_die_gueltige_zeile(self):
        from database import get_db
        from routes_validation import run_auto_fix

        self._lots_anlegen()
        ergebnis = run_auto_fix()
        assert ergebnis["fixed_lots"] >= 1
        assert ergebnis["skipped_invalid"] >= 2

        with get_db() as conn:
            variety = conn.execute(
                "SELECT variety FROM roaster_lot_clean WHERE roaster_name = 'F12-gut'"
            ).fetchone()[0]
            defekt = conn.execute(
                "SELECT validation_flags FROM roaster_lot_clean"
                " WHERE roaster_name = 'F12-kaputt'"
            ).fetchone()[0]
        assert variety is None, "gueltige Zeile wurde nicht korrigiert"
        assert defekt is None, "defekter Wert wird weiter mitgeschleppt"

    def test_load_flags_verhaelt_sich_robust(self):
        from validation_helpers import _load_flags

        assert _load_flags('["a", "b"]') == ["a", "b"]
        assert _load_flags("kaputt") == []
        assert _load_flags('{"kein": "array"}') == []
        assert _load_flags(None) == []
        assert _load_flags("") == []
        # Nicht-Strings in der Liste werden gefiltert (sonst scheitert split)
        assert _load_flags('["ok", 42, null]') == ["ok"]


# AENDERUNG [25.08.2026]: F-16 des Fix-Plans — Typpruefung der LLM-Korrekturen.
class TestKorrekturwerteWerdenGeprueft:
    """Die Feldnamen wurden gegen eine Whitelist geprueft, die WERTE nicht.

    volume_kg/altitude_masl/price_fob sind REAL-Spalten; SQLite nimmt dort
    dynamisch typisiert klaglos einen String entgegen. Eine Antwort wie
    {"volume_kg": "ca. 1.200 kg"} landete damit als Text in der Zahlenspalte —
    Folge: String-Multiplikation in routes_normalize, NaN im Explorer,
    Mischtypen im CSV-Export.
    """

    def test_text_in_zahlenspalte_wird_zur_zahl_oder_verworfen(self):
        from validation_helpers import _pruefe_korrekturwerte

        assert _pruefe_korrekturwerte({"volume_kg": "ca. 1.200 kg"}) == {"volume_kg": 1200.0}
        assert _pruefe_korrekturwerte({"price_fob": "6,50"}) == {"price_fob": 6.5}
        assert _pruefe_korrekturwerte({"altitude_masl": "1800 m"}) == {"altitude_masl": 1800.0}

    def test_unparsbare_zahl_wird_verworfen(self):
        from validation_helpers import _pruefe_korrekturwerte

        assert _pruefe_korrekturwerte({"volume_kg": "keine Angabe"}) == {}
        assert _pruefe_korrekturwerte({"price_fob": "siehe Bericht"}) == {}

    def test_ergebnis_ist_nie_ein_string_in_zahlenspalten(self):
        from validation_helpers import _pruefe_korrekturwerte

        for eingabe in ("ca. 1.200 kg", "1200", 1200, "abc", None):
            ergebnis = _pruefe_korrekturwerte({"volume_kg": eingabe})
            wert = ergebnis.get("volume_kg", None)
            assert wert is None or isinstance(wert, float), (
                f"{eingabe!r} ergab {wert!r} ({type(wert).__name__})"
            )

    def test_textfelder_werden_auf_typ_und_laenge_geprueft(self):
        from validation_helpers import _pruefe_korrekturwerte

        assert _pruefe_korrekturwerte({"variety": "Bourbon"}) == {"variety": "Bourbon"}
        assert _pruefe_korrekturwerte({"variety": 42}) == {}
        assert _pruefe_korrekturwerte({"variety": "X" * 300}) == {}

    def test_none_bleibt_erlaubt(self):
        """None ist die gueltige Anweisung 'Feld leeren'."""
        from validation_helpers import _pruefe_korrekturwerte

        assert _pruefe_korrekturwerte({"variety": None}) == {"variety": None}

    def test_unplausible_werte_kommen_nicht_durch(self):
        """Das Modell darf die Plausibilisierung nicht umgehen."""
        from validation_helpers import _pruefe_korrekturwerte

        assert _pruefe_korrekturwerte({"volume_kg": -5}) == {}
        assert _pruefe_korrekturwerte({"price_fob": -1}) == {}
