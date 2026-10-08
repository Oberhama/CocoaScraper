"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Regressionstests fuer net_utils — SSRF-Pruefung und
              Groessenobergrenzen (F-05 des Fix-Plans).
"""
# AENDERUNG [25.08.2026]: Neue Datei zu F-05.
# Die Tests verwenden bewusst IP-Literale statt Hostnamen, damit kein
# DNS-Zugriff noetig ist und die Suite offline gruen bleibt.

import httpx
import pytest
import respx

from net_utils import (
    MAX_HTML_BYTES,
    ResponseTooLargeError,
    UnsafeUrlError,
    fetch_limited,
    is_safe_fetch_url,
    pruefe_fetch_url,
)


# ── SSRF-Pruefung ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "http://8.8.8.8/report.pdf",
        "https://8.8.8.8/report.pdf",
        "http://8.8.8.8:80/x",
        "https://8.8.8.8:443/x",
    ],
)
def test_oeffentliche_ziele_sind_erlaubt(url):
    assert is_safe_fetch_url(url) is True


@pytest.mark.parametrize(
    "url,grund",
    [
        ("http://127.0.0.1/", "Loopback"),
        ("http://127.0.0.1:8008/api/stats", "eigener Server"),
        ("http://[::1]/", "IPv6-Loopback"),
        ("http://169.254.169.254/latest/meta-data/", "Cloud-Metadaten"),
        ("http://10.0.0.1/", "privates Netz"),
        ("http://192.168.1.1/admin", "privates Netz"),
        ("http://172.16.0.1/", "privates Netz"),
        ("http://0.0.0.0/", "unspecified"),
        ("http://224.0.0.1/", "Multicast"),
    ],
)
def test_interne_ziele_werden_abgelehnt(url, grund):
    """Eine praeparierte Roaster-Seite konnte den Server auf interne Dienste
    richten — Portscanner und Lesezugriff auf Dienste, die der Nutzer selbst
    nicht erreicht."""
    assert is_safe_fetch_url(url) is False, f"{url} ({grund}) muesste abgelehnt werden"


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "ftp://8.8.8.8/x",
        "gopher://8.8.8.8/x",
    ],
)
def test_fremde_schemata_werden_abgelehnt(url):
    assert is_safe_fetch_url(url) is False


@pytest.mark.parametrize("url", ["http://8.8.8.8:22/", "http://8.8.8.8:6379/"])
def test_ungewoehnliche_ports_werden_abgelehnt(url):
    """Ohne Port-Whitelist waere der Abruf ein Portscanner."""
    assert is_safe_fetch_url(url) is False


@pytest.mark.parametrize("url", [None, "", "   ", 12345, "http://", "kein-schema"])
def test_unbrauchbare_eingaben(url):
    assert is_safe_fetch_url(url) is False


def test_pruefe_fetch_url_wirft_mit_begruendung():
    with pytest.raises(UnsafeUrlError) as exc:
        pruefe_fetch_url("http://127.0.0.1/")
    assert "internen Netz" in str(exc.value)


# ── Groessenobergrenze ──────────────────────────────────────────────────────


@respx.mock
def test_zu_grosse_antwort_bricht_ab():
    """Root Cause: alle Fundstellen luden resp.content unbegrenzt in den
    Speicher; vision_images prueft die Groesse sogar erst NACH dem Download."""
    respx.get("http://8.8.8.8/gross").mock(
        return_value=httpx.Response(200, content=b"x" * 5000)
    )
    with pytest.raises(ResponseTooLargeError):
        fetch_limited("http://8.8.8.8/gross", max_bytes=1000)


@respx.mock
def test_angekuendigte_groesse_bricht_frueh_ab():
    """Content-Length erlaubt den Abbruch, bevor Bytes gelesen werden."""
    respx.get("http://8.8.8.8/gross").mock(
        return_value=httpx.Response(
            200, content=b"x" * 100, headers={"content-length": "999999999"}
        )
    )
    with pytest.raises(ResponseTooLargeError):
        fetch_limited("http://8.8.8.8/gross", max_bytes=1000)


@respx.mock
def test_antwort_unter_der_grenze_kommt_durch():
    respx.get("http://8.8.8.8/klein").mock(
        return_value=httpx.Response(200, content=b"inhalt")
    )
    assert fetch_limited("http://8.8.8.8/klein", max_bytes=MAX_HTML_BYTES) == b"inhalt"


@respx.mock
def test_redirect_auf_internes_ziel_wird_abgelehnt():
    """Ohne Pruefung der Redirect-Ziele wuerde ein 302 auf 127.0.0.1 die
    Eingangspruefung vollstaendig umgehen — follow_redirects ist ueberall an."""
    respx.get("http://8.8.8.8/weiter").mock(
        return_value=httpx.Response(302, headers={"location": "http://127.0.0.1/geheim"})
    )
    with pytest.raises(UnsafeUrlError):
        fetch_limited("http://8.8.8.8/weiter", max_bytes=MAX_HTML_BYTES)


def test_fetch_prueft_url_vor_dem_request():
    """Kein Netzwerkverkehr fuer ein abgelehntes Ziel."""
    with pytest.raises(UnsafeUrlError):
        fetch_limited("http://169.254.169.254/latest/meta-data/", max_bytes=1000)
