"""
Author: rahn
Datum: 07.03.2026
Version: 1.0
Beschreibung: Pydantic-Schemas (CoffeeLot, CoffeeLotList) und Validierungslogik fuer
              LLM-extrahierte Kaffee-Lot-Daten. Enthaelt Lookup-Tabellen, Cross-Validierung,
              Anbaumethoden-Felder und ICO-Detection.
"""
# Neue Datei — Refactoring Phase 2
import logging
import math
import re
from typing import Optional, get_args
from pydantic import BaseModel, Field, model_validator
from helpers import normalize_country, _extract_year_from_url, _to_float
from text_utils import split_region_cooperative
from waehrung import normalisiere_waehrung
# AENDERUNG 10.06.2026: Mapping-Imports an den Dateianfang verschoben (ruff E402)
from llm_species import derive_species, VARIETY_TO_SPECIES  # noqa: F401
# AENDERUNG [25.08.2026]: F-15 — Preisgrenzen aus der SSOT in lot_validator
from lot_validator import PRICE_MAX, PRICE_MIN
# AENDERUNG [25.08.2026]: F-56 — Nachschlagetabellen und Feldpruefungen
# liegen jetzt in llm_lookups.py bzw. llm_field_checks.py.
from llm_lookups import (
    ICO_RE, KNOWN_CULTIVATION_SYSTEMS, KNOWN_ORGANIC_STATUS, ist_keine_ico_nummer,
)
from llm_field_checks import (
    _cross_validate_lot_fields,
    _detect_variety,
    _validate_ico_number,
)

logger = logging.getLogger(__name__)

# ── Pydantic Schemas for LLM extraction ──────────────────────────────────────

# AENDERUNG [19.09.2026]: BH-10 des Fix-Plans vom 19.09.2026 — tolerante
# Lot-Modelle.
# Root Cause: Die Lot-Modelle deklarieren strenge Typen. Lieferte das Modell
# "lot_number": 42, "volume_kg": "1,200", "report_year": "2023/24" oder
# "altitude_masl": "1400-1700", warf model_validate einen ValidationError,
# und das GANZE Lot ging verloren — ohne Zaehler, ohne Log. Die Bilderkennung
# (Hauptdatenweg) hat kein erzwungenes Schema; dort ist das der Normalfall.
# Jetzt wird jeder Wert vor der Validierung an den Feldtyp angeglichen; was
# sich nicht lesen laesst, wird None — ein fehlendes Feld statt eines
# fehlenden Lots. Die Plausibilitaet pruefen danach wie bisher
# lot_model_to_dict und lot_validator.
_JAHR_RE = re.compile(r"(?<!\d)(19[5-9]\d|20\d\d)(?!\d)")
_SPANNE_RE = re.compile(r"(\d[\d.,']*)\s*[-–]\s*(\d[\d.,']*)")
_LB_PRO_KG = 2.2046


def _als_text(wert) -> str | None:
    if isinstance(wert, str):
        return wert
    if isinstance(wert, bool) or not isinstance(wert, (int, float)):
        return None
    if isinstance(wert, float) and not math.isfinite(wert):
        return None
    return str(int(wert)) if float(wert).is_integer() else str(wert)


def _als_zahl(feldname: str, wert) -> float | None:
    if isinstance(wert, bool):
        return None
    if isinstance(wert, (int, float)):
        return float(wert) if math.isfinite(wert) else None
    if not isinstance(wert, str):
        return None
    art = "price" if feldname == "price_fob" else "volume"
    spanne = _SPANNE_RE.search(wert)
    if spanne:
        von, bis = _to_float(spanne.group(1), art), _to_float(spanne.group(2), art)
        zahl = (von + bis) / 2 if von is not None and bis is not None else None
    else:
        zahl = _to_float(wert, art)
    if zahl is not None and feldname == "price_fob" and "lb" in wert.lower():
        zahl = round(zahl * _LB_PRO_KG, 4)
    return zahl


def _als_jahr(wert) -> int | None:
    if isinstance(wert, bool):
        return None
    if isinstance(wert, (int, float)):
        return int(wert) if math.isfinite(wert) and float(wert).is_integer() else None
    if isinstance(wert, str):
        treffer = _JAHR_RE.search(wert)
        return int(treffer.group(1)) if treffer else None
    return None


def seitenjahr_aus_huelle(geparst) -> int | None:
    """Berichtsjahr aus der Antworthuelle {"report_year": ..., "lots": [...]}.

    AENDERUNG [19.09.2026]: BH-18 des Fix-Plans vom 19.09.2026. Direkt-,
    PDF-Text- und Bildpfad lasen nur die Lots; das Jahr der Huelle ging
    verloren, und ohne Jahr scheitert ein Lot am Aufnahmekriterium von clean.
    """
    if not isinstance(geparst, dict):
        return None
    return _als_jahr(geparst.get("report_year"))


