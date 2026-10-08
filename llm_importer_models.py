"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Datenmodelle, Extraction-Prompt und Link-Bewertung fuer den
              Importer-Crawler. Aus llm_importer.py ausgelagert
              (500-Zeilen-Regel).
"""
# AENDERUNG 10.06.2026: Neue Datei — Modelle/Prompt aus llm_importer.py

import re
from urllib.parse import urlparse

from constants import FREMDINHALT_HINWEIS
from helpers import _url_path_is_pdf
# AENDERUNG [19.09.2026]: BH-10 — tolerante Basis wie CoffeeLot
from llm_validation import TolerantesLotModell


class ImporterLot(TolerantesLotModell):
    """Einzelner Lot aus einer Importer-Spot-Liste."""

    coffee_name: str | None = None
    origin_country: str | None = None
    # region + cooperative als separate Felder
    region: str | None = None
    cooperative: str | None = None
    region_cooperative: str | None = None  # DEPRECATED — backward compat
    lot_number: str | None = None
    warehouse_location: str | None = None
    stock_available: str | None = None  # "available", "sold out", "limited"
    volume_kg: float | None = None
    volume_sacks: float | None = None
    ico_number: str | None = None
    # Fingerprint-Felder
    project_name: str | None = None
    certification_id: str | None = None
    # Anbaumethoden-Felder
    organic_status: str | None = None
    altitude_masl: float | None = None


class ImporterLotList(TolerantesLotModell):
    """Wrapper fuer eine Liste von Importer-Lots."""

    lots: list[ImporterLot] = []
    page_type: str = "unknown"
    has_lot_data: bool = False


IMPORTER_EXTRACTION_INSTRUCTION = """Analyze this web page and extract green coffee offering/spot list data. Return valid JSON.

Look for: Spot lists, offering lists (Angebotslisten), current stock/availability tables,
green coffee catalogs, warehouse inventory, price lists for green (unroasted) coffee.

For each lot extract: coffee name, origin country, region, cooperative, lot number,
warehouse location, stock availability status, volume (kg or sacks), ICO number.

FIELD MAPPING:
- "Coffee"/"Kaffee"/"Name" → coffee_name (include screen grade: "Kenya AA", "Colombia Supremo")
- "Origin"/"Herkunft"/"Country" → origin_country (English: "Ethiopia" not "Aethiopien")
- "Region"/"Department"/"Area"/"Zone" → region (geographic area, NOT cooperative)
- "Coop"/"Cooperative"/"Washing Station"/"Mill" → cooperative (organization name)
- "Lot"/"Lot No"/"Losnummer"/"Mark" → lot_number
- "Warehouse"/"Lager"/"Port"/"Lagerort" → warehouse_location (Hamburg, Antwerp, Trieste, Bremen etc.)
- "Stock"/"Status"/"Availability" → stock_available ("available","limited","sold out","afloat","spot")
- "Volume"/"Qty"/"Bags"/"Sacks" → volume_kg or volume_sacks
- "ICO"/"ICO Mark"/"ICO Number" → ico_number (format: XX/XXXX/XXXXX)

ADDITIONAL FIELDS:
- "Project"/"Projekt"/"Lot Name"/"Reference" → project_name (internal project or lot designation)
- "Cert"/"Certification"/"FLO-ID"/"RA Cert" → certification_id (Fairtrade FLO-ID or RA cert number)
- "Organic"/"Bio"/"Certification Status" → organic_status (e.g. "Organic", "Conventional")
- "Altitude"/"Hoehe"/"Elevation"/"masl" → altitude_masl (numeric, meters above sea level)

