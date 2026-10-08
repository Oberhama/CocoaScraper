"""
Author: rahn
Datum: 07.03.2026
Version: 1.0
Beschreibung: LLM-Konfiguration fuer die CSCTS-Extraktionspipeline. Enthaelt
              Modellauswahl, API-Key-Verwaltung, Crawl4AI-Config-Builder und
              Extraktions-/Vision-Instruktionen.
"""
# Neue Datei — Refactoring Phase 4
# Konfigurationslogik aus llm_scraper.py extrahiert

import os
import logging

from crawl4ai import (
    BrowserConfig,
    CrawlerRunConfig,
    CacheMode,
    LLMConfig,
    LLMExtractionStrategy,
)

from constants import DEFAULT_LLM_MODEL, FREMDINHALT_HINWEIS
from database import get_db
from helpers import OPENROUTER_MODELS
from llm_validation import CoffeeLotList
# AENDERUNG [25.08.2026]: F-15 — Preisgrenzen kommen aus lot_validator (SSOT)
from lot_validator import PRICE_MAX, PRICE_MIN
from provider_routing import loese_modell_auf
# AENDERUNG [25.08.2026]: LiteLLM begleitet jeden Modellaufruf mit einem
# folgenlosen Traceback (Cold-Storage-Logging zieht den Proxy-Server nach).
# Hier gedaempft, weil llm_config von allen LLM-Pfaden importiert wird —
# Crawl, Vision, Review, Korrektur und Exporter-Recherche.
from litellm_quiet import daempfe_litellm_rauschen

logger = logging.getLogger(__name__)

daempfe_litellm_rauschen()


# ── API Key & Default Model ─────────────────────────────────────────────────

# AENDERUNG [26.08.2026]: OPENROUTER_API_KEY hier entfernt.
# Der Schluessel wird ausschliesslich in provider_routing gelesen. Solange er
# hier als Modul-Konstante stand, gab es zwei Quellen fuer dieselbe Angabe —
# und die hiesige wurde beim IMPORT ausgewertet: wurde die .env erst danach
# geladen, blieb sie dauerhaft leer, waehrend der eigentliche Aufruf gelang.
LLM_MODEL_DEFAULT = os.environ.get("LLM_MODEL", DEFAULT_LLM_MODEL)


# ── Vision extraction config ────────────────────────────────────────────────
# Many roasters publish transparency data as images (PNG screenshots of tables,
# scanned PDF reports, infographics).  The text-only Crawl4AI LLMExtractionStrategy
# cannot process these.  This second extraction stage sends images directly to a
# vision-capable LLM via LiteLLM for structured data extraction.

VISION_ENABLED = os.getenv("VISION_EXTRACTION", "1") == "1"
VISION_MIN_IMAGE_SIZE = 10_000  # Bytes — images < 10KB are icons/logos
VISION_MAX_IMAGE_SIZE = 10_000_000  # Bytes ROH — Abbruchgrenze beim DOWNLOAD
# AENDERUNG [26.08.2026]: 3 MB -> zurueck auf 10 MB.
# Kurzzeitig auf 3 MB gesenkt, damit ein Einzelbild ins Gesamtbudget passt.
# Das war falsch herum gedacht: seit vision_images.bild_auf_budget_bringen
# JEDES Bild auf das Budget bringt, muss die DOWNLOAD-Grenze das gar nicht
# mehr leisten. Sie schuetzt nur noch Bandbreite und Speicher.
# Die Kopplung kostete messbar: auf counterculturecoffee.com wurden fuenf
# Bilder von 4,1 bis 13,8 MB gar nicht erst geladen, obwohl der Verkleinerer
# sie muehelos nutzbar gemacht haette.

