"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Hilfsfunktionen der Extraktion — Anreicherung unvollstaendiger
              Kaffeenamen und semantische Deduplizierung in
              roaster_lot_clean.
              Aus routes_extract.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# routes_extract.py lag bei 535 Zeilen. Beide Funktionen sind reine
# Verarbeitungslogik ohne Endpoint-Bezug und werden von der Roaster-Extraktion
# aufgerufen; die Endpoints bleiben in routes_extract.py.

import logging

from cocoa_lot_fields import COCOA_LOT_CONTENT_FIELDS
from lookup_data import KNOWN_PROCESSING_METHODS, normalize_processing_key
from text_utils import normalisiere_lotname

logger = logging.getLogger(__name__)


# ── Erkennung: der coffee_name ist in Wahrheit etwas anderes ────────────────
_SCREEN_GRADES_AS_NAME = {"aa", "ab", "pb", "e", "c", "tt", "t", "ug"}
# AENDERUNG [25.08.2026]: F-20 des Fix-Plans — aus der SSOT abgeleitet statt
# separat gepflegt. Diese Menge dient nur der Erkennung "der coffee_name ist
# in Wahrheit eine Verarbeitungsmethode" und darf daher nicht driften.
_PROCESSING_AS_NAME = KNOWN_PROCESSING_METHODS


# AENDERUNG [25.08.2026]: F-52 des Fix-Plans — ungenutzte Parameter entfernt.
# variety und processing wurden entgegengenommen, aber nie verwendet. Die
# Signatur suggerierte, die Anreicherung beruecksichtige Sorte und
# Aufbereitung — sie tat es nicht, was bei der Fehlersuche in die Irre fuehrt.
def _enrich_coffee_name(
    coffee_name: str,
    origin_country: str | None,
    region: str | None,
    raw_id: int,
) -> str:
    """Enrich coffee_name wenn nur Screen-Grade oder Processing-Method."""
    name_lower = coffee_name.strip().lower()

    is_screen_grade = name_lower in _SCREEN_GRADES_AS_NAME
    is_processing = normalize_processing_key(coffee_name) in _PROCESSING_AS_NAME

    if not is_screen_grade and not is_processing:
        return coffee_name

    parts: list[str] = []
    if region:
        parts.append(region)
    elif origin_country:
        parts.append(origin_country)

    if is_screen_grade:
        parts.append(coffee_name.upper())
    elif is_processing:
        parts.append(coffee_name.title())

    if parts:
        enriched = " ".join(parts)
    else:
        enriched = f"Lot {raw_id}"

    return enriched


# AENDERUNG [25.08.2026]: F-09 des Fix-Plans — _is_report_url entfernt.
# Root Cause: Das Gate liess nur Lots mit source_type == 'llm' oder einer URL
# nach dem sehr engen Muster /\d{4}-transparency-report durch. Es stammte aus
# der Zeit des Regex-Scrapers und sollte dessen Shop-/Listing-Treffer
# abfangen — dieser Scraper existiert nicht mehr (siehe F-55, README-Drift).
# Heute blockierte es nur noch legitime Daten: manuell ueber die Oberflaeche
# erfasste Lots (source_type 'html', routes_data.py:40) und ueber den
# PDF-Pfad gespeicherte Lots (source_type 'pdf', lot_persistence.py) landeten
# nie in roaster_lot_clean. Der Nutzer bekam beim Anlegen eine Erfolgsmeldung
# und beim Extrahieren "0 Lots extrahiert", ohne erkennbaren Zusammenhang.
# Die verbleibenden Quellen bringen ihre eigenen Qualitaetspruefungen mit:
# lot_persistence.save_lots (Quality Gates) und lot_validator.validate_lot.


