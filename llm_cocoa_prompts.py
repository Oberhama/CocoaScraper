"""
Author: rahn
Datum: 02.11.2026
Version: 1.0
Beschreibung: Extraktions- und Vision-Prompts fuer das Cocoa-Herstellerprofil
              (ein Profil je Domain, Mengen in Tonnen, Label-Paare).
"""
# AENDERUNG [02.11.2026]: Test 2 — aus llm_config.py ausgelagert
# (500-Zeilen-Regel) und auf das Profilmodell umgeschrieben. llm_config
# exportiert die Namen weiter, bestehende Importe bleiben gueltig.

from cocoa_profile_fields import COCOA_LABELS
from constants import FREMDINHALT_HINWEIS

_LABELNAMEN = ", ".join(f"label_{label}_cocoa_pct/_company" for label in COCOA_LABELS)

_FELDREGELN = f"""FIELD MAPPING:
- company: the chocolate producer or brand owner.
- product_types: list; use only cocoa pods, fermented cocoa beans, dried cocoa
  beans, roasted cocoa beans, cocoa nibs, cocoa mass/paste/liquor, cocoa cake,
  cocoa powder, cocoa butter, chocolate, or other.
- product_source_types: list of direct supplier types (farmer, cooperative,
  trader, processor, other); product_source_countries: where those suppliers
  are located. Do not use "other" as a placeholder for an unknown supplier.
- cocoa_varieties: list of cocoa varieties or cultivars.
- bean_source_countries: list of ALL countries where the cocoa beans were
  grown. bean_source_world_regions: list from Latinamerica, Africa, Asia,
  Oceania. bean_source_regions: list of regions within those countries.
- cocoa_volume_t and chocolate_volume_t: annual volumes in TONNES. Convert
  kilograms (divide by 1000) and metric tons; do not guess a unit.
- Labels (cocoa share in percent 0-100, and whether the COMPANY is certified):
  {_LABELNAMEN}.
  *_cocoa_pct is the share of the company's cocoa that carries the label, as
  a number (80% -> 80, "all cocoa" -> 100). *_company is true only when the
  source says the company itself (site, processing) is certified; false only
  when explicitly stated absent; otherwise null. Keep the two apart: a
  certified company does not imply a cocoa percentage and vice versa.
  Use label_Organic for generic organic claims without a named scheme, and
  label_Unspecified for "x % with sustainability label" without a label name.
  Other named programs go to label_company_specific with their share in
  label_company_specific_cocoa_pct.
- reported_product_scope: what the percentages refer to, in the source's
  wording (for example "cocoa and cocoa butter").
- report_year is the year of the data or report, not the current year.
  Look in titles, headings, table labels, and URLs.
"""

EXTRACTION_INSTRUCTION = f"""Analyze this web page or report for cocoa sourcing data from a Swiss
consumer-chocolate producer. Return valid JSON matching the supplied schema.

WHERE THE DATA IS: the relevant facts sit on sustainability pages and in
sustainability or annual reports (keywords: Nachhaltigkeit, Verantwortung,
Kakao, Beschaffung, Lieferkette, Herkunft, Bericht, Report, sustainability,
sourcing, cocoa, traceability, durabilite, rapport, sostenibilita). Read such
pages and reports completely, including tables, figures, footnotes, and
infographic text. Look for NUMBERS about everything in the schema: cocoa and
chocolate volumes (tonnes, kg), percentages of cocoa per label or program,
the number of farmers or cooperatives, origin countries and regions, supplier
types, varieties, and the report year. Prefer exact figures over qualitative
statements; copy every number you find into the matching field.

Return AT MOST ONE profile in the lots array: one profile per page that
summarizes everything this page states about the producer's cocoa sourcing.
Producers mostly report percentages, label shares, origin-country lists and
volumes. Use only information explicitly present in the source; use null when
a value is unknown. Never invent or calculate values.

Return an empty lots array and has_lot_data=false when the page states no
cocoa sourcing facts (origin countries, supplier types, volumes, label shares,
certifications of the cocoa). Retail products, navigation text, recipes, and
general company-wide program metrics without a link to cocoa sourcing are not
facts. Never return an empty object or a company-only profile.

{_FELDREGELN}"""
EXTRACTION_INSTRUCTION = f"{EXTRACTION_INSTRUCTION}\n{FREMDINHALT_HINWEIS}\n"

_VISION_VORLAGE = (
    '{"lots":[{"company":null,"product_types":null,"product_source_types":null,'
    '"product_source_countries":null,"cocoa_varieties":null,'
    '"bean_source_world_regions":null,"bean_source_countries":null,'
    '"bean_source_regions":null,"cocoa_volume_t":null,"chocolate_volume_t":null,'
    '"reported_product_scope":null,'
    + ",".join(
        f'"label_{label}_cocoa_pct":null,"label_{label}_company":null'
        for label in COCOA_LABELS
    )
    + ',"label_company_specific":null,"label_company_specific_cocoa_pct":null,'
    '"report_year":null}]}'
)

VISION_INSTRUCTION = f"""Extract the producer's cocoa sourcing profile visible in these
images. Return JSON with AT MOST ONE profile:
{_VISION_VORLAGE}

Use null for unknown values. Combine everything visible into this single
profile; lists hold all named values. Do not infer or calculate values.
Focus on sustainability and cocoa-sourcing content (charts, tables, infographics,
report pages) and read every number: volumes, percentages per label, origin
countries.

{_FELDREGELN}
Extract only information visible in the image. Retail products, gift sets, and
shop prices are not sourcing facts; return {{"lots":[]}} when no cocoa sourcing
data is visible."""
VISION_INSTRUCTION = f"{VISION_INSTRUCTION}\n{FREMDINHALT_HINWEIS}"
