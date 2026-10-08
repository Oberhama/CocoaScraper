"""
Author: rahn
Datum: 10.03.2026
Version: 1.1
Beschreibung: Exporter-Mapping (Tochter → Mutterkonzern), Zertifizierungs-Abgleich
              und Seed-Daten fuer das Coffee-Lot-Fingerprinting.
"""
# Neue Datei — Phase 2.1 Coffee-Lot-Fingerprinting

import logging
import re

from thefuzz import fuzz


logger = logging.getLogger(__name__)


# ── Exporter Seed-Daten ──────────────────────────────────────────────────────
# Grosse Handelskonzerne mit Tochtergesellschaften und Marken.
# Quelle: Nutzer-Vorgabe, basierend auf Branchenkenntnis.

EXPORTER_SEED: list[dict] = [
    {
        "subsidiary_name": "NKG Stockler",
        "parent_importer": "NKG",
        "alias_brands": "InterAmerican Coffee,Atlas Coffee Importers",
        "country": "Germany",
    },
    {
        "subsidiary_name": "Bernhard Rothfos",
        "parent_importer": "NKG",
        "alias_brands": "Bero,BRC",
        "country": "Germany",
    },
    {
        "subsidiary_name": "Volcafe",
        "parent_importer": "Volcafe",
        "alias_brands": "Genuine Origin",
        "country": "Switzerland",
    },
    {
        "subsidiary_name": "ECOM",
        "parent_importer": "ECOM",
        "alias_brands": "Sustainable Management Services,SMS Coffee",
        "country": "Switzerland",
    },
    {
        "subsidiary_name": "Sucafina",
        "parent_importer": "Sucafina",
        "alias_brands": "Cafe Imports,Sucden",
        "country": "Switzerland",
    },
    {
        "subsidiary_name": "Olam",
        "parent_importer": "Olam/ofi",
        "alias_brands": "ofi,Outspan",
        "country": "Singapore",
    },
    {
        "subsidiary_name": "Louis Dreyfus",
        "parent_importer": "LDC",
        "alias_brands": "LDC,Louis Dreyfus Company",
        "country": "France",
    },
    {
        "subsidiary_name": "Mercon",
        "parent_importer": "Mercon",
        "alias_brands": "Mercon Specialty,Mercon Coffee Group",
        "country": "Netherlands",
    },
    {
        "subsidiary_name": "Neumann Kaffee Gruppe",
        "parent_importer": "NKG",
        "alias_brands": "NKG,Neumann",
        "country": "Germany",
    },
    {
        "subsidiary_name": "Cofinet",
        "parent_importer": "NKG",
        "alias_brands": "",
        "country": "Germany",
    },
    {
        "subsidiary_name": "Webcor",
        "parent_importer": "Webcor",
        "alias_brands": "Webcor Group",
        "country": "Switzerland",
    },
    {
        "subsidiary_name": "Schluter",
        "parent_importer": "Schluter",
        "alias_brands": "Schluter SA",
        "country": "Switzerland",
    },
    # AENDERUNG 10.06.2026: Lokale Tochtergesellschaften ergaenzt, damit das
    # Trade-Daten-Matching (Trase/CECAFE) die Quellnamen aufloesen kann.
    # Zugehoerigkeit verifiziert: EISA/Condor/CAMSA/Indo Cafco = ECOM,
    # Carcafe = Volcafe (volcafe.com/network/colombia).
    {
        "subsidiary_name": "EISA Empresa Interagricola",
        "parent_importer": "ECOM",
        "alias_brands": "EISA,Empresa Interagricola",
        "country": "Brazil",
    },
    {
        "subsidiary_name": "Exportadora de Cafe Condor",
        "parent_importer": "ECOM",
        "alias_brands": "Cafe Condor",
        "country": "Colombia",
    },
    {
        "subsidiary_name": "Cafetalera Amazonica",
        "parent_importer": "ECOM",
        "alias_brands": "CAMSA",
        "country": "Peru",
    },
    {
        "subsidiary_name": "PT Indo Cafco",
        "parent_importer": "ECOM",
        "alias_brands": "Indo Cafco,IndoCafco",
        "country": "Indonesia",
    },
    {
        "subsidiary_name": "Carcafe",
        "parent_importer": "Volcafe",
        "alias_brands": "Carcafe Ltda",
        "country": "Colombia",
    },
]


# ── Seed-Funktion ────────────────────────────────────────────────────────────

