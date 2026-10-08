"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Abgesicherte HTTP-Abrufe fuer extern eingeschleuste URLs.
              Enthaelt die SSRF-Pruefung (is_safe_fetch_url) und Abrufe mit
              Groessenobergrenze (fetch_limited / fetch_limited_async).
              Bewusst ein eigenes Modul statt in helpers.py — dort waere die
              500-Zeilen-Regel gerissen.
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-05 des Fix-Plans.
# Root Cause: Vier Stellen luden URLs, die aus gecrawlten Fremdseiten, aus
# LLM-Antworten oder aus Suchergebnissen stammten, ohne Pruefung von Schema,
# Zielhost oder Antwortgroesse — bei durchgehend follow_redirects=True:
#   routes_validation._fetch_source          (source_url aus roaster_lot_clean)
#   llm_exporter_research._extract_pdf_text  (URL aus Suchergebnis/LLM)
#   llm_vision._extract_lots_from_pdf_vision (URL aus der Link-Discovery)
#   vision_images._download_image_as_base64  (Bild-URL der Fremdseite)
# Eine praeparierte Roaster-Seite konnte damit interne HTTP-Dienste abfragen
# lassen (Portscanner + Lesezugriff), die der Nutzer selbst nicht erreicht.
# Zusaetzlich luden alle Stellen die Antwort unbegrenzt in den Speicher.

import ipaddress
import logging
import os
import socket
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)


# ── Groessenobergrenzen je Inhaltstyp ────────────────────────────────────────

MAX_PDF_BYTES = 50 * 1024 * 1024        # Transparenzberichte, ICO/CECAFE-PDFs
MAX_IMAGE_BYTES = 10 * 1024 * 1024      # entspricht llm_config.VISION_MAX_IMAGE_SIZE
MAX_HTML_BYTES = 5 * 1024 * 1024        # Quellseiten fuer den Korrektur-Pass
MAX_ARCHIVE_BYTES = 500 * 1024 * 1024   # Trase-Datensaetze als ZIP

# Nur diese Ports sind erlaubt — verhindert Portscans ueber Redirects.
_ERLAUBTE_PORTS = frozenset({80, 443})

# Fuer lokale Testaufbauten: erlaubt Abrufe gegen localhost und private Netze.
# Standard ist aus; nur setzen, wenn bewusst gegen einen lokalen Dienst
# getestet wird.
ALLOW_LOCAL_FETCH = os.getenv("CSCTS_ALLOW_LOCAL_FETCH", "0") == "1"


class UnsafeUrlError(ValueError):
    """URL zeigt auf ein nicht erlaubtes Ziel (Schema, Port oder internes Netz)."""


class ResponseTooLargeError(ValueError):
    """Antwort ueberschreitet die erlaubte Groesse."""


# ── SSRF-Pruefung ────────────────────────────────────────────────────────────


def _aufloesbare_adressen(host: str) -> list:
    """Loest einen Hostnamen in alle IP-Adressen auf (IPv4 und IPv6).

    Ist der Host bereits eine IP-Literal-Angabe, wird sie direkt zurueckgegeben.
    """
    try:
        return [ipaddress.ip_address(host)]
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError) as exc:
        raise UnsafeUrlError(f"Host nicht aufloesbar: {host} ({exc})") from exc
    adressen = []
    for info in infos:
        try:
            adressen.append(ipaddress.ip_address(info[4][0]))
        except ValueError:
            continue
    if not adressen:
        raise UnsafeUrlError(f"Keine IP-Adresse fuer Host: {host}")
    return adressen


def _ist_internes_ziel(adresse) -> bool:
    """Interne Netzbereiche, die nie angesteuert werden duerfen."""
    return (
        adresse.is_private
        or adresse.is_loopback
        or adresse.is_link_local        # u.a. 169.254.169.254 (Cloud-Metadaten)
        or adresse.is_reserved
        or adresse.is_multicast
        or adresse.is_unspecified
    )


