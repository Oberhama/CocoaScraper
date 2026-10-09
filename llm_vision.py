"""
Author: rahn
Datum: 08.03.2026
Version: 1.1
Beschreibung: Vision-basierte Cocoa-Extraktion und Kaffee-Gap-Fill fuer
              PNG-Tabellen und gescannte PDFs ueber LiteLLM Vision-Modelle.
"""

import asyncio
import base64
import json
import logging
import os
import re

import litellm

from helpers import _extract_year_from_url, log_error, log_audit
from text_utils import _parse_json_lenient
from lot_persistence import vereinige_lots
from llm_validation import CoffeeLot, lot_model_to_dict, seitenjahr_aus_huelle
from llm_cocoa_models import CocoaLot, cocoa_lot_model_to_dict
from provider_routing import litellm_argumente
from llm_config import (
    _get_active_model,
    VISION_ENABLED,
    VISION_MIN_IMAGE_SIZE,
    VISION_MAX_TOTAL_IMAGE_BYTES,
    VISION_TRIGGER_LOT_THRESHOLD,
    EXTRACTION_INSTRUCTION,
    COFFEE_GAP_FILL_INSTRUCTION,
    VISION_INSTRUCTION,
    COFFEE_VISION_INSTRUCTION,
    LLAMA_CLOUD_API_KEY,
    PDF_TEXT_MAX_CHARS,
)
# AENDERUNG 10.06.2026: Bild-Filterung/-Download aus vision_images.py (500-Zeilen-Regel)
from vision_images import (
    _content_type_aus_bytes,
    _filter_data_images,
    _hat_herkunftshinweis,
    lade_bild_bytes,
    bild_auf_budget_bringen,
    sammle_bilder_im_budget,
)
# AENDERUNG [25.08.2026]: F-56 — Modellaufruf in vision_llm_call.py.
from vision_llm_call import (
    LLM_CALL_TIMEOUT,
    _call_vision_llm,
    _write_temp_pdf,
)
# AENDERUNG [25.08.2026]: F-05 des Fix-Plans — abgesicherte Abrufe
from net_utils import (
    MAX_PDF_BYTES,
    ResponseTooLargeError,
    UnsafeUrlError,
    fetch_limited_async,
)

logger = logging.getLogger(__name__)

# Timeout fuer LLM-API-Calls (Sekunden)
# ── Vision extraction triggers ───────────────────────────────────────────────