# AENDERUNG [25.08.2026]: Gesamtbudget je Anfrage.
# Root Cause: Die Obergrenze galt nur pro Bild. _filter_data_images liefert
# bis zu FUENF Bilder, die alle in DIESELBE Anfrage gepackt werden — im
# unguenstigsten Fall 50 MB, als Base64 rund 67 MB. OpenRouter lehnt das ab:
#   "Downloaded image content cannot exceed 30MB" (HTTP 413)
# Beobachtet am 25.08.2026 auf counterculturecoffee.com/pages/
# transparency-report-2025 — ausgerechnet auf der Seite, die die
# Linkbewertung mit Score 45 als beste des Laufs erkannt hatte.
#
# AENDERUNG [26.08.2026]: 20 MB -> 4 MB.
# Gemessen am 26.08.2026 gegen die RoutingPanel-Route "vision", die je nach
# Anfrage ein anderes Ziel waehlt:
#   ~4,6 MB -> OpenRouter nimmt an (HTTP 400 wegen Kontextlaenge, nicht Groesse)
#   ~5,0 MB -> Hugging Face weist ab (HTTP 413)
# Massgeblich ist der KLEINSTE Anbieter der Kette, nicht der groesszuegigste:
# welches Ziel drankommt, wechselt pro Anfrage. Ein Budget oberhalb dieser
# Grenze ergibt Fehler, die mal auftreten und mal nicht.
# 4 MB liegen sicher darunter und reichen fuer Seiten-Screenshots und
# Tabellenbilder reichlich — die Auslassungslogik greift dann frueher und
# protokolliert es (vision_bilder_ausgelassen).
#
# ACHTUNG bei der Einheit: gezaehlt wird die Laenge der fertigen Data-URI
# (llm_vision.py:119), also BASE64-kodiert — nicht die Rohgroesse. Der Name
# sagt "IMAGE_BYTES", gemeint ist die Groesse in der Anfrage.
VISION_MAX_TOTAL_IMAGE_BYTES = 4_000_000
VISION_TRIGGER_LOT_THRESHOLD = 3  # Trigger vision when text extraction yields < 3 lots

# AENDERUNG 05.05.2026: LlamaParse als optionale Stage 2 fuer komplexe PDF-Tabellen
# Lazy import in llm_vision.py — fehlende Lib bricht nicht den Import-Tree.
LLAMA_CLOUD_API_KEY = os.getenv("LLAMA_CLOUD_API_KEY", "")

# AENDERUNG 05.05.2026: Erhoehte Zeichengrenze fuer PDF-Text-LLM-Calls
# 15k waren fuer GPT-3.5-Kontextfenster — moderne Modelle unterstuetzen 100k+.
PDF_TEXT_MAX_CHARS = int(os.getenv("PDF_TEXT_MAX_CHARS", "48000"))


# ── Model selection ──────────────────────────────────────────────────────────


def _get_active_model() -> str:
    """Get the active LLM model from DB settings, falling back to env/default."""
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = 'llm_model'"
            ).fetchone()
            if row and row["value"]:
                return row["value"]
    except Exception:
        pass  # DB not ready or table doesn't exist yet
    return LLM_MODEL_DEFAULT


def _get_setting(key: str, default: str | None = None) -> str | None:
    """Liest einen einzelnen app_settings-Wert mit DB-Fehler-Toleranz."""
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = ?", (key,)
            ).fetchone()
            if row and row["value"]:
                return row["value"]
    except Exception:
        pass
    return default


def _get_validation_model() -> str:
    """Modell fuer LLM-Plausibilisierungs-Pass. Faellt auf llm_model zurueck."""
    return _get_setting("validation_model") or _get_active_model()


def _get_gap_fill_model() -> str:
    """Modell fuer Gap-Filling-Pass. Faellt auf llm_model zurueck."""
    return _get_setting("gap_fill_model") or _get_active_model()


def _get_vision_model() -> str:
    """Modell fuer Vision-Extraktion (PDF/Bild-OCR)."""
    return _get_setting("vision_model") or os.getenv(
        "VISION_MODEL", "google/gemini-2.5-flash-lite"
    )


def _get_vision_fallback_models() -> list[str]:
    """Ersatzmodelle fuer die Bilderkennung (Einstellung vision_fallback_models).

    AENDERUNG [19.09.2026]: BH-32 — neue Einstellung, JSON-Liste von
    Modell-IDs. Ohne Einstellung: leere Liste, also KEIN Rueckfall. Anders
    als beim Text gibt es keine sinnvolle Vorgabe: nicht jedes Modell kann
    Bilder lesen (siehe werkzeuge/pruefe_vision_route.py).
    """
    import json as _json
    raw = _get_setting("vision_fallback_models")
    if not raw:
        return []
    try:
        liste = _json.loads(raw)
    except ValueError:
        logger.error("[Config] vision_fallback_models ist kein gueltiges JSON: %r", raw)
        return []
    return [str(x) for x in liste] if isinstance(liste, list) else []


