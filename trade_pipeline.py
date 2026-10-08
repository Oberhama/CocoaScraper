"""
Author: rahn
Datum: 10.06.2026
Version: 1.1
Beschreibung: Orchestrierung des Trade-Data-Fetch — laedt exporter_mapping,
              ruft die Quell-Konnektoren auf (Comtrade, ICO, Trase, CECAFE,
              UCDA), matcht Quell-Exporteurnamen auf Exporter-Gruppen und
              persistiert idempotent per UPSERT. Fehler werden pro Quelle
              isoliert: eine kaputte Quelle bricht den Lauf nicht ab, jeder
              Fehler landet in error_log und im Job-Summary.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 1

import logging
from datetime import date

import trade_cecafe
import trade_comtrade
import trade_ico
import trade_trase
import trade_ucda
from database import get_db
from helpers import log_audit, log_error
from trade_matching import load_mapping_rows, match_exporter_name
from trade_persistence import (
    upsert_country_flows,
    upsert_exporter_flows,
    upsert_ico_prices,
)

logger = logging.getLogger(__name__)

DEFAULT_YEARS_BACK = 5

# Registrierte Quell-Konnektoren
# AENDERUNG 10.06.2026 (Phase 2): trase (exporter-attribuiert) + cecafe
# (Monats-Laenderfluesse Brasilien; Exporter-Ranking ist Mitgliederbereich)
# AENDERUNG 10.06.2026: ucda (Uganda Foreign-Buyer-Reports, exporter-attribuiert)
CONNECTORS = {
    "comtrade": trade_comtrade.fetch_flows,
    "ico": trade_ico.fetch_flows,
    "trase": trade_trase.fetch_flows,
    "cecafe": trade_cecafe.fetch_flows,
    "ucda": trade_ucda.fetch_flows,
}


def _years_range(years_back: int) -> list[int]:
    """Letzte N vollstaendige Jahre plus laufendes Jahr."""
    current = date.today().year
    return list(range(current - years_back, current + 1))


def _match_and_pair(flows, mapping_rows, unmatched: list[str]):
    """Ordnet Flow-Records ihren Exporter-Gruppen zu und merged Kollisionen.

    Records ohne Treffer werden NICHT persistiert (kein Raten), sondern
    in unmatched gezaehlt und im Summary ausgewiesen.

    AENDERUNG 10.06.2026: Merge nach dem Matching — wenn mehrere
    Quell-Exporteure (Toechter) auf dieselbe Gruppe und denselben
    UPSERT-Key aufloesen, wuerde der UPSERT sonst Volumen ueberschreiben
    statt summieren (Datenverlust, im Trase-Lauf ~3% der Records).
    """
    merged: dict[tuple, list] = {}
    for rec in flows:
        match = match_exporter_name(rec.exporter_name_source, mapping_rows)
        if not match:
            if rec.exporter_name_source:
                unmatched.append(rec.exporter_name_source)
            continue
        # AENDERUNG 10.06.2026: species im Merge-Key (passt zum UPSERT-Key) —
        # sonst wuerden z.B. UCDA-Robusta- und -Arabica-Records desselben
        # Kaeufers faelschlich zu einem Record summiert.
        key = (
            match.exporter_group,
            rec.source,
            rec.origin_country,
            rec.origin_region,
            rec.destination_country,
            rec.period,
            rec.species,
        )
        if key not in merged:
            merged[key] = [rec, match]
            continue
        existing_rec = merged[key][0]
        # Volumen/Wert summieren (None bleibt None wenn beide fehlen)
        if rec.volume_kg is not None:
            existing_rec.volume_kg = (existing_rec.volume_kg or 0.0) + rec.volume_kg
        if rec.value_usd is not None:
            existing_rec.value_usd = (existing_rec.value_usd or 0.0) + rec.value_usd
        # Quellnamen fuer Audit zusammenfuehren (Laenge begrenzen)
        if (
            rec.exporter_name_source
            and rec.exporter_name_source not in (existing_rec.exporter_name_source or "")
        ):
            combined = f"{existing_rec.exporter_name_source}; {rec.exporter_name_source}"
            existing_rec.exporter_name_source = combined[:500]
    return [tuple(v) for v in merged.values()]


def run_trade_fetch(
    sources: list[str] | None = None,
    years_back: int = DEFAULT_YEARS_BACK,
    progress_callback=None,
    cancel_check=None,
) -> dict:
    """Fuehrt den Trade-Data-Fetch fuer die gewaehlten Quellen aus.

    Args:
        sources: Teilmenge von CONNECTORS.keys(); None = alle
        years_back: Anzahl Jahre Historie (Default 5)
        progress_callback: optional, erhaelt Progress-Dicts
        cancel_check: optional, Callable -> True bricht ab

    Returns:
        Summary-Dict: records_by_source, upserted_by_source,
        unmatched_exporters, errors.
    """
    requested = sources or list(CONNECTORS.keys())
    unknown = [s for s in requested if s not in CONNECTORS]
    if unknown:
        raise ValueError(f"Unbekannte Quellen: {unknown}")

    years = _years_range(years_back)
    summary = {
        "sources": requested,
        "years": years,
        "records_by_source": {},
        "upserted_by_source": {},
        "unmatched_exporters": [],
        "errors": [],
    }

    with get_db() as conn:
        mapping_rows = load_mapping_rows(conn)

    for source in requested:
        if cancel_check and cancel_check():
            summary["errors"].append("Abgebrochen durch Benutzer")
            break
        if progress_callback:
            progress_callback({"source": source, "step": "Start"})
        # AENDERUNG [30.08.2026]: Fetch- und Persist-Fehler unterscheidbar
        # machen und WIRKUNG statt 0 melden.
        # Root Cause: Schlug erst der UPSERT fehl, setzte der except-Zweig
        # records_by_source auf 0 — obwohl der Konnektor Daten geholt hatte
        # und upsert_country_flows/upsert_ico_prices bereits einzeln
        # committet hatten. Die Zahlen im Summary widersprachen damit der
        # Datenlage, und ein Netzproblem war von einem DB-Problem nicht zu
        # unterscheiden.
        fetched = 0
        upserted = 0
        phase = "fetch"
        try:
            result = CONNECTORS[source](
                years,
                exporter_rows=mapping_rows,
                progress_cb=progress_callback,
                cancel_check=cancel_check,
            )
            summary["errors"].extend(result.errors)
            fetched = (
                len(result.country_flows)
                + len(result.ico_prices)
                + len(result.flows)
            )

            phase = "persist"
            unmatched: list[str] = []
            with get_db() as conn:
                if result.country_flows:
                    upserted += upsert_country_flows(conn, result.country_flows)[
                        "upserted"
                    ]
                if result.ico_prices:
                    upserted += upsert_ico_prices(conn, result.ico_prices)["upserted"]
                if result.flows:
                    pairs = _match_and_pair(result.flows, mapping_rows, unmatched)
                    upserted += upsert_exporter_flows(conn, pairs)["upserted"]

            # Unmatched deduplizieren, aber Sichtbarkeit erhalten
            summary["unmatched_exporters"].extend(sorted(set(unmatched)))
            if progress_callback:
                progress_callback(
                    {
                        "source": source,
                        "step": "Fertig",
                        "records_fetched": fetched,
                        "records_upserted": upserted,
                        "unmatched": len(set(unmatched)),
                    }
                )
            logger.info(
                f"[Trade-Pipeline] {source}: {fetched} Records geholt, "
                f"{upserted} upserted, {len(set(unmatched))} unmatched"
            )
        except Exception as exc:
            # Quelle isolieren: Fehler protokollieren, naechste Quelle laeuft
            msg = f"Quelle '{source}' fehlgeschlagen (Phase {phase}): {exc}"
            logger.exception(f"[Trade-Pipeline] {msg}")
            log_error("trade_pipeline", "exception", msg)
            summary["errors"].append(msg)
        summary["records_by_source"][source] = fetched
        summary["upserted_by_source"][source] = upserted

    log_audit(
        "trade_fetch_complete",
        f"Quellen={requested}, upserted={summary['upserted_by_source']}, "
        f"Fehler={len(summary['errors'])}",
    )
    return summary
