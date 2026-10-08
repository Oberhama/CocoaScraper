"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Einheitliche Fehlerantworten fuer die API. Protokolliert den
              vollstaendigen Fehler und liefert dem Client nur eine fachliche
              Meldung plus Referenz-ID.
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-39 des Fix-Plans.
# Root Cause: An elf Stellen ging der rohe Ausnahmetext an den Client und
# wurde dort per Toast angezeigt (static/js/app.js). SQLite-Fehler enthalten
# Tabellen- und Spaltennamen, Datei- und httpx-Fehler absolute Pfade
# (C:\\Users\\rahn\\...), und app.test_model_connection reichte sogar
# resp.text[:200] der OpenRouter-Antwort weiter. Fuer ein internes Werkzeug
# waere das vertretbar, aber es ist auch schlicht unbrauchbar: der Nutzer kann
# mit "no such column: foo" nichts anfangen.
#
# Neu: Der vollstaendige Fehler geht in error_log und ins Server-Log, der
# Client bekommt eine fachliche Meldung und eine Referenz-ID, mit der sich der
# Eintrag im Fehler-Log wiederfinden laesst. Fuer die Entwicklung laesst sich
# der Volltext ueber CSCTS_DEBUG=1 weiterhin durchreichen.

import logging
import os
import uuid

from fastapi import HTTPException

from helpers import log_error

logger = logging.getLogger(__name__)

# Volltext an den Client durchreichen (nur fuer die Fehlersuche gedacht).
DEBUG_FEHLER = os.getenv("CSCTS_DEBUG", "0") == "1"


def fehler_referenz() -> str:
    """Kurze, eindeutige Referenz fuer einen Fehlervorfall."""
    return uuid.uuid4().hex[:8]


def melde_fehler(modul: str, fachlich: str, exc: Exception,
                 url: str | None = None) -> str:
    """Protokolliert einen Fehler und liefert die Client-Meldung.

    Args:
        modul: Modulname fuer error_log
        fachlich: Was fachlich nicht geklappt hat, in ganzen Worten
        exc: die aufgetretene Ausnahme
        url: optionale Quell-URL fuer error_log

    Returns:
        Die Meldung, die an den Client gehen darf.
    """
    ref = fehler_referenz()
    logger.exception("[%s] %s (ref=%s)", modul, fachlich, ref)
    log_error(modul, "exception", f"[{ref}] {fachlich}: {exc}", url)
    if DEBUG_FEHLER:
        return f"{fachlich} (ref {ref}): {exc}"
    return f"{fachlich} Details im Fehler-Log unter der Referenz {ref}."


def http_fehler(modul: str, fachlich: str, exc: Exception,
                status_code: int = 500) -> HTTPException:
    """Baut eine HTTPException mit generalisierter Meldung."""
    return HTTPException(status_code=status_code,
                         detail=melde_fehler(modul, fachlich, exc))
