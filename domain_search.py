"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Brave- und Exa-Suche fuer die Domain-Discovery (F-01/F-06) inkl.
              Standard-Suchanfragen und Domain-Validierungs-Regex.
              Aus routes_domain.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG 10.06.2026: Neue Datei — Suchlogik aus routes_domain.py

import html
import os
import re
import threading
import time
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException

from helpers import log_error, DOMAIN_BLOCKLIST


BRAVE_API_KEY = os.environ.get("BRAVE_API_KEY", "")
EXA_API_KEY = os.environ.get("EXA_API_KEY", "")
DOMAIN_RE = re.compile(r"^([a-z0-9-]+\.)+[a-z]{2,}$", re.IGNORECASE)



# AENDERUNG [08.10.2026]: Domain-Suche auf Schweizer Schokoladenhersteller
# und Quellen zu deren Kakao-Lieferketten umgestellt.
CHOCOLATE_PRODUCER_SEARCH_QUERIES = [
    "Schweizer Schokoladenhersteller Hersteller Tafelschokolade Pralinen Kakao",
    "Schweizer Schokolade Kakao Herkunft Lieferkette Transparenz",
    "Schweizer Schokoladenunternehmen Nachhaltigkeitsbericht Kakao Beschaffung",
    "Swiss chocolate manufacturers cocoa sourcing traceability sustainability report",
    "Swiss chocolate brands cocoa origins farmers supply chain transparency",
    "Swiss bean-to-bar chocolate makers cocoa origin direct trade farms",
    "fabricant suisse chocolat cacao origine approvisionnement traçabilité",
    "produttori svizzeri cioccolato cacao origine filiera sostenibilità",
    "Swiss chocolate company cocoa supplier code deforestation sourcing policy",
]

EXA_CHOCOLATE_PRODUCER_QUERIES = [
    "List of chocolate manufacturers based in Switzerland producing consumer chocolate products",
    "Swiss chocolate makers and brands manufacturing chocolate products in Switzerland",
    "Swiss chocolate manufacturer cocoa sourcing origin traceability company report",
    "Swiss chocolate company sustainability report cocoa supply chain farmers and origins",
    "Swiss confectionery manufacturer cocoa procurement sustainability report",
    "Schweizer Schokoladenhersteller Nachhaltigkeitsbericht Kakaolieferkette Herkunft",
    "fabricant suisse de chocolat rapport durabilité approvisionnement origine cacao",
    "produttore svizzero di cioccolato rapporto sostenibilità provenienza cacao filiera",
    "Swiss chocolate manufacturer cocoa traceability sourcing policy supplier list deforestation",
]

# AENDERUNG [25.08.2026]: F-33 des Fix-Plans — gemeinsame Ergebnis-Aufbereitung.
# Root Cause: Der Blocklist-Check wurde beim spaeteren Hinzufuegen der
# Exa-Suche eingebaut, im aelteren Brave-Pfad aber nicht nachgezogen. Die
# Brave-Suche lieferte damit regelmaessig Treffer auf instagram.com,
# facebook.com, youtube.com usw. (35 Eintraege in DOMAIN_BLOCKLIST). Sie
# erschienen in der Trefferliste, liessen sich uebernehmen und landeten in
# Chocolate-Producer-Domains. Der nachgelagerte Schutz greift erst spaet und nur
# teilweise: crawl_domain_llm ueberspringt sie zwar, der LLM-Domain-Reviewer
# hat sie vorher aber bereits kostenpflichtig geprueft.
# Zugleich war die Extraktions- und Dedup-Logik in beiden Funktionen doppelt.
# AENDERUNG [25.08.2026]: F-36 des Fix-Plans — Drosselung in der Suchfunktion.
# Root Cause: Die Brave-Free-Tier erlaubt 1 Request/Sekunde. Die
# Domain-Discovery hielt sich mit time.sleep(1.1) im Aufrufer daran, die
# Exporter-Recherche (llm_exporter_research._search_all) nicht: dort werden
# pro Exporter-Gruppe alle Profil-, Report- und News-Queries in schneller
# Folge abgesetzt. Folge waren HTTP 429, die nur in search_errors landeten und
# nicht einmal gemeldet wurden, solange irgendein anderes Ergebnis zurueckkam.
# Die Recherche lief also mit halber Datenbasis, ohne dass es auffiel.
# Die Wartezeit gehoert deshalb in die Suchfunktion selbst — dann gilt sie
# fuer ALLE Aufrufer.
BRAVE_MIN_ABSTAND_S = 1.1
_brave_letzter_aufruf = 0.0
_brave_drossel_lock = threading.Lock()


