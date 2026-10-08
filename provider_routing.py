"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Loest eine gespeicherte Modellkennung in die Angaben auf, die
              LiteLLM fuer den Aufruf braucht — Modellname, Basis-URL und
              Schluessel. Unterstuetzt OpenRouter (Vorgabe) und das eigene
              RoutingPanel als zusaetzlichen Anbieter.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
#
# Bis hierher ging jeder Modellaufruf fest an OpenRouter: fuenf Stellen setzten
# jeweils selbst das Praefix "openrouter/" und reichten OPENROUTER_API_KEY
# durch. Ein zweiter Anbieter waere an jeder dieser Stellen einzeln
# nachzuziehen gewesen — dieselbe Vervielfaeltigung, die bei den Zaehlern
# dreimal zum selben Fehler gefuehrt hat (siehe verarbeitungsergebnis.py).
#
# Das RoutingPanel (C:\\Temp\\RoutingPanel) ist ein OpenAI-kompatibler
# Routing-Layer, der Ketten aus mehreren Anbietern zentral verwaltet. Fuer
# CSCTS ist er BEWUSST eine ZUSAETZLICHE Moeglichkeit, kein Ersatz: er laeuft
# derzeit nur lokal, und faellt der Container aus, muss der direkte Weg ueber
# OpenRouter weiter funktionieren.
#
# Erkennung am gespeicherten Wert:
#   "routingpanel:vision"          -> Route "vision" ueber das LOKALE Panel
#   "gateway:standard"             -> Route "standard" ueber das VPS-Panel
#   "google/gemini-3.7-flash"      -> unveraendert ueber OpenRouter
#
# Ohne Praefix bleibt alles wie bisher — bestehende Einstellungen brechen
# nicht, und ohne konfiguriertes Panel ist der Weg schlicht nicht waehlbar.
#
# AENDERUNG [30.08.2026]: Zweite RoutingPanel-Instanz auf dem VPS
# (https://routingpanel.geodev.ch/v1) als DRITTEN Anbieter angebunden.
# Gleiches Protokoll wie das lokale Panel (OpenAI-kompatibel, model-Feld =
# Routenname, GET /models listet die freigegebenen Routen), nur andere
# Basis-URL und ein eigener Projekt-Token ("rp_...", Env LLM_GATEWAY_TOKEN
# gemaess Anbindungs-Anleitung). Beide Instanzen laufen bewusst NEBENEINANDER:
# das lokale Panel bleibt in der Testphase, das VPS-Panel kommt zusaetzlich —
# und faellt eines aus, muss OpenRouter weiter funktionieren.

import logging
import os
from dataclasses import dataclass

logger = logging.getLogger(__name__)

ROUTINGPANEL_PRAEFIX = "routingpanel:"
_ROUTINGPANEL_URL_VORGABE = "http://127.0.0.1:8080/v1"
GATEWAY_PRAEFIX = "gateway:"
_GATEWAY_URL_VORGABE = "https://routingpanel.geodev.ch/v1"
_OPENROUTER_URL = "https://openrouter.ai/api/v1"