class TolerantesLotModell(BaseModel):
    """Basis der Lot-Modelle: gleicht Werte vor der Validierung an den Typ an."""

    @model_validator(mode="before")
    @classmethod
    def _typen_angleichen(cls, daten):
        if not isinstance(daten, dict):
            return daten
        angepasst = dict(daten)
        # AENDERUNG [19.09.2026]: BH-21 — steht die Waehrung nur im Preistext
        # ("€8,50/kg"), wird sie vor dem Umwandeln in eine Zahl gesichert.
        preis = angepasst.get("price_fob")
        if ("price_currency" in cls.model_fields and not angepasst.get("price_currency")
                and isinstance(preis, str)):
            angepasst["price_currency"] = normalisiere_waehrung(preis)
        for name, feld in cls.model_fields.items():
            wert = angepasst.get(name)
            if wert is None:
                continue
            typen = [t for t in get_args(feld.annotation) if t is not type(None)]
            grundtyp = typen[0] if typen else feld.annotation
            if grundtyp is str:
                angepasst[name] = _als_text(wert)
            elif grundtyp is float:
                angepasst[name] = _als_zahl(name, wert)
            elif grundtyp is int:
                angepasst[name] = _als_jahr(wert)
        return angepasst


class CoffeeLot(TolerantesLotModell):
    """A single coffee lot from a transparency report."""
    coffee_name: Optional[str] = Field(
        None, description="Name of the coffee or lot"
    )
    origin_country: Optional[str] = Field(
        None, description="Origin country (e.g. Ethiopia, Colombia)"
    )
    # region + cooperative als separate Felder
    region: Optional[str] = Field(
        None, description="Geographic region, department, or area (e.g. 'Huila', 'Nyeri', 'Santa Barbara', 'Yirgacheffe')"
    )
    cooperative: Optional[str] = Field(
        None, description="Cooperative, washing station, or farmer group (e.g. 'Coocentral', 'COMSA', 'Othaya FCS')"
    )
    region_cooperative: Optional[str] = Field(
        None, description="DEPRECATED — combined region/cooperative for backward compat"
    )
    variety: Optional[str] = Field(
        None,
        description="Coffee variety/cultivar (e.g. Bourbon, Caturra, SL28, Geisha, Typica, Heirloom). "
                    "NOT the same as coffee name, processing method, or ICO number.",
    )
    processing_method: Optional[str] = Field(
        None,
        description="Coffee processing method (e.g. Washed, Natural, Honey, Anaerobic, Pulped Natural). "
                    "NOT a variety or coffee name.",
    )
    producer: Optional[str] = Field(
        None,
        description="Name of the producer, farmer, or farm owner (e.g. 'Marysabel Caballero', "
                    "'Finca El Injerto'). NOT a region, cooperative, or washing station.",
    )
    price_fob: Optional[float] = Field(
        None,
        description=f"FOB price per kg in the currency printed on the page (typically "
                    f"{PRICE_MIN:.2f}-{PRICE_MAX:.2f} USD). Convert from per-lb by multiplying "
                    "by 2.2046. Do NOT convert currencies — report the currency in price_currency.",
    )
    # AENDERUNG [19.09.2026]: BH-21 — Waehrung des Preises; umgerechnet wird
    # erst bei der Uebernahme nach clean (waehrung.in_usd).
    price_currency: Optional[str] = Field(
        None, description="Currency of price_fob as printed (USD, EUR, GBP, CHF, ...). "
                          "Leave empty if the page shows no currency.",
    )
    volume_kg: Optional[float] = Field(
        None, description="Volume in kilograms. Often listed as 'kg', 'kilos', or total weight in sourcing tables."
    )
    volume_sacks: Optional[float] = Field(
        None, description="Volume in sacks/bags (1 sack ~ 60-70 kg). Look for 'bags', 'sacks', 'Saecke', 'sacos'."
    )
    ico_number: Optional[str] = Field(
        None,
        description="ICO mark number ONLY. Format: XX/XXXX/XXXXX or alphanumeric like 16CM0017. "
                    "Do NOT put variety names (Bourbon, SL28), lot numbers, or volume data here.",
    )
    report_year: Optional[int] = Field(
        None, description="Year of the transparency report or sourcing data (e.g. 2023, 2024)"
    )
    # Fingerprint-Felder fuer Multi-Signal-Matching
    project_name: Optional[str] = Field(
        None, description="Project name, lot designation, or internal reference for this coffee"
    )
    # AENDERUNG [25.08.2026]: F-10 des Fix-Plans — lot_number als echtes Signal.
    lot_number: Optional[str] = Field(
        None,
        description="Lot number as printed in the report (e.g. 'Lot 42', 'L-2024-118'). "
                    "Look for columns 'Lot#', 'Lot No.', 'Losnummer', 'Lote'. "
                    "NOT the ICO mark and NOT the coffee name.",
    )
    exporter_name: Optional[str] = Field(
        None, description="Exporter or supplier company name (e.g. 'NKG Stockler', 'Volcafe')"
    )
    certification_id: Optional[str] = Field(
        None, description="Certification ID: Fairtrade FLO-ID or Rainforest Alliance cert number"
    )
    # Anbaumethoden-Felder
    cultivation_system: Optional[str] = Field(
        None, description="Farming/cultivation system (e.g. Agroforestry, Shade Grown, "
        "Monoculture, Conventional). NOT a processing method or variety.")
    organic_status: Optional[str] = Field(
        None, description="Organic classification (e.g. Organic, Conventional, Biodynamic, "
        "Regenerative, In Conversion). NOT a Fairtrade FLO-ID or RA cert number.")
    altitude_masl: Optional[float] = Field(
        None, description="Altitude in meters above sea level (numeric, e.g. 1800.0). "
        "For ranges use midpoint: 1400-1700m -> 1550. Convert feet / 3.281.")


