"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Einstellungs-Endpoints — Modellauswahl, API-Key-Zustand,
              PDF-Stages und Verbindungstest gegen OpenRouter.
              Aus app.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# app.py lag bei 557 Zeilen und enthielt neben App-Definition, Middleware und
# Router-Includes auch die komplette Settings-API. Die gehoert fachlich zu
# static/js/settings.js und ist von der App-Definition unabhaengig.

import json
import logging
import os
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from constants import DEFAULT_LLM_MODEL
from database import get_db
from error_responses import http_fehler, melde_fehler
from helpers import log_audit
from lookup_data import OPENROUTER_MODELS
from provider_routing import (
    GATEWAY_PRAEFIX,
    ROUTINGPANEL_PRAEFIX,
    gateway_url,
    gateway_verfuegbar,
    ist_gateway_modell,
    ist_routingpanel_modell,
    loese_modell_auf,
    routingpanel_url,
    routingpanel_verfuegbar,
    verfuegbare_gateway_routen,
    verfuegbare_routen,
)

logger = logging.getLogger(__name__)
router = APIRouter()


class SettingsUpdate(BaseModel):
    llm_model: Optional[str] = None
    validation_model: Optional[str] = None
    vision_model: Optional[str] = None
    gap_fill_model: Optional[str] = None
    fallback_models: Optional[list[str]] = None
    custom_models: Optional[list[dict]] = None

@router.get("/api/settings")
def get_settings():
    """Get all application settings."""
    with get_db() as conn:
        rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
        settings = {r["key"]: r["value"] for r in rows}
    # AENDERUNG 10.06.2026: API-Key nie an das Frontend ausliefern.
    # Root Cause: GET /api/settings gab den Key im Klartext zurueck; das Backend
    # liest ihn ohnehin ausschliesslich aus der .env (llm_config.OPENROUTER_API_KEY).
    settings.pop("openrouter_api_key", None)
    for k in ("fallback_models", "custom_models"):
        if settings.get(k):
            try:
                settings[k] = json.loads(settings[k])
            except Exception:
                settings[k] = []
        else:
            settings[k] = []
    custom = settings.get("custom_models") or []
    # AENDERUNG [25.08.2026]: F-44 des Fix-Plans — echte Key-Zustaende melden.
    # Root Cause: settings.js zeigte den OpenRouter-Key hartkodiert als
    # "OK — (aus .env geladen)", unabhaengig davon, ob er gesetzt war. War er
    # es nicht, meldete der Settings-Tab trotzdem Erfolg; der Nutzer startete
    # einen Crawl, der sofort mit "OPENROUTER_API_KEY not configured in .env"
    # abbrach. Die einzige Stelle, an der sich der Zustand pruefen liess, hat
    # ihn also falsch dargestellt — genau der in CLAUDE.md verbotene
    # "versteckte Fallback-Wert".
    # Uebertragen wird bewusst nur ein Boolean, nie Key-Material. Muster:
    # /api/settings/pdf-stages macht es fuer LlamaParse bereits so.
    keys_gesetzt = {
        name.lower(): bool(os.environ.get(name))
        for name in (
            "OPENROUTER_API_KEY", "BRAVE_API_KEY", "EXA_API_KEY",
            "COMTRADE_API_KEY", "LLAMA_CLOUD_API_KEY",
        )
    }
    # AENDERUNG [26.08.2026]: RoutingPanel als zusaetzlichen Anbieter melden.
    # Das Panel verwaltet Ketten aus mehreren Anbietern zentral; welche Routen
    # freigegeben sind, weiss nur es selbst. Deshalb wird die Liste live
    # abgefragt statt gepflegt — ein zweiter Katalog waere sofort veraltet,
    # genau wie OPENROUTER_MODELS es fuenf Monate lang war.
    # Kurzer Timeout: laeuft das Panel nicht, bleibt die Liste leer und der
    # Einstellungs-Tab oeffnet trotzdem.
    routen = verfuegbare_routen(timeout=3.0)
    # AENDERUNG [30.08.2026]: zweite Panel-Instanz auf dem VPS ("Gateway") —
    # gleiche Live-Abfrage, eigener Token (LLM_GATEWAY_TOKEN) und eigenes
    # Praefix "gateway:", damit beide Instanzen nebeneinander waehlbar sind.
    gateway_routen = verfuegbare_gateway_routen(timeout=3.0)
    return {
        "settings": settings,
        "available_models": OPENROUTER_MODELS,
        "custom_models": custom,
        "api_keys_set": keys_gesetzt,
        "routingpanel": {
            "konfiguriert": routingpanel_verfuegbar(),
            "url": routingpanel_url(),
            "routen": [
                {"id": ROUTINGPANEL_PRAEFIX + r, "route": r} for r in routen
            ],
        },
        "gateway": {
            "konfiguriert": gateway_verfuegbar(),
            "url": gateway_url(),
            "routen": [
                {"id": GATEWAY_PRAEFIX + r, "route": r} for r in gateway_routen
            ],
        },
    }


