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
from llm_cocoa_models import CocoaLotList
# AENDERUNG [25.08.2026]: F-15 — Preisgrenzen kommen aus lot_validator (SSOT)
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
# AENDERUNG [15.10.2026]: Aggregierte Herkunftsgruppen von globalen Programmkpis trennen.
EXTRACTION_INSTRUCTION = """Analyze this web page for cocoa supply-chain data from a Swiss
consumer-chocolate producer. Return valid JSON matching the supplied schema.

Extract one record for each direct source of cocoa products. Use only information
explicitly present in the source; use null when a value is unknown. Do not treat
retail products, navigation text, or general company-wide program metrics as
supplier records.

AGGREGATED SOURCING:
- A reported sourcing relationship is a valid record even when the cooperative
  or trader is unnamed. Record its stated supplier type, all stated origin
  countries as one country group, the stated group share and scope, and linked
  labels. Set individual_transaction_reported=false for this explicit aggregate.
- Example: "80% of cocoa and butter comes from certified cooperatives in A and B"
  is one aggregate record: cooperative, countries [A, B], share 80, scope "cocoa
  and butter"; do not create one record per country.
- A company-wide program-coverage percentage or farmer count without a named
  origin group or direct supplier is not a sourcing record, even if the report
  calls it cocoa sourcing. Do not assign product_source_type="other" as a
  placeholder for an unknown supplier. Return an empty lots array if no specific
  source or origin-group relationship is reported.
- Never return an empty object or a company-only record in lots.

FIELD MAPPING:
- product_type: use only cocoa pods, fermented cocoa beans, dried cocoa beans,
  roasted cocoa beans, cocoa nibs, cocoa mass/paste/liquor, cocoa cake,
  cocoa powder, cocoa butter, chocolate, or other.
- product_source_type describes the direct supplier (farmer, cooperative,
  trader, processor, or other), not the bean's country of origin.
- individual_transaction_reported is true only when the source explicitly
  identifies this record as a specific purchase, contract, shipment, or delivery.
  Use false only when the source explicitly says the record is an aggregate or
  sourcing relationship rather than an individual transaction; otherwise use null.
- product_source_country/region describe where that supplier is located.
- bean_source_world_region, bean_source_country, bean_source_region,
  bean_source_village, and bean_source_farm describe where the cocoa beans
  were grown. Do not infer a farm or village from a broader region.
- For one bean-origin country, use bean_source_country. For an explicitly
  reported multi-country group, put all named countries in bean_source_countries
  and leave bean_source_country null. Keep that group in one record; never copy
  a group-wide percentage onto individual countries or split it between them.
- reported_share_pct is the stated percentage as a number from 0 to 100.
  reported_product_scope records what the percentage covers in the source's
  wording (for example, cocoa and cocoa butter). Do not calculate missing shares.
- bean_source_world_region must be Latinamerica, Africa, Asia, or Oceania.
- cocoa_variety is the cocoa cultivar. bean_sort is the bean grade or sort as
  named by the source; do not confuse either with product_type.
- product_price_fob and product_price_currency are the stated FOB amount and
  currency. Do not convert currencies or infer an unstated unit.
- product_volume_kg is the product volume attributed to this source.
  quantity is an explicitly reported annual quantity in kg. Keep them separate
  and do not copy one into the other.
- Set a certification label to true only when the source links it to this
  supplier or product. Use false only when the source explicitly says it is
  absent; otherwise use null. Use label_Organic for generic organic claims
  where no named scheme is given. Put other named labels in label_company_specific.
- source_of_information_type must be company report, company website,
  other report, or other website. source_of_information identifies the page
  or document.

TRACEABILITY AND REPORT FIELDS:
- Extract project_name, lot_number, and exporter_name when stated.
- report_year is the year of the sourcing data or report, not the current year.
  Look in titles, headings, table labels, and URLs. Set it per record when years
  differ; otherwise it may also be set at the list level.
- Set has_lot_data=false when the page contains no cocoa supplier/source data.
- Do not invent missing values or interpret a general sourcing policy as a
  specific supplier relationship.
"""
# AENDERUNG [19.09.2026]: BH-05 — Fremdinhalt als Daten kennzeichnen
EXTRACTION_INSTRUCTION = f"{EXTRACTION_INSTRUCTION}\n{FREMDINHALT_HINWEIS}\n"

