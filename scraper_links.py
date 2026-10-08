"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Grenzwerte des Roaster-Crawls und Bewertung gefundener Links —
              entscheidet, welche Seiten einer Domain ueberhaupt angefasst
              werden und in welcher Reihenfolge.
              Aus llm_scraper.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# llm_scraper.py lag bei 510 Zeilen. Die Linkbewertung ist reine Logik auf
# Zeichenketten, ohne Netz- oder Datenbankzugriff, und laesst sich damit
# einzeln pruefen — llm_scraper.py hatte bisher 0 % Testabdeckung, gerade
# weil alles am Crawl-Pfad hing.

import logging
import re
from urllib.parse import urlparse

from helpers import _url_path_is_pdf

logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────────────

MAX_HTML_PAGES_PER_DOMAIN = 15
MAX_PDFS_PER_DOMAIN = 10
# AENDERUNG [19.09.2026]: BH-03 — hoechstens so viele HTTP-Abrufe fuer die
# proaktive PDF-Suche je Domain (vorher: einer je passendem Link, ungedeckelt).
MAX_HTTP_DISCOVERY = 10
# Timeout auf 1800s — Domains mit vielen PDFs (avenir-kaffee.de)
# brauchen ~2-3 Min pro PDF fuer Vision-Extraktion, bei 10 PDFs = ~25 Min
DOMAIN_CRAWL_TIMEOUT = 1800      # 30 Min pro Domain
LINK_DISCOVERY_TIMEOUT = 60      # Link-Discovery ohne LLM

# "transparent" hinzugefuegt (z!=t Mismatch bei Pfaden)
RELEVANT_PATH_KEYWORDS = [
    "transparency", "sourcing", "green-coffee", "origin", "report", "traceability",
    "supply", "lot", "offering", "coffee", "farm", "producer", "importeur",
    "transparenz", "transparent", "herkunft", "angebot",
]

SKIP_PATH_PATTERNS = [
    "/collections/", "/products/", "/product/", "/product-category/", "/cart",
    "/checkout", "/shop/", "/store/", "/blogs/", "/blog/", "/news/", "/press/",
    "/faq", "/about-us", "/about/", "/contact", "/account", "/login", "/register",
    "/wishlist", "/pages/shipping", "/pages/returns", "/pages/privacy",
    "/subscription", "/gift-card", "/merch",
]

# AENDERUNG [25.08.2026]: Nur noch SPEZIFISCHE Stichworte heben ein Skip-Muster auf.
# Root Cause: Die Ausnahme "Relevanz schlaegt Skip" pruefte gegen die gesamte
# Liste RELEVANT_PATH_KEYWORDS — und die enthaelt "coffee". Auf der Website
# eines Kaffeeroesters steht "coffee" in nahezu jedem Pfad, womit ALLE 26
# Skip-Muster wirkungslos wurden.
# Gemessen am 25.08.2026 an libertybeanscoffee.com: der Crawl verbrauchte sein
# Seitenbudget auf vier /product/-Seiten, /my-account, /blog und
# /start-a-fundraiser und lieferte null Lots.
# Die Ausnahme selbst bleibt noetig — Transparenzberichte liegen haeufig unter
# /blog/ oder /news/. Sie darf aber nur greifen, wenn der Pfad ein Wort
# enthaelt, das auf einer Verkaufs- oder Kontoseite praktisch nie vorkommt.
SKIP_OVERRIDE_KEYWORDS = [
    "transparency", "transparenz", "transparent", "traceability",
    "sourcing", "herkunft", "report",
]
# Bewusst NICHT dabei: "green-coffee". Es benennt die Ware, nicht die
# Offenlegung, und traf im Test prompt /products/green-coffee-sampler — also
# genau die Sorte Verkaufsseite, die uebersprungen werden soll. Fuer die
# Bewertung zaehlt es weiterhin (RELEVANT_PATH_KEYWORDS).

# AENDERUNG [25.08.2026]: "lot" nur als eigenstaendiges Wort suchen.
# Mit drei Zeichen trifft es sonst mitten im Wort: /pilot-programm, /ballot,
# /culotte. Der Plural bleibt zugelassen — /our-lots ist ein echter Treffer.
# Die uebrigen Stichworte sind lang genug, dass Fehltreffer selten und harmlos
# sind; sie bleiben bewusst einfache Teilzeichenketten, damit Formen wie
# "farmers" oder "reports" weiterhin greifen.
_LOT_ALS_WORT = re.compile(r"(?<![a-z0-9])lots?(?![a-z0-9])")


