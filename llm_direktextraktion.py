"""
Author: rahn
Datum: 27.08.2026
Version: 1.0
Beschreibung: Rueckfall auf einen direkten Modellaufruf, wenn crawl4ais
              Extraktionsstrategie auf einer inhaltsreichen Seite nichts
              findet.
"""
# AENDERUNG [27.08.2026]: Neue Datei.
#
# Gemessen am 27.08.2026 an changeoftone.coffee/responsibility-report, einer
# Seite mit einer Lot-Tabelle von 60 Zeilen im Markdown (63 KB):
#
#   crawl4ai-Strategie, sechs Laeufe :  0, 0, 0, 0, 2, 13 Lots
#   direkter Modellaufruf, vier Laeufe: 60, 60, 60, 57 Lots
#
# Gleiche Seite, gleiches Modell (Groq/gpt-oss-120b, per x-rp-model belegt),
# gleiche Anweisung. Der Unterschied liegt allein darin, dass die Strategie
# den Text stueckelt und unsere Anweisung in ihre eigene Schablone verpackt:
# gestueckelt meldet das Modell "has_lot_data: false", weil eine Tabelle ohne
# ihre Kopfzeile nicht als Tabelle erkennbar ist.
#
# Die Strategie bleibt der Normalweg — sie ist auf den meisten Seiten
# ausreichend und billiger. Dieser Rueckfall greift nur, wenn sie NICHTS
# findet, obwohl nennenswerter Text vorliegt. Auf bildbasierten Seiten
# (counterculturecoffee, timwendelboe) liefern beide Wege null; dort
# uebernimmt die Vision-Stufe, und dieser Rueckfall kostet einen Aufruf ohne
# Ertrag. Deshalb die Untergrenze: unter MIN_ZEICHEN lohnt der Versuch nicht.

import asyncio
import logging

import litellm

from llm_config import EXTRACTION_INSTRUCTION, _get_active_model
from vision_llm_call import LLM_CALL_TIMEOUT
from provider_routing import litellm_argumente
from text_utils import _parse_json_lenient
from llm_validation import seitenjahr_aus_huelle

logger = logging.getLogger(__name__)

# Unter dieser Textmenge ist keine Lot-Tabelle zu erwarten; der Aufruf waere
# verschenkt. Gemessen: die betroffene Seite hat 63 KB, eine leere Shop-Seite
# unter 2 KB.
MIN_ZEICHEN = 3000

# Obergrenze, damit eine ungewoehnlich lange Seite nicht das Kontextfenster
# sprengt. 400 KB entsprechen grob 100.000 Tokens.
MAX_ZEICHEN = 400_000

MAX_ANTWORT_TOKENS = 16000


def lohnt_direktversuch(markdown: str | None) -> bool:
    """Entscheidet allein anhand der Textmenge, ob der zweite Weg sinnvoll ist.

    # AENDERUNG [27.08.2026]: KEINE Schwelle auf die bisherige Lot-Zahl.
    # Zwei Anlaeufe scheiterten an genau dieser Idee:
    #   "nur wenn nichts gefunden"  -> Strategie lieferte 12, Direktweg 60
    #   "nur unter 25 Lots"         -> Strategie lieferte 25, Direktweg 60
    # Gemessen schwankt die Strategie auf derselben Seite zwischen 0 und 25
    # Lots, waehrend 60 zu holen sind. Ihre Ausbeute sagt also NICHTS
    # darueber, wieviel die Seite hergibt — jede Schwelle darauf waere
    # geraten.
    #
    # Deshalb: bei genug Text gehen BEIDE Wege, und der Aufrufer vereinigt
    # die Ergebnisse (seit 19.09.2026, BH-17 — vorher gewann das mit mehr
    # Lots und die Bild-Lots gingen verloren). Das kostet einen zusaetzlichen Modellaufruf je Seite
    # ueber MIN_ZEICHEN und kann nie schlechter ausgehen als vorher. Kleine
    # Seiten — die Mehrheit — bleiben unberuehrt.
    """
    if not markdown:
        return False
    return MIN_ZEICHEN <= len(markdown) <= MAX_ZEICHEN


async def extrahiere_direkt(
    markdown: str,
    url: str,
    entity_name: str,
    lot_converter,
    lot_cls,
    instruction: str | None = None,
    modell: str | None = None,
) -> list[dict]:
    """Ein einziger Modellaufruf ueber den GANZEN Seitentext.

    Returns:
        Liste von Lot-Dicts, oder [] bei jedem Problem. Der Aufrufer soll
        dadurch nie schlechter dastehen als ohne diesen Versuch.
    """
    try:
        # AENDERUNG [19.09.2026]: BH-35 — Modell des Aufrufers bevorzugen
        modell = modell or _get_active_model()
        antwort = await asyncio.wait_for(
            litellm.acompletion(
                messages=[{
                    "role": "user",
                    "content": (instruction or EXTRACTION_INSTRUCTION)
                    + "\n\n---\n\n" + markdown,
                }],
                **litellm_argumente(modell),
                temperature=0.01,
                max_tokens=MAX_ANTWORT_TOKENS,
                response_format={"type": "json_object"},
            ),
            timeout=LLM_CALL_TIMEOUT,
        )
        roh = antwort.choices[0].message.content
    except Exception as exc:
        logger.warning("[Direkt] Aufruf fehlgeschlagen fuer %s: %s", url, exc)
        return []

    geparst = _parse_json_lenient(roh, url)
    if geparst is None:
        return []

    # Das Modell antwortet in drei Formen, je nach Seite und Tageslaune:
    #   {"lots": [ ... ]}          der Regelfall
    #   [ {...}, {...} ]           blosse Liste
    #   {"product_types": [...]}   ein einzelnes Cocoa-Profil ohne Huelle
    # Die dritte Form fiel in der ersten Fassung heraus, weil .get("lots")
    # None ergab — ein Lot pro Seite ist aber genau der Fall kleiner
    # Roester mit einer einzigen Partie.
    if isinstance(geparst, dict):
        eintraege = geparst.get("lots")
        if eintraege is None:
            eintraege = [geparst] if any(
                feld in geparst for feld in (
                    "coffee_name", "origin_country", "price_fob",
                    "product_types", "bean_source_countries",
                    "product_source_countries", "cocoa_volume_t",
                    "chocolate_volume_t",
                )
            ) else []
    else:
        eintraege = geparst
    if isinstance(eintraege, dict):
        eintraege = [eintraege]
    if not isinstance(eintraege, list):
        return []

    # AENDERUNG [19.09.2026]: BH-18 — Berichtsjahr der Huelle an Lots ohne
    # eigenes Jahr weitergeben (der Konverter bevorzugt das Lot-Jahr).
    seitenjahr = seitenjahr_aus_huelle(geparst)
    lots: list[dict] = []
    for eintrag in eintraege:
        if not isinstance(eintrag, dict):
            continue
        try:
            lots.append(lot_converter(lot_cls.model_validate(eintrag), url, entity_name,
                                      page_year=seitenjahr))
        except Exception:
            # Ein unbrauchbarer Eintrag darf die uebrigen nicht mitnehmen.
            continue

    if lots:
        logger.info("[Direkt] %s: %d Lots gefunden, nachdem die Strategie nichts fand",
                    url, len(lots))
    return lots