@dataclass(frozen=True)
class Modellaufloesung:
    """Alles, was ein LiteLLM-Aufruf ueber den gewaehlten Anbieter braucht."""

    litellm_modell: str
    api_key: str
    api_base: str | None
    anbieter: str
    modellname: str

    @property
    def ist_routingpanel(self) -> bool:
        return self.anbieter == "routingpanel"

    # AENDERUNG [30.08.2026]: beide Panel-Instanzen (lokal + VPS) unter einem
    # Begriff — fuer Stellen, die nur "Route ueber ein Panel" von "direktes
    # OpenRouter-Modell" unterscheiden muessen.
    @property
    def ist_panel(self) -> bool:
        return self.anbieter in ("routingpanel", "gateway")

    @property
    def chat_url(self) -> str:
        """Endpoint fuer einen direkten HTTP-Aufruf ohne LiteLLM.

        Beide Anbieter sprechen das OpenAI-Protokoll — der Unterschied liegt
        allein in der Basis-URL. Ohne diese Eigenschaft muesste jede Stelle,
        die selbst per requests aufruft, sie erneut hartkodieren; genau so
        blieb der Modelltest beim ersten Anlauf auf OpenRouter stehen.
        """
        basis = self.api_base or _OPENROUTER_URL
        return f"{basis}/chat/completions"

    @property
    def kopfzeilen(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"}


def routingpanel_url() -> str:
    """Basis-URL des Panels (endet auf /v1)."""
    return os.environ.get("ROUTINGPANEL_URL", _ROUTINGPANEL_URL_VORGABE).rstrip("/")


def routingpanel_token() -> str:
    return os.environ.get("ROUTINGPANEL_TOKEN", "")


def routingpanel_verfuegbar() -> bool:
    """Ist ein Panel-Token hinterlegt? Ohne Token ist der Weg nicht waehlbar."""
    return bool(routingpanel_token())


# ── VPS-Panel ("Gateway") — zweite RoutingPanel-Instanz ─────────────────────

def gateway_url() -> str:
    """Basis-URL des VPS-Panels (endet auf /v1)."""
    return os.environ.get("LLM_GATEWAY_URL", _GATEWAY_URL_VORGABE).rstrip("/")


def gateway_token() -> str:
    return os.environ.get("LLM_GATEWAY_TOKEN", "")


def gateway_verfuegbar() -> bool:
    """Ist ein Gateway-Token hinterlegt? Ohne Token ist der Weg nicht waehlbar."""
    return bool(gateway_token())


def ist_routingpanel_modell(modell: str | None) -> bool:
    return bool(modell) and modell.startswith(ROUTINGPANEL_PRAEFIX)


def ist_gateway_modell(modell: str | None) -> bool:
    return bool(modell) and modell.startswith(GATEWAY_PRAEFIX)


def route_aus_modell(modell: str) -> str:
    """Liefert den reinen Route-Namen ohne Praefix (beide Panel-Praefixe)."""
    if ist_routingpanel_modell(modell):
        return modell[len(ROUTINGPANEL_PRAEFIX):]
    if ist_gateway_modell(modell):
        return modell[len(GATEWAY_PRAEFIX):]
    return modell


def loese_modell_auf(modell: str) -> Modellaufloesung:
    """Bestimmt Anbieter, Modellnamen, Schluessel und Basis-URL.

    Raises:
        RuntimeError: wenn der noetige Schluessel fehlt — bewusst Fail-Fast
            statt eines Aufrufs, der erst beim Anbieter mit 401 scheitert.
    """
    if ist_routingpanel_modell(modell):
        token = routingpanel_token()
        if not token:
            raise RuntimeError(
                "ROUTINGPANEL_TOKEN fehlt in der .env — das Modell "
                f"'{modell}' laesst sich nicht aufrufen."
            )
        # Das Panel spricht das OpenAI-Protokoll; der Route-Name steht im
        # model-Feld. LiteLLM braucht dafuer das Praefix "openai/" plus die
        # api_base — sonst wuerde es bei OpenAI selbst anfragen.
        return Modellaufloesung(
            litellm_modell=f"openai/{route_aus_modell(modell)}",
            api_key=token,
            api_base=routingpanel_url(),
            anbieter="routingpanel",
            modellname=route_aus_modell(modell),
        )

    # AENDERUNG [30.08.2026]: VPS-Panel — gleiches Protokoll, eigener Token.
    if ist_gateway_modell(modell):
        token = gateway_token()
        if not token:
            raise RuntimeError(
                "LLM_GATEWAY_TOKEN fehlt in der .env — das Modell "
                f"'{modell}' laesst sich nicht aufrufen."
            )
        return Modellaufloesung(
            litellm_modell=f"openai/{route_aus_modell(modell)}",
            api_key=token,
            api_base=gateway_url(),
            anbieter="gateway",
            modellname=route_aus_modell(modell),
        )

    # Vorgabe: unveraendert OpenRouter.
    schluessel = os.environ.get("OPENROUTER_API_KEY", "")
    if not schluessel:
        raise RuntimeError(
            "OPENROUTER_API_KEY nicht in .env gesetzt — Modellaufrufe sind "
            "nicht moeglich."
        )
    litellm_modell = modell if modell.startswith("openrouter/") else f"openrouter/{modell}"
    return Modellaufloesung(
        litellm_modell=litellm_modell,
        api_key=schluessel,
        api_base=None,
        anbieter="openrouter",
        modellname=modell.removeprefix("openrouter/"),
    )


def litellm_argumente(modell: str) -> dict:
    """Bequemer Aufruf: die Argumente direkt fuer litellm.completion.

    api_base wird nur gesetzt, wenn es einen Wert hat — LiteLLM behandelt
    api_base=None sonst je nach Version unterschiedlich.
    """
    a = loese_modell_auf(modell)
    argumente = {"model": a.litellm_modell, "api_key": a.api_key}
    if a.api_base:
        argumente["api_base"] = a.api_base
    return argumente


def fehlender_schluessel_hinweis(modell: str) -> str | None:
    """Prueft VOR einem langen Lauf, ob der noetige Schluessel vorliegt.

    Liefert die Meldung oder None. Die Aufrufer prueften bis hierher fest auf
    OPENROUTER_API_KEY — mit einer Panel-Route waere der Lauf damit
    abgelehnt worden, obwohl OpenRouter dafuer gar nicht gebraucht wird.
    """
    try:
        loese_modell_auf(modell)
    except RuntimeError as exc:
        return str(exc)
    return None


def _routen_abfragen(basis_url: str, token: str, timeout: float) -> list[str]:
    """Holt die Routenliste eines Panels. Wirft bei Nichterreichbarkeit.

    Getrennt von verfuegbare_routen, weil die beiden Faelle "Panel antwortet
    nicht" und "Route steht nicht in der Liste" unterschiedliche Antworten
    verlangen: der eine ist ein Betriebsproblem, der andere eine
    Konfigurationsfrage. Eine gemeinsame leere Liste haette beides vermengt.

    AENDERUNG [30.08.2026]: URL und Token als Parameter — dieselbe Abfrage
    gilt fuer beide Panel-Instanzen (lokal und VPS).
    """
    import json
    import urllib.request

    anfrage = urllib.request.Request(
        f"{basis_url}/models",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(anfrage, timeout=timeout) as antwort:
        daten = json.load(antwort)
    return [m["id"] for m in daten.get("data", []) if m.get("id")]


def verfuegbare_routen(timeout: float = 10.0) -> list[str]:
    """Fragt die fuer unser Token freigegebenen Routen beim LOKALEN Panel ab.

    Liefert eine leere Liste, wenn kein Token hinterlegt ist oder das Panel
    nicht erreichbar ist — der Katalog soll ohne laufendes Panel benutzbar
    bleiben. Wer die Faelle unterscheiden muss, nimmt pruefe_modell.
    """
    if not routingpanel_verfuegbar():
        return []
    try:
        return _routen_abfragen(routingpanel_url(), routingpanel_token(), timeout)
    except Exception as exc:
        logger.info("RoutingPanel nicht erreichbar (%s) — keine Routen gelistet", exc)
        return []


def verfuegbare_gateway_routen(timeout: float = 10.0) -> list[str]:
    """Wie verfuegbare_routen, nur fuer das VPS-Panel (Gateway)."""
    if not gateway_verfuegbar():
        return []
    try:
        return _routen_abfragen(gateway_url(), gateway_token(), timeout)
    except Exception as exc:
        logger.info("VPS-Panel nicht erreichbar (%s) — keine Routen gelistet", exc)
        return []


def pruefe_modell(modell: str, timeout: float = 10.0) -> str | None:
    """Vorabpruefung vor einem langen Lauf. None heisst: benutzbar.

    # AENDERUNG [26.08.2026]: Neu.
    # Root Cause aus dem Lauf vom 26.08.2026: eingestellt war
    # 'routingpanel:free@mix'; die Route wurde waehrend des Laufs aus dem
    # Panel genommen. Ab da beantwortete das Panel JEDE Extraktion mit
    # 403 "route not allowed". Der Crawl lief weiter, markierte Domains als
    # erledigt und meldete null Fehler — vier Domains waren verloren, bevor
    # es auffiel. Geprueft wurde bis dahin nur, ob ein SCHLUESSEL da ist.
    #
    # Dieselbe Lektion wie beim Modellkatalog, wo elf von neunzehn Eintraegen
    # verschwunden waren: was ausserhalb verwaltet wird, veraltet. Deshalb
    # wird die Route beim Start gegen die Liste des Panels gehalten und nicht
    # gegen eine gepflegte Kopie.
    """
    hinweis = fehlender_schluessel_hinweis(modell)
    if hinweis:
        return hinweis
    # AENDERUNG [30.08.2026]: beide Panel-Instanzen pruefen — die Route wird
    # gegen die Liste DES Panels gehalten, zu dem das Praefix gehoert.
    if ist_routingpanel_modell(modell):
        panel_name, basis, token = "RoutingPanel", routingpanel_url(), routingpanel_token()
    elif ist_gateway_modell(modell):
        panel_name, basis, token = "VPS-Panel", gateway_url(), gateway_token()
    else:
        # OpenRouter-Modelle deckt der Katalogabgleich ab
        # (GET /api/settings/models/check) — hier waere ein zweiter
        # Netzaufruf vor jedem Lauf nur Aufwand ohne neuen Erkenntniswert.
        return None

    route = route_aus_modell(modell)
    try:
        routen = _routen_abfragen(basis, token, timeout)
    except Exception as exc:
        return (
            f"{panel_name} unter {basis} nicht erreichbar ({exc}). "
            f"Eingestellt ist die Route '{route}' — ohne das Panel laesst sie "
            f"sich nicht aufrufen."
        )
    if route not in routen:
        return (
            f"Die Route '{route}' ist im {panel_name} nicht (mehr) freigegeben. "
            f"Verfuegbar: {', '.join(routen) if routen else 'keine'}."
        )
    return None
