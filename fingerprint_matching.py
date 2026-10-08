"""
Author: rahn
Datum: 10.03.2026
Version: 1.0
Beschreibung: Multi-Signal Matching-Engine fuer Coffee-Lot-Fingerprinting.
              Ersetzt das bisherige 2-Signal-Matching (Name+Region) durch
              7 gewichtete Signale mit Boost-Regeln.
"""
# Neue Datei — Phase 2.2 Coffee-Lot-Fingerprinting

import json
import logging
from dataclasses import dataclass, field

from thefuzz import fuzz

from fingerprint_mapping import resolve_exporters_for_lots, match_certification
from helpers import log_audit
from database import NICHT_ABGELEHNT_IMPORTEUR, NICHT_ABGELEHNT_ROESTER

logger = logging.getLogger(__name__)


# ── Konfiguration ────────────────────────────────────────────────────────────

# Standard-Gewichte (Summe = 1.0)
DEFAULT_WEIGHTS: dict[str, float] = {
    "name": 0.25,
    "region": 0.15,
    "ico": 0.25,
    "exporter": 0.15,
    "project": 0.10,
    "lot_number": 0.05,
    "cert": 0.05,
}

DEFAULT_THRESHOLD = 55.0

# Boost-Schwellenwerte
ICO_BOOST_FLOOR = 95.0
EXPORTER_NAME_BOOST_FLOOR = 88.0
PROJECT_BOOST_FLOOR = 85.0
EXPORTER_NAME_MIN_NAME_SCORE = 0.7  # Name muss >= 70% sein fuer Exporter-Boost


@dataclass
class FingerprintConfig:
    """Konfiguration fuer das Multi-Signal-Matching."""

    weights: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    threshold: float = DEFAULT_THRESHOLD


def load_fingerprint_config(conn) -> FingerprintConfig:
    """Lade Matching-Konfiguration aus app_settings.

    Liest match_weight_* und match_threshold aus der DB.
    Fehlende Werte werden mit Defaults aufgefuellt.
    """
    config = FingerprintConfig()

    try:
        rows = conn.execute(
            "SELECT key, value FROM app_settings WHERE key LIKE 'match_%'"
        ).fetchall()

        settings = {row["key"]: row["value"] for row in rows}

        for signal in DEFAULT_WEIGHTS:
            key = f"match_weight_{signal}"
            if key in settings:
                try:
                    config.weights[signal] = float(settings[key])
                except (ValueError, TypeError):
                    # AENDERUNG [19.09.2026]: BH-44 — nicht mehr still
                    logger.warning("[Fingerprint] %s ungueltig (%r), Standard %s",
                                   key, settings[key], DEFAULT_WEIGHTS[signal])

        if "match_threshold" in settings:
            try:
                config.threshold = float(settings["match_threshold"])
            except (ValueError, TypeError):
                logger.warning("[Fingerprint] match_threshold ungueltig (%r), Standard %s",
                               settings["match_threshold"], DEFAULT_THRESHOLD)

    except Exception as exc:
        logger.warning(f"[Fingerprint] Fehler beim Laden der Config: {exc}")

    return config


# ── Signal-Berechnung ────────────────────────────────────────────────────────


def _score_name(r_name: str, i_name: str) -> float:
    """Fuzzy-Score fuer coffee_name."""
    if not r_name or not i_name:
        return 0.0
    return fuzz.ratio(r_name.lower(), i_name.lower()) / 100.0


def _score_region(r_region: str, i_region: str) -> float:
    """Fuzzy-Score fuer Region (Token-Set fuer Teilmengen)."""
    if not r_region or not i_region:
        return 0.0
    return fuzz.token_set_ratio(r_region.lower(), i_region.lower()) / 100.0


def _score_ico(r_ico: str, i_ico: str) -> float:
    """ICO-Number Match — exakt oder nichts."""
    if not r_ico or not i_ico:
        return 0.0
    return 1.0 if r_ico.strip().upper() == i_ico.strip().upper() else 0.0


def _score_exporter(resolved_importer: str, importer_name: str) -> float:
    """Exporter-Score: resolved_importer vs. importer_name."""
    if not resolved_importer or not importer_name:
        return 0.0

    r = resolved_importer.strip().lower()
    i = importer_name.strip().lower()

    # Exakter Match
    if r == i:
        return 1.0

    # Substring-Match (z.B. "NKG" in "NKG Stockler Import GmbH")
    if r in i or i in r:
        return 0.85

    # Fuzzy-Match
    score = fuzz.ratio(r, i) / 100.0
    return score if score >= 0.6 else 0.0


def _score_project(r_project: str, i_project: str) -> float:
    """Projekt/Lot-Name Vergleich (Token-Set fuer partielle Matches)."""
    if not r_project or not i_project:
        return 0.0
    return fuzz.token_set_ratio(r_project.lower(), i_project.lower()) / 100.0


