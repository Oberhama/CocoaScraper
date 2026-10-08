"""
Author: rahn
Datum: 10.06.2026
Version: 1.1
Beschreibung: Namensaufloesung von Exporteur-Namen aus Handelsquellen (Trase,
              CECAFE, LLM) auf Eintraege in exporter_mapping. Erweitert die
              Logik von fingerprint_mapping.resolve_exporter() um
              Rechtsform-Stripping (juristische Langnamen wie
              "STOCKLER COMERCIAL E EXPORTADORA LTDA") und token_set_ratio,
              und liefert mapping_id/method/score fuer Audit-Zwecke zurueck.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 1

import logging
import re

from thefuzz import fuzz

from trade_models import ExporterMatch

logger = logging.getLogger(__name__)

# Fuzzy-Schwelle analog resolve_exporter() (fingerprint_mapping.py)
FUZZY_THRESHOLD = 80

# AENDERUNG [30.08.2026]: Mindestlaenge fuer den Fuzzy-Vergleich.
# Root Cause: Nach dem Rechtsform-Stripping bleibt von Namen wie
# "Coffee Trading Ltda" oder "S.A. Cafes" ein Rest von 0-3 Zeichen; fuer
# solche Kurzreste liefert token_set_ratio trivial Werte >= 80 und erzeugt
# Falschzuordnungen ohne jede Warnung. Exakt- und Alias-Match bleiben
# unberuehrt — nur der Fuzzy-Zweig verlangt einen tragfaehigen Rest.
MIN_FUZZY_LEN = 4

# Rechtsformen und Handelszusaetze, die vor dem Vergleich entfernt werden.
# Quelle-Namen sind oft juristische Langformen (CECAFE: portugiesisch,
# Trase: englisch/spanisch) — die Mapping-Tabelle enthaelt Kurznamen.
_LEGAL_FORM_PATTERNS = [
    r"\bs\.?\s?a\.?\b",
    # AENDERUNG [19.09.2026]: BH-24 — S.C. (Sociedad Civil), etwa "OLAM SC"
    r"\bs\.?\s?c\.?\b",
    r"\bltda\.?\b",
    r"\bltd\.?\b",
    r"\bllc\b",
    r"\bgmbh\b",
    r"\bag\b",
    r"\binc\.?\b",
    r"\bb\.?v\.?\b",
    r"\bn\.?v\.?\b",
    r"\bcia\.?\b",
    r"\bcompanhia\b",
    r"\bcomercial\b",
    r"\bcomercio\b",
    r"\be\b",
    r"\bde\b",
    r"\bdo\b",
    r"\bdo brasil\b",
    r"\bexportadora\b",
    r"\bexportacao\b",
    r"\bimportadora\b",
    r"\bimport\b",
    r"\bexport\b",
    r"\btrading\b",
    r"\bgroup\b",
    r"\bgrupo\b",
    r"\bholding\b",
    r"\bcoffee\b",
    r"\bcafe\b",
    r"\bcafes\b",
    r"\bkaffee\b",
]

# AENDERUNG [25.08.2026]: F-38 des Fix-Plans — laengere Muster zuerst.
# Root Cause: Python-Alternation matcht von links. In der Liste stand
# \bdo\b VOR \bdo brasil\b, der zweite Zweig war damit unerreichbar.
# Gemessen: 'CAFE DO BRASIL LTDA' -> 'BRASIL' statt ''. Das uebrig gebliebene
# Token 'BRASIL' geht anschliessend in den Fuzzy-Vergleich ein und verschlechtert
# die Namensaufloesung. Die Sortierung nach absteigender Laenge loest das
# generell — auch fuer kuenftige mehrwortige Eintraege.
_LEGAL_FORM_RE = re.compile(
    "|".join(sorted(_LEGAL_FORM_PATTERNS, key=len, reverse=True)),
    re.IGNORECASE,
)
_MULTI_SPACE_RE = re.compile(r"\s+")
# Allein stehende Satzzeichen-Reste nach dem Stripping (z.B. "Ltd." -> ".")
_ORPHAN_PUNCT_RE = re.compile(r"(?:^|(?<=\s))[\.,;:&-]+(?=\s|$)")


def strip_legal_forms(name: str) -> str:
    """Entfernt Rechtsformen/Handelszusaetze und normalisiert Whitespace."""
    try:
        cleaned = _LEGAL_FORM_RE.sub(" ", name)
        cleaned = _ORPHAN_PUNCT_RE.sub(" ", cleaned)
        cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
        # Falls alles weggestripped wurde, Originalnamen behalten
        return cleaned if cleaned else name.strip()
    except Exception as exc:
        logger.warning(f"[Trade-Matching] strip_legal_forms fehlgeschlagen: {exc}")
        return name.strip()


def load_mapping_rows(conn) -> list[dict]:
    """Laedt alle exporter_mapping-Zeilen als Dicts (einmalig pro Lauf)."""
    rows = conn.execute(
        "SELECT id, subsidiary_name, parent_importer, alias_brands FROM exporter_mapping"
    ).fetchall()
    return [dict(r) for r in rows]


def match_exporter_name(
    name: str | None, mapping_rows: list[dict]
) -> ExporterMatch | None:
    """Loest einen Quell-Exporteurnamen auf eine Exporter-Gruppe auf.

    Strategie (analog resolve_exporter, erweitert):
    1. Exakter Match auf subsidiary_name oder parent_importer (roh + gestripped)
    2. Alias-Substring-Match (alias_brands)
    3. Fuzzy-Match: max(ratio, token_set_ratio) auf gestrippten Namen,
       Threshold 80

    Args:
        name: Exporteur-Name aus der Quelle
        mapping_rows: Ergebnis von load_mapping_rows() (vermeidet N Queries)

    Returns:
        ExporterMatch oder None falls kein Treffer ueber der Schwelle.
    """
    if not name or not name.strip():
        return None

    name_clean = name.strip()
    name_lower = name_clean.lower()
    name_stripped = strip_legal_forms(name_clean).lower()

    best_score = 0.0
    best_match: ExporterMatch | None = None
    # AENDERUNG [19.09.2026]: BH-38 — der erste Alias-Treffer gewann, auch wenn
    # eine spaetere Zeile EXAKT passte. Alias-Treffer werden gemerkt; exakt
    # schlaegt Alias, Alias schlaegt Fuzzy.
    alias_match: ExporterMatch | None = None

    for row in mapping_rows:
        subsidiary = (row["subsidiary_name"] or "").strip()
        parent = (row["parent_importer"] or "").strip()
        aliases = row["alias_brands"] or ""
        sub_lower = subsidiary.lower()
        parent_lower = parent.lower()
        sub_stripped = strip_legal_forms(subsidiary).lower()

        # 1. Exakter Match (roh oder gestripped)
        if name_lower in (sub_lower, parent_lower) or (
            name_stripped and name_stripped == sub_stripped
        ):
            return ExporterMatch(
                exporter_group=parent,
                mapping_id=row["id"],
                method="exact",
                score=100.0,
            )

        # 2. Alias-Match an Wortgrenzen
        # AENDERUNG 10.06.2026: Roher Substring-Vergleich ersetzt — Alias
        # 'Neumann' matchte faelschlich 'BOLLIGERNEUMANNMARK' (unabhaengiger
        # Produzent Mark Bolliger, Peru). Alias muss jetzt als ganzes Wort
        # im Namen stehen oder dem Namen exakt entsprechen.
        for alias in aliases.split(","):
            alias = alias.strip().lower()
            if not alias:
                continue
            if alias == name_lower or re.search(
                r"(?<!\w)" + re.escape(alias) + r"(?!\w)", name_lower
            ):
                if alias_match is None:
                    alias_match = ExporterMatch(
                        exporter_group=parent,
                        mapping_id=row["id"],
                        method="alias",
                        score=100.0,
                    )
                break

        # 3. Fuzzy auf gestrippten Namen (ratio + token_set_ratio)
        # AENDERUNG [30.08.2026]: Kurzreste (< MIN_FUZZY_LEN) nicht fuzzy
        # vergleichen — siehe Begruendung bei der Konstante.
        if len(name_stripped) < MIN_FUZZY_LEN:
            continue
        score = max(
            fuzz.ratio(name_stripped, sub_stripped),
            fuzz.token_set_ratio(name_stripped, sub_stripped),
            fuzz.token_set_ratio(name_stripped, parent_lower),
        )
        if score > best_score and score >= FUZZY_THRESHOLD:
            best_score = float(score)
            best_match = ExporterMatch(
                exporter_group=parent,
                mapping_id=row["id"],
                method="fuzzy",
                score=float(score),
            )

    if alias_match:
        return alias_match
    if best_match:
        logger.debug(
            f"[Trade-Matching] '{name_clean}' -> '{best_match.exporter_group}' "
            f"(fuzzy score={best_match.score})"
        )
    return best_match
