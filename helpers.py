"""
Author: rahn
Datum: 07.03.2026
Version: 1.0
Beschreibung: Shared Utilities fuer CSCTS — log_error, log_audit, normalize_country,
              DOMAIN_BLOCKLIST, OPENROUTER_MODELS, _to_float, dedup_lots, save_lots.
              Extrahiert aus app.py und llm_scraper.py um zirkulaere Imports aufzuloesen.
"""
# Neue Datei — Refactoring Phase 1
# Gemeinsame Funktionen aus app.py und llm_scraper.py hierher extrahiert

import logging
import re
import traceback
from urllib.parse import urlparse

from database import get_db
# AENDERUNG 10.06.2026: Lookup-Daten aus lookup_data.py (500-Zeilen-Regel).
# Re-Export, damit bestehende Importe (from helpers import ...) weiter funktionieren.
from constants import SACK_KG
from lookup_data import (  # noqa: F401
    SACKGEWICHT_KG_JE_LAND,
    GUELTIGE_LAENDER,
    DOMAIN_BLOCKLIST,
    COUNTRY_MAP,
    _PRODUCER_CANONICAL,
    OPENROUTER_MODELS,
)

logger = logging.getLogger(__name__)


# ── Valid table names for SQL interpolation ────────────────────────────────

VALID_TABLES = frozenset(
    {
        "chocolate_producer_domains",
        "roaster_domains",
        "importer_domains",
        "roaster_lot_raw",
        "roaster_lot_clean",
        "importer_lot_raw",
        "importer_lot_clean",
        "lot_match",
        "error_log",
        "audit_log",
        "exporter_mapping",
        "background_jobs",
        # AENDERUNG 10.06.2026: Trade-Data-Enrichment-Tabellen
        "exporter_trade_flow",
        "country_trade_flow",
        "ico_indicator_price",
        "exporter_profile",
        "exporter_report",
    }
)


def safe_table(name: str) -> str:
    if name not in VALID_TABLES:
        raise ValueError(f"Invalid table name: {name}")
    return name


# ── CSV-Serialisierung ────────────────────────────────────────────────────────

# AENDERUNG 10.06.2026: gemeinsame Zeilen->CSV-Serialisierung (vorher dreimal
# dupliziert in routes_export.export_csv/download_csv und routes_trade).
# AENDERUNG [25.08.2026]: F-06 des Fix-Plans — Schutz vor CSV-Injection.
# Root Cause: Die Werte gingen unveraendert in die Datei. Excel und
# LibreOffice werten fuehrende =, +, - und @ als Formel aus. Die Inhalte
# stammen aus gecrawlten Fremdseiten und LLM-Antworten (roaster_name,
# coffee_name, producer, exporter_name_source), ein praeparierter Wert wie
# =cmd|'/C calc'!A1 lief also im Tabellenprogramm des Empfaengers.
# Bewusst nur str-Werte praefixieren: bei int/float wuerde eine negative Zahl
# (-12.5) sonst zu Text und die Weiterverarbeitung braeche.
_CSV_FORMEL_START = ("=", "+", "-", "@", "\t", "\r")


def _entschaerfe_csv_wert(wert):
    """Praefixiert formelartige Textwerte mit einem Apostroph."""
    if not isinstance(wert, str):
        return wert
    if wert.lstrip().startswith(_CSV_FORMEL_START):
        return "'" + wert
    return wert


def rows_to_csv(rows, delimiter: str = ",") -> str:
    """Serialisiert sqlite3.Row-Zeilen als CSV-String (Header = Spaltennamen)."""
    # AENDERUNG [22.10.2026]: Trennzeichen waehlbar (Modellvergleich nutzt ";").
    import csv
    import io

    output = io.StringIO()
    if rows:
        writer = csv.DictWriter(output, fieldnames=rows[0].keys(),
                                delimiter=delimiter)
        writer.writeheader()
        writer.writerows(
            {k: _entschaerfe_csv_wert(v) for k, v in dict(row).items()}
            for row in rows
        )
    return output.getvalue()


# ── Logging helpers ──────────────────────────────────────────────────────────


