"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Hilfsfunktionen des Validierungs-Passes — Einlesen der
              validation_flags, Pruefung der LLM-Korrekturwerte, Abruf und
              Aufbereitung der Quelltexte, Aufruf des Korrektur-Modells.
              Aus routes_validation.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# routes_validation.py lag bei 659 Zeilen. Ein frueherer Versuch, stattdessen
# den Korrektur-Thread herauszuloesen, ergab 26 undefinierte Namen: der Thread
# haengt an der Job-Registry und laesst sich nicht ohne sie bewegen. Der
# tragfaehige Schnitt verlaeuft andersherum — hier stehen die Funktionen, die
# der Thread AUFRUFT, und die keine Registry kennen. Damit zeigt die
# Abhaengigkeit nur in eine Richtung (routes_validation -> validation_helpers).

import json
import logging
import re

import requests

from constants import FREMDINHALT_HINWEIS
from provider_routing import loese_modell_auf
from helpers import log_error, normalize_country, _to_float, _url_path_is_pdf
from lot_validator import validate_lot
from llm_config import _get_validation_model
from net_utils import (
    MAX_HTML_BYTES,
    MAX_PDF_BYTES,
    ResponseTooLargeError,
    UnsafeUrlError,
    fetch_limited,
)

logger = logging.getLogger(__name__)

# AENDERUNG [25.08.2026]: F-56 — die drei Nachschlagetabellen sind reine
# Daten und werden von beiden Modulen gebraucht. Sie stehen hier, damit die
# Abhaengigkeit einseitig bleibt: routes_validation importiert von hier,
# nicht umgekehrt.
# Erlaubte Ziel-Spalten fuer LLM-Korrekturen (verhindert SQL-Injection)
_ALLOWED_CORRECTION_FIELDS = {
    "variety", "origin_country", "processing_method",
    "volume_kg", "altitude_masl", "price_fob",
}

# Flags die LLM-Korrektur benoetigen (nicht auto-korrigierbar)
_LLM_NEEDED = {
    "variety_contains_processing",
    "variety_maybe_region",
    "origin_invalid",
    "origin_multi_country",
    "volume_suspicious",
    "altitude_out_of_range",
    "altitude_too_low",
    "processing_unknown",
    # AENDERUNG [25.08.2026]: F-19 — Widerspruch Land/Region geht in den
    # Korrektur-Pass; das Modell entscheidet mit Blick auf das Dokument.
    "country_region_mismatch",
}

# AENDERUNG 10.06.2026: Explizites Mapping Flag-Key → DB-Feld fuer die Flag-Bereinigung.
# Root Cause: Der bisherige Substring-Vergleich ("origin_country" in Flag-String) traf
# nie zu (Flags heissen z.B. "origin_invalid:..."), korrigierte Lots behielten ihre
# Flags und wurden bei jedem Lauf erneut ans LLM geschickt.
_FLAG_TO_FIELD = {
    "variety_contains_processing": "variety",
    "variety_maybe_region": "variety",
    "origin_invalid": "origin_country",
    "origin_multi_country": "origin_country",
    "volume_suspicious": "volume_kg",
    "altitude_out_of_range": "altitude_masl",
    "altitude_too_low": "altitude_masl",
    "processing_unknown": "processing_method",
    "country_region_mismatch": "origin_country",
}



# AENDERUNG [25.08.2026]: F-12 des Fix-Plans — gemeinsames, robustes Einlesen.
# Root Cause: Derselbe Lesevorgang war viermal implementiert, aber nur EINE
# Stelle (der Korrektur-Thread) war gegen defekte Werte gehaertet. Eine
# einzige Zeile in roaster_lot_clean mit ungueltigem JSON in validation_flags
# liess run_auto_fix und flags_summary mit einer unbehandelten
# JSONDecodeError abbrechen (HTTP 500). Da app.js beim Seitenwechsel
# loadValidationSummary() aufruft, war damit der komplette
# Normalisierungs-Tab unbenutzbar — auch fuer die tausend intakten Flags.
def _load_flags(raw, lot_id=None) -> list[str]:
    """Liest validation_flags robust ein.

    Liefert immer eine Liste von Strings; defekte oder unerwartet
    strukturierte Werte ergeben eine leere Liste und eine Warnung. Ein dict
    wuerde sonst spaeter in f.split(":") scheitern.
    """
    if not raw:
        return []
    try:
        geladen = json.loads(raw)
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        logger.warning("Ungueltige validation_flags fuer Lot %s: %s", lot_id, exc)
        return []
    if not isinstance(geladen, list):
        logger.warning(
            "validation_flags fuer Lot %s ist %s statt Liste — ignoriert",
            lot_id, type(geladen).__name__,
        )
        return []
    return [f for f in geladen if isinstance(f, str)]


