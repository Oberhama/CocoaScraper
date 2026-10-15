"""
Author: rahn
Datum: 09.10.2026
Version: 1.0
Beschreibung: Pydantic-Schema und Umwandlung fuer Cocoa-Lieferketten-Lots.
"""
# AENDERUNG [09.10.2026]: CocoaLot haelt die Kakao-Extraktion getrennt von den
# bestehenden Kaffee- und Importer-Schemas.

import json
import math
from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from cocoa_lot_fields import COCOA_LOT_CONTENT_FIELDS
from helpers import _extract_year_from_url, normalize_country
from llm_validation import TolerantesLotModell
from waehrung import normalisiere_waehrung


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
SourceInformationType = Literal[
    "company report", "company website", "other report", "other website"
]


class CocoaLot(TolerantesLotModell):
    """Ein direkter Kakao-Lieferketteneintrag aus Bericht oder Website."""

    company: str | None = Field(None, description="Swiss chocolate producer or brand owner")
    product_type: ProductType | None = Field(
        None, description="Cocoa product supplied, using one of the defined categories"
    )
    product_source_type: ProductSourceType | None = Field(
        None, description="Direct supplier type: farmer, cooperative, trader, processor, or other"
    )
    # AENDERUNG [15.10.2026]: Keine aggregierte Beschaffungsangabe als Einzelkauf ausgeben.
    individual_transaction_reported: bool | None = Field(
        None,
        description=(
            "Whether the source explicitly identifies this record as an individual "
            "purchase, contract, shipment, or delivery"
        ),
    )
    product_price_fob: float | None = Field(
        None, ge=0, allow_inf_nan=False,
        description="FOB price for the cocoa product, as reported"
    )
    product_price_currency: str | None = Field(
        None, description="Currency printed for product_price_fob"
    )
    product_volume_kg: float | None = Field(
        None, ge=0, allow_inf_nan=False,
        description="Volume in kg of the product supplied by this source"
    )
    cocoa_variety: str | None = Field(
        None, description="Cocoa variety or cultivar, if specified"
    )
    product_source_country: str | None = Field(
        None, description="Country where the direct product supplier is located"
    )
    product_source_region: str | None = Field(
        None, description="Region where the direct product supplier is located"
    )
    quantity: float | None = Field(
        None, ge=0, allow_inf_nan=False,
        description="Annual quantity in kg, only when the source reports it"
    )
    bean_source_world_region: BeanSourceWorldRegion | None = Field(
        None, description="World region where the cocoa beans originate"
    )
    bean_source_country: str | None = Field(
        None, description="Country where the cocoa beans originate"
    )
    # AENDERUNG [15.10.2026]: Mehrlaenderangaben als Gruppe statt Einzellots speichern.
    bean_source_countries: list[str] | None = Field(
        None,
        min_length=1,
        description="Countries in one explicitly reported multi-country sourcing group",
    )
    bean_source_region: str | None = Field(
        None, description="Region where the cocoa beans originate"
    )
    bean_source_village: str | None = Field(
        None, description="Village where the cocoa beans originate"
    )
    bean_source_farm: str | None = Field(
        None, description="Farm where the cocoa beans originate"
    )
    bean_sort: str | None = Field(
        None, description="Bean sort, grade, or designation as reported"
    )
    reported_share_pct: float | None = Field(
        None,
        ge=0,
        le=100,
        allow_inf_nan=False,
        description="Reported cocoa sourcing share in percent, attached to the whole stated scope",
    )
    reported_product_scope: str | None = Field(
        None,
        description="Products covered by a reported sourcing share, using the source's wording",
    )
    label_Fairtrade: bool | None = None
    label_Rainforest_Alliance_UTZ: bool | None = None
    label_EU_Organic: bool | None = None
    label_Swiss_Bio: bool | None = None
    label_Organic: bool | None = Field(
        None, description="Generic organic certification when no specific scheme is named"
    )
    label_Demeter: bool | None = None
    label_Natureland: bool | None = None
    label_ISO_34101: bool | None = None
    label_Fair_for_Life: bool | None = None
    label_FSC: bool | None = None
    label_company_specific: str | None = Field(
        None, description="Other company-specific label or certification"
    )
    source_of_information_type: SourceInformationType | None = None
    source_of_information: str | None = Field(
        None, description="URL or document identifying the information source"
    )

    # Matching and report metadata retained from the coffee extraction workflow.
    project_name: str | None = None
    lot_number: str | None = None
    exporter_name: str | None = None
    certification_id: str | None = None
    report_year: int | None = None

    @model_validator(mode="after")
    def validate_source_country_fields(self):
        # AENDERUNG [15.10.2026]: Leere Lots und globale Kennzahlen ohne Quelle
        # duerfen nicht als Beschaffungsdatensaetze in die Pipeline gelangen.
        if self.bean_source_country and self.bean_source_countries:
            raise ValueError(
                "Use bean_source_country for one country or bean_source_countries for a group"
            )
        content_fields = (
            field for field in COCOA_LOT_CONTENT_FIELDS
            if field != "individual_transaction_reported"
        )
        if not any(getattr(self, field) is not None for field in content_fields):
            raise ValueError("CocoaLot requires at least one reported sourcing fact")
        source_type_is_specific = self.product_source_type not in (None, "other")
        has_source_location = any((
            self.product_source_country,
            self.product_source_region,
            self.bean_source_world_region,
            self.bean_source_country,
            self.bean_source_countries,
            self.bean_source_region,
            self.bean_source_village,
            self.bean_source_farm,
        ))
        if not (source_type_is_specific or has_source_location or self.exporter_name or self.lot_number):
            raise ValueError(
                "CocoaLot requires a reported supplier type, origin, exporter, or lot"
            )
        return self