# AENDERUNG [25.08.2026]: F-02 des Fix-Plans — optionaler conn-Parameter.
# Root Cause: Beide Funktionen oeffneten immer eine EIGENE Verbindung. Wurden
# sie innerhalb eines bereits offenen Schreib-Blocks aufgerufen (15 Stellen,
# per AST ermittelt), lief die innere Verbindung im WAL-Modus in den
# busy_timeout von 30 Sekunden (database.py:23) und der Log-Eintrag ging
# verloren — gemessen: 32,3 s pro Aufruf, 0 geschriebene Zeilen. In
# extract_importer_data stand der Aufruf sogar in einer Schleife pro Lot.
# Wird conn uebergeben, wird auf dieser Verbindung geschrieben; der Eintrag
# wird dann mit der umgebenden Transaktion committet.


def _schreibe_log(conn, sql: str, params: tuple) -> None:
    """Schreibt einen Log-Eintrag, wahlweise auf einer bestehenden Verbindung.

    Fehler werden bewusst nicht weitergereicht — Logging darf die Anwendung
    nie zum Absturz bringen. Sie werden aber sichtbar gemacht (vorher: stilles
    'pass', wodurch der 30-Sekunden-Fall jahrelang unbemerkt blieb).
    """
    try:
        if conn is not None:
            conn.execute(sql, params)
        else:
            with get_db() as eigene_conn:
                eigene_conn.execute(sql, params)
    except Exception as exc:
        logger.warning("Log-Eintrag konnte nicht geschrieben werden: %s", exc)


def log_error(module: str, error_type: str, message: str, url: str = None, conn=None):
    """F-16/F-17: Log errors to error_log table.

    Args:
        conn: Optionale offene Verbindung. Innerhalb eines `with get_db()`-Blocks
              zwingend uebergeben, sonst blockiert der Aufruf 30 Sekunden.
    """
    _schreibe_log(
        conn,
        "INSERT INTO error_log (module, error_type, message, url, stacktrace) VALUES (?, ?, ?, ?, ?)",
        (
            module,
            error_type,
            message,
            url,
            traceback.format_exc() if error_type == "exception" else None,
        ),
    )


def log_audit(action: str, details: str, conn=None):
    """Write to audit_log.

    Args:
        conn: Optionale offene Verbindung — siehe log_error.
    """
    _schreibe_log(
        conn,
        "INSERT INTO audit_log (action, details) VALUES (?, ?)",
        (action, details),
    )


# ── Country normalization ────────────────────────────────────────────────────


# AENDERUNG [26.08.2026]: Deutsche Umlaute vor dem Nachschlagen umschreiben.
# Root Cause: COUNTRY_MAP fuehrt deutsche Laendernamen in der UMSCHRIEBENEN
# Form ('aethiopien', 'tuerkiye'). Schreibt eine Quelle den Namen mit Umlaut —
# also so, wie er im Deutschen tatsaechlich gesetzt wird —, greift die
# Zuordnung nicht und der Wert bleibt unnormalisiert stehen.
# Gefunden bei der Pruefung des Crawls vom 25.08.2026: zwei Lots trugen
# 'Äthiopien' neben 144 mit 'Ethiopia'. In einer Auswertung nach Herkunft
# waeren das zwei verschiedene Laender.
# Bewusst nur die drei deutschen Umlaute plus ss: eine allgemeine
# Akzent-Entfernung wuerde 'ä' zu 'a' machen und damit 'athiopien' ergeben —
# das steht in keiner Tabelle.
_UMLAUT_UMSCHRIFT = str.maketrans({
    "ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss",
})


def sackgewicht_kg(herkunft: str | None) -> float:
    """Gewicht eines Rohkaffeesacks fuer ein Herkunftsland (BH-48).

    Unbekannte oder fehlende Herkunft: constants.SACK_KG (60 kg), die bisher
    fuer alle Laender geltende Vereinfachung.
    """
    if not herkunft:
        return SACK_KG
    return SACKGEWICHT_KG_JE_LAND.get(normalize_country(herkunft), SACK_KG)


