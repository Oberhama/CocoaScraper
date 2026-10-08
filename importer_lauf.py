"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Der Importer-Lauf ueber ALLE Domains — Vorabpruefung, Schleife,
              wirkungsbasierte Zaehlung und Bilanz. Eine einzelne Domain
              crawlt llm_importer.crawl_domain_importer.
"""
# AENDERUNG [26.08.2026]: Aus llm_importer.py ausgelagert (500-Zeilen-Regel).
# Gleiche Fuge wie bei scraper_lauf: hier steht, was fuer den LAUF gilt, in
# llm_importer, was fuer EINE Domain gilt.

import asyncio
import json
import logging

from database import get_db
from helpers import log_audit, log_error
from llm_config import _get_active_model
from llm_importer import (
    crawl_domain_importer,
    dedup_importer_lots,
    domain_to_importer_name,
    save_importer_lots,
)
from provider_routing import pruefe_modell
from scraper_links import DOMAIN_CRAWL_TIMEOUT
from verarbeitungsergebnis import Verarbeitungsergebnis

logger = logging.getLogger(__name__)


async def crawl_all_importers_llm(progress_callback=None, cancel_check=None) -> dict:
    """Crawlt alle nicht-gecrawlten Importer-Domains mit LLM-Extraktion."""
    # AENDERUNG [26.08.2026]: Route beim Start pruefen, nicht nur den Schluessel.
    # Root Cause aus dem Lauf vom 26.08.2026: die eingestellte Panel-Route
    # wurde waehrend des Laufs entfernt. Ab da antwortete das Panel auf JEDE
    # Extraktion mit 403; der Crawl lief weiter und meldete null Fehler.
    hinweis = pruefe_modell(_get_active_model())
    if hinweis:
        return {"error": hinweis, "domains_crawled": 0, "total_lots": 0}

    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, domain_url FROM importer_domains "
            "WHERE crawled=0 AND (review_status IS NULL OR review_status='approved')"
        ).fetchall()
    if not rows:
        return {
            "message": "Keine ungecrawlten Importer-Domains.",
            "domains_crawled": 0,
            "total_lots": 0,
        }

    domains = [(r["id"], r["domain_url"]) for r in rows]
    total_lots, domains_crawled, domains_failed = 0, 0, 0
    seiten_gesamt: dict[str, int] = {}
    # AENDERUNG [25.08.2026]: Welle 6.3 — verworfene Lots ausweisen,
    # damit "0 Lots" nicht mit "nichts gefunden" verwechselt wird.
    verworfen_gesamt: dict[str, int] = {}
    errors = []
    log_audit("importer_crawl_start", f"Starte Importer-Crawl: {len(domains)} Domains")
    if progress_callback:
        progress_callback(0, len(domains), 0, 0, "")

    for domain_id, domain_url in domains:
        if cancel_check and cancel_check():
            logger.info("[Importer] Crawl abgebrochen")
            log_audit(
                "importer_crawl_cancelled",
                f"Abbruch nach {domains_crawled} Domains, {total_lots} Lots",
            )
            break
        # AENDERUNG [19.09.2026]: BH-08 — vor dem try, damit der
        # Ausnahmepfad die Teil-Lots sicher vorfindet.
        partial_lots: list[dict] = []
        try:
            logger.info(
                f"[Importer] Domain {domains_crawled + 1}/{len(domains)}: {domain_url}"
            )
            if progress_callback:
                progress_callback(
                    domains_crawled,
                    len(domains),
                    total_lots,
                    domains_failed,
                    domain_url,
                )

            timed_out = False
            # AENDERUNG [26.08.2026]: Wirkung statt Erreichbarkeit zaehlen —
            # dieselbe Luecke wie im Roaster-Lauf (siehe scraper_lauf).
            # domains_failed zaehlte nur den Timeout; eine Domain, auf der
            # JEDE Extraktion scheiterte, galt als Erfolg und wurde als
            # gecrawlt markiert.
            seiten = Verarbeitungsergebnis()
            try:
                lots = await asyncio.wait_for(
                    crawl_domain_importer(
                        domain_url,
                        cancel_check=cancel_check,
                        partial_lots_out=partial_lots,
                        seitenergebnis=seiten,
                    ),
                    timeout=DOMAIN_CRAWL_TIMEOUT,
                )
            except asyncio.TimeoutError:
                lots = dedup_importer_lots(partial_lots)
                timed_out = True
                logger.warning(
                    f"[Importer] Timeout: {domain_url} — {len(lots)} Lots gerettet"
                )
                log_error(
                    "importer_scraper",
                    "domain_timeout",
                    f"Timeout, {len(lots)} Lots gerettet",
                    domain_url,
                )
                errors.append(
                    {
                        "domain": domain_url,
                        "error": f"Timeout, {len(lots)} Lots gerettet",
                    }
                )

            if lots:
                # domain_to_importer_name strippt bereits www./Subdomain-Rauschen
                # AENDERUNG [25.08.2026]: Welle 6.3 — die GESPEICHERTEN Lots
                # zaehlen, nicht die extrahierten. Vorher meldete der Job
                # "2 Lots", waehrend importer_lot_raw leer blieb.
                ergebnis = save_importer_lots(lots, domain_to_importer_name(domain_url),
                                              domain_id=domain_id)
                total_lots += ergebnis["gespeichert"]
                for grund, anzahl in ergebnis["verworfen"].items():
                    verworfen_gesamt[grund] = verworfen_gesamt.get(grund, 0) + anzahl
            keine_seite_auswertbar = seiten.erledigt == 0 and seiten.betrachtet > 0
            if keine_seite_auswertbar:
                gruende = ", ".join(f"{g}={n}" for g, n in sorted(seiten.verworfen.items()))
                logger.error("[Importer] %s: keine einzige Seite auswertbar (%s)",
                             domain_url, gruende)
                log_error("importer_scraper", "domain_ohne_auswertbare_seite",
                          gruende, domain_url)
                errors.append({"domain": domain_url,
                               "error": f"keine Seite auswertbar ({gruende})"})
                domains_failed += 1
            else:
                with get_db() as conn:
                    conn.execute(
                        "UPDATE importer_domains SET crawled=1 WHERE id=?", (domain_id,)
                    )
                domains_failed += 1 if timed_out else 0
                domains_crawled += 0 if timed_out else 1
            for grund, anzahl in seiten.verworfen.items():
                seiten_gesamt[grund] = seiten_gesamt.get(grund, 0) + anzahl

        except Exception as e:
            logger.error(
                f"[Importer] Crawl fehlgeschlagen {domain_url}: {e}", exc_info=True
            )
            log_error("importer_scraper", "domain_error", str(e), domain_url)
            domains_failed += 1
            errors.append({"domain": domain_url, "error": str(e)})
            # AENDERUNG [19.09.2026]: BH-08 — Teil-Lots auch bei einer
            # Ausnahme retten (wie im Roaster-Lauf). Die Domain bleibt
            # crawled = 0 und wird erneut versucht.
            if partial_lots:
                gerettet = save_importer_lots(dedup_importer_lots(partial_lots),
                                              domain_to_importer_name(domain_url),
                                              domain_id=domain_id)
                total_lots += gerettet["gespeichert"]
                for grund, anzahl in gerettet["verworfen"].items():
                    verworfen_gesamt[grund] = verworfen_gesamt.get(grund, 0) + anzahl
                logger.warning("[Importer] %s: %d Lots trotz Fehler gerettet",
                               domain_url, gerettet["gespeichert"])
        if progress_callback:
            progress_callback(
                domains_crawled, len(domains), total_lots, domains_failed, ""
            )

    summary = {
        "domains_total": len(domains),
        "domains_crawled": domains_crawled,
        "domains_failed": domains_failed,
        "total_lots": total_lots,
    }
    if verworfen_gesamt:
        summary["skipped_lots"] = verworfen_gesamt
    # Getrennt von skipped_lots: warum Seiten gar nicht auswertbar waren,
    # nicht warum gefundene Lots verworfen wurden.
    if seiten_gesamt:
        summary["skipped_pages"] = seiten_gesamt
    if errors:
        summary["errors"] = errors[:10]
    log_audit("importer_crawl_complete", json.dumps(summary))
    return summary
