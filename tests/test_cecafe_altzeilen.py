"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Tests fuer BH-26 — CECAFE-Altzeilen (Roasted/Soluble unter
              HS 0901) werden entfernt, wenn die korrigierte Zeile existiert.
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-26 des Fix-Plans vom 19.09.2026.
# Root Cause: F-30 (25.08.2026) stellte Roestkaffee auf HS 090121 und
# loeslichen Kaffee auf 2101 um. Die vorher unter 0901 gespeicherten Zeilen
# blieben stehen — 32 Zeilen, Roasted 2025 etwa doppelt mit 58.702 Sack.

from database import get_db
from db_migrations import run_migrations


def _zeile(conn, hs, species, periode, kg):
    conn.execute(
        "INSERT INTO country_trade_flow (reporter_country, partner_country, flow, hs_code, "
        "period, period_type, species, volume_kg) VALUES ('Brazil', 'ALL', 'export', ?, ?, "
        "'month', ?, ?)", (hs, periode, species, kg))


def test_altzeile_mit_gegenstueck_wird_entfernt():
    with get_db() as conn:
        conn.execute("DELETE FROM country_trade_flow")
        _zeile(conn, "0901", "Roasted", "2025-01", 1000.0)
        _zeile(conn, "090121", "Roasted", "2025-01", 1000.0)
        _zeile(conn, "0901", "Soluble", "2025-02", 500.0)   # ohne Gegenstueck
        _zeile(conn, "0901", "Arabica", "2025-01", 9000.0)  # Rohkaffee bleibt
        run_migrations(conn)
        rest = conn.execute(
            "SELECT hs_code, species FROM country_trade_flow ORDER BY hs_code, species"
        ).fetchall()
        conn.execute("DELETE FROM country_trade_flow")
    assert [tuple(r) for r in rest] == [
        ("0901", "Arabica"), ("0901", "Soluble"), ("090121", "Roasted")]
