"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Feldpruefungen fuer LLM-extrahierte Lots — Erkennung von Sorte,
              Aufbereitung, Siebgroesse und Region sowie die
              Cross-Validierung, die vertauschte Felder zurechtrueckt.
              Aus llm_validation.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# llm_validation.py lag bei 581 Zeilen und vereinte drei Dinge: die
# Pydantic-Schemas, die Nachschlagetabellen und die Feldpruefungen. Die
# Pruefungen sind der umfangreichste und am haeufigsten geaenderte Teil; sie
# arbeiten ausschliesslich auf Werten und kennen die Schemas nicht.

import logging
import re

from fingerprint_mapping import REGION_TO_COUNTRY, region_ist_eindeutig
from lookup_data import KNOWN_PROCESSING_METHODS, normalize_processing_key
from llm_lookups import (
    SORTEN_NUR_GANZWERT,
    ist_keine_ico_nummer,
    ICO_PATTERN,
    KNOWN_COFFEE_REGIONS,
    KNOWN_SCREEN_GRADES,
    KNOWN_VARIETIES,
    NUMERIC_VARIETY_CODES,
    _MAX_PROCESSING_LEN,
)

logger = logging.getLogger(__name__)


# ── Validation functions ─────────────────────────────────────────────────────


def _validate_ico_number(value: str | None) -> str | None:
    """Return the value only if it matches a real ICO/auction reference pattern."""
    if not value:
        return None
    value = value.strip()
    # AENDERUNG [19.09.2026]: BH-29 — Datum, Lotnummer, Siebgrad+Jahr ausschliessen
    if ICO_PATTERN.match(value) and not ist_keine_ico_nummer(value):
        # AENDERUNG [25.08.2026]: F-21 — einheitlich in Grossschreibung
        # speichern. _score_ico im Matching vergleicht ohnehin
        # case-insensitiv; ohne Normalisierung stuenden 'CM0017' und 'cm0017'
        # als zwei verschiedene Werte in der Datenbank.
        return value.upper()
    return None


def _infer_country_from_region(region: str | None) -> str | None:
    """Infer origin country from a known region name."""
    if not region:
        return None
    return REGION_TO_COUNTRY.get(region.strip().lower())


def _detect_variety(value: str | None) -> str | None:
    """Check if a string is actually a coffee variety name.

    Supports exact matches AND compound names like "Caturra + Colombia"
    or "Bourbon Elite" by checking if any word/part matches a known variety.
    """
    if not value:
        return None
    value = value.strip()
    # Exact match first
    if value.lower() in KNOWN_VARIETIES:
        return value
    # Compound check: split by common separators and check parts
    parts = re.split(r'[+&/,]\s*|\s+', value.lower())
    for part in parts:
        part = part.strip()
        # AENDERUNG [19.09.2026]: BH-37 — Laender- und Sammelbegriffe zaehlen
        # nur als ganzer Wert. "Colombia Washed" ist eine Aufbereitung mit
        # Herkunftsangabe, keine Sorte.
        if part and part in KNOWN_VARIETIES and part not in SORTEN_NUR_GANZWERT:
            return value  # Return the full original value (it's a variety compound)
    return None


def _detect_processing_method(value: str | None) -> str | None:
    """Check if a string is a coffee processing method.

    AENDERUNG [25.08.2026]: F-20 — Vergleich ueber die normalisierte Form,
    damit 'Wet-Hulled' auf 'wet hulled' trifft. Vorher verlangte die Pruefung
    exakte Uebereinstimmung; jede Bindestrich-Variante fiel durch.
    """
    if not value:
        return None
    value = value.strip()
    if normalize_processing_key(value) in KNOWN_PROCESSING_METHODS:
        return value
    return None


def _is_screen_grade(value: str | None) -> bool:
    """Check if a value is a coffee screen grade (AA, PB, etc.), NOT a variety."""
    if not value:
        return False
    return value.strip().lower() in KNOWN_SCREEN_GRADES


def _is_known_region(value: str | None) -> bool:
    """Check if a value is a known coffee-producing region (NOT a producer/person)."""
    if not value:
        return False
    return value.strip().lower() in KNOWN_COFFEE_REGIONS


