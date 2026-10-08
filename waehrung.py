"""
Author: rahn
Datum: 19.09.2026
Version: 1.0
Beschreibung: Waehrung von Lot-Preisen erkennen und mit dem EZB-Jahreskurs nach
              USD umrechnen (price_fob ist in clean immer USD/kg).
"""
# AENDERUNG [19.09.2026]: Neue Datei — BH-21 des Fix-Plans vom 19.09.2026.
# Root Cause: Der Extraktions-Prompt sagte "If prices are listed in EUR, note
# them as-is (we'll handle conversion later)" — eine Umrechnung gab es
# nirgends, und die Waehrung wurde nicht gespeichert. Ein deutscher Bericht
# mit 8,50 EUR/kg landete als 8.5 und wurde als USD ausgewertet.
#
# Quelle der Kurse: EZB, Statistical Data Warehouse, Reihe EXR/A.<CUR>.EUR.SP00.A
# (Jahresdurchschnitt der Referenzkurse, Einheit <CUR> je 1 EUR), abgerufen am
# 19.09.2026 ueber data-api.ecb.europa.eu, auf vier Nachkommastellen gerundet.
# Nachtragen: jaehrlich, sobald die EZB den Jahresdurchschnitt veroeffentlicht.

import logging
import re

logger = logging.getLogger(__name__)

EZB_JAHRESKURSE_JE_EUR: dict[str, dict[int, float]] = {
    "USD": {2014: 1.3285, 2015: 1.1095, 2016: 1.1069, 2017: 1.1297, 2018: 1.1810,
            2019: 1.1195, 2020: 1.1422, 2021: 1.1827, 2022: 1.0530, 2023: 1.0813,
            2024: 1.0824, 2025: 1.1300},
    "GBP": {2014: 0.8061, 2015: 0.7258, 2016: 0.8195, 2017: 0.8767, 2018: 0.8847,
            2019: 0.8778, 2020: 0.8897, 2021: 0.8596, 2022: 0.8528, 2023: 0.8698,
            2024: 0.8466, 2025: 0.8568},
    "CHF": {2014: 1.2146, 2015: 1.0679, 2016: 1.0902, 2017: 1.1117, 2018: 1.1550,
            2019: 1.1124, 2020: 1.0705, 2021: 1.0811, 2022: 1.0047, 2023: 0.9718,
            2024: 0.9526, 2025: 0.9370},
    "NOK": {2014: 8.3544, 2015: 8.9496, 2016: 9.2906, 2017: 9.3270, 2018: 9.5975,
            2019: 9.8511, 2020: 10.7228, 2021: 10.1633, 2022: 10.1026, 2023: 11.4248,
            2024: 11.6290, 2025: 11.7173},
    "SEK": {2014: 9.0985, 2015: 9.3535, 2016: 9.4689, 2017: 9.6351, 2018: 10.2583,
            2019: 10.5891, 2020: 10.4848, 2021: 10.1465, 2022: 10.6296, 2023: 11.4788,
            2024: 11.4325, 2025: 11.0663},
    "DKK": {2014: 7.4548, 2015: 7.4587, 2016: 7.4452, 2017: 7.4386, 2018: 7.4532,
            2019: 7.4661, 2020: 7.4542, 2021: 7.4370, 2022: 7.4396, 2023: 7.4509,
            2024: 7.4589, 2025: 7.4634},
}

# Schreibweisen, die in Berichten und Modellantworten vorkommen. "kr" fehlt
# bewusst: es kann NOK, SEK oder DKK sein.
_WAEHRUNGSZEICHEN = (
    (re.compile(r"us\s?\$|\busd\b|us dollar", re.I), "USD"),
    (re.compile(r"€|\beur\b|\beuro", re.I), "EUR"),
    (re.compile(r"£|\bgbp\b", re.I), "GBP"),
    (re.compile(r"\bchf\b|\bsfr\b", re.I), "CHF"),
    (re.compile(r"\bnok\b", re.I), "NOK"),
    (re.compile(r"\bsek\b", re.I), "SEK"),
    (re.compile(r"\bdkk\b", re.I), "DKK"),
    (re.compile(r"\bbrl\b|r\$", re.I), "BRL"),
    (re.compile(r"\$", re.I), "USD"),
)


def normalisiere_waehrung(text: str | None) -> str | None:
    """ISO-Code aus einer Waehrungsangabe ("€", "Euro", "US$"), sonst None."""
    if not text or not str(text).strip():
        return None
    for muster, code in _WAEHRUNGSZEICHEN:
        if muster.search(str(text)):
            return code
    kandidat = str(text).strip().upper()
    return kandidat if re.fullmatch(r"[A-Z]{3}", kandidat) else None


def _usd_je_einheit(code: str, jahr: int) -> float | None:
    """USD je Einheit der Waehrung im Jahr (Kreuzkurs ueber EUR)."""
    usd = EZB_JAHRESKURSE_JE_EUR["USD"].get(jahr)
    if usd is None:
        return None
    if code == "EUR":
        return usd
    fremd = EZB_JAHRESKURSE_JE_EUR.get(code, {}).get(jahr)
    return usd / fremd if fremd else None


def in_usd(betrag: float | None, waehrung: str | None,
           jahr: int | None) -> tuple[float | None, str | None]:
    """Rechnet einen Preis nach USD um.

    Returns:
        (Betrag in USD, Flag oder None). Ohne Waehrung oder in USD bleibt der
        Betrag unveraendert und ohne Flag (bisheriges Verhalten: USD).
        Unbekannte Waehrung oder fehlendes Jahr: Betrag unveraendert, Flag
        price_currency_unconverted — kein geratener Kurs.
    """
    if betrag is None or not waehrung or waehrung == "USD":
        return betrag, None
    if jahr is None:
        return betrag, f"price_currency_unconverted:{waehrung}:ohne_jahr"
    if waehrung != "EUR" and waehrung not in EZB_JAHRESKURSE_JE_EUR:
        return betrag, f"price_currency_unconverted:{waehrung}"

    kursjahr = int(jahr)
    kurs = _usd_je_einheit(waehrung, kursjahr)
    zusatz = ""
    if kurs is None:
        # FALLBACK: Fuer das laufende Jahr gibt es noch keinen EZB-
        # Jahresdurchschnitt. Genommen wird das juengste Jahr davor —
        # ausgewiesen im Flag (":kurs_<jahr>"), nie still.
        frueher = [j for j in EZB_JAHRESKURSE_JE_EUR["USD"] if j < kursjahr]
        if not frueher:
            return betrag, f"price_currency_unconverted:{waehrung}:kein_kurs_{kursjahr}"
        kursjahr = max(frueher)
        kurs = _usd_je_einheit(waehrung, kursjahr)
        zusatz = f":kurs_{kursjahr}"
        if kurs is None:
            return betrag, f"price_currency_unconverted:{waehrung}"
    return round(betrag * kurs, 4), f"price_converted:{waehrung}@{kurs:.4f}{zusatz}"
