"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Lot-Deduplizierung und -Persistenz fuer roaster_lot_raw.
              Aus helpers.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG 10.06.2026: Neue Datei — dedup_lots/save_lots aus helpers.py

import logging
import sqlite3

from database import get_db
from verarbeitungsergebnis import Verarbeitungsergebnis
from helpers import log_error, _to_float, _url_path_is_pdf
from product_filter import ist_kein_kaffee_artikel
from text_utils import normalisiere_lotname
from cocoa_lot_fields import COCOA_LOT_COLUMNS, COCOA_LOT_CONTENT_FIELDS

logger = logging.getLogger(__name__)


# ── Lot deduplication and persistence ────────────────────────────────────────


def dedup_lots(lots: list[dict]) -> list[dict]:
    """Deduplicate lots within a single domain crawl.
    Prevents the same country+price+ico+coffee_name from being extracted
    across multiple pages of the same domain."""
    seen = set()
    unique_lots = []
    for lot in lots:
        if _ist_cocoa_lot(lot):
            key = (
                "cocoa",
                lot.get("company", ""),
                lot.get("product_type", ""),
                lot.get("product_source_country", ""),
                lot.get("bean_source_country", ""),
                lot.get("bean_source_farm", ""),
                lot.get("cocoa_variety", ""),
                lot.get("product_price_fob", ""),
                lot.get("report_year", ""),
                lot.get("lot_number", ""),
            )
            if key not in seen:
                seen.add(key)
                unique_lots.append(lot)
            continue
        # AENDERUNG [19.09.2026]: BH-13 — normalisierter Name statt
        # zeichengleichem Vergleich (Text- und Bildpass schreiben denselben
        # Namen leicht verschieden).
        key = (
            lot.get("origin_country", ""),
            lot.get("ico_number", ""),
            normalisiere_lotname(lot.get("coffee_name")),
            lot.get("price_fob", ""),
        )
        if key not in seen:
            seen.add(key)
            unique_lots.append(lot)
    return unique_lots


def vereinige_lots(*listen: list[dict]) -> list[dict]:
    """Vereinigt die Lots mehrerer Extraktionswege derselben Seite.

    AENDERUNG [19.09.2026]: BH-17 des Fix-Plans vom 19.09.2026 — ersetzt
    "das Ergebnis mit mehr Lots gewinnt". Text-Strategie, Direktextraktion,
    Bild- und PDF-Stufen lesen verschiedene Quellen derselben Seite; der
    Anzahlvergleich warf die Lots des kleineren Wegs weg. Doppelte werden
    ueber den gemeinsamen Namensschluessel erkannt; die Reihenfolge der
    Listen entscheidet, welche Fassung bleibt. Gilt fuer Roaster- und
    Importer-Lots (Herkunft steht dort in "origin").
    """
    gesehen: set[tuple] = set()
    vereinigt: list[dict] = []
    for liste in listen:
        for lot in liste or []:
            if _ist_cocoa_lot(lot):
                schluessel = (
                    "cocoa",
                    lot.get("company", ""),
                    lot.get("product_type", ""),
                    lot.get("product_source_country", ""),
                    lot.get("bean_source_country", ""),
                    lot.get("bean_source_farm", ""),
                    lot.get("cocoa_variety", ""),
                    lot.get("product_price_fob", ""),
                    lot.get("report_year", ""),
                    lot.get("lot_number", ""),
                )
                if schluessel not in gesehen:
                    gesehen.add(schluessel)
                    vereinigt.append(lot)
                continue
            schluessel = (
                normalisiere_lotname(lot.get("coffee_name")),
                lot.get("origin_country") or lot.get("origin") or "",
                lot.get("ico_number") or "",
                lot.get("lot_number") or "",
                _to_float(lot.get("price_fob"), "price"),
            )
            if schluessel in gesehen:
                continue
            gesehen.add(schluessel)
            vereinigt.append(lot)
    return vereinigt


# AENDERUNG [25.08.2026]: F-27 des Fix-Plans — NULL-sichere Duplikatpruefung
# als wiederverwendbare Funktion.
# Root Cause: Die manuellen Endpoints verliessen sich auf die
# UNIQUE-Constraint (source_url, roaster_name, origin_country, ico_number).
# In SQLite gelten NULL-Werte in einem UNIQUE-Index stets als verschieden —
# beim Regelfall der Handerfassung (ohne ico_number) griff sie also nie.
# INSERT OR IGNORE fuegte jedes Mal eine neue Zeile ein, rowcount war 1 und
# die API meldete "hinzugefuegt" statt "Duplikat". Ein Doppelklick auf das
# Formular erzeugte damit stille Doppelerfassungen.
# save_lots loeste das laengst korrekt per COALESCE — nur genutzt wurde es dort
# nicht.
def _passt(a, b, toleranz: float = 0.0) -> bool:
    """Zwei Werte widersprechen sich nicht (einer fehlt oder beide gleich)."""
    if a is None or b is None:
        return True
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return str(a) == str(b)
    return abs(a - b) <= toleranz * max(abs(a), abs(b))


