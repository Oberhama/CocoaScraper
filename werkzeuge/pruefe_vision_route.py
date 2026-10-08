"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Prueft, ob eine RoutingPanel-Route wirklich Bilder liest.
              Aufruf:  python werkzeuge/pruefe_vision_route.py <route> [...]
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Beim Test der vorhandenen Routes am 26.08.2026 zeigte sich: ein Textmodell
# lehnt Bildeingabe nicht unbedingt ab. free@mix und gpt-oss-120b@free
# antworteten mit HTTP 200 und "Ich kann das Bild leider nicht sehen" — der
# Bildanteil wurde stillschweigend verworfen.
# Fuer CSCTS waere das fatal: jede PDF-Seite "gelingt" und liefert null Lots.
# Ein HTTP 200 genuegt deshalb NICHT als Nachweis. Dieses Skript prueft, ob
# das Modell einen Wert nennt, der ausschliesslich im Bild steht.

import base64
import io
import json
import os
import sys
import urllib.error
import urllib.request

ERWARTETER_WERT = "7.42"


def _testbild() -> str:
    """Ein Bild, dessen Inhalt nur durch Hinsehen zu erfahren ist."""
    from PIL import Image, ImageDraw

    bild = Image.new("RGB", (420, 130), "white")
    stift = ImageDraw.Draw(bild)
    stift.text((16, 20), "CSCTS Testbild", fill="black")
    stift.text((16, 55), f"Preis: {ERWARTETER_WERT} USD/kg", fill="black")
    stift.text((16, 90), "Herkunft: Kolumbien", fill="black")
    puffer = io.BytesIO()
    bild.save(puffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(puffer.getvalue()).decode()


def pruefe(route: str, basis: str, token: str, bild_uri: str) -> tuple[bool, str]:
    nutzlast = {
        "model": route,
        "messages": [{"role": "user", "content": [
            {"type": "text",
             "text": "Welcher Preis steht im Bild? Antworte nur mit der Zahl."},
            {"type": "image_url", "image_url": {"url": bild_uri}},
        ]}],
        "max_tokens": 300,
    }
    anfrage = urllib.request.Request(
        f"{basis}/chat/completions", data=json.dumps(nutzlast).encode(),
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(anfrage, timeout=120) as antwort:
            daten = json.load(antwort)
            modell = antwort.headers.get("x-rp-model", "?")
            fallback = antwort.headers.get("x-rp-fallback", "false")
    except urllib.error.HTTPError as fehler:
        return False, f"HTTP {fehler.code}: {fehler.read().decode()[:130]}"
    except Exception as fehler:
        return False, f"{type(fehler).__name__}: {fehler}"

    inhalt = (daten["choices"][0]["message"]["content"] or "").strip()
    einzeilig = inhalt.replace("\n", " ")[:60]
    if ERWARTETER_WERT in inhalt:
        return True, f"liest Bilder [{modell}, fallback={fallback}] {einzeilig!r}"
    # Der gefaehrliche Fall: Antwort da, Bild ignoriert.
    return False, (f"ANTWORTET, LIEST ABER NICHT [{modell}] {einzeilig!r}")


def main() -> int:
    routen = sys.argv[1:]
    if not routen:
        print("Aufruf: python werkzeuge/pruefe_vision_route.py <route> [<route> ...]")
        return 2

    token = os.environ.get("ROUTINGPANEL_TOKEN")
    if not token:
        try:
            from dotenv import load_dotenv
            load_dotenv(os.path.join(os.getcwd(), ".env"))
            token = os.environ.get("ROUTINGPANEL_TOKEN")
        except ImportError:
            pass
    if not token:
        print("ROUTINGPANEL_TOKEN fehlt (.env oder Umgebung).")
        return 2

    # AENDERUNG [26.08.2026]: Basis-URL aus provider_routing beziehen.
    # Eine zweite Vorgabe hier waere beim naechsten Umzug des Panels
    # auseinandergelaufen — die Pruefung haette dann eine andere Adresse
    # getestet als die Anwendung benutzt.
    sys.path.insert(0, os.getcwd())
    from provider_routing import routingpanel_url

    basis = routingpanel_url()
    bild = _testbild()
    print(f"Endpoint: {basis}\nTestwert im Bild: {ERWARTETER_WERT}\n")
    alle_gut = True
    for route in routen:
        gut, meldung = pruefe(route, basis, token, bild)
        alle_gut &= gut
        print(f"  {'OK   ' if gut else 'NEIN '} {route:24s} {meldung}")
    print()
    print("Alle geprueften Routen lesen Bilder." if alle_gut
          else "Mindestens eine Route ist fuer Vision NICHT geeignet.")
    return 0 if alle_gut else 1


if __name__ == "__main__":
    raise SystemExit(main())