def _get_fallback_models(primaer: str | None = None) -> list[str]:
    """Modellreihenfolge fuer den Rueckfall: primaeres Modell zuerst.

    AENDERUNG [19.09.2026]: BH-35 des Fix-Plans vom 19.09.2026.
    Root Cause: Roaster- und Importer-Crawl nahmen _get_free_models() und
    ignorierten die Einstellung fallback_models; nur der Gap-Fill las sie —
    und verlor dabei ihr ERSTES Modell, weil _crawl_single_page mit [1:] das
    bereits versuchte primaere Modell ueberspringt, die Nutzerliste es aber
    nicht enthielt. Jetzt gilt fuer alle: [primaer] + Nutzerliste (ohne
    Doppelte), ohne Nutzerliste die freien Modelle wie bisher.

    Args:
        primaer: Modell des ersten Versuchs; Vorgabe ist das aktive Modell
            (der Gap-Fill uebergibt sein eigenes).
    """
    import json as _json
    primaer = primaer or _get_active_model()
    raw = _get_setting("fallback_models")
    if raw:
        try:
            lst = _json.loads(raw)
        except ValueError:
            logger.error("[Config] fallback_models ist kein gueltiges JSON: %r", raw)
            lst = None
        if isinstance(lst, list) and lst:
            return [primaer] + [str(x) for x in lst if str(x) != primaer]
    freie = _get_free_models()
    return [primaer] + [m for m in freie if m != primaer]


def _get_custom_models() -> list[dict]:
    """User-eigene Model-Definitionen fuer GUI-Dropdown."""
    import json as _json
    raw = _get_setting("custom_models")
    if not raw:
        return []
    try:
        lst = _json.loads(raw)
        if isinstance(lst, list):
            return [m for m in lst if isinstance(m, dict) and m.get("id")]
    except Exception:
        pass
    return []


def _get_free_models() -> list[str]:
    """Get ordered list of free model IDs for fallback rotation.

    Returns all free models from OPENROUTER_MODELS, starting AFTER
    the currently active model (so we try new ones first).
    """
    free_ids = [m["id"] for m in OPENROUTER_MODELS if m.get("free")]
    active = _get_active_model()
    if active in free_ids:
        idx = free_ids.index(active)
        # Rotate: put active model first, then the rest in order
        return free_ids[idx:] + free_ids[:idx]
    # Active model is not in the free list (e.g. paid model) — prepend it
    return [active] + free_ids


# Maximum retry attempts when cycling through models on 429
MAX_MODEL_RETRIES = 3


# ── Extraction instructions ─────────────────────────────────────────────────

