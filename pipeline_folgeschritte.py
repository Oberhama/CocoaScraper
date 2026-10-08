"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Folgeschritte nach Crawl und Gap-Fill — Extraktion raw->clean,
              Normalisierung und Matching in fester Reihenfolge.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-46 des Fix-Plans vom 19.09.2026.
# Root Cause: Die Folgeschritte waren nirgends verkettet. Die Gesamt-Pipeline
# im Frontend endete nach der Extraktion (Normalisierung und Matching fehlten),
# und ein einzelner Crawl loeste gar nichts aus. Nach dem Crawl vom 30.08.2026
# blieben 235 Roaster-Lots, 1737 Importer-Lots und das gesamte Matching liegen,
# bis der Lauf am 19.09.2026 von Hand nachgeholt wurde.
# Die Schritte sind idempotent (im Lauf vom 19.09.2026 belegt: Extraktion
# waehlt nur neue raw-Zeilen, die Einheiten-Normalisierung fuellt nur leere
# Felder) und duerfen daher nach jedem Job laufen.
# Der ICO-Scan fehlt bewusst: er haelt Datumsangaben fuer ICO-Nummern (BH-29).

import logging

from fastapi.responses import JSONResponse

from error_responses import melde_fehler
from helpers import log_audit
from routes_data import run_matching
from routes_extract import extract_importer_data, extract_roaster_data
from routes_normalize import normalize_countries, normalize_species, normalize_units

logger = logging.getLogger(__name__)

FOLGESCHRITTE = (
    ("extract_roasters", extract_roaster_data),
    ("extract_importers", extract_importer_data),
    ("normalize_units", normalize_units),
    ("normalize_countries", normalize_countries),
    ("normalize_species", normalize_species),
    ("match", run_matching),
)


def fuehre_folgeschritte_aus(anlass: str) -> dict:
    """Fuehrt die Folgeschritte der Reihe nach aus.

    Scheitert ein Schritt, endet die Kette dort: das Matching soll nicht auf
    einem halb aktualisierten Stand laufen.

    Args:
        anlass: wofuer die Schritte laufen (fuer das Audit-Log).

    Returns:
        Je Schritt dessen Antwort; bei Abbruch zusaetzlich "abgebrochen_bei".
    """
    ergebnisse: dict = {}
    for name, schritt in FOLGESCHRITTE:
        try:
            antwort = schritt()
            if isinstance(antwort, JSONResponse):
                # Die Routen melden Fehler teils als JSONResponse statt Ausnahme.
                ergebnisse[name] = {"error": antwort.body.decode("utf-8", "replace")}
            else:
                ergebnisse[name] = antwort
        except Exception as exc:
            ergebnisse[name] = {"error": melde_fehler(
                "pipeline", f"Folgeschritt '{name}' ist fehlgeschlagen.", exc)}
        if isinstance(ergebnisse[name], dict) and ergebnisse[name].get("error"):
            ergebnisse["abgebrochen_bei"] = name
            logger.error("[Pipeline] Folgeschritte nach %s bei %s abgebrochen", anlass, name)
            break
    # Eine lesbare Zeile fuer Pipeline-Log und Audit-Log.
    zusammenfassung = " | ".join(
        f"{name}: {antwort.get('error') or antwort.get('message', 'ok')}"
        for name, antwort in ergebnisse.items() if isinstance(antwort, dict)
    )
    if "abgebrochen_bei" in ergebnisse:
        zusammenfassung += f" — abgebrochen bei {ergebnisse['abgebrochen_bei']}"
    ergebnisse["message"] = zusammenfassung
    log_audit("pipeline_folgeschritte", f"{anlass}: {zusammenfassung}"[:1000])
    return ergebnisse