# AENDERUNG 10.06.2026: openrouter_api_key entfernt — Key kommt nur aus .env
_SIMPLE_SETTING_KEYS = {"llm_model", "validation_model", "vision_model", "gap_fill_model"}
_JSON_SETTING_KEYS = {"fallback_models", "custom_models"}


@router.post("/api/settings")
def update_settings(data: SettingsUpdate):
    """Update application settings."""
    updated = []
    with get_db() as conn:
        for key in _SIMPLE_SETTING_KEYS:
            val = getattr(data, key, None)
            if val is not None:
                conn.execute(
                    """INSERT INTO app_settings (key, value, updated_at)
                       VALUES (?, ?, datetime('now'))
                       ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                    (key, val),
                )
                updated.append(key)
                log_audit("settings", f"{key} -> {val}", conn=conn)
        for key in _JSON_SETTING_KEYS:
            val = getattr(data, key, None)
            if val is not None:
                conn.execute(
                    """INSERT INTO app_settings (key, value, updated_at)
                       VALUES (?, ?, datetime('now'))
                       ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                    (key, json.dumps(val)),
                )
                updated.append(key)
                log_audit("settings", f"{key} -> {len(val)} entries", conn=conn)

    return {
        "message": f"Einstellungen aktualisiert: {', '.join(updated)}",
        "updated": updated,
    }


@router.get("/api/settings/pdf-stages")
def get_pdf_stages():
    """Liefert Status der PDF-Extraktions-Stages (fuer Settings-UI)."""
    from llm_config import VISION_ENABLED, LLAMA_CLOUD_API_KEY
    try:
        import pdfplumber  # noqa: F401
        pdfplumber_ok = True
    except ImportError:
        pdfplumber_ok = False
    try:
        import llama_parse  # noqa: F401
        llama_parse_installed = True
    except ImportError:
        llama_parse_installed = False
    try:
        import fitz  # noqa: F401
        pymupdf_ok = True
    except ImportError:
        pymupdf_ok = False

    return {
        "stage1_pdfplumber": pdfplumber_ok,
        "stage2_llamaparse": llama_parse_installed and bool(LLAMA_CLOUD_API_KEY),
        "stage2_key_set": bool(LLAMA_CLOUD_API_KEY),
        "stage3_vision": VISION_ENABLED and pymupdf_ok,
    }


