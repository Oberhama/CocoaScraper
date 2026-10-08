"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: UN-Comtrade-Konnektor fuer das Trade-Data-Enrichment.
              Holt Land-zu-Land-Exportfluesse fuer HS 0901 (Kaffee) der
              Kaffee-Produktionslaender (lookup_data.COUNTRY_M49).
              Mit COMTRADE_API_KEY: voller Daten-Endpoint (Jahre gebuendelt).
              Ohne Key: oeffentlicher Preview-Endpoint, ein Call pro
              Reporter+Jahr (max 500 Records/Call, Tageslimit) — wird
              ausdruecklich geloggt und im Ergebnis ausgewiesen.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 1

import logging
import os
import time

import httpx

from helpers import log_error, normalize_country
from lookup_data import COUNTRY_M49
from trade_models import HS_CODE_ROHKAFFEE, ConnectorResult, CountryFlowRecord

logger = logging.getLogger(__name__)

# Authentifizierter Endpoint (Registrierung: comtradedeveloper.un.org)
COMTRADE_DATA_URL = "https://comtradeapi.un.org/data/v1/get/C/A/HS"
# Oeffentlicher Preview-Endpoint (limitiert: ~max 500 Records pro Call)
COMTRADE_PREVIEW_URL = "https://comtradeapi.un.org/public/v1/preview/C/A/HS"

# AENDERUNG [30.08.2026]: SSOT — Warennummer kommt aus trade_models
# (wie in trade_cecafe), statt hier ein eigenes Duplikat zu fuehren.
REQUEST_TIMEOUT = 30.0
# Pause zwischen Calls (API-Schonung, Rate-Limits)
CALL_DELAY_SECONDS = 1.2
# Hoechstzahl Records je Preview-Antwort; eine volle Antwort ist vermutlich
# abgeschnitten (BH-12).
PREVIEW_LIMIT = 500

# AENDERUNG [19.09.2026]: BH-12 des Fix-Plans vom 19.09.2026 — nur das
# Aggregat anfordern und annehmen.
# Root Cause: Ohne diese Filter liefert die API je Reporter/Partner/Jahr
# mehrere Aufschluesselungszeilen (Transportart, Zollverfahren, zweiter
# Partner). _parse_records nahm alle, der Upsert behielt die letzte. Beleg:
# Brazil -> Germany 2021 = 20 kg, 2022 = 404 Mio. kg, 2024 = 1,58 Mio. kg.
_AGGREGAT = {"motCode": 0, "customsCode": "C00", "partner2Code": 0}


def _parse_records(raw_records: list[dict]) -> list[CountryFlowRecord]:
    """Wandelt Comtrade-API-Records in CountryFlowRecords um.

    Partner 'World' (Aggregat) wird ausgefiltert — Aggregation macht
    das Backend selbst aus den Einzelfluessen.
    """
    records: list[CountryFlowRecord] = []
    gesehen: set[tuple[str, str, str]] = set()
    for r in raw_records:
        partner = r.get("partnerDesc") or ""
        reporter = r.get("reporterDesc") or ""
        if not reporter or not partner or partner == "World":
            continue
        period = str(r.get("period") or "")
        if not period:
            continue
        # AENDERUNG [19.09.2026]: BH-12 — Aufschluesselungszeilen verwerfen.
        # Fehlt ein Feld (aeltere Antworten), gilt die Zeile als Aggregat.
        if any(r.get(feld) is not None and str(r.get(feld)) != str(wert)
               for feld, wert in _AGGREGAT.items()):
            continue
        schluessel = (reporter, partner, period)
        if schluessel in gesehen:
            logger.warning("[Comtrade] Doppelter Datensatz %s — erster bleibt", schluessel)
            continue
        gesehen.add(schluessel)
        net_wgt = r.get("netWgt")
        primary_value = r.get("primaryValue")
        records.append(
            CountryFlowRecord(
                reporter_country=normalize_country(reporter),
                partner_country=normalize_country(partner),
                flow="export",
                hs_code=HS_CODE_ROHKAFFEE,
                period=period,
                period_type="year",
                # AENDERUNG [30.08.2026]: is-not-None statt Truthiness — ein
                # gemeldetes netWgt/primaryValue von 0 ist ein echter Wert
                # (Null-Export), kein fehlender. Truthiness machte daraus
                # None und damit "keine Angabe".
                volume_kg=float(net_wgt) if net_wgt is not None else None,
                value_usd=float(primary_value) if primary_value is not None else None,
            )
        )
    return records