def finde_roaster_lot(conn, lot: dict, roaster_name: str = "") -> int | None:
    """id eines bereits gespeicherten Lots, das dieselbe Partie beschreibt.

    AENDERUNG [19.09.2026]: BH-13 des Fix-Plans vom 19.09.2026.
    Root Cause: Verglichen wurde coffee_name zeichengleich und ohne Preis
    oder Jahr. Namensvarianten desselben Lots galten als verschieden (43
    Beinahe-Duplikate in clean), und ein Lot mit ANDEREM Preis galt als
    Duplikat — Quijote fuehrt mehrere "Blend washed" verschiedener
    Kooperativen. Jetzt: normalisierter Name, und Preis bzw. Jahr duerfen
    sich nicht widersprechen (fehlt einer der Werte, ist das kein Widerspruch).
    """
    kandidaten = conn.execute(
        """SELECT id, coffee_name, price_fob, report_year FROM roaster_lot_raw
           WHERE COALESCE(source_url, '') = COALESCE(?, '')
           AND COALESCE(roaster_name, '') = COALESCE(?, '')
           AND COALESCE(origin_country, '') = COALESCE(?, '')
           AND COALESCE(ico_number, '') = COALESCE(?, '')""",
        (
            lot.get("source_url"),
            lot.get("roaster_name") or roaster_name,
            lot.get("origin_country"),
            lot.get("ico_number"),
        ),
    ).fetchall()
    name = normalisiere_lotname(lot.get("coffee_name"))
    preis = _to_float(lot.get("price_fob"), "price")
    for lot_id, vorhandener_name, vorhandener_preis, vorhandenes_jahr in kandidaten:
        if (normalisiere_lotname(vorhandener_name) == name
                and _passt(preis, vorhandener_preis, toleranz=0.01)
                and _passt(lot.get("report_year"), vorhandenes_jahr)):
            return lot_id
    return None


def roaster_lot_exists(conn, lot: dict, roaster_name: str = "") -> bool:
    """NULL-sichere Pruefung, ob ein Roaster-Lot bereits existiert."""
    return finde_roaster_lot(conn, lot, roaster_name) is not None


# Felder, die ein erneut gefundenes Lot beim vorhandenen nachtragen darf
# (Whitelist = zugleich Schutz der Spaltennamen im UPDATE).
_ERGAENZBARE_FELDER = (
    "price_fob", "volume_kg", "volume_sacks", "report_year", "variety",
    "processing_method", "producer", "region", "cooperative",
    "region_cooperative", "project_name", "exporter_name", "certification_id",
    "cultivation_system", "organic_status", "altitude_masl", "lot_number",
    *COCOA_LOT_COLUMNS,
)
_ZAHLENFELDER = {"price_fob": "price", "volume_kg": "volume",
                 "volume_sacks": "volume", "altitude_masl": "volume",
                 "product_price_fob": "price", "product_volume_kg": "volume",
                 "quantity": "volume"}


def _ergaenze_vorhandenes_lot(conn, lot_id: int, lot: dict) -> None:
    """Traegt leere Felder des vorhandenen Lots aus dem neuen nach (COALESCE).

    AENDERUNG [19.09.2026]: BH-13 — vorher wurde das neue Lot verworfen,
    auch wenn es reicher war (etwa MIT Preis, das gespeicherte ohne).
    """
    werte = {}
    for feld in _ERGAENZBARE_FELDER:
        wert = lot.get(feld)
        if feld in _ZAHLENFELDER:
            wert = _to_float(wert, _ZAHLENFELDER[feld])
        if wert not in (None, ""):
            werte[feld] = wert
    if werte:
        zuweisungen = ", ".join(f"{f} = COALESCE({f}, ?)" for f in werte)
        parameter = list(werte.values())
        # AENDERUNG [19.09.2026]: BH-21-Nachtrag (Crawl-Stichprobe vom
        # 19.09.2026, hofroester.at): die Waehrung folgt dem Preis. Sie wird
        # nur gesetzt, wenn der Preis in DIESEM Update nachgetragen wird —
        # SQLite wertet price_fob im CASE mit dem alten Zeilenwert aus. Ein
        # vorhandener Preis behaelt seine Waehrung.
        # Zweiter Fall: derselbe Preis wird erneut gelesen, das gespeicherte
        # Lot hat aber noch keine Waehrung (Altbestand vor BH-21) — dann
        # traegt ein Neu-Crawl die Waehrung nach. Ein abweichender Preis
        # aendert nichts.
        if "price_fob" in werte and lot.get("price_currency"):
            zuweisungen += (", price_currency = CASE WHEN price_fob IS NULL "
                            "OR (price_currency IS NULL AND abs(price_fob - ?) < 0.005) "
                            "THEN ? ELSE price_currency END")
            parameter.extend([werte["price_fob"], lot["price_currency"]])
        conn.execute(f"UPDATE roaster_lot_raw SET {zuweisungen} WHERE id = ?",
                     (*parameter, lot_id))


