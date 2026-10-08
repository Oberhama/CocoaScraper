"""
Author: rahn
Datum: 09.03.2026
Version: 1.0
Beschreibung: LLM-basierter Scraper fuer Importer-Spot-Listen und Angebotslisten.
              ImporterLot-Modell, Extraction-Prompt, Link-Bewertung, Crawl, Persistenz.
"""

# Neue Datei — Importer-Pipeline analog zu Roaster-Pipeline
import asyncio
import logging

from crawl4ai import AsyncWebCrawler, CrawlerRunConfig, CacheMode
from database import get_db
from verarbeitungsergebnis import Verarbeitungsergebnis
from helpers import log_error, _to_float, _url_path_is_pdf, DOMAIN_BLOCKLIST
from product_filter import ist_kein_kaffee_artikel
from link_utils import normalize_crawled_url, www_variante
from llm_config import (
    baue_browser_config,
    _get_fallback_models,
    _build_extraction_strategy,
    _build_crawl_config,
)
from llm_crawl import _crawl_single_page
# AENDERUNG 10.06.2026: Modelle/Prompt/Link-Bewertung aus llm_importer_models
from llm_importer_models import (
    ImporterLot,
    ImporterLotList,
    IMPORTER_EXTRACTION_INSTRUCTION,
    _is_relevant_importer_link,
    _score_importer_link,
    domain_to_importer_name,
    _importer_lot_to_dict,
    _vision_lot_zu_importer_dict,
)

logger = logging.getLogger(__name__)


# AENDERUNG 10.06.2026: Modelle, Prompt und Link-Bewertung nach
# llm_importer_models.py ausgelagert (500-Zeilen-Regel).
MAX_HTML_PAGES = 8
MAX_PDFS = 5
# AENDERUNG [19.09.2026]: BH-45 — DOMAIN_CRAWL_TIMEOUT = 900 entfernt: nie
# gelesen, importer_lauf nutzt die 1800 s aus scraper_links.
LINK_DISCOVERY_TIMEOUT = 60

def dedup_importer_lots(lots: list[dict]) -> list[dict]:
    """Dedupliziert Importer-Lots innerhalb eines Domain-Crawls."""
    # Lots mit komplett leeren Keys nicht kollabieren
    seen = set()
    unique = []
    for lot in lots:
        key = (
            lot.get("origin", ""),
            lot.get("ico_number", ""),
            lot.get("coffee_name", ""),
            lot.get("lot_number", ""),
        )
        if not any(key):
            unique.append(lot)
        elif key not in seen:
            seen.add(key)
            unique.append(lot)
    return unique


