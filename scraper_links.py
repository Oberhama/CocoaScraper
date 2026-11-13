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

MAX_HTML_PAGES_PER_DOMAIN = 8
MAX_PDFS_PER_DOMAIN = 5
# AENDERUNG [19.09.2026]: BH-03 — hoechstens so viele HTTP-Abrufe fuer die
# proaktive PDF-Suche je Domain (vorher: einer je passendem Link, ungedeckelt).
MAX_HTTP_DISCOVERY = 5
DOMAIN_CRAWL_TIMEOUT = 900       # 15 Min pro Domain
LINK_DISCOVERY_TIMEOUT = 60      # Link-Discovery ohne LLM

# Kakao-Berichtsseiten priorisieren und generische Produktseiten aussortieren.
# AENDERUNG [02.11.2026]: Test 2 — Hersteller berichten Prozentwerte und
# Kennzahlen in Nachhaltigkeitsseiten und -berichten (DE/EN/FR/IT). Das
# Stichwort "lot" entfaellt, da keine Lots mehr gesucht werden.
RELEVANT_PATH_KEYWORDS = [
    "cocoa", "cacao", "kakao", "cacau", "sourcing", "origin", "report",
    "traceability", "supply", "farm", "farmer", "producer", "transparency",
    "sustainability", "sustainable", "bean", "deforestation", "cooperative",
    "procurement", "responsib", "impact", "csr", "esg", "certif", "fairtrade",
    "rainforest",
    "lieferkette", "herkunft", "nachhaltig", "transparenz", "bericht",
    "verantwortung", "zertifiz", "beschaffung", "geschaeftsbericht",
    "approvisionnement", "durabilite", "durable", "rapport", "responsabilite",
    "sostenibil", "rapporto", "approvvigionamento", "origen",
    "abastecimiento",
]
MIN_RELEVANCE_SCORE = 10

SKIP_PATH_PATTERNS = [
    "/collections/", "/products/", "/product/", "/product-category/", "/cart",
    "/checkout", "/shop/", "/store/", "/blogs/", "/blog/", "/news/", "/press/",
    "/faq", "/about-us", "/about/", "/contact", "/account", "/login", "/register",
    "/wishlist", "/pages/shipping", "/pages/returns", "/pages/privacy",
    "/subscription", "/gift-card", "/merch",
]

# Nur konkrete Beschaffungs- und Berichtsbegriffe heben Shop-Skip-Muster auf.
SKIP_OVERRIDE_KEYWORDS = [
    "sourcing", "transparency", "transparenz", "traceability",
    "herkunft", "report", "sustainability",
    "nachhaltig", "bericht", "approvisionnement", "durabilite", "rapport",
    "sostenibil",
]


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
    """Prueft ein Relevanz-Stichwort gegen einen Text.

    Die Stichworte sind einfache Teilzeichenketten, damit Formen wie
    "farmers" oder "reports" weiterhin greifen.
    """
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
    # Bewusst nur konkrete Cocoa-Begriffe siehe SKIP_OVERRIDE_KEYWORDS.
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
    # PDFs erhalten nur einen kleinen Zusatzscore; beliebige PDFs gelangen
    # damit nicht allein durch ihr Dateiformat in die Crawl-Queue.
    if _url_path_is_pdf(href):
        score += 5
    if re.search(r'transparen', bewertbar):
        score += 20
    if re.search(r'20[1-3]\d', bewertbar):
        score += 5

    return score
