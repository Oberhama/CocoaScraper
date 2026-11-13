"""
Author: rahn
Datum: 02.11.2026
Version: 2.0
Beschreibung: Persistenz des Cocoa-Herstellerprofils. Pro Hersteller/Domain
              besteht hoechstens eine Cocoa-Zeile in roaster_lot_raw.
"""
# AENDERUNG [15.10.2026]: Cocoa-Persistenz aus lot_persistence.py ausgelagert,
# damit Kakao- und Kaffee-Regeln getrennt bleiben und die Dateigroesse passt.
# AENDERUNG [02.11.2026]: Test 2 — Upsert statt Lot-Duplikatpruefung. Ein
# erneuter Crawl fuehrt das neue Profil mit der vorhandenen Zeile zusammen
# (cocoa_profile_merge) und aktualisiert sie samt zugehoeriger clean-Zeile.

from cocoa_profile_fields import (
    COCOA_PROFILE_COLUMNS,
    COCOA_PROFILE_CONTENT_FIELDS,
    COCOA_PROFILE_CONTENT_WHERE_SQL,
)
from cocoa_profile_merge import fasse_profile_zusammen

_AKTUALISIERBAR = (*COCOA_PROFILE_COLUMNS, "report_year", "source_url")


def ist_cocoa_profil(profil: dict) -> bool:
    """Erkennt Kakao-Datensaetze anhand mindestens eines Inhaltsfelds."""
    return any(profil.get(feld) is not None for feld in COCOA_PROFILE_CONTENT_FIELDS)


def _vorhandenes_profil(conn, roaster_name: str):
    return conn.execute(
        f"SELECT id, roaster_name, source_type, {', '.join(_AKTUALISIERBAR)} "
        "FROM roaster_lot_raw "
        "WHERE COALESCE(roaster_name, '') = COALESCE(?, '') "
        f"AND ({COCOA_PROFILE_CONTENT_WHERE_SQL}) ORDER BY id LIMIT 1",
        (roaster_name,),
    ).fetchone()


def speichere_cocoa_profil(
    conn,
    profil: dict,
    roaster_name: str,
    domain_id: int | None,
) -> bool:
    """Legt das Profil an oder fuehrt es mit dem vorhandenen zusammen.

    Returns:
        True bei neuer Zeile, False wenn eine vorhandene aktualisiert wurde.
    """
    profil = dict(profil, roaster_name=roaster_name)
    vorhanden = _vorhandenes_profil(conn, roaster_name)
    if vorhanden is not None:
        # Das neue Profil steht vorn: bei Jahresgleichstand gewinnt es.
        profil = fasse_profile_zusammen([profil, dict(vorhanden)])[0]
        zuweisungen = ", ".join(f"{feld} = ?" for feld in _AKTUALISIERBAR)
        werte = tuple(profil.get(feld) for feld in _AKTUALISIERBAR)
        conn.execute(
            f"UPDATE roaster_lot_raw SET {zuweisungen} WHERE id = ?",
            (*werte, vorhanden["id"]),
        )
        conn.execute(
            f"UPDATE roaster_lot_clean SET {zuweisungen} WHERE raw_id = ?",
            (*werte, vorhanden["id"]),
        )
        return False

    werte = {
        "roaster_name": roaster_name,
        "source_type": profil.get("source_type", "llm"),
        "processed": 1,
        **{feld: profil.get(feld) for feld in _AKTUALISIERBAR},
    }
    werte["company"] = (profil.get("company") or roaster_name).strip()
    cursor = conn.execute(
        f"INSERT INTO roaster_lot_raw ({', '.join(werte)}) "
        f"VALUES ({', '.join('?' for _ in werte)})",
        tuple(werte.values()),
    )
    if domain_id is not None:
        conn.execute(
            "UPDATE roaster_lot_raw SET domain_id = ? WHERE id = ?",
            (domain_id, cursor.lastrowid),
        )
    return True
