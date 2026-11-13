"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Aufruf des Vision-Modells — Temp-PDF-Ablage und der eigentliche
              LLM-Call mit Bildern im Prompt.
              Aus llm_vision.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# llm_vision.py lag bei 503 Zeilen. Der Schnitt trennt den Modellaufruf von
# der Entscheidung, WANN Vision ueberhaupt zum Einsatz kommt (die drei
# Ausloeser bleiben in llm_vision.py).

import asyncio
import logging
import tempfile

import litellm

from helpers import log_error
from text_utils import _parse_json_lenient
from llm_cocoa_models import CocoaProfile
from llm_validation import CoffeeLot
from llm_validation import seitenjahr_aus_huelle
from llm_crawl_errors import _ist_modell_unbrauchbar, _ist_voruebergehender_fehler
from provider_routing import litellm_argumente
from llm_config import (
    VISION_INSTRUCTION,
    COFFEE_VISION_INSTRUCTION,
    _get_vision_fallback_models,
    _get_vision_model,
)

logger = logging.getLogger(__name__)

# AENDERUNG [26.08.2026]: Wiederholung bei voruebergehenden Anbieterfehlern.
# Gemessen im Lauf vom 26.08.2026: 17 Bildseiten gingen an 504 und 429
# verloren. Zwei Versuche insgesamt, dazwischen eine kurze Pause — mehr
# wuerde bei einer laenger gestoerten Route den ganzen Crawl ausbremsen.
VISION_VERSUCHE = 2
VISION_WARTEZEIT_S = 5.0

# Timeout fuer LLM-API-Calls (Sekunden)
LLM_CALL_TIMEOUT = 180


def _write_temp_pdf(pdf_bytes: bytes) -> str:
    """Schreibt PDF-Bytes in eine eindeutige Temp-Datei und gibt den Pfad zurueck.

    AENDERUNG 10.06.2026: NamedTemporaryFile statt fester Dateinamen —
    parallele PDF-Verarbeitung (Crawl + Gap-Fill) ueberschrieb sich sonst gegenseitig.
    delete=False ist noetig, damit pdfplumber/fitz die Datei unter Windows
    erneut oeffnen koennen; Aufrufer loescht via os.unlink im finally-Block.
    """

    tmp = tempfile.NamedTemporaryFile(
        prefix="cscts_pdf_", suffix=".pdf", delete=False
    )
    try:
        tmp.write(pdf_bytes)
    finally:
        tmp.close()
    return tmp.name


# ── Vision LLM call ─────────────────────────────────────────────────────────


class _ModellUnbrauchbar(Exception):
    """Dieses Modell kann die Anfrage nicht bedienen — naechstes versuchen."""


def _antwort_zu_lots(raw, url: str, lot_cls=CocoaProfile) -> list:
    """Wertet die Modellantwort aus; Lots ohne eigenes Jahr erben das der Huelle."""
    parsed = _parse_json_lenient(raw, url)
    if parsed is None:
        return []
    # AENDERUNG [19.09.2026]: BH-18 — das Jahr der Huelle vor dem
    # Auspacken sichern und an Lots ohne eigenes Jahr weitergeben.
    # Die Aufrufer bekommen validierte Lot-Objekte; ohne diesen Schritt
    # ging das Jahr hier verloren.
    seitenjahr = seitenjahr_aus_huelle(parsed)
    # Accept both {"lots": [...]} and direct [...]
    if isinstance(parsed, dict) and "lots" in parsed:
        parsed = parsed["lots"]
    if not isinstance(parsed, list):
        parsed = [parsed]

    lots = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        try:
            lot = lot_cls.model_validate(item)
            if lot.report_year is None and seitenjahr is not None:
                lot.report_year = seitenjahr
            lots.append(lot)
        except Exception:
            pass
    return lots


