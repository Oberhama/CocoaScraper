"""
Author: rahn
Datum: 10.06.2026
Version: 1.1
Beschreibung: Persistenz fuer das Trade-Data-Enrichment — idempotente UPSERTs
              fuer exporter_trade_flow, country_trade_flow, ico_indicator_price
              sowie Speichern von LLM-Firmenprofilen und Berichten.
              Preisableitung (USD/kg) erfolgt zentral hier.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 1

import json
import logging

from helpers import is_http_url
from verarbeitungsergebnis import Verarbeitungsergebnis

from trade_models import (
    CountryFlowRecord,
    ExporterMatch,
    IcoPriceRecord,
    TradeFlowRecord,
    cents_lb_to_usd_kg,
    derive_price_usd_per_kg,
)

logger = logging.getLogger(__name__)


def upsert_exporter_flows(
    conn,
    records: list[tuple[TradeFlowRecord, ExporterMatch]],
) -> dict:
    """UPSERT exporter-attribuierter Fluesse (eine Transaktion pro Aufruf).

    Args:
        conn: SQLite-Connection
        records: Paare aus Flow-Record und aufgeloestem Exporter-Match

    Returns:
        {"upserted": int} — SQLite unterscheidet bei ON CONFLICT nicht
        zwischen Insert und Update, daher ein gemeinsamer Zaehler.
    """
    upserted = 0
    try:
        for rec, match in records:
            conn.execute(
                """INSERT INTO exporter_trade_flow
                   (exporter_group, exporter_name_source, mapping_id, source,
                    origin_country, origin_region, destination_country,
                    period, period_type, species, volume_kg, value_usd,
                    price_usd_per_kg, match_method, match_score, source_url,
                    source_detail)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(exporter_group, source, origin_country,
                               origin_region, destination_country, period,
                               species)
                   DO UPDATE SET
                       exporter_name_source = excluded.exporter_name_source,
                       mapping_id = excluded.mapping_id,
                       period_type = excluded.period_type,
                       volume_kg = excluded.volume_kg,
                       value_usd = excluded.value_usd,
                       price_usd_per_kg = excluded.price_usd_per_kg,
                       match_method = excluded.match_method,
                       match_score = excluded.match_score,
                       source_url = excluded.source_url,
                       source_detail = excluded.source_detail,
                       updated_at = datetime('now')""",
                (
                    match.exporter_group,
                    rec.exporter_name_source,
                    match.mapping_id,
                    rec.source,
                    rec.origin_country,
                    rec.origin_region,
                    rec.destination_country,
                    rec.period,
                    rec.period_type,
                    rec.species,
                    rec.volume_kg,
                    rec.value_usd,
                    derive_price_usd_per_kg(rec.value_usd, rec.volume_kg),
                    match.method,
                    match.score,
                    rec.source_url,
                    rec.source_detail,
                ),
            )
            upserted += 1
        conn.commit()
    except Exception:
        conn.rollback()
        logger.exception("[Trade-Persistenz] upsert_exporter_flows fehlgeschlagen")
        raise
    return {"upserted": upserted}


def upsert_country_flows(conn, records: list[CountryFlowRecord]) -> dict:
    """UPSERT der Comtrade-Referenzfluesse (eine Transaktion pro Aufruf)."""
    upserted = 0
    try:
        for rec in records:
            conn.execute(
                """INSERT INTO country_trade_flow
                   (reporter_country, partner_country, flow, hs_code,
                    period, period_type, species, volume_kg, value_usd,
                    price_usd_per_kg)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(reporter_country, partner_country, flow,
                               hs_code, period, species)
                   DO UPDATE SET
                       period_type = excluded.period_type,
                       volume_kg = excluded.volume_kg,
                       value_usd = excluded.value_usd,
                       price_usd_per_kg = excluded.price_usd_per_kg,
                       updated_at = datetime('now')""",
                (
                    rec.reporter_country,
                    rec.partner_country,
                    rec.flow,
                    rec.hs_code,
                    rec.period,
                    rec.period_type,
                    rec.species,
                    rec.volume_kg,
                    rec.value_usd,
                    derive_price_usd_per_kg(rec.value_usd, rec.volume_kg),
                ),
            )
            upserted += 1
        conn.commit()
    except Exception:
        conn.rollback()
        logger.exception("[Trade-Persistenz] upsert_country_flows fehlgeschlagen")
        raise
    return {"upserted": upserted}


def upsert_ico_prices(conn, records: list[IcoPriceRecord]) -> dict:
    """UPSERT der ICO-Indikatorpreise; USD/kg wird hier abgeleitet."""
    upserted = 0
    try:
        for rec in records:
            conn.execute(
                """INSERT INTO ico_indicator_price
                   (indicator, period, price_us_cents_lb, price_usd_per_kg, source_url)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(indicator, period)
                   DO UPDATE SET
                       price_us_cents_lb = excluded.price_us_cents_lb,
                       price_usd_per_kg = excluded.price_usd_per_kg,
                       source_url = excluded.source_url""",
                (
                    rec.indicator,
                    rec.period,
                    rec.price_us_cents_lb,
                    cents_lb_to_usd_kg(rec.price_us_cents_lb),
                    rec.source_url,
                ),
            )
            upserted += 1
        conn.commit()
    except Exception:
        conn.rollback()
        logger.exception("[Trade-Persistenz] upsert_ico_prices fehlgeschlagen")
        raise
    return {"upserted": upserted}


def save_exporter_profile(conn, exporter_group: str, profile: dict, job_id: str | None,
                          sources: list[str], model: str | None) -> int:
    """Speichert eine neue Profil-Version (Insert, neueste Zeile = aktuell).

    Args:
        profile: Dict mit den ExporterProfile-Feldern (JSON-Listen werden
                 serialisiert)

    Returns:
        id der eingefuegten Zeile.
    """
    try:
        cur = conn.execute(
            """INSERT INTO exporter_profile
               (exporter_group, job_id, website, headquarters, founded_year,
                sourcing_countries, offices, estimated_annual_volume_kg,
                volume_statement, certifications, farmer_programs, summary,
                sources_json, model)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                exporter_group,
                job_id,
                # AENDERUNG [25.08.2026]: F-04 — website kommt aus der LLM-Antwort
                # und wird im Trade-Drilldown als Link gerendert.
                profile.get("website") if is_http_url(profile.get("website")) else None,
                profile.get("headquarters"),
                profile.get("founded_year"),
                json.dumps(profile.get("sourcing_countries") or []),
                json.dumps(profile.get("offices") or []),
                profile.get("estimated_annual_volume_kg"),
                profile.get("volume_statement"),
                json.dumps(profile.get("certifications") or []),
                json.dumps(profile.get("farmer_programs") or []),
                profile.get("summary"),
                json.dumps(sources or []),
                model,
            ),
        )
        conn.commit()
        return cur.lastrowid
    except Exception:
        conn.rollback()
        logger.exception("[Trade-Persistenz] save_exporter_profile fehlgeschlagen")
        raise


