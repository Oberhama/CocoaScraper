"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Setzt die Oberflaeche aus Huelle und Seitenfragmenten zusammen.
              Der Browser erhaelt dasselbe HTML wie zuvor aus einer Datei.
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# static/index.html lag bei 967 Zeilen und enthielt 14 Seiten in einer Datei.
#
# Bewusst SERVERSEITIG zusammengesetzt statt per fetch() im Browser: das
# Projekt hat keinen Build-Schritt, und alle Skripte greifen ueber
# document.getElementById auf Elemente zu, die beim Laden vorhanden sein
# muessen. Ein clientseitiges Nachladen haette die Startreihenfolge
# umgestellt — ein Umbau mit echtem Ausfallrisiko fuer eine reine
# Groessenfrage. So aendert sich am ausgelieferten Dokument nichts; genau das
# prueft tests/test_frontend_assembly.py Zeile fuer Zeile.

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
SHELL = STATIC_DIR / "shell.html"
PAGES_DIR = STATIC_DIR / "pages"
PLATZHALTER = "<!-- SEITEN -->\n"

# Reihenfolge ist Semantik: sie bestimmt die Reihenfolge im Dokument und damit,
# welche Seite bei gleichem CSS gewinnt. Deshalb explizit und nicht per glob.
SEITEN = (
    "page-dashboard",
    "page-roaster-domains",
    "page-importer-domains",
    "page-pipeline",
    "page-normalization",
    "page-data-explorer",
    "page-matching",
    "page-exporter-mapping",
    "page-trade-data",
    "page-ico-detection",
    "page-export",
    "page-runs",
    "page-errors",
    "page-settings",
)


def baue_index_html() -> str:
    """Liefert das vollstaendige Dokument.

    Fehlt eine Datei, bricht der Aufruf ab statt eine halbe Oberflaeche
    auszuliefern — eine fehlende Seite waere im Browser nur als toter
    Navigationspunkt sichtbar und entsprechend schwer zu finden.
    """
    try:
        huelle = SHELL.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Huelle {SHELL} nicht lesbar: {exc}") from exc

    if PLATZHALTER not in huelle:
        raise RuntimeError(
            f"Platzhalter {PLATZHALTER.strip()} fehlt in {SHELL} — "
            f"die Seiten haetten keinen Einfuegepunkt."
        )

    teile = []
    for name in SEITEN:
        pfad = PAGES_DIR / f"{name}.html"
        try:
            teile.append(pfad.read_text(encoding="utf-8"))
        except OSError as exc:
            raise RuntimeError(f"Seitenfragment {pfad} nicht lesbar: {exc}") from exc

    return huelle.replace(PLATZHALTER, "".join(teile), 1)
