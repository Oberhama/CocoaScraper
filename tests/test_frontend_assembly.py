"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Prueft, dass die Oberflaeche vollstaendig und in der richtigen
              Reihenfolge zusammengesetzt wird.
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# Das Zusammensetzen ersetzt eine einzelne ausgelieferte Datei. Faellt dabei
# eine Seite heraus, ist das im Browser nur als toter Navigationspunkt
# sichtbar — deshalb wird hier gegen die Navigation selbst geprueft und nicht
# gegen eine zweite Handliste.

import re

import pytest

from frontend_assembly import PAGES_DIR, SEITEN, SHELL, baue_index_html


@pytest.fixture(scope="module")
def dokument():
    return baue_index_html()


def test_alle_seiten_sind_enthalten(dokument):
    for name in SEITEN:
        assert f'id="{name}"' in dokument, f"{name} fehlt im Dokument"


def test_reihenfolge_entspricht_der_konfiguration(dokument):
    positionen = [dokument.index(f'id="{name}"') for name in SEITEN]
    assert positionen == sorted(positionen), (
        "Die Seiten stehen nicht in der Reihenfolge von SEITEN"
    )


def test_jeder_navigationspunkt_hat_seine_seite(dokument):
    """Der eigentliche Schutz: Navigation und Seiten duerfen nicht auseinanderlaufen."""
    verlinkt = set(re.findall(r'data-page="([a-z-]+)"', dokument))
    assert verlinkt, "Keine Navigationspunkte gefunden — Muster geaendert?"
    vorhanden = {name.removeprefix("page-") for name in SEITEN}
    fehlend = verlinkt - vorhanden
    assert not fehlend, f"Navigationspunkte ohne Seite: {sorted(fehlend)}"


def test_keine_seite_ist_verwaist():
    """Legacy-Kaffee-/Trade-Fragmente bleiben erhalten, werden aber nicht ausgeliefert."""
    auf_platte = {p.stem for p in PAGES_DIR.glob("page-*.html")}
    legacy = {
        "page-exporter-mapping",
        "page-ico-detection",
        "page-matching",
        "page-trade-data",
    }
    assert auf_platte - set(SEITEN) == legacy
    assert legacy.isdisjoint(set(SEITEN))


def test_platzhalter_wurde_ersetzt(dokument):
    assert "<!-- SEITEN -->" not in dokument


def test_fehlende_seite_bricht_ab(monkeypatch, tmp_path):
    """Fail-Fast statt halber Oberflaeche (CLAUDE.md)."""
    import frontend_assembly

    monkeypatch.setattr(frontend_assembly, "PAGES_DIR", tmp_path)
    with pytest.raises(RuntimeError, match="nicht lesbar"):
        frontend_assembly.baue_index_html()


def test_huelle_enthaelt_geruest():
    markup = SHELL.read_text(encoding="utf-8")
    for pflicht in ("<!DOCTYPE html>", '<nav class="sidebar">', "<!-- SEITEN -->"):
        assert pflicht in markup, f"{pflicht} fehlt in der Huelle"


def test_branding_verwendet_cocoa_titel_und_kakaofrucht():
    dokument = baue_index_html()
    assert "<title>CSCTS - Cocoa Supply Chain Traceability</title>" in dokument
    assert "<small>Cocoa Supply Chain Traceability</small>" in dokument
    assert 'src="/static/img/cocoa-pod.svg"' in dokument
    assert "Coffee Supply Chain Traceability" not in dokument
    assert "&#9749;" not in dokument


# AENDERUNG [30.08.2026]: W2.5 des Fixplans — die Seiten-Registry im Frontend
# (PAGE_REGISTRY in app.js, ersetzt Titel-Map und loadPageData-Switch) darf
# nicht von SEITEN wegdriften. SEITEN bleibt die fuehrende Quelle.
def test_page_registry_deckt_alle_seiten():
    quelle = (SHELL.parent / "js" / "app.js").read_text(encoding="utf-8")
    assert "PAGE_REGISTRY" in quelle, "PAGE_REGISTRY fehlt in app.js"
    block = quelle.split("PAGE_REGISTRY", 1)[1].split("};", 1)[0]
    registriert = set(re.findall(r"'([a-z-]+)':\s*\{", block))
    erwartet = {name.removeprefix("page-") for name in SEITEN}
    assert registriert == erwartet, (
        f"Nur in PAGE_REGISTRY: {sorted(registriert - erwartet)}; "
        f"nur in SEITEN: {sorted(erwartet - registriert)}"
    )
