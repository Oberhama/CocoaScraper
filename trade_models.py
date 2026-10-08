"""
Author: rahn
Datum: 10.06.2026
Version: 1.2
Beschreibung: Pydantic-Modelle und Konstanten fuer das Trade-Data-Enrichment
              (Exporter/Trader-Handelsdaten). Definiert den Konnektor-Vertrag:
              jede trade_<quelle>.py liefert Records dieser Typen, die von
              trade_persistence.py idempotent upserted werden.
"""
# AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 1

import re
from typing import Literal, get_args

from pydantic import BaseModel, Field

from constants import SACK_KG
from helpers import normalize_country

# Umrechnung US-Pfund -> Kilogramm (ICO-Preise sind in US-Cents/lb notiert)
LB_TO_KG = 0.453592

# Umrechnung Saca (brasilianischer Kaffeesack) -> Kilogramm (CECAFE-Rankings)
# AENDERUNG [25.08.2026]: F-51 — Alias auf die SSOT in constants.py.
# Der sprechende Name bleibt fuer den Quellkontext erhalten, der WERT wird
# nicht mehr dupliziert.
SACA_KG = SACK_KG

# Konvention: destination_country fuer Gesamtexporte ohne Zielaufteilung
DESTINATION_ALL = "ALL"

# AENDERUNG [19.09.2026]: BH-38 des Fix-Plans vom 19.09.2026.
# Root Cause: Ein leeres Ziel wurde in der nach Zielland aufgeschluesselten
# Trase-Quelle zu 'ALL' — derselbe Marker wie "Gesamtexport". Eine Zeile ohne
# bekanntes Ziel ist aber TEIL der Aufschluesselung. Und "Unknown Country"
# wurde als Land gespeichert, weil die Platzhalterpruefung nur exakte Tokens
# kannte. Jetzt gibt es einen eigenen Marker und eine Pruefung fuer beide
# Quellen.
DESTINATION_UNKNOWN = "UNKNOWN"
_ZIEL_PLATZHALTER = re.compile(
    r"^\W*$|\b(unknown|unbekannt|not specified|unspecified|n/?a|others?|"
    r"various|diverse|none|null)\b", re.IGNORECASE)


def normalisiere_ziel(roh: str | None, ohne_angabe: str) -> str:
    """Zielland normalisieren; Platzhalter und leere Werte -> ohne_angabe.

    Args:
        roh: Zielangabe der Quelle.
        ohne_angabe: DESTINATION_UNKNOWN fuer aufgeschluesselte Quellen,
            DESTINATION_ALL, wenn eine fehlende Angabe "Gesamtexport" heisst.
    """
    if not roh or _ZIEL_PLATZHALTER.search(roh):
        return ohne_angabe
    return normalize_country(roh) or ohne_angabe


# AENDERUNG [25.08.2026]: F-30 des Fix-Plans — Warennummer je Produktform.
# Root Cause: Der Tipo-Parser speicherte ALLE Kategorien unter hs_code '0901'
# (dem Default des Modells), auch SOLUVEL (loeslicher Kaffee) und TORRADO
# (Roestkaffee). Loeslicher Kaffee ist HS 2101 (Unterposition 2101.11),
# Roestkaffee HS 0901.21 — diese Records mischten sich damit unbemerkt unter
# die Comtrade-Rohkaffee-Referenz, die ebenfalls '0901' fuehrt.
# AENDERUNG [30.08.2026]: Der Wert '2101' bleibt BEWUSST 4-stellig (Position,
# nicht Unterposition wie '090121'): hs_code ist Teil des UPSERT-Keys von
# country_trade_flow — eine Wertaenderung wuerde bestehende Zeilen unter
# neuem Key duplizieren statt sie fortzuschreiben.
HS_CODE_BY_SPECIES = {
    "Soluble": "2101",      # loeslicher Kaffee / Extrakte
    "Roasted": "090121",    # geroesteter Kaffee
    "Arabica": "0901",
    "Robusta": "0901",
}
HS_CODE_ROHKAFFEE = "0901"

# Konvention fuer Auswertungen: partner_country == DESTINATION_ALL bedeutet
# "Gesamtexport ohne Zielaufteilung". Solche Zeilen duerfen NIE zusammen mit
# den nach Zielland aufgeschluesselten Zeilen summiert werden — die Summe
# waere dann doppelt. Jede Auswertung muss entweder auf
# partner_country <> 'ALL' filtern oder ausschliesslich 'ALL' verwenden.

# Gueltige Quellen fuer exporter_trade_flow (muss zum CHECK-Constraint passen)
# AENDERUNG 10.06.2026: 'ucda' ergaenzt (UCDA-Uganda Foreign-Buyer-Reports)
# AENDERUNG [30.08.2026]: SSOT statt vier paralleler Listen. Vorher standen
# dieselben Quellen hier, als Literal in TradeFlowRecord.source, im CHECK von
# db_schema.py und in db_migrations_trade.py — und FLOW_SOURCES selbst hatte
# null Verwender. Jetzt speist das Literal beide Python-Sichten; die
# DDL-Strings bleiben wortgleich (Migrationen sind historisch eingefroren),
# ein Konsistenztest in tests/test_projektregeln.py haelt sie dagegen.
FlowSource = Literal["trase", "cecafe", "llm", "ucda"]
FLOW_SOURCES = get_args(FlowSource)

