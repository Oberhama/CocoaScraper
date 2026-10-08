"""
Author: rahn
Datum: 05.05.2026
Version: 1.1
Beschreibung: Regelbasierte Plausibilitaetsvalidierung fuer roaster_lot_clean.
              Prueft alle relevanten Spalten, erkennt Einheitenfehler und
              Feldverwechslungen, gibt validation_flags (JSON-Liste) zurueck.
"""

import datetime

# AENDERUNG [25.08.2026]: F-19 des Fix-Plans — Widerspruch Land/Region
# sichtbar machen. fingerprint_mapping importiert nur logging/re/thefuzz,
# es entsteht also kein Importzyklus.
from fingerprint_mapping import REGION_TO_COUNTRY, region_ist_eindeutig
from helpers import normalize_country
from lookup_data import (
    GUELTIGE_LAENDER,
    KNOWN_PROCESSING_METHODS,
    PROCESSING_NORMALIZE_MAP,
    normalize_processing_key,
)

# ── Laender: Hoehenspannen (Meter ueber NN) ──────────────────────────────────
# Quelle: SCA Green Coffee Classification, ICO country profiles
ALTITUDE_RANGES: dict[str, tuple[int, int]] = {
    "Ethiopia": (1200, 2500), "Kenya": (1400, 2300), "Tanzania": (1200, 2100),
    "Uganda": (1200, 2200), "Rwanda": (1500, 2200), "Burundi": (1400, 2100),
    "DR Congo": (1200, 2000), "Cameroon": (900, 1800), "Ivory Coast": (200, 800),
    "Guatemala": (1200, 2200), "Honduras": (1100, 1800), "Costa Rica": (1200, 1900),
    "El Salvador": (900, 1700), "Nicaragua": (900, 1700), "Panama": (1200, 1900),
    "Mexico": (900, 2200),
    "Jamaica": (900, 1500), "Haiti": (300, 1500), "Cuba": (300, 900),
    "Dominican Republic": (300, 1400), "Puerto Rico": (300, 900),
    "Colombia": (1200, 2200), "Brazil": (600, 1800), "Peru": (1200, 2200),
    "Bolivia": (1000, 2000), "Ecuador": (1000, 2000), "Venezuela": (900, 2000),
    "Indonesia": (700, 1700), "Papua New Guinea": (1200, 2000),
    "Vietnam": (300, 1600), "India": (600, 1800), "Yemen": (1500, 2500),
    "Timor-Leste": (800, 1800), "Philippines": (500, 1800),
    "Myanmar": (1000, 1800), "Laos": (800, 1500), "China": (1000, 2000),
    "Thailand": (800, 1500),
}

_FEET_TO_M = 0.3048
_GLOBAL_MIN = 200
_GLOBAL_MAX = 2600

# AENDERUNG [25.08.2026]: F-23 des Fix-Plans — Schwelle fuer die
# Fuss-Umrechnung. Oberhalb dieses Werts kann es sich nicht mehr um Meter
# handeln (die hoechsten dokumentierten Kaffee-Anbaulagen liegen bei rund
# 2600 m; llm_validation._normalize_altitude zieht dieselbe Grenze).
# Zwischen Landesobergrenze und dieser Schwelle wird nur noch geflaggt.
_FEET_SCHWELLE = 3500

# ── Preis- und Mengengrenzen (SSOT) ──────────────────────────────────────────
# AENDERUNG [25.08.2026]: F-15 des Fix-Plans — Grenzwerte an EINER Stelle.
# Root Cause: Drei Stellen definierten drei verschiedene Bereiche.
#   llm_validation.py:447  0.25 <= price <= 30.0  -> Wert wurde KOMMENTARLOS
#                          verworfen (kein Flag, kein Log, kein Zaehler)
#   lot_validator.py:167   price > 50             -> nur Flag
#   llm_config.py:217      Prompt "0.50 bis 30.00"
# Der strengste griff zuerst und loeschte ersatzlos: ein realer FOB-Preis von
# 34 USD/kg (Geisha-Auktionslose liegen regelmaessig darueber) verschwand
# spurlos, der Lot erschien mit leerer Preisspalte. Die 50er-Schranke hier
# konnte dadurch fuer LLM-Lots nie ausloesen — toter Code.
# Das verstiess gegen die Projektregel "versteckte Fallback-Werte sind
# VERBOTEN". Jetzt gilt: nur offensichtlicher Unsinn (<= 0, nicht endlich)
# wird verworfen, alles andere wird uebernommen und ueber ein Flag bewertet.
PRICE_MIN = 0.25          # darunter: Flag price_suspicious (zu niedrig)
PRICE_MAX = 50.0          # darueber: Flag price_suspicious (zu hoch)
VOLUME_MAX = 100_000.0    # darueber: Flag volume_suspicious


