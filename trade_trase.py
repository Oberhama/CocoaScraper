"""
Author: rahn
Datum: 10.06.2026
Version: 1.2
Beschreibung: Trase.earth-Konnektor fuer das Trade-Data-Enrichment. Trase
              publiziert Supply-Chain-Datasets (Shipment-Level: Exporteur,
              Municipality, Zielland, Volumen in Tonnen, FOB-USD) fuer
              Kaffee aus Brasilien, Kolumbien, Peru und Indonesien.
              Die Asset-URLs sind datumsversioniert — der Konnektor scrapt
              daher die stabile Dataset-Seite nach der aktuellen ZIP-URL.
              Hinweis: Trase-Daten hinken mehrere Jahre hinterher (Brasilien
              bis ~2020) — es werden ALLE verfuegbaren Jahre geladen
              (historischer Kontext), nicht nur die angefragten.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 2

import csv
import io
import logging
import os
import re
import tempfile
import zipfile

import httpx

from helpers import log_error
# AENDERUNG [25.08.2026]: F-05 des Fix-Plans — Groessenobergrenzen
from net_utils import MAX_ARCHIVE_BYTES, ResponseTooLargeError
from trade_models import (
    DERIVED_SPECIES_BY_ORIGIN,
    DERIVED_SPECIES_NOTE,
    DESTINATION_UNKNOWN,
    ConnectorResult,
    TradeFlowRecord,
    normalisiere_ziel,
)

logger = logging.getLogger(__name__)

# Stabile Dataset-Seiten (Slug -> Ursprungsland); die ZIP-URL wird daraus
# zur Laufzeit extrahiert (verifiziert 10.06.2026).
TRASE_DATASETS = {
    "supply-chains-brazil-coffee": "Brazil",
    "supply-chains-colombia-coffee": "Colombia",
    "supply-chains-peru-coffee": "Peru",
    "supply-chains-indonesia-coffee": "Indonesia",
}

TRASE_DATASET_PAGE = "https://trase.earth/open-data/datasets/{slug}"
_ZIP_URL_RE = re.compile(r"https://resources\.trase\.earth/[^\"']+\.zip")

REQUEST_TIMEOUT = 60.0
DOWNLOAD_TIMEOUT = 300.0

# AENDERUNG [25.08.2026]: F-05 des Fix-Plans — Obergrenze fuer das entpackte
# CSV. Schutz gegen Zip-Bomben; die realen Trase-Datensaetze liegen deutlich
# darunter, sind aber selbst schon dreistellig megabyte-gross.
MAX_ENTPACKT_BYTES = 2 * 1024 * 1024 * 1024


def _lade_zip_in_tempdatei(client: httpx.Client, zip_url: str) -> str:
    """Streamt ein ZIP in eine temporaere Datei und liefert deren Pfad.

    Muster wie llm_vision._write_temp_pdf (delete=False fuer Windows).
    Der Aufrufer ist fuer das Loeschen zustaendig.
    """
    tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
    geladen = 0
    try:
        with client.stream("GET", zip_url, timeout=DOWNLOAD_TIMEOUT) as resp:
            resp.raise_for_status()
            for chunk in resp.iter_bytes():
                geladen += len(chunk)
                if geladen > MAX_ARCHIVE_BYTES:
                    raise ResponseTooLargeError(
                        f"ZIP ueberschreitet {MAX_ARCHIVE_BYTES} Bytes: {zip_url}"
                    )
                tmp.write(chunk)
        tmp.close()
        return tmp.name
    except Exception:
        tmp.close()
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
        raise

# Spalten-Aliasse: Datasets unterscheiden sich je Land (Brasilien hat
# state+municipality, andere ggf. department o.ae.)
_EXPORTER_COLS = ("exporter_group", "exporter")
_REGION_COLS = ("municipality", "department", "region")
_STATE_COLS = ("state", "department")
_DEST_COLS = ("country_of_destination", "country_of_first_import")
_YEAR_COLS = ("year",)
_VOLUME_COLS = ("volume",)  # Tonnen
_FOB_COLS = ("fob",)  # USD

# AENDERUNG 10.06.2026: Platzhalter-Tokens aus den Quelldaten gelten als
# "nicht angegeben" und werden zu '' normalisiert (statt z.B. 'Unknown' als
# echten Region-Wert zu speichern — sonst inkonsistente Anzeige).
_PLACEHOLDER_TOKENS = frozenset(
    {"UNKNOWN", "NA", "N/A", "OTHER", "NONE", "NULL", "-", "--"}
)


# AENDERUNG [25.08.2026]: F-35 des Fix-Plans — selektives Title-Casing.
# Root Cause: str.title() schreibt jeden Buchstaben nach einem Nicht-Buchstaben
# gross. Aus 'USA' wurde 'Usa', aus 'UAE' -> 'Uae'. normalize_country fing nur
# die Faelle ab, die in COUNTRY_MAP stehen ('usa' ist drin, 'uae' nicht) — alle
# uebrigen landeten verstuemmelt in exporter_trade_flow.destination_country.
# Da destination_country Teil des UNIQUE-Schluessels ist, konnten 'Usa' und
# 'USA' als getrennte Ziele nebeneinander existieren.
def _schoen_schreiben(wert: str) -> str:
    """Title-Case nur dort, wo es die Schreibweise verbessert.

    Akronyme (bis drei Zeichen, komplett gross) und bereits gemischt
    geschriebene Werte bleiben unveraendert.
    """
    w = (wert or "").strip()
    if not w:
        return ""
    if len(w) <= 3 and w.isupper():
        return w
    if not (w.isupper() or w.islower()):
        return w  # bereits gepflegte Schreibweise
    return w.title()


def _pick(row: dict, candidates: tuple) -> str:
    """Erste vorhandene, nicht-leere Spalte aus den Kandidaten."""
    for col in candidates:
        value = row.get(col)
        if value and value.strip():
            return value.strip()
    return ""


def _clean_token(value: str) -> str:
    """Platzhalter ('UNKNOWN', 'NA', '-', ...) zu '' normalisieren."""
    if not value or value.strip().upper() in _PLACEHOLDER_TOKENS:
        return ""
    return value.strip()


def _to_float_or_none(value: str) -> float | None:
    try:
        return float(value) if value and value.strip() else None
    except ValueError:
        return None


def _resolve_zip_url(client: httpx.Client, slug: str) -> str | None:
    """Extrahiert die aktuelle ZIP-URL von der Dataset-Seite."""
    page_url = TRASE_DATASET_PAGE.format(slug=slug)
    resp = client.get(page_url, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    m = _ZIP_URL_RE.search(resp.text)
    return m.group(0) if m else None


def _aggregate_rows(
    reader: csv.DictReader, origin_country: str, source_url: str
) -> list[TradeFlowRecord]:
    """Aggregiert Shipment-Zeilen auf den UPSERT-Schluessel.

    Key: (exporter_name_source, origin_region, destination, year) — mehrere
    Shipments pro Key werden summiert (sonst wuerde der UPSERT nur die
    letzte Zeile behalten). origin_region = 'STATE / MUNICIPALITY'.
    """
    buckets: dict[tuple, dict] = {}
    for row in reader:
        exporter = _pick(row, _EXPORTER_COLS)
        if not exporter or exporter.upper() in _PLACEHOLDER_TOKENS:
            continue
        year = _pick(row, _YEAR_COLS)
        if not year:
            continue
        # AENDERUNG [19.09.2026]: BH-38 — Trase ist nach Ziel aufgeschluesselt;
        # ein fehlendes Ziel ist "unbekannt", nicht "Gesamtexport".
        destination = normalisiere_ziel(
            _schoen_schreiben(_pick(row, _DEST_COLS)), DESTINATION_UNKNOWN)
        # AENDERUNG 10.06.2026: Platzhalter ('UNKNOWN', ...) zu '' normalisieren
        state = _clean_token(_pick(row, _STATE_COLS))
        municipality = _clean_token(_pick(row, _REGION_COLS))
        if state and municipality and state != municipality:
            region = f"{_schoen_schreiben(state)} / {_schoen_schreiben(municipality)}"
        else:
            region = _schoen_schreiben(municipality or state)
        volume_t = _to_float_or_none(_pick(row, _VOLUME_COLS))
        fob = _to_float_or_none(_pick(row, _FOB_COLS))

        key = (exporter, region, destination, year)
        bucket = buckets.setdefault(
            key, {"volume_kg": 0.0, "value_usd": 0.0, "has_volume": False, "has_fob": False}
        )
        if volume_t is not None:
            bucket["volume_kg"] += volume_t * 1000.0
            bucket["has_volume"] = True
        if fob is not None:
            bucket["value_usd"] += fob
            bucket["has_fob"] = True

    # AENDERUNG 10.06.2026: Kaffee-Art — Trase selbst liefert keine Artspalte;
    # nur bei eindeutigem Ursprung wird abgeleitet (Kolumbien -> Arabica)
    # und die Ableitung im source_detail gekennzeichnet.
    species = DERIVED_SPECIES_BY_ORIGIN.get(origin_country, "")
    detail = "Trase Supply Chains (aggregiert aus Shipments)"
    if species:
        detail += "; " + DERIVED_SPECIES_NOTE.format(
            origin=origin_country, species=species
        )

    records = []
    for (exporter, region, destination, year), b in buckets.items():
        records.append(
            TradeFlowRecord(
                exporter_name_source=exporter,
                source="trase",
                origin_country=origin_country,
                origin_region=region,
                destination_country=destination,
                period=year,
                period_type="year",
                species=species,
                volume_kg=round(b["volume_kg"], 2) if b["has_volume"] else None,
                value_usd=round(b["value_usd"], 2) if b["has_fob"] else None,
                source_url=source_url,
                source_detail=detail,
            )
        )
    return records


def fetch_flows(
    years: list[int],
    exporter_rows: list[dict] | None = None,
    progress_cb=None,
    cancel_check=None,
) -> ConnectorResult:
    """Laedt alle Trase-Kaffee-Datasets und liefert exporter-attribuierte Flows.

    Args:
        years: angefragte Jahre — wird fuer Trase NICHT gefiltert (Daten
               hinken Jahre hinterher und dienen als historischer Kontext)
        exporter_rows: ungenutzt hier — das Matching auf exporter_mapping
                       uebernimmt trade_pipeline zentral

    Returns:
        ConnectorResult mit flows (source='trase').
    """
    result = ConnectorResult()

    with httpx.Client(follow_redirects=True) as client:
        for idx, (slug, origin_country) in enumerate(TRASE_DATASETS.items()):
            if cancel_check and cancel_check():
                result.errors.append("Abgebrochen durch Benutzer")
                break
            if progress_cb:
                progress_cb(
                    {
                        "source": "trase",
                        "step": f"{idx + 1}/{len(TRASE_DATASETS)}: {slug}",
                        "records_fetched": len(result.flows),
                    }
                )
            try:
                zip_url = _resolve_zip_url(client, slug)
                if not zip_url:
                    msg = f"Keine ZIP-URL auf Dataset-Seite gefunden: {slug}"
                    logger.error(f"[Trase] {msg}")
                    log_error("trade_trase", "parse", msg, TRASE_DATASET_PAGE.format(slug=slug))
                    result.errors.append(msg)
                    continue
                # AENDERUNG [25.08.2026]: F-05 des Fix-Plans — ZIP in eine
                # temporaere Datei streamen statt komplett in den Speicher.
                # Root Cause: resp.content lud den vollstaendigen Datensatz in
                # den RAM und io.BytesIO kopierte ihn ein zweites Mal.
                # Trase-Supply-Chain-Datensaetze sind dreistellig megabyte-gross;
                # parallel laeuft ein Playwright-Browser. Der DOWNLOAD_TIMEOUT
                # von 300 s zeigt, dass mit grossen Dateien gerechnet wurde.
                zip_pfad = _lade_zip_in_tempdatei(client, zip_url)
                try:
                    with zipfile.ZipFile(zip_pfad) as zf:
                        csv_names = [n for n in zf.namelist() if n.endswith(".csv")]
                        if not csv_names:
                            msg = f"ZIP ohne CSV: {zip_url}"
                            logger.error(f"[Trase] {msg}")
                            log_error("trade_trase", "parse", msg, zip_url)
                            result.errors.append(msg)
                            continue
                        # Schutz gegen Zip-Bomben: entpackte Groesse vorab pruefen
                        info = zf.getinfo(csv_names[0])
                        if info.file_size > MAX_ENTPACKT_BYTES:
                            msg = (
                                f"CSV im ZIP zu gross ({info.file_size} Bytes, "
                                f"Grenze {MAX_ENTPACKT_BYTES}): {zip_url}"
                            )
                            logger.error(f"[Trase] {msg}")
                            log_error("trade_trase", "too_large", msg, zip_url)
                            result.errors.append(msg)
                            continue
                        with zf.open(csv_names[0]) as f:
                            reader = csv.DictReader(
                                io.TextIOWrapper(f, encoding="utf-8-sig")
                            )
                            records = _aggregate_rows(reader, origin_country, zip_url)
                finally:
                    try:
                        os.unlink(zip_pfad)
                    except OSError as exc:
                        logger.warning(f"[Trase] Temp-Datei nicht geloescht: {exc}")
                result.flows.extend(records)
                result.source_urls.append(zip_url)
                logger.info(
                    f"[Trase] {slug}: {len(records)} aggregierte Flows geladen"
                )
            except Exception as exc:
                msg = f"Trase {slug}: {exc}"
                logger.error(f"[Trase] {msg}")
                log_error("trade_trase", "exception", msg)
                result.errors.append(msg)

    return result