# AENDERUNG [19.09.2026]: BH-07 des Fix-Plans vom 19.09.2026 (Datenteil).
# 1241 von 1737 Importer-Lots hatten kein origin und fielen aus dem Matching.
# Die Spot-Listen nennen das Land im Lotnamen ("Kenya AA", "Organic Colombia
# Huila"). Uebernommen wird es nur, wenn der Name GENAU EIN gueltiges Land
# nennt — nichts wird aus Regionen erschlossen, nichts geraten. Laengere
# Wortfolgen haben Vorrang ("Papua New Guinea" vor "Guinea").
_NAMENSWORT = re.compile(r"[A-Za-zÀ-ÿ]+")
_MAX_LANDWOERTER = 3


def herkunft_aus_namen(name: str | None) -> str | None:
    """Das eine im Namen genannte Herkunftsland, sonst None."""
    if not name:
        return None
    woerter = _NAMENSWORT.findall(name)
    gefunden: set[str] = set()
    i = 0
    while i < len(woerter):
        for laenge in range(min(_MAX_LANDWOERTER, len(woerter) - i), 0, -1):
            kandidat = normalize_country(" ".join(woerter[i:i + laenge]))
            if kandidat in GUELTIGE_LAENDER:
                gefunden.add(kandidat)
                i += laenge
                break
        else:
            i += 1
    return gefunden.pop() if len(gefunden) == 1 else None


def normalize_country(name: str) -> str:
    """F-13: Normalize country name to canonical form."""
    if not name:
        return name
    bereinigt = name.strip()
    lookup = bereinigt.lower()
    if lookup in COUNTRY_MAP:
        return COUNTRY_MAP[lookup]
    umschrieben = lookup.translate(_UMLAUT_UMSCHRIFT)
    return COUNTRY_MAP.get(umschrieben, bereinigt)


# ── URL helpers ──────────────────────────────────────────────────────────────


def _url_path_is_pdf(url: str) -> bool:
    """Prueft ob eine URL auf eine PDF-Datei zeigt anhand des URL-Paths.

    Im Gegensatz zu url.endswith('.pdf') funktioniert dies auch bei
    URLs mit Query-Parametern (z.B. /report.pdf?t=12345).
    """
    try:
        path = urlparse(url).path.lower()
        return path.endswith(".pdf")
    except Exception:
        return False


