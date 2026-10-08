"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Nachschlagetabellen der LLM-Validierung — ICO-Formate, bekannte
              Sorten, Aufbereitungen, Siebgroessen, Regionen, JARC-Codes und
              Anbausysteme.
              Aus llm_validation.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# Reine Daten ohne Logik. Sie stehen bewusst NICHT in lookup_data.py: dort
# liegen die Tabellen, die von Crawl und Extraktion gebraucht werden
# (Blocklist, Laendernamen, Modelle), hier die der Lot-Validierung. Beide
# Dateien blieben sonst gemeinsam ueber der Groessengrenze.

import re

from fingerprint_mapping import REGION_TO_COUNTRY

# ── ICO number validation ───────────────────────────────────────────────────
# AENDERUNG [25.08.2026]: F-21 des Fix-Plans — eine Formatdefinition fuer beide
# Verwendungen.
# Root Cause: Es gab zwei unabhaengig gepflegte Muster. ICO_PATTERN kannte drei
# Formate, war aber case-sensitiv ('cm0017' fiel durch), ICO_RE nur das
# klassische. Derselbe Wert lieferte je nach Weg ein anderes Ergebnis: eine
# Nummer wie 'CM0017' wurde von der LLM-Extraktion akzeptiert und gespeichert,
# vom ICO-Tab und vom Scan-Endpoint aber nicht gefunden.
#
# Bewusst bleiben es ZWEI abgeleitete Muster, weil die Aufgaben verschieden
# sind: die Feldpruefung darf grosszuegig sein (der Wert steht bereits in einer
# ico_number-Spalte), die Freitextsuche muss konservativ sein (ein falscher
# Treffer schreibt eine erfundene Nummer in die Datenbank). 'compact' ist
# deshalb von der Freitextsuche ausgenommen: ein Muster ohne Trennzeichen
# traefe in Fliesstext auch Artikelnummern wie 'ABC1234'.
ICO_FORMATS = (
    # (Name, Muster, in Freitext suchen?)
    ("classic", r"\d{1,3}[/-]\d{1,4}[/-]\d{1,5}", True),    # 12/1234/12345
    # AENDERUNG [25.08.2026]: F-21 — optionale fuehrende Ziffern ergaenzt.
    # Dritter Widerspruch derselben Klasse: der Extraktions-Prompt
    # (llm_config.py) UND die Feldbeschreibung im Schema nennen ausdruecklich
    # "alphanumeric codes like 16CM0017" als Beispiel — das alte Muster
    # verlangte aber Buchstaben am Anfang und verwarf genau diese Werte
    # stillschweigend. Das LLM lieferte also korrekt, was der Validator wegwarf.
    ("compact", r"\d{0,3}[A-Z]{2,3}\d{3,}", False),         # CM0017, 16CM0017
    ("mixed", r"[A-Z]{1,3}[/-]\d{2,}", True),               # CO-123
)

_ICO_ALLE = "|".join(muster for _, muster, _ in ICO_FORMATS)
_ICO_FREITEXT = "|".join(m for _, m, freitext in ICO_FORMATS if freitext)

# Feldpruefung: der gesamte Wert muss einem ICO-Format entsprechen.
ICO_PATTERN = re.compile(rf"^({_ICO_ALLE})$", re.IGNORECASE)

# AENDERUNG [19.09.2026]: BH-29 des Fix-Plans vom 19.09.2026 — Werte, die ein
# ICO-Muster nur zufaellig erfuellen.
# Root Cause: \d{1,3}/\d{1,4}/\d{1,5} passt auf Datumsangaben ("Harvest
# 12/05/2024"), die alphanumerischen Muster auf "LOT-118" oder "PB2023"
# (Siebgrad + Jahr). Die ICO-Nummer ist Teil des UNIQUE-Schluessels und das
# staerkste Matching-Signal; eine falsche erzeugt Fehltreffer.
_ICO_LOT_PRAEFIX = re.compile(r"^(LOT|L|NR|NO)[\s/-]", re.IGNORECASE)
_ICO_SIEBGRAD_JAHR = re.compile(r"^(PB|AA|AB)(19[9]\d|20[0-3]\d)$", re.IGNORECASE)