def _score_lot_number(r_lot: str, i_lot: str) -> float:
    """Lot-Number Match — exakt oder Substring."""
    if not r_lot or not i_lot:
        return 0.0

    r = r_lot.strip().upper()
    i = i_lot.strip().upper()

    if r == i:
        return 1.0
    if r in i or i in r:
        return 0.7
    return 0.0


# ── Haupt-Matching ───────────────────────────────────────────────────────────


# AENDERUNG [19.09.2026]: BH-47 des Fix-Plans vom 19.09.2026.
# Root Cause: Das Matching kannte keine Zeit. 28 von 58 Matches verbanden
# Roaster-Lots aus 2019-2022 mit Spot-Angeboten von 2026. Ein Roester kauft
# eine Partie im Erntejahr oder kurz danach; liegen Berichts- und
# Angebotsjahr weiter auseinander, kann es nicht dieselbe Partie sein.
# Importer-Lots tragen kein eigenes Jahr — Stellvertreter ist das Crawl-Datum
# der raw-Zeile ("angebot_datum", Spot-Listen sind Momentaufnahmen). Fehlt
# eine der Angaben, wird nicht ausgeschlossen.
MAX_JAHRESABSTAND = 1

# Ohne Partie-Signal reicht fuer "medium" nur ein nahezu gleicher Lotname.
NAME_OHNE_PARTIE_MIN = 0.90


def _zeitlich_moeglich(roaster: dict, importer: dict) -> bool:
    """False, wenn Berichtsjahr und Angebotsjahr zu weit auseinanderliegen."""
    try:
        roestjahr = int(roaster.get("report_year"))
        angebotsjahr = int(str(importer.get("angebot_datum") or "")[:4])
    except (TypeError, ValueError):
        return True
    return abs(roestjahr - angebotsjahr) <= MAX_JAHRESABSTAND


