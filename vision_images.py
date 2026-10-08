"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Bild-Utilities fuer die Vision-Extraktion — Relevanz-Filterung von
              Seiten-Bildern, Download als Base64-Data-URI und Resize via Pillow.
              Aus llm_vision.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG 10.06.2026: Neue Datei — Bild-Utilities aus llm_vision.py

import base64
import logging
import re
from urllib.parse import urljoin

from llm_config import VISION_MIN_IMAGE_SIZE, VISION_MAX_IMAGE_SIZE
# AENDERUNG [25.08.2026]: F-05 des Fix-Plans — abgesicherter Abruf statt httpx
from net_utils import (
    ResponseTooLargeError,
    UnsafeUrlError,
    fetch_limited_async,
)

logger = logging.getLogger(__name__)


# AENDERUNG [25.08.2026]: F-05 — Content-Type aus den Magic Bytes ableiten.
# Vorher stammte er aus dem Antwort-Header, den die gecrawlte Fremdseite frei
# setzen kann; der Wert landet unveraendert in der data:-URI fuer das Vision-LLM.
_MAGIC_BYTES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
)


def _content_type_aus_bytes(daten: bytes) -> str:
    """Leitet den Bild-Content-Type aus den Magic Bytes ab."""
    for signatur, typ in _MAGIC_BYTES:
        if daten.startswith(signatur):
            return typ
    if daten[:4] == b"RIFF" and daten[8:12] == b"WEBP":
        return "image/webp"
    # FALLBACK: unbekanntes Format — PNG ist die haeufigste Quelle fuer
    # Tabellen-Screenshots und war schon vorher der Default.
    return "image/png"


# ── Image filtering ──────────────────────────────────────────────────────────

_DATA_IMAGE_KEYWORDS = re.compile(
    r"transparen|report|table|data|sourcing|price|fob|origin|"
    r"green.?coffee|lot|sack|volume|purchase|import",
    re.IGNORECASE,
)


# AENDERUNG [25.08.2026]: F-52 — url wird nicht ausgewertet; Praefix _
# macht das sichtbar, ohne die Aufrufstelle zu aendern.
# AENDERUNG [19.09.2026]: BH-20 des Fix-Plans vom 19.09.2026 — Stichworte,
# an denen eine Seite mit Herkunftsdaten zu erkennen ist (URL oder Text).
# Hier statt in llm_vision (500-Zeilen-Regel); gehoert zur Bildauswahl.
_HERKUNFTSHINWEIS = re.compile(
    r"transparen|sourcing|\bfob\b|green.?coffee|rohkaffee|einkaufsbericht|"
    r"price[s]? paid|farm.?gate|harvest|ernte|herkunft|lot\s?(no|nr|number|#)",
    re.IGNORECASE,
)


def _hat_herkunftshinweis(url: str, result) -> bool:
    """True, wenn URL oder Seitentext auf Herkunfts-/Einkaufsdaten hindeuten."""
    text = str(getattr(result, "markdown", "") or "")[:50_000]
    return bool(_HERKUNFTSHINWEIS.search(url) or _HERKUNFTSHINWEIS.search(text))


def _filter_data_images(media: dict, _url: str) -> list[dict]:
    """Filter Crawl4AI media images for those likely containing lot data.

    Uses image width and keyword matching on alt/desc/src to score images.
    Returns the top 5 candidates sorted by relevance score.
    """
    images = media.get("images", [])
    if not images:
        return []

    candidates = []
    for img in images:
        src = img.get("src", "")
        if not src:
            continue
        alt = img.get("alt", "") or ""
        desc = img.get("desc", "") or ""
        context = f"{alt} {desc} {src}"

        # Width filter: > 300px suggests content image, not icon
        width = img.get("width") or 0
        if isinstance(width, str):
            try:
                width = int(width)
            except ValueError:
                width = 0

        has_keyword = bool(_DATA_IMAGE_KEYWORDS.search(context))

        # Scoring
        score = 0
        if width > 400:
            score += 2
        if width > 800:
            score += 3
        if has_keyword:
            score += 5
        # Large images without keyword could still be tables
        if width > 600 and not has_keyword:
            score += 1

        if score >= 2:
            candidates.append({**img, "_vision_score": score})

    candidates.sort(key=lambda x: x["_vision_score"], reverse=True)
    return candidates[:5]  # Max 5 images per page (cost cap)