def save_importer_lots(lots: list[dict], importer_name: str,
                       domain_id: int | None = None) -> dict:
    """Speichert extrahierte Lots in importer_lot_raw mit Duplikat-Pruefung.

    Returns:
        {"gespeichert": int, "verworfen": {Grund: Anzahl}}

    AENDERUNG [25.08.2026]: Welle 6.3 — Rueckmeldung statt stillem Verwerfen.
    Root Cause: Die Funktion verwarf Lots an drei Stellen per `continue`
    (Qualitaetsfilter, Duplikat, Ausnahme) und meldete nichts zurueck. Der
    Aufrufer zaehlte anschliessend `total_lots += len(lots)` — also die
    EXTRAHIERTEN, nicht die gespeicherten Lots.
    Gemessen im Importer-Crawl am 25.08.2026: der Job meldete "2 Lots",
    importer_lot_raw enthielt 0 Zeilen, und im Fehler-Log stand nichts. Genau
    dieselbe Luecke, die F-26 fuer die Roaster-Extraktion geschlossen hat —
    auf dem Crawl-Pfad war sie geblieben.
    """
    # AENDERUNG [25.08.2026]: Welle 6.3 — Vorabpruefung an die
    # UNIQUE-Constraint angeglichen.
    # Root Cause: Die Pruefung verglich VIER Spalten (source_url,
    # importer_name, coffee_name, lot_number), die Tabelle traegt aber
    # UNIQUE(importer_name, lot_number) — nur ZWEI (db_schema.py:92). Ein Lot
    # mit derselben Lot-Nummer beim selben Importeur, aber abweichendem
    # coffee_name oder anderer Quell-URL kam damit durch die Pruefung und
    # scheiterte anschliessend an der Constraint. Die IntegrityError landete im
    # except-Zweig, das Lot war weg.
    # Gemessen im Importer-Crawl am 25.08.2026: drei Lots von
    # festcoffeemission.com so verloren.
    #
    # Zwei Pruefungen, weil die Constraint bei fehlender Lot-Nummer NICHT
    # greift: SQLite behandelt NULL in einem UNIQUE-Index stets als
    # verschieden (derselbe Grund wie bei F-27). Dort ist die breitere
    # Pruefung der einzige Schutz und bleibt.
    _DUP_LOTNR_SQL = """SELECT 1 FROM importer_lot_raw
       WHERE importer_name=? AND lot_number=? LIMIT 1"""
    _DUP_SQL = """SELECT 1 FROM importer_lot_raw
       WHERE COALESCE(source_url,'')=COALESCE(?,'') AND importer_name=?
       AND COALESCE(coffee_name,'')=COALESCE(?,'')
       AND COALESCE(lot_number,'')=COALESCE(?,'') LIMIT 1"""
    # region + cooperative als separate Spalten
    _INS_SQL = """INSERT INTO importer_lot_raw
       (importer_name,coffee_name,lot_number,origin,
        region_cooperative,region,cooperative,
        warehouse_location,stock_available,volume_kg,volume_sacks,
        ico_number,source_url,source_type,parsed,project_name,certification_id,
        organic_status,altitude_masl)
       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?)"""
    # AENDERUNG [26.08.2026]: gemeinsame Ergebnisform (verarbeitungsergebnis.py).
    # Dieselbe Fehlerklasse ist an drei Stellen aufgetreten; die Form erzwingt
    # jetzt, dass nur gezaehlt wird, was tatsaechlich geschrieben wurde, und
    # dass jedes Verwerfen einen Grund traegt.
    ergebnis = Verarbeitungsergebnis()

    def _verwerfen(grund: str) -> None:
        ergebnis.verwirf(grund)

    with get_db() as conn:
        for lot in lots:
            if not (
                lot.get("coffee_name")
                or lot.get("ico_number")
                or lot.get("volume_kg")
                or lot.get("volume_sacks")
                or lot.get("lot_number")
            ):
                # Nur Herkunft ohne jede weitere Angabe — nicht auswertbar.
                _verwerfen("ohne_kennzeichnendes_feld")
                continue
            # AENDERUNG [26.08.2026]: Ladenartikel aussortieren — gleiche
            # Korrektur wie auf der Roaster-Seite.
            if ist_kein_kaffee_artikel(lot.get("coffee_name")):
                _verwerfen("kein_kaffee_artikel")
                continue
            region = lot.get("region") or lot.get("region_cooperative", "")
            if region and len(region) > 60:
                lot["region_cooperative"] = None
                lot["region"] = None
            try:
                iname = lot.get("importer_name", importer_name)
                lotnr = lot.get("lot_number")
                if lotnr and conn.execute(
                    _DUP_LOTNR_SQL, (iname, lotnr)
                ).fetchone():
                    # Traegt exakt das, was die UNIQUE-Constraint verbietet.
                    _verwerfen("duplikat")
                    continue
                if conn.execute(
                    _DUP_SQL,
                    (
                        lot.get("source_url"),
                        iname,
                        lot.get("coffee_name"),
                        lotnr,
                    ),
                ).fetchone():
                    _verwerfen("duplikat")
                    continue
                cur = conn.execute(
                    _INS_SQL,
                    (
                        iname,
                        lot.get("coffee_name"),
                        lot.get("lot_number"),
                        lot.get("origin"),
                        lot.get("region_cooperative"),
                        lot.get("region"),
                        lot.get("cooperative"),
                        lot.get("warehouse_location"),
                        lot.get("stock_available"),
                        _to_float(lot.get("volume_kg")),
                        _to_float(lot.get("volume_sacks")),
                        lot.get("ico_number"),
                        lot.get("source_url"),
                        lot.get("source_type", "html"),
                        lot.get("project_name"),
                        lot.get("certification_id"),
                        lot.get("organic_status"),
                        _to_float(lot.get("altitude_masl")),
                    ),
                )
                # AENDERUNG [19.09.2026]: BH-14 — Domain merken, damit ein
                # spaeteres false_positive-Urteil auch diese Lots erreicht.
                if domain_id is not None:
                    conn.execute("UPDATE importer_lot_raw SET domain_id = ? WHERE id = ?",
                                 (domain_id, cur.lastrowid))
                ergebnis.zaehle()
            except Exception as e:
                _verwerfen("db_fehler")
                log_error(
                    "importer_scraper",
                    "db_error",
                    f"Save importer lot failed: {e}",
                    lot.get("source_url"),
                    conn=conn,
                )

    if ergebnis.verworfen:
        logger.info(
            "[Importer] %s: %d gespeichert, verworfen: %s",
            importer_name, ergebnis.erledigt, ergebnis.verworfen,
        )
    return ergebnis.als_dict()