class CocoaLotList(TolerantesLotModell):
    """Kakao-Lots und optionale Seiten-Metadaten einer Crawl-Seite."""

    lots: list[CocoaLot] = Field(default_factory=list)
    page_type: str = "unknown"
    has_lot_data: bool = False
    report_year: int | None = None


def cocoa_lot_model_to_dict(
    lot: CocoaLot,
    url: str,
    company: str,
    page_year: int | None = None,
) -> dict:
    """Wandelt ein validiertes CocoaLot in ein speicherbares Datensatz-Dict um."""
    data = lot.model_dump(exclude_none=True)
    data["company"] = (lot.company or company).strip()
    data["roaster_name"] = company
    data["source_url"] = url
    data["source_type"] = "llm"
    data["source_of_information"] = lot.source_of_information or url

    if lot.product_source_country:
        data["product_source_country"] = normalize_country(
            lot.product_source_country
        )
    if lot.bean_source_country:
        data["bean_source_country"] = normalize_country(lot.bean_source_country)
    if lot.bean_source_countries:
        countries = list(dict.fromkeys(
            normalize_country(country.strip())
            for country in lot.bean_source_countries
            if country.strip()
        ))
        if countries:
            data["bean_source_countries"] = json.dumps(
                countries, ensure_ascii=False
            )
        else:
            data.pop("bean_source_countries", None)
    if lot.product_price_currency:
        data["product_price_currency"] = normalisiere_waehrung(
            lot.product_price_currency
        ) or lot.product_price_currency.strip().upper()

    if not lot.source_of_information_type:
        data["source_of_information_type"] = (
            "company report"
            if url.split("?", 1)[0].lower().endswith(".pdf")
            else "company website"
        )

    year = lot.report_year or page_year or _extract_year_from_url(url)
    if year and 1900 <= year <= date.today().year + 1:
        data["report_year"] = year
    else:
        data.pop("report_year", None)

    for name in ("product_price_fob", "product_volume_kg", "quantity"):
        value = data.get(name)
        if value is not None and (not math.isfinite(value) or value < 0):
            data.pop(name)

    return data