def _compute_match(
    roaster: dict, importer: dict, config: FingerprintConfig
) -> dict | None:
    """Berechne Multi-Signal-Score fuer ein Roaster-Importer-Paar.

    Gewichts-Umverteilung: Signale ohne Daten auf BEIDEN Seiten (z.B. kein ICO-Nummer
    bei Roaster UND Importer) werden ignoriert und ihr Gewicht proportional auf die
    aktiven Signale umverteilt. So werden Lots nicht bestraft, wenn optionale Felder fehlen.

    Returns:
        Match-Dict mit Einzel-Scores und Gesamt-Score, oder None wenn unter Threshold.
    """
    w = config.weights

    # AENDERUNG [19.09.2026]: BH-47 — zeitlich unmoegliche Paare vorab aus.
    if not _zeitlich_moeglich(roaster, importer):
        return None

    # Einzel-Scores
    name_score = _score_name(
        roaster.get("coffee_name", ""), importer.get("coffee_name", "")
    )
    # region bevorzugen, Fallback auf region_cooperative
    region_score = _score_region(
        roaster.get("region") or roaster.get("region_cooperative", ""),
        importer.get("region") or importer.get("region_cooperative", ""),
    )
    ico_score = _score_ico(
        roaster.get("ico_number", ""), importer.get("ico_number", "")
    )
    exporter_score = _score_exporter(
        roaster.get("resolved_importer", ""), importer.get("importer_name", "")
    )
    project_score = _score_project(
        roaster.get("project_name", ""), importer.get("project_name", "")
    )
    lot_number_score = _score_lot_number(
        roaster.get("lot_number", ""), importer.get("lot_number", "")
    )
    cert_score = match_certification(
        roaster.get("certification_id"), importer.get("certification_id")
    )

    # Gewichts-Umverteilung fuer fehlende Signale.
    # Wenn BEIDE Seiten eines Signals keine Daten haben, ist der Score 0 weil
    # kein Vergleich moeglich — nicht weil der Kaffee unterschiedlich ist.
    # Das Gewicht wird auf die aktiven Signale umverteilt, damit der maximal
    # erreichbare Score 100 bleibt.
    signal_data = [
        ("name", name_score, roaster.get("coffee_name"), importer.get("coffee_name")),
        (
            "region",
            region_score,
            roaster.get("region") or roaster.get("region_cooperative"),
            importer.get("region") or importer.get("region_cooperative"),
        ),
        ("ico", ico_score, roaster.get("ico_number"), importer.get("ico_number")),
        (
            "exporter",
            exporter_score,
            roaster.get("resolved_importer"),
            importer.get("importer_name"),
        ),
        (
            "project",
            project_score,
            roaster.get("project_name"),
            importer.get("project_name"),
        ),
        (
            "lot_number",
            lot_number_score,
            roaster.get("lot_number"),
            importer.get("lot_number"),
        ),
        (
            "cert",
            cert_score,
            roaster.get("certification_id"),
            importer.get("certification_id"),
        ),
    ]

    # AENDERUNG [19.09.2026]: BH-24 des Fix-Plans vom 19.09.2026 — ein Signal
    # zaehlt nur, wenn BEIDE Seiten Daten haben.
    # Root Cause: "aktiv, sobald eine Seite Daten hat". importer_name ist
    # immer gesetzt, das Exporter-Signal ging also stets mit Score 0 ein,
    # solange resolved_importer fehlte (bei allen Lots); ebenso lot_number
    # der Spot-Listen. Name + Region ergaben so hoechstens 72,7. Fehlende
    # Angaben sind kein Gegenbeweis — die Aussagekraft begrenzen dafuer die
    # Konfidenz-Regeln unten.
    active_weight_sum = 0.0
    weighted_score_sum = 0.0
    aktive_signale = 0
    for key, score, r_val, i_val in signal_data:
        r_has = bool(r_val and str(r_val).strip())
        i_has = bool(i_val and str(i_val).strip())
        if r_has and i_has:
            active_weight_sum += w.get(key, 0)
            weighted_score_sum += w.get(key, 0) * score
            aktive_signale += 1

    # Gewichteter Gesamt-Score (0-100 Skala) — normalisiert auf aktive Signale
    if active_weight_sum > 0:
        total_score = (weighted_score_sum / active_weight_sum) * 100
    else:
        total_score = 0.0

    # Boost-Regeln: Minimum-Scores bei starken Signalen
    # ICO exakt → min 95
    if ico_score == 1.0:
        total_score = max(total_score, ICO_BOOST_FLOOR)

    # Exporter aufgeloest + Name > 70% → min 88
    if exporter_score >= 0.85 and name_score >= EXPORTER_NAME_MIN_NAME_SCORE:
        total_score = max(total_score, EXPORTER_NAME_BOOST_FLOOR)

    # Projekt-Name > 85% → min 85
    if project_score >= 0.85:
        total_score = max(total_score, PROJECT_BOOST_FLOOR)

    # Threshold pruefen
    if total_score < config.threshold:
        return None

    # Confidence-Level bestimmen
    if total_score >= 85:
        confidence = "high"
    elif total_score >= 70:
        confidence = "medium"
    else:
        confidence = "low"
    # AENDERUNG [19.09.2026]: BH-24 — Aussagekraft begrenzen, seit nur noch
    # beidseitige Signale zaehlen. Name + Region ("Colombia Huila") benennen
    # keine Partie: "high" nur mit einem Partie-Signal, und ein einzelnes
    # Signal ergibt hoechstens "low".
    partie_signal = max(ico_score, lot_number_score, project_score,
                        exporter_score, cert_score)
    if confidence == "high" and partie_signal < 0.85:
        confidence = "medium"
    # AENDERUNG [19.09.2026]: Nachtrag nach dem Match-Lauf vom 19.09.2026.
    # Ohne Partie-Signal hob die Umverteilung reine Regionstreffer auf 70-89
    # Punkte (33 "medium", 48 -> 365 Treffer). "medium" gilt dann nur noch
    # bei nahezu gleichem Namen; sonst bleibt es ein Kandidat ("low").
    if (confidence == "medium" and partie_signal < 0.85
            and name_score < NAME_OHNE_PARTIE_MIN):
        confidence = "low"
    if aktive_signale < 2:
        confidence = "low"

    # Aktive Signale sammeln (Score > 0)
    signals = {}
    if name_score > 0:
        signals["name"] = round(name_score * 100, 1)
    if region_score > 0:
        signals["region"] = round(region_score * 100, 1)
    if ico_score > 0:
        signals["ico"] = round(ico_score * 100, 1)
    if exporter_score > 0:
        signals["exporter"] = round(exporter_score * 100, 1)
    if project_score > 0:
        signals["project"] = round(project_score * 100, 1)
    if lot_number_score > 0:
        signals["lot_number"] = round(lot_number_score * 100, 1)
    if cert_score > 0:
        signals["cert"] = round(cert_score * 100, 1)

    return {
        "roaster_lot_id": roaster["id"],
        "importer_lot_id": importer["id"],
        "name_score": round(name_score * 100, 2),
        "region_score": round(region_score * 100, 2),
        "ico_score": round(ico_score * 100, 2),
        "exporter_score": round(exporter_score * 100, 2),
        "project_score": round(project_score * 100, 2),
        "lot_number_score": round(lot_number_score * 100, 2),
        "cert_score": round(cert_score * 100, 2),
        "match_score": round(total_score, 2),
        "confidence_level": confidence,
        "match_signals": json.dumps(signals),
    }


