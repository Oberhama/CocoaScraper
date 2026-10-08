"""
Author: rahn
Datum: 10.06.2026
Version: 1.1
Beschreibung: Pydantic-Schemas, Extraction-Prompts und Such-/Link-Heuristiken
              fuer die LLM-Exporter-Recherche (Firmenprofile, Berichte, News).
              Muster analog llm_importer_models.py.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 3

from pydantic import BaseModel, Field

from constants import FREMDINHALT_HINWEIS


# ── Pydantic-Schemas ─────────────────────────────────────────────────────────


class ExporterProfile(BaseModel):
    """Strukturiertes Firmenprofil eines Kaffee-Traders/Exporteurs."""

    company_name: str | None = None
    website: str | None = None
    headquarters: str | None = None
    founded_year: int | None = None
    sourcing_countries: list[str] = Field(default_factory=list)
    offices: list[str] = Field(default_factory=list)
    estimated_annual_volume_kg: float | None = None
    volume_statement: str | None = None  # woertliches Zitat als Beleg
    certifications: list[str] = Field(default_factory=list)
    farmer_programs: list[str] = Field(default_factory=list)
    summary: str | None = None


class ReportFinding(BaseModel):
    """Auswertung eines gefundenen Berichts (PDF) oder einer Publikation."""

    report_type: str = "other"  # sustainability_report|annual_report|news|press_release|other
    title: str | None = None
    published_date: str | None = None
    summary: str | None = None
    sourcing_countries: list[str] = Field(default_factory=list)
    volume_statements: list[str] = Field(default_factory=list)
    farmer_programs: list[str] = Field(default_factory=list)


class NewsItem(BaseModel):
    """Einzelne News/Deal-Meldung aus der Fachpresse."""

    title: str
    url: str
    published_date: str | None = None
    summary: str | None = None
    origin_country: str | None = None
    destination_country: str | None = None
    volume_kg: float | None = None  # nur wenn explizit genannt
    period: str | None = None  # 'YYYY' oder 'YYYY-MM' falls genannt
    # AENDERUNG 10.06.2026: Kaffee-Art, nur wenn im Artikel explizit genannt
    species: str | None = None  # 'Arabica' oder 'Robusta'


class NewsItemList(BaseModel):
    items: list[NewsItem] = Field(default_factory=list)


# ── Extraction-Prompts ───────────────────────────────────────────────────────

PROFILE_EXTRACTION_INSTRUCTION = """Analyze the following web pages of a green
coffee trading/export company and build ONE consolidated company profile.
Return valid JSON matching this schema:
{"company_name": str|null, "website": str|null, "headquarters": str|null,
 "founded_year": int|null, "sourcing_countries": [str], "offices": [str],
 "estimated_annual_volume_kg": float|null, "volume_statement": str|null,
 "certifications": [str], "farmer_programs": [str], "summary": str|null}

RULES:
- sourcing_countries: countries the company SOURCES/BUYS coffee from
  (English names, e.g. "Brazil", "Ethiopia"). NOT sales markets.
- offices: cities/countries with own offices, mills or warehouses.
- estimated_annual_volume_kg: ONLY if the pages state a volume
  (e.g. "X million bags", "X tonnes per year"). Convert: 1 bag = 60 kg,
  1 tonne = 1000 kg. If no volume is stated, use null — do NOT guess.
- volume_statement: the VERBATIM sentence the volume number came from
  (as evidence). null if no volume found.
- certifications: e.g. "Rainforest Alliance", "Fairtrade", "4C", "Organic".
- farmer_programs: named sustainability/farmer support programs.
- summary: 2-4 sentences in German describing what the company does,
  where it sources and to whom it sells.
- Use null/[] for anything not stated on the pages. Do NOT invent facts."""

REPORT_EXTRACTION_INSTRUCTION = """Analyze this report document of a green
coffee trading/export company. Return valid JSON:
{"report_type": "sustainability_report"|"annual_report"|"press_release"|"other",
 "title": str|null, "published_date": "YYYY-MM-DD"|"YYYY"|null,
 "summary": str|null, "sourcing_countries": [str],
 "volume_statements": [str], "farmer_programs": [str]}

RULES:
- volume_statements: VERBATIM sentences containing export/trade/sourcing
  volume figures (with numbers). Empty list if none.
- sourcing_countries: countries coffee is sourced from (English names).
- summary: 2-4 sentences in German summarizing the report.
- Use null/[] for anything not stated. Do NOT invent facts."""

NEWS_EXTRACTION_INSTRUCTION = """You get web search results (title, URL,
snippet) about a green coffee trading/export company. Extract concrete
news items about trade deals, shipments, expansions or sourcing.
Return valid JSON: {"items": [{"title": str, "url": str,
"published_date": str|null, "summary": str|null, "origin_country": str|null,
"destination_country": str|null, "volume_kg": float|null, "period": str|null,
"species": "Arabica"|"Robusta"|null}]}

