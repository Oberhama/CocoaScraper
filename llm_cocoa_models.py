"""
Author: rahn
Datum: 02.11.2026
Version: 2.0
Beschreibung: Pydantic-Schema und Umwandlung fuer das Cocoa-Herstellerprofil.
              Pro Hersteller/Domain entsteht am Ende genau ein Profil.
"""
# AENDERUNG [09.10.2026]: Eigenes Schema haelt die Kakao-Extraktion getrennt von den
# bestehenden Kaffee- und Importer-Schemas.
# AENDERUNG [02.11.2026]: Test 2 — Lot-Schema wird zu CocoaProfile. Die Quellen
# berichten Anteile, Laenderlisten und Labels, keine Lots. Mengen in Tonnen,
# je Label zwei Felder (<label>_cocoa_pct, <label>_company). Der Wrapper-
# Schluessel der Antwort heisst weiter "lots" (gemeinsam mit dem Kaffee-Pfad).

import json
import math
from datetime import date
from typing import Literal

from pydantic import Field, create_model, model_validator

from cocoa_profile_fields import (
    COCOA_LABELS,
    COCOA_LABEL_COMPANY_FIELDS,
    COCOA_LABEL_PCT_FIELDS,
    COCOA_LIST_FIELDS,
    COCOA_PROFILE_CONTENT_FIELDS,
    COCOA_TONNE_FIELDS,
)
from helpers import _extract_year_from_url, normalize_country
from llm_validation import TolerantesLotModell


ProductType = Literal[
    "cocoa pods",
    "fermented cocoa beans",
    "dried cocoa beans",
    "roasted cocoa beans",
    "cocoa nibs",
    "cocoa mass/paste/liquor",
    "cocoa cake",
    "cocoa powder",
    "cocoa butter",
    "chocolate",
    "other",
]
ProductSourceType = Literal["farmer", "cooperative", "trader", "processor", "other"]
BeanSourceWorldRegion = Literal["Latinamerica", "Africa", "Asia", "Oceania"]

# Listenfelder, deren Elemente Laendernamen sind.
_LAENDERLISTEN = ("product_source_countries", "bean_source_countries")


class _CocoaProfileKern(TolerantesLotModell):
    """Gemeinsame Felder und Pruefung; die Label-Felder kommen per create_model."""

    company: str | None = Field(None, description="Swiss chocolate producer or brand owner")
    product_types: list[ProductType] | None = Field(
        None, description="Cocoa products the company buys or processes"
    )
    product_source_types: list[ProductSourceType] | None = Field(
        None, description="Types of direct suppliers: farmer, cooperative, trader, processor, other"
    )
    product_source_countries: list[str] | None = Field(
        None, description="Countries where the direct suppliers are located"
    )
    cocoa_varieties: list[str] | None = Field(
        None, description="Cocoa varieties or cultivars, if specified"
    )
    bean_source_world_regions: list[BeanSourceWorldRegion] | None = Field(
        None, description="World regions where the cocoa beans originate"
    )
    bean_source_countries: list[str] | None = Field(
        None, description="All countries where the cocoa beans originate"
    )
    bean_source_regions: list[str] | None = Field(
        None, description="Regions within the origin countries, as reported"
    )
    cocoa_volume_t: float | None = Field(
        None, ge=0, allow_inf_nan=False,
        description="Annual cocoa purchase or processing volume in TONNES"
    )
    chocolate_volume_t: float | None = Field(
        None, ge=0, allow_inf_nan=False,
        description="Annual chocolate production volume in TONNES"
    )
    reported_product_scope: str | None = Field(
        None,
        description="Products or scope that the reported percentages refer to, in the source's wording",
    )
    label_company_specific: str | None = Field(
        None, description="Other company-specific label or program name"
    )
    label_company_specific_cocoa_pct: float | None = Field(
        None, ge=0, le=100, allow_inf_nan=False,
        description="Share of cocoa in percent covered by the company-specific label",
    )
    report_year: int | None = None

    @model_validator(mode="after")
    def validate_profile_content(self):
        # AENDERUNG [02.11.2026]: Eine Seite ohne Kakao-Beschaffungsfakt
        # liefert kein Profil.
        if not any(getattr(self, name) is not None for name in COCOA_PROFILE_CONTENT_FIELDS):
            raise ValueError("CocoaProfile requires at least one reported sourcing fact")
        return self


_LABEL_FELDER = {
    **{
        f"label_{label}_cocoa_pct": (
            float | None,
            Field(
                None, ge=0, le=100, allow_inf_nan=False,
                description=f"Share of cocoa in percent that is {label} certified",
            ),
        )
        for label in COCOA_LABELS
    },
    **{
        f"label_{label}_company": (
            bool | None,
            Field(
                None,
                description=f"True if the company itself is {label} certified",
            ),
        )
        for label in COCOA_LABELS
    },
}

CocoaProfile = create_model(
    "CocoaProfile", __base__=_CocoaProfileKern, **_LABEL_FELDER
)
CocoaProfile.__doc__ = "Teilprofil eines Herstellers aus einer Seite oder einem Dokument."


class CocoaProfileList(TolerantesLotModell):
    """Profile und Seiten-Metadaten einer Crawl-Seite (hoechstens ein Profil)."""

    lots: list[CocoaProfile] = Field(
        default_factory=list,
        description="At most one profile per page or document; empty if no cocoa sourcing facts",
    )
    page_type: str = "unknown"
    has_lot_data: bool = False
    report_year: int | None = None


def cocoa_profile_to_dict(
    profile: CocoaProfile,
    url: str,
    company: str,
    page_year: int | None = None,
) -> dict:
    """Wandelt ein validiertes CocoaProfile in ein speicherbares Dict um.

    Listen werden als JSON-Text abgelegt, Laender normalisiert und dedupliziert.
    """
    data = profile.model_dump(exclude_none=True)
    data["company"] = (profile.company or company).strip()
    data["roaster_name"] = company
    data["source_url"] = url
    data["source_type"] = "llm"

    for name in COCOA_LIST_FIELDS:
        werte = data.get(name)
        if not werte:
            data.pop(name, None)
            continue
        if name in _LAENDERLISTEN:
            werte = [normalize_country(w.strip()) for w in werte if w.strip()]
        werte = list(dict.fromkeys(werte))
        if werte:
            data[name] = json.dumps(werte, ensure_ascii=False)
        else:
            data.pop(name, None)

    data["source_of_information_type"] = json.dumps([
        "company report"
        if url.split("?", 1)[0].lower().endswith(".pdf")
        else "company website"
    ])
    data["source_of_information"] = json.dumps([url], ensure_ascii=False)

    year = profile.report_year or page_year or _extract_year_from_url(url)
    if year and 1900 <= year <= date.today().year + 1:
        data["report_year"] = year
    else:
        data.pop("report_year", None)

    zahlenfelder = (
        *COCOA_TONNE_FIELDS, *COCOA_LABEL_PCT_FIELDS,
    )
    for name in zahlenfelder:
        value = data.get(name)
        if value is not None and (not math.isfinite(value) or value < 0):
            data.pop(name)
    for name in COCOA_LABEL_COMPANY_FIELDS:
        if name in data:
            data[name] = int(bool(data[name]))

    return data