def _semantic_dedup_clean(conn) -> int:
    """Entfernt semantische Duplikate aus roaster_lot_clean.

    Gleich sind Lots mit gleichem Roaster, normalisiertem Namen, Land, Jahr
    und Preis. Behalten wird je Gruppe das Lot mit den meisten Angaben.

    AENDERUNG [19.09.2026]: BH-13 des Fix-Plans vom 19.09.2026.
    Root Cause: Gruppiert wurde per SQL nach dem ZEICHENGLEICHEN Namen.
    "Caballero - Geisha Washed" und "Caballero Geisha Washed" (gleiches Jahr,
    gleicher Preis) blieben beide stehen — 43 ueberzaehlige Zeilen. Umgekehrt
    fielen gleichnamige Lots mit verschiedenem Preis zusammen (Quijote fuehrt
    mehrere "Blend washed" verschiedener Kooperativen). Jetzt: gemeinsamer
    Namensschluessel aus text_utils und der Preis im Schluessel.
    """
    # AENDERUNG [09.10.2026]: Cocoa wird anhand seiner eigenen Quellenfelder
    # gruppiert; leere Kaffee-Felder duerfen verschiedene Cocoa-Lieferanten
    # nicht faelschlich zu einem Lot zusammenziehen.
    gruppen: dict[tuple, list[tuple[int, int | None, int]]] = {}
    for zeile in conn.execute("SELECT * FROM roaster_lot_clean").fetchall():
        clean_id, raw_id = zeile["id"], zeile["raw_id"]
        roaster = zeile["roaster_name"]
        cocoa = any(zeile[feld] is not None for feld in COCOA_LOT_CONTENT_FIELDS)
        if cocoa:
            schluessel = (
                "cocoa",
                roaster or "",
                *(zeile[feld] for feld in COCOA_LOT_CONTENT_FIELDS),
                zeile["report_year"],
                zeile["project_name"],
                zeile["lot_number"],
                zeile["exporter_name"],
            )
            richness = sum(
                zeile[feld] is not None for feld in COCOA_LOT_CONTENT_FIELDS
            ) + sum(
                zeile[feld] is not None
                for feld in ("report_year", "project_name", "lot_number", "exporter_name")
            )
        else:
            name, land, jahr, preis = (
                zeile["coffee_name"], zeile["origin_country"],
                zeile["report_year"], zeile["price_fob"],
            )
            schluessel = (
                "coffee",
                roaster or "",
                normalisiere_lotname(name),
                land or "",
                jahr or 0,
                round(preis, 2) if preis is not None else None,
            )
            richness = sum(
                zeile[feld] is not None
                for feld in (
                    "variety", "processing_method", "producer", "volume_kg",
                    "price_fob", "cooperative", "ico_number",
                )
            ) + int(
                zeile["region"] is not None or zeile["region_cooperative"] is not None
            )
        gruppen.setdefault(schluessel, []).append((clean_id, raw_id, richness))

    deleted = 0
    for mitglieder in gruppen.values():
        if len(mitglieder) < 2:
            continue
        # Reichstes Lot zuerst, bei Gleichstand das aeltere (kleinere id).
        members = sorted(mitglieder, key=lambda m: (-m[2], m[0]))
        # members[0] (hoechste richness) wird behalten, Rest geloescht
        for member in members[1:]:
            clean_id, raw_id = member[0], member[1]
            # AENDERUNG [25.08.2026]: F-25a des Fix-Plans — Matches zuerst.
            # Root Cause: lot_match.roaster_lot_id ist ein Foreign Key auf
            # roaster_lot_clean(id). Bei PRAGMA foreign_keys=ON scheiterte das
            # DELETE, sobald ein Match auf die Zeile zeigte (Ablauf in der
            # Praxis: extrahieren -> POST /api/match -> erneut extrahieren).
            # Der IntegrityError wurde vom aeusseren except gefangen und als
            # HTTP 500 gemeldet — NACHDEM die Transaktion zurueckgerollt war,
            # also war auch die gesamte erfolgreiche Extraktion verloren.
            # Dasselbe Muster wurde fuer rescrape_reset in 1e73c8b bereits
            # etabliert (routes_pipeline.py).
            conn.execute(
                "DELETE FROM lot_match WHERE roaster_lot_id = ?", (clean_id,)
            )
            conn.execute("DELETE FROM roaster_lot_clean WHERE id = ?", (clean_id,))
            # AENDERUNG [25.08.2026]: F-25b — Roh-Zeile dauerhaft markieren.
            # Root Cause: Die Auswahl in extract_roaster_data lautet "alle
            # processed=1, die nicht als raw_id in clean stehen". Der Dedup
            # loeschte die Clean-Zeile, ohne das im Rohbestand zu vermerken —
            # beim naechsten Lauf wurden dieselben Zeilen erneut eingefuegt und
            # erneut geloescht. Im Produktivbestand betraf das gemessen 387 von
            # 1187 Zeilen, bei JEDEM Aufruf.
            if raw_id is not None:
                conn.execute(
                    "UPDATE roaster_lot_raw SET dedup_skipped = 1 WHERE id = ?",
                    (raw_id,),
                )
            deleted += 1

    return deleted