class CoffeeLotList(TolerantesLotModell):
    """List of coffee lots extracted from a web page."""
    lots: list[CoffeeLot] = Field(default_factory=list)
    page_type: str = Field(
        "unknown",
        description="Type of page: transparency_report, sourcing_page, retail, blog, other",
    )
    has_lot_data: bool = Field(
        False, description="Does the page actually contain lot data?"
    )
    report_year: Optional[int] = Field(
        None, description="Year of the report if identifiable from the page (e.g. 2023, 2024)"
    )



def _normalize_altitude(value: float | None) -> float | None:
    """Validiert und normalisiert Anbauhoehenangaben (100-3500 masl)."""
    if value is None or value < 100 or value > 3500:
        return None
    return round(value, 0)


def detect_ico_numbers(text: str) -> list[str]:
    """Detect ICO numbers (format XX/XXXX/XXXXX) in text."""
    if not text:
        return []
    matches = ICO_RE.findall(text)
    valid = []
    for m in matches:
        cleaned = m.replace(" ", "")
        # AENDERUNG [19.09.2026]: BH-29 — keine Datumsangaben/Lotnummern
        if 7 <= len(cleaned) <= 14 and not ist_keine_ico_nummer(cleaned):
            valid.append(cleaned)
    return valid



# ── Lot model → dict conversion ──────────────────────────────────────────────

