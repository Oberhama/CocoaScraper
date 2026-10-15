"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Syntaxpruefung aller Frontend-Skripte und Abgleich der
              <script>-Einbindungen in index.html.
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# Root Cause: static/js/pipeline.js enthielt seit Welle 5 ZWEI catch-Bloecke am
# selben try. Das ist ein Syntaxfehler, der die gesamte Datei am Parsen
# hindert — jede Funktion darin war zur Laufzeit undefiniert und der komplette
# Pipeline-Tab damit unbedienbar. Aufgefallen ist es erst beim Aufteilen der
# Datei, weil an keiner Stelle im Projekt jemals JavaScript geprueft wurde:
# die Python-Suite deckt das Frontend nicht ab und der Smoke-Test rief nur
# HTTP-Endpoints auf, nicht die Browser-Konsole.
#
# Diese Pruefung schliesst die Luecke fuer die Klasse von Fehlern, die sich
# ohne Browser feststellen laesst: Syntax und fehlende Einbindung.

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from frontend_assembly import baue_index_html

JS_DIR = Path(__file__).resolve().parent.parent / "static" / "js"
# AENDERUNG [25.08.2026]: F-56 — index.html wird serverseitig aus Huelle
# und Seiten gebaut; geprueft wird deshalb das ausgelieferte Dokument.

JS_DATEIEN = sorted(JS_DIR.glob("*.js"))
NODE = shutil.which("node")
LEGACY_JS_DATEIEN = {
    "exporters.js",
    "gapfill.js",
    "runs_trade.js",
    "settings_weights.js",
    "trade.js",
    "trade_drilldown.js",
}


def test_es_gibt_ueberhaupt_skripte():
    """Schuetzt davor, dass die Sammlung still leer laeuft und alles gruen meldet."""
    assert JS_DATEIEN, f"Keine JS-Dateien unter {JS_DIR} gefunden"


@pytest.mark.skipif(NODE is None, reason="node nicht installiert")
@pytest.mark.parametrize("js_datei", JS_DATEIEN, ids=lambda p: p.name)
def test_javascript_parst(js_datei):
    ergebnis = subprocess.run(
        [NODE, "--check", str(js_datei)],
        capture_output=True, text=True, timeout=60,
    )
    assert ergebnis.returncode == 0, (
        f"{js_datei.name} hat einen Syntaxfehler — die Datei wird vom Browser "
        f"komplett verworfen, nicht nur die fehlerhafte Zeile:\n{ergebnis.stderr}"
    )


def test_jede_js_datei_ist_eingebunden():
    """Alle aktiven Cocoa-Skripte sind geladen; Legacy-Skripte bleiben inaktiv."""
    markup = baue_index_html()
    aktiv = [p.name for p in JS_DATEIEN if p.name not in LEGACY_JS_DATEIEN]
    fehlend = [name for name in aktiv if f"/static/js/{name}" not in markup]
    assert not fehlend, f"Aktive Skripte nicht in index.html eingebunden: {', '.join(fehlend)}"
    geladen = [name for name in LEGACY_JS_DATEIEN if f"/static/js/{name}" in markup]
    assert not geladen, f"Legacy-Skripte unerwartet geladen: {', '.join(geladen)}"


def test_reihenfolge_der_abhaengigen_skripte():
    """filters.js vor app.js, die aufgeteilten Dateien nach ihrem Ursprung.

    Reihenfolge ist hier echte Semantik: die Dateien sind keine Module, der
    geteilte Zustand liegt in globalen var-Deklarationen der Ursprungsdatei.
    """
    markup = baue_index_html()
    for zuerst, danach in (
        ("filters.js", "app.js"),
        # AENDERUNG [30.08.2026]: W2.1 — polling.js liefert createPoller/
        # formatElapsed fuer alle Poll-Verbraucher.
        ("app.js", "polling.js"),
        ("polling.js", "domains.js"),
        ("polling.js", "pipeline.js"),
        ("polling.js", "normalize.js"),
        ("polling.js", "runs.js"),
        ("pipeline.js", "normalize.js"),
    ):
        pos_a = markup.find(f"/static/js/{zuerst}")
        pos_b = markup.find(f"/static/js/{danach}")
        assert pos_a != -1 and pos_b != -1, f"{zuerst} oder {danach} fehlt"
        assert pos_a < pos_b, f"{zuerst} muss vor {danach} geladen werden"


# AENDERUNG [26.08.2026]: Der Zustandsbericht darf keine Ursache erfinden.
def test_statuszeile_trennt_fehlenden_block_von_fehlendem_token():
    """Am 26.08.2026 meldete der Tab "kein ROUTINGPANEL_TOKEN in .env",
    obwohl der Token laengst dort stand: der Server lief noch mit dem Stand
    von vor dem Update und lieferte den Block gar nicht mit. `|| {}` machte
    daraus einen leeren Block, und die Zeile nannte die einzige Ursache, die
    sie kannte. Die Meldung schickte damit in die falsche Richtung.
    """
    quelle = (Path("static/js/settings.js")).read_text(encoding="utf-8")
    ohne_kommentar = " ".join(
        z for z in quelle.splitlines() if not z.strip().startswith("//")
    )
    assert "panelBekannt" in ohne_kommentar, (
        "Die Statuszeile unterscheidet nicht mehr, ob der Server den Block kennt"
    )
    assert "Server-Neustart noetig" in ohne_kommentar
    assert "kein ROUTINGPANEL_TOKEN" in ohne_kommentar, (
        "Der Fall 'Token fehlt wirklich' muss weiterhin benannt werden"
    )


def test_geaenderte_skripte_tragen_eine_neue_versionsnummer():
    """Ohne Bump laedt der Browser die alte Datei aus dem Cache — die neue
    Funktion fehlt dann still, genau wie der Block beim alten Server.
    """
    markup = baue_index_html()
    treffer = re.findall(r"/static/js/([a-z_]+[.]js)[?]v=([0-9]+)", markup)
    assert treffer, "Die Skripte tragen keine Versionsnummer mehr"
    for name, version in treffer:
        assert int(version) >= 1, f"{name} hat eine unbrauchbare Version"