COFFEE_GAP_FILL_INSTRUCTION = f"""Extract coffee sourcing lots from this page and return
valid JSON matching the supplied CoffeeLotList schema. Preserve distinct lots and
extract only stated values. Keep coffee name, origin country, region, cooperative,
producer, variety, processing method, price and currency, volume, ICO number,
report year, project name, lot number, exporter, certification, cultivation
system, organic status, and altitude in their matching fields. Do not infer
missing values or treat retail products as sourcing lots.
{FREMDINHALT_HINWEIS}
"""

VISION_INSTRUCTION = """Extract cocoa supplier records visible in these images. Return JSON:
{"lots":[{"company":null,"product_type":null,"product_source_type":null,
"individual_transaction_reported":null,
"product_price_fob":null,"product_price_currency":null,"product_volume_kg":null,
"cocoa_variety":null,"product_source_country":null,"product_source_region":null,
"quantity":null,"bean_source_world_region":null,"bean_source_country":null,
"bean_source_countries":null,"bean_source_region":null,"bean_source_village":null,
"bean_source_farm":null,"reported_share_pct":null,"reported_product_scope":null,
"bean_sort":null,"label_Fairtrade":null,"label_Rainforest_Alliance_UTZ":null,
"label_EU_Organic":null,"label_Swiss_Bio":null,"label_Organic":null,"label_Demeter":null,
"label_Natureland":null,"label_ISO_34101":null,"label_Fair_for_Life":null,
"label_FSC":null,"label_company_specific":null,
"source_of_information_type":null,"source_of_information":null,
"project_name":null,"lot_number":null,"exporter_name":null,"report_year":null}]}
Use null for unknown values. Keep direct supplier location separate from bean origin.
Set individual_transaction_reported to true only for an explicitly described
purchase, contract, shipment, or delivery; use false only for an explicitly
aggregated sourcing record, otherwise null.
Do not infer farms, prices, quantities, or certifications. Keep annual quantity and
product volume separate, and keep the reported currency and amount unchanged.
For multiple named countries in one aggregate, return one record with all countries
in bean_source_countries and any stated group percentage in reported_share_pct;
never assign that percentage to individual countries. Capture the scope in
reported_product_scope and generic organic claims in label_Organic.
An unnamed but explicitly described cooperative/trader sourcing group is still
a record; a company-wide percentage or farmer count without source-country-group
detail is not.
Extract only information visible in the image. Retail products, gift sets, and shop
prices are not supplier records; return {"lots":[]} when no sourcing data is visible."""

# AENDERUNG [09.10.2026]: Die Importer-Bilderkennung bleibt beim Kaffee-Schema.
COFFEE_VISION_INSTRUCTION = """Extract coffee lots visible in these images. Return JSON:
{"lots":[{"coffee_name":null,"origin_country":null,"region":null,
"cooperative":null,"variety":null,"processing_method":null,"producer":null,
"price_fob":null,"price_currency":null,"volume_kg":null,"volume_sacks":null,
"ico_number":null,"report_year":null,"project_name":null,"lot_number":null,
"exporter_name":null,"certification_id":null,"cultivation_system":null,
"organic_status":null,"altitude_masl":null}]}
Use null for unknown values. Keep country, region, cooperative, producer,
variety, processing method, and ICO number distinct. Preserve price currency;
do not convert it. Extract only visible sourcing data. Shop products, subscriptions,
gift sets, and equipment are not coffee lots; return {"lots":[]} if no sourcing data
is visible."""
# AENDERUNG [19.09.2026]: BH-05 — Fremdinhalt als Daten kennzeichnen
VISION_INSTRUCTION = f"{VISION_INSTRUCTION}\n{FREMDINHALT_HINWEIS}"
COFFEE_VISION_INSTRUCTION = (
    f"{COFFEE_VISION_INSTRUCTION}\n{FREMDINHALT_HINWEIS}"
)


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
        schema: JSON schema dict. Default: CocoaLotList schema (Roaster).
        instruction: Extraction prompt. Default: EXTRACTION_INSTRUCTION (Roaster).
    """
    return LLMExtractionStrategy(
        llm_config=_build_llm_config(model),
        schema=schema or CocoaLotList.model_json_schema(),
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
