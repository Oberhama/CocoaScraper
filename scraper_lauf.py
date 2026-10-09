"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Der Roaster-Lauf ueber ALLE Domains — Vorabpruefung, Schleife,
              Zaehlung und Zusammenfassung. Eine einzelne Domain crawlt
              llm_scraper.crawl_domain_llm.
"""
# AENDERUNG [26.08.2026]: Aus llm_scraper.py ausgelagert (500-Zeilen-Regel).
# Die Datei lief mit der wirkungsbasierten Zaehlung auf 513 Zeilen. Die Fuge
# ist inhaltlich sauber: hier steht, was fuer den LAUF gilt (welche Domains,
# was gilt als erledigt, was kommt in die Bilanz), in llm_scraper, was fuer
# EINE Domain gilt (Startseite, Linkauswahl, Unterseiten, PDFs).

import asyncio
import json
import logging

from database import get_db
from helpers import domain_to_roaster_name, log_audit, log_error
from llm_config import _get_active_model, _get_vision_model
from llm_scraper import crawl_domain_llm
from scraper_links import DOMAIN_CRAWL_TIMEOUT
from lot_persistence import dedup_lots, save_lots
from provider_routing import pruefe_modell
from verarbeitungsergebnis import Verarbeitungsergebnis

logger = logging.getLogger(__name__)


async def crawl_all_roasters_llm(progress_callback=None, cancel_check=None) -> dict:
    """Crawl all uncrawled roaster domains using LLM extraction.

    Args:
        progress_callback: callable(crawled, total, lots, failed, current_domain)
        cancel_check: callable() -> bool, True wenn Abbruch angefordert.
    """
    # AENDERUNG [26.08.2026]: Route beim Start pruefen, nicht nur den Schluessel.
    # Root Cause aus dem Lauf vom 26.08.2026: die eingestellte Panel-Route
    # wurde waehrend des Laufs entfernt. Ab da antwortete das Panel auf JEDE
    # Extraktion mit 403; der Crawl lief weiter und meldete null Fehler.
    hinweis = pruefe_modell(_get_active_model())
    if hinweis:
        return {"error": hinweis, "domains_crawled": 0, "total_lots": 0}

    # AENDERUNG [26.08.2026]: Das Vision-Modell wird geprueft, aber bricht den
    # Lauf NICHT ab. Ohne Bildpfad bleibt der Textpfad brauchbar — am
    # 26.08.2026 kostete der stille Ausfall aber ausgerechnet die ergiebigsten
    # Domains (Transparenzberichte liegen oft als Tabellenbild vor), und
    # sichtbar war er nur im Fehler-Log, Seite fuer Seite. Einmal vorab und
    # deutlich ist mehr wert als siebzehn gleiche Eintraege hinterher.
    vision_hinweis = pruefe_modell(_get_vision_model())
    if vision_hinweis:
        logger.warning("[Crawl] Vision-Modell nicht einsatzbereit: %s", vision_hinweis)
        log_error("llm_scraper", "vision_modell_unbrauchbar", vision_hinweis)

    # false_positive-Domains ueberspringe (Domain Reviewer)
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, domain_url FROM chocolate_producer_domains "
            "WHERE crawled = 0 AND (review_status IS NULL OR review_status = 'approved')"
        ).fetchall()

    if not rows:
        return {"message": "No uncrawled domains found.",
                "domains_crawled": 0, "total_lots": 0,
        }

    domains = [(row["id"], row["domain_url"]) for row in rows]
    total_lots = 0
    # AENDERUNG [25.08.2026]: verworfene Lots ausweisen, damit "0 Lots"
    # nicht mit "nichts gefunden" verwechselt wird.
    verworfen_gesamt: dict[str, int] = {}
    seiten_gesamt: dict[str, int] = {}
    domains_crawled = 0
    domains_failed = 0
    errors = []

    log_audit("llm_crawl_start", f"Starting LLM crawl of {len(domains)} domains")

    # Report initial domain count
    if progress_callback:
        progress_callback(0, len(domains), 0, 0, "")

    for domain_id, domain_url in domains:
        # Abbruch-Pruefung vor jeder Domain
        if cancel_check and cancel_check():
            logger.info("[LLM] === Crawl abgebrochen (Benutzer-Abbruch) ===")
            log_audit("llm_crawl_cancelled", f"Abbruch nach {domains_crawled} Domains, {total_lots} Lots")
            break

        # AENDERUNG [19.09.2026]: BH-08 — vor dem try, damit der
        # Ausnahmepfad die Teil-Lots sicher vorfindet.
        partial_lots: list[dict] = []
        try:
            logger.info(f"[LLM] === Processing domain {domains_crawled + 1}/{len(domains)}: {domain_url} ===")

            # Report current domain being processed
            if progress_callback:
                progress_callback(domains_crawled, len(domains), total_lots,
                                  domains_failed, domain_url)

            # Inkrementelle Lot-Rettung bei Timeout.
            # partial_lots wird parallel befuellt; bei Timeout sind die Lots noch da.
            timed_out = False
            # AENDERUNG [26.08.2026]: Wirkung statt Erreichbarkeit zaehlen.
            # Root Cause: domains_failed zaehlte nur Timeouts und Ausnahmen.
            # Eine Domain, auf der JEDE Seite mit 403 scheiterte, lieferte
            # lots=[] und galt als Erfolg — sie wurde als gecrawlt markiert
            # und beim naechsten Lauf uebersprungen. Gemessen am 26.08.2026
            # auf heartroasters.com, nachdem die eingestellte Panel-Route
            # entfernt worden war: "0 fehlgeschlagen" bei lauter 403ern.
            seiten = Verarbeitungsergebnis()

            try:
                lots = await asyncio.wait_for(
                    crawl_domain_llm(domain_url, cancel_check=cancel_check,
                                     partial_lots_out=partial_lots,
                                     seitenergebnis=seiten),
                    timeout=DOMAIN_CRAWL_TIMEOUT,
                )
            except asyncio.TimeoutError:
                lots = dedup_lots(partial_lots)
                timed_out = True
                logger.warning(
                    f"[LLM] Domain-Timeout nach {DOMAIN_CRAWL_TIMEOUT}s: {domain_url} "
                    f"— {len(lots)} Lots gerettet (von {len(partial_lots)} roh)"
                )
                log_error("llm_scraper", "domain_timeout",
                          f"Timeout nach {DOMAIN_CRAWL_TIMEOUT}s, {len(lots)} Lots gerettet",
                          domain_url)
                errors.append({
                    "domain": domain_url,
                    "error": f"Timeout nach {DOMAIN_CRAWL_TIMEOUT}s, {len(lots)} Lots gerettet",
                })

            # Lots speichern (vollstaendig ODER partiell nach Timeout)
            if lots:
                # AENDERUNG [25.08.2026]: F-24 des Fix-Plans — normalisierten
                # Namen verwenden. Hier stand die ROHE Domain aus der
                # Datenbank; bei 'www.x.de' oder 'shop.x.de' entstand daraus
                # der roaster_name 'Www' bzw. 'Shop'. Da roaster_name Teil des
                # Dedup-Schluessels ist, vermischten sich Lots verschiedener
                # Roester unter demselben Namen.
                # AENDERUNG [25.08.2026]: die GESPEICHERTEN Lots zaehlen, nicht
                # die extrahierten. Gemessen am 25.08.2026 nach zehn Domains:
                # 312 gemeldet, 275 in roaster_lot_raw.
                ergebnis = save_lots(lots, domain_to_roaster_name(domain_url),
                                     domain_id=domain_id)
                total_lots += ergebnis["gespeichert"]
                for grund, anzahl in ergebnis["verworfen"].items():
                    verworfen_gesamt[grund] = verworfen_gesamt.get(grund, 0) + anzahl

            # AENDERUNG [26.08.2026]: Eine Domain, auf der KEINE Seite
            # ausgewertet werden konnte, gilt nicht als erledigt. Sonst
            # markiert der Lauf sie als gecrawlt, und der naechste
            # ueberspringt sie — der Ausfall waere dauerhaft.
            keine_seite_auswertbar = seiten.erledigt == 0 and seiten.betrachtet > 0
            if keine_seite_auswertbar:
                gruende = ", ".join(f"{g}={n}" for g, n in sorted(seiten.verworfen.items()))
                logger.error("[LLM] %s: keine einzige Seite auswertbar (%s)",
                             domain_url, gruende)
                log_error("llm_scraper", "domain_ohne_auswertbare_seite", gruende,
                          domain_url)
                errors.append({"domain": domain_url,
                               "error": f"keine Seite auswertbar ({gruende})"})
                domains_failed += 1
            else:
                # Domain als gecrawlt markieren (auch bei Timeout —
                # partielle Daten wurden gespeichert)
                with get_db() as conn:
                    conn.execute(
                        "UPDATE chocolate_producer_domains SET crawled = 1 WHERE id = ?",
                        (domain_id,),
                    )
                if timed_out:
                    domains_failed += 1
                else:
                    domains_crawled += 1
            # AENDERUNG [26.08.2026]: Seitenausfaelle GETRENNT von den
            # verworfenen Lots ausweisen. Beides in denselben Topf zu werfen
            # waere dieselbe Vermengung, die den Fehler ueberhaupt erst
            # ermoeglicht hat: "skipped_lots" beantwortet die Frage, warum
            # gefundene Lots nicht gespeichert wurden, "skipped_pages" die,
            # warum Seiten gar nicht erst auswertbar waren.
            for grund, anzahl in seiten.verworfen.items():
                seiten_gesamt[grund] = seiten_gesamt.get(grund, 0) + anzahl

        except Exception as e:
            logger.error(f"[LLM] Failed to crawl {domain_url}: {e}", exc_info=True)
            log_error("llm_scraper", "domain_error", str(e), domain_url)
            domains_failed += 1
            errors.append({"domain": domain_url, "error": str(e)})
            # AENDERUNG [19.09.2026]: BH-08 — Teil-Lots auch bei einer
            # Ausnahme retten, nicht nur beim Timeout. Die Domain bleibt
            # crawled = 0 und wird im naechsten Lauf erneut versucht;
            # save_lots verwirft dann bereits gespeicherte Lots als Duplikat.
            if partial_lots:
                gerettet = save_lots(dedup_lots(partial_lots),
                                     domain_to_roaster_name(domain_url),
                                     domain_id=domain_id)
                total_lots += gerettet["gespeichert"]
                for grund, anzahl in gerettet["verworfen"].items():
                    verworfen_gesamt[grund] = verworfen_gesamt.get(grund, 0) + anzahl
                logger.warning("[LLM] %s: %d Lots trotz Fehler gerettet",
                               domain_url, gerettet["gespeichert"])

        # Report progress after each domain (success or failure)
        if progress_callback:
            progress_callback(domains_crawled, len(domains), total_lots,
                              domains_failed, "")

    summary = {
        "domains_total": len(domains),
        "domains_crawled": domains_crawled,
        "domains_failed": domains_failed,
        "total_lots": total_lots,
    }
    if verworfen_gesamt:
        summary["skipped_lots"] = verworfen_gesamt
    if seiten_gesamt:
        summary["skipped_pages"] = seiten_gesamt
    if errors:
        summary["errors"] = errors[:10]  # Cap error list

    log_audit("llm_crawl_complete", json.dumps(summary))
    return summary