def _skip_trifft(muster: str, pfad: str) -> bool:
    """Prueft ein Skip-Muster gegen einen Pfad.

    AENDERUNG [25.08.2026]: Muster mit abschliessendem Schraegstrich treffen
    jetzt auch den blanken Pfad.
    Root Cause: Die Muster "/blog/" und "/shop/" verglichen als reine
    Teilzeichenkette und verfehlten damit "/blog" und "/shop" ohne
    Schraegstrich — genau die Uebersichtsseiten, die am haeufigsten verlinkt
    sind. Im Lauf vom 25.08.2026 wurden beide gecrawlt und lieferten null Lots.
    """
    if muster in pfad:
        return True
    return muster.endswith("/") and pfad == muster.rstrip("/")


def _stichwort_trifft(stichwort: str, text: str) -> bool:
    """Prueft ein Relevanz-Stichwort gegen einen Text."""
    if stichwort == "lot":
        return bool(_LOT_ALS_WORT.search(text))
    return stichwort in text


def _pfad_von(href: str) -> str:
    """Liefert Pfad und Query einer URL in Kleinschreibung, OHNE den Host.

    AENDERUNG [25.08.2026]: Root Cause der wirkungslosen Priorisierung.
    _score_link bewertete die vollstaendige URL. Enthaelt der Domainname
    selbst ein Stichwort — bei libertybeanscoffee.com das Wort "coffee" —,
    bekommt JEDE Seite dieser Domain dieselben Punkte, auch /cart und
    /impressum. Gemessen: 13 gecrawlte Seiten, alle mit Score 10, die
    Reihenfolge war damit Zufall. Der Host ist ueber den ganzen Crawl konstant
    und sagt nichts darueber aus, welche Unterseite die bessere ist.
    """
    zerlegt = urlparse(href)
    return f"{zerlegt.path}?{zerlegt.query}".lower() if zerlegt.query         else zerlegt.path.lower()


# ── Link filtering ───────────────────────────────────────────────────────────

def _is_relevant_link(href: str, base_domain: str) -> bool:
    """Check if an internal link is worth crawling for lot data."""
    if not href:
        return False

    parsed = urlparse(href)
    if parsed.scheme and parsed.scheme not in ("http", "https"):  # mailto/tel raus
        return False
    path = parsed.path.lower()

    link_domain = parsed.netloc.lower().replace("www.", "")
    if link_domain and link_domain != base_domain:
        return False

    # Skip-Muster, aber ein SPEZIFISCHES Relevanz-Stichwort hebt sie auf.
    # Bewusst nicht die vollstaendige Stichwortliste (siehe
    # SKIP_OVERRIDE_KEYWORDS): "coffee" allein machte alle Skip-Muster
    # wirkungslos.
    is_skippable = any(_skip_trifft(skip, path) for skip in SKIP_PATH_PATTERNS)
    if is_skippable and not any(
        _stichwort_trifft(kw, path) for kw in SKIP_OVERRIDE_KEYWORDS
    ):
        return False

    if path.endswith((".jpg", ".jpeg", ".png", ".gif", ".svg", ".css", ".js",
                      ".ico", ".webp", ".mp3", ".mp4", ".zip")):
        return False

    return True


def _score_link(href: str, text: str = "", context: str = "") -> int:
    """Bewertet einen Link nach Relevanz fuer Lot-Daten. Hoeher = relevanter.

    Bewertet werden Pfad, Linktext und Umgebungstext — NICHT der Host.
    Begruendung siehe _pfad_von.
    """
    # AENDERUNG [25.08.2026]: _pfad_von statt der vollstaendigen URL.
    bewertbar = f"{_pfad_von(href)} {text} {context}".lower()
    score = 0
    for keyword in RELEVANT_PATH_KEYWORDS:
        if _stichwort_trifft(keyword, bewertbar):
            score += 10
    # Die PDF-Pruefung braucht die vollstaendige URL (Endung bzw. Query).
    if _url_path_is_pdf(href):
        score += 15
    if re.search(r'transparen', bewertbar):
        score += 20
    if re.search(r'20[1-3]\d', bewertbar):
        score += 5

    return score