# AENDERUNG [25.08.2026]: F-04 des Fix-Plans — serverseitiges Gegenstueck zu
# safeHref() im Frontend. Verhindert, dass Werte wie "javascript:..." oder
# "data:..." aus LLM-Antworten ueberhaupt erst gespeichert werden. Bewusst nur
# eine Schema-Pruefung: fuer serverseitige Abrufe gilt zusaetzlich die
# strengere is_safe_fetch_url() (F-05).
def is_http_url(url: str | None) -> bool:
    """Prueft, ob eine URL ein http(s)-Schema mit Host traegt."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


# _extract_year_from_url eingefuehrt — erkennt Jahreszahlen
# auch ohne Trennzeichen (z.B. "Transparenzbericht2018.pdf"). Alter Regex verlangte
# Separator vor der Zahl und uebersah solche Faelle → 17 Lots ohne report_year.
def _extract_year_from_url(url: str) -> int | None:
    """Extrahiert eine Jahreszahl (2010-2039) aus einer URL.

    Erkennt Jahre mit und ohne Trennzeichen:
      /2024/transparency          → 2024
      /transparency-report-2024   → 2024
      /Transparenzbericht2018.pdf → 2018
      /bericht2023.pdf?t=123      → 2023

    Negative Lookbehind/Lookahead verhindert Treffer innerhalb
    laengerer Zahlen (z.B. Download-IDs wie /20241234567/).
    """
    if not url:
        return None
    # AENDERUNG [19.09.2026]: BH-36 des Fix-Plans vom 19.09.2026.
    # Root Cause: Der erste Treffer im ganzen String gewann. Ein WordPress-
    # Uploadpfad /uploads/2026/05/ (Hochladedatum) schlug so
    # "report-2023.pdf", und die Query (?v=..., ?t=...) wurde mitdurchsucht.
    # Jetzt: nur der Pfad, zuerst der Dateiname, Uploadordner zaehlen nicht.
    pfad = urlparse(url).path if "://" in url else url.split("?", 1)[0]
    segmente = [s for s in pfad.split("/") if s]
    if segmente:
        treffer = _JAHR_IN_URL.search(segmente[-1])
        if treffer:
            return int(treffer.group(1))
    treffer = _JAHR_IN_URL.search(_UPLOAD_ORDNER.sub("/", pfad))
    return int(treffer.group(1)) if treffer else None


_JAHR_IN_URL = re.compile(r"(?<!\d)(20[1-3]\d)(?!\d)")
# /uploads/2026/05/ bzw. /files/2026/05/: Hochladedatum, nicht Berichtsjahr
_UPLOAD_ORDNER = re.compile(r"/(?:uploads|files)/20\d\d/\d\d/", re.IGNORECASE)


# ── Numeric helpers ──────────────────────────────────────────────────────────


# AENDERUNG [25.08.2026]: F-14 des Fix-Plans \u2014 Zahlenformate korrekt lesen.
# Root Cause (gemessen): Die alte Heuristik behandelte einen Trenner mit genau
# drei Folgeziffern IMMER als Tausendertrenner und kannte kein Exponentialformat:
#   '2.500'     -> 2500.0   (bei einem FOB-Preis in US-Notation: Faktor 1000)
#   '1e3'       -> 1.0      (Regex brach am 'e' ab \u2014 stiller Teiltreffer)
#   '2.5e4'     -> 2.5      (Faktor 10 000)
#   '1,234,567' -> None     (Datenverlust bei grossen Mengen)
# Besonders heikel beim Preis: 2500 USD/kg wurde anschliessend von der
# Preis-Schranke verworfen (F-15), der Lot landete ganz ohne Preis.
#
# Neu: field_kind loest die Mehrdeutigkeit fachlich auf, statt zu raten.
# 'price'  -> ein Trenner mit drei Folgeziffern ist ein Dezimaltrenner
#             (FOB-Preise liegen realistisch zwischen 0,25 und 30 USD/kg,
#             haben also nie eine Tausenderstelle)
# 'volume' -> Tausendertrenner (bisheriges Verhalten, dort richtig)
_ZAHL_RE = re.compile(r"[-+]?\d[\d.,]*(?:[eE][-+]?\d+)?")
_NUR_GRUPPIERT_RE = re.compile(r"^[-+]?\d{1,3}(?:([.,])\d{3})+$")


def _to_float(value, field_kind: str = "volume") -> float | None:
    """Convert numeric strings to float with basic locale-aware separators.

    Args:
        field_kind: 'price' oder 'volume'. Entscheidet bei genau einem Trenner
                    mit drei Folgeziffern, ob es ein Dezimal- oder ein
                    Tausendertrenner ist. Default 'volume' (bisheriges
                    Verhalten), damit bestehende Aufrufer unveraendert bleiben.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)

    s = str(value).strip()
    if not s:
        return None

    s = s.replace("\u00a0", " ").replace(" ", "").replace("'", "")
    m = _ZAHL_RE.search(s)
    if not m:
        return None
    s = m.group(0)

    # Exponent vor der Trenner-Heuristik abspalten \u2014 sonst wuerde das 'e'
    # die Punkt-/Komma-Auswertung der Mantisse verfaelschen.
    exponent = ""
    for kennzeichen in ("e", "E"):
        if kennzeichen in s:
            s, _, exp_teil = s.partition(kennzeichen)
            exponent = "e" + exp_teil
            break

    # Mehrfach gruppierte Tausendertrenner sind eindeutig: 1.234.567 / 1,234,567
    gruppiert = _NUR_GRUPPIERT_RE.match(s)
    if gruppiert and s.count(gruppiert.group(1)) > 1:
        s = s.replace(gruppiert.group(1), "")
    elif "," in s and "." in s:
        # Beide Trenner vorhanden: der rechte ist der Dezimaltrenner
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    else:
        for trenner in (",", "."):
            if trenner not in s:
                continue
            left, right = s.rsplit(trenner, 1)
            mehrdeutig = s.count(trenner) == 1 and len(right) == 3 and left
            if mehrdeutig and field_kind != "price":
                s = s.replace(trenner, "")          # Tausendertrenner
            else:
                s = s.replace(trenner, ".")         # Dezimaltrenner
            break

    try:
        return float(s + exponent)
    except (ValueError, TypeError):
        # Bewusst logger statt log_error: _to_float wird u.a. aus
        # lot_persistence.save_lots INNERHALB einer offenen Transaktion
        # aufgerufen. Ein DB-Schreibvorgang wuerde dort die 30-Sekunden-
        # Blockade aus F-02 wieder einfuehren.
        logger.warning("Zahl nicht interpretierbar, verworfen: %r", value)
        return None