async def crawl_domain_importer(
    domain_url: str, cancel_check=None, partial_lots_out: list = None,
    seitenergebnis: Verarbeitungsergebnis | None = None,
) -> list[dict]:
    """Crawlt eine einzelne Importer-Domain mit LLM-Extraktion.

    Args:
        seitenergebnis: Optionales Sammelobjekt; haelt fest, wie viele Seiten
            ausgewertet werden KONNTEN. Ohne diese Angabe ist eine Domain,
            auf der jede Extraktion fehlschlug, von einer ohne Fundstellen
            nicht zu unterscheiden — siehe scraper_lauf.
    """
    domain_clean = domain_url.strip().lower().replace("www.", "")
    if domain_clean in DOMAIN_BLOCKLIST:
        logger.info(f"[Importer] Blocklisted: {domain_clean}")
        return []

    start_url = domain_url if domain_url.startswith("http") else f"https://{domain_url}"
    importer_name = domain_to_importer_name(domain_clean)
    _schema = ImporterLotList.model_json_schema()
    extraction_strategy = _build_extraction_strategy(
        schema=_schema, instruction=IMPORTER_EXTRACTION_INSTRUCTION
    )
    config = _build_crawl_config(extraction_strategy)
    # AENDERUNG [19.09.2026]: BH-35 — Einstellung fallback_models beachten
    fallback_models = _get_fallback_models()

    # Shared kwargs fuer alle _crawl_single_page-Aufrufe
    _crawl_kw = dict(
        lot_cls=ImporterLot,
        list_cls=ImporterLotList,
        lot_converter=_importer_lot_to_dict,
        extraction_schema=_schema,
        extraction_instruction=IMPORTER_EXTRACTION_INSTRUCTION,
        # AENDERUNG [19.09.2026]: BH-07 — Vision-Lots ins Importer-Format
        vision_lot_mapper=_vision_lot_zu_importer_dict,
    )

    all_lots = []
    crawled_urls = set()

    def _collect(new_lots):
        all_lots.extend(new_lots)
        if partial_lots_out is not None:
            partial_lots_out.extend(new_lots)

    current_model = None
    # AENDERUNG [19.09.2026]: BH-01 — zentrale Browser-Konfiguration
    async with AsyncWebCrawler(config=baue_browser_config()) as crawler:
        # Step 1: Homepage
        logger.info(f"[Importer] Homepage: {start_url}")
        # AENDERUNG [19.09.2026]: BH-11 — wie im Roaster-Crawl: der Rueckfall
        # haengt an der Erreichbarkeit der Startseite, nicht an "keine Lots",
        # gilt nur fuer Hosts ohne Subdomain und wechselt nur bei Erfolg.
        startseite = Verarbeitungsergebnis()
        homepage_lots, working, _, _ = await _crawl_single_page(
            crawler,
            start_url,
            config,
            importer_name,
            fallback_models,
            link_score=20,
            **_crawl_kw,
            seitenergebnis=startseite, modell=current_model,
        )
        if seitenergebnis is not None:
            seitenergebnis.uebernimm(startseite)

        www_url = www_variante(start_url) if startseite.erledigt == 0 else None
        if www_url:
            logger.info(f"[Importer] www-Fallback: {www_url}")
            www_ergebnis = Verarbeitungsergebnis()
            homepage_lots, working, _, _ = await _crawl_single_page(
                crawler,
                www_url,
                config,
                importer_name,
                fallback_models,
                link_score=20,
                **_crawl_kw,
                seitenergebnis=www_ergebnis, modell=current_model,
            )
            if seitenergebnis is not None:
                seitenergebnis.uebernimm(www_ergebnis)
            if www_ergebnis.erledigt > 0:
                start_url = www_url

        _collect(homepage_lots)
        crawled_urls.add(normalize_crawled_url(start_url))

        if working:
            current_model = working
            extraction_strategy = _build_extraction_strategy(
                model=current_model,
                schema=_schema,
                instruction=IMPORTER_EXTRACTION_INSTRUCTION,
            )
            config = _build_crawl_config(extraction_strategy)

        # Step 2: Subpage-Discovery
        try:
            link_config = CrawlerRunConfig(
                cache_mode=CacheMode.BYPASS, verbose=False, page_timeout=45000
            )
            try:
                link_result = await asyncio.wait_for(
                    crawler.arun(url=start_url, config=link_config),
                    timeout=LINK_DISCOVERY_TIMEOUT,
                )
            except asyncio.TimeoutError:
                logger.warning(f"[Importer] Link-Discovery-Timeout: {start_url}")
                link_result = None

            if link_result and link_result.success and link_result.links:
                internal_links = link_result.links.get("internal", [])
                scored_links = []
                for link in internal_links:
                    href = link.get("href", "")
                    if not href or normalize_crawled_url(href) in crawled_urls:
                        continue
                    if not _is_relevant_importer_link(href, domain_clean):
                        continue
                    scored_links.append(
                        (
                            _score_importer_link(
                                href, link.get("text", ""), link.get("context", "")
                            ),
                            href,
                        )
                    )
                scored_links.sort(key=lambda x: x[0], reverse=True)
                logger.info(
                    f"[Importer] {len(internal_links)} Links, {len(scored_links)} relevant"
                )

                html_crawled, pdfs_processed = 1, 0
                for score, href in scored_links:
                    if html_crawled >= MAX_HTML_PAGES and pdfs_processed >= MAX_PDFS:
                        break
                    if cancel_check and cancel_check():
                        break
                    is_pdf = _url_path_is_pdf(href)
                    if (is_pdf and pdfs_processed >= MAX_PDFS) or (
                        not is_pdf and html_crawled >= MAX_HTML_PAGES
                    ):
                        continue
                    if normalize_crawled_url(href) in crawled_urls:
                        continue
                    crawled_urls.add(normalize_crawled_url(href))
                    if is_pdf:
                        pdfs_processed += 1
                    else:
                        html_crawled += 1

                    logger.info(f"[Importer] Subpage (score={score}): ...{href[-50:]}")
                    page_lots, working, _, _ = await _crawl_single_page(
                        crawler,
                        href,
                        config,
                        importer_name,
                        fallback_models,
                        link_score=score,
                        **_crawl_kw,
                        seitenergebnis=seitenergebnis, modell=current_model,
                    )
                    _collect(page_lots)

                    if working and working != current_model:
                        current_model = working
                        extraction_strategy = _build_extraction_strategy(
                            model=current_model,
                            schema=_schema,
                            instruction=IMPORTER_EXTRACTION_INSTRUCTION,
                        )
                        config = _build_crawl_config(extraction_strategy)
        except Exception as e:
            logger.warning(f"[Importer] Link discovery failed: {e}")

    unique_lots = dedup_importer_lots(all_lots)
    logger.info(
        f"[Importer] {domain_clean}: {len(all_lots)} raw → {len(unique_lots)} dedup"
    )
    return unique_lots