# "Return valid JSON" hinzugefuegt — OpenAI-Modelle via
# OpenRouter verlangen das Wort "json" im Prompt wenn response_format json_object ist.
# AENDERUNG [25.08.2026]: F-15 des Fix-Plans — Grenzwerte aus der SSOT in
# lot_validator.py einsetzen statt sie im Prompt-Text zu duplizieren.
# AENDERUNG [19.09.2026]: BH-21 — Text- und Bild-Prompt verlangen jetzt die
# Waehrung (price_currency) statt "EUR as-is, conversion later"; die
# Umrechnung gab es nie. Umgerechnet wird bei der Uebernahme nach clean.
EXTRACTION_INSTRUCTION = """Analyze this web page and extract coffee lot data. Return valid JSON.

Look for: Transparency reports, sourcing tables, FOB price lists, green coffee
offering lists, and any structured data about coffee purchases or sourcing.

For each lot, extract: coffee name, origin country, region, cooperative,
variety, processing method, producer, FOB price (USD/kg), volume, ICO number,
and the REPORT YEAR.

REPORT YEAR is IMPORTANT for monitoring:
- Look for the year in page titles, headings, URLs, or table headers
  (e.g. "Transparency Report 2023", "Sourcing Data 2024", "/2023/")
- Set report_year on EACH lot if identifiable (e.g. 2023, 2024)
- Also set the top-level report_year on the CoffeeLotList if the whole page
  belongs to one year
- If a page has data from multiple years, set report_year per lot accordingly
- If no year is identifiable, leave report_year as null

FIELD MAPPING — READ CAREFULLY:
- "Variety", "Cultivar", "Sorte", "Variedad" columns → variety field
  (e.g. "Bourbon", "Caturra", "SL28", "Geisha", "Typica", "Heirloom")
- "Process", "Processing", "Aufbereitung", "Proceso" columns → processing_method field
  (e.g. "Washed", "Natural", "Honey", "Anaerobic", "Pulped Natural")
- "Producer", "Farmer", "Farm Owner", "Produzent" columns → producer field
  ONLY person names or farm/company names (e.g. "Marysabel Caballero", "Finca El Injerto", "Gilberto Barahona")
  Geographic locations (Nyeri, Santa Barbara, Huila, Jimma) are REGIONS, not producers!
- "Region", "Department", "Area", "Zone" → region (geographic area, NOT producer, NOT cooperative)
  (e.g. "Santa Barbara", "Nyeri", "Huila", "Jimma", "Sidamo", "Yirgacheffe")
- "Coop", "Cooperative", "Washing Station", "Farmer Group", "FCS", "Mill" → cooperative
  (e.g. "Coocentral", "COMSA", "Othaya FCS", "Dumerso Washing Station")
- "ICO", "ICO Mark", "ICO Number" columns → ico_number field
  (format: XX/XXXX/XXXXX or alphanumeric codes like 16CM0017)
- Do NOT put variety names (Bourbon, Caturra, SL28 etc.) into ico_number or processing_method
- Do NOT put processing methods (Washed, Natural, Honey etc.) into variety
- Do NOT put screen grades (AA, AB, PB) into variety — those are grades, not varieties
- Do NOT put auction lot numbers or volume numbers into ico_number
- Do NOT put geographic regions/departments into producer — those go in region
- If a column header is unclear, check if the values look like variety names, processing methods, or ICO codes

ADDITIONAL TRACEABILITY FIELDS (extract if present):
- "Project"/"Projekt"/"Lot Name"/"Reference" → project_name (internal project or lot designation)
- "Lot#"/"Lot No."/"Lot Number"/"Losnummer"/"Lote" → lot_number
  (the lot identifier as printed, e.g. "Lot 42", "L-2024-118". NOT the ICO mark,
  NOT the coffee name, NOT a volume)
- "Exporter"/"Supplier"/"Exporteur"/"Lieferant" → exporter_name (the export company, e.g. "NKG Stockler", "Volcafe")
- "Cert"/"Certification"/"FLO-ID"/"RA Cert"/"Fairtrade ID" → certification_id (Fairtrade FLO-ID or Rainforest Alliance cert number)

CULTIVATION & FARMING FIELDS (extract if present):
- "Cultivation"/"Anbau"/"Anbausystem"/"Farming System"/"Growing Method" → cultivation_system
  (e.g. "Agroforestry", "Shade Grown", "Monoculture", "Conventional", "Forest Coffee")
  NOT a processing method (Washed, Natural, Honey) — those go in processing_method!
- "Organic"/"Bio"/"Zertifizierung"/"Certification Status" → organic_status
  (e.g. "Organic", "Conventional", "Biodynamic", "Regenerative", "In Conversion")
  NOT a Fairtrade FLO-ID or RA cert number — those go in certification_id!
- "Altitude"/"Hoehe"/"Elevation"/"masl"/"m.ue.M."/"Anbauhoehe" → altitude_masl
  (numeric, meters above sea level. Convert ranges to midpoint: "1400-1700m" → 1550.
  Convert feet to meters: divide by 3.281. Do NOT put in volume_kg or price_fob!)

CRITICAL RULES:
- Set has_lot_data=false if the page does NOT contain real lot data
- Retail prices ($15+ per 250g bag) are NOT FOB prices — ignore them
- Processing methods (washed, natural, honey) go in processing_method, NOT variety or coffee_name
- Navigation menus and footer text are NOT regions or coffee names
- FOB prices are typically between ${PRICE_MIN:.2f} and ${PRICE_MAX:.2f} per kg
- Only extract data that is actually present as structured lot information
- If prices are listed per pound (lb), convert to per kg (multiply by 2.2046)
- Do NOT convert currencies: keep the printed amount and set price_currency
  (USD, EUR, GBP, CHF ...) exactly as the page shows it
- Country names should be in English (e.g. "Ethiopia" not "Aethiopien")

VOLUME EXTRACTION:
- Volume is often listed in bags/sacks (60-70 kg each) or total kg in sourcing tables
- If only bags/sacks are listed, set volume_sacks. If only kg, set volume_kg.
- Some reports list weight per container (e.g. "37,500 kg" or "1 container" = ~19,200 kg)
- Look for patterns like "X bags", "X sacks", "X kg", "X kilos", "X sacos"
- Do NOT confuse bag weight (e.g. "250g bag" retail) with sourcing volume
"""