def seed_exporter_mappings(conn) -> int:
    """Seed-Daten in exporter_mapping einfuegen falls Tabelle leer.

    Returns:
        Anzahl eingefuegter Zeilen.
    """
    count = conn.execute("SELECT COUNT(*) FROM exporter_mapping").fetchone()[0]
    if count > 0:
        logger.debug(f"[Exporter-Mapping] Tabelle hat bereits {count} Eintraege, Seed uebersprungen.")
        return 0

    inserted = 0
    for entry in EXPORTER_SEED:
        try:
            conn.execute(
                """INSERT INTO exporter_mapping
                   (subsidiary_name, parent_importer, alias_brands, country)
                   VALUES (?, ?, ?, ?)""",
                (entry["subsidiary_name"], entry["parent_importer"],
                 entry.get("alias_brands", ""), entry.get("country", "")),
            )
            inserted += 1
        except Exception as exc:
            logger.warning(f"[Exporter-Mapping] Seed-Fehler fuer {entry['subsidiary_name']}: {exc}")

    conn.commit()
    logger.info(f"[Exporter-Mapping] {inserted} Seed-Eintraege eingefuegt.")
    return inserted


# ── Exporter-Resolution ──────────────────────────────────────────────────────

def resolve_exporter(name: str | None, conn) -> str | None:
    """Loese einen Exporteur-Namen zum Mutter-Importeur auf.

    Vergleicht den Namen gegen:
    1. subsidiary_name (exakt + fuzzy)
    2. alias_brands (Wortgrenzen-Match)
    3. parent_importer (exakt)

    Args:
        name: Exporteur-Name aus dem Roaster-Lot (z.B. "NKG Stockler")
        conn: SQLite-Connection

    Returns:
        parent_importer oder None falls kein Match.
    """
    if not name or not name.strip():
        return None

    name_clean = name.strip()
    name_lower = name_clean.lower()

    rows = conn.execute(
        "SELECT subsidiary_name, parent_importer, alias_brands FROM exporter_mapping"
    ).fetchall()

    best_score = 0
    best_parent = None

    for row in rows:
        subsidiary = row["subsidiary_name"]
        parent = row["parent_importer"]
        aliases = row["alias_brands"] or ""

        # 1. Exakter Match auf subsidiary_name
        if name_lower == subsidiary.lower():
            return parent

        # 2. Exakter Match auf parent_importer
        if name_lower == parent.lower():
            return parent

        # 3. Alias-Match an Wortgrenzen
        # AENDERUNG 10.06.2026: Roher Substring-Vergleich ersetzt — kurze
        # Aliasse (z.B. 'Neumann') matchten in zusammengeschriebenen Namen
        # ('BOLLIGERNEUMANNMARK'). Alias bzw. Name muss als ganzes Wort
        # im jeweils anderen stehen.
        for alias in aliases.split(","):
            alias = alias.strip().lower()
            if not alias:
                continue
            if alias == name_lower or re.search(
                r"(?<!\w)" + re.escape(alias) + r"(?!\w)", name_lower
            ) or re.search(
                r"(?<!\w)" + re.escape(name_lower) + r"(?!\w)", alias
            ):
                return parent

        # 4. Fuzzy-Match auf subsidiary_name (Threshold 80)
        score = fuzz.ratio(name_lower, subsidiary.lower())
        if score > best_score and score >= 80:
            best_score = score
            best_parent = parent

    if best_parent:
        logger.debug(f"[Exporter-Resolution] '{name_clean}' → '{best_parent}' (fuzzy score={best_score})")
        return best_parent

    # AENDERUNG [19.09.2026]: BH-24 — zweiter Versuch ohne Rechtsform
    # ("OLAM SC" -> "OLAM"); vorher scheiterte die Aufloesung an fuzz 73 < 80.
    # Spaeter Import: trade_matching importiert seinerseits dieses Modul.
    from trade_matching import strip_legal_forms

    ohne_rechtsform = strip_legal_forms(name_clean)
    if ohne_rechtsform and ohne_rechtsform.lower() != name_lower:
        return resolve_exporter(ohne_rechtsform, conn)
    return None


# ── Zertifizierungs-Abgleich ─────────────────────────────────────────────────

def match_certification(cert_a: str | None, cert_b: str | None) -> float:
    """Vergleiche zwei Zertifizierungs-IDs.

    Returns:
        1.0  — exakter Match (nach Normalisierung)
        0.5  — partieller Match (eine ID ist Substring der anderen)
        0.0  — kein Match oder fehlende Werte
    """
    if not cert_a or not cert_b:
        return 0.0

    a = cert_a.strip().upper()
    b = cert_b.strip().upper()

    if not a or not b:
        return 0.0

    # Exakter Match
    if a == b:
        return 1.0

    # Partieller Match (Substring)
    if a in b or b in a:
        return 0.5

    return 0.0