def _cross_validate_lot_fields(
    variety: str | None,
    processing: str | None,
    producer: str | None,
    region: str | None,
    origin_country: str | None = None,
    volume_kg: float | None = None,
    volume_sacks: float | None = None,
) -> tuple[str | None, str | None, str | None, str | None, str | None, float | None, float | None]:
    """Cross-validate and redirect misplaced field values.

    Fixes these common LLM extraction errors:
    1. Varieties in processing_method → redirect to variety
    2. Processing methods in variety → redirect to processing_method
    3. Screen grades (AA, PB) in variety → discard (not a variety)
    4. Regions in producer → redirect to region_cooperative
    5. Garbage in processing_method → discard
    6. Numeric variety codes (74110 etc.) in volume_kg → redirect to variety
    7. Missing/wrong origin_country → infer/correct from region
    8. Processing method casing → normalize to Title Case

    Returns: (variety, processing, producer, region, origin_country, volume_kg, volume_sacks)
    """
    # ── 1. Processing method in variety field → redirect to processing ──
    if variety:
        detected_pm = _detect_processing_method(variety)
        if detected_pm:
            if not processing:
                processing = detected_pm
            variety = None

    # ── 2. Variety in processing_method field → redirect to variety ──
    if processing:
        detected_var = _detect_variety(processing)
        if detected_var:
            if not variety:
                variety = detected_var
            processing = None

    # ── 3. Screen grades in variety → discard ──
    if variety and _is_screen_grade(variety):
        variety = None

    # ── 4. Region in producer field → redirect to region_cooperative ──
    if producer and _is_known_region(producer):
        if not region:
            region = producer
        producer = None

    # ── 5. Validate processing_method ──
    # AENDERUNG [25.08.2026]: F-20 des Fix-Plans — unbekannte Werte behalten.
    # Root Cause: Jeder nicht gelistete Wert wurde auf None gesetzt — ohne
    # Flag, ohne Log, ohne Zaehler. Damit gingen reale Methoden verloren
    # ('Wet-Hulled' scheiterte am Bindestrich, ebenso 'Double Fermentation',
    # 'Thermal Shock', 'Anaerobic Honey'). Die Bewertung uebernimmt jetzt das
    # bereits vorhandene Flag processing_unknown in lot_validator — genau der
    # Mechanismus, der dafuer gebaut wurde.
    # Verworfen wird nur noch offensichtlicher Muell: zu lang (Navigationstext)
    # oder rein numerisch.
    if processing:
        kandidat = processing.strip()
        if len(kandidat) > _MAX_PROCESSING_LEN or kandidat.isdigit():
            logger.info(
                "[CROSS-VAL] processing_method verworfen (kein Verfahren): %r",
                kandidat[:80],
            )
            processing = None

    # ── 6. Numeric variety codes in volume_kg → redirect to variety ──
    if volume_kg is not None and int(volume_kg) in NUMERIC_VARIETY_CODES:
        code_str = str(int(volume_kg))
        if not variety:
            variety = code_str
        logger.info(f"[CROSS-VAL] Redirected volume_kg={volume_kg} to variety={code_str} (JARC code)")
        volume_kg = None
        volume_sacks = None

    # ── 7. Origin country: infer from region or correct misassignment ──
    if region:
        inferred_country = _infer_country_from_region(region)
        # AENDERUNG [25.08.2026]: F-19 des Fix-Plans — die Quelle gewinnt.
        # Root Cause: Bei Widerspruch zwischen dem vom LLM aus dem Dokument
        # gelesenen Land und der Nachschlagetabelle wurde das Land
        # ueberschrieben — mit einer Log-Warnung, aber ohne validation_flag,
        # also ohne Spur in der Oberflaeche. Regionsnamen sind ueber Laender
        # hinweg mehrdeutig (La Paz: Honduras/Bolivien/El Salvador), ein
        # bolivianisches Lot wurde damit als Honduras gespeichert.
        # Neu: die Quelle behaelt recht; den Widerspruch bewertet
        # lot_validator.validate_lot ueber das Flag country_region_mismatch,
        # das dann im LLM-Korrektur-Pass landet.
        if inferred_country:
            if not origin_country:
                # Ableiten nur aus eindeutigen Regionen — sonst lieber leer
                # lassen als raten.
                if region_ist_eindeutig(region):
                    origin_country = inferred_country
                    logger.info(
                        f"[CROSS-VAL] Inferred country={inferred_country} from region={region}"
                    )
                else:
                    logger.info(
                        f"[CROSS-VAL] Region {region!r} ist mehrdeutig — "
                        f"kein Land abgeleitet"
                    )
            elif origin_country != inferred_country:
                logger.warning(
                    f"[CROSS-VAL] Country mismatch: {origin_country} vs region {region} "
                    f"→ Quelle behaelt Vorrang (Flag country_region_mismatch)"
                )

    # ── 8. Normalize processing_method casing ──
    if processing:
        processing = processing.title()

    return variety, processing, producer, region, origin_country, volume_kg, volume_sacks