# AENDERUNG [25.08.2026]: F-16 des Fix-Plans — Typpruefung der LLM-Werte.
# Root Cause: Die Feldnamen wurden gegen _ALLOWED_CORRECTION_FIELDS gefiltert,
# die WERTE dagegen ueberhaupt nicht. volume_kg, altitude_masl und price_fob
# sind REAL-Spalten; SQLite ist dynamisch typisiert und nimmt dort klaglos
# einen String entgegen. Antwortete das Modell mit
# {"corrections": {"volume_kg": "ca. 1.200 kg"}} und confidence >= 0.6, landete
# dieser Text in der Zahlenspalte. Folgeschaeden: routes_normalize rechnet
# volume_sacks * 60 (String-Multiplikation), data.js zeigt NaN, CSV-Exporte
# enthalten Mischtypen. Ein LLM-Prompt ist keine Validierung.
_NUMERISCHE_KORREKTURFELDER = {"volume_kg", "altitude_masl", "price_fob"}
# AENDERUNG [19.09.2026]: BH-22 — Pflichtfelder von clean (siehe
# extract_helpers.fehlende_pflichtfelder) darf die Korrektur nicht leeren.
_NICHT_LEERBARE_FELDER = {"origin_country", "price_fob"}


def _konfidenz(ergebnis) -> float:
    """Konfidenz einer LLM-Antwort als Zahl; alles Unlesbare zaehlt als 0.

    AENDERUNG [19.09.2026]: BH-22 — vorher brach der ganze Korrektur-Thread
    ab, wenn das Modell "confidence": "0.8" (Text) lieferte: der Vergleich
    str >= float wirft einen TypeError.
    """
    if not isinstance(ergebnis, dict):
        return 0.0
    try:
        return float(ergebnis.get("confidence", 0))
    except (TypeError, ValueError):
        return 0.0
_MAX_TEXTLAENGE_KORREKTUR = 200


def _pruefe_korrekturwerte(corrections: dict, lot_id=None) -> dict:
    """Prueft die vom LLM gelieferten Werte typgerecht.

    Zahlenfelder laufen durch _to_float; liefert das None bei nicht-leerer
    Eingabe, wird die Korrektur fuer dieses Feld verworfen. Textfelder muessen
    Strings innerhalb einer Laengengrenze sein. None bleibt erlaubt — das ist
    die gueltige Anweisung "Feld leeren".
    """
    geprueft: dict = {}
    for feld, wert in corrections.items():
        if wert is None:
            if feld in _NICHT_LEERBARE_FELDER:
                logger.warning(
                    "[Korrektur] Lot %s: %s darf nicht geleert werden — verworfen",
                    lot_id, feld,
                )
                continue
            geprueft[feld] = None
            continue

        if feld in _NUMERISCHE_KORREKTURFELDER:
            kind = "price" if feld == "price_fob" else "volume"
            zahl = _to_float(wert, kind)
            if zahl is None:
                logger.warning(
                    "[Korrektur] Lot %s: %s=%r ist keine Zahl — Korrektur verworfen",
                    lot_id, feld, wert,
                )
                continue
            geprueft[feld] = zahl
            continue

        if not isinstance(wert, str):
            logger.warning(
                "[Korrektur] Lot %s: %s=%r ist kein Text — Korrektur verworfen",
                lot_id, feld, wert,
            )
            continue
        text = wert.strip()
        if len(text) > _MAX_TEXTLAENGE_KORREKTUR:
            logger.warning(
                "[Korrektur] Lot %s: %s zu lang (%d Zeichen) — Korrektur verworfen",
                lot_id, feld, len(text),
            )
            continue
        if feld == "origin_country" and text:
            # AENDERUNG [19.09.2026]: BH-22 — wie bei der Extraktion normalisieren
            text = normalize_country(text)
        geprueft[feld] = text or None

    # Die geprueften Werte muessen zusaetzlich die Plausibilisierung bestehen,
    # damit das Modell keine unsinnigen Zahlen daran vorbeischreiben kann.
    _, neue_flags = validate_lot(
        origin_country=geprueft.get("origin_country"),
        altitude_masl=geprueft.get("altitude_masl"),
        volume_kg=geprueft.get("volume_kg"),
        price_fob=geprueft.get("price_fob"),
        variety=geprueft.get("variety"),
        processing_method=geprueft.get("processing_method"),
    )
    unplausibel = {f.split(":")[0].rsplit("_", 1)[0] for f in neue_flags
                   if ":invalid" in f or f.split(":")[0].endswith("_invalid")}
    for feld in list(geprueft):
        if feld.split("_")[0] in unplausibel:
            logger.warning(
                "[Korrektur] Lot %s: %s=%r unplausibel — Korrektur verworfen",
                lot_id, feld, geprueft[feld],
            )
            del geprueft[feld]
    return geprueft


