"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests for LLM validation functions.
"""
from llm_validation import detect_ico_numbers
# AENDERUNG [25.08.2026]: F-56 — die Feldpruefungen liegen jetzt in
# llm_field_checks.py.
from llm_field_checks import (
    _validate_ico_number,
    _detect_variety,
    _detect_processing_method,
    _is_screen_grade,
    _cross_validate_lot_fields,
)


class TestDetectIcoNumbers:
    """Tests for detect_ico_numbers pattern matching."""

    def test_single_ico_in_text(self):
        text = "Lieferung 07/2024/00142 aus Yirgacheffe"
        result = detect_ico_numbers(text)
        assert "07/2024/00142" in result

    def test_multiple_ico_numbers(self):
        text = "Lots 07/2024/001 und 08/2024/00087"
        result = detect_ico_numbers(text)
        assert len(result) == 2
        assert "07/2024/001" in result
        assert "08/2024/00087" in result

    # AENDERUNG [25.08.2026]: F-21 des Fix-Plans — Semantik bewusst geaendert.
    # Die Freitextsuche kannte nur \d{2}/... und schloss dreistellige
    # Laendercodes aus, waehrend die Feldpruefung \d{1,3} akzeptierte. Derselbe
    # Wert galt je nach Weg als gueltig oder nicht. Beide leiten sich jetzt aus
    # ICO_FORMATS ab; dreistellige Codes sind real (ICO-Laendercodes gehen bis
    # drei Stellen) und werden konsistent akzeptiert.
    def test_dreistelliger_laendercode_wird_konsistent_erkannt(self):
        from llm_field_checks import _validate_ico_number

        text = "Number 123/2024/45678"
        assert "123/2024/45678" in detect_ico_numbers(text)
        assert _validate_ico_number("123/2024/45678") == "123/2024/45678"

    def test_freitextsuche_bleibt_konservativ(self):
        """Ein falscher Treffer schriebe eine erfundene Nummer in die DB."""
        assert detect_ico_numbers("Artikelnummer ABC1234 im Shop") == []
        assert detect_ico_numbers("Varietaet SL28, Screen 16") == []
        assert detect_ico_numbers("Kein Kaffee hier") == []

    def test_gross_kleinschreibung_egal(self):
        from llm_field_checks import _validate_ico_number

        assert _validate_ico_number("cm0017") == "CM0017"
        assert _validate_ico_number("co-123") == "CO-123"

    def test_compact_code_aus_dem_prompt_wird_akzeptiert(self):
        """Prompt und Schema nennen 16CM0017 als Beispiel — der Validator
        verwarf solche Werte vorher stillschweigend."""
        from llm_field_checks import _validate_ico_number

        assert _validate_ico_number("16CM0017") == "16CM0017"
        assert _validate_ico_number("CM0017") == "CM0017"

    def test_empty_string(self):
        assert detect_ico_numbers("") == []

    def test_none_input(self):
        assert detect_ico_numbers(None) == []


class TestValidateIcoNumber:
    """Tests for _validate_ico_number validation."""

    def test_valid_ico(self):
        assert _validate_ico_number("07/2024/00142") == "07/2024/00142"

    def test_valid_ico_with_whitespace(self):
        assert _validate_ico_number("  07/2024/00142  ") == "07/2024/00142"

    def test_invalid_ico(self):
        assert _validate_ico_number("invalid") is None

    def test_empty_string(self):
        assert _validate_ico_number("") is None

    def test_none_input(self):
        assert _validate_ico_number(None) is None


class TestDetectVariety:
    """Tests for _detect_variety variety detection."""

    def test_exact_variety(self):
        assert _detect_variety("Bourbon") == "Bourbon"

    def test_variety_lowercase(self):
        assert _detect_variety("bourbon") == "bourbon"

    def test_compound_variety(self):
        result = _detect_variety("Caturra + Colombia")
        assert result == "Caturra + Colombia"

    def test_not_a_variety(self):
        assert _detect_variety("UnknownVariety") is None

    def test_empty_string(self):
        assert _detect_variety("") is None

    def test_none_input(self):
        assert _detect_variety(None) is None


class TestDetectProcessingMethod:
    """Tests for _detect_processing_method detection."""

    def test_natural(self):
        assert _detect_processing_method("Natural") == "Natural"

    def test_washed(self):
        assert _detect_processing_method("Washed") == "Washed"

    def test_honey(self):
        assert _detect_processing_method("Honey") == "Honey"

    def test_case_insensitive(self):
        assert _detect_processing_method("washed") == "washed"

    def test_not_a_method(self):
        assert _detect_processing_method("Roasted") is None

    def test_empty_string(self):
        assert _detect_processing_method("") is None


class TestIsScreenGrade:
    """Tests for _is_screen_grade screen grade detection."""

    def test_aa_grade(self):
        assert _is_screen_grade("AA") is True

    def test_pb_grade(self):
        assert _is_screen_grade("PB") is True

    def test_ab_grade(self):
        assert _is_screen_grade("AB") is True

    def test_not_a_grade(self):
        assert _is_screen_grade("Bourbon") is False

    def test_case_insensitive(self):
        assert _is_screen_grade("aa") is True

    def test_empty_string(self):
        assert _is_screen_grade("") is False


class TestCrossValidateLotFields:
    """Tests for _cross_validate_lot_fields field validation."""

    def test_variety_in_processing_redirected(self):
        variety, processing, _, _, _, _, _ = _cross_validate_lot_fields(
            variety="Washed",  #Processing method in variety field
            processing=None,
            producer=None,
            region=None,
        )
        assert processing == "Washed"
        assert variety is None

    def test_processing_in_variety_redirected(self):
        variety, processing, _, _, _, _, _ = _cross_validate_lot_fields(
            variety=None,
            processing="Bourbon",  #Variety in processing field
            producer=None,
            region=None,
        )
        assert variety == "Bourbon"
        assert processing is None

    def test_screen_grade_in_variety_discarded(self):
        variety, _, _, _, _, _, _ = _cross_validate_lot_fields(
            variety="AA",  #Screen grade, not a variety
            processing=None,
            producer=None,
            region=None,
        )
        assert variety is None

    def test_region_in_producer_redirected(self):
        _, _, producer, region, _, _, _ = _cross_validate_lot_fields(
            variety=None,
            processing=None,
            producer="Yirgacheffe",  #Region in producer field
            region=None,
        )
        assert region == "Yirgacheffe"
        assert producer is None

    # AENDERUNG [25.08.2026]: F-20 des Fix-Plans — Semantik bewusst geaendert.
    # Vorher wurde JEDER nicht gelistete Wert kommentarlos auf None gesetzt.
    # Damit gingen reale Verfahren verloren ('Wet-Hulled' scheiterte am
    # Bindestrich, ebenso 'Double Fermentation', 'Thermal Shock'). Jetzt bleibt
    # ein unbekannter Wert erhalten und wird ueber das Flag processing_unknown
    # bewertet; verworfen wird nur noch offensichtlicher Muell.
    def test_unbekanntes_verfahren_bleibt_erhalten_und_wird_geflaggt(self):
        from lot_validator import validate_lot

        _, processing, _, _, _, _, _ = _cross_validate_lot_fields(
            variety=None,
            processing="GarbageValue",
            producer=None,
            region=None,
        )
        assert processing == "Garbagevalue"  # Titel-Normalisierung, nicht geloescht

        _, flags = validate_lot(processing_method="GarbageValue")
        assert any(f.startswith("processing_unknown") for f in flags)

    def test_navigationstext_wird_weiterhin_verworfen(self):
        _, processing, _, _, _, _, _ = _cross_validate_lot_fields(
            variety=None,
            processing="Navigation Home Shop Kontakt Impressum Datenschutz AGB Warenkorb",
            producer=None,
            region=None,
        )
        assert processing is None

    def test_reale_verfahren_ueberleben_jetzt(self):
        """Diese Werte wurden vorher alle stillschweigend geloescht."""
        for wert in ("Wet-Hulled", "Double Fermentation", "Anaerobic Honey",
                     "Thermal Shock", "Yeast Fermented"):
            _, processing, _, _, _, _, _ = _cross_validate_lot_fields(
                variety=None, processing=wert, producer=None, region=None,
            )
            assert processing is not None, f"{wert} wurde verworfen"

    def test_country_inferred_from_region(self):
        _, _, _, _, country, _, _ = _cross_validate_lot_fields(
            variety=None,
            processing=None,
            producer=None,
            region="Yirgacheffe",
            origin_country=None,
        )
        assert country == "Ethiopia"

    def test_processing_casing_normalized(self):
        variety, processing, _, _, _, _, _ = _cross_validate_lot_fields(
            variety=None,
            processing="WASHED",
            producer=None,
            region=None,
        )
        assert processing == "Washed"


# AENDERUNG [25.08.2026]: F-15 des Fix-Plans — Preis-/Volumengrenzen als SSOT.
class TestPreisSchranken:
    """Drei Stellen definierten drei verschiedene Preisbereiche.

    Der strengste (llm_validation: 0.25-30.0) griff zuerst und LOESCHTE den
    Wert ersatzlos — ohne Flag, ohne Log, ohne Zaehler. Ein realer FOB-Preis
    von 34 USD/kg (Geisha-Auktionslose) verschwand spurlos. Die 50er-Schranke
    in lot_validator konnte dadurch fuer LLM-Lots nie ausloesen.
    """

    def test_hoher_preis_bleibt_erhalten(self):
        from llm_validation import CoffeeLot, lot_model_to_dict

        lot = CoffeeLot(coffee_name="Geisha Auktion", price_fob=34.0)
        d = lot_model_to_dict(lot, "https://example.com/x", "Testroester")
        assert d["price_fob"] == 34.0, "Preis wurde wieder verworfen"

    def test_sehr_hoher_preis_wird_geflaggt_nicht_geloescht(self):
        from lot_validator import validate_lot

        corrections, flags = validate_lot(price_fob=120.0)
        assert "price_fob" not in corrections
        assert any(f.startswith("price_suspicious:very_high") for f in flags)

    def test_sehr_niedriger_preis_wird_geflaggt(self):
        """Oft ein Einheitenfehler (US-Cents/lb statt USD/kg) — korrigierbar."""
        from lot_validator import validate_lot

        corrections, flags = validate_lot(price_fob=0.05)
        assert "price_fob" not in corrections
        assert any(f.startswith("price_suspicious:very_low") for f in flags)

    def test_unsinniger_preis_wird_verworfen(self):
        from llm_validation import CoffeeLot, lot_model_to_dict

        for wert in (0.0, -5.0):
            lot = CoffeeLot(coffee_name="X", price_fob=wert)
            d = lot_model_to_dict(lot, "https://example.com/x", "Testroester")
            assert "price_fob" not in d or d["price_fob"] is None

    def test_kakao_profil_hat_eigene_schranken(self):
        """Kakao-Mengen (Tonnen) und Prozente sind begrenzt; Unendliches wird verworfen."""
        import pytest
        from pydantic import ValidationError

        from llm_cocoa_models import CocoaProfile

        provenance = {"bean_source_countries": ["Ghana"]}
        assert CocoaProfile(
            **provenance, cocoa_volume_t=100_000
        ).cocoa_volume_t == 100_000
        for feld in ("cocoa_volume_t", "chocolate_volume_t", "label_Fairtrade_cocoa_pct"):
            with pytest.raises(ValidationError):
                CocoaProfile(**provenance, **{feld: -1})
            for wert in (float("inf"), float("nan")):
                profil = CocoaProfile(**provenance, **{feld: wert})
                assert getattr(profil, feld) is None

    def test_volumen_grenze_flaggt_statt_zu_loeschen(self):
        from lot_validator import VOLUME_MAX, validate_lot

        corrections, flags = validate_lot(volume_kg=VOLUME_MAX + 1)
        assert "volume_kg" not in corrections
        assert any(f.startswith("volume_suspicious") for f in flags)


# AENDERUNG [25.08.2026]: F-19 des Fix-Plans — Region ueberschreibt kein Land mehr.
class TestRegionUeberschreibtLandNicht:
    """REGION_TO_COUNTRY wurde als autoritativ behandelt.

    Regionsnamen sind ueber Laender hinweg mehrdeutig: 'La Paz' steht in der
    Tabelle fuer Honduras, existiert aber ebenso in Bolivien (grosses
    Anbaugebiet) und El Salvador; 'Amazonas' ist dort Peru, ist aber auch
    brasilianischer Bundesstaat. Ein bolivianisches Lot aus La Paz wurde als
    Honduras gespeichert — mit Log-Warnung, aber ohne validation_flag.
    """

    def test_quelle_behaelt_vorrang_bei_widerspruch(self):
        from llm_validation import CoffeeLot, lot_model_to_dict

        for land, region in (("Bolivia", "La Paz"), ("Brazil", "Amazonas")):
            lot = CoffeeLot(coffee_name="X", origin_country=land, region=region)
            d = lot_model_to_dict(lot, "https://example.com/x", "R")
            assert d["origin_country"] == land, (
                f"{land}/{region} wurde wieder ueberschrieben"
            )

    def test_widerspruch_wird_geflaggt(self):
        from lot_validator import validate_lot

        # AENDERUNG [19.09.2026]: BH-33 — "La Paz" ist mehrdeutig (Bolivien,
        # Honduras, El Salvador) und belegt keinen Widerspruch mehr; der
        # Nachweis laeuft jetzt ueber eine eindeutige Region.
        _, flags = validate_lot(origin_country="Ethiopia", region="Huehuetenango")
        assert any(f.startswith("country_region_mismatch") for f in flags)

    def test_stimmige_kombination_ohne_flag(self):
        from lot_validator import validate_lot

        _, flags = validate_lot(origin_country="Colombia", region="Huila")
        assert not any(f.startswith("country_region_mismatch") for f in flags)

    def test_ableitung_nur_aus_eindeutiger_region(self):
        from llm_validation import CoffeeLot, lot_model_to_dict

        eindeutig = CoffeeLot(coffee_name="X", region="Huila")
        assert lot_model_to_dict(eindeutig, "https://e.com/x", "R")["origin_country"] == "Colombia"

        mehrdeutig = CoffeeLot(coffee_name="X", region="La Paz")
        d = lot_model_to_dict(mehrdeutig, "https://e.com/x", "R")
        assert d.get("origin_country") is None, "aus mehrdeutiger Region abgeleitet"

    def test_flag_laeuft_in_den_korrektur_pass(self):
        from validation_helpers import _FLAG_TO_FIELD, _LLM_NEEDED

        assert "country_region_mismatch" in _LLM_NEEDED
        assert _FLAG_TO_FIELD["country_region_mismatch"] == "origin_country"


# AENDERUNG [25.08.2026]: F-23 des Fix-Plans — Hoehen-Plausibilisierung.
class TestHoehenPlausibilisierung:
    """Die alte Logik zerstoerte korrekte Werte auf zwei Wegen.

    Werteverlust: Ueberschritt ein Wert die Landesgrenze und passte auch die
    Fuss-Umrechnung nicht, wurde er auf NULL gesetzt — ein realer aethiopischer
    Lot aus 2600 m verschwand aus der Clean-Tabelle, und die LLM-Korrektur
    konnte ihn danach nicht mehr pruefen.
    Werteverfaelschung: Fuer Laender ohne Tabelleneintrag galt 200-2600; ein
    realer Wert von 2800 m ergab umgerechnet 853 m, lag im Bereich und wurde
    stillschweigend auf 853 geaendert.
    """

    def test_wert_ueber_landesgrenze_bleibt_erhalten(self):
        from lot_validator import validate_lot

        corr, flags = validate_lot(origin_country="Ethiopia", altitude_masl=2600)
        assert "altitude_masl" not in corr, "Wert wurde wieder geloescht"
        assert any(f.startswith("altitude_out_of_range") for f in flags)

    def test_unbekanntes_land_wird_nicht_umgerechnet(self):
        from lot_validator import validate_lot

        corr, _ = validate_lot(origin_country="Nepal", altitude_masl=2800)
        assert corr.get("altitude_masl") != 853.0, "stille Fuss-Umrechnung"
        assert "altitude_masl" not in corr

    def test_klare_fuss_angabe_wird_umgerechnet(self):
        from lot_validator import validate_lot

        corr, flags = validate_lot(origin_country="Colombia", altitude_masl=5900)
        assert corr["altitude_masl"] == 1798.0
        assert any(f.startswith("altitude_unit_corrected") for f in flags)

    def test_umrechnung_ueber_globaler_obergrenze_wird_nur_geflaggt(self):
        """9000 ft ergaeben 2743 m — oberhalb der projekteigenen Obergrenze
        von 2600 m. Dann wird geflaggt statt geraten; der Rohwert bleibt fuer
        den LLM-Korrektur-Pass erhalten."""
        from lot_validator import validate_lot

        corr, flags = validate_lot(origin_country="Colombia", altitude_masl=9000)
        assert "altitude_masl" not in corr
        assert any(f.startswith("altitude_out_of_range") for f in flags)

    def test_unauffaelliger_wert_bleibt_unberuehrt(self):
        from lot_validator import validate_lot

        corr, flags = validate_lot(origin_country="Colombia", altitude_masl=1800)
        assert corr == {}
        assert flags == []
