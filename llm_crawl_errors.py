"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Fehlererkennung des LLM-Crawls — unterscheidet, ob ein
              fehlgeschlagener Aufruf am Rate-Limit, am Modell selbst oder an
              etwas anderem lag.
              Aus llm_crawl.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# llm_crawl.py war durch die Erweiterung um die Modellwechsel-Erkennung auf
# 521 Zeilen gewachsen. Die Erkennung arbeitet ausschliesslich auf Fehlertexten
# und kennt weder Crawler noch Datenbank — sie laesst sich damit einzeln und
# ohne Netz pruefen, was tests/test_llm_crawl_modellwechsel.py auch tut.

import json
import logging

logger = logging.getLogger(__name__)


# AENDERUNG [19.09.2026]: BH-09/BH-19 des Fix-Plans vom 19.09.2026.
# crawl4ai verarbeitet eine Seite in Chunks und legt einen gescheiterten
# LLM-Aufruf als {"error": true, "tags": [...], "content": "..."} in die
# Ergebnisliste — mit success=True. Diese Bloecke sind Fehlermeldungen, keine
# Daten. Vorher pruefte der Code nur parsed[0] (BH-09), und die Fehlererkennung
# las den Text der Bloecke nicht (BH-19): "model is unavailable" oder "429"
# darin loesten keinen Modellwechsel aus.
def ist_fehlerblock(eintrag) -> bool:
    """True fuer einen von crawl4ai eingepackten LLM-Fehler.

    CoffeeLot-Eintraege tragen teils "error": false (von crawl4ai ergaenzt) —
    nur "error": true MIT "tags" oder "content" ist ein Fehlerblock.
    """
    return (isinstance(eintrag, dict) and eintrag.get("error") is True
            and ("tags" in eintrag or "content" in eintrag))


def _bloecke(inhalt) -> list:
    """Das extrahierte JSON als Liste von Bloecken; [] wenn kein JSON."""
    if not inhalt:
        return []
    try:
        geparst = json.loads(inhalt)
    except (json.JSONDecodeError, TypeError):
        return []
    return geparst if isinstance(geparst, list) else [geparst]


def nur_fehlerbloecke(inhalt) -> bool:
    """True, wenn das Ergebnis ausschliesslich aus Fehlerbloecken besteht."""
    bloecke = _bloecke(inhalt)
    return bool(bloecke) and all(ist_fehlerblock(b) for b in bloecke)


def _fehlerblock_texte(result) -> list[str]:
    """Die Meldungstexte aller Fehlerbloecke eines Ergebnisses (klein)."""
    if result is None:
        return []
    return [
        str(b.get("content", b)).lower()
        for b in _bloecke(getattr(result, "extracted_content", None))
        if ist_fehlerblock(b)
    ]


# ── Rate-limit detection ─────────────────────────────────────────────────────

# AENDERUNG [25.08.2026]: F-13 des Fix-Plans — 429-Erkennung geschaerft.
# Root Cause: Die Zeichenfolge "429" wurde in den ersten 500 Zeichen von
# result.extracted_content gesucht — also im JSON-ERGEBNIS der Extraktion,
# nicht in einer Fehlermeldung. Jede Zahl mit der Ziffernfolge 429 loeste
# einen falschen Rate-Limit-Alarm aus:
#   '[{"coffee_name":"Geisha","volume_kg":4290}]'  -> True
#   {"altitude_masl": 1429}                        -> True
#   ICO-Nummer "12/4290/1"                         -> True
# Folge: Ein Fallback-Modell lieferte ein korrektes Ergebnis, das wurde als
# "auch rate-limited" verworfen und das naechste Modell angefragt — bis zu
# dreimal unnoetige LLM-Kosten pro Seite und am Ende keine Lots.
# Eingebettete LiteLLM-Fehler erkennt seit jeher die praezise _is_error_item-
# Pruefung weiter unten; extracted_content wird hier daher nicht mehr geprueft.

# Eindeutige Phrasen — duerfen ueberall gesucht werden.
_RATE_LIMIT_PHRASES = (
    "rate limit", "rate_limit", "too many requests",
    "quota exceeded", "resource_exhausted",
)
# Der nackte Statuscode nur im HTTP-Kontext, nie in Nutzdaten.
_RATE_LIMIT_CODE_PATTERNS = (
    "429", "http 429", "status 429", "status_code=429", "error code: 429",
)


