"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Statische Lookup-Daten fuer CSCTS — DOMAIN_BLOCKLIST, COUNTRY_MAP,
              Producer-Kanonisierung und OpenRouter-Modellkatalog.
              Aus helpers.py ausgelagert (500-Zeilen-Regel); helpers.py
              re-exportiert die Namen fuer bestehende Importe.
"""
# AENDERUNG 10.06.2026: Neue Datei — reine Daten, keine Logik.

# ── Domain blocklist (SSOT — single source) ──────────────────────────────────
# Known non-roaster domains that should never be crawled or adopted from search.
# Used by both llm_scraper (crawl filtering) and routes_domain (search filtering).

DOMAIN_BLOCKLIST = frozenset({
    "en.wikipedia.org",
    "de.wikipedia.org",
    "fr.wikipedia.org",
    "sprudge.com",
    "coffeeabout.com",
    "intelligence.coffee",
    "dallacorte.com",
    "clivecoffee.com",
    "reddit.com",
    "marketdataforecast.com",
    "cbi.eu",
    "docplayer.org",
    "essfeed.com",
    "perfectdailygrind.com",
    "baristamagazine.com",
    "roastmagazine.com",
    "worldcoffeeresearch.org",
    "ico.org",
    "scanews.coffee",
    "cafeimports.com",  # importer, not roaster
    "royalcoffee.com",  # importer, not roaster
    "volcancafe.com",  # importer, not roaster
    "amazon.com",
    "ebay.com",
    "etsy.com",
    "yelp.com",
    "tripadvisor.com",
    "trustpilot.com",
    "facebook.com",
    "instagram.com",
    "twitter.com",
    "linkedin.com",
    "youtube.com",
    "tiktok.com",
    "pinterest.com",
})


# ── Country normalization map (F-13) ─────────────────────────────────────────

COUNTRY_MAP = {
    # German
    # AENDERUNG 10.06.2026: Schluessel die identisch in der englischen Sektion
    # vorkommen (guatemala, peru, ...) entfernt — doppelte Dict-Keys (ruff F601)
    "deutschland": "Germany",
    "aethiopien": "Ethiopia",
    "kolumbien": "Colombia",
    "brasilien": "Brazil",
    "kenia": "Kenya",
    "mexiko": "Mexico",
    "tansania": "Tanzania",
    "indien": "India",
    "indonesien": "Indonesia",
    "ruanda": "Rwanda",
    "jamaika": "Jamaica",
    "dominikanische republik": "Dominican Republic",
    "bolivien": "Bolivia",
    "kongo": "Congo",
    # ISO codes
    "de": "Germany",
    "et": "Ethiopia",
    "co": "Colombia",
    "br": "Brazil",
    "ke": "Kenya",
    "gt": "Guatemala",
    "cr": "Costa Rica",
    "hn": "Honduras",
    "pe": "Peru",
    "mx": "Mexico",
    "tz": "Tanzania",
    "ug": "Uganda",
    "in": "India",
    "id": "Indonesia",
    "vn": "Vietnam",
    "rw": "Rwanda",
    "bi": "Burundi",
    "ni": "Nicaragua",
    "sv": "El Salvador",
    "pa": "Panama",
    "jm": "Jamaica",
    "do": "Dominican Republic",
    "ec": "Ecuador",
    "bo": "Bolivia",
    "cd": "Congo",
    # English variants
    "ethiopia": "Ethiopia",
    "colombia": "Colombia",
    "brazil": "Brazil",
    "brasil": "Brazil",
    "kenya": "Kenya",
    "guatemala": "Guatemala",
    "costa rica": "Costa Rica",
    "honduras": "Honduras",
    "peru": "Peru",
    "mexico": "Mexico",
    "tanzania": "Tanzania",
    "uganda": "Uganda",
    "india": "India",
    "indonesia": "Indonesia",
    "vietnam": "Vietnam",
    "rwanda": "Rwanda",
    "burundi": "Burundi",
    "nicaragua": "Nicaragua",
    "el salvador": "El Salvador",
    "panama": "Panama",
    "jamaica": "Jamaica",
    "dominican republic": "Dominican Republic",
    "ecuador": "Ecuador",
    "bolivia": "Bolivia",
    "congo": "DR Congo",
    "dr congo": "DR Congo",
    "democratic republic of the congo": "DR Congo",
    "drc": "DR Congo",
    "germany": "Germany",
    "yemen": "Yemen",
    "laos": "Laos",
    "myanmar": "Myanmar",
    "thailand": "Thailand",
    "china": "China",
    "philippines": "Philippines",
    "australia": "Australia",
    "papua new guinea": "Papua New Guinea",
    "png": "Papua New Guinea",
    "timor-leste": "Timor-Leste",
    "east timor": "Timor-Leste",
    "timor leste": "Timor-Leste",
    # AENDERUNG 10.06.2026: Zielland-Varianten fuer Trade-Data-Enrichment —
    # Comtrade/Trase/CECAFE benennen Konsumlaender unterschiedlich
    # (z.B. 'United States' vs 'USA', 'Russian Federation' vs 'Russia').
    "united states": "USA",
    "united states of america": "USA",
    "usa": "USA",
    "russian federation": "Russia",
    "russia": "Russia",
    "rep. of korea": "South Korea",
    "republic of korea": "South Korea",
    "korea, rep.": "South Korea",
    "south korea": "South Korea",
    "tuerkiye": "Turkey",
    "turkiye": "Turkey",
    "türkiye": "Turkey",
    "turkey": "Turkey",
    "viet nam": "Vietnam",
    "czechia": "Czech Republic",
    "czech republic": "Czech Republic",
    "netherlands (kingdom of the)": "Netherlands",
    "netherlands": "Netherlands",
    "china, hong kong sar": "Hong Kong",
    "hong kong": "Hong Kong",
    "united kingdom": "United Kingdom",
    "great britain": "United Kingdom",
    "uk": "United Kingdom",
}


# AENDERUNG [19.09.2026]: BH-28 des Fix-Plans vom 19.09.2026 — Schreibweisen
# aus CECAFE (portugiesisch), UN Comtrade und den Lot-Daten, die bisher als
# eigene Laender zaehlten. Erhoben am 19.09.2026 aus allen Laenderspalten der
# Datenbank (270 verschiedene Namen, rund 50 Doppelungen).
COUNTRY_MAP.update({
    # UN Comtrade
    "united rep. of tanzania": "Tanzania",
    "bolivia (plurinational state of)": "Bolivia",
    "dominican rep.": "Dominican Republic",
    "central african rep.": "Central African Republic",
    "dem. rep. of the congo": "DR Congo",
    "dem. people's rep. of korea": "North Korea",
    "lao people's dem. rep.": "Laos",
    "rep. of moldova": "Moldova",
    "china, macao sar": "Macau",
    "macao": "Macau",
    "china (hong kong)": "Hong Kong",
    "china (mainland)": "China",
    "state of palestine": "Palestine",
    "cote d'ivoire": "Ivory Coast",
    "côte d'ivoire": "Ivory Coast",
    "trinidad and tobago": "Trinidad and Tobago",
    "swaziland": "Eswatini",
    # CECAFE (portugiesisch)
    "afeganistao": "Afghanistan",
    "azerbaidjao": "Azerbaijan",
    "barein": "Bahrain",
    "bielo-russia": "Belarus",
    "bosnia herzegovina": "Bosnia-Herzegovina",
    "cabo verde": "Cape Verde",
    "camboja": "Cambodia",
    "chipre": "Cyprus",
    "costa do marfim": "Ivory Coast",
    "croacia": "Croatia",
    "djibuti": "Djibouti",
    "emir.arabes unidos": "United Arab Emirates",
    "gabao": "Gabon",
    "gana": "Ghana",
    "guiana": "Guyana",
    "islandia": "Iceland",
    "kuweit": "Kuwait",
    "letonia (latvia)": "Latvia",
    "libia": "Libya",
    "luxemburgo": "Luxembourg",
    "maldivas": "Maldives",
    "mauricio": "Mauritius",
    "myanmar (birmania)": "Myanmar",
    "palestina": "Palestine",
    "paquistao": "Pakistan",
    "quenia": "Kenya",
    "rep. dominicana": "Dominican Republic",
    "republ. tcheca": "Czech Republic",
    "ruanda": "Rwanda",
    "servia": "Serbia",
    "singapura": "Singapore",
    "tanzânia": "Tanzania",
    "uzbequistao": "Uzbekistan",
    # Anbauregionen, die in Spot-Listen als Herkunft stehen
    "sumatra": "Indonesia",
    "java": "Indonesia",
    "sulawesi": "Indonesia",
})


# ── Canonical producer names ─────────────────────────────────────────────────
# Map OCR/accent variants → canonical form.
# Built from actual data analysis — covers repeated OCR errors from vision extraction.

_PRODUCER_CANONICAL: dict[str, str] = {
    # Elías Roa variants
    "elias roa": "Elias Roa",
    "elías roa": "Elias Roa",
    # Moisés Herrera variants (many OCR errors on the surname)
    "moises herrera & marysabel caballero": "Moises Herrera & Marysabel Caballero",
    "moisés herrera & marysabel caballero": "Moises Herrera & Marysabel Caballero",
    "moisés herrera & mariscalyelllo caballero": "Moises Herrera & Marysabel Caballero",
    "moises herrera & mariscalyelllo caballero": "Moises Herrera & Marysabel Caballero",
    "moses herrera & marysabel caballero": "Moises Herrera & Marysabel Caballero",
    "molsera herrera & marysabel caballero": "Moises Herrera & Marysabel Caballero",
    # Moisés Herrera reversed / further OCR variants
    "moses herrera & maryabel caballero": "Moises Herrera & Marysabel Caballero",
    "marysabel caballero and moises herrera": "Moises Herrera & Marysabel Caballero",
    # Jobneel Caceres variants (heavy OCR corruption on first name)
    "jobneel caceres dios": "Jobneel Caceres Dios",
    "jobeel caceres dios": "Jobneel Caceres Dios",
    "johneel caceres dios": "Jobneel Caceres Dios",
    "jobneel cacee dios": "Jobneel Caceres Dios",
    "jaminei caceres dios": "Jobneel Caceres Dios",
    "santa barbara joneel caceres dios": "Jobneel Caceres Dios",
    # John Banana Cabrera variants
    "john banana cabrera dios": "John Banana Cabrera Dios",
    # Coop-smallholder farms variants
    "coop-smallholder farms kenya": "Coop-smallholder farms",
    "coop-smallholder farms ethiopia": "Coop-smallholder farms",
    "coop - smallholder farms": "Coop-smallholder farms",
    "coop-smalholder farms": "Coop-smallholder farms",
    # Negussie Tadesse variants (OCR on vowels + region prefix)
    "negussie tadesse": "Negussie Tadesse",
    "neguissie tadesse": "Negussie Tadesse",
    "negussie tadessie": "Negussie Tadesse",
    "kaffa negussie tadesse": "Negussie Tadesse",
    # Khalid Shifa variants (region prefix + OCR corruption)
    "khalid shifa": "Khalid Shifa",
    "goma, jimma khanf shifa": "Khalid Shifa",
    "goma, jimma, khaid shifa": "Khalid Shifa",
    # Gilberto Barahona variants (OCR drops 'ha')
    "gilberto barahona": "Gilberto Barahona",
    "gilberto barona": "Gilberto Barahona",
    # Diego Barona / Barahona — OCR inconsistency, Barona more frequent
    "diego barona": "Diego Barona",
    "diego barahona": "Diego Barona",
}


# ── OpenRouter model catalog ─────────────────────────────────────────────────
# Curated list of free and recommended OpenRouter models for coffee lot extraction.
# Verified 2026-03-06 via OpenRouter /api/v1/models (pricing.prompt=0 AND pricing.completion=0).

# AENDERUNG [26.08.2026]: Katalog gegen OpenRouter abgeglichen und erneuert.
# Root Cause: Die Liste war seit dem 06.03.2026 unveraendert. Bei der Pruefung
# am 26.08.2026 existierten ELF der neunzehn Eintraege bei OpenRouter nicht
# mehr — saemtlich :free-Varianten, die der Anbieter zurueckgezogen hat.
# Das Auswahlmenue der Oberflaeche bietet diese Liste unveraendert an. Wer dort
# ein Modell waehlt, waehlt also womoeglich ein totes: genau so wurde
# llm_model am 26.08.2026 auf 'openai/gpt-oss-120b:free' gestellt (es gibt nur
# noch die kostenpflichtige Variante ohne :free), und jeder folgende Aufruf
# waere gescheitert.
# Alle Angaben stammen aus /api/v1/models und sind zum 26.08.2026 geprueft:
# Kennung, Anzeigename, Kontextgroesse und ob das Modell wirklich gratis ist.
# Gegen erneutes Veralten hilft GET /api/settings/models/check — der Endpoint
# vergleicht diesen Katalog live gegen OpenRouter.
OPENROUTER_MODELS = [
    # ── Kostenlos ────────────────────────────────────────────────────────────
    {"id": "minimax/minimax-m3:free",
     "name": "MiniMax: MiniMax M3 (free)", "free": True, "ctx": 1048576},
    {"id": "nvidia/nemotron-3.5-lightning:free",
     "name": "NVIDIA: Nemotron 3.5 Lightning (free)", "free": True, "ctx": 1000000},
    {"id": "nvidia/nemotron-3-ultra-550b-a55b:free",
     "name": "NVIDIA: Nemotron 3 Ultra (free)", "free": True, "ctx": 1000000},
    {"id": "thinkingmachines/inkling:free",
     "name": "Thinking Machines: Inkling (free)", "free": True, "ctx": 1048576},
    {"id": "dots-studio/dots-3-note-preview:free",
     "name": "Dots Studio: Dots3-Note Preview (free)", "free": True, "ctx": 512000},
    {"id": "google/gemma-4-31b-it:free",
     "name": "Google: Gemma 4 31B (free)", "free": True, "ctx": 262144},
    {"id": "nvidia/nemotron-3-super-120b-a12b:free",
     "name": "NVIDIA: Nemotron 3 Super (free)", "free": True, "ctx": 262144},
    {"id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
     "name": "NVIDIA: Nemotron 3 Nano Omni (free)", "free": True, "ctx": 256000},
    {"id": "z-ai/glm-5.2:free",
     "name": "Z.ai: GLM 5.2 (free)", "free": True, "ctx": 256000},
    # ── Kostenpflichtig ──────────────────────────────────────────────────────
    {"id": "deepseek/deepseek-v4-flash",
     "name": "DeepSeek: DeepSeek V4 Flash 0423", "free": False, "ctx": 1048576},
    {"id": "openai/gpt-5-nano",
     "name": "OpenAI: GPT-5 Nano", "free": False, "ctx": 400000},
    {"id": "openai/gpt-4.1-nano",
     "name": "OpenAI: GPT-4.1 Nano", "free": False, "ctx": 1047576},
    {"id": "openai/gpt-4.1-mini",
     "name": "OpenAI: GPT-4.1 Mini", "free": False, "ctx": 1047576},
    {"id": "google/gemini-2.5-flash-lite",
     "name": "Google: Gemini 2.5 Flash Lite", "free": False, "ctx": 1048576},
    {"id": "google/gemini-2.5-flash",
     "name": "Google: Gemini 2.5 Flash", "free": False, "ctx": 1048576},
    {"id": "anthropic/claude-haiku-4.5",
     "name": "Anthropic: Claude Haiku 4.5", "free": False, "ctx": 200000},
    {"id": "anthropic/claude-sonnet-4.6",
     "name": "Anthropic: Claude Sonnet 4.6", "free": False, "ctx": 1000000},
    # AENDERUNG [02.11.2026]: Modelle fuer Test 2 (Kennungen live gegen
    # /api/v1/models geprueft).
    {"id": "mistralai/mistral-medium-3.1",
     "name": "Mistral: Mistral Medium 3.1", "free": False, "ctx": 131072},
    {"id": "mistralai/mistral-large-4-0",
     "name": "Mistral: Mistral Large 4", "free": False, "ctx": 1048576},
    {"id": "openai/gpt-6-luna",
     "name": "OpenAI: GPT-6 Luna", "free": False, "ctx": 1050000},
    {"id": "openai/gpt-6.1-sol",
     "name": "OpenAI: GPT-6.1 Sol", "free": False, "ctx": 1050000},
    {"id": "x-ai/grok-4.6",
     "name": "SpaceXAI: Grok 4.6", "free": False, "ctx": 500000},
]


# ── UN-Comtrade Reporter-Codes (M49-basiert) ────────────────────────────────
# AENDERUNG 10.06.2026: Trade-Data-Enrichment — Kaffee-Produktionslaender als
# Comtrade-Reporter (Exportseite HS 0901). Werte sind Comtrade-Reporter-Codes
# (M49-Basis, Comtrade-Abweichungen wie Indien=699 bereits beruecksichtigt).
# Zielllaender kommen als partnerDesc-Strings zurueck -> normalize_country().

COUNTRY_M49 = {
    "Brazil": 76,
    "Colombia": 170,
    "Vietnam": 704,
    "Indonesia": 360,
    "Ethiopia": 231,
    "Honduras": 340,
    "India": 699,
    "Uganda": 800,
    "Mexico": 484,
    "Guatemala": 320,
    "Peru": 604,
    "Nicaragua": 558,
    "Costa Rica": 188,
    "Kenya": 404,
    "Tanzania": 834,
    "El Salvador": 222,
    "Ecuador": 218,
    "Rwanda": 646,
    "Burundi": 108,
    "Papua New Guinea": 598,
    "Laos": 418,
    "Thailand": 764,
    "China": 156,
    "Yemen": 887,
    "Panama": 591,
    "Bolivia": 68,
    "DR Congo": 180,
    "Ivory Coast": 384,
    "Cameroon": 120,
    "Madagascar": 450,
    "Malawi": 454,
    "Zambia": 894,
    "Dominican Republic": 214,
    "Haiti": 332,
    "Jamaica": 388,
    "Myanmar": 104,
    "Philippines": 608,
    "Timor-Leste": 626,
}


# ── Verarbeitungsmethoden (SSOT) ──────────────────────────────────────────────
# AENDERUNG [25.08.2026]: F-20 des Fix-Plans — eine Liste statt drei.
# Root Cause: Dasselbe Vokabular wurde an drei Stellen getrennt gepflegt und
# driftete auseinander:
#   llm_validation.KNOWN_PROCESSING_METHODS  (28 Eintraege)
#   lot_validator._VALID_PROCESSING          (19, davon 4 exklusiv)
#   routes_extract._PROCESSING_AS_NAME       (7)
# llm_validation loeschte jeden nicht gelisteten Wert ersatzlos — ohne Flag,
# ohne Log, ohne Zaehler. Damit gingen gaengige Methoden verloren
# ('Wet-Hulled' fehlte wegen des Bindestrichs, 'Double Fermentation',
# 'Thermal Shock', 'Anaerobic Honey'), und die vier nur in lot_validator
# gelisteten Werte konnten dort nie ankommen — deren Pruefung war toter Code.
KNOWN_PROCESSING_METHODS = {
    # Gewaschen
    "washed", "fully washed", "wet process", "wet", "double washed",
    "triple washed", "semi washed", "washed anaerobic",
    # Natural / trocken
    "natural", "dry process", "dry", "sun dried", "unwashed",
    # Honey
    "honey", "honey process", "red honey", "yellow honey", "black honey",
    "white honey", "pulped natural",
    # Fermentation
    "anaerobic", "anaerobic natural", "anaerobic washed",
    "anaerobic fermentation", "anaerobic honey", "double fermentation",
    "extended fermentation", "yeast fermented", "carbonic maceration", "cm",
    "lactic", "lactic process", "thermal shock",
    # Regionale Verfahren
    "wet hulled", "giling basah",
    # Sammelbegriffe
    "experimental",
}

# Schreibvarianten, die auf einen Listeneintrag abgebildet werden. Verhindert,
# dass jede Bindestrich-/Leerzeichen-Variante einen neuen Eintrag erzwingt.
PROCESSING_NORMALIZE_MAP = {
    "fully washed": "Washed",
    "wet process": "Washed",
    "wet processed": "Washed",
    "dry process": "Natural",
    "dry processed": "Natural",
    "unwashed": "Natural",
    "sun dried": "Natural",
}


def normalize_processing_key(wert: str | None) -> str:
    """Vergleichsform einer Verarbeitungsmethode.

    Bindestriche und Unterstriche werden zu Leerzeichen, Mehrfach-Leerzeichen
    zusammengezogen, alles klein. So trifft 'Wet-Hulled' auf 'wet hulled'.
    """
    if not wert:
        return ""
    key = str(wert).strip().lower().replace("-", " ").replace("_", " ")
    return " ".join(key.split())


# AENDERUNG [19.09.2026]: BH-28 — Whitelist fuer die Herkunftspruefung.
# Alles, was normalize_country kennt, plus alle Produktionslaender.
GUELTIGE_LAENDER = frozenset(COUNTRY_MAP.values()) | frozenset(COUNTRY_M49)


# AENDERUNG [19.09.2026]: BH-48 des Fix-Plans vom 19.09.2026 — Sackgewicht je
# Herkunftsland. Bisher galt starr 60 kg (constants.SACK_KG, dort als bewusste
# Vereinfachung dokumentiert). Kolumbianische Saecke wiegen 70 kg, die
# Zentralamerikas, Mexikos, Perus, Ecuadors und Boliviens 69 kg: die Menge lag
# dort 13-14 % zu niedrig (Lauf vom 19.09.2026: 1184 Sackwerte umgerechnet).
# Quelle: ICO / Handelsbrauch der Erzeugerlaender. Laender ohne Eintrag
# behalten 60 kg (Brasilien, Aethiopien, Uganda, Kenia u. a.).
SACKGEWICHT_KG_JE_LAND = {
    "Colombia": 70.0,
    "Mexico": 69.0, "Guatemala": 69.0, "Honduras": 69.0, "El Salvador": 69.0,
    "Nicaragua": 69.0, "Costa Rica": 69.0, "Panama": 69.0,
    "Peru": 69.0, "Ecuador": 69.0, "Bolivia": 69.0,
}