@router.post("/api/settings/test-model")
def test_model_connection():
    """Quick test if the configured LLM model responds via OpenRouter."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = 'llm_model'"
        ).fetchone()
        model = row["value"] if row else DEFAULT_LLM_MODEL

    # AENDERUNG [26.08.2026]: Anbieter aufloesen statt OpenRouter anzunehmen.
    # Root Cause: Endpoint und Schluessel standen hier fest verdrahtet. Wer
    # eine RoutingPanel-Route einstellte, bekam sie mit dem OpenRouter-Key an
    # OpenRouter geschickt — der Test haette eine Route gemeldet, die dort gar
    # nicht existiert, und damit das Gegenteil dessen getan, wozu er da ist.
    try:
        aufloesung = loese_modell_auf(model)
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}

    try:
        import requests

        resp = requests.post(
            aufloesung.chat_url,
            headers=aufloesung.kopfzeilen,
            json={
                "model": aufloesung.modellname,
                "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
                # AENDERUNG [26.08.2026]: 16 -> 256.
                # Root Cause: Denkende Modelle verbrauchen das Budget fuer
                # reasoning_tokens, bevor ein einziges Zeichen Antwort
                # entsteht. Gemessen ueber die Route "vision":
                # max_tokens=16 -> content=None, finish_reason="length",
                # 12 reasoning_tokens; max_tokens=256 -> "OK". Der Test meldete
                # dabei Erfolg mit leerer Antwort.
                "max_tokens": 256,
            },
            timeout=30,
        )
        if resp.status_code == 200:
            data = resp.json()
            wahl = (data.get("choices") or [{}])[0]
            reply = (wahl.get("message", {}).get("content") or "").strip()
            if not reply:
                # AENDERUNG [26.08.2026]: Leere Antwort ist KEIN Erfolg.
                # Der Test meldete zuvor success=True mit reply="" — dieselbe
                # Verwechslung von Absicht und Wirkung wie bei den Zaehlern
                # (siehe verarbeitungsergebnis.py). Wer das las, hielt ein
                # stummes Modell fuer einsatzbereit.
                grund = wahl.get("finish_reason") or "unbekannt"
                denk = ((data.get("usage") or {}).get("completion_tokens_details")
                        or {}).get("reasoning_tokens")
                return {
                    "success": False, "model": model,
                    "anbieter": aufloesung.anbieter,
                    "error": (
                        f"'{model}' antwortete mit HTTP 200, aber ohne Inhalt "
                        f"(finish_reason={grund}"
                        + (f", {denk} reasoning_tokens" if denk else "")
                        + ")."
                    ),
                }
            return {"success": True, "model": model,
                    "anbieter": aufloesung.anbieter, "reply": reply}
        elif resp.status_code == 402:
            return {
                "success": False,
                "error": (
                    f"402 Payment Required — kein Guthaben fuer '{model}'. "
                    + ("Die Route ist erreichbar, aber der Anbieter dahinter hat "
                       "kein Guthaben mehr."
                       if aufloesung.ist_panel
                       else "Versuche ein :free Modell.")
                ),
            }
        else:
            # AENDERUNG [25.08.2026]: F-39 des Fix-Plans — nachgezogen.
            # Root Cause: Diese Stelle ist beim Umbau in Welle 5 durchgerutscht,
            # weil sie keine Exception behandelt, sondern einen regulaeren
            # Nicht-200-Status. resp.text ist die ROHE OpenRouter-Antwort und
            # kann Kontodaten, interne Modell-IDs und Provider-Meldungen
            # enthalten — sie ging ungefiltert per Toast an die Oberflaeche.
            # Der Volltext geht jetzt wie ueberall sonst ins Fehler-Log.
            meldung = melde_fehler(
                "settings",
                f"Modelltest fuer '{model}' fehlgeschlagen "
                f"(HTTP {resp.status_code}).",
                RuntimeError(resp.text[:500]),
                url=aufloesung.chat_url,
            )
            return {"success": False, "error": meldung}
    except Exception as e:
        return {
            "success": False,
            "error": melde_fehler(
                "settings", f"Modelltest fuer '{model}' fehlgeschlagen.", e
            ),
        }

# AENDERUNG [26.08.2026]: Live-Abgleich des Modellkatalogs.
# Root Cause der wiederkehrenden Ausfaelle: OPENROUTER_MODELS ist eine
# hartkodierte Liste, die das Auswahlmenue speist. Zieht OpenRouter ein Modell
# zurueck, merkt das niemand — die Oberflaeche bietet es weiter an, die
# Auswahl wird gespeichert, und jeder folgende Aufruf scheitert.
# Am 26.08.2026 traf das auf ELF der neunzehn Eintraege zu.
# Bewusst ein Endpoint auf Abruf statt einer Pruefung beim Start: der
# Katalog soll ohne Netz benutzbar bleiben, und ein Startversuch ohne
# Internetverbindung darf die Anwendung nicht aufhalten.
@router.get("/api/settings/models/check")
def check_models():
    """Vergleicht den Modellkatalog live gegen OpenRouter."""
    import json as _json
    import urllib.request

    try:
        anfrage = urllib.request.Request(
            "https://openrouter.ai/api/v1/models",
            headers={"User-Agent": "CSCTS/1.0"},
        )
        with urllib.request.urlopen(anfrage, timeout=20) as antwort:
            verfuegbar = {m["id"]: m for m in _json.load(antwort)["data"]}
    except Exception as exc:
        raise http_fehler(
            "settings", "Modelliste von OpenRouter nicht abrufbar.", exc
        ) from exc

    def _ist_gratis(m: dict) -> bool:
        preis = m.get("pricing", {}) or {}
        return (float(preis.get("prompt", 1) or 0) == 0
                and float(preis.get("completion", 1) or 0) == 0)

    fehlend, abweichend = [], []
    for eintrag in OPENROUTER_MODELS:
        echt = verfuegbar.get(eintrag["id"])
        if echt is None:
            fehlend.append(eintrag["id"])
            continue
        if _ist_gratis(echt) != eintrag["free"]:
            abweichend.append({
                "id": eintrag["id"], "feld": "free",
                "katalog": eintrag["free"], "openrouter": _ist_gratis(echt),
            })

    # Auch die tatsaechlich eingestellten Modelle pruefen — sie muessen nicht
    # aus dem Katalog stammen (custom_models) und koennen ebenso veralten.
    with get_db() as conn:
        zeilen = conn.execute(
            "SELECT key, value FROM app_settings WHERE key IN"
            " ('llm_model', 'validation_model', 'vision_model', 'gap_fill_model')"
        ).fetchall()
    # AENDERUNG [26.08.2026]: Panel-Modelle gehoeren nicht in den
    # OpenRouter-Katalog. Ohne diese Unterscheidung meldete die Pruefung jedes
    # eingestellte "routingpanel:*"-Modell als "nicht mehr vorhanden" — eine
    # Falschmeldung genau an der Stelle, die Falschmeldungen aufdecken soll.
    panel_routen = set(verfuegbare_routen(timeout=5.0))
    # AENDERUNG [30.08.2026]: Gateway-Routen ("gateway:*") ebenso gegen das
    # VPS-Panel halten — sonst meldete die Pruefung sie faelschlich als
    # "nicht mehr vorhanden" (dieselbe Falschmeldung, die fuer
    # "routingpanel:*" bereits behoben war).
    gw_routen = set(verfuegbare_gateway_routen(timeout=5.0))
    eingestellt = {}
    for r in zeilen:
        modell = r["value"]
        if ist_routingpanel_modell(modell):
            eingestellt[r["key"]] = {
                "modell": modell,
                "anbieter": "routingpanel",
                "vorhanden": modell[len(ROUTINGPANEL_PRAEFIX):] in panel_routen,
            }
        elif ist_gateway_modell(modell):
            eingestellt[r["key"]] = {
                "modell": modell,
                "anbieter": "gateway",
                "vorhanden": modell[len(GATEWAY_PRAEFIX):] in gw_routen,
            }
        else:
            eingestellt[r["key"]] = {
                "modell": modell,
                "anbieter": "openrouter",
                "vorhanden": modell in verfuegbar,
            }

    return {
        "katalog_gesamt": len(OPENROUTER_MODELS),
        "nicht_mehr_vorhanden": fehlend,
        "abweichende_angaben": abweichend,
        "eingestellte_modelle": eingestellt,
        "routingpanel_routen": sorted(panel_routen),
        "gateway_routen": sorted(gw_routen),
        "alles_in_ordnung": not fehlend and not abweichend
        and all(v["vorhanden"] for v in eingestellt.values()),
    }