# ── Batch-Resolution ─────────────────────────────────────────────────────────

# ── Region → Country Mapping ─────────────────────────────────────────────────
# Hierher verschoben aus llm_validation.py (SSOT)
# Genutzt fuer: (a) Laender-Inferenz aus Region, (b) Country-Mismatch-Erkennung.

REGION_TO_COUNTRY: dict[str, str] = {
    # Honduras
    "santa barbara": "Honduras", "la paz": "Honduras", "comayagua": "Honduras",
    "copan": "Honduras", "ocotepeque": "Honduras", "lempira": "Honduras",
    "intibuca": "Honduras", "el paraiso": "Honduras", "olancho": "Honduras",
    "marcala": "Honduras",
    # El Salvador
    "usulutan": "El Salvador", "santa ana": "El Salvador", "ahuachapan": "El Salvador",
    "sonsonate": "El Salvador", "chalatenango": "El Salvador",
    "apaneca": "El Salvador", "apaneca-ilamatepec": "El Salvador",
    "tecapa": "El Salvador", "san vicente": "El Salvador",
    # Colombia
    "huila": "Colombia", "hulla": "Colombia", "pital": "Colombia",
    "pital, huila": "Colombia", "pital, hula": "Colombia", "rital, huila": "Colombia",
    "pital, hulla": "Colombia",
    "narino": "Colombia", "nariño": "Colombia", "cauca": "Colombia",
    "tolima": "Colombia", "antioquia": "Colombia", "santander": "Colombia",
    "quindio": "Colombia", "risaralda": "Colombia", "caldas": "Colombia",
    "sierra nevada": "Colombia", "popayan": "Colombia",
    # Ethiopia
    "sidamo": "Ethiopia", "sidama": "Ethiopia", "yirgacheffe": "Ethiopia",
    "guji": "Ethiopia", "jimma": "Ethiopia", "kaffa": "Ethiopia", "limu": "Ethiopia",
    "goma": "Ethiopia", "goma, jimma": "Ethiopia", "dakit": "Ethiopia",
    "dakit, kaffa": "Ethiopia", "shakiso": "Ethiopia",
    "gedeo": "Ethiopia", "bensa": "Ethiopia", "kochere": "Ethiopia",
    "chelbesa": "Ethiopia", "aricha": "Ethiopia", "agoro": "Ethiopia",
    "hunkute": "Ethiopia",
    # Kenya
    "nyeri": "Kenya", "kiambu": "Kenya", "kirinyaga": "Kenya",
    "murang'a": "Kenya", "embu": "Kenya", "meru": "Kenya",
    "nakuru": "Kenya", "nandi": "Kenya", "kisii": "Kenya",
    "bungoma": "Kenya", "miaru": "Kenya", "mt. elgon": "Kenya",
    "karagoto": "Kenya",
    # Guatemala
    "huehuetenango": "Guatemala", "antigua": "Guatemala", "atitlan": "Guatemala",
    "coban": "Guatemala", "acatenango": "Guatemala", "san marcos": "Guatemala",
    "fraijanes": "Guatemala",
    # Peru
    "cajamarca": "Peru", "san martin": "Peru", "junin": "Peru",
    "cusco": "Peru", "puno": "Peru", "amazonas": "Peru",
    # Costa Rica
    "tarrazu": "Costa Rica", "west valley": "Costa Rica",
    "central valley": "Costa Rica", "brunca": "Costa Rica", "turrialba": "Costa Rica",
    # Rwanda / Burundi
    "nyamasheke": "Rwanda", "huye": "Rwanda", "gakenke": "Rwanda",
    "kayanza": "Burundi", "ngozi": "Burundi",
    # Mexico
    "chiapas": "Mexico", "oaxaca": "Mexico", "veracruz": "Mexico", "puebla": "Mexico",
    # Indonesia
    "aceh": "Indonesia", "lintong": "Indonesia", "toraja": "Indonesia",
    "flores": "Indonesia",
    # Tanzania
    "kilimanjaro": "Tanzania", "arusha": "Tanzania", "mbeya": "Tanzania",
    "songea": "Tanzania",
    # Uganda
    "bugisu": "Uganda", "rwenzori": "Uganda", "west nile": "Uganda",
    # Brazil
    "minas gerais": "Brazil", "cerrado": "Brazil", "mogiana": "Brazil",
    "sul de minas": "Brazil", "chapada": "Brazil", "bahia": "Brazil",
    "espirito santo": "Brazil", "caconde": "Brazil",
    # Panama
    "boquete": "Panama", "volcan": "Panama",
}


