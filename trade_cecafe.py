"""
Author: rahn
Datum: 10.06.2026
Version: 1.1
Beschreibung: CECAFE-Konnektor fuer das Trade-Data-Enrichment. CECAFE
              (brasilianischer Exporteursrat) publiziert oeffentlich
              monatliche Brasilien-Exporte nach Zielland als PDF (Volumen
              in Sacas a 60 kg). Liefert country_trade_flow-Records mit
              MONATS-Granularitaet (Ergaenzung zu Comtrade-Jahreswerten).
              WICHTIG: Das Exporter-Ranking ist NUR im Mitgliederbereich
              verfuegbar — Exporter-Attribution fuer Brasilien kommt daher
              aus Trase (trade_trase.py), nicht von CECAFE.
              PDF-URLs (verifiziert 10.06.2026):
              .../graficos/CECAFE-ExportacaoMensal_PaisDestino.pdf  (lfd. Jahr)
              .../graficos/CECAFE-ExportacaoAnual_PaisDestino.pdf   (Vorjahr)
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 2

import io
import logging
import re

import pdfplumber

from helpers import log_error, normalize_country
# AENDERUNG [30.08.2026]: F-05 vollstaendig — fetch_limited streamt mit
# harter Groessengrenze statt Volllast-plus-Nachpruefung (httpx wird nicht
# mehr direkt gebraucht).
from net_utils import MAX_PDF_BYTES, fetch_limited
from trade_models import (
    DESTINATION_ALL,
    HS_CODE_BY_SPECIES,
    HS_CODE_ROHKAFFEE,
    SACA_KG,
    ConnectorResult,
    CountryFlowRecord,
)

logger = logging.getLogger(__name__)

CECAFE_PDF_URLS = [
    "https://www.cecafe.com.br/site/wp-content/uploads/graficos/CECAFE-ExportacaoMensal_PaisDestino.pdf",
    "https://www.cecafe.com.br/site/wp-content/uploads/graficos/CECAFE-ExportacaoAnual_PaisDestino.pdf",
]

# AENDERUNG 10.06.2026: Tipo-Berichte — Brasilien-Exporte je Kaffee-Art
# (Arabica/Conillon/Soluvel/Torrado) mit Sacas UND US$-Erloes je Monat.
# Kein Zielland (partner_country='ALL'), dafuer Art + implizite USD/kg.
CECAFE_TIPO_PDF_URLS = [
    "https://www.cecafe.com.br/site/wp-content/uploads/graficos/CECAFE-ExportacaoMensal_TipoCafe.pdf",
    "https://www.cecafe.com.br/site/wp-content/uploads/graficos/CECAFE-ExportacaoAnual_TipoCafe.pdf",
]

REQUEST_TIMEOUT = 60.0

# Kopfzeile mit Monatsspalten: "01/2026 02/2026 ... TOTAL"
_HEADER_MONTH_RE = re.compile(r"(\d{2})/(\d{4})")
# Datenzeile: Laendername (Grossbuchstaben/Sonderzeichen) + Zahlenkolonnen
# AENDERUNG [25.08.2026]: F-03 des Fix-Plans — ReDoS entschaerft.
# Root Cause: Die alte Zahlengruppe ((?:[\d.]+\s*)+) war mehrdeutig, weil
# [\d.]+ eine Ziffernfolge beliebig aufteilen kann. Scheiterte der Anker $,
# backtrackte die Engine exponentiell — gemessen an "BRASIL " + "1"*n + "X":
# n=18 -> 0,016 s | n=20 -> 0,065 s | n=22 -> 0,235 s | n=24 -> 0,988 s,
# also Verdopplung je zwei Zeichen. Eine einzige OCR-verunglueckte Zeile mit
# ~40 Ziffern haette den Trade-Fetch-Thread minutenlang blockiert; abbrechen
# liess er sich nicht, weil cancel_check erst zwischen den PDFs greift.
# Neue Form: pro Zahl genau eine Zerlegung, dadurch lineares Verhalten.
_DATA_ROW_RE = re.compile(r"^([A-ZÀ-ÿ][A-ZÀ-ÿ\s.,()\-']+?)\s+([\d.]+(?:\s+[\d.]+)*)$")

# Laengen-Guard gegen kuenftige Muster dieser Art: echte CECAFE-Datenzeilen
# bleiben deutlich darunter (laengster Laendername + 13 Zahlenspalten).
MAX_DATA_ROW_LEN = 400

# AENDERUNG 10.06.2026: Zeilenmuster der Tipo-Berichte
# "01/2026 Sacas 2.354.885 182.225 252.638 2.349 2.792.097"
_TIPO_MONTH_RE = re.compile(r"^(\d{2})/(\d{4})\s+Sacas\s+(.+)$")
# Jahres-Variante: "2025 Sacas ..."
_TIPO_YEAR_RE = re.compile(r"^(\d{4})\s+Sacas\s+(.+)$")
# Folgezeile: "Receita 1.059.380.646,92 47.283.577,62 ..."
_TIPO_RECEITA_RE = re.compile(r"^Receita\s+([\d.,\s]+)$")

# Spaltenname (PT, ohne/mit Akzent) -> species-Wert. CONILLON ist die
# brasilianische Robusta-Varietaet; SOLUVEL (loeslich) und TORRADO
# (geroestet) sind Produktformen ohne Art-Angabe, bleiben aber als
# eigene Kategorien erhalten (sonst kollabiert die Monatssumme).
_TIPO_SPECIES_PREFIX = (
    ("ARAB", "Arabica"),
    ("ARÁB", "Arabica"),
    ("CONIL", "Robusta"),
    ("SOL", "Soluble"),
    ("TORR", "Roasted"),
)

# Portugiesische Ziellandnamen -> Englisch (haeufigste CECAFE-Destinationen).
# Nicht gemappte Namen werden in Title-Case uebernommen (Originalname bleibt
# erhalten und nachvollziehbar — keine stille Verfaelschung).
CECAFE_COUNTRY_PT = {
    "ALEMANHA": "Germany",
    "E.U.A.": "USA",
    "ESTADOS UNIDOS": "USA",
    "ITALIA": "Italy",
    "BELGICA": "Belgium",
    "JAPAO": "Japan",
    "TURQUIA": "Turkey",
    "REINO UNIDO": "United Kingdom",
    "RUSSIAN FEDERATION": "Russia",
    "RUSSIA": "Russia",
    "COLOMBIA": "Colombia",
    "ESPANHA": "Spain",
    "PAISES BAIXOS (HOLANDA)": "Netherlands",
    "FRANCA": "France",
    "MEXICO": "Mexico",
    "COREIA DO SUL (REPUBL.)": "South Korea",
    "COREIA DO SUL": "South Korea",
    "CANADA": "Canada",
    "ARGENTINA": "Argentina",
    "POLONIA": "Poland",
    "SUECIA": "Sweden",
    "FINLANDIA": "Finland",
    "NORUEGA": "Norway",
    "SUICA": "Switzerland",
    "PORTUGAL": "Portugal",
    "GRECIA": "Greece",
    "AUSTRALIA": "Australia",
    "CHINA": "China",
    "INDIA": "India",
    "EGITO": "Egypt",
    "ISRAEL": "Israel",
    "LIBANO": "Lebanon",
    "ARABIA SAUDITA": "Saudi Arabia",
    "EMIRADOS ARABES UNIDOS": "United Arab Emirates",
    "AFRICA DO SUL": "South Africa",
    "CHILE": "Chile",
    "URUGUAI": "Uruguay",
    "PARAGUAI": "Paraguay",
    "EQUADOR": "Ecuador",
    "BULGARIA": "Bulgaria",
    "ROMENIA": "Romania",
    "ESLOVENIA": "Slovenia",
    "ESLOVAQUIA": "Slovakia",
    "HUNGRIA": "Hungary",
    "REPUBLICA TCHECA": "Czech Republic",
    "AUSTRIA": "Austria",
    "DINAMARCA": "Denmark",
    "IRLANDA": "Ireland",
    "LETONIA": "Latvia",
    "LITUANIA": "Lithuania",
    "ESTONIA": "Estonia",
    "MALASIA": "Malaysia",
    "INDONESIA": "Indonesia",
    "VIETNA": "Vietnam",
    "TAILANDIA": "Thailand",
    "TAIWAN (FORMOSA)": "Taiwan",
    "HONG KONG": "Hong Kong",
    "CINGAPURA": "Singapore",
    "FILIPINAS": "Philippines",
    "NOVA ZELANDIA": "New Zealand",
    "MARROCOS": "Morocco",
    "TUNISIA": "Tunisia",
    "ARGELIA": "Algeria",
    "JORDANIA": "Jordan",
    "SIRIA": "Syria",
    "IRA": "Iran",
    "IRAQUE": "Iraq",
    "CUBA": "Cuba",
    "BOLIVIA": "Bolivia",
    "PERU": "Peru",
    "VENEZUELA": "Venezuela",
    "PANAMA": "Panama",
    "COSTA RICA": "Costa Rica",
    "GUATEMALA": "Guatemala",
    "HONDURAS": "Honduras",
    "EL SALVADOR": "El Salvador",
    "NICARAGUA": "Nicaragua",
    "REPUBLICA DOMINICANA": "Dominican Republic",
    "UCRANIA": "Ukraine",
    "GEORGIA": "Georgia",
    "CAZAQUISTAO": "Kazakhstan",
}


def _normalize_destination(name_pt: str) -> str:
    """Portugiesischen Ziellandnamen in englische Form ueberfuehren."""
    cleaned = name_pt.strip()
    mapped = CECAFE_COUNTRY_PT.get(cleaned.upper())
    if mapped:
        return mapped
    # AENDERUNG [19.09.2026]: BH-28 — Rest ueber die gemeinsame
    # Normalisierung statt nur .title(); vorher entstanden "Chipre",
    # "Singapura", "Costa Do Marfim" neben den englischen Namen.
    return normalize_country(cleaned.title())


def _parse_sacas(value: str) -> float | None:
    """Brasilianisches Zahlenformat '1.562.920' (Punkt = Tausender) -> float."""
    try:
        cleaned = value.strip().replace(".", "")
        return float(cleaned) if cleaned else None
    except ValueError:
        return None


def _parse_destination_pdf(pdf_bytes: bytes, source_url: str) -> list[CountryFlowRecord]:
    """Parst ein CECAFE-Zielland-PDF in monatliche CountryFlowRecords.

    Struktur je Seite: Kopfzeile mit Monatsspalten 'MM/YYYY ... TOTAL',
    danach eine Zeile pro Zielland mit Sacas-Werten je Monat + Total.
    Monate mit Wert 0 (noch nicht erfolgte Monate des lfd. Jahres) werden
    uebersprungen.
    """
    records: list[CountryFlowRecord] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        # AENDERUNG [30.08.2026]: months steht BEWUSST vor der Seitenschleife.
        # Mehrseitige Zielland-Tabellen tragen die Monats-Kopfzeile nur auf
        # der ersten Seite; Fortsetzungsseiten ERBEN sie. Ein Reset je Seite
        # wuerde alle Fortsetzungszeilen verwerfen (siehe KORREKTUR unten:
        # derselbe Datenverlust-Mechanismus). Jede NEUE Tabelle setzt months
        # ueber ihre eigene Kopfzeile zurueck.
        months: list[str] = []
        for page in pdf.pages:
            text = page.extract_text() or ""
            for line in text.splitlines():
                line = line.strip()
                header_months = _HEADER_MONTH_RE.findall(line)
                if len(header_months) >= 3:
                    # Kopfzeile: Monatsspalten dieser Tabelle uebernehmen
                    months = [f"{y}-{m}" for m, y in header_months]
                    continue
                if not months:
                    continue
                if len(line) > MAX_DATA_ROW_LEN:
                    continue
                m = _DATA_ROW_RE.match(line)
                if not m:
                    continue
                country_raw, numbers_raw = m.group(1), m.group(2)
                if country_raw.strip().upper() in ("TOTAL", "TOTAL GERAL"):
                    continue
                numbers = numbers_raw.split()
                # AENDERUNG [25.08.2026]: F-52 / Verdachtsfall V-02 aus
                # Bericht 1 — Spaltenzahl pruefen statt still zu kuerzen.
                # Root Cause: numbers[: len(months)] schnitt hinten ab, wenn
                # die Zeile mehr oder weniger Werte hatte als erwartet. Fehlt
                # in einer Zeile ein Wert (leere Zelle, Zeilenumbruch im
                # Laendernamen, Bindestrich statt Zahl), verschieben sich ALLE
                # folgenden Werte um eine Position — die Januar-Menge wuerde
                # dem Februar zugeschrieben. Der Schnitt verdeckte das.
                # KORREKTUR [25.08.2026]: Der erste Entwurf verlangte exakt
                # len(months)[+1] Werte und hat damit einen funktionierenden
                # Parser gebrochen — an Echtdaten fielen die country_flows von
                # 1753 auf 1132. Grund: die Tabelle fuehrt 12 Monatsspalten,
                # die Kopfzeile liefert aber nur die bereits abgelaufenen
                # Monate (hier 7); die restlichen Spalten stehen als 0 in der
                # Zeile, dazu die TOTAL-Spalte. MEHR Werte als Kopfzeilen sind
                # also der Normalfall und harmlos, weil die Zuordnung von links
                # erfolgt.
                # Gefaehrlich ist nur der umgekehrte Fall: WENIGER Werte als
                # Kopfzeilen-Monate. Dann fehlt eine Zelle und alle folgenden
                # Werte verschieben sich um eine Position — die Januar-Menge
                # wuerde dem Februar zugeschrieben. Genau das prueft der Guard.
                if len(numbers) < len(months):
                    msg = (
                        f"CECAFE-Zeile mit ZU WENIGEN Spalten "
                        f"({len(numbers)} statt mindestens {len(months)}): "
                        f"{line[:80]}"
                    )
                    logger.warning(f"[CECAFE] {msg}")
                    log_error("trade_cecafe", "column_mismatch", msg, source_url)
                    continue
                month_values = numbers[: len(months)]
                destination = _normalize_destination(country_raw)
                for period, value_str in zip(months, month_values, strict=True):
                    sacas = _parse_sacas(value_str)
                    if not sacas:  # 0 oder unlesbar -> kein Record
                        continue
                    records.append(
                        CountryFlowRecord(
                            reporter_country="Brazil",
                            partner_country=destination,
                            flow="export",
                            period=period,
                            period_type="month",
                            volume_kg=sacas * SACA_KG,
                            value_usd=None,
                        )
                    )
    return records


# AENDERUNG 10.06.2026: Parser fuer die Tipo-Berichte (Art-Aufteilung)

def _parse_money_br(value: str) -> float | None:
    """Brasilianisches Geldformat '1.059.380.646,92' -> float."""
    try:
        cleaned = value.strip().replace(".", "").replace(",", ".")
        return float(cleaned) if cleaned else None
    except ValueError:
        return None


def _tipo_species_from_header(line: str) -> list[str]:
    """Extrahiert die Art-Spalten aus einer Tipo-Kopfzeile.

    Kopfzeile z.B. 'MÊS ARÁBICA CONILLON SOLÚVEL TORRADO TOTAL' —
    Reihenfolge der erkannten Spalten bleibt erhalten, TOTAL entfaellt.
    """
    species_cols = []
    for token in line.split():
        upper = token.upper()
        for prefix, species in _TIPO_SPECIES_PREFIX:
            if upper.startswith(prefix):
                species_cols.append(species)
                break
    return species_cols


def _parse_tipo_text(text: str, source_url: str) -> list[CountryFlowRecord]:
    """Parst den Text eines Tipo-PDFs in CountryFlowRecords je Art.

    Struktur je Periode: eine 'MM/YYYY Sacas ...'-Zeile (bzw. 'YYYY Sacas')
    gefolgt von einer 'Receita ...'-Zeile mit den US$-Erloesen in gleicher
    Spaltenreihenfolge. Letzte Spalte ist jeweils TOTAL und wird verworfen.
    """
    records: list[CountryFlowRecord] = []
    species_cols: list[str] = []
    pending: list[CountryFlowRecord] = []

    for line in text.splitlines():
        line = line.strip()
        # AENDERUNG [25.08.2026]: F-03 — derselbe Laengen-Guard wie im
        # Zielland-Parser. Die Tipo-Muster sind nach heutigem Stand linear,
        # werden aber gegen kuenftige Aenderungen mit abgesichert.
        if len(line) > MAX_DATA_ROW_LEN:
            continue
        header_cols = _tipo_species_from_header(line)
        if len(header_cols) >= 2 and "TOTAL" in line.upper():
            species_cols = header_cols
            continue
        if not species_cols:
            continue

        m_month = _TIPO_MONTH_RE.match(line)
        m_year = _TIPO_YEAR_RE.match(line) if not m_month else None
        if m_month or m_year:
            if m_month:
                period = f"{m_month.group(2)}-{m_month.group(1)}"
                period_type, numbers_raw = "month", m_month.group(3)
            else:
                period = m_year.group(1)
                period_type, numbers_raw = "year", m_year.group(2)
            sacas_values = [_parse_sacas(v) for v in numbers_raw.split()]
            # KORREKTUR [25.08.2026]: dieselbe Logik wie oben — nur zu
            # WENIGE Werte sind gefaehrlich (Spaltenverschiebung), zu viele
            # sind der Normalfall (TOTAL-Spalte, kuenftige Perioden als 0).
            if len(sacas_values) < len(species_cols):
                msg = (
                    f"CECAFE-Tipo-Zeile mit ZU WENIGEN Spalten "
                    f"({len(sacas_values)} statt mindestens {len(species_cols)}): "
                    f"{line[:80]}"
                )
                logger.warning(f"[CECAFE] {msg}")
                log_error("trade_cecafe", "column_mismatch", msg, source_url)
                continue
            pending = []
            for species, sacas in zip(
                species_cols, sacas_values[: len(species_cols)], strict=True
            ):
                if not sacas:  # 0 oder unlesbar -> kein Record
                    continue
                pending.append(
                    CountryFlowRecord(
                        reporter_country="Brazil",
                        partner_country=DESTINATION_ALL,
                        flow="export",
                        # AENDERUNG [25.08.2026]: F-30 des Fix-Plans — Warennummer
                        # je Produktform statt pauschal '0901'. Loeslicher Kaffee
                        # (2101) und Roestkaffee (090121) mischten sich sonst
                        # unter die Comtrade-Rohkaffee-Referenz.
                        hs_code=HS_CODE_BY_SPECIES.get(species, HS_CODE_ROHKAFFEE),
                        period=period,
                        period_type=period_type,
                        species=species,
                        volume_kg=sacas * SACA_KG,
                        value_usd=None,
                    )
                )
            records.extend(pending)
            continue

        m_receita = _TIPO_RECEITA_RE.match(line)
        if m_receita and pending:
            money_values = [_parse_money_br(v) for v in m_receita.group(1).split()]
            # Zuordnung ueber die Art-Spalten (pending enthaelt nur Arten
            # mit Volumen > 0 — daher ueber species_cols indexieren)
            # Receita kann ebenfalls eine TOTAL-Spalte tragen; ueberzaehlige
            # Werte werden bewusst abgeschnitten, fehlende ergeben None.
            by_species = dict(zip(species_cols, money_values, strict=False))
            for rec in pending:
                rec.value_usd = by_species.get(rec.species)
            pending = []

    return records


def _parse_tipo_pdf(pdf_bytes: bytes, source_url: str) -> list[CountryFlowRecord]:
    """Extrahiert den Text eines Tipo-PDFs und parst ihn."""
    texts = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            texts.append(page.extract_text() or "")
    return _parse_tipo_text("\n".join(texts), source_url)


def fetch_flows(
    years: list[int],
    exporter_rows: list[dict] | None = None,
    progress_cb=None,
    cancel_check=None,
) -> ConnectorResult:
    """Laedt die oeffentlichen CECAFE-Zielland-PDFs (lfd. Jahr + Vorjahr).

    Returns:
        ConnectorResult mit country_flows (Monats-Granularitaet, Brasilien).
    """
    result = ConnectorResult()
    year_set = {str(y) for y in years}

    # AENDERUNG 10.06.2026: Zusaetzlich die Tipo-PDFs (Art-Aufteilung) laden
    pdf_jobs = [(url, _parse_destination_pdf) for url in CECAFE_PDF_URLS]
    pdf_jobs += [(url, _parse_tipo_pdf) for url in CECAFE_TIPO_PDF_URLS]

    # AENDERUNG [30.08.2026]: fetch_limited statt client.get + Nachpruefung.
    # Root Cause: resp.content lag bereits VOLLSTAENDIG im Speicher, bevor
    # die Groessengrenze geprueft wurde — der F-05-Schutz griff zu spaet.
    # fetch_limited streamt, bricht beim Ueberschreiten ab und prueft das
    # Ziel (SSRF, auch bei Redirects).
    for idx, (url, parser) in enumerate(pdf_jobs):
        if cancel_check and cancel_check():
            result.errors.append("Abgebrochen durch Benutzer")
            break
        try:
            pdf_bytes = fetch_limited(url, MAX_PDF_BYTES,
                                      timeout=REQUEST_TIMEOUT)
            records = parser(pdf_bytes, url)
            if not records:
                msg = f"CECAFE-PDF ohne parsebare Tabelle: {url}"
                logger.error(f"[CECAFE] {msg}")
                log_error("trade_cecafe", "parse", msg, url)
                result.errors.append(msg)
                continue
            # Nur angefragte Jahre uebernehmen
            records = [
                r for r in records if r.period.split("-")[0] in year_set
            ]
            result.country_flows.extend(records)
            result.source_urls.append(url)
            logger.info(f"[CECAFE] {url}: {len(records)} Records")
        except Exception as exc:
            msg = f"CECAFE {url}: {exc}"
            logger.error(f"[CECAFE] {msg}")
            log_error("trade_cecafe", "exception", msg, url)
            result.errors.append(msg)
        if progress_cb:
            progress_cb(
                {
                    "source": "cecafe",
                    "step": f"{idx + 1}/{len(pdf_jobs)} PDFs",
                    "records_fetched": len(result.country_flows),
                }
            )

    return result