# ── Aufnahmekriterium fuer roaster_lot_clean ─────────────────────────────────
# AENDERUNG [26.08.2026]: clean nimmt nur noch auswertbare Lots auf.
# Beschluss vom 26.08.2026 nach der Pruefung des Crawls vom Vortag: raw bleibt
# das vollstaendige Archiv, clean die Arbeitsmenge. Von 1071 Lots trugen 42
# ausser dem Namen KEIN einziges Feld und 98 hoechstens eines — damit laesst
# sich weder rechnen noch vergleichen.
#
# Verlangt werden die drei Felder, ohne die keine Auswertung moeglich ist:
#   Herkunft — sonst laesst sich das Lot keinem Ursprung zuordnen
#   Preis    — der eigentliche Gegenstand der Transparenzauswertung
#   Jahr     — sonst laesst sich nichts in eine Zeitreihe einordnen
#
# AENDERUNG [26.08.2026]: Menge ist KEIN Pflichtfeld mehr.
# Sie war es zunaechst, weil ein Mengenvergleich sonst unmoeglich ist. Der
# Gap-Fill-Lauf vom 26.08.2026 hat aber gezeigt, dass sie sich nicht
# beschaffen laesst: volume_kg wuchs um GENAU EINS bei rund 400 Versuchen.
# Roester veroeffentlichen Herkunft, Preis und Erzeuger — aber selten, wie
# viel sie gekauft haben.
# Gemessen: 110 Lots tragen Herkunft, Preis UND Jahr und scheiterten allein an
# der Menge. Fuer einen Preisvergleich ist ein FOB-Preis je Kilogramm mit
# Herkunft und Jahr vollstaendig aussagekraeftig; die Partiegroesse braucht
# man erst zur Volumengewichtung. Sie wird weiterhin erfasst und normalisiert,
# entscheidet aber nicht mehr ueber die Aufnahme.
#
# Kein Datenverlust: die uebrigen Lots bleiben in roaster_lot_raw. Das
# Gap-Filling arbeitet auf raw und kann fehlende Felder nachtragen; der
# naechste Extraktionslauf uebernimmt die dann vollstaendigen Lots
# automatisch, weil er alle raw-Zeilen waehlt, die noch nicht in clean stehen.
CLEAN_PFLICHTFELDER = ("Herkunft", "Preis", "Jahr")


def fehlende_pflichtfelder(origin_country, price_fob, report_year) -> list[str]:
    """Liefert die Pflichtfelder, die dem Lot fehlen — leer heisst aufnehmen.

    Erwartet die bereits NORMALISIERTEN Werte: ein Land ist zu diesem
    Zeitpunkt bereits kanonisiert.

    AENDERUNG [26.08.2026]: volume_kg ist aus der Signatur entfernt statt
    ungenutzt stehenzubleiben. Ein Parameter, der nichts bewirkt, suggeriert
    eine Pruefung, die nicht stattfindet — genau der Fall, den F-52 des
    Fix-Plans an anderer Stelle beseitigt hat.
    """
    fehlt = []
    if not (origin_country and str(origin_country).strip()):
        fehlt.append("Herkunft")
    if price_fob is None:
        fehlt.append("Preis")
    if report_year is None:
        fehlt.append("Jahr")
    return fehlt
