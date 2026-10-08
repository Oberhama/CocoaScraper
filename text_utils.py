"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Textaufbereitung — Reparatur abgeschnittener LLM-JSON-Antworten,
              Normalisierung von Produzentennamen, Zerlegung kombinierter
              Region/Kooperative-Angaben.
              Aus helpers.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# helpers.py lag bei 599 Zeilen und war zu einem Sammelbecken geworden. Der
# Schnitt trennt die Textaufbereitung (nur Zeichenketten hinein, Zeichenketten
# heraus) von den uebrigen Utilities, die auf Datenbank, Netz und
# Nachschlagetabellen zugreifen. text_utils importiert log_error aus helpers,
# helpers importiert nichts aus text_utils — die Kette bleibt zyklenfrei.

import json
import logging
import unicodedata

from lookup_data import _PRODUCER_CANONICAL

logger = logging.getLogger(__name__)

# ── JSON repair ──────────────────────────────────────────────────────────────


def _count_json_nesting(text: str) -> tuple[int, int]:
    """Zaehle offene {/[ AUSSERHALB von JSON-Strings (nicht durch String-Inhalte verfaelscht)."""
    braces = brackets = 0
    in_string = escape_next = False
    for ch in text:
        if escape_next:
            escape_next = False
            continue
        if ch == "\\" and in_string:
            escape_next = True
            continue
        if ch == '"':
            in_string = not in_string
        elif not in_string:
            if ch == "{":
                braces += 1
            elif ch == "}":
                braces -= 1
            elif ch == "[":
                brackets += 1
            elif ch == "]":
                brackets -= 1
    return braces, brackets


def _parse_json_lenient(raw: str | None, url: str = "") -> dict | list | None:
    """Parse JSON from LLM output, with repair for truncated responses.

    LLMs sometimes return truncated JSON when hitting max_tokens.
    This function tries progressively aggressive repairs:
    1. Direct parse
    2. Strip trailing incomplete object + close array/wrapper
    3. Find the last complete object and close the structure
    """
    # None-Guard — LLMs geben manchmal content=None zurueck
    # json.loads(None) wirft TypeError statt JSONDecodeError, das wurde nicht gefangen
    if not raw or not raw.strip():
        return None

    # 1) Direct parse
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # JSON-Repair robuster gemacht — String-Inhalte mit {/}
    # verfaelschten das einfache Bracket-Counting. Neuer Ansatz: Strings ignorieren
    # beim Zaehlen und mehrere Schnitt-Positionen probieren.

    # 2) Strip markdown code fences if present (LLMs sometimes wrap JSON in ```json...```)
    stripped = raw.strip()
    if stripped.startswith("```"):
        # Remove opening fence (```json or ```)
        first_nl = stripped.find("\n")
        if first_nl > 0:
            stripped = stripped[first_nl + 1 :]
        # Remove closing fence
        if stripped.rstrip().endswith("```"):
            stripped = stripped.rstrip()[:-3].rstrip()
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            pass

    # 3) Try to repair truncated JSON arrays/objects
    # Strategy: find the last complete }, count brackets outside strings, close
    repaired = raw.rstrip()

    # Remove trailing incomplete object (after last complete })
    last_close_brace = repaired.rfind("}")
    if last_close_brace > 0:
        repaired = repaired[: last_close_brace + 1]

        # Count brackets/braces OUTSIDE of JSON strings to avoid false counts
        # from {/} characters embedded in string values
        open_braces, open_brackets = _count_json_nesting(repaired)

        # Reihenfolge unklar (]}  vs }]), beide Varianten probieren
        for closer in [
            "]" * max(0, open_brackets) + "}" * max(0, open_braces),
            "}" * max(0, open_braces) + "]" * max(0, open_brackets),
        ]:
            try:
                result = json.loads(repaired + closer)
                logger.info(f"[Vision] Repaired truncated JSON for {url}")
                return result
            except json.JSONDecodeError:
                continue

    # 4) Aggressiver Fallback: vorletztes } probieren (Truncation im letzten Objekt)
    if last_close_brace > 0:
        second_last = raw.rstrip().rfind("}", 0, last_close_brace)
        if second_last > 0:
            attempt = raw.rstrip()[: second_last + 1]
            ob, obrk = _count_json_nesting(attempt)
            for closer in [
                "]" * max(0, obrk) + "}" * max(0, ob),
                "}" * max(0, ob) + "]" * max(0, obrk),
            ]:
                try:
                    return json.loads(attempt + closer)
                except json.JSONDecodeError:
                    continue

    logger.warning(f"[Vision] Could not parse/repair JSON for {url}: {raw[:200]}...")
    return None


# ── Producer normalization ───────────────────────────────────────────────────


def _strip_accents(text: str) -> str:
    """Remove unicode accents/diacritics: é→e, ñ→n, ü→u etc.
    This is the ROOT CAUSE fix for OCR-produced accent variants."""
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