# AENDERUNG [25.08.2026]: F-19 des Fix-Plans — mehrdeutige Regionsnamen.
# Root Cause: Stand eine Region in REGION_TO_COUNTRY, wurde ein davon
# abweichendes, vom LLM aus dem Dokument gelesenes origin_country
# ueberschrieben — mit einer Warnung im Log, aber ohne validation_flag, also
# ohne jede Spur in der Oberflaeche. Regionsnamen sind ueber Laender hinweg
# mehrdeutig: 'La Paz' steht hier fuer Honduras, existiert aber ebenso in
# Bolivien (grosses Anbaugebiet) und El Salvador; 'Amazonas' ist hier Peru,
# ist aber auch brasilianischer Bundesstaat und kolumbianisches Departement.
# Ein bolivianisches Lot aus La Paz wurde damit als Honduras gespeichert.
#
# Der Fix haengt bewusst NICHT an der Vollstaendigkeit dieser Liste: ein von
# der Quelle genanntes Land wird grundsaetzlich nicht mehr ueberschrieben
# (siehe llm_validation._cross_validate_lot_fields). Diese Menge steuert nur
# noch, ob bei LEEREM Land ueberhaupt abgeleitet werden darf.
#
# Die Liste ist nicht abschliessend und gehoert fachlich durchgesehen.
# Einige Eintraege stehen (noch) nicht in REGION_TO_COUNTRY und sind damit
# heute wirkungslos — sie bleiben bewusst stehen, damit ein spaeteres
# Ergaenzen dort nicht unbemerkt denselben Fehler wieder einfuehrt.
AMBIGUOUS_REGIONS: frozenset[str] = frozenset({
    "amazonas",     # Peru / Brasilien / Kolumbien / Venezuela
    "san marcos",   # Guatemala / Peru / Kolumbien / El Salvador / Nicaragua
    "santa ana",    # El Salvador / Honduras / Costa Rica / Kolumbien
    "antigua",      # Guatemala — kollidiert mit Antigua & Barbuda
    "la paz",       # Honduras / Bolivien / El Salvador
    "concepcion",   # Paraguay / Guatemala / Peru
    "san juan",     # in nahezu jedem lateinamerikanischen Land
    "san jose",     # Costa Rica / Guatemala / weitere
    "la union",     # El Salvador / Kolumbien / Peru
})


def region_ist_eindeutig(region: str | None) -> bool:
    """Prueft, ob aus einer Region auf ein Land geschlossen werden darf.

    AENDERUNG [25.08.2026]: Welle 6.2 — erst strippen, dann pruefen.
    Root Cause: `if not region` faengt None und "" ab, aber nicht "   ".
    Ein Wert aus reinen Leerzeichen lief als "eindeutig" durch und meldete
    damit die Erlaubnis zur Laender-Inferenz fuer etwas, das gar keine Region
    ist. Folgenlos blieb das nur, weil die Nachschlagetabelle den leeren
    Schluessel ohnehin nicht kennt — die Funktion sagte aber das Gegenteil
    dessen, was ihre Beschreibung verspricht, und der naechste Aufrufer
    haette sich darauf verlassen.
    """
    if not region or not region.strip():
        return False
    return region.strip().lower() not in AMBIGUOUS_REGIONS


# ── Batch-Resolution ─────────────────────────────────────────────────────────

def resolve_exporters_for_lots(conn) -> int:
    """Loese exporter_name fuer alle Roaster-Lots zu resolved_importer auf.

    Geht durch alle roaster_lot_clean mit gesetztem exporter_name
    und schreibt den aufgeloesten parent_importer in resolved_importer.

    Returns:
        Anzahl aufgeloester Lots.
    """
    # AENDERUNG [19.09.2026]: BH-24 — ALLE Lots mit exporter_name neu
    # aufloesen, nicht nur leere. Vorher blieb nach einer Mapping-Aenderung
    # (PUT/DELETE) der alte Wert fuer immer stehen.
    rows = conn.execute(
        """SELECT id, exporter_name, resolved_importer FROM roaster_lot_clean
           WHERE exporter_name IS NOT NULL AND exporter_name != ''"""
    ).fetchall()

    if not rows:
        return 0

    resolved_count = 0
    for row in rows:
        parent = resolve_exporter(row["exporter_name"], conn)
        if parent != row["resolved_importer"]:
            conn.execute(
                "UPDATE roaster_lot_clean SET resolved_importer = ? WHERE id = ?",
                (parent, row["id"]),
            )
        if parent:
            resolved_count += 1

    if resolved_count:
        conn.commit()
        logger.info(f"[Exporter-Resolution] {resolved_count}/{len(rows)} Lots aufgeloest.")

    return resolved_count