def upsert_exporter_reports(conn, exporter_group: str, reports: list[dict]) -> dict:
    """UPSERT gefundener Berichte/News (Key: exporter_group + url).

    Returns:
        {"upserted": int, "verworfen": {Grund: Anzahl}} — gezaehlt wird die
        WIRKUNG (tatsaechlich geschriebene Zeilen), nicht die Absicht.
    """
    # AENDERUNG [30.08.2026]: Ergebnisform aus verarbeitungsergebnis.py —
    # dieselbe Fehlerklasse wie in save_lots/save_importer_lots: vorher
    # zaehlte "upserted" auch Zeilen, die die WHERE-Klausel (s.u.) oder ein
    # Konflikt gar nicht geschrieben hat.
    ergebnis = Verarbeitungsergebnis()
    try:
        for rep in reports:
            # AENDERUNG [25.08.2026]: F-04 — Report-URLs stammen aus der
            # LLM-Recherche und werden als Link gerendert. Ohne http(s)-Schema
            # gar nicht erst speichern (url ist Teil des UPSERT-Keys).
            if not is_http_url(rep.get("url")):
                if rep.get("url"):
                    logger.warning(
                        "[Trade-Persistenz] Report-URL ohne http(s)-Schema verworfen: %s",
                        str(rep.get("url"))[:120],
                    )
                ergebnis.verwirf("url_ohne_http")
                continue
            # AENDERUNG [30.08.2026]: Ein fehlgeschlagener Re-Parse darf einen
            # bereits erfolgreich geparsten Bericht nicht anfassen.
            # Root Cause: _research_reports liefert im Fehlerfall ein Dict nur
            # mit url/parse_status='failed' — das bedingungslose DO UPDATE
            # ueberschrieb dann title, summary, findings_json und model einer
            # 'parsed'-Zeile mit NULL: aus Idempotenz wurde Datenverlust.
            # Bewusst KEIN feldweises COALESCE: das ergaebe einen Mischzustand
            # aus altem Inhalt und neuem Status 'failed'. Die Fortschreibung
            # found->failed bleibt erlaubt, ebenso jeder neue 'parsed'-Stand.
            cur = conn.execute(
                """INSERT INTO exporter_report
                   (exporter_group, report_type, title, url, published_date,
                    summary, findings_json, parse_status, model)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(exporter_group, url)
                   DO UPDATE SET
                       report_type = excluded.report_type,
                       title = excluded.title,
                       published_date = excluded.published_date,
                       summary = excluded.summary,
                       findings_json = excluded.findings_json,
                       parse_status = excluded.parse_status,
                       model = excluded.model,
                       updated_at = datetime('now')
                   WHERE NOT (excluded.parse_status = 'failed'
                              AND exporter_report.parse_status = 'parsed')""",
                (
                    exporter_group,
                    rep.get("report_type") or "other",
                    rep.get("title"),
                    rep["url"],
                    rep.get("published_date"),
                    rep.get("summary"),
                    json.dumps(rep.get("findings")) if rep.get("findings") else None,
                    rep.get("parse_status") or "found",
                    rep.get("model"),
                ),
            )
            if cur.rowcount:
                ergebnis.zaehle()
            else:
                ergebnis.verwirf("failed_ueberschreibt_parsed_nicht")
        conn.commit()
    except Exception:
        conn.rollback()
        logger.exception("[Trade-Persistenz] upsert_exporter_reports fehlgeschlagen")
        raise
    if ergebnis.verworfen:
        logger.info(
            "[Trade-Persistenz] %s: %d Berichte geschrieben, verworfen: %s",
            exporter_group, ergebnis.erledigt, ergebnis.verworfen,
        )
    return ergebnis.als_dict("upserted")