RULES:
- Only include results that contain REAL news about the company
  (deals, volumes, new offices, sourcing programs). Skip generic pages,
  product listings and unrelated results.
- volume_kg ONLY if a concrete volume is stated in the snippet
  (convert: 1 bag = 60 kg, 1 tonne = 1000 kg). Otherwise null.
- origin_country/destination_country ONLY if explicitly mentioned.
- period: year or month the deal/shipment refers to, if stated.
- species: ONLY if the coffee species is explicitly stated
  ("arabica", "robusta", "conilon" -> "Robusta"). Otherwise null.
- summary: 1-2 sentences in German. Do NOT invent facts."""

# AENDERUNG [19.09.2026]: BH-05 — Fremdinhalt als Daten kennzeichnen
PROFILE_EXTRACTION_INSTRUCTION = f"{PROFILE_EXTRACTION_INSTRUCTION}\n{FREMDINHALT_HINWEIS}"
REPORT_EXTRACTION_INSTRUCTION = f"{REPORT_EXTRACTION_INSTRUCTION}\n{FREMDINHALT_HINWEIS}"
NEWS_EXTRACTION_INSTRUCTION = f"{NEWS_EXTRACTION_INSTRUCTION}\n{FREMDINHALT_HINWEIS}"


# ── Suchanfragen-Templates ───────────────────────────────────────────────────

PROFILE_SEARCH_QUERIES = [
    "{group} green coffee trader exporter company",
    "{group} coffee sourcing countries origins",
]

REPORT_SEARCH_QUERIES = [
    "{group} coffee sustainability report filetype:pdf",
    "{group} coffee annual report volume",
]

NEWS_SEARCH_QUERIES = [
    "{group} coffee export deal news",
    "{group} green coffee volume shipment",
]


# ── Link-Heuristiken (analog _score_importer_link) ───────────────────────────

# Seiten, die fuer ein Firmenprofil relevant sind
PROFILE_LINK_KEYWORDS = (
    "about", "company", "who-we-are", "ueber-uns", "uber-uns", "unternehmen",
    "sustainability", "nachhaltigkeit", "impact", "sourcing", "origins",
    "origin", "herkunft", "history", "geschichte", "report",
)

# Pfade ohne Profil-Relevanz
PROFILE_LINK_EXCLUDES = (
    "/blog/", "/news/", "/contact", "/kontakt", "/login", "/cart", "/shop/",
    "/product", "/privacy", "/imprint", "/impressum", "/terms", "/agb",
    "/jobs", "/career", "/karriere", "mailto:", "tel:", "javascript:", "#",
)

# Hinweise auf Berichts-PDFs in Linktext/URL
REPORT_LINK_KEYWORDS = (
    "report", "bericht", "sustainability", "nachhaltigkeit", "annual",
    "jahresbericht", "impact", "esg", "csr",
)

# Presse-/Verzeichnis-Domains, die NICHT die offizielle Firmenseite sind
NON_OFFICIAL_DOMAINS = frozenset({
    "perfectdailygrind.com", "dailycoffeenews.com", "globalcoffeereport.com",
    "comunicaffe.com", "wikipedia.org", "en.wikipedia.org", "de.wikipedia.org",
    "linkedin.com", "facebook.com", "instagram.com", "twitter.com", "x.com",
    "youtube.com", "crunchbase.com", "bloomberg.com", "reuters.com",
    "zoominfo.com", "dnb.com", "northdata.de", "kompass.com",
    "importyeti.com", "panjiva.com", "volza.com", "trase.earth",
    "scanews.coffee", "stir-tea-coffee.com", "worldcoffeeportal.com",
    # AENDERUNG [19.09.2026]: BH-27 — Foren und Frageportale
    "reddit.com", "quora.com", "medium.com",
})


def score_profile_link(href: str, text: str = "") -> int:
    """Bewertet einen internen Link nach Profil-Relevanz (hoeher = besser)."""
    href_lower = (href or "").lower()
    text_lower = (text or "").lower()
    if any(ex in href_lower for ex in PROFILE_LINK_EXCLUDES):
        return -1
    score = 0
    for kw in PROFILE_LINK_KEYWORDS:
        if kw in href_lower:
            score += 10
        if kw in text_lower:
            score += 5
    return score


def is_report_link(href: str, text: str = "") -> bool:
    """Erkennt Links auf Berichts-PDFs."""
    href_lower = (href or "").lower()
    text_lower = (text or "").lower()
    if not href_lower.split("?")[0].endswith(".pdf"):
        return False
    return any(kw in href_lower or kw in text_lower for kw in REPORT_LINK_KEYWORDS)