# ── Domain helpers ───────────────────────────────────────────────────────────


# AENDERUNG [25.08.2026]: F-24 des Fix-Plans — eine gemeinsame Funktion.
# Root Cause: Es gab zwei Implementierungen desselben Konzepts, beide fehlerhaft.
# domain_to_roaster_name nahm schlicht das erste Label vor dem ersten Punkt:
#   'www.flyingroasters.de' -> 'Www'
#   'shop.kaffee-meier.de'  -> 'Shop'
#   'https://www.foo.de'    -> 'Https://Www'
# In crawl_domain_llm wurde 'www.' zwar vorher entfernt, jede andere Subdomain
# aber nicht — und llm_scraper.crawl_all_roasters_llm rief save_lots mit der
# ROHEN Domain aus der Datenbank auf. Da roaster_name Teil des Dedup-Schluessels
# (lot_persistence) und des semantischen Dedups (routes_extract) ist,
# vermischten sich Lots verschiedener Roester unter dem Namen 'Shop'.
# domain_to_importer_name nutzte zwar die SLD, scheiterte aber ebenso an
# Schemata und an mehrteiligen TLDs ('example.co.uk' -> 'Co').

# Subdomains, die nie den Firmennamen tragen.
_GENERISCHE_SUBDOMAINS = frozenset({
    "www", "shop", "store", "blog", "news", "web", "m", "en", "de", "fr", "es",
})

# Mehrteilige TLDs — sonst waere bei 'example.co.uk' das Label 'co' der Name.
_MEHRTEILIGE_TLDS = frozenset({
    "co.uk", "com.br", "com.au", "co.jp", "com.co", "com.mx", "com.ar",
    "co.nz", "co.za", "com.pe", "com.gt", "com.sv", "com.hn", "co.cr",
    "com.tr", "co.id", "com.vn", "co.ke", "co.tz",
})


def domain_to_display_name(domain: str) -> str:
    """Leitet aus einer Domain einen lesbaren Firmennamen ab.

    Entfernt Schema, Pfad, Port und generische Subdomains und waehlt das
    Label vor der (ggf. mehrteiligen) TLD.

        www.flyingroasters.de  -> 'Flyingroasters'
        shop.kaffee-meier.de   -> 'Kaffee Meier'
        https://www.foo.de/x   -> 'Foo'
        example.co.uk          -> 'Example'
    """
    if not domain:
        return ""
    wert = str(domain).strip().lower()
    # Schema und alles ab Pfad/Query entfernen
    if "//" in wert:
        wert = wert.split("//", 1)[1]
    wert = wert.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    wert = wert.split("@")[-1]          # evtl. Benutzerinfo
    wert = wert.split(":", 1)[0]        # Port
    wert = wert.strip(".")
    if not wert:
        return ""

    teile = [t for t in wert.split(".") if t]
    # Generische Subdomains vorne abschneiden. Die Bedingung len > 2 sorgt
    # dafuer, dass immer Name + TLD uebrig bleiben.
    while len(teile) > 2 and teile[0] in _GENERISCHE_SUBDOMAINS:
        teile = teile[1:]

    if len(teile) >= 3 and ".".join(teile[-2:]) in _MEHRTEILIGE_TLDS:
        basis = teile[-3]
    elif len(teile) >= 2:
        basis = teile[-2]
    else:
        basis = teile[0]

    return basis.replace("-", " ").replace("_", " ").title()


def domain_to_roaster_name(domain: str) -> str:
    """Convert domain to readable roaster name. Alias auf die SSOT."""
    return domain_to_display_name(domain)