def _brave_drosseln() -> None:
    """Wartet, bis der naechste Brave-Request erlaubt ist."""
    global _brave_letzter_aufruf
    with _brave_drossel_lock:
        verstrichen = time.monotonic() - _brave_letzter_aufruf
        rest = BRAVE_MIN_ABSTAND_S - verstrichen
        if rest > 0:
            time.sleep(rest)
        _brave_letzter_aufruf = time.monotonic()


def _ergebnis_aus_url(url: str, title: str, snippet: str, seen: set) -> dict | None:
    """Baut einen Ergebnis-Eintrag oder liefert None, wenn er entfaellt.

    Filtert: unparsbare URLs, ungueltige Domain-Formate, blockierte Domains
    und bereits gesehene Domains.
    """
    try:
        domain = urlparse(url).netloc.lower()
    except Exception:
        return None
    if domain.startswith("www."):
        domain = domain[4:]

    if not domain or not DOMAIN_RE.match(domain):
        return None
    if domain in DOMAIN_BLOCKLIST:
        return None
    if domain in seen:
        return None

    seen.add(domain)
    return {"domain": domain, "title": title, "url": url, "snippet": snippet}


def _brave_search(query: str, count: int = 20) -> list[dict]:
    """Call Brave Search API and return deduplicated domain results."""
    if not BRAVE_API_KEY:
        raise HTTPException(status_code=503, detail="BRAVE_API_KEY nicht konfiguriert.")

    headers = {
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
        "X-Subscription-Token": BRAVE_API_KEY,
    }

    # AENDERUNG [25.08.2026]: F-36 — Drosselung gilt jetzt fuer alle Aufrufer
    _brave_drosseln()
    try:
        response = httpx.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": count},
            headers=headers,
            timeout=15.0,
        )
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPStatusError as e:
        log_error(
            "search", "api_error", f"Brave Search HTTP {e.response.status_code}: {e}"
        )
        raise HTTPException(
            status_code=502,
            detail=f"Brave Search Fehler: HTTP {e.response.status_code}",
        ) from e
    except httpx.RequestError as e:
        log_error("search", "connection_error", f"Brave Search Verbindungsfehler: {e}")
        raise HTTPException(
            status_code=502, detail=f"Brave Search nicht erreichbar: {e}"
        ) from e

    results = []
    seen_domains = set()

    for item in data.get("web", {}).get("results", []):
        url = item.get("url", "")
        title = html.unescape(re.sub(r"<[^>]+>", "", item.get("title", "")))
        snippet = html.unescape(re.sub(r"<[^>]+>", "", item.get("description", "")))

        eintrag = _ergebnis_aus_url(url, title, snippet, seen_domains)
        if eintrag:
            results.append(eintrag)

    return results


def _exa_search(query: str, num_results: int = 10) -> list[dict]:
    """Call Exa API for semantic search and return deduplicated domain results."""
    if not EXA_API_KEY:
        raise HTTPException(status_code=503, detail="EXA_API_KEY nicht konfiguriert.")

    try:
        from exa_py import Exa

        exa = Exa(api_key=EXA_API_KEY)
        response = exa.search(
            query,
            num_results=num_results,
            type="auto",
            contents=False,
        )
    except ImportError:
        raise HTTPException(
            status_code=503, detail="exa-py nicht installiert (pip install exa-py)."
        ) from None
    except Exception as e:
        log_error("search", "exa_error", f"Exa Search Fehler: {e}")
        raise HTTPException(status_code=502, detail=f"Exa Search Fehler: {e}") from e

    results = []
    seen_domains = set()

    for item in response.results:
        url = getattr(item, "url", "")
        title = getattr(item, "title", "") or ""

        eintrag = _ergebnis_aus_url(url, title, "", seen_domains)
        if eintrag:
            results.append(eintrag)

    return results
