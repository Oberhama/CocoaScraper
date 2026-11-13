"""
Author: rahn
Datum: 02.11.2026
Version: 1.0
Beschreibung: Fasst die Teilprofile eines Herstellers (je Seite/Dokument) zu
              genau einem Profil zusammen.
"""
# AENDERUNG [02.11.2026]: Test 2 — eine Zeile pro Hersteller/Domain. Die
# Regeln stehen hier an einer Stelle, damit Crawl-Ende, Timeout-Pfad und
# erneuter Crawl (Upsert) dasselbe Ergebnis liefern.
#
# Regeln:
#   - Listenfelder: Vereinigung, Reihenfolge erhalten, Gross-/Kleinschreibung
#     ignoriert.
#   - Zahlenfelder (Tonnen, Prozent): Wert mit dem neuesten report_year; bei
#     Gleichstand gewinnt der frueher uebergebene Wert. Weicht ein spaeterer
#     Wert ab, wird der Konflikt im Log vermerkt.
#   - Label-Unternehmensflags: True gewinnt.
#   - Textfelder (label_company_specific, reported_product_scope): mit "; "
#     verbunden, Duplikate entfernt.
#   - report_year: Maximum.

import json
import logging

from cocoa_profile_fields import (
    COCOA_LABEL_COMPANY_FIELDS,
    COCOA_LABEL_PCT_FIELDS,
    COCOA_LIST_FIELDS,
    COCOA_TONNE_FIELDS,
)

logger = logging.getLogger(__name__)

_ZAHLENFELDER = (*COCOA_TONNE_FIELDS, *COCOA_LABEL_PCT_FIELDS)
_TEXTFELDER = ("label_company_specific", "reported_product_scope")


def _als_liste(wert) -> list:
    if wert is None:
        return []
    if isinstance(wert, str):
        wert = json.loads(wert)
    if not isinstance(wert, list):
        raise ValueError(f"JSON-Liste erwartet, erhalten: {type(wert).__name__}")
    return wert


def _vereinige_liste(profile: list[dict], feld: str) -> str | None:
    gesehen: set[str] = set()
    ergebnis: list = []
    for profil in profile:
        for eintrag in _als_liste(profil.get(feld)):
            schluessel = str(eintrag).strip().lower()
            if schluessel and schluessel not in gesehen:
                gesehen.add(schluessel)
                ergebnis.append(eintrag)
    return json.dumps(ergebnis, ensure_ascii=False) if ergebnis else None


def _waehle_zahl(profile: list[dict], feld: str, firma: str):
    """Wert des neuesten Jahres; bei Gleichstand der erste Fund."""
    kandidaten = [
        (p.get("report_year") or 0, i, p[feld])
        for i, p in enumerate(profile) if p.get(feld) is not None
    ]
    if not kandidaten:
        return None
    gewaehlt = min(kandidaten, key=lambda k: (-k[0], k[1]))
    abweichend = {k[2] for k in kandidaten if k[2] != gewaehlt[2]}
    if abweichend:
        logger.warning(
            "Cocoa-Profil %s: %s widerspruechlich (gewaehlt %s, abweichend %s)",
            firma, feld, gewaehlt[2], sorted(abweichend),
        )
    return gewaehlt[2]


def _verbinde_text(profile: list[dict], feld: str) -> str | None:
    teile: list[str] = []
    for profil in profile:
        wert = (profil.get(feld) or "").strip()
        if wert and wert.lower() not in (t.lower() for t in teile):
            teile.append(wert)
    return "; ".join(teile) if teile else None


def fasse_profile_zusammen(profile: list[dict]) -> list[dict]:
    """Gibt eine Liste mit hoechstens einem zusammengefassten Profil zurueck.

    Die Reihenfolge der Eingabe bestimmt die Prioritaet bei Gleichstand.
    """
    profile = [p for p in profile if p]
    if not profile:
        return []
    erstes = profile[0]
    firma = erstes.get("roaster_name") or erstes.get("company") or ""
    ergebnis: dict = {
        "company": next(
            (p["company"] for p in profile if p.get("company")), firma
        ),
        "roaster_name": erstes.get("roaster_name"),
        "source_url": erstes.get("source_url"),
        "source_type": erstes.get("source_type", "llm"),
    }
    jahre = [p["report_year"] for p in profile if p.get("report_year")]
    if jahre:
        ergebnis["report_year"] = max(jahre)
    for feld in COCOA_LIST_FIELDS:
        wert = _vereinige_liste(profile, feld)
        if wert is not None:
            ergebnis[feld] = wert
    for feld in _ZAHLENFELDER:
        wert = _waehle_zahl(profile, feld, firma)
        if wert is not None:
            ergebnis[feld] = wert
    for feld in COCOA_LABEL_COMPANY_FIELDS:
        werte = [p[feld] for p in profile if p.get(feld) is not None]
        if werte:
            ergebnis[feld] = int(any(werte))
    for feld in _TEXTFELDER:
        wert = _verbinde_text(profile, feld)
        if wert is not None:
            ergebnis[feld] = wert
    return [ergebnis]