def _remaining_flags_after_correction(
    flags: list[str], corrections: dict, lot: dict | None = None
) -> list[str]:
    """Entfernt Flags, deren Feld korrigiert wurde — sofern der neue Wert das
    Flag auch wirklich aufloest.

    Nicht-LLM-Flags (z.B. price_suspicious) bleiben immer erhalten.

    AENDERUNG [25.08.2026]: Welle 6.2 — Nachpruefung des korrigierten Standes.
    Root Cause: Bisher wurde ein Flag allein deshalb entfernt, weil sein Feld
    in `corrections` vorkam — unabhaengig davon, welchen Wert das Modell
    geliefert hat. Schlug das LLM fuer ein Lot mit
    'altitude_out_of_range' eine Hoehe von 99999 m vor, so bestand dieser Wert
    die Typpruefung (es IST eine Zahl) und auch die Plausibilisierung in
    _pruefe_korrekturwerte, denn die verwirft nur harte Ungueltigkeiten
    (*_invalid). Anschliessend wurde er geschrieben UND das Flag geloescht.
    Das Lot stand damit dauerhaft mit einem unsinnigen Wert und ohne jeden
    Hinweis in roaster_lot_clean; der Korrektur-Pass laeuft nur ueber
    geflaggte Zeilen und sah es nie wieder an.

    Die Absicht des Fix-Plans (F-16: "anschliessend erneut durch
    lot_validator.validate_lot schicken") war genau diese Nachpruefung — sie
    fehlte fuer den Fall, dass ein Wert zwar zulaessig, aber unplausibel ist.
    Mit `lot` wird der zusammengefuehrte Stand geprueft und jedes Flag, das
    weiterhin zutrifft, wieder aufgenommen.

    Args:
        flags: die bisherigen Flags des Lots
        corrections: die bereits geprueften Korrekturwerte
        lot: der bisherige Datensatz; ohne ihn entfaellt die Nachpruefung
             (die Felder liessen sich dann nicht zusammenfuehren)
    """
    verbleibend = [
        f for f in flags
        if not (
            f.split(":")[0] in _LLM_NEEDED
            and _FLAG_TO_FIELD.get(f.split(":")[0]) in corrections
        )
    ]
    if lot is None:
        return verbleibend

    stand = {**lot, **corrections}
    _, neue_flags = validate_lot(
        origin_country=stand.get("origin_country"),
        altitude_masl=stand.get("altitude_masl"),
        volume_kg=stand.get("volume_kg"),
        price_fob=stand.get("price_fob"),
        variety=stand.get("variety"),
        processing_method=stand.get("processing_method"),
        region=stand.get("region"),
    )
    bekannt = {f.split(":")[0] for f in verbleibend}
    for f in neue_flags:
        if f.split(":")[0] not in bekannt:
            verbleibend.append(f)
    return verbleibend

_CORRECTION_PROMPT = """\
Du bist Kaffee-Datenexperte. Ein Lot aus einem Transparenzbericht hat fehlerhafte Felder.

Lot-Daten (aktuell gespeichert):
{lot_summary}

Erkannte Probleme:
{flag_list}

Quelldokument (Auszug):
{source_excerpt}

Korrigiere AUSSCHLIESSLICH die angegebenen Felder. Antworte NUR mit gueltigem JSON:
{{
  "corrections": {{
    "<feldname>": "<korrigierter_wert_oder_null>"
  }},
  "confidence": 0.0,
  "reason": "<kurze Begruendung>"
}}

Regeln:
- variety: nur echte Kaffeesorten (Typica, Bourbon, Geisha usw.) oder null
- origin_country: nur Laendernamen auf Englisch oder null
- Zahlenfelder: nur numerische Werte oder null
- Felder die du nicht korrigieren kannst: weglassen (nicht im JSON aufnehmen)
"""
# AENDERUNG [19.09.2026]: BH-05 — Fremdinhalt als Daten kennzeichnen
_CORRECTION_PROMPT = f"{_CORRECTION_PROMPT}{FREMDINHALT_HINWEIS}\n"