EXTRACTION_INSTRUCTION = EXTRACTION_INSTRUCTION.replace(
    "{PRICE_MIN:.2f}", f"{PRICE_MIN:.2f}"
).replace("{PRICE_MAX:.2f}", f"{PRICE_MAX:.2f}")
# AENDERUNG [19.09.2026]: BH-05 — Fremdinhalt als Daten kennzeichnen
EXTRACTION_INSTRUCTION = f"{EXTRACTION_INSTRUCTION}\n{FREMDINHALT_HINWEIS}\n"

VISION_INSTRUCTION = """Extract ALL coffee lot data from this image. Return JSON: {"lots":[...]}
Each lot: {"coffee_name":"x","origin_country":"x","region":"x","cooperative":"x","variety":"x","processing_method":"x","producer":"x","price_fob":5.5,"price_currency":"USD","volume_kg":1200,"volume_sacks":20,"ico_number":"x","report_year":2024,"project_name":"x","lot_number":"x","exporter_name":"x","certification_id":"x","cultivation_system":"x","organic_status":"x","altitude_masl":1800}
IMPORTANT:
- "variety" = cultivar name (Bourbon, Caturra, SL28, Geisha, Typica, Heirloom etc.) NOT screen grades (AA, PB)
  ALSO numeric codes like 74110, 74112, 74158 are Ethiopian JARC variety codes — put them in "variety", NOT in volume!
- "processing_method" = how the coffee was processed (Washed, Natural, Honey, Anaerobic etc.)
- "producer" = farmer or farm owner PERSON/COMPANY name ONLY (e.g. "Gilberto Barahona")
- "region" = geographic location/region/department (e.g. "Nyeri", "Santa Barbara", "Huila")
- "cooperative" = cooperative, washing station, or farmer group (e.g. "Coocentral", "Othaya FCS")
- "origin_country" = country name in English. Match each lot to its correct country from the table structure.
  Pital/Huila = Colombia. Santa Barbara = Honduras. Usulutan = El Salvador. Nyeri = Kenya.
- Do NOT put regions (Nyeri, Jimma, Santa Barbara) in producer — those go in region!
- "ico_number" = ONLY ICO marks (XX/XXXX/XXXXX format). Do NOT put variety names in ico_number!
- "lot_number" = lot identifier as printed ("Lot 42", "L-2024-118"). NOT the ICO mark!
- Do NOT put processing methods (Washed, Natural) in variety!
- "cultivation_system" = farming method (Agroforestry, Shade Grown, Forest Coffee). NOT processing!
- "organic_status" = organic classification (Organic, Conventional, Biodynamic). NOT a cert number!
- "altitude_masl" = altitude in meters (numeric). Ranges→midpoint: 1400-1700→1550. Feet÷3.281.
Use null for missing fields. Omit null fields to save space.
price_fob = FOB price per kg as printed; price_currency = its currency (USD, EUR, ...), never convert currencies. Convert per lb by *2.2046. volume_sacks: 1 sack~60-70kg.
Extract ONLY visible data. Countries in English. If no lot data visible: {"lots":[]}
RETAIL RULE: Shop product listings (roasted coffee bags such as 250g/500g/1kg with
shop prices, subscriptions, gift sets, equipment) are NOT lots — return {"lots":[]}
for them. Only extract green-coffee lots from sourcing/transparency tables or reports."""
# AENDERUNG [19.09.2026]: BH-05 — Fremdinhalt als Daten kennzeichnen
VISION_INSTRUCTION = f"{VISION_INSTRUCTION}\n{FREMDINHALT_HINWEIS}"


# ── Crawl4AI config builders ────────────────────────────────────────────────