# AENDERUNG 05.05.2026: Aktuelles Jahr zur Laufzeit berechnen, nicht beim Import.
def _current_year() -> int:
    return datetime.date.today().year

# ── Herkunftsland: ungueltige Werte ──────────────────────────────────────────
_NOT_A_COUNTRY = {
    "decaf", "natural", "washed", "honey", "wet hulled", "pulped natural",
    "anaerobic", "blend", "various", "mixed", "unknown", "organic", "bio",
    "single origin", "single origin coffee", "specialty", "espresso",
    "swiss water", "swiss water process",
}

# ── Varietaet: Fehlklassifizierungen ─────────────────────────────────────────
_SPECIES_AS_VARIETY = {
    "arabica", "robusta", "liberica", "excelsa",
    "coffea arabica", "coffea robusta", "coffea liberica",
}
_PROCESSING_TERMS = {
    "washed", "natural", "honey", "anaerobic", "pulped", "wet hulled",
    "fermented", "dry process", "wet process",
}
_GRADE_AS_VARIETY = {
    "peaberry", "pea berry", "un-graded", "ungraded",
    "grade a", "grade b", "grade 1", "grade 2", "aa", "ab", "c grade",
    "specialty", "commercial grade",
}
# Regionsnamen die haeufig faelschlich als Varietaet erscheinen
# AENDERUNG 10.06.2026: doppelter "harrar"-Eintrag entfernt
_REGION_AS_VARIETY = {
    "gayo", "sidamo", "yirgacheffe", "harrar", "limu", "guji",
    "gedeo", "jimma", "kaffa", "bale", "bench",
}

# ── Verarbeitungsmethode: normalisieren ───────────────────────────────────────
# AENDERUNG [25.08.2026]: F-20 — Normalisierungs-Map aus lookup_data (SSOT).
# 'sun-dried' entfaellt hier: normalize_processing_key macht daraus
# 'sun dried' und trifft damit denselben Eintrag.
_PROCESSING_NORMALIZE = PROCESSING_NORMALIZE_MAP
# AENDERUNG [25.08.2026]: F-20 des Fix-Plans — Liste kommt aus lookup_data
# (SSOT). Die vier hier frueher exklusiv gefuehrten Werte ('double washed',
# 'triple washed', 'extended fermentation', 'thermal shock') konnten nie
# ankommen, weil llm_validation sie vorher geloescht hat — die Pruefung war
# fuer LLM-Lots toter Code.
_VALID_PROCESSING = KNOWN_PROCESSING_METHODS