def run_fingerprint_matching(
    conn, config: FingerprintConfig | None = None
) -> list[dict]:
    """Fuehre Multi-Signal-Matching zwischen Roaster- und Importer-Lots durch.

    Algorithmus:
    1. Exporter-Resolution fuer Roaster-Lots
    2. Origin-Pre-Filter: nur Lots mit gleichem origin_country vergleichen
    3. 7-Signal-Score-Berechnung pro Paar
    4. Boost-Regeln anwenden
    5. Matches ueber Threshold in lot_match speichern

    Args:
        conn: SQLite-Connection
        config: Matching-Konfiguration. Falls None, aus DB laden.

    Returns:
        Liste aller erzeugten Matches.
    """
    if config is None:
        config = load_fingerprint_config(conn)

    # 1. Exporter-Resolution
    resolved = resolve_exporters_for_lots(conn)
    if resolved:
        logger.info(f"[Fingerprint] {resolved} Exporter-Namen aufgeloest.")

    # 2. Daten laden
    # AENDERUNG [19.09.2026]: BH-14 — Lots von Domains, die NACH der
    # Extraktion als false_positive eingestuft wurden, nehmen nicht teil.
    roaster_lots = [
        dict(r) for r in conn.execute(
            "SELECT * FROM roaster_lot_clean WHERE raw_id IS NULL OR raw_id IN "
            f"(SELECT id FROM roaster_lot_raw WHERE {NICHT_ABGELEHNT_ROESTER})"
        ).fetchall()
    ]
    importer_lots = [
        dict(r) for r in conn.execute(
            # AENDERUNG [19.09.2026]: BH-47 — Crawl-Datum der raw-Zeile als
            # Angebotsdatum (clean.created_at ist das Extraktionsdatum).
            "SELECT ic.*, ir.created_at AS angebot_datum FROM importer_lot_clean ic "
            "LEFT JOIN importer_lot_raw ir ON ir.id = ic.raw_id "
            "WHERE ic.raw_id IS NULL OR ic.raw_id IN "
            f"(SELECT id FROM importer_lot_raw WHERE {NICHT_ABGELEHNT_IMPORTEUR})"
        ).fetchall()
    ]

    if not roaster_lots or not importer_lots:
        return []

    # 3. Origin-Pre-Filter: Index nach origin_country
    importer_by_origin: dict[str, list[dict]] = {}
    importer_no_origin: list[dict] = []
    for il in importer_lots:
        origin = (il.get("origin") or "").strip().lower()
        if origin:
            importer_by_origin.setdefault(origin, []).append(il)
        else:
            importer_no_origin.append(il)

    try:
        conn.execute("BEGIN")
        conn.execute("DELETE FROM lot_match")

        # 5. Matching
        matches: list[dict] = []
        for rl in roaster_lots:
            r_origin = (rl.get("origin_country") or "").strip().lower()

            # Kandidaten: gleiche Origin + Lots ohne Origin
            candidates = list(importer_no_origin)
            if r_origin and r_origin in importer_by_origin:
                candidates.extend(importer_by_origin[r_origin])
            elif not r_origin:
                # Roaster ohne Origin → gegen alle vergleichen
                candidates = importer_lots

            for il in candidates:
                match = _compute_match(rl, il, config)
                if match:
                    matches.append(match)

        # 6. Matches in DB speichern
        # AENDERUNG [25.08.2026]: F-26 des Fix-Plans — nur tatsaechlich
        # geschriebene Zeilen zaehlen. INSERT OR IGNORE kann an der
        # UNIQUE-Constraint (roaster_lot_id, importer_lot_id) scheitern; die
        # gemeldete Zahl haette dann nicht zur Datenlage gepasst.
        gespeichert = 0
        for m in matches:
            cur = conn.execute(
                """INSERT OR IGNORE INTO lot_match
                   (roaster_lot_id, importer_lot_id,
                    name_score, region_score, ico_score,
                    exporter_score, project_score, lot_number_score, cert_score,
                    match_score, confidence_level, match_signals)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    m["roaster_lot_id"],
                    m["importer_lot_id"],
                    m["name_score"],
                    m["region_score"],
                    m["ico_score"],
                    m["exporter_score"],
                    m["project_score"],
                    m["lot_number_score"],
                    m["cert_score"],
                    m["match_score"],
                    m["confidence_level"],
                    m["match_signals"],
                ),
            )
            if cur.rowcount:
                gespeichert += 1

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    log_audit(
        "fingerprint_matching",
        f"{gespeichert} Matches gespeichert von {len(matches)} berechneten "
        f"(threshold={config.threshold}, "
        f"roaster={len(roaster_lots)}, importer={len(importer_lots)})",
    )
    logger.info(
        f"[Fingerprint] {len(matches)} Matches (R={len(roaster_lots)}, I={len(importer_lots)}, "
        f"threshold={config.threshold})"
    )

    return matches