async def _frage_modell(
    modell: str, content_blocks: list[dict], url: str, lot_cls=CocoaProfile
) -> list:
    """Ein Modell, mit Wiederholung bei voruebergehenden Anbieterfehlern.

    Raises:
        _ModellUnbrauchbar: das Modell selbst ist das Problem (BH-32).
    """
    # AENDERUNG [26.08.2026]: Ein Wiederholversuch bei voruebergehenden
    # Anbieterfehlern. Im Lauf vom 26.08.2026 gingen 17 Bildseiten allein an
    # 504 (16x) und 429 (1x) verloren — Zustaende, die beim naechsten Versuch
    # meist weg sind. Bewusst nur EIN zusaetzlicher Versuch: mehr wuerde bei
    # einer laenger gestoerten Route den ganzen Crawl ausbremsen.
    letzter_fehler: Exception | None = None
    # AENDERUNG [19.09.2026]: BH-32 — manche Modelle verlangen
    # max_completion_tokens statt max_tokens (56 vision_llm_error im Log).
    token_parameter = "max_tokens"
    versuch = 0
    while versuch < VISION_VERSUCHE:
        if versuch:
            await asyncio.sleep(VISION_WARTEZEIT_S)
            logger.info("[Vision] Wiederholung %d/%d fuer %s",
                        versuch + 1, VISION_VERSUCHE, url)
        try:
            response = await asyncio.wait_for(
                litellm.acompletion(
                    messages=[{"role": "user", "content": content_blocks}],
                    **litellm_argumente(modell),
                    temperature=0.1,
                    **{token_parameter: 32000},
                    response_format={"type": "json_object"},
                ),
                timeout=LLM_CALL_TIMEOUT,
            )
            wahl = response.choices[0]
            # AENDERUNG [19.09.2026]: BH-32 — abgeschnittene Antworten melden.
            # Bei grossen Tabellen endet die Antwort an der Tokengrenze; die
            # JSON-Reparatur rettet den Anfang, der Rest fehlte bisher still.
            if getattr(wahl, "finish_reason", None) == "length":
                log_error("llm_vision", "vision_abgeschnitten",
                          f"Antwort von {modell} an der Tokengrenze abgeschnitten — "
                          "Tabelle vermutlich unvollstaendig", url)
            return _antwort_zu_lots(wahl.message.content, url, lot_cls)

        except asyncio.TimeoutError as e:
            letzter_fehler = e
            logger.warning(f"[Vision] LLM-Timeout nach {LLM_CALL_TIMEOUT}s fuer {url}")
        except Exception as e:
            letzter_fehler = e
            if token_parameter == "max_tokens" and "max_completion_tokens" in str(e):
                token_parameter = "max_completion_tokens"
                logger.info("[Vision] %s verlangt max_completion_tokens — erneut", modell)
                continue  # kein Versuch verbraucht: derselbe Aufruf, anderer Parametername
            if _ist_modell_unbrauchbar(error=e):
                raise _ModellUnbrauchbar(str(e)) from e
            if not _ist_voruebergehender_fehler(e):
                logger.error(f"[Vision] LLM call failed for {url}: {e}")
                log_error("llm_vision", "vision_llm_error", str(e), url)
                return []
            logger.warning("[Vision] Voruebergehender Fehler fuer %s: %s", url, e)
        versuch += 1

    # Alle Versuche verbraucht
    if isinstance(letzter_fehler, asyncio.TimeoutError):
        log_error("llm_vision", "vision_timeout",
                  f"Timeout nach {LLM_CALL_TIMEOUT}s in {VISION_VERSUCHE} Versuchen", url)
    else:
        logger.error(f"[Vision] LLM call failed for {url}: {letzter_fehler}")
        log_error("llm_vision", "vision_llm_error",
                  f"nach {VISION_VERSUCHE} Versuchen: {letzter_fehler}", url)
    return []


async def _call_vision_llm(
    image_data_uris: list[str],
    url: str,
    context_text: str = "",
    lot_cls=CocoaProfile,
    instruction: str | None = None,
) -> list:
    """Send base64-encoded images to vision LLM for lot extraction.

    AENDERUNG [19.09.2026]: BH-32 des Fix-Plans vom 19.09.2026 — Modellwechsel.
    Root Cause: Versucht wurde zweimal DASSELBE Modell. Ein unpassendes Ziel
    legte den Hauptdatenweg lahm (148 vision_llm_error im Log). Jetzt werden
    bei unbrauchbarem Modell die Modelle aus der Einstellung
    vision_fallback_models versucht; ohne Einstellung gibt es bewusst keinen
    Rueckfall (kein versteckter Ersatzwert).
    """
    haupt = _get_vision_model()
    modelle = [haupt, *[m for m in _get_vision_fallback_models() if m != haupt]]

    # Multimodal message: text instruction + images
    content_blocks: list[dict] = [{
        "type": "text",
        "text": instruction or VISION_INSTRUCTION,
    }]
    if context_text:
        content_blocks.append({"type": "text", "text": f"Page context: {context_text}"})
    for uri in image_data_uris:
        content_blocks.append(
            {
                "type": "image_url",
                "image_url": {"url": uri},
            }
        )

    for index, modell in enumerate(modelle):
        try:
            lots = await _frage_modell(modell, content_blocks, url, lot_cls)
        except _ModellUnbrauchbar as exc:
            log_error("llm_vision", "vision_modell_unbrauchbar", f"{modell}: {exc}"[:300], url)
            if index + 1 < len(modelle):
                logger.warning("[Vision] %s unbrauchbar, wechsle auf %s", modell,
                               modelle[index + 1])
            continue
        logger.info(
            f"[Vision] Extracted {len(lots)} lots from "
            f"{len(image_data_uris)} images ({url})"
        )
        return lots
    return []