def _fetch_one(
    client: httpx.Client,
    url: str,
    reporter_code: int,
    periods: str,
    headers: dict,
) -> list[dict]:
    """Ein API-Call fuer einen Reporter und eine Perioden-Liste."""
    params = {
        "reporterCode": reporter_code,
        "period": periods,
        "cmdCode": HS_CODE_ROHKAFFEE,
        "flowCode": "X",
        "includeDesc": "true",
        **_AGGREGAT,
    }
    resp = client.get(url, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("error"):
        raise RuntimeError(f"Comtrade-API-Fehler: {payload['error']}")
    return payload.get("data") or []


def fetch_flows(
    years: list[int],
    exporter_rows: list[dict] | None = None,
    progress_cb=None,
    cancel_check=None,
) -> ConnectorResult:
    """Holt HS-0901-Exportfluesse aller Produktionslaender fuer die Jahre.

    Args:
        years: abzufragende Jahre (z.B. [2021..2025])
        exporter_rows: ungenutzt (Comtrade kennt keine Firmen) — Teil des
                       gemeinsamen Konnektor-Vertrags
        progress_cb: optional, wird mit dict pro Reporter aufgerufen
        cancel_check: optional, Callable -> True bricht ab

    Returns:
        ConnectorResult mit country_flows.
    """
    result = ConnectorResult()
    api_key = os.getenv("COMTRADE_API_KEY", "").strip()

    if api_key:
        url = COMTRADE_DATA_URL
        headers = {"Ocp-Apim-Subscription-Key": api_key}
        # Mit Key: alle Jahre in einem Call pro Reporter (Limit 100k Records)
        period_batches = [",".join(str(y) for y in years)]
    else:
        # Ausdruecklich gekennzeichneter Preview-Modus (kein stiller Fallback):
        # oeffentlicher Endpoint, max ~500 Records/Call -> ein Call pro Jahr.
        url = COMTRADE_PREVIEW_URL
        headers = {}
        period_batches = [str(y) for y in years]
        msg = (
            "COMTRADE_API_KEY nicht gesetzt — nutze oeffentlichen "
            "Preview-Endpoint (limitiert). Fuer vollstaendige Daten Key "
            "unter comtradedeveloper.un.org registrieren."
        )
        logger.warning(f"[Comtrade] {msg}")
        result.errors.append(msg)

    with httpx.Client(follow_redirects=True) as client:
        for idx, (country, m49) in enumerate(sorted(COUNTRY_M49.items())):
            if cancel_check and cancel_check():
                result.errors.append("Abgebrochen durch Benutzer")
                break
            for periods in period_batches:
                try:
                    raw = _fetch_one(client, url, m49, periods, headers)
                    # AENDERUNG [19.09.2026]: BH-12 — eine volle Preview-
                    # Antwort ist vermutlich abgeschnitten; melden statt
                    # stillschweigend unvollstaendige Summen zu speichern.
                    if url == COMTRADE_PREVIEW_URL and len(raw) >= PREVIEW_LIMIT:
                        result.errors.append(
                            f"Comtrade {country} ({periods}): {len(raw)} Records — "
                            "Preview-Antwort vermutlich abgeschnitten")
                    parsed = _parse_records(raw)
                    result.country_flows.extend(parsed)
                except Exception as exc:
                    msg = f"Comtrade {country} ({periods}): {exc}"
                    logger.error(f"[Comtrade] {msg}")
                    log_error("trade_comtrade", "exception", msg)
                    result.errors.append(msg)
                time.sleep(CALL_DELAY_SECONDS)
            if progress_cb:
                progress_cb(
                    {
                        "source": "comtrade",
                        "step": f"{idx + 1}/{len(COUNTRY_M49)} Laender",
                        "records_fetched": len(result.country_flows),
                    }
                )

    result.source_urls.append(url)
    return result