def pruefe_fetch_url(url: str) -> None:
    """Prueft eine URL vor dem Abruf, wirft bei Ablehnung UnsafeUrlError.

    Grenze dieser Pruefung: zwischen der Aufloesung hier und der Aufloesung
    durch httpx liegt ein kurzer Zeitraum, in dem sich der DNS-Eintrag
    theoretisch aendern koennte (DNS-Rebinding). Fuer ein lokales
    Einzelplatz-Werkzeug ist das bewusst nicht weiter abgesichert.
    """
    if not url or not isinstance(url, str):
        raise UnsafeUrlError("Leere oder ungueltige URL")

    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        schema = parsed.scheme or "(leer)"
        raise UnsafeUrlError(f"Schema nicht erlaubt: {schema}")
    if not parsed.hostname:
        raise UnsafeUrlError("URL ohne Host")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if port not in _ERLAUBTE_PORTS:
        raise UnsafeUrlError(f"Port nicht erlaubt: {port}")

    if ALLOW_LOCAL_FETCH:
        return
    for adresse in _aufloesbare_adressen(parsed.hostname):
        if _ist_internes_ziel(adresse):
            raise UnsafeUrlError(
                f"Ziel liegt im internen Netz: {parsed.hostname} -> {adresse}"
            )


def is_safe_fetch_url(url: str) -> bool:
    """Wie pruefe_fetch_url, liefert aber True/False statt zu werfen."""
    try:
        pruefe_fetch_url(url)
        return True
    except UnsafeUrlError:
        return False


def _redirect_hook(request: httpx.Request) -> None:
    """Prueft jede Ziel-URL erneut — auch die von Redirects.

    Ohne diesen Hook wuerde ein 302 auf http://127.0.0.1 die Eingangspruefung
    umgehen, weil follow_redirects an allen Fundstellen gesetzt ist.
    """
    pruefe_fetch_url(str(request.url))


async def _redirect_hook_async(request: httpx.Request) -> None:
    pruefe_fetch_url(str(request.url))


# ── Abrufe mit Groessenobergrenze ────────────────────────────────────────────


def _pruefe_content_length(resp: httpx.Response, max_bytes: int, url: str) -> None:
    """Frueher Abbruch, wenn der Server die Groesse selbst ankuendigt."""
    laenge = resp.headers.get("content-length")
    if laenge and laenge.isdigit() and int(laenge) > max_bytes:
        raise ResponseTooLargeError(
            f"Antwort angekuendigt mit {int(laenge)} Bytes "
            f"(Grenze {max_bytes}): {url}"
        )


def fetch_limited(
    url: str,
    max_bytes: int,
    timeout: float = 60.0,
    headers: dict | None = None,
) -> bytes:
    """Laedt eine URL abgesichert und mit harter Groessenobergrenze.

    Raises:
        UnsafeUrlError: Ziel nicht erlaubt (auch bei Redirect-Zielen).
        ResponseTooLargeError: Antwort ueberschreitet max_bytes.
        httpx.HTTPError: Netz- oder Statusfehler.
    """
    pruefe_fetch_url(url)
    with httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers=headers,
        event_hooks={"request": [_redirect_hook]},
    ) as client:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            _pruefe_content_length(resp, max_bytes, url)
            puffer = bytearray()
            for chunk in resp.iter_bytes():
                puffer.extend(chunk)
                if len(puffer) > max_bytes:
                    raise ResponseTooLargeError(
                        f"Antwort ueberschreitet {max_bytes} Bytes: {url}"
                    )
            return bytes(puffer)


async def fetch_limited_async(
    url: str,
    max_bytes: int,
    timeout: float = 60.0,
    headers: dict | None = None,
) -> bytes:
    """Asynchrone Variante von fetch_limited."""
    pruefe_fetch_url(url)
    async with httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=True,
        headers=headers,
        event_hooks={"request": [_redirect_hook_async]},
    ) as client:
        async with client.stream("GET", url) as resp:
            resp.raise_for_status()
            _pruefe_content_length(resp, max_bytes, url)
            puffer = bytearray()
            async for chunk in resp.aiter_bytes():
                puffer.extend(chunk)
                if len(puffer) > max_bytes:
                    raise ResponseTooLargeError(
                        f"Antwort ueberschreitet {max_bytes} Bytes: {url}"
                    )
            return bytes(puffer)