def _extract_pdf_text(pdf_bytes: bytes, max_chars: int = 3000) -> str:
    """Extrahiert Text aus PDF-Bytes via pdfplumber (max. max_chars Zeichen)."""
    try:
        import io
        import pdfplumber

        text_parts: list[str] = []
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for page in pdf.pages[:10]:
                text_parts.append(page.extract_text() or "")
                if sum(len(t) for t in text_parts) >= max_chars:
                    break
        text = re.sub(r"\s+", " ", "\n".join(text_parts)).strip()
        return text[:max_chars] if text else "[PDF ohne extrahierbaren Text]"
    except ImportError:
        return "[pdfplumber nicht installiert]"
    except Exception as e:
        return f"[PDF-Extraktion fehlgeschlagen: {e}]"


def _fetch_source(url: str, timeout: int = 20) -> str:
    """Laedt Quelldokument und gibt Textauszug zurueck (max. 3000 Zeichen)."""
    if not url:
        return ""
    # AENDERUNG [25.08.2026]: F-05 des Fix-Plans — abgesicherter Abruf.
    # Root Cause: url ist roaster_lot_clean.source_url, stammt also von einer
    # gecrawlten Fremdseite. Ohne Pruefung liess sich der Server damit auf
    # interne Dienste richten (z.B. http://192.168.1.1/admin), deren Antwort
    # anschliessend im LLM-Prompt und in der Datenbank landete.
    # Die groessere Obergrenze gilt fuer PDFs, weil Transparenzberichte
    # regelmaessig mehrere Megabyte gross sind.
    headers = {"User-Agent": "Mozilla/5.0 (compatible; CSCTS/2.0; +research)"}
    grenze = MAX_PDF_BYTES if _url_path_is_pdf(url) else MAX_HTML_BYTES
    try:
        inhalt = fetch_limited(url, grenze, timeout=float(timeout), headers=headers)
    except UnsafeUrlError as e:
        log_error("validation", "unsafe_fetch", str(e), url)
        return f"[Abruf abgelehnt: {e}]"
    except ResponseTooLargeError as e:
        log_error("validation", "response_too_large", str(e), url)
        return f"[Antwort zu gross: {e}]"
    except Exception as e:
        return f"[fetch error: {e}]"

    try:
        # AENDERUNG 10.06.2026: PDF-Quellen via pdfplumber extrahieren.
        # Root Cause: resp.text lieferte bei PDFs Binaermuell in den LLM-Prompt.
        # AENDERUNG [25.08.2026]: PDF-Erkennung ueber die Magic Bytes statt ueber
        # den content-type-Header — die Fremdseite kann den Header frei setzen.
        if _url_path_is_pdf(url) or inhalt.startswith(b"%PDF-"):
            return _extract_pdf_text(inhalt)
        content = inhalt.decode("utf-8", errors="replace")
        # Rohen Text kuerzen — LLM braucht keinen ganzen HTML-Blob
        text = re.sub(r"<[^>]+>", " ", content)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:3000]
    except Exception as e:
        return f"[parse error: {e}]"


def _call_llm_correction(prompt: str) -> dict | None:
    """Ruft das konfigurierte Modell beim zustaendigen Anbieter auf."""
    # AENDERUNG [26.08.2026]: Anbieter aufloesen statt OpenRouter anzunehmen.
    # Root Cause: Endpoint und Schluessel standen fest verdrahtet. Eine
    # eingestellte RoutingPanel-Route waere mit dem OpenRouter-Schluessel an
    # OpenRouter gegangen; der Korrektur-Pass haette still nichts geliefert
    # (return None ohne Meldung) — der schlimmste Fall, weil der Nutzer nur
    # "keine Korrekturen" gesehen haette.
    model = _get_validation_model()
    try:
        aufloesung = loese_modell_auf(model)
    except RuntimeError as exc:
        logger.warning("Korrektur-Pass nicht moeglich: %s", exc)
        return None
    try:
        resp = requests.post(
            aufloesung.chat_url,
            headers=aufloesung.kopfzeilen,
            json={
                "model": aufloesung.modellname,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 2048,
                "temperature": 0.1,
            },
            timeout=30,
        )
        if resp.status_code != 200:
            logger.warning("LLM HTTP %d: %s", resp.status_code, resp.text[:200])
            return None
        payload = resp.json()
        # AENDERUNG 05.05.2026: content kann None sein (Modell verweigert/leere Antwort)
        raw = (payload.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        if not raw.strip():
            logger.warning("LLM gab leere Antwort (model=%s)", model)
            return None
        m = re.search(r"\{[\s\S]*\}", raw)
        if m:
            return json.loads(m.group())
        logger.warning("Kein JSON in LLM-Antwort: %s", raw[:200])
    except Exception as e:
        logger.warning("LLM-Korrektur-Aufruf fehlgeschlagen: %s", e)
    return None