def ist_keine_ico_nummer(wert: str) -> bool:
    """True fuer Datumsangaben, Lotnummern und Siebgrad+Jahr."""
    wert = wert.strip()
    if _ICO_LOT_PRAEFIX.match(wert) or _ICO_SIEBGRAD_JAHR.match(wert):
        return True
    teile = re.split(r"[/-]", wert)
    if len(teile) == 3 and all(t.isdigit() for t in teile):
        a, b, c = teile
        # Tag/Monat bzw. Monat/Tag mit vierstelligem Jahr. Echte ICO-Nummern
        # tragen an zweiter Stelle den (meist vierstelligen) Exporteurcode.
        if len(a) <= 2 and len(b) <= 2 and len(c) == 4 and 1990 <= int(c) <= 2039:
            tag, monat = int(a), int(b)
            return (1 <= tag <= 31 and 1 <= monat <= 12) or (1 <= monat <= 31 and 1 <= tag <= 12)
    return False

# ── Variety lookup table ─────────────────────────────────────────────────────
KNOWN_VARIETIES = {
    "bourbon", "caturra", "catuai", "catimor", "castillo", "colombia",
    "geisha", "gesha", "typica", "sl28", "sl34", "sl14",
    "java", "ruiru", "ruiru 11", "batian", "k7",
    "pacamara", "pacas", "maragogype", "mundo novo", "yellow bourbon",
    "red bourbon", "pink bourbon", "orange bourbon", "laurina",
    "heirloom", "74110", "74112", "74158", "kurume",
    "parainema", "lempira", "obata", "rume sudan", "marsellesa",
    "tabi", "sidra", "wush wush", "dega", "mixed", "various",
    "sarchimor", "villa sarchi", "tekisic", "kent", "s795",
}

# AENDERUNG [19.09.2026]: BH-37 — Sortennamen, die zugleich Land, Insel oder
# Sammelbegriff sind. Sie gelten nur, wenn sie den GANZEN Wert bilden.
SORTEN_NUR_GANZWERT = frozenset({"colombia", "java", "mixed", "various"})

# ── Processing method lookup table ───────────────────────────────────────────
# AENDERUNG [25.08.2026]: F-20 des Fix-Plans — Liste kommt aus lookup_data
# (SSOT). Re-Export, damit bestehende Importe weiter funktionieren.
_MAX_PROCESSING_LEN = 60  # laenger = Navigationstext, kein Verfahren

from lookup_data import (  # noqa: E402
    KNOWN_PROCESSING_METHODS,  # noqa: F401
    )

# ── Screen grade lookup (NOT varieties) ──────────────────────────────────────
KNOWN_SCREEN_GRADES = {
    "aa", "ab", "pb", "c", "e", "tt", "t",          # Kenya / East Africa grades
    "excelso", "supremo", "ep", "ugq",               # Colombia / generic
    "screen 14", "screen 15", "screen 16", "screen 17", "screen 18", "screen 19", "screen 20",
    "scr 14", "scr 15", "scr 16", "scr 17", "scr 18", "scr 19", "scr 20",
    "faq", "faq+",                                     # Fair Average Quality
}

# ── Region lookup (commonly confused with producers) ──────────────────────────
# AENDERUNG 10.06.2026: SSOT-Fix — Regionsliste aus REGION_TO_COUNTRY
# (fingerprint_mapping) abgeleitet statt doppelt gepflegt. Zwei separat
# gepflegte Listen drifteten auseinander.
# Eintraege ohne eindeutige Landeszuordnung in REGION_TO_COUNTRY
_EXTRA_REGIONS = {
    "pital, pital",     # OCR-Variante
    "java", "sumatra",  # Indonesien — Inseln/Sammelbegriffe, kein RTC-Eintrag
    "various regions",  # Generisch
}
KNOWN_COFFEE_REGIONS = set(REGION_TO_COUNTRY.keys()) | _EXTRA_REGIONS

# ── JARC variety codes (LLMs verwechseln diese mit volume/lot numbers) ────────
NUMERIC_VARIETY_CODES = {74110, 74112, 74158, 74165, 74148, 74140}

# ──Cultivation system lookup  ──────────────────────────
KNOWN_CULTIVATION_SYSTEMS = {
    "agroforestry", "shade grown", "shade-grown", "full sun", "monoculture",
    "conventional", "organic farming", "biodynamic farming",
    "permaculture", "polyculture", "intercropping",
    "forest coffee", "wild coffee", "garden coffee",
}
KNOWN_ORGANIC_STATUS = {
    "organic", "certified organic", "conventional", "biodynamic",
    "in conversion", "transitional", "regenerative",
    "demeter", "naturland", "bio", "bio-zertifiziert",
}

# ── ICO number detection (verschoben aus helpers.py) ──────────────────────────
# AENDERUNG [25.08.2026]: F-21 — aus derselben Formatdefinition abgeleitet,
# beschraenkt auf die freitexttauglichen Formate, case-insensitiv.
ICO_RE = re.compile(rf"(?<![\w/-])({_ICO_FREITEXT})(?![\w/-])", re.IGNORECASE)