# AENDERUNG [25.08.2026]: F-15 — alle Felder mit Default None. Jedes Feld wird
# intern ohnehin auf None geprueft, und alle Aufrufer uebergeben Keywords.
# Erlaubt gezielte Teilpruefungen (z.B. nur den Preis) ohne Dummy-Werte.
def validate_lot(
    origin_country: str | None = None,
    altitude_masl: float | None = None,
    volume_kg: float | None = None,
    price_fob: float | None = None,
    variety: str | None = None,
    processing_method: str | None = None,
    report_year=None,
    region: str | None = None,
) -> tuple[dict, list[str]]:
    """Prueft alle relevanten Lot-Felder auf Plausibilitaet.

    Gibt zurueck:
      corrections  — Dict mit korrigierten Werten (nur geaenderte Keys)
      flags        — Liste kurzer Beschreibungsstrings fuer jedes Problem
    """
    corrections: dict = {}
    flags: list[str] = []

    # ── Herkunftsland ─────────────────────────────────────────────────────────
    if origin_country:
        origin_lower = origin_country.strip().lower()
        if origin_lower in _NOT_A_COUNTRY:
            flags.append(f"origin_invalid:not_a_country:{origin_country}")
            corrections["origin_country"] = None
            origin_country = None
        elif ";" in origin_country or " and " in origin_lower or " / " in origin_country:
            flags.append(f"origin_multi_country:{origin_country}")
        # AENDERUNG [19.09.2026]: BH-28 — unbekannte Herkunft sichtbar machen
        # (in raw stand etwa "Duromina", eine Waschstation). Nur ein Flag,
        # keine Korrektur: der Name koennte ein Land sein, das die Tabelle
        # noch nicht kennt.
        elif normalize_country(origin_country.strip()) not in GUELTIGE_LAENDER:
            flags.append(f"origin_unknown:{origin_country}")

    # ── Anbauhoehe ────────────────────────────────────────────────────────────
    if altitude_masl is not None:
        try:
            alt = float(altitude_masl)
        except (ValueError, TypeError):
            flags.append("altitude_invalid:not_a_number")
            corrections["altitude_masl"] = None
            alt = None

        if alt is not None:
            country = (origin_country or "").strip()
            lo, hi = ALTITUDE_RANGES.get(country, (_GLOBAL_MIN, _GLOBAL_MAX))
            # AENDERUNG [25.08.2026]: F-23 des Fix-Plans — Werte nicht mehr
            # zerstoeren.
            # Root Cause 1 (Werteverlust): Lag ein Wert ueber der Landesgrenze,
            # wurde eine Fuss-Umrechnung versucht; passte auch die nicht,
            # wurde der Wert auf NULL gesetzt. Ein realer aethiopischer Lot aus
            # 2600 m (Tabelle: 1200-2500) verschwand damit aus der
            # Clean-Tabelle — und die LLM-Korrektur konnte ihn danach nicht
            # mehr pruefen, weil der Ausgangswert weg war.
            # Root Cause 2 (Werteverfaelschung): Fuer Laender ohne Eintrag galt
            # die globale Spanne 200-2600. Ein realer Wert von 2800 m ergab
            # umgerechnet 853 m, lag damit im Bereich und wurde stillschweigend
            # auf 853 geaendert — obwohl nichts darauf hindeutete, dass die
            # Quelle Fuss verwendet.
            # Neu: umgerechnet wird nur noch bei Werten oberhalb jeder realen
            # Kaffee-Anbauhoehe; dazwischen wird ausschliesslich geflaggt.
            if alt > _FEET_SCHWELLE:
                converted = round(alt * _FEET_TO_M)
                # Die Frage "ist das eine Fuss-Angabe?" wird bewusst gegen die
                # GLOBALE Spanne geprueft, nicht gegen die des Landes: ob eine
                # Einheit verwechselt wurde, haengt nicht davon ab, wie eng die
                # Laenderspanne in der Tabelle gefasst ist. Passt der Wert
                # danach nicht zum Land, wird das zusaetzlich geflaggt.
                if _GLOBAL_MIN <= converted <= _GLOBAL_MAX:
                    flags.append(f"altitude_unit_corrected:feet_to_m:{int(alt)}->{converted}")
                    corrections["altitude_masl"] = float(converted)
                    if not (lo <= converted <= hi):
                        flags.append(
                            f"altitude_out_of_range:{converted}m_for_{country or 'unknown'}"
                            f"_(expected_{lo}-{hi}m)"
                        )
                else:
                    flags.append(
                        f"altitude_out_of_range:{int(alt)}m_for_{country or 'unknown'}"
                        f"_(expected_{lo}-{hi}m)"
                    )
            elif alt > hi:
                # Ueber der Landesgrenze, aber plausibel als Meter-Angabe:
                # markieren, nicht anfassen.
                flags.append(
                    f"altitude_out_of_range:{int(alt)}m_for_{country or 'unknown'}"
                    f"_(expected_{lo}-{hi}m)"
                )
            elif alt < lo:
                flags.append(
                    f"altitude_too_low:{int(alt)}m_for_{country or 'unknown'}"
                    f"_(expected_{lo}-{hi}m)"
                )

    # ── Volumen ───────────────────────────────────────────────────────────────
    if volume_kg is not None:
        try:
            vol = float(volume_kg)
            if vol <= 0:
                flags.append(f"volume_invalid:non_positive:{vol}")
                corrections["volume_kg"] = None
            elif vol > VOLUME_MAX:
                flags.append(f"volume_suspicious:very_large:{vol}kg")
        except (ValueError, TypeError):
            flags.append("volume_invalid:not_a_number")
            corrections["volume_kg"] = None

    # ── Preis FOB ─────────────────────────────────────────────────────────────
    if price_fob is not None:
        try:
            price = float(price_fob)
            if price <= 0:
                flags.append(f"price_invalid:non_positive:{price}")
                corrections["price_fob"] = None
            elif price > PRICE_MAX:
                flags.append(f"price_suspicious:very_high:{price}_per_kg")
            # AENDERUNG [25.08.2026]: F-15 — untere Schranke flaggen statt
            # den Wert (wie bisher in llm_validation) stillschweigend zu
            # loeschen. Ein zu niedriger Preis ist oft ein Einheitenfehler
            # (US-Cents/lb statt USD/kg) und damit korrigierbar.
            elif price < PRICE_MIN:
                flags.append(f"price_suspicious:very_low:{price}_per_kg")
        except (ValueError, TypeError):
            flags.append("price_invalid:not_a_number")
            corrections["price_fob"] = None

    # ── Widerspruch zwischen Herkunftsland und Region ─────────────────────────
    # AENDERUNG [25.08.2026]: F-19 des Fix-Plans. Frueher ueberschrieb
    # llm_validation das Land stillschweigend mit dem Tabellenwert. Jetzt
    # behaelt die Quelle recht und der Widerspruch wird geflaggt — der
    # LLM-Korrektur-Pass entscheidet dann mit Blick auf das Quelldokument.
    # AENDERUNG [19.09.2026]: BH-33 — mehrdeutige Regionen ("La Paz",
    # "San Marcos") belegen kein Land; ohne diese Pruefung bekam Bolivien/
    # La Paz einen Widerspruch, den der Korrektur-Pass nach Honduras aufloeste.
    if origin_country and region and region_ist_eindeutig(region):
        abgeleitet = REGION_TO_COUNTRY.get(region.strip().lower())
        if abgeleitet and abgeleitet != origin_country.strip():
            flags.append(
                f"country_region_mismatch:{origin_country.strip()}:{region.strip()}"
            )

    # ── Sorte (Varietaet) ─────────────────────────────────────────────────────
    if variety:
        v = variety.strip()
        v_lower = v.lower()
        if v_lower in _SPECIES_AS_VARIETY:
            # Artname statt Sorte — redundant mit species-Spalte
            flags.append(f"variety_is_species:{v}")
            corrections["variety"] = None
        elif any(t in v_lower for t in _PROCESSING_TERMS):
            # Verarbeitungsmethode im Sortenfeld
            flags.append(f"variety_contains_processing:{v}")
            corrections["variety"] = None
        elif v_lower in _GRADE_AS_VARIETY:
            # Qualitaetsklasse statt Sorte
            flags.append(f"variety_is_grade:{v}")
            corrections["variety"] = None
        elif v_lower in _REGION_AS_VARIETY:
            # Regionsname statt Sorte
            flags.append(f"variety_maybe_region:{v}")

    # ── Verarbeitungsmethode ──────────────────────────────────────────────────
    if processing_method:
        pm = processing_method.strip()
        # AENDERUNG [25.08.2026]: F-20 — Vergleich ueber die normalisierte Form,
        # damit Schreibvarianten wie 'Wet-Hulled' nicht als unbekannt gelten.
        pm_key = normalize_processing_key(pm)
        canonical = _PROCESSING_NORMALIZE.get(pm_key)
        if canonical:
            flags.append(f"processing_normalized:{pm}->{canonical}")
            corrections["processing_method"] = canonical
        elif pm_key not in _VALID_PROCESSING:
            flags.append(f"processing_unknown:{pm}")

    # ── Erntejahr ─────────────────────────────────────────────────────────────
    if report_year is not None:
        try:
            yr = int(report_year)
            if yr < 2010 or yr > _current_year():
                flags.append(f"year_out_of_range:{yr}")
                corrections["report_year"] = None
        except (ValueError, TypeError):
            flags.append(f"year_invalid:{report_year}")
            corrections["report_year"] = None

    return corrections, flags
