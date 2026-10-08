"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests for fingerprint matching logic.
"""
from fingerprint_matching import (
    _score_name,
    _score_region,
    _score_ico,
    _score_exporter,
    _score_project,
    _score_lot_number,
    FingerprintConfig,
    _compute_match,
)


class TestScoreName:
    """Tests for _score_name fuzzy matching."""

    def test_exact_match(self):
        assert _score_name("Yirgacheffe", "Yirgacheffe") == 1.0

    def test_case_insensitive(self):
        assert _score_name("YIRGACHEFFE", "yirgacheffe") == 1.0

    def test_partial_match(self):
        score = _score_name("Yirgacheffe Natural", "Yirgacheffe Washed")
        assert 0 < score < 1.0

    def test_empty_strings(self):
        assert _score_name("", "Yirgacheffe") == 0.0
        assert _score_name("Yirgacheffe", "") == 0.0
        assert _score_name(None, "Yirgacheffe") == 0.0


class TestScoreRegion:
    """Tests for _score_region token set matching."""

    def test_exact_match(self):
        assert _score_region("Huila", "Huila") == 1.0

    def test_partial_region_match(self):
        score = _score_region("Huila San Agustin", "Huila")
        assert score > 0.5

    def test_empty_strings(self):
        assert _score_region("", "Huila") == 0.0


class TestScoreIco:
    """Tests for _score_ico exact matching."""

    def test_exact_match(self):
        assert _score_ico("07/2024/001", "07/2024/001") == 1.0

    def test_case_insensitive(self):
        assert _score_ico("07/2024/001", "07/2024/001") == 1.0

    def test_different_ico(self):
        assert _score_ico("07/2024/001", "07/2024/002") == 0.0

    def test_empty_strings(self):
        assert _score_ico("", "07/2024/001") == 0.0
        assert _score_ico(None, "07/2024/001") == 0.0


class TestScoreExporter:
    """Tests for _score_exporter matching."""

    def test_exact_match(self):
        assert _score_exporter("NKG", "NKG") == 1.0

    def test_substring_match(self):
        score = _score_exporter("NKG", "NKG Stockler Import GmbH")
        assert score == 0.85

    def test_fuzzy_match(self):
        score = _score_exporter("NKG", "NKG Coffee")
        assert score >= 0.6

    def test_no_match(self):
        assert _score_exporter("NKG", "Royal Coffee") < 0.6

    def test_empty_strings(self):
        assert _score_exporter("", "NKG") == 0.0


class TestScoreProject:
    """Tests for _score_project token matching."""

    def test_exact_match(self):
        assert _score_project("Project X", "Project X") == 1.0

    def test_partial_match(self):
        score = _score_project("Project X Natural", "Project X Washed")
        assert score > 0.5


class TestScoreLotNumber:
    """Tests for _score_lot_number matching."""

    def test_exact_match(self):
        assert _score_lot_number("LOT-001", "LOT-001") == 1.0

    def test_substring_match(self):
        score = _score_lot_number("001", "LOT-001")
        assert score == 0.7

    def test_no_match(self):
        assert _score_lot_number("001", "002") == 0.0

    def test_empty_strings(self):
        assert _score_lot_number("", "001") == 0.0


class TestComputeMatch:
    """Tests for _compute_match full matching logic."""

    def test_perfect_match_high_confidence(self):
        roaster = {
            "id": 1,
            "coffee_name": "Yirgacheffe",
            "region": "Yirgacheffe",
            "ico_number": "07/2024/001",
        }
        importer = {
            "id": 2,
            "coffee_name": "Yirgacheffe",
            "region": "Yirgacheffe",
            "ico_number": "07/2024/001",
        }
        config = FingerprintConfig()
        result = _compute_match(roaster, importer, config)

        assert result is not None
        assert result["match_score"] >= 85
        assert result["confidence_level"] == "high"
        assert result["ico_score"] == 100.0

    def test_no_match_below_threshold(self):
        roaster = {"id": 1, "coffee_name": "Ethiopia Natural", "region": "Yirgacheffe"}
        importer = {"id": 2, "coffee_name": "Colombia Washed", "region": "Huila"}
        config = FingerprintConfig(threshold=70)

        result = _compute_match(roaster, importer, config)
        assert result is None

    def test_weight_redistribution_no_ico(self):
        roaster = {"id": 1, "coffee_name": "Test Coffee", "region": "Yirgacheffe"}
        importer = {"id": 2, "coffee_name": "Test Coffee", "region": "Yirgacheffe"}
        config = FingerprintConfig()

        result = _compute_match(roaster, importer, config)
        assert result is not None
        assert result["match_score"] >= 70  # Good match without ICO

    def test_ico_boost_floor(self):
        roaster = {
            "id": 1,
            "coffee_name": "A",
            "region": "X",
            "ico_number": "07/2024/001",
        }
        importer = {
            "id": 2,
            "coffee_name": "B",
            "region": "Y",
            "ico_number": "07/2024/001",
        }
        config = FingerprintConfig()

        result = _compute_match(roaster, importer, config)
        assert result is not None
        assert result["match_score"] >= 95  # ICO boost floor

    def test_missing_data_returns_none(self):
        roaster = {"id": 1}
        importer = {"id": 2}
        config = FingerprintConfig(threshold=10)

        result = _compute_match(roaster, importer, config)
        assert result is None  # No active signals


# AENDERUNG [25.08.2026]: F-10 des Fix-Plans — lot_number als echtes Signal.
class TestLotNumberSignal:
    """roaster_lot_clean besass keine Spalte lot_number.

    Die 7-Signal-Engine verglich sie trotzdem. Da ein Signal schon als "aktiv"
    gilt, wenn EINE Seite Daten hat, ging das Gewicht (0.05) mit dem Score 0.0
    in den Nenner ein, sobald das Importer-Lot eine lot_number trug. Gemessen
    an einem sonst identischen Paar: 100.0 -> 88.89. Das Signal konnte per
    Konstruktion nie positiv beitragen.
    """

    @staticmethod
    def _paar(mit_roaster_lot: bool, mit_importer_lot: bool):
        roaster = {
            "id": 1, "coffee_name": "Huila Especial",
            "resolved_importer": "NKG", "origin_country": "Colombia",
        }
        importer = {
            "id": 1, "coffee_name": "Huila Especial",
            "importer_name": "NKG", "origin": "Colombia",
        }
        if mit_roaster_lot:
            roaster["lot_number"] = "L-42"
        if mit_importer_lot:
            importer["lot_number"] = "L-42"
        return roaster, importer

    def test_perfektes_paar_erreicht_100(self):
        from fingerprint_matching import FingerprintConfig, _compute_match

        roaster, importer = self._paar(True, True)
        match = _compute_match(roaster, importer, FingerprintConfig())
        assert match is not None
        assert match["match_score"] == 100.0, (
            f"Perfekt-Match ergibt {match['match_score']} statt 100.0"
        )
        assert match["confidence_level"] == "high"

    def test_gleiche_lotnummer_traegt_positiv_bei(self):
        """Vorher konnte das Signal den Score nur senken, nie heben."""
        from fingerprint_matching import FingerprintConfig, _compute_match

        # AENDERUNG [19.09.2026]: BH-24 — seit nur beidseitige Signale zaehlen,
        # drueckt eine EINSEITIGE Lotnummer den Score nicht mehr (beide 100).
        # Das Anliegen bleibt: das Signal traegt bei — eine gleiche Nummer
        # wertet hoeher als eine verschiedene.
        cfg = FingerprintConfig()
        mit = _compute_match(*self._paar(True, True), cfg)
        roaster, importer = self._paar(True, True)
        importer["lot_number"] = "L-99"
        verschieden = _compute_match(roaster, importer, cfg)
        assert mit["match_score"] > verschieden["match_score"]
        assert mit["lot_number_score"] == 100.0

    def test_lot_number_landet_im_signal_dict(self):
        import json

        from fingerprint_matching import FingerprintConfig, _compute_match

        match = _compute_match(*self._paar(True, True), FingerprintConfig())
        signale = json.loads(match["match_signals"])
        assert signale["lot_number"] == 100.0

    def test_schema_hat_die_spalte(self):
        """Ohne die Spalte war der Vergleich strukturell aussichtslos."""
        from database import get_db

        with get_db() as conn:
            for tabelle in ("roaster_lot_raw", "roaster_lot_clean"):
                cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tabelle})")}
                assert "lot_number" in cols, f"{tabelle} ohne lot_number"

    def test_coffee_lot_schema_kennt_lot_number(self):
        """Ohne Feld im Schema wuerde das LLM den Wert nie liefern."""
        from llm_validation import CoffeeLot, lot_model_to_dict

        lot = CoffeeLot(coffee_name="X", lot_number="L-2024-118")
        d = lot_model_to_dict(lot, "https://example.com/x", "Testroester")
        assert d["lot_number"] == "L-2024-118"