# AENDERUNG [19.09.2026]: BH-13 des Fix-Plans vom 19.09.2026 — ein
# gemeinsamer Namensschluessel fuer alle Duplikatpruefungen.
# Root Cause: dedup_lots, roaster_lot_exists und _semantic_dedup_clean
# verglichen coffee_name zeichengleich. Zwei Laeufe ueber dieselbe Seite
# schreiben "Caballero - Geisha Washed" und "Caballero Geisha Washed"; beide
# landeten in clean (43 ueberzaehlige Zeilen, 5,7 %).
# Synonyme nur auf Wortebene und nur, wo die Schreibweise nachweislich
# schwankt; Sorten- oder Aufbereitungswoerter werden NICHT zusammengelegt
# (Washed/Natural, AB/PB sind verschiedene Partien).
_LOTNAME_SYNONYME = {"gesha": "geisha"}


def normalisiere_lotname(name: str | None) -> str:
    """Vergleichsschluessel fuer einen Lot-Namen (nicht zur Anzeige).

    Kleinschreibung, ohne Akzente, Satzzeichen zu Leerzeichen, Synonyme
    vereinheitlicht: "Los Pirineos - Gesha" -> "los pirineos geisha".
    """
    if not name:
        return ""
    text = _strip_accents(str(name)).casefold()
    woerter = "".join(z if z.isalnum() else " " for z in text).split()
    return " ".join(_LOTNAME_SYNONYME.get(w, w) for w in woerter)


def _normalize_producer(producer: str | None) -> str | None:
    """Normalize producer name: strip accents, apply canonical corrections.

    Root cause: Vision/OCR extraction produces accent variations and typos
    for the same producer. Without normalization, filtering and grouping by
    producer gives fragmented results (e.g. "Elías Roa" vs "Elias Roa").
    """
    if not producer:
        return None
    producer = producer.strip()
    if not producer:
        return None

    # Step 1: Check canonical map (exact match, case-insensitive)
    lookup = producer.lower()
    canonical = _PRODUCER_CANONICAL.get(lookup)
    if canonical:
        return canonical

    # Step 2: Strip accents and try again
    ascii_lower = _strip_accents(lookup)
    canonical = _PRODUCER_CANONICAL.get(ascii_lower)
    if canonical:
        return canonical

    # Step 3: No canonical match — return accent-stripped version in original casing
    return _strip_accents(producer)


# ── Region/Cooperative split ────────────────────────────────────────────────
# Neue Funktion — region_cooperative in region + cooperative aufteilen


def split_region_cooperative(value: str | None) -> tuple[str | None, str | None]:
    """Teilt einen kombinierten region_cooperative-Wert in (region, cooperative) auf.

    Heuristik:
    1. Gesamter Wert ist eine bekannte Region → (region, None)
    2. Komma/Slash/Bindestrich-getrennt: Teile gegen KNOWN_COFFEE_REGIONS pruefen
    3. Fallback: gesamter Wert als Region (historisch meist Region)
    """
    if not value or not value.strip():
        return None, None

    value = value.strip()
    val_lower = value.lower()

    # Late import um zirkulaere Abhaengigkeit zu vermeiden
    # (helpers wird vor llm_validation importiert)
    from llm_lookups import KNOWN_COFFEE_REGIONS

    # 1. Gesamter Wert ist eine bekannte Region
    if val_lower in KNOWN_COFFEE_REGIONS:
        return value, None

    # 2. Auf Trennzeichen splitten und Teile zuordnen
    for sep in [", ", " / ", " - "]:
        if sep in value:
            parts = [p.strip() for p in value.split(sep, 1)]
            p0_lower, p1_lower = parts[0].lower(), parts[1].lower()

            if (
                p0_lower in KNOWN_COFFEE_REGIONS
                and p1_lower not in KNOWN_COFFEE_REGIONS
            ):
                return parts[0], parts[1]  # "Huila, Coocentral"
            if (
                p1_lower in KNOWN_COFFEE_REGIONS
                and p0_lower not in KNOWN_COFFEE_REGIONS
            ):
                return parts[1], parts[0]  # "Coocentral, Huila"
            if p0_lower in KNOWN_COFFEE_REGIONS and p1_lower in KNOWN_COFFEE_REGIONS:
                return value, None  # Beide Regionen → komplett als Region
            # Keins bekannt: erster Teil = Region (Best-Guess), zweiter = Cooperative
            return parts[0], parts[1]

    # 3. Fallback: gesamter Wert als Region
    return value, None


# AENDERUNG 10.06.2026: dedup_lots/save_lots nach lot_persistence.py verschoben
# (500-Zeilen-Regel). Kein Re-Export — wuerde einen Importzyklus erzeugen,
# da lot_persistence selbst helpers-Funktionen (log_error, _to_float) nutzt.
