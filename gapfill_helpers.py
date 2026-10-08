"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Zuordnung neu extrahierter Lots zu vorhandenen Datenbankzeilen
              und das Nachtragen fehlender Felder.
"""
# AENDERUNG [26.08.2026]: Aus routes_gapfill.py ausgelagert (500-Zeilen-Regel).
# Die Datei lief mit der mehrsignaligen Zuordnung auf 558 Zeilen. Die Fuge
# folgt dem Muster von extract_helpers und validation_helpers: hier die
# Fachlogik, dort Route und Hintergrundjob.

import logging

from thefuzz import fuzz

from verarbeitungsergebnis import Verarbeitungsergebnis

logger = logging.getLogger(__name__)

# Felder, die das Gap-Filling nachtragen darf. Die Whitelist ist zugleich der
# SQL-Injection-Schutz: nur bekannte Spaltennamen gehen ins UPDATE.
_GAP_FILLABLE_FIELDS = {
    "origin_country", "coffee_name", "variety", "processing_method",
    "producer", "price_fob", "volume_kg", "volume_sacks", "region",
    "cooperative", "region_cooperative", "report_year", "altitude_masl",
    "ico_number", "project_name", "exporter_name", "certification_id",
    "cultivation_system", "organic_status", "lot_number",
}


# AENDERUNG [26.08.2026]: Zuordnung ueber mehrere Signale statt Zeichengleichheit.
#
# Root Cause: _match_lot verlangte, dass der Kaffeename der Neuextraktion
# ZEICHENGLEICH mit dem gespeicherten ist. Zwei unabhaengige LLM-Laeufe
# ueber dieselbe Seite liefern aber "Huila Supremo", "Huila Supremo,
# Colombia" oder "Finca La Paz Huila" — dasselbe Lot, nie derselbe String.
# ICO-Nummern sind selten, und der Trivialfall greift nur bei genau EINEM
# Lot je Seite. Auf einer Berichtsseite mit dreissig Lots scheiterte die
# Zuordnung damit praktisch immer.
#
# Gemessen im Gap-Fill-Lauf vom 26.08.2026 nach 30 von 82 Seiten:
#   144x  "kein eindeutiger Match"
#    11x  "keine Lots extrahiert"
# Die Neuextraktion LIEFERTE also — sie fand nur nicht, wohin die Daten
# gehoeren. Von 403 betrachteten Lots wurden 8 ergaenzt.
#
# Bewertet wird jetzt wie in fingerprint_matching: mehrere Signale, die das
# Lot ohnehin schon traegt. Der Name ist das staerkste, aber nicht das
# einzige.
_MATCH_MINDESTPUNKTE = 60   # darunter ist es keine belastbare Zuordnung
_MATCH_VORSPRUNG = 15       # Abstand zum Zweitplatzierten


def _match_punkte(db_lot: dict, kandidat: dict) -> int:
    """Bewertet, wie gut ein extrahiertes Lot zu einem DB-Eintrag passt.

    Absichtlich streng: ein falscher Treffer schreibt fremde Werte in ein
    Lot, und anders als ein ausgelassenes Feld faellt das niemandem auf.
    """
    punkte = 0

    name_a = (db_lot.get("coffee_name") or "").strip().lower()
    name_b = (kandidat.get("coffee_name") or "").strip().lower()
    if name_a and name_b:
        # token_set_ratio ignoriert Wortreihenfolge und Zusaetze — genau die
        # Unterschiede, die zwei LLM-Laeufe erzeugen.
        punkte += int(fuzz.token_set_ratio(name_a, name_b) * 0.55)

    def gleich(feld: str) -> bool:
        a = db_lot.get(feld)
        b = kandidat.get(feld)
        return bool(a) and bool(b) and str(a).strip().lower() == str(b).strip().lower()

    if gleich("origin_country"):
        punkte += 15
    if gleich("report_year"):
        punkte += 10

    prod_a = (db_lot.get("producer") or "").strip().lower()
    prod_b = (kandidat.get("producer") or "").strip().lower()
    if prod_a and prod_b and fuzz.token_set_ratio(prod_a, prod_b) >= 85:
        punkte += 15

    return punkte


def _match_lot(db_lot: dict, extracted_lots: list[dict],
               anzahl_db_lots: int = 1) -> dict | None:
    """Findet das passende extrahierte Lot fuer einen DB-Eintrag.

    Reihenfolge: ICO-Nummer (eindeutig) -> Punktebewertung -> Trivialfall.
    Bleibt die Zuordnung mehrdeutig, wird None zurueckgegeben: lieber ein
    Feld nicht gefuellt als das falsche Lot beschrieben.

    anzahl_db_lots: wie viele DB-Lots dieselbe URL hat. Der Trivialfall gilt
    nur, wenn auf BEIDEN Seiten genau ein Lot steht (siehe ordne_lots_zu).
    """
    if not extracted_lots:
        return None

    db_ico = (db_lot.get("ico_number") or "").strip()

    # 1. ICO-Match — eine ICO-Nummer bezeichnet die Partie eindeutig.
    if db_ico:
        ico_matches = [e for e in extracted_lots
                       if (e.get("ico_number") or "").strip() == db_ico]
        if len(ico_matches) == 1:
            return ico_matches[0]

    # 2. Punktebewertung ueber mehrere Signale.
    bewertet = sorted(
        ((_match_punkte(db_lot, e), e) for e in extracted_lots),
        key=lambda x: x[0], reverse=True,
    )
    if bewertet:
        bester, kandidat = bewertet[0]
        zweiter = bewertet[1][0] if len(bewertet) > 1 else 0
        if bester >= _MATCH_MINDESTPUNKTE and (bester - zweiter) >= _MATCH_VORSPRUNG:
            return kandidat

    # 3. Genau ein extrahiertes Lot und keine bessere Information — dann ist
    #    die Zuordnung ohnehin eindeutig.
    # AENDERUNG [19.09.2026]: BH-06 — nur wenn auch die URL genau EIN DB-Lot
    # hat. Vorher galt der Fall fuer jedes DB-Lot der Seite: ein einziges
    # extrahiertes Lot fuellte alle (raw 4601 "FIRE IN THE DISCO", Colombia,
    # bekam den Produzenten von 4596 "CAVALO", Brazil).
    if len(extracted_lots) == 1 and anzahl_db_lots == 1:
        return extracted_lots[0]

    return None  # Mehrdeutig → kein Update


def ordne_lots_zu(db_lots: list[dict], extracted_lots: list[dict],
                  lots_auf_seite: int | None = None) -> list[tuple[dict, dict | None]]:
    """Ordnet die Neuextraktion einer URL deren DB-Lots zu — hoechstens 1:1.

    AENDERUNG [19.09.2026]: BH-06 — neue Funktion. Vorher wurde _match_lot je
    DB-Lot einzeln aufgerufen, und nichts hinderte zwei DB-Lots daran, dasselbe
    extrahierte Lot zu bekommen. Beanspruchen jetzt mehrere DB-Lots dasselbe
    extrahierte Lot, bekommt es KEINES: welches das richtige ist, laesst sich
    nicht entscheiden, und ein falscher Treffer faellt niemandem auf.

    lots_auf_seite: ALLE raw-Lots dieser URL, nicht nur die Gap-Fill-
        Kandidaten. Der Trivialfall darf nur greifen, wenn die Seite genau
        ein Lot hat — ein einzelner Kandidat unter dreissig Lots ist kein
        eindeutiger Fall. Vorgabe: len(db_lots).

    Returns:
        Je DB-Lot ein Paar (db_lot, extrahiertes Lot oder None), in der
        Reihenfolge von db_lots.
    """
    anzahl = len(db_lots) if lots_auf_seite is None else max(lots_auf_seite, len(db_lots))
    vorschlaege = [
        (db_lot, _match_lot(db_lot, extracted_lots, anzahl_db_lots=anzahl))
        for db_lot in db_lots
    ]
    beansprucht: dict[int, int] = {}
    for _, treffer in vorschlaege:
        if treffer is not None:
            beansprucht[id(treffer)] = beansprucht.get(id(treffer), 0) + 1

    zuordnung = []
    for db_lot, treffer in vorschlaege:
        if treffer is not None and beansprucht[id(treffer)] > 1:
            logger.info(
                "Gap-Fill: extrahiertes Lot '%s' passt zu %d DB-Lots — keine Zuordnung",
                treffer.get("coffee_name"), beansprucht[id(treffer)],
            )
            treffer = None
        zuordnung.append((db_lot, treffer))
    return zuordnung


# AENDERUNG [19.09.2026]: BH-25 des Fix-Plans vom 19.09.2026.
# Root Cause: Gap-Fill schrieb jeden angebotenen Wert ohne Plausibilitaets-
# pruefung. Die Neuextraktion von HRL-2020.pdf meldete selbst "Country
# mismatch Ethiopia vs Huehuetenango"; trotzdem stehen seitdem CUEVA
# (Ethiopia/Huehuetenango) und SHANTAWENE (Guatemala/Cauca) in raw.
# Gilt ein Flag erst NACH dem Fuellen, stammt der Widerspruch vom neuen Wert.
_PRUEFFELDER = ("origin_country", "region", "altitude_masl", "volume_kg",
                "price_fob", "variety", "processing_method", "report_year")
_FLAG_ZU_FELDERN = {
    "country_region_mismatch": ("origin_country", "region"),
    "origin_invalid": ("origin_country",),
    "altitude_out_of_range": ("altitude_masl",),
    "altitude_invalid": ("altitude_masl",),
    "price_invalid": ("price_fob",),
    "volume_invalid": ("volume_kg",),
    "year_invalid": ("report_year",),
    "year_out_of_range": ("report_year",),
}


def _widersprechende_felder(conn, lot_id: int, fuellbar: dict) -> set[str]:
    """Felder aus fuellbar, deren neuer Wert ein vorher nicht vorhandenes
    Widerspruchs- oder Ungueltig-Flag ausloest."""
    from lot_validator import validate_lot  # spaet: lot_validator ist schwer

    zeile = conn.execute(
        f"SELECT {', '.join(_PRUEFFELDER)} FROM roaster_lot_raw WHERE id = ?", (lot_id,)
    ).fetchone()
    if zeile is None:
        return set()
    vorher = {f: zeile[f] for f in _PRUEFFELDER}
    nachher = {**vorher, **{k: v for k, v in fuellbar.items() if k in _PRUEFFELDER}}
    alte = {f.split(":")[0] for f in validate_lot(**vorher)[1]}
    neue = {f.split(":")[0] for f in validate_lot(**nachher)[1]} - alte
    betroffen: set[str] = set()
    for flag in neue:
        betroffen.update(f for f in _FLAG_ZU_FELDERN.get(flag, ()) if f in fuellbar)
    return betroffen


def _apply_gap_fill(conn, lot_id: int, extracted: dict) -> Verarbeitungsergebnis:
    """Schreibt fehlende Felder eines Lots und meldet, was wirklich gefuellt wurde.

    AENDERUNG [26.08.2026]: Zaehlt die TATSAECHLICH gefuellten Felder.
    Root Cause: Die Funktion endete mit `return len(fillable)` — gezaehlt
    wurden also die vom Modell ANGEBOTENEN Felder. Da COALESCE vorhandene
    Werte nie ueberschreibt, waren die meisten davon wirkungslos.
    Gemessen im Gap-Fill-Lauf vom 26.08.2026: gemeldet 2355 gefuellte Felder,
    tatsaechlich hinzugekommen rund 209 — eine Ueberschaetzung um das
    Elffache. Damit war nicht zu erkennen, dass volume_kg praktisch nicht
    beschaffbar ist (+1 von rund 400 Versuchen); die Zahl las sich wie ein
    grosser Erfolg.
    Dieselbe Fehlerklasse wie zuvor in save_lots und save_importer_lots:
    gezaehlt wurde die Absicht statt der Wirkung. Siehe
    verarbeitungsergebnis.py.

    Neu werden nur Felder ins UPDATE aufgenommen, die derzeit wirklich leer
    sind. Das macht die Zahl exakt und erspart nebenbei die wirkungslosen
    Schreibversuche. COALESCE bleibt als zweite Sicherung stehen.
    """
    ergebnis = Verarbeitungsergebnis()
    angeboten = {
        k: v for k, v in extracted.items()
        if k in _GAP_FILLABLE_FIELDS and v is not None and v != ""
    }
    if not angeboten:
        return ergebnis

    spalten = ", ".join(sorted(angeboten))
    zeile = conn.execute(
        f"SELECT {spalten} FROM roaster_lot_raw WHERE id = ?", (lot_id,)
    ).fetchone()
    if zeile is None:
        ergebnis.verwirf("lot_verschwunden", len(angeboten))
        return ergebnis

    fuellbar = {}
    for feld, wert in angeboten.items():
        vorhanden = zeile[feld]
        if vorhanden is None or vorhanden == "":
            fuellbar[feld] = wert
        else:
            ergebnis.verwirf("bereits_belegt")

    if not fuellbar:
        return ergebnis

    # AENDERUNG [19.09.2026]: BH-25 — keine Werte, die einen NEUEN Widerspruch
    # oder ungueltigen Wert erzeugen.
    for feld in _widersprechende_felder(conn, lot_id, fuellbar):
        del fuellbar[feld]
        ergebnis.verwirf("widerspruch")
    if not fuellbar:
        return ergebnis

    set_parts = ", ".join(f"{k} = COALESCE({k}, ?)" for k in fuellbar)
    conn.execute(
        f"UPDATE roaster_lot_raw SET {set_parts} WHERE id = ?",
        list(fuellbar.values()) + [lot_id],
    )
    # AENDERUNG [19.09.2026]: BH-21 — ein nachgetragener Preis bringt seine
    # Waehrung mit; ohne sie wuerde ein EUR-Preis in clean als USD gelten.
    # Kein eigenes Feld im Zaehler: es gehoert zum Preis.
    if "price_fob" in fuellbar and extracted.get("price_currency"):
        conn.execute("UPDATE roaster_lot_raw SET price_currency = ? WHERE id = ?",
                     (extracted["price_currency"], lot_id))
    ergebnis.zaehle(len(fuellbar))
    return ergebnis