# ── Image download & resize ─────────────────────────────────────────────────


async def lade_bild_bytes(src: str, base_url: str) -> bytes | None:
    """Laedt ein Bild und liefert die ROHEN Bytes, oder None.

    # AENDERUNG [26.08.2026]: Aus _download_image_as_base64 herausgeloest.
    # Der Aufrufer braucht die Bytes, um sie durch sammle_bilder_im_budget zu
    # schicken — mit einer fertigen Data-URI muesste er sie erst wieder
    # dekodieren, nur um sie danach neu zu kodieren.
    """
    return await _lade_und_pruefe(src, base_url)


async def _download_image_as_base64(src: str, base_url: str) -> str | None:
    """Download an image and return as data URI, or None on failure.

    Handles relative URLs, size filtering (skip icons < 10KB, reject > 10MB),
    and optional resize via Pillow for images > 1MB (saves vision tokens).
    """
    image_bytes = await _lade_und_pruefe(src, base_url)
    if image_bytes is None:
        return None
    try:
        content_type = _content_type_aus_bytes(image_bytes)
        if len(image_bytes) > 1_000_000:
            image_bytes = _resize_image_bytes(image_bytes, max_dim=2048)
        return f"data:{content_type};base64," + base64.b64encode(image_bytes).decode()
    except Exception as e:
        logger.debug(f"[Vision] Failed to process {src}: {e}")
        return None


async def _lade_und_pruefe(src: str, base_url: str) -> bytes | None:
    """Absolute URL bilden, abrufen, Groesse pruefen."""
    # Build absolute URL
    if src.startswith("//"):
        src = "https:" + src
    elif not src.startswith("http"):
        src = urljoin(base_url, src)

    # AENDERUNG [25.08.2026]: F-05 des Fix-Plans — abgesicherter Abruf.
    # Root Cause: src stammt aus dem Markup der gecrawlten Fremdseite. Zudem
    # wurde die Groessenpruefung erst NACH dem vollstaendigen Download
    # ausgefuehrt — die 10-MB-Grenze schuetzte also nicht davor, eine 500-MB-
    # Datei zu laden. fetch_limited_async bricht jetzt waehrend des Streams ab.
    try:
        image_bytes = await fetch_limited_async(
            src, VISION_MAX_IMAGE_SIZE, timeout=15.0
        )
    except UnsafeUrlError as e:
        logger.debug(f"[Vision] Bild-Abruf abgelehnt: {src}: {e}")
        return None
    except ResponseTooLargeError as e:
        logger.warning(f"[Vision] Image too large: {src}: {e}")
        return None
    except Exception as e:
        logger.debug(f"[Vision] Failed to download {src}: {e}")
        return None

    if len(image_bytes) < VISION_MIN_IMAGE_SIZE:
        return None  # Too small — likely icon
    return image_bytes


def _resize_image_bytes(img_bytes: bytes, max_dim: int = 2048) -> bytes:
    """Verkleinert ein Bild, wenn eine Kante max_dim ueberschreitet.

    Liefert bei jedem Problem das Original zurueck.

    AENDERUNG [25.08.2026]: Welle 6.2 — Ausnahmebehandlung verbreitert.
    Root Cause: Gefangen wurde nur ImportError, die Beschreibung versprach
    aber schon immer "Original zurueckgeben, wenn es nicht klappt". Pillow
    wirft ausserdem UnidentifiedImageError (abgeschnittener Download, als
    Bild ausgelieferte HTML-Fehlerseite) und OSError bei Formaten ohne
    Plugin (z.B. AVIF). Der Aufrufer faengt zwar alles ab, verwirft das Bild
    dann aber KOMPLETT — statt es ungekuerzt weiterzureichen. Ein gueltiger
    Tabellen-Screenshot in einem Format, das Pillow nicht kennt, ging so
    lautlos verloren, obwohl das Vision-Modell ihn haette lesen koennen.
    """
    try:
        from PIL import Image
        import io

        img = Image.open(io.BytesIO(img_bytes))
        if max(img.size) > max_dim:
            img.thumbnail((max_dim, max_dim), Image.LANCZOS)
            buf = io.BytesIO()
            fmt = img.format or "PNG"
            img.save(buf, format=fmt)
            # AENDERUNG [26.08.2026]: Nur uebernehmen, wenn es wirklich kleiner
            # wird. Die Neukodierung kann eine PNG-Datei VERGROESSERN — die
            # Originalkodierung nutzt Filter und Palette, die beim erneuten
            # Speichern verloren gehen. Gemessen: 1280x3000 wuchs von 0,27 MB
            # auf 0,38 MB. Eine "Verkleinerung", die vergroessert, verfehlt
            # ihren Zweck und kostet zusaetzlich Bildtokens.
            verkleinert = buf.getvalue()
            return verkleinert if len(verkleinert) < len(img_bytes) else img_bytes
    except ImportError:
        logger.debug("[Vision] Pillow nicht installiert — Bild unveraendert")
    except Exception as exc:
        logger.debug("[Vision] Verkleinerung nicht moeglich (%s) — Bild unveraendert", exc)
    return img_bytes