def lot_model_to_dict(
    lot: "CoffeeLot",
    url: str,
    roaster_name: str,
    page_year: int | None = None,
) -> dict:
    """Convert a validated CoffeeLot Pydantic model to a lot dict for saving.

    Applies ICO validation, field cross-validation, price/volume checks,
    and year extraction.  Used by both text and vision extraction pipelines.

    Year priority: per-lot > page_year arg > URL-based fallback.
    """
    lot_dict: dict = {
        "source_url": url,
        "roaster_name": roaster_name,
        "source_type": "llm",
    }
    if lot.coffee_name:
        lot_dict["coffee_name"] = lot.coffee_name.strip()
    if lot.origin_country:
        lot_dict["origin_country"] = normalize_country(lot.origin_country)

    # region + cooperative separat behandeln
    if lot.region:
        r_val = lot.region.strip()
        if len(r_val) <= 60:
            lot_dict["region"] = r_val
    if lot.cooperative:
        lot_dict["cooperative"] = lot.cooperative.strip()
    # Legacy-Feld: falls LLM noch region_cooperative liefert → splitten
    if lot.region_cooperative and "region" not in lot_dict:
        rc = lot.region_cooperative.strip()
        if len(rc) <= 60:
            r_split, c_split = split_region_cooperative(rc)
            if r_split:
                lot_dict["region"] = r_split
            if c_split and "cooperative" not in lot_dict:
                lot_dict["cooperative"] = c_split
    # Backward compat: region_cooperative immer befuellen
    r_out = lot_dict.get("region")
    c_out = lot_dict.get("cooperative")
    if r_out and c_out:
        lot_dict["region_cooperative"] = f"{r_out}, {c_out}"
    elif r_out:
        lot_dict["region_cooperative"] = r_out
    elif c_out:
        lot_dict["region_cooperative"] = c_out

    variety = lot.variety.strip() if lot.variety else None
    processing = lot.processing_method.strip() if lot.processing_method else None
    producer = (
        lot.producer.strip()
        if lot.producer and len(lot.producer.strip()) <= 100
        else None
    )
    region = lot_dict.get("region") or lot_dict.get("region_cooperative")

    # ICO: validate format + redirect garbage to variety
    raw_ico = lot.ico_number.strip() if lot.ico_number else None
    validated_ico = _validate_ico_number(raw_ico)
    if validated_ico:
        lot_dict["ico_number"] = validated_ico
    elif raw_ico:
        detected = _detect_variety(raw_ico)
        if detected and not variety:
            variety = detected
        logger.info(f"[ICO-DEBUG] REJECTED ico_number={raw_ico!r}")

    vol_kg = lot.volume_kg if lot.volume_kg is not None and lot.volume_kg > 0 else None
    vol_sacks = lot.volume_sacks if lot.volume_sacks is not None and lot.volume_sacks > 0 else None
    origin_country = lot_dict.get("origin_country")

    variety, processing, producer, region, origin_country, vol_kg, vol_sacks = (
        _cross_validate_lot_fields(
            variety, processing, producer, region,
            origin_country=origin_country,
            volume_kg=vol_kg, volume_sacks=vol_sacks,
        )
    )

    if variety:
        lot_dict["variety"] = variety
    if processing:
        lot_dict["processing_method"] = processing
    if producer:
        lot_dict["producer"] = producer
    if region:
        lot_dict["region"] = region
        # region_cooperative backward compat aktualisieren
        c_cur = lot_dict.get("cooperative")
        lot_dict["region_cooperative"] = f"{region}, {c_cur}" if c_cur else region
    if origin_country:
        lot_dict["origin_country"] = origin_country
    # AENDERUNG [25.08.2026]: F-15 des Fix-Plans — Preis nicht mehr verwerfen.
    # Root Cause: Die Bedingung 0.25 <= price <= 30.0 loeschte den Wert
    # ersatzlos — ohne Flag, ohne error_log-Eintrag, ohne Zaehler. Ein realer
    # FOB-Preis von 34 USD/kg (Geisha-Auktionslose) verschwand spurlos, der
    # Lot erschien im Explorer mit leerer Preisspalte. Die Bewertung uebernimmt
    # jetzt lot_validator.validate_lot ueber ein nachvollziehbares Flag.
    # Verworfen wird nur noch offensichtlicher Unsinn — und das sichtbar.
    if lot.price_fob is not None:
        preis = lot.price_fob
        if math.isfinite(preis) and preis > 0:
            lot_dict["price_fob"] = round(preis, 2)
            # AENDERUNG [19.09.2026]: BH-21 — Waehrung mitfuehren
            waehrung = normalisiere_waehrung(lot.price_currency)
            if waehrung:
                lot_dict["price_currency"] = waehrung
        else:
            logger.warning(
                "[Validierung] price_fob verworfen (nicht plausibel): %r", preis
            )
    if vol_kg is not None:
        lot_dict["volume_kg"] = vol_kg
    if vol_sacks is not None:
        lot_dict["volume_sacks"] = vol_sacks

    # Fingerprint-Felder durchreichen
    if lot.project_name:
        lot_dict["project_name"] = lot.project_name.strip()
    if lot.exporter_name:
        lot_dict["exporter_name"] = lot.exporter_name.strip()
    if lot.certification_id:
        lot_dict["certification_id"] = lot.certification_id.strip()
    # AENDERUNG [25.08.2026]: F-10 — lot_number durchreichen
    if getattr(lot, "lot_number", None):
        lot_dict["lot_number"] = str(lot.lot_number).strip()

    # AENDERUNG 05.05.2026: Nur Whitelist-Werte akzeptieren — Laengen-Fallback entfernt
    # um Fehlklassifizierungen (z.B. "Swiss Water Process", "Single origin coffee") auszuschliessen
    if lot.cultivation_system:
        cs = lot.cultivation_system.strip()
        if cs.lower() in KNOWN_CULTIVATION_SYSTEMS:
            lot_dict["cultivation_system"] = cs
    if lot.organic_status:
        os_val = lot.organic_status.strip()
        if os_val.lower() in KNOWN_ORGANIC_STATUS:
            lot_dict["organic_status"] = os_val
    alt = _normalize_altitude(lot.altitude_masl)
    if alt is not None:
        lot_dict["altitude_masl"] = alt

    # Year: per-lot > page_year arg > URL-based fallback
    # _extract_year_from_url statt lokalem Regex (SSOT)
    year = lot.report_year or page_year
    if not year:
        year = _extract_year_from_url(url)
    if year and 2010 <= year <= 2030:
        lot_dict["report_year"] = year

    return lot_dict