async def _try_vision_extraction(
    result,
    url: str,
    roaster_name: str,
    text_lot_count: int,
    link_score: int = 0,
    use_cocoa: bool = True,
) -> list[dict]:
    """Extract lots from images/screenshots via vision LLM.
    Strategy A: Embedded data images → vision LLM.
    Strategy B: Page screenshot fallback.
    """
    if not VISION_ENABLED:
        return []

    # Relevance check
    is_relevant = link_score >= 15 or bool(
        re.search(r"transparen|report|sourcing|green.?coffee", url, re.IGNORECASE)
    )
    if not is_relevant:
        return []

    # ── Strategy A: Embedded images with data keywords ──
    data_images: list[dict] = []
    if hasattr(result, "media") and result.media:
        data_images = _filter_data_images(result.media, url)

    # ── Strategy B: Page screenshot as fallback ──
    # AENDERUNG [19.09.2026]: BH-20 — nur auf Seiten mit Hinweis auf
    # Herkunftsdaten. Die Startseite gilt ueber link_score immer als
    # relevant; mit wenigen Text-Lots las die Bilderkennung so Shop-
    # Produktlisten als Lots (qavashop.com: 19 "Lots" wie "... 250g").
    has_screenshot = (hasattr(result, "screenshot") and bool(result.screenshot)
                      and _hat_herkunftshinweis(url, result))

    # Trigger when:
    # 1) We found images with data keywords (regardless of text_lot_count)
    # 2) Few text lots AND we have a screenshot
    should_trigger = len(data_images) > 0 or (
        text_lot_count < VISION_TRIGGER_LOT_THRESHOLD and has_screenshot
    )
    if not should_trigger:
        return []

    logger.info(
        f"[Vision] Triggering for {url}: "
        f"text_lots={text_lot_count}, data_images={len(data_images)}, "
        f"screenshot={'yes' if has_screenshot else 'no'}"
    )

    # Context for vision LLM
    # AENDERUNG [19.09.2026]: BH-36 — gemeinsame Jahreserkennung
    jahr = _extract_year_from_url(url)
    context = f"Source: {url}, Roaster: {roaster_name}"
    if jahr:
        context += f", Report year: {jahr}"

    # A) Download embedded images
    # AENDERUNG [26.08.2026]: dritte und letzte Stelle auf die gemeinsame
    # Budgetfunktion umgestellt. Bis hierher verwarf dieser Zweig ein Bild,
    # das nicht mehr ins RESTBUDGET passte, statt es zu verkleinern —
    # gemessen im Lauf vom 26.08.2026: zwoelf Seiten auf sechs Domains,
    # darunter timwendelboe.no und globalcoffeeplatform.org.
    # Solange eine Stelle ihre eigene Regel behielt, galt die gemeinsame nur
    # "meistens" — genau so wird ein Fehler ein viertes Mal moeglich.
    rohbilder: list[bytes] = []
    for img in data_images:
        daten = await lade_bild_bytes(img["src"], url)
        if daten:
            rohbilder.append(daten)
    image_data_uris, verworfen_zu_gross = sammle_bilder_im_budget(
        rohbilder, VISION_MAX_TOTAL_IMAGE_BYTES)
    gesamt_bytes = sum(len(u) for u in image_data_uris)

    if verworfen_zu_gross:
        # Sichtbar machen statt still zu verwerfen: sonst sieht eine Seite mit
        # abgeschnittener Bildauswahl genauso aus wie eine ohne Bilder.
        logger.warning(
            "[Vision] %s: %d von %d Bildern wegen Groessenbudget ausgelassen "
            "(%.1f MB von %.1f MB genutzt)",
            url, verworfen_zu_gross, len(data_images),
            gesamt_bytes / 1_000_000, VISION_MAX_TOTAL_IMAGE_BYTES / 1_000_000,
        )
        log_error("llm_vision", "vision_bilder_ausgelassen",
                  f"{verworfen_zu_gross} von {len(data_images)} Bildern "
                  f"wegen Groessenbudget ausgelassen", url)

    # B) Page screenshot as fallback (only if no embedded images succeeded)
    if not image_data_uris and has_screenshot:
        # AENDERUNG [26.08.2026]: Screenshot verkleinern wie jedes andere Bild.
        # Root Cause: Heruntergeladene Bilder liefen seit jeher durch
        # _resize_image_bytes(max_dim=2048) — der Screenshot NICHT. Solange das
        # Budget bei 20 MB lag, fiel die Asymmetrie nicht auf. Mit dem auf 4 MB
        # gesenkten Budget (Anbietergrenze, siehe llm_config) wurde sie zum
        # Totalausfall: Ganzseiten-Screenshots sind gross, und der Screenshot
        # ist der Rueckfallweg fuer Seiten OHNE eingebettete Bilder — also der
        # Normalfall. Gemessen am 26.08.2026: 21 Auslassungen in wenigen
        # Minuten, jede stillschweigend.
        screenshot_bytes = base64.b64decode(result.screenshot)
        # AENDERUNG [26.08.2026]: Stufenweise auf das Budget bringen statt nur
        # nach Abmessungen zu verkleinern. Gemessen im Lauf vom 26.08.2026:
        # echte Ganzseiten-Screenshots sind 47 bis 87 MB. Die reine
        # max_dim-Verkleinerung bringt lange Seiten muehelos unter 1 MB, laesst
        # aber bildreiche Seiten INNERHALB von 2048 px unangetastet — vier
        # Seiten blieben so bei 7,3 bis 8,0 MB und fielen komplett aus.
        passend = bild_auf_budget_bringen(
            screenshot_bytes, VISION_MAX_TOTAL_IMAGE_BYTES)
        if passend is not None:
            # AENDERUNG [19.09.2026]: BH-45 — Content-Type aus den Magic Bytes
            # (dieselbe Funktion wie fuer eingebettete Bilder); vorher wurde
            # alles ausser JPEG als PNG deklariert, auch WEBP.
            image_data_uris.append(
                f"data:{_content_type_aus_bytes(passend)};base64,"
                + base64.b64encode(passend).decode())
            if len(passend) < len(screenshot_bytes):
                logger.info(
                    "[Vision] %s: Screenshot verkleinert %.1f MB -> %.1f MB",
                    url, len(screenshot_bytes) / 1e6, len(passend) / 1e6)
        else:
            # AENDERUNG [26.08.2026]: Ins Fehler-Log, nicht nur in den Logger.
            # Zuvor war das eine reine logger.warning — die Ueberwachung sah
            # nichts, der Job meldete null Fehler, und eine Seite ohne
            # Bildauswertung war von einer ohne Bilder nicht zu unterscheiden.
            logger.warning("[Vision] %s: Screenshot passt auch nach der "
                           "letzten Stufe nicht ins Budget", url)
            log_error("llm_vision", "vision_screenshot_ausgelassen",
                      f"Screenshot {len(screenshot_bytes)/1e6:.1f} MB passt auch "
                      f"nach Verkleinerung nicht in das Budget von "
                      f"{VISION_MAX_TOTAL_IMAGE_BYTES/1e6:.1f} MB", url)

    if not image_data_uris:
        return []

    # Call vision LLM
    lot_cls = CocoaLot if use_cocoa else CoffeeLot
    instruction = VISION_INSTRUCTION if use_cocoa else COFFEE_VISION_INSTRUCTION
    vision_lots_raw = await _call_vision_llm(
        image_data_uris, url, context, lot_cls=lot_cls, instruction=instruction
    )

    # Convert to lot dicts
    converter = cocoa_lot_model_to_dict if use_cocoa else lot_model_to_dict
    lots = [converter(lot, url, roaster_name) for lot in vision_lots_raw]

    log_audit(
        "vision_extraction",
        json.dumps(
            {
                "url": url,
                "images_sent": len(image_data_uris),
                "lots_extracted": len(lots),
            }
        ),
    )
    return lots


