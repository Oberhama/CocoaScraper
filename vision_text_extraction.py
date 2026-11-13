"""
Author: rahn
Datum: 15.10.2026
Version: 1.0
Beschreibung: Extrahiert Kakao- oder Kaffee-Lots aus PDF-Text mit einem LLM.
"""
# AENDERUNG [15.10.2026]: Textbasierte PDF-Extraktion aus llm_vision.py
# ausgelagert, um die Vision-Orchestrierung unter der Dateigroessengrenze zu halten.

import asyncio
import logging

import litellm

from llm_cocoa_models import CocoaProfile, cocoa_profile_to_dict
from llm_config import (
    COFFEE_GAP_FILL_INSTRUCTION,
    EXTRACTION_INSTRUCTION,
    PDF_TEXT_MAX_CHARS,
    _get_active_model,
)
from llm_validation import CoffeeLot, lot_model_to_dict, seitenjahr_aus_huelle
from provider_routing import litellm_argumente
from text_utils import _parse_json_lenient
from vision_llm_call import LLM_CALL_TIMEOUT
from helpers import log_error

logger = logging.getLogger(__name__)


async def extract_lots_from_text(
    text: str,
    url: str,
    roaster_name: str,
    max_chars: int | None = None,
    modell: str | None = None,
    use_cocoa: bool = True,
) -> list[dict]:
    """Sendet PDF-Text an das konfigurierte Extraktionsmodell."""
    cap = max_chars if max_chars is not None else PDF_TEXT_MAX_CHARS
    try:
        aufrufargumente = litellm_argumente(modell or _get_active_model())
        response = await asyncio.wait_for(
            litellm.acompletion(
                messages=[
                    {
                        "role": "user",
                        "content": (EXTRACTION_INSTRUCTION if use_cocoa
                                    else COFFEE_GAP_FILL_INSTRUCTION)
                        + "\n\n---\n\n"
                        + text[:cap],
                    }
                ],
                **aufrufargumente,
                temperature=0.1,
                max_tokens=32000,
                response_format={"type": "json_object"},
            ),
            timeout=LLM_CALL_TIMEOUT,
        )
        raw = response.choices[0].message.content
        parsed = _parse_json_lenient(raw, url)
        if parsed is None:
            return []
        seitenjahr = seitenjahr_aus_huelle(parsed)
        if isinstance(parsed, dict) and "lots" in parsed:
            parsed = parsed["lots"]
        if not isinstance(parsed, list):
            parsed = [parsed]
        lots = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            try:
                lot_cls = CocoaProfile if use_cocoa else CoffeeLot
                converter = cocoa_profile_to_dict if use_cocoa else lot_model_to_dict
                lot = lot_cls.model_validate(item)
                lots.append(converter(lot, url, roaster_name, page_year=seitenjahr))
            except Exception:
                continue
        logger.info("[Vision/PDF] Text LLM extracted %d lots from %s", len(lots), url)
        return lots
    except asyncio.TimeoutError:
        logger.warning("[Vision/PDF] LLM-Timeout nach %ss fuer %s", LLM_CALL_TIMEOUT, url)
        log_error(
            "llm_vision", "text_llm_timeout", f"Timeout nach {LLM_CALL_TIMEOUT}s", url
        )
        return []
    except Exception as exc:
        logger.error("[Vision/PDF] Text LLM failed for %s: %s", url, exc)
        return []