def bild_auf_budget_bringen(img_bytes: bytes, budget_uri_bytes: int) -> bytes | None:
    """Bringt ein Bild unter die Groessengrenze der Anfrage.

    Args:
        img_bytes: Rohe Bilddaten.
        budget_uri_bytes: Obergrenze fuer die FERTIGE Data-URI, also
            base64-kodiert inklusive Praefix.

    Returns:
        Die Bilddaten, die ins Budget passen — oder None, wenn auch die
        letzte Stufe zu gross bleibt.

    # AENDERUNG [26.08.2026]: Neu.
    # Root Cause: _resize_image_bytes verkleinert ausschliesslich nach
    # ABMESSUNGEN (max_dim). Ein Screenshot innerhalb von 2048 px, der viele
    # Fotos enthaelt, bleibt als PNG riesig — gemessen im Lauf vom 26.08.2026
    # vier Seiten mit 7,3 bis 8,0 MB, die deshalb komplett ausgelassen wurden,
    # obwohl eine JPEG-Kodierung sie muehelos ins Budget gebracht haette.
    # PNG ist fuer Seitenaufnahmen mit Fotos das falsche Format: es ist
    # verlustfrei und komprimiert Farbverlaeufe kaum.
    #
    # Die Stufen sind bewusst grob: fuer das Vision-Modell zaehlt Lesbarkeit
    # von Tabellentext, nicht Bildtreue. Erst wenn auch die letzte Stufe nicht
    # reicht, wird ausgelassen — und das wird dann protokolliert.
    """
    def passt(daten: bytes) -> bool:
        # 4/3 fuer base64 plus der "data:image/...;base64," Praefix
        return len(daten) * 4 / 3 + 32 <= budget_uri_bytes

    if passt(img_bytes):
        return img_bytes

    try:
        import io

        from PIL import Image
    except ImportError:
        logger.debug("[Vision] Pillow nicht installiert — Bild unveraendert")
        return img_bytes if passt(img_bytes) else None

    # AENDERUNG [26.08.2026]: Reihenfolge korrigiert — verlustfrei zuerst.
    # Root Cause: Die erste Fassung ging IMMER sofort auf JPEG, auch wenn eine
    # reine Verkleinerung laengst ins Budget gepasst haette. Gemessen an
    # counterculturecoffee.com/pages/transparency-report-2025:
    #   86,8 MB -> 0,5 MB als PNG  -> 61 Lots
    #   86,7 MB -> 0,1 MB als JPEG ->  0 Lots
    # Fuenfmal kleiner heisst bei einer Tabellenseite: die Schrift ist nicht
    # mehr lesbar. JPEG zerlegt duenne Glyphen, PNG haelt sie scharf. Die
    # verlustbehafteten Stufen sind deshalb nur noch der Rueckfall fuer
    # bildreiche Seiten, bei denen PNG nicht reicht.
    stufen = (
        (2048, None),   # verlustfrei, nur verkleinert — der Normalfall
        (2048, 92),
        (1600, 85),
        (1200, 75),
    )
    for max_dim, qualitaet in stufen:
        try:
            img = Image.open(io.BytesIO(img_bytes))
            urformat = img.format or "PNG"
            if qualitaet is not None and img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            if max(img.size) > max_dim:
                img.thumbnail((max_dim, max_dim), Image.LANCZOS)
            puffer = io.BytesIO()
            if qualitaet is None:
                # GIF und Palettenbilder speichert Pillow nicht als PNG, ohne
                # den Modus zu kennen — deshalb das Urformat beibehalten.
                img.save(puffer, format="PNG" if urformat == "GIF" else urformat)
            else:
                img.save(puffer, format="JPEG", quality=qualitaet, optimize=True)
            daten = puffer.getvalue()
            if passt(daten):
                logger.info("[Vision] Bild auf Budget gebracht: %.1f MB -> %.1f MB "
                            "(max_dim=%d, %s)",
                            len(img_bytes) / 1e6, len(daten) / 1e6, max_dim,
                            "verlustfrei" if qualitaet is None else f"JPEG q={qualitaet}")
                return daten
        except Exception as exc:
            logger.debug("[Vision] Stufe max_dim=%d fehlgeschlagen (%s)", max_dim, exc)
    return None