def _ist_cocoa_lot(lot: dict) -> bool:
    """Erkennt Kakao-Datensaetze anhand mindestens eines Inhaltsfelds."""
    return any(lot.get(feld) is not None for feld in COCOA_LOT_CONTENT_FIELDS)


def _cocoa_duplikat(conn, lot: dict, roaster_name: str) -> int | None:
    schluesselfelder = (
        "project_name",
        "lot_number",
        "report_year",
        "product_type",
        "product_source_type",
        "product_source_country",
        "product_source_region",
        "product_price_fob",
        "product_volume_kg",
        "cocoa_variety",
        "bean_source_country",
        "bean_source_region",
        "bean_source_village",
        "bean_source_farm",
        "bean_sort",
    )
    bedingungen = [
        "COALESCE(source_url, '') = COALESCE(?, '')",
        "COALESCE(roaster_name, '') = COALESCE(?, '')",
    ]
    bedingungen.extend(
        f"COALESCE({feld}, '') = COALESCE(?, '')" for feld in schluesselfelder
    )
    werte = [lot.get("source_url"), roaster_name]
    werte.extend(lot.get(feld) for feld in schluesselfelder)
    row = conn.execute(
        f"SELECT id FROM roaster_lot_raw WHERE {' AND '.join(bedingungen)} LIMIT 1",
        werte,
    ).fetchone()
    return row[0] if row else None


def _speichere_cocoa_lot(
    conn,
    lot: dict,
    roaster_name: str,
    domain_id: int | None,
) -> bool:
    """Speichert einen Kakao-Lot ohne kaffeebezogene Qualitaetsregeln."""
    vorhanden = _cocoa_duplikat(conn, lot, roaster_name)
    if vorhanden is not None:
        _ergaenze_vorhandenes_lot(conn, vorhanden, lot)
        return False

    werte = {
        "roaster_name": roaster_name,
        "source_url": lot.get("source_url"),
        "source_type": lot.get("source_type", "llm"),
        "report_year": lot.get("report_year"),
        "project_name": lot.get("project_name"),
        "exporter_name": lot.get("exporter_name"),
        "certification_id": lot.get("certification_id"),
        "lot_number": lot.get("lot_number"),
        "processed": 1,
        **{feld: lot.get(feld) for feld in COCOA_LOT_COLUMNS},
    }
    werte["company"] = (
        lot.get("company") or roaster_name
    ).strip()
    werte["source_of_information"] = (
        lot.get("source_of_information") or lot.get("source_url")
    )
    if not werte["source_of_information_type"]:
        werte["source_of_information_type"] = (
            "company report"
            if _url_path_is_pdf(lot.get("source_url", ""))
            else "company website"
        )
    for feld, typ in (
        ("product_price_fob", "price"),
        ("product_volume_kg", "volume"),
        ("quantity", "volume"),
    ):
        werte[feld] = _to_float(werte[feld], typ)

    spalten = tuple(werte)
    platzhalter = ", ".join("?" for _ in spalten)
    cursor = conn.execute(
        f"INSERT INTO roaster_lot_raw ({', '.join(spalten)}) "
        f"VALUES ({platzhalter})",
        tuple(werte[feld] for feld in spalten),
    )
    if domain_id is not None:
        conn.execute(
            "UPDATE roaster_lot_raw SET domain_id = ? WHERE id = ?",
            (domain_id, cursor.lastrowid),
        )
    return True