def _is_rate_limit_error(result=None, error: Exception | None = None) -> bool:
    """Detect if a crawl/extraction failure was caused by rate limiting (HTTP 429).

    Der Statuscode 429 wird ausschliesslich in Fehlermeldungen gesucht
    (result.error_message bzw. der Ausnahmetext), nicht im extrahierten
    Inhalt — dort waere er ein Datenwert und kein Fehlerhinweis.
    """
    fehlertexte = []
    if result is not None and getattr(result, "error_message", None):
        fehlertexte.append(str(result.error_message).lower())
    if error is not None:
        fehlertexte.append(str(error).lower())
    # AENDERUNG [19.09.2026]: BH-19 — Fehlerbloecke sind Fehlermeldungen,
    # dort zaehlt auch der nackte Code (anders als in Nutzdaten, F-13).
    fehlertexte.extend(_fehlerblock_texte(result))

    for text in fehlertexte:
        if any(p in text for p in _RATE_LIMIT_PHRASES):
            return True
        if any(p in text for p in _RATE_LIMIT_CODE_PATTERNS):
            return True

    # Eindeutige Phrasen zusaetzlich im extrahierten Inhalt — die koennen dort
    # nur aus einer durchgereichten Fehlermeldung stammen, nicht aus Lot-Daten.
    if result is not None and getattr(result, "extracted_content", None):
        inhalt = str(result.extracted_content)[:500].lower()
        if any(p in inhalt for p in _RATE_LIMIT_PHRASES):
            return True

    return False


# AENDERUNG [25.08.2026]: Welle 6.3 — Modellwechsel auch bei unbrauchbarem
# Modell, nicht nur bei 429.
# Root Cause: Rotiert wurde ausschliesslich ueber _is_rate_limit_error. Faellt
# ein Modell bei OpenRouter dagegen ganz weg oder verliert seine Gratisstufe,
# antwortet die API mit 404 ("This model is unavailable for free ... use this
# slug instead") bzw. 402. Das ist KEIN 429, also blieb der Wechsel aus und
# jede einzelne Seite scheiterte am selben toten Modell.
# Gemessen am 25.08.2026: von den sieben konfigurierten Fallback-Modellen
# existierten VIER nicht mehr, darunter das eingestellte Hauptmodell. Der
# Importer-Crawl lief dadurch ueber 98 Seiten und lieferte null Lots — ohne
# dass irgendwo ein Fehler sichtbar wurde.
_MODELL_UNBRAUCHBAR_PHRASEN = (
    "is unavailable",
    "no endpoints found",
    "model not found",
    "is not a valid model",
    "does not exist",
    "no allowed providers",
    "insufficient credits",
    "payment required",
    # AENDERUNG [30.08.2026]: VPS-Panel — 502 mit route_chain_exhausted heisst
    # laut Anbindungs-Anleitung "alle Ziele der Route dauerhaft ausgefallen,
    # Warten hilft nicht". Ein Wechsel auf ein OpenRouter-Fallback-Modell ist
    # dann genau die richtige Reaktion (das Panel bleibt ZUSAETZLICH — der
    # direkte Weg muss weiter funktionieren, siehe CLAUDE.md).
    "route_chain_exhausted",
    # AENDERUNG [19.09.2026]: BH-19 — im error_log belegt (26.08.2026), bis
    # dahin ohne Modellwechsel: abgekuendigte Modelle und RoutingPanel-Routen,
    # die der Token nicht nutzen darf.
    "end of life",
    "route not allowed",
)
_MODELL_UNBRAUCHBAR_CODES = ("404", "402", "410")


def _ist_modell_unbrauchbar(result=None, error: Exception | None = None) -> bool:
    """Erkennt, ob das ANGEFRAGTE MODELL das Problem ist (nicht die Seite).

    Nur dann hilft ein Wechsel auf ein anderes Modell; ein Netzfehler oder
    eine kaputte Seite wuerde mit jedem Modell gleich scheitern.
    """
    texte = []
    if result is not None and getattr(result, "error_message", None):
        texte.append(str(result.error_message).lower())
    if error is not None:
        texte.append(str(error).lower())
    # AENDERUNG [19.09.2026]: BH-19 — auch die Texte der Fehlerbloecke
    texte.extend(_fehlerblock_texte(result))

    for text in texte:
        if any(p in text for p in _MODELL_UNBRAUCHBAR_PHRASEN):
            return True
        # Der nackte Code nur zusammen mit einem Modellhinweis — sonst traefe
        # er auch eine ganz normale 404 der gecrawlten Seite.
        if "model" in text and any(c in text for c in _MODELL_UNBRAUCHBAR_CODES):
            return True
    return False