CRITICAL RULES:
- has_lot_data=false if no real spot/offering data; ignore retail products/nav/footer
- volume_sacks for bags/sacks (60-70kg each), volume_kg for kg; don't confuse with retail bags
- Country names in English; only extract structured offering/stock data
"""
# AENDERUNG [19.09.2026]: BH-05 — Fremdinhalt als Daten kennzeichnen
IMPORTER_EXTRACTION_INSTRUCTION = f"{IMPORTER_EXTRACTION_INSTRUCTION}{FREMDINHALT_HINWEIS}\n"


IMPORTER_RELEVANT_KEYWORDS = [
    "spot",
    "offering",
    "angebot",
    "preisliste",
    "price-list",
    "stock",
    "warehouse",
    "lager",
    "green-coffee",
    "rohkaffee",
    "catalog",
    "availability",
    "current",
    "aktuell",
    "coffee-list",
    "sortiment",
    "kaffeeliste",
    "portfolio",
    "available",
    "inventory",
    "bestand",
]
IMPORTER_SKIP_PATTERNS = [
    "/blog/",
    "/news/",
    "/press/",
    "/about",
    "/contact",
    "/cart",
    "/checkout/",
    "/shop/",
    "/account",
    "/login",
    "/register",
    "/recipes/",
    "/brewing/",
    "/roasting/",
    "/barista/",
    "/career",
    "/jobs/",
    "/impressum",
    "/datenschutz",
    "/privacy",
]

# AENDERUNG [25.08.2026]: Nur SPEZIFISCHE Stichworte heben ein Skip-Muster auf
# — dieselbe Korrektur wie in scraper_links.py.
# Auf der Roaster-Seite war belegt, dass "coffee" alle Skip-Muster wirkungslos
# machte. Hier ist der Fall latent, aber gleich gebaut: "rohkaffee" bzw.
# "green-coffee" stehen auf der Website eines Rohkaffee-Importeurs in nahezu
# jedem Pfad, ebenso "current"/"aktuell"/"available". Sie taugen deshalb nicht,
# um das Ueberspringen einer Warenkorb- oder Kontoseite aufzuheben.
# Die uebrigen bezeichnen konkret das Angebot und rechtfertigen es sehr wohl —
# eine Spotliste liegt bei Importeuren oft unter /products/.
IMPORTER_SKIP_OVERRIDE_KEYWORDS = [
    "spot", "offering", "angebot", "preisliste", "price-list", "stock",
    "catalog", "coffee-list", "sortiment", "kaffeeliste", "portfolio",
    "inventory", "bestand", "availability",
]


def _importer_skip_trifft(muster: str, pfad: str) -> bool:
    """Wie scraper_links._skip_trifft — Muster mit Schraegstrich treffen auch
    den blanken Pfad ("/blog/" auch "/blog")."""
    if muster in pfad:
        return True
    return muster.endswith("/") and pfad == muster.rstrip("/")


def _importer_pfad(href: str) -> str:
    """Pfad und Query in Kleinschreibung, OHNE den Host.

    AENDERUNG [25.08.2026]: Der Host ist ueber den ganzen Crawl konstant und
    sagt nichts darueber aus, welche Unterseite die bessere ist. Traegt er ein
    Stichwort im Namen (etwa green-coffee-traders.com), bekaeme sonst JEDE
    Seite dieser Domain dieselben Punkte und die Priorisierung waere ausser
    Kraft. Auf der Roaster-Seite ist genau das am 25.08.2026 eingetreten.
    """
    zerlegt = urlparse(href)
    return f"{zerlegt.path}?{zerlegt.query}".lower() if zerlegt.query         else zerlegt.path.lower()


_STATIC_EXTS = (
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".svg",
    ".css",
    ".js",
    ".ico",
    ".webp",
    ".mp3",
    ".mp4",
    ".zip",
)


def _is_relevant_importer_link(href: str, base_domain: str) -> bool:
    """Prueft ob ein interner Link fuer Importer-Spot-Daten relevant ist."""
    if not href:
        return False
    parsed = urlparse(href)
    if parsed.scheme and parsed.scheme not in ("http", "https"):
        return False
    path = parsed.path.lower()
    link_domain = parsed.netloc.lower().replace("www.", "")
    if link_domain and link_domain != base_domain:
        return False
    if any(_importer_skip_trifft(s, path) for s in IMPORTER_SKIP_PATTERNS) and not any(
        k in path for k in IMPORTER_SKIP_OVERRIDE_KEYWORDS
    ):
        return False
    return not path.endswith(_STATIC_EXTS)


def _score_importer_link(href: str, text: str = "", context: str = "") -> int:
    """Bewertet einen Link nach Relevanz fuer Importer-Spot-Daten."""
    score = 0
    # AENDERUNG [25.08.2026]: Pfad statt vollstaendiger URL — siehe _importer_pfad.
    combined = f"{_importer_pfad(href)} {text} {context}".lower()
    for kw in IMPORTER_RELEVANT_KEYWORDS:
        if kw in combined:
            score += 10
    # Die PDF-Pruefung braucht die vollstaendige URL.
    if _url_path_is_pdf(href):
        score += 15
    if re.search(r"spot|offering|angebot", combined):
        score += 20
    if re.search(r"current|aktuell|available", combined):
        score += 5
    return score


# AENDERUNG [25.08.2026]: F-24 des Fix-Plans — Alias auf die gemeinsame
# Funktion in helpers. Die hiesige Variante nutzte zwar die SLD, scheiterte
# aber an Schemata ('https://foo.de' -> 'Https://Foo') und an mehrteiligen
# TLDs ('example.co.uk' -> 'Co').
def domain_to_importer_name(domain: str) -> str:
    """Konvertiert Domain zu lesbarem Importer-Namen."""
    from helpers import domain_to_display_name

    return domain_to_display_name(domain)


def _importer_lot_to_dict(
    lot: ImporterLot, url: str, importer_name: str, page_year: int | None = None
) -> dict:
    """Konvertiert ImporterLot-Pydantic-Modell zu Dict fuer die DB."""
    # region + cooperative separat
    from text_utils import split_region_cooperative

    r_val = lot.region
    c_val = lot.cooperative
    # Legacy-Feld splitten falls LLM noch region_cooperative liefert
    if not r_val and lot.region_cooperative:
        r_val, c_val = split_region_cooperative(lot.region_cooperative)
    rc_compat = f"{r_val}, {c_val}" if r_val and c_val else (r_val or c_val)
    return {
        "importer_name": importer_name,
        "coffee_name": lot.coffee_name,
        "origin": lot.origin_country,
        "region_cooperative": rc_compat,
        "region": r_val,
        "cooperative": c_val,
        "lot_number": lot.lot_number,
        "warehouse_location": lot.warehouse_location,
        "stock_available": lot.stock_available,
        "volume_kg": lot.volume_kg,
        "volume_sacks": lot.volume_sacks,
        "ico_number": lot.ico_number,
        "source_url": url,
        "source_type": "pdf" if _url_path_is_pdf(url) else "html",
        "project_name": lot.project_name,
        "certification_id": lot.certification_id,
        "organic_status": lot.organic_status,
        "altitude_masl": lot.altitude_masl,
    }




# AENDERUNG [19.09.2026]: BH-07 des Fix-Plans vom 19.09.2026.
# Root Cause: Die Bilderkennung (llm_vision) liefert Lots immer im
# Roaster-Format (origin_country, roaster_name). _parse_crawl_result haengte
# sie unveraendert an die Importer-Lots an, und save_importer_lots las
# "origin" — das Herkunftsland ging verloren. Beleg: 1210 von 1210
# Importer-Lots mit source_type='llm' hatten origin = NULL.
_IMPORTER_SPALTEN = (
    "coffee_name", "region_cooperative", "region", "cooperative", "lot_number",
    "warehouse_location", "stock_available", "volume_kg", "volume_sacks",
    "ico_number", "source_url", "source_type", "project_name",
    "certification_id", "organic_status", "altitude_masl",
)


def _vision_lot_zu_importer_dict(lot: dict, importer_name: str) -> dict:
    """Wandelt ein Vision-Lot (Roaster-Format) in das Importer-Format um.

    Liefert dieselben Schluessel wie _importer_lot_to_dict. Felder ohne
    Spalte in importer_lot_raw (price_fob, report_year, roaster_name …)
    fallen weg. source_type bleibt, wie die Bilderkennung es gesetzt hat —
    so bleibt erkennbar, dass das Lot aus einem Bild stammt.
    """
    umgewandelt = {spalte: lot.get(spalte) for spalte in _IMPORTER_SPALTEN}
    umgewandelt["importer_name"] = importer_name
    umgewandelt["origin"] = lot.get("origin_country")
    return umgewandelt