# ── PDF text extraction via LLM ─────────────────────────────────────────────


async def _extract_lots_from_text(
    text: str,
    url: str,
    roaster_name: str,
    max_chars: int | None = None,
    modell: str | None = None,
    # AENDERUNG [09.10.2026]: Gap-Fill kann sein bestehendes Coffee-Schema
    # ausdruecklich waehlen; neue Cocoa-Crawls bleiben die Vorgabe.
    use_cocoa: bool = True,
) -> list[dict]:
    """Send raw text (from PDF) to text LLM for lot extraction."""
    # AENDERUNG 05.05.2026: max_chars-Parameter eingebaut (Default aus PDF_TEXT_MAX_CHARS env)
    # 15k-Hardcode war fuer GPT-3.5-Kontext — moderne Modelle unterstuetzen 100k+
    cap = max_chars if max_chars is not None else PDF_TEXT_MAX_CHARS
    # AENDERUNG [26.08.2026]: Anbieter aufloesen statt das Praefix aus der
    # crawl4ai-Konfiguration zu recyceln — dort fehlt die Basis-URL.
    # asyncio.wait_for mit LLM_CALL_TIMEOUT
    try:
        # Die Aufloesung steht INNERHALB des try: fehlt der Schluessel, wirft
        # der Resolver bewusst (Fail-Fast) — mitten in einem langen Lauf soll
        # daraus aber ein behandelter Fehlschlag werden, kein Abbruch.
        aufrufargumente = litellm_argumente(modell or _get_active_model())  # BH-35: Modell der Domain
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
        # AENDERUNG [19.09.2026]: BH-18 — Jahr der Huelle vor dem Auspacken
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
                lot_cls = CocoaLot if use_cocoa else CoffeeLot
                converter = cocoa_lot_model_to_dict if use_cocoa else lot_model_to_dict
                lot = lot_cls.model_validate(item)
                lots.append(converter(lot, url, roaster_name, page_year=seitenjahr))
            except Exception:
                pass
        logger.info(f"[Vision/PDF] Text LLM extracted {len(lots)} lots from {url}")
        return lots
    except asyncio.TimeoutError:
        logger.warning(f"[Vision/PDF] LLM-Timeout nach {LLM_CALL_TIMEOUT}s fuer {url}")
        log_error(
            "llm_vision", "text_llm_timeout", f"Timeout nach {LLM_CALL_TIMEOUT}s", url
        )
        return []
    except Exception as e:
        logger.error(f"[Vision/PDF] Text LLM failed for {url}: {e}")
        return []


# ── PDF vision extraction ───────────────────────────────────────────────────


