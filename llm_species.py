"""
Author: rahn
Datum: 10.03.2026
Version: 1.0
Beschreibung: Botanische Artableitung aus Kaffee-Varietaeten. VARIETY_TO_SPECIES-Mapping
              und derive_species()-Funktion fuer Arabica/Robusta/Liberica-Klassifikation.
"""
# Aus llm_validation.py extrahiert (Zeilenbudget-Refactoring)

import re


# ── Variety -> Species Mapping ────────────────────────────────────────────────
# Botanische Ursprungsart aus Varietaet ableiten

VARIETY_TO_SPECIES: dict[str, str] = {
    # Arabica-Varietaeten
    "bourbon": "Arabica", "typica": "Arabica", "caturra": "Arabica",
    "catuai": "Arabica", "sl28": "Arabica", "sl34": "Arabica", "sl14": "Arabica",
    "geisha": "Arabica", "gesha": "Arabica", "pacamara": "Arabica",
    "maragogype": "Arabica", "mundo novo": "Arabica", "yellow bourbon": "Arabica",
    "red bourbon": "Arabica", "pink bourbon": "Arabica", "orange bourbon": "Arabica",
    "java": "Arabica", "villa sarchi": "Arabica", "villalobos": "Arabica",
    "pacas": "Arabica", "pache": "Arabica", "tekisic": "Arabica",
    "parainema": "Arabica", "lempira": "Arabica", "marsellesa": "Arabica",
    "obata": "Arabica", "arara": "Arabica", "laurina": "Arabica",
    "mokka": "Arabica", "tabi": "Arabica", "sidra": "Arabica",
    "castillo": "Arabica", "colombia": "Arabica", "timor hybrid": "Arabica",
    "sarchimor": "Arabica", "catimor": "Arabica", "ruiru 11": "Arabica",
    "ruiru": "Arabica", "batian": "Arabica", "k7": "Arabica", "kent": "Arabica",
    "s795": "Arabica", "blue mountain": "Arabica", "kona": "Arabica",
    "maracatu": "Arabica", "wush wush": "Arabica", "rume sudan": "Arabica",
    "heirloom": "Arabica", "ethiopian heirloom": "Arabica",
    "74110": "Arabica", "74112": "Arabica", "74158": "Arabica", "74165": "Arabica",
    "74148": "Arabica", "74140": "Arabica", "kurume": "Arabica",
    "dega": "Arabica", "wolisho": "Arabica", "arabica": "Arabica",
    "arabica washed": "Arabica", "yellow caturra": "Arabica",
    "variedad colombia": "Arabica", "java especial": "Arabica",
    "casiopeia": "Arabica", "gayo": "Arabica", "etiope hambar": "Arabica",
    # Robusta (Coffea canephora) + Liberica
    "robusta": "Robusta", "canephora": "Robusta", "robusta washed": "Robusta",
    "conilon": "Robusta", "nganda": "Robusta", "erecta": "Robusta",
    "liberica": "Liberica", "excelsa": "Liberica",
}


def derive_species(variety: str | None) -> str | None:
    """Leitet die botanische Ursprungsart aus der Varietaet ab.

    Bei Multi-Varietaet (z.B. 'Bourbon, Caturra') wird die erste
    erkannte Art zurueckgegeben. Unbekannte Varietaeten -> None.
    """
    if not variety:
        return None
    # Trennzeichen normalisieren: Komma, Plus, Ampersand, Slash
    parts = re.split(r"[,+&/]", variety)
    for part in parts:
        key = part.strip().lower()
        if key in VARIETY_TO_SPECIES:
            return VARIETY_TO_SPECIES[key]
    return None