def sammle_bilder_im_budget(
    bilder: list[bytes], budget_uri_bytes: int
) -> tuple[list[str], int]:
    """Baut Data-URIs aus mehreren Bildern, bis das Budget erschoepft ist.

    Args:
        bilder: Rohe Bilddaten in der Reihenfolge, in der sie gebraucht werden.
        budget_uri_bytes: Obergrenze fuer ALLE Data-URIs zusammen.

    Returns:
        (data_uris, anzahl_verworfen)

    # AENDERUNG [26.08.2026]: Neu — gemeinsame Stelle statt dreier eigener.
    #
    # Dieselbe Luecke ist DREIMAL aufgetreten, an drei Stellen, die alle
    # Bilder in EINE Anfrage packen:
    #   llm_vision, eingebettete Bilder   25.08.2026  Budget nachgeruestet
    #   llm_vision, Seiten-Screenshot     26.08.2026  Budget nachgeruestet
    #   llm_vision, PDF-Seiten            26.08.2026  hatte NIE eines
    # Der PDF-Zweig rendert bis zu zehn Seiten mit 150 dpi als PNG und
    # summiert sie ungeprueft — gemessen an einem Transparenzbericht von
    # quijote-kaffee.de sprengte das sogar die 32-MB-Grenze des RoutingPanels
    # (FST_ERR_CTP_BODY_TOO_LARGE).
    #
    # Wer diese Funktion benutzt, kann das Budget nicht mehr vergessen, und
    # ein zu grosses Einzelbild wird verkleinert statt verworfen.
    """
    # AENDERUNG [26.08.2026]: Fairer Anteil statt gieriger Vergabe.
    # Root Cause: Zuvor bekam jedes Bild das GESAMTE Restbudget. Damit
    # beanspruchte das erste Bild praktisch alles, und die spaeteren fielen
    # heraus, obwohl sie bei gleichmaessiger Aufteilung alle hineingepasst
    # haetten. Beobachtet am 26.08.2026 auf klatchcoffee.com: 3 von 5 Bildern
    # ausgelassen, waehrend ein frueheres Bild noch mit JPEG q=92 durchging —
    # hohe Treue fuer die ersten, nichts fuer die letzten.
    #
    # Jedes Bild bekommt jetzt das verbleibende Budget geteilt durch die Zahl
    # der noch offenen Bilder. Wer weniger braucht, vererbt den Rest an die
    # folgenden — ein kleines Bild verschenkt seinen Anteil also nicht.
    uris: list[str] = []
    verbraucht = 0
    verworfen = 0
    offen = len(bilder)
    for roh in bilder:
        rest = budget_uri_bytes - verbraucht
        anteil = rest // offen if offen else rest
        offen -= 1
        passend = bild_auf_budget_bringen(roh, anteil) if anteil > 0 else None
        if passend is None:
            verworfen += 1
            continue
        # AENDERUNG [26.08.2026]: Content-Type aus den Magic Bytes ableiten.
        # Zuvor kannte diese Stelle nur JPEG und PNG und beschriftete alles
        # andere faelschlich als PNG. Beobachtet am 26.08.2026 auf
        # lamolienda.coffee: "You uploaded an unsupported image" — der
        # Anbieter prueft die Kennung gegen den Inhalt.
        uri = (f"data:{_content_type_aus_bytes(passend)};base64,"
               + base64.b64encode(passend).decode())
        if verbraucht + len(uri) > budget_uri_bytes:
            verworfen += 1
            continue
        uris.append(uri)
        verbraucht += len(uri)
    return uris, verworfen