async def _extract_lots_from_pdf_vision(
    pdf_url: str,
    roaster_name: str,
    modell: str | None = None,
    use_cocoa: bool = True,
) -> list[dict]:
    """PDF lot extraction: Stage 1 pdfplumber → Stage 2 LlamaParse → Stage 3 Vision LLM.

    AENDERUNG 05.05.2026:
    - Stage 1 laeuft immer (kein VISION_ENABLED-Gate mehr — pdfplumber benoetigt kein Vision).
    - Stage 2 (LlamaParse) neu: wenn pdfplumber wenig Text liefert und LLAMA_CLOUD_API_KEY gesetzt.
    - Stage 3 (Vision) weiterhin durch VISION_ENABLED gated.
    """
    logger.info(f"[Vision/PDF] Processing: {pdf_url}")

    # Download PDF
    # AENDERUNG [25.08.2026]: F-05 des Fix-Plans — abgesicherter Abruf.
    # Root Cause: pdf_url stammt aus der Link-Discovery, also von einer
    # gecrawlten Fremdseite. Der Abruf prueft jetzt Schema, Zielhost (auch bei
    # Redirects) und begrenzt die Groesse; vorher ging resp.content unbegrenzt
    # in den Speicher.
    try:
        pdf_bytes = await fetch_limited_async(
            pdf_url, MAX_PDF_BYTES, timeout=30.0
        )
    except (UnsafeUrlError, ResponseTooLargeError) as e:
        logger.warning(f"[Vision/PDF] Abruf abgelehnt: {pdf_url}: {e}")
        log_error("llm_vision", "unsafe_fetch", str(e), pdf_url)
        return []
    except Exception as e:
        logger.error(f"[Vision/PDF] Download failed: {pdf_url}: {e}")
        return []

    MIN_TEXT_LOTS_THRESHOLD = 3
    MIN_TEXT_FOR_VISION_CHECK = 5000

    # ── Stage 1: pdfplumber (lokal, kostenlos) ──────────────────────────────
    text_content = ""
    tmp_path = None
    try:
        import pdfplumber

        # AENDERUNG 10.06.2026: Eindeutiger Temp-Name statt festem Dateinamen.
        # Root Cause: Fester Name kollidiert wenn Roaster-Crawl und Gap-Fill
        # gleichzeitig PDFs verarbeiten.
        tmp_path = _write_temp_pdf(pdf_bytes)

        with pdfplumber.open(tmp_path) as pdf:
            for page in pdf.pages[:20]:  # Max 20 pages
                page_text = page.extract_text() or ""
                text_content += page_text + "\n"
                for table in page.extract_tables():
                    for row in table:
                        text_content += " | ".join(str(c or "") for c in row) + "\n"

    except ImportError:
        logger.warning("[Vision/PDF] pdfplumber not installed — skipping Stage 1")
    except Exception as e:
        logger.warning(f"[Vision/PDF] pdfplumber error: {e}")
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    text_lots: list[dict] = []
    if len(text_content.strip()) > 200:
        logger.info(
            f"[Vision/PDF] Stage 1: {len(text_content)} chars extrahiert, Text-LLM aufrufen"
        )
        text_lots = await _extract_lots_from_text(
            text_content, pdf_url, roaster_name, modell=modell, use_cocoa=use_cocoa
        )
        if len(text_lots) >= MIN_TEXT_LOTS_THRESHOLD:
            logger.info(f"[Vision/PDF] Stage 1 ausreichend: {len(text_lots)} Lots")
            return text_lots

    # ── Stage 2: LlamaParse (optional, API-basiert) ──────────────────────────
    llamaparse_lots: list[dict] = []
    if LLAMA_CLOUD_API_KEY and not text_lots:
        logger.info(f"[Vision/PDF] Stage 2: LlamaParse fallback fuer {pdf_url}")
        tmp_path = None
        try:
            from llama_parse import LlamaParse  # lazy import

            # AENDERUNG 10.06.2026: Eindeutiger Temp-Name (Kollisionsschutz)
            tmp_path = _write_temp_pdf(pdf_bytes)

            parser = LlamaParse(api_key=LLAMA_CLOUD_API_KEY, result_type="markdown")
            documents = await parser.aload_data(tmp_path)
            llamaparse_text = "\n".join(d.text for d in documents)
            if llamaparse_text.strip():
                llamaparse_lots = await _extract_lots_from_text(
                    llamaparse_text, pdf_url, roaster_name,
                    modell=modell, use_cocoa=use_cocoa,
                )
                logger.info(
                    f"[Vision/PDF] Stage 2 LlamaParse: {len(llamaparse_lots)} Lots extrahiert"
                )
        except ImportError:
            logger.warning("[Vision/PDF] llama-parse nicht installiert — Stage 2 uebersprungen")
        except Exception as e:
            logger.warning(f"[Vision/PDF] LlamaParse Fehler: {e}")
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

        if len(llamaparse_lots) >= MIN_TEXT_LOTS_THRESHOLD:
            return llamaparse_lots

    # Bestes Stage-1/2-Ergebnis vor Vision-Check
    best_text_lots = llamaparse_lots if len(llamaparse_lots) > len(text_lots) else text_lots

    # ── Stage 3: Vision-LLM (optional, VISION_ENABLED-gated) ────────────────
    need_vision = VISION_ENABLED and (
        not best_text_lots
        or (
            len(text_content.strip()) > MIN_TEXT_FOR_VISION_CHECK
            and len(best_text_lots) < MIN_TEXT_LOTS_THRESHOLD
        )
    )
    if not need_vision:
        return best_text_lots

    logger.info(
        f"[Vision/PDF] Stage 3 Vision-Fallback: text_lots={len(best_text_lots)}, "
        f"text_chars={len(text_content)}"
    )
    image_data_uris: list[str] = []
    tmp_path = None
    try:
        import fitz  # PyMuPDF

        # AENDERUNG 10.06.2026: Eindeutiger Temp-Name (Kollisionsschutz)
        tmp_path = _write_temp_pdf(pdf_bytes)

        # AENDERUNG [19.09.2026]: BH-45 — Kontextmanager: bei einer Ausnahme
        # blieb das Dokument offen, und unter Windows scheiterte os.unlink.
        seiten: list[bytes] = []
        with fitz.open(tmp_path) as doc:
            for page_num in range(min(len(doc), 10)):  # Max 10 pages
                img_bytes = doc[page_num].get_pixmap(dpi=150).tobytes("png")
                if len(img_bytes) > VISION_MIN_IMAGE_SIZE:
                    seiten.append(img_bytes)
        # AENDERUNG [26.08.2026]: Gesamtbudget auch hier — dritte Stelle.
        # Root Cause: Dieser Zweig summierte bis zu ZEHN Seiten mit 150 dpi als
        # PNG ungeprueft. Das Budget wurde am 25.08.2026 fuer eingebettete
        # Bilder und am 26.08.2026 fuer den Screenshot nachgeruestet — hier
        # fehlte es beide Male. Gemessen an einem Transparenzbericht von
        # quijote-kaffee.de sprengte die Anfrage sogar die 32-MB-Grenze des
        # RoutingPanels (FST_ERR_CTP_BODY_TOO_LARGE).
        image_data_uris, verworfen = sammle_bilder_im_budget(
            seiten, VISION_MAX_TOTAL_IMAGE_BYTES)
        if verworfen:
            logger.warning(
                "[Vision/PDF] %s: %d von %d Seiten wegen Groessenbudget ausgelassen",
                pdf_url, verworfen, len(seiten))
            log_error("llm_vision", "vision_pdf_seiten_ausgelassen",
                      f"{verworfen} von {len(seiten)} PDF-Seiten wegen "
                      f"Groessenbudget ausgelassen", pdf_url)
    except ImportError:
        logger.warning("[Vision/PDF] PyMuPDF (fitz) not installed — Stage 3 nicht moeglich")
        return best_text_lots
    except Exception as e:
        logger.error(f"[Vision/PDF] Render error: {e}")
        return best_text_lots
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    if not image_data_uris:
        return best_text_lots

    # Vision LLM with PDF page images
    jahr = _extract_year_from_url(pdf_url)  # BH-36
    context = f"PDF source: {pdf_url}, Roaster: {roaster_name}"
    if jahr:
        context += f", Report year: {jahr}"

    lot_cls = CocoaLot if use_cocoa else CoffeeLot
    instruction = VISION_INSTRUCTION if use_cocoa else COFFEE_VISION_INSTRUCTION
    converter = cocoa_lot_model_to_dict if use_cocoa else lot_model_to_dict
    vision_lots = await _call_vision_llm(
        image_data_uris, pdf_url, context, lot_cls=lot_cls, instruction=instruction
    )
    vision_lot_dicts = [
        converter(lot, pdf_url, roaster_name) for lot in vision_lots
    ]

    log_audit(
        "vision_pdf_extraction",
        json.dumps(
            {
                "url": pdf_url,
                "pages_sent": len(image_data_uris),
                "lots_extracted": len(vision_lot_dicts),
            }
        ),
    )

    # AENDERUNG [19.09.2026]: BH-17 — Text- und Bildstufe vereinigen statt
    # die mit mehr Lots zu nehmen. Beide lesen dasselbe PDF, aber auf
    # verschiedene Weise (Textschicht gegen Seitenbild); was nur eine Stufe
    # findet, ging vorher verloren.
    vereinigt = vereinige_lots(best_text_lots, vision_lot_dicts)
    logger.info(
        f"[Vision/PDF] Text {len(best_text_lots)} + Vision {len(vision_lot_dicts)} "
        f"-> {len(vereinigt)} Lots"
    )
    return vereinigt