# AENDERUNG [26.08.2026]: Erschoepftes Guthaben ist KEIN Modellproblem.
# Root Cause: _ist_modell_unbrauchbar suchte nach "insufficient credits" und
# "payment required". OpenRouter formuliert es aber anders:
#   "This request requires more credits, or fewer max_tokens. You requested up
#    to 128000 tokens, but can only afford 103927."
# Am 26.08.2026 mit einer kostenfrei provozierten 402 geprueft: weder
# _ist_modell_unbrauchbar noch _modellwechsel_noetig schlugen an.
#
# Ein Modellwechsel waere hier ohnehin die falsche Reaktion. Ist das Konto
# leer, hilft kein anderes Modell desselben Anbieters — und die RoutingPanel-
# Route fuehrt alle fuenf Vision-Ziele ueber OpenRouter. Die Route weicht bei
# 402 selbst schon auf alle Ziele aus (on_status_codes enthaelt 402); wuerde
# CSCTS danach noch dreimal rotieren, waeren das acht vergebliche Anlaeufe je
# Seite ueber hunderte Seiten.
# Deshalb: erkennen, NICHT rotieren, und deutlich melden.
_GUTHABEN_PHRASEN = (
    "requires more credits",
    "insufficient credits",
    "insufficient_quota",
    "insufficient balance",
    "exceeded your current quota",
    "payment required",
    "add credits",
    "billing",
    # AENDERUNG [30.08.2026]: VPS-Panel (gateway:*) — ein 429 mit
    # x-rp-budget-exceeded heisst laut Anbindungs-Anleitung "Monatsbudget
    # des Projekts erschoepft, Retry ist zwecklos". Ohne diese Phrasen
    # wuerde die 429-Erkennung greifen und der Crawl vergeblich rotieren.
    "budget-exceeded",
    "budget exceeded",
    "budget_exceeded",
)


def _ist_guthaben_erschoepft(result=None, error: Exception | None = None) -> bool:
    """Erkennt, ob das Konto beim Anbieter kein Guthaben mehr hat.

    Abgegrenzt vom unbrauchbaren Modell: dort hilft ein Wechsel, hier nicht.

    AENDERUNG [26.08.2026]: zusaetzlich den Statuscode auswerten.
    Root Cause: Die reine Textpruefung genuegt nicht. Ueber RoutingPanel
    gemessen, als der OpenAI-Anbieter ohne Guthaben war:

        Ausnahmetyp : APIError
        status_code : 402
        Text        : "litellm.APIError: APIError: OpenAIException -
                       openai error: undefined"

    Der Text nennt weder Guthaben noch Zahlung — ein Gateway reicht die
    Anbietermeldung durch, und die ist mitunter nichtssagend. Der Statuscode
    dagegen ist eindeutig: HTTP 402 heisst "Payment Required", und zwar
    unabhaengig davon, wie der Anbieter es formuliert.
    """
    # Statuscode zuerst — er ist unmissverstaendlich.
    if error is not None and getattr(error, "status_code", None) == 402:
        return True
    texte = []
    if result is not None and getattr(result, "error_message", None):
        texte.append(str(result.error_message).lower())
    if error is not None:
        texte.append(str(error).lower())
    return any(p in text for text in texte for p in _GUTHABEN_PHRASEN)


def _modellwechsel_noetig(result=None, error: Exception | None = None) -> bool:
    """Sammelbegriff fuer alle Faelle, in denen ein anderes Modell helfen kann.

    Ausdruecklich NICHT dabei: erschoepftes Guthaben. Dort scheitert jedes
    Modell desselben Anbieters gleichermassen; ein Wechsel kostet nur Zeit.
    """
    if _ist_guthaben_erschoepft(result=result, error=error):
        return False
    return (_is_rate_limit_error(result=result, error=error)
            or _ist_modell_unbrauchbar(result=result, error=error))


# AENDERUNG [26.08.2026]: Voruebergehende Anbieterfehler erkennen.
# Im Lauf vom 26.08.2026 gingen 17 Bildseiten allein an 504 (16x) und 429
# (1x) verloren — Zeitueberschreitungen und Drosselung beim Anbieter, also
# Zustaende, die beim naechsten Versuch meist weg sind. Anders als bei einem
# unbrauchbaren Modell hilft hier kein Modellwechsel, sondern schlicht
# abwarten und nochmal fragen.
_VORUEBERGEHENDE_CODES = (429, 500, 502, 503, 504)

_VORUEBERGEHENDE_PHRASEN = (
    "operation was aborted",
    "temporarily rate-limited",
    "timeout",
    "timed out",
    "connection error",
    "service unavailable",
    "bad gateway",
)


def _ist_voruebergehender_fehler(error: Exception | None) -> bool:
    """Lohnt sich ein zweiter Versuch?

    Bewusst eng gefasst: ein 400 (fehlerhafte Anfrage) oder 403 wuerde beim
    Wiederholen genauso scheitern und nur Zeit kosten.
    """
    if error is None:
        return False
    text = str(error).lower()
    # AENDERUNG [30.08.2026]: 502 mit route_chain_exhausted (VPS-Panel) ist
    # laut Anbindungs-Anleitung DAUERHAFT — "Warten hilft nicht". Ohne diese
    # Ausnahme wuerde der 502 als voruebergehend gelten und vergeblich
    # wiederholt.
    if "route_chain_exhausted" in text:
        return False
    code = getattr(error, "status_code", None)
    if code in _VORUEBERGEHENDE_CODES:
        return True
    if any(f"code: {c}" in text or f'"code":{c}' in text or f'"code": {c}' in text
           for c in _VORUEBERGEHENDE_CODES):
        return True
    return any(p in text for p in _VORUEBERGEHENDE_PHRASEN)