# AENDERUNG [30.08.2026]: Plausibilitaetsband fuer LLM-extrahierte Flows.
# Realfall: eine News-Meldung ergab 3 Mrd. kg fuer eine ECOM-Tochter — geheilt
# wurde bisher nur die ANZEIGE (routes_trade.volume_by_source), die Aufnahme
# nicht. Brasiliens GESAMTexport (alle Exporteure zusammen) liegt bei rund
# 2,4 Mrd kg/Jahr; kein einzelner Handelsstrom eines Exporteurs erreicht
# 1 Mrd kg. Werte darueber werden MIT GRUND verworfen, nie stillschweigend
# gekappt (CLAUDE.md: keine versteckten Fallback-Werte).
MAX_PLAUSIBLE_FLOW_KG = 1_000_000_000

# AENDERUNG 10.06.2026: Kaffee-Art (Arabica/Robusta) in den Flow-Tabellen.
# Konvention: species '' = von der Quelle nicht angegeben (Teil des UPSERT-Keys).
# Fachliche Ableitung nach Ursprungsland — NUR wo eindeutig: Kolumbien
# exportiert ausschliesslich Arabica. Abgeleitete Werte werden im
# source_detail der Records gekennzeichnet (keine stille Anreicherung).
DERIVED_SPECIES_BY_ORIGIN = {"Colombia": "Arabica"}
DERIVED_SPECIES_NOTE = "Art abgeleitet: {origin} exportiert ausschliesslich {species}"

# ICO-Indikatorgruppen -> Art (Colombian/Other Milds und Brazilian Naturals
# sind Arabica-Gruppen, Robustas ist Robusta; composite mischt beide).
SPECIES_BY_ICO_INDICATOR = {
    "colombian_milds": "Arabica",
    "other_milds": "Arabica",
    "brazilian_naturals": "Arabica",
    "robustas": "Robusta",
    "composite": "",
}


class TradeFlowRecord(BaseModel):
    """Ein exporter-attribuierter Handelsstrom (Ziel: exporter_trade_flow).

    Konventionen:
    - origin_region '' = nicht spezifiziert (Teil des UPSERT-Keys)
    - destination_country 'ALL' = Gesamtexport ohne Zielaufteilung
    """

    exporter_name_source: str | None = None
    source: FlowSource
    origin_country: str
    origin_region: str = ""
    destination_country: str
    period: str  # 'YYYY' oder 'YYYY-MM'
    period_type: Literal["year", "month"]
    # AENDERUNG 10.06.2026: Kaffee-Art ('' = nicht angegeben, Teil des Keys)
    species: str = ""
    volume_kg: float | None = None
    value_usd: float | None = None
    source_url: str | None = None
    source_detail: str | None = None


class CountryFlowRecord(BaseModel):
    """Land-Referenzstrom aus Comtrade/CECAFE (Ziel: country_trade_flow)."""

    reporter_country: str
    partner_country: str
    flow: Literal["export", "import"]
    hs_code: str = HS_CODE_ROHKAFFEE
    period: str
    period_type: Literal["year", "month"]
    # AENDERUNG 10.06.2026: Kaffee-Art ('' = nicht angegeben, Teil des Keys);
    # CECAFE-Tipo-Berichte liefern Arabica/Robusta/Soluble/Roasted je Monat.
    species: str = ""
    volume_kg: float | None = None
    value_usd: float | None = None


class IcoPriceRecord(BaseModel):
    """ICO-Indikatorpreis-Monatsmittel (Ziel: ico_indicator_price)."""

    indicator: Literal[
        "composite",
        "colombian_milds",
        "other_milds",
        "brazilian_naturals",
        "robustas",
    ]
    period: str  # 'YYYY-MM'
    price_us_cents_lb: float
    source_url: str | None = None


class ExporterMatch(BaseModel):
    """Ergebnis der Namensaufloesung Quelle -> exporter_mapping."""

    exporter_group: str  # parent_importer
    mapping_id: int | None = None
    method: Literal["exact", "alias", "fuzzy", "manual"]
    score: float  # 0-100


class ConnectorResult(BaseModel):
    """Rueckgabe eines Quell-Konnektors.

    Konnektor-Vertrag: jede trade_<quelle>.py exportiert
        fetch_flows(years, exporter_rows, progress_cb=None, cancel_check=None)
            -> ConnectorResult
    Nur die zur Quelle passenden Listen sind gefuellt; errors enthaelt
    menschenlesbare Fehlermeldungen (zusaetzlich via log_error persistiert).
    """

    flows: list[TradeFlowRecord] = Field(default_factory=list)
    country_flows: list[CountryFlowRecord] = Field(default_factory=list)
    ico_prices: list[IcoPriceRecord] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    source_urls: list[str] = Field(default_factory=list)
    unmatched_exporters: list[str] = Field(default_factory=list)


def derive_price_usd_per_kg(
    value_usd: float | None, volume_kg: float | None
) -> float | None:
    """Leitet den impliziten Preis USD/kg ab.

    Nur wenn beide Werte vorhanden und volume_kg > 0 — kein Fallback-Wert.
    """
    try:
        if value_usd is None or volume_kg is None or volume_kg <= 0:
            return None
        return round(value_usd / volume_kg, 4)
    except (TypeError, ZeroDivisionError):
        return None


def cents_lb_to_usd_kg(price_us_cents_lb: float) -> float:
    """Rechnet US-Cents/lb in USD/kg um (ICO-Notierung)."""
    return round(price_us_cents_lb / 100.0 / LB_TO_KG, 4)