def save_lots(lots: list[dict], roaster_name: str, domain_id: int | None = None) -> dict:
    """Speichert Lots in roaster_lot_raw mit NULL-sicherer Duplikatpruefung.

    Returns:
        {"gespeichert": int, "verworfen": {Grund: Anzahl}}

    AENDERUNG [25.08.2026]: Rueckmeldung statt stillem Verwerfen — dieselbe
    Korrektur wie fuer save_importer_lots.
    Root Cause: Die Funktion verwarf Lots an drei Stellen per `continue`
    (Qualitaetsfilter, Duplikat, Ausnahme) und meldete nichts zurueck. Der
    Aufrufer zaehlte `total_lots += len(lots)` — also die EXTRAHIERTEN, nicht
    die gespeicherten Lots.
    Gemessen im Roaster-Crawl am 25.08.2026 nach zehn Domains: 312 gemeldet,
    275 tatsaechlich in roaster_lot_raw. 37 Lots (12 %) erschienen im
    Job-Fortschritt, ohne je in der Datenbank zu landen.
    """
    # AENDERUNG [26.08.2026]: gemeinsame Ergebnisform (verarbeitungsergebnis.py).
    # Dieselbe Fehlerklasse ist an drei Stellen aufgetreten; die Form erzwingt
    # jetzt, dass nur gezaehlt wird, was tatsaechlich geschrieben wurde, und
    # dass jedes Verwerfen einen Grund traegt.
    ergebnis = Verarbeitungsergebnis()

    def _verwerfen(grund: str) -> None:
        ergebnis.verwirf(grund)

    with get_db() as conn:
        for lot in lots:
            if _ist_cocoa_lot(lot):
                try:
                    gespeichert = _speichere_cocoa_lot(
                        conn, lot, roaster_name, domain_id
                    )
                    if gespeichert:
                        ergebnis.zaehle()
                    else:
                        _verwerfen("duplikat")
                except Exception as e:
                    _verwerfen("db_fehler")
                    log_error(
                        "scraper", "db_error", f"Failed to save cocoa lot: {e}",
                        lot.get("source_url"), conn=conn,
                    )
                continue

            # ── Quality gates: reject garbage data before saving ──
            # Reject lots where region is navigation menu garbage (>60 chars)
            region = lot.get("region") or lot.get("region_cooperative", "")
            if region and len(region) > 60:
                lot["region_cooperative"] = None
                lot["region"] = None
            # Reject lots with no useful data (only country, nothing else)
            has_price = bool(lot.get("price_fob"))
            has_ico = bool(lot.get("ico_number"))
            has_coffee = bool(lot.get("coffee_name"))
            has_volume = bool(lot.get("volume_kg") or lot.get("volume_sacks"))
            if not (has_price or has_ico or has_coffee or has_volume):
                # Nur Herkunft ohne jede weitere Angabe — nicht auswertbar.
                _verwerfen("ohne_kennzeichnendes_feld")
                continue
            # AENDERUNG [21.09.2026]: Befund aus dem Neu-Crawl von
            # hotroastedlove.de. Root Cause: Ein Preis allein genuegte. Die
            # Bilderkennung lieferte fuer den Bericht 2021 fuenfzehn Zeilen mit
            # Preis, Menge und Jahr, aber ohne Namen und ohne Herkunft. Die
            # Dublettenpruefung findet dazu nichts (sie vergleicht Name,
            # Herkunft und ICO), also entstanden Doppel neben den vorhandenen
            # Lots — und nach clean kaeme keine davon je, weil die Herkunft
            # dort Pflichtfeld ist. Ohne eines dieser vier Merkmale laesst sich
            # eine Zeile weder zuordnen noch auswerten.
            if not (has_coffee or lot.get("origin_country")
                    or has_ico or lot.get("lot_number")):
                _verwerfen("nicht_zuordenbar")
                continue
            # AENDERUNG [26.08.2026]: Ladenartikel aussortieren. Auf
            # Shop-Startseiten extrahiert das Modell sonst Waagen, Abos und
            # Probierpakete als Kaffeepartien — 26 Faelle im Crawl vom
            # 25.08.2026.
            if ist_kein_kaffee_artikel(lot.get("coffee_name")):
                _verwerfen("kein_kaffee_artikel")
                continue
            # AENDERUNG [19.09.2026]: BH-20 des Fix-Plans vom 19.09.2026 — nach
            # dem Produktfilter, damit dessen genauerer Grund Vorrang hat.
            # Root Cause: Ein Name allein genuegte. Auf Shop-Seiten machte die
            # Bilderkennung so aus Produktlisten "Lots" (qavashop.com:
            # "Colombian Santa Monica 250g"). Gemessen am 19.09.2026: 148
            # raw-Lots ohne Preis, Menge und ICO; echte Berichtslots darunter
            # tragen einen Produzenten (changeoftone: 9 von 10), Shop-Artikel
            # nur Name, Land und Region. Ohne Preis, Menge und ICO muss
            # deshalb ein Lot-Merkmal da sein — sonst bleibt nichts, was das
            # Gap-Filling spaeter sinnvoll ergaenzen koennte.
            hat_lotmerkmal = bool(lot.get("producer") or lot.get("report_year")
                                  or lot.get("lot_number"))
            if not (has_price or has_ico or has_volume or hat_lotmerkmal):
                _verwerfen("ohne_lotmerkmal")
                continue
            try:
                # NULL-safe duplicate check (SQLite UNIQUE treats NULLs as distinct)
                # AENDERUNG [25.08.2026]: F-27 — gemeinsame Funktion (SSOT)
                vorhanden = finde_roaster_lot(conn, lot, roaster_name)
                if vorhanden is not None:
                    # AENDERUNG [19.09.2026]: BH-13 — leere Felder ergaenzen
                    _ergaenze_vorhandenes_lot(conn, vorhanden, lot)
                    _verwerfen("duplikat")
                    continue

                # project_name, exporter_name, certification_id fuer Fingerprinting
                # region + cooperative als separate Spalten
                cur = conn.execute(
                    """INSERT INTO roaster_lot_raw
                       (roaster_name, origin_country, coffee_name, ico_number,
                        variety, processing_method, producer,
                        price_fob, volume_kg, volume_sacks,
                        region_cooperative, region, cooperative,
                        source_url, source_type, report_year, processed,
                        project_name, exporter_name, certification_id,
                        cultivation_system, organic_status, altitude_masl,
                        lot_number)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        lot.get("roaster_name", roaster_name),
                        lot.get("origin_country"),
                        lot.get("coffee_name"),
                        lot.get("ico_number"),
                        lot.get("variety"),
                        lot.get("processing_method"),
                        lot.get("producer"),
                        # AENDERUNG [25.08.2026]: F-14 — field_kind aufloest die
                        # Mehrdeutigkeit bei '2.500': beim Preis Dezimaltrenner
                        # (2,5 USD/kg), beim Volumen Tausendertrenner (2500 kg).
                        _to_float(lot.get("price_fob"), "price"),
                        _to_float(lot.get("volume_kg"), "volume"),
                        _to_float(lot.get("volume_sacks"), "volume"),
                        lot.get("region_cooperative"),
                        lot.get("region"),
                        lot.get("cooperative"),
                        lot.get("source_url"),
                        lot.get(
                            "source_type",
                            "pdf"
                            if _url_path_is_pdf(lot.get("source_url", ""))
                            else "html",
                        ),
                        lot.get("report_year"),
                        lot.get("project_name"),
                        lot.get("exporter_name"),
                        lot.get("certification_id"),
                        lot.get("cultivation_system"),
                        lot.get("organic_status"),
                        _to_float(lot.get("altitude_masl")),
                        # AENDERUNG [25.08.2026]: F-10 — lot_number persistieren
                        lot.get("lot_number"),
                    ),
                )
                # AENDERUNG [19.09.2026]: BH-14 — Domain merken, damit ein
                # spaeteres false_positive-Urteil auch diese Lots erreicht.
                if domain_id is not None:
                    conn.execute("UPDATE roaster_lot_raw SET domain_id = ? WHERE id = ?",
                                 (domain_id, cur.lastrowid))
                # AENDERUNG [19.09.2026]: BH-21 — Waehrung des Preises merken;
                # umgerechnet wird bei der Uebernahme nach clean.
                if lot.get("price_currency"):
                    conn.execute("UPDATE roaster_lot_raw SET price_currency = ? WHERE id = ?",
                                 (lot["price_currency"], cur.lastrowid))
                ergebnis.zaehle()
            # AENDERUNG [19.09.2026]: BH-44 — UNIQUE(source_url, roaster_name,
            # origin_country, ico_number): zwei Namen fuer dieselbe ICO-Partie
            # auf derselben Seite sind eine Doppelnennung, kein DB-Fehler.
            except Exception as e:
                if isinstance(e, sqlite3.IntegrityError) and "UNIQUE" in str(e):
                    _verwerfen("duplikat_ico")
                    continue
                _verwerfen("db_fehler")
                log_error(
                    "scraper",
                    "db_error",
                    f"Failed to save lot: {e}",
                    lot.get("source_url"),
                    conn=conn,
                )

    if ergebnis.verworfen:
        logger.info("[Scraper] %s: %d gespeichert, verworfen: %s",
                    roaster_name, ergebnis.erledigt, ergebnis.verworfen)
    return ergebnis.als_dict()