def _build_llm_config(model: str | None = None) -> LLMConfig:
    """Build LLM config for OpenRouter with configurable model.

    Args:
        model: Explicit model ID to use. If None, reads from DB/env/default.

    Model priority: explicit arg > DB app_settings > LLM_MODEL env var > default

    AENDERUNG [26.08.2026]: Anbieter wird aufgeloest statt fest angenommen.
    Vorher setzte diese Funktion hart das Praefix "openrouter/" und reichte
    OPENROUTER_API_KEY durch. Seit dem RoutingPanel als zweitem Anbieter
    entscheidet provider_routing anhand der gespeicherten Kennung:
    "routingpanel:vision" geht ans Panel, alles andere unveraendert an
    OpenRouter. crawl4ai nimmt die Basis-URL ueber LLMConfig(base_url=...)
    entgegen.
    """
    model = model or _get_active_model()
    aufloesung = loese_modell_auf(model)

    logger.info("[LLM] Using model: %s (%s, litellm: %s)",
                model, aufloesung.anbieter, aufloesung.litellm_modell)
    return LLMConfig(
        provider=aufloesung.litellm_modell,
        api_token=aufloesung.api_key,
        base_url=aufloesung.api_base,
    )


def _build_extraction_strategy(
    model: str | None = None, schema: dict | None = None, instruction: str | None = None
) -> LLMExtractionStrategy:
    """Build the LLM extraction strategy with Pydantic schema.

    # schema + instruction Parameter fuer Importer-Unterstuetzung

    Args:
        model: Explicit model ID. If None, uses the active/default model.
        schema: JSON schema dict. Default: CoffeeLotList schema (Roaster).
        instruction: Extraction prompt. Default: EXTRACTION_INSTRUCTION (Roaster).
    """
    return LLMExtractionStrategy(
        llm_config=_build_llm_config(model),
        schema=schema or CoffeeLotList.model_json_schema(),
        extraction_type="schema",
        instruction=instruction or EXTRACTION_INSTRUCTION,
        chunk_token_threshold=5000,  # Was 2000 — bigger chunks keep prices+lots in same context
        overlap_rate=0.15,  # Slightly more overlap for edge cases
        input_format="markdown",
    )


def _build_crawl_config(extraction_strategy: LLMExtractionStrategy) -> CrawlerRunConfig:
    """Build CrawlerRunConfig with content filtering to reduce markdown noise.

    Key filters:
    - excluded_tags: Removes nav/footer/header/aside at DOM level BEFORE markdown conversion.
      This is the primary noise reduction mechanism (e.g. TWB: 34K → 22K chars).
    - remove_overlay_elements: Strips cookie banners, popups
    - exclude_all_images: Skip image tags (saves tokens, not needed for lot extraction)

    When VISION_ENABLED: keeps images (exclude_all_images=False) and takes a
    page screenshot (screenshot=True) so the vision pass can process them.
    The text-LLM still only sees markdown text — images don't affect text extraction.
    """
    return CrawlerRunConfig(
        extraction_strategy=extraction_strategy,
        cache_mode=CacheMode.BYPASS,
        # Playwright-Timeout damit haengende Seiten nicht den Crawl blockieren
        page_timeout=45000,  # 45 Sekunden fuer Seitenladung
        # verbose=False verhindert Rich-Konsolenausgabe
        # Root Cause: CrawlerRunConfig.verbose steuert self.logger.verbose in async_webcrawler.py
        # Default ist True → Rich Console.print() → [Errno 22] wenn kein Konsolen-Handle vorhanden
        verbose=False,
        excluded_tags=[
            "nav",
            "footer",
            "header",
            "aside",
            "form",
            "noscript",
            "iframe",
            "svg",
        ],
        remove_overlay_elements=True,
        exclude_all_images=not VISION_ENABLED,  # Keep images when vision is active
        screenshot=VISION_ENABLED,  # Page screenshot for vision fallback
    )


# AENDERUNG [19.09.2026]: BH-01 des Fix-Plans vom 19.09.2026.
# crawl4ai startet Chromium fest mit --no-sandbox und
# --ignore-certificate-errors (browser_manager.py); Playwright laesst die
# Sandbox unter Windows ohnehin aus. Der Browser oeffnet beliebige per Suche
# gefundene Seiten mit JavaScript. Die wirksame Abhilfe ist eine Isolation auf
# Betriebssystemebene (eigener Benutzer ohne Zugriff auf .env, Container) und
# ein aktuelles Chromium — dafuer braucht es EINE Stelle, an der der Browser
# entsteht. Vorher waren es vier, der Gap-Fill ganz ohne Konfiguration.
def baue_browser_config() -> BrowserConfig:
    """Einzige Quelle der Browser-Konfiguration fuer alle Crawls."""
    return BrowserConfig(
        headless=True,
        verbose=False,
        # Fremdseiten duerfen keine Dateien auf die Platte legen.
        accept_downloads=False,
    )
