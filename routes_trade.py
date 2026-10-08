"""
Author: rahn
Datum: 10.06.2026
Version: 1.1
Beschreibung: Lese- und Aggregations-Endpoints fuer das Trade-Data-Enrichment —
              Coverage-Summary je Exporter-Gruppe, paginierte/filterbare
              Flow-Listen, Drilldown pro Gruppe (Flows + Profil + Reports),
              ICO-Preiszeitreihe und Comtrade-Referenzfluesse.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 1

import json
import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from database import get_db, rows_to_list
from error_responses import http_fehler
from helpers import log_audit, rows_to_csv
from trade_models import SPECIES_BY_ICO_INDICATOR

logger = logging.getLogger(__name__)

router = APIRouter()

# AENDERUNG 10.06.2026: Coverage-Aggregation als SSOT — von der JSON-Summary
# und dem CSV-Export gemeinsam genutzt.
# Flow-Kennzahlen via korrelierte Subqueries statt JOIN auf exporter_trade_flow:
# der JOIN mit den Subsidiary-Zeilen (ein parent hat mehrere) blaeht SUM()
# sonst um die Anzahl Toechter auf (ECOM x5, NKG x4) — Volumen/Wert waren
# in der Uebersicht dadurch verfaelscht.
_SUMMARY_SQL = """SELECT m.parent_importer AS exporter_group,
          COUNT(DISTINCT m.id) AS subsidiaries,
          (SELECT COUNT(*) FROM exporter_trade_flow f
           WHERE f.exporter_group = m.parent_importer) AS flow_count,
          (SELECT COUNT(DISTINCT origin_country) FROM exporter_trade_flow f
           WHERE f.exporter_group = m.parent_importer) AS origin_count,
          (SELECT COUNT(DISTINCT destination_country) FROM exporter_trade_flow f
           WHERE f.exporter_group = m.parent_importer) AS destination_count,
          (SELECT MAX(period) FROM exporter_trade_flow f
           WHERE f.exporter_group = m.parent_importer) AS latest_period,
          (SELECT SUM(volume_kg) FROM exporter_trade_flow f
           WHERE f.exporter_group = m.parent_importer) AS total_volume_kg,
          (SELECT SUM(value_usd) FROM exporter_trade_flow f
           WHERE f.exporter_group = m.parent_importer) AS total_value_usd,
          -- AENDERUNG [25.08.2026]: F-29 des Fix-Plans — Volumen je Quelle.
          -- Root Cause: total_volume_kg summiert quellenuebergreifend. Fuer
          -- eine Gruppe mit Trase-Daten UND LLM-Recherche wird das nach
          -- Ziellaendern aufgeschluesselte Trase-Volumen zur Gesamtschaetzung
          -- der LLM-Recherche addiert; ebenso Jahres- (trase) und
          -- Monatsrecords (ucda) unterschiedslos. Im Bestand gemessen:
          -- ECOM hat einen einzigen LLM-Record ueber 3 Mrd. kg
          -- (destination 'ALL', also bereits der Gesamtexport), der zu 2952
          -- nach Ziel aufgeschluesselten Trase-Zeilen addiert wird.
          -- total_volume_kg bleibt fuer die Abwaertskompatibilitaet erhalten,
          -- die Oberflaeche zeigt aber volume_by_source.
          (SELECT group_concat(zeile, '|') FROM (
             SELECT f.source || ':' || CAST(COALESCE(SUM(f.volume_kg), 0) AS INTEGER)
                    AS zeile
             FROM exporter_trade_flow f
             WHERE f.exporter_group = m.parent_importer
             GROUP BY f.source ORDER BY f.source)) AS volume_by_source,
          (SELECT MAX(p.created_at) FROM exporter_profile p
           WHERE p.exporter_group = m.parent_importer) AS profile_at,
          (SELECT COUNT(*) FROM exporter_report r
           WHERE r.exporter_group = m.parent_importer) AS report_count
   FROM exporter_mapping m
   GROUP BY m.parent_importer
   ORDER BY m.parent_importer COLLATE NOCASE"""


def _trade_summary_rows(conn):
    """Coverage-Zeilen je Exporter-Gruppe (SSOT fuer Summary + Export)."""
    return conn.execute(_SUMMARY_SQL).fetchall()


def _volumen_je_quelle(roh: str | None) -> dict[str, float]:
    """Wandelt 'trase:12400|ucda:3100' in ein Dict um.

    AENDERUNG [25.08.2026]: F-29 des Fix-Plans — die Coverage-Tabelle zeigt
    das Volumen je Quelle statt einer quellenuebergreifenden Summe.
    """
    ergebnis: dict[str, float] = {}
    for teil in (roh or "").split("|"):
        if ":" not in teil:
            continue
        quelle, _, wert = teil.partition(":")
        try:
            ergebnis[quelle] = float(wert)
        except ValueError:
            continue
    return ergebnis


def _parse_profile_row(row: dict) -> dict:
    """JSON-Felder einer exporter_profile-Zeile in Listen umwandeln."""
    for field in ("sourcing_countries", "offices", "certifications",
                  "farmer_programs", "sources_json"):
        try:
            row[field] = json.loads(row[field]) if row.get(field) else []
        except (json.JSONDecodeError, TypeError):
            row[field] = []
    return row


# AENDERUNG [25.08.2026]: F-31 des Fix-Plans — Perioden-Grenzen normalisieren.
# Root Cause: period haelt je nach Quelle 'YYYY' (Trase, Comtrade) oder
# 'YYYY-MM' (UCDA, CECAFE). Der Vergleich period <= ? ist eine reine
# Stringoperation, und '2023-05' > '2023'. Ein Filter "2023 bis 2023" verwarf
# damit SAEMTLICHE Monatsdatensaetze dieses Jahres — ohne jeden Hinweis.
# Betroffen waren genau die zuletzt ergaenzten Quellen UCDA und CECAFE, die
# ausschliesslich Monatswerte liefern. Gemessen:
#   Filter 2023..2023 -> ['2023']            (1 Treffer)
#   ohne Filter       -> ['2023-05','2023']  (2 Treffer)
# Die Logik war zudem in drei Endpoints dupliziert.
def _period_bounds(
    period_from: str | None, period_to: str | None
) -> tuple[str | None, str | None]:
    """Erweitert vierstellige Jahresangaben auf die volle Periodenspanne.

    '2023' als Obergrenze wird zu '2023-12', damit '2023-05' hineinfaellt.
    Als Untergrenze ist '2023' bereits korrekt ('2023' <= '2023-01').
    """
    von = (period_from or "").strip() or None
    bis = (period_to or "").strip() or None
    if bis and len(bis) == 4 and bis.isdigit():
        bis = f"{bis}-12"
    return von, bis


def _period_filter(
    where: list, params: list, period_from: str | None, period_to: str | None
) -> None:
    """Haengt die Perioden-Bedingungen an where/params an (SSOT)."""
    von, bis = _period_bounds(period_from, period_to)
    if von:
        where.append("period >= ?")
        params.append(von)
    if bis:
        where.append("period <= ?")
        params.append(bis)


@router.get("/api/trade/summary")
def trade_summary():
    """Coverage-Uebersicht je Exporter-Gruppe.

    Liefert pro parent_importer aus exporter_mapping: Flow-Anzahl,
    distinct Origins/Destinations, letzte Periode, Profil-Status und
    Report-Anzahl.
    """
    try:
        with get_db() as conn:
            rows = _trade_summary_rows(conn)
        gruppen = rows_to_list(rows)
        for g in gruppen:
            g["volume_by_source"] = _volumen_je_quelle(g.get("volume_by_source"))
        return {"groups": gruppen}
    except Exception as exc:
        # AENDERUNG [25.08.2026]: F-39 — generalisierte Meldung
        raise http_fehler(
            "routes_trade", "Coverage-Uebersicht konnte nicht geladen werden.", exc
        ) from exc


@router.get("/api/export/trade/summary")
def export_trade_summary():
    """CSV-Export der Coverage-Uebersicht (gleiche Aggregation wie die
    Tabelle im Trade-Daten-Tab)."""
    try:
        with get_db() as conn:
            rows = _trade_summary_rows(conn)
        log_audit("trade_export", f"Coverage-Summary CSV ({len(rows)} Gruppen)")
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        return Response(
            content=rows_to_csv(rows),
            media_type="text/csv",
            headers={
                "Content-Disposition":
                    f"attachment; filename=trade_summary_{ts}.csv"
            },
        )
    except Exception as exc:
        # AENDERUNG [25.08.2026]: F-39 — generalisierte Meldung
        raise http_fehler(
            "routes_trade", "Coverage-Export konnte nicht erzeugt werden.", exc
        ) from exc


@router.get("/api/trade/flows")
def list_trade_flows(
    exporter: Optional[str] = None,
    source: Optional[str] = None,
    origin: Optional[str] = None,
    destination: Optional[str] = None,
    period_from: Optional[str] = None,
    period_to: Optional[str] = None,
    limit: int = Query(200, ge=1, le=5000),
    offset: int = Query(0, ge=0),
):
    """Paginierte, filterbare Liste der exporter-attribuierten Fluesse."""
    try:
        where = []
        params: list = []
        if exporter:
            where.append("exporter_group = ?")
            params.append(exporter)
        if source:
            where.append("source = ?")
            params.append(source)
        if origin:
            where.append("origin_country = ?")
            params.append(origin)
        if destination:
            where.append("destination_country = ?")
            params.append(destination)
        # AENDERUNG [25.08.2026]: F-31 — gemeinsame Filterlogik (SSOT)
        _period_filter(where, params, period_from, period_to)
        where_sql = ("WHERE " + " AND ".join(where)) if where else ""

        with get_db() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM exporter_trade_flow {where_sql}", params
            ).fetchone()[0]
            # AENDERUNG [30.08.2026]: Jahres- und Monatsrecords sauber
            # gruppieren. Root Cause: ORDER BY period DESC sortiert den
            # String '2023-05' VOR '2023' — Monats- und Jahreszeilen
            # desselben Jahres standen damit wild gemischt. Jetzt: erst nach
            # Jahr, innerhalb eines Jahres die Jahreszeile vor den (absteigend
            # sortierten) Monaten.
            rows = conn.execute(
                f"""SELECT * FROM exporter_trade_flow {where_sql}
                    ORDER BY substr(period, 1, 4) DESC,
                             CASE period_type WHEN 'year' THEN 0 ELSE 1 END,
                             period DESC, exporter_group, origin_country
                    LIMIT ? OFFSET ?""",
                params + [limit, offset],
            ).fetchall()
        return {"rows": rows_to_list(rows), "total": total,
                "limit": limit, "offset": offset}
    except Exception as exc:
        # AENDERUNG [25.08.2026]: F-39 — generalisierte Meldung
        raise http_fehler(
            "routes_trade", "Handelsstroeme konnten nicht geladen werden.", exc
        ) from exc


# AENDERUNG 10.06.2026: Query-Parameter statt Path-Parameter — Gruppennamen
# koennen einen Slash enthalten ('Olam/ofi'), der als Path-Segment vom
# ASGI-Server zerlegt wird (404). Query-Encoding ist hier robust.
@router.get("/api/trade/exporters")
def trade_exporter_detail(group: str = Query(..., min_length=1)):
    """Drilldown fuer eine Exporter-Gruppe.

    Liefert aggregierte Fluesse (Origin x Destination x Jahr), das neueste
    LLM-Profil, die Reports-Liste und Kennzahlen.
    """
    try:
        with get_db() as conn:
            exists = conn.execute(
                "SELECT 1 FROM exporter_mapping WHERE parent_importer = ? LIMIT 1",
                (group,),
            ).fetchone()
            if not exists:
                raise HTTPException(
                    status_code=404, detail=f"Exporter-Gruppe '{group}' nicht gefunden"
                )

            # AENDERUNG 10.06.2026: species in Aggregation und Gruppierung
            agg = conn.execute(
                """SELECT origin_country, origin_region, destination_country,
                          substr(period, 1, 4) AS year, source, species,
                          SUM(volume_kg) AS volume_kg,
                          SUM(value_usd) AS value_usd,
                          COUNT(*) AS flow_count
                   FROM exporter_trade_flow
                   WHERE exporter_group = ?
                   GROUP BY origin_country, origin_region, destination_country,
                            substr(period, 1, 4), source, species
                   ORDER BY year DESC, volume_kg DESC""",
                (group,),
            ).fetchall()

            profile_row = conn.execute(
                """SELECT * FROM exporter_profile
                   WHERE exporter_group = ?
                   ORDER BY created_at DESC, id DESC LIMIT 1""",
                (group,),
            ).fetchone()

            reports = conn.execute(
                """SELECT id, report_type, title, url, published_date, summary,
                          parse_status, created_at
                   FROM exporter_report WHERE exporter_group = ?
                   ORDER BY published_date DESC, created_at DESC""",
                (group,),
            ).fetchall()

            subsidiaries = conn.execute(
                """SELECT id, subsidiary_name, alias_brands, country, notes
                   FROM exporter_mapping WHERE parent_importer = ?
                   ORDER BY subsidiary_name COLLATE NOCASE""",
                (group,),
            ).fetchall()

            totals = conn.execute(
                """SELECT SUM(volume_kg) AS total_volume_kg,
                          SUM(value_usd) AS total_value_usd,
                          COUNT(*) AS flow_count,
                          MIN(period) AS first_period,
                          MAX(period) AS last_period
                   FROM exporter_trade_flow WHERE exporter_group = ?""",
                (group,),
            ).fetchone()

            # AENDERUNG [25.08.2026]: F-29 des Fix-Plans — Kennzahlen je Quelle.
            # Die quellenuebergreifende Summe in totals bleibt fuer die
            # Abwaertskompatibilitaet erhalten, ist aber fachlich nicht
            # belastbar: Trase liefert nach Zielland aufgeschluesselte
            # Jahreswerte, die LLM-Recherche eine Gesamtschaetzung mit
            # destination 'ALL', UCDA Monatswerte. Die Oberflaeche zeigt
            # deshalb totals_by_source.
            totals_by_source = conn.execute(
                """SELECT source,
                          SUM(volume_kg) AS volume_kg,
                          SUM(value_usd) AS value_usd,
                          COUNT(*) AS flow_count,
                          MIN(period) AS first_period,
                          MAX(period) AS last_period,
                          period_type
                   FROM exporter_trade_flow WHERE exporter_group = ?
                   -- AENDERUNG [19.09.2026]: BH-38 — period_type gehoert in
                   -- die Gruppierung. Ungruppiert waehlte SQLite einen
                   -- beliebigen Wert und summierte Jahres- und Monatszeilen
                   -- derselben Quelle (llm) zu einer Zahl.
                   GROUP BY source, period_type ORDER BY source, period_type""",
                (group,),
            ).fetchall()

        profile = None
        if profile_row:
            profile = _parse_profile_row(dict(profile_row))

        return {
            "exporter_group": group,
            "subsidiaries": rows_to_list(subsidiaries),
            "totals": dict(totals) if totals else {},
            "totals_by_source": rows_to_list(totals_by_source),
            "flows_aggregated": rows_to_list(agg),
            "profile": profile,
            "reports": rows_to_list(reports),
        }
    except HTTPException:
        raise
    except Exception as exc:
        # AENDERUNG [25.08.2026]: F-39 — generalisierte Meldung
        raise http_fehler(
            "routes_trade", "Exporter-Details konnten nicht geladen werden.", exc
        ) from exc


@router.get("/api/trade/ico-prices")
def list_ico_prices(
    indicator: Optional[str] = None,
    period_from: Optional[str] = None,
    period_to: Optional[str] = None,
    limit: int = Query(500, ge=1, le=5000),
    offset: int = Query(0, ge=0),
):
    """ICO-Indikatorpreis-Zeitreihe (Monatsmittel, US-Cents/lb + USD/kg)."""
    try:
        where = []
        params: list = []
        if indicator:
            where.append("indicator = ?")
            params.append(indicator)
        # AENDERUNG [25.08.2026]: F-31 — gemeinsame Filterlogik (SSOT)
        _period_filter(where, params, period_from, period_to)
        where_sql = ("WHERE " + " AND ".join(where)) if where else ""

        with get_db() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM ico_indicator_price {where_sql}", params
            ).fetchone()[0]
            rows = conn.execute(
                f"""SELECT * FROM ico_indicator_price {where_sql}
                    ORDER BY period DESC, indicator LIMIT ? OFFSET ?""",
                params + [limit, offset],
            ).fetchall()
        # AENDERUNG 10.06.2026: Art je Indikatorgruppe ergaenzen (abgeleitet
        # aus der ICO-Gruppendefinition, composite mischt beide -> '')
        row_dicts = rows_to_list(rows)
        for row in row_dicts:
            row["species"] = SPECIES_BY_ICO_INDICATOR.get(row.get("indicator"), "")
        return {"rows": row_dicts, "total": total,
                "limit": limit, "offset": offset}
    except Exception as exc:
        # AENDERUNG [25.08.2026]: F-39 — generalisierte Meldung
        raise http_fehler(
            "routes_trade", "ICO-Preise konnten nicht geladen werden.", exc
        ) from exc


@router.get("/api/trade/country-flows")
def list_country_flows(
    reporter: Optional[str] = None,
    partner: Optional[str] = None,
    period_from: Optional[str] = None,
    period_to: Optional[str] = None,
    limit: int = Query(200, ge=1, le=5000),
    offset: int = Query(0, ge=0),
):
    """Comtrade-Referenzfluesse Land-zu-Land (HS 0901), paginiert."""
    try:
        where = []
        params: list = []
        if reporter:
            where.append("reporter_country = ?")
            params.append(reporter)
        if partner:
            where.append("partner_country = ?")
            params.append(partner)
        # AENDERUNG [25.08.2026]: F-31 — gemeinsame Filterlogik (SSOT)
        _period_filter(where, params, period_from, period_to)
        where_sql = ("WHERE " + " AND ".join(where)) if where else ""

        with get_db() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM country_trade_flow {where_sql}", params
            ).fetchone()[0]
            rows = conn.execute(
                f"""SELECT * FROM country_trade_flow {where_sql}
                    ORDER BY period DESC, reporter_country, volume_kg DESC
                    LIMIT ? OFFSET ?""",
                params + [limit, offset],
            ).fetchall()
        return {"rows": rows_to_list(rows), "total": total,
                "limit": limit, "offset": offset}
    except Exception as exc:
        # AENDERUNG [25.08.2026]: F-39 — generalisierte Meldung
        raise http_fehler(
            "routes_trade", "Laenderfluesse konnten nicht geladen werden.", exc
        ) from exc
