"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Erkennung von Nicht-Kaffee-Artikeln — Geraete, Abonnements und
              Probierpakete, die auf Shop-Seiten als Kaffeepartien extrahiert
              werden.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Bewusst NICHT in lookup_data.py: die Datei ist dort ausdruecklich als "reine
# Daten, keine Logik" beschrieben, und die Erkennung braucht ein
# vorkompiliertes Muster. Ausserdem lag lookup_data.py damit bei 511 Zeilen.

import re

# AENDERUNG [26.08.2026]: Erkennung von Nicht-Kaffee-Artikeln.
# Root Cause: Der Qualitaetsfilter beim Speichern liess jeden Datensatz durch,
# der irgendein kennzeichnendes Feld trug — und ein coffee_name genuegt. Auf
# Shop-Startseiten extrahiert das Modell deshalb regelmaessig Ladenartikel als
# Lots.
# Gefunden bei der Pruefung des Crawls vom 25.08.2026 (26 von 1071 Lots):
#   "Timemore Black Mirror Coffee Scale", "Hario V60 Drip Coffee Scale"
#   "Coffee of the Month Subscription", "Free Shipping Sample Pack 3x100g"
#   "The Fermentation Project Tasting Set"
# Das sind Waagen, Abonnements und Probierpakete — keine Kaffeepartien.
#
# Bewusst eng gefasst: nur Begriffe, die einen Artikel eindeutig als Geraet,
# Abo oder Bundle ausweisen. Bezeichnungen wie "Espresso" oder "Blend" stehen
# NICHT auf der Liste — ein Blend kann eine echte, gehandelte Partie sein
# (Quijote Kaffee fuehrt "Blend washed" mit Herkunft, Kooperative und
# FOB-Preis im Transparenzbericht).
# Begriffe, die nur als EIGENSTAENDIGES Wort zaehlen duerfen. Kurz und im
# Zweifel Bestandteil eines Eigennamens: "Mugoyi" enthaelt "mug", "Press" kann
# in einem Farmnamen stehen. Der Plural bleibt zugelassen.
KEIN_KAFFEE_WORTGRENZE = (
    "scale", "grinder", "kettle", "dripper", "tamper", "brewer",
    "mug", "carafe", "hoodie", "sticker", "poster", "voucher",
    "shipping", "thermometer",
)

# Begriffe, die auch INNERHALB eines Wortes zaehlen. Im Deutschen werden
# Zusammensetzungen zusammengeschrieben ("Kaffeemuehle", "Kaffeewaage"), und
# die mehrteiligen englischen Begriffe sind lang genug, dass ein Zufallstreffer
# praktisch ausgeschlossen ist.
KEIN_KAFFEE_TEILWORT = (
    "waage", "muehle", "wasserkocher", "filter paper", "filterpapier",
    "french press", "aeropress", "chemex", "moka pot", "siebtraeger",
    "portafilter", "milk frother", "milchaufschaeumer",
    "tasse", "becher", "kanne", "t-shirt", "tote bag",
    "subscription", "abonnement", "gift card", "geschenkgutschein",
    "gutschein", "sample pack", "probierpaket", "tasting set",
    "verkostungsset",
)

KEIN_KAFFEE_ARTIKEL = KEIN_KAFFEE_WORTGRENZE + KEIN_KAFFEE_TEILWORT

# AENDERUNG [19.09.2026]: BH-34 des Fix-Plans vom 19.09.2026.
# Root Cause: Die Begriffe stehen in Umschrift ("muehle", "siebtraeger"),
# Shopseiten schreiben echte Umlaute ("Kaffeemühle"). Die Zeichenklasse
# [a-zaeoeuess] war zudem nur [a-z] ohne ä/ö/ü/ß. Jetzt wird die Bezeichnung
# vor dem Vergleich umgeschrieben; danach genuegt [a-z].
_UMSCHRIFT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})

_KEIN_KAFFEE_WORT_MUSTER = re.compile(
    r"(?<![a-z])(?:"
    + "|".join(re.escape(b) for b in KEIN_KAFFEE_WORTGRENZE)
    + r")s?(?![a-z])"
)


def ist_kein_kaffee_artikel(bezeichnung: str | None) -> bool:
    """Prueft, ob eine Bezeichnung einen Nicht-Kaffee-Artikel benennt."""
    if not bezeichnung:
        return False
    text = bezeichnung.lower().translate(_UMSCHRIFT)
    if any(begriff in text for begriff in KEIN_KAFFEE_TEILWORT):
        return True
    return bool(_KEIN_KAFFEE_WORT_MUSTER.search(text))
