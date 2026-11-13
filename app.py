"""
Author: rahn
Datum: 07.03.2026
Version: 2.0
Beschreibung: CSCTS FastAPI Backend — App-Definition, Router-Includes, Settings,
              Reset und Dashboard-Stats. Duenne Orchestrierungsschicht.
"""
# Refactoring Phasen 6-8 — von 1716 auf ~220 Zeilen reduziert
# Routes extrahiert nach routes_domain.py, routes_pipeline.py, routes_data.py

# Windows stdout/stderr auf UTF-8 umstellen
# crawl4ai nutzt rich-Console mit Unicode-Zeichen (U+2139, U+2192) die cp1252 nicht darstellen kann.
# Ohne diesen Fix bricht crawler.arun() auf Windows mit UnicodeEncodeError ab.
import sys
import os

# NO_COLOR deaktiviert rich's LegacyWindowsTerm-Renderer.
# Ohne dies crasht crawl4ai mit OSError [Errno 22] wenn rich versucht,
# styled Output ueber Win32-Console-APIs zu schreiben (flush() auf ungueltigem Handle).
# Muss VOR allen crawl4ai/rich-Imports stehen.
os.environ["NO_COLOR"] = "1"

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Logging-Konfiguration — QueueHandler verhindert dass cmd-Window stdout-Buffer
# den Haupt-Event-Loop blockiert (Windows Backpressure-Problem bei hohem Log-Volumen).
# AENDERUNG 04.05.2026: Non-blocking Logging via QueueHandler + RotatingFileHandler
import logging
import atexit
import queue
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler

_log_queue: queue.Queue = queue.Queue(-1)

_stream_handler = logging.StreamHandler()
_stream_handler.setFormatter(
    logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s", "%H:%M:%S")
)
_log_file = os.path.join(os.path.dirname(__file__), "data", "server.log")
os.makedirs(os.path.dirname(_log_file), exist_ok=True)
_file_handler = RotatingFileHandler(
    _log_file, maxBytes=10_000_000, backupCount=3, encoding="utf-8"
)
_file_handler.setFormatter(
    logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
)
_listener = QueueListener(
    _log_queue, _stream_handler, _file_handler, respect_handler_level=True
)
_listener.start()
atexit.register(_listener.stop)

logging.basicConfig(level=logging.INFO, handlers=[QueueHandler(_log_queue)])

from contextlib import asynccontextmanager
from urllib.parse import urlparse

from dotenv import load_dotenv

load_dotenv()
# AENDERUNG [22.10.2026]: Keys liegen lokal in api_keys.env statt .env
load_dotenv("api_keys.env")

from fastapi import FastAPI, Request
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, field_validator

from database import init_db, get_db, mark_jobs_abandoned

from helpers import log_audit, safe_table
from cocoa_profile_fields import COCOA_PROFILE_CONTENT_WHERE_SQL

# AENDERUNG 10.06.2026: routes_pipeline aufgeteilt (500-Zeilen-Regel) —
# Jobs in routes_pipeline_jobs, Extraktion in routes_extract
from routes_domain import router as domain_router
from routes_domain_review import (
    router as domain_review_router,
    clear_review_jobs_cache,
)
from routes_pipeline import router as pipeline_router, beende_laufende_jobs
from routes_pipeline_jobs import (
    router as pipeline_jobs_router,
    clear_crawl_jobs_cache,
)
from routes_extract import router as extract_router
from frontend_assembly import baue_index_html
from routes_data import router as data_router
from routes_settings import router as settings_router
from routes_exporters import router as exporters_router
from routes_normalize import router as normalize_router
from routes_validation import router as validation_router
from routes_gapfill import router as gapfill_router
# AENDERUNG 10.06.2026: Export-Router wurde beim Auslagern nach routes_export.py
# nie eingebunden -> CSV/SQLite-Export war tot (404). Hier nachgezogen.
from routes_export import router as export_router
# AENDERUNG 10.06.2026: Trade-Data-Enrichment fuer Exporter/Trader
from routes_trade import router as trade_router
from routes_trade_jobs import (
    router as trade_jobs_router,
    clear_trade_jobs_cache,
)


STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
EXPORT_DIR = os.path.join(os.path.dirname(__file__), "data", "exports")


@asynccontextmanager
async def lifespan(app):
    init_db()
    os.makedirs(EXPORT_DIR, exist_ok=True)

    from fingerprint_mapping import seed_exporter_mappings

    with get_db() as conn:
        seed_exporter_mappings(conn)
        abandoned = mark_jobs_abandoned(conn)
        if abandoned:
            log_audit(
                "startup",
                f"{abandoned} laufende Jobs als 'error' markiert (Server-Restart)",
                conn=conn,
            )
    yield


app = FastAPI(
    title="CSCTS - Cocoa Supply Chain Traceability System", lifespan=lifespan
)


# ── CSRF-Schutz: Origin-Pruefung fuer zustandsaendernde Requests ─────────────
# AENDERUNG [25.08.2026]: F-01 des Fix-Plans.
# Root Cause: Die Anwendung besass keinerlei Origin-Pruefung. Da weder
# /api/reset noch /api/pipeline/rescrape einen Body verlangten, genuegte ein
# automatisch abgeschicktes Formular auf einer beliebigen Fremdseite, die der
# Nutzer nebenbei geoeffnet hatte, um die Datenbank zu leeren.
# Bewusste Entscheidung gegen CSRF-Token: die Origin-Pruefung deckt denselben
# Angriff ab, ohne alle elf JS-Module anzufassen. Fehlt der Origin-Header
# vollstaendig, wird durchgelassen — das sind Nicht-Browser-Clients (curl,
# TestClient), die kein CSRF-Vektor sind, weil sie keine fremden Cookies
# mitsenden.
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# AENDERUNG [19.09.2026]: BH-02 des Fix-Plans vom 19.09.2026 — die einzigen
# Namen, unter denen die lokal gebundene App (127.0.0.1:8008) erreichbar ist.
ERLAUBTE_HOSTS = frozenset({"127.0.0.1", "localhost"})
_ALLOWED_FETCH_SITES = frozenset({"same-origin", "same-site", "none"})


def _fremder_origin(request: Request) -> str | None:
    """Prueft einen zustandsaendernden Request auf fremde Herkunft.

    Returns:
        Klartext-Grund bei Ablehnung, sonst None.
    """
    fetch_site = (request.headers.get("sec-fetch-site") or "").lower()
    if fetch_site and fetch_site not in _ALLOWED_FETCH_SITES:
        return f"Sec-Fetch-Site: {fetch_site}"

    origin = request.headers.get("origin")
    if not origin:
        return None
    try:
        origin_host = urlparse(origin).netloc.lower()
    except ValueError:
        return f"Origin nicht parsebar: {origin[:100]}"
    if not origin_host:
        return f"Origin ohne Host: {origin[:100]}"
    # AENDERUNG [19.09.2026]: BH-02 — gegen die feste Liste pruefen statt
    # gegen den Host-Header. Beide bestimmt der Angreifer: nach einem
    # DNS-Rebinding von evil.tld auf 127.0.0.1 galt Host = Origin = evil.tld.
    if (urlparse(origin).hostname or "").lower() not in ERLAUBTE_HOSTS:
        return f"Origin: {origin[:100]}"
    return None


@app.middleware("http")
async def pruefe_request_origin(request: Request, call_next):
    if request.method not in _SAFE_METHODS:
        grund = _fremder_origin(request)
        if grund:
            logging.getLogger(__name__).warning(
                "Zustandsaendernder Request abgelehnt (%s %s) — %s",
                request.method, request.url.path, grund,
            )
            return JSONResponse(
                status_code=403,
                content={"error": "Anfrage von fremder Herkunft abgelehnt."},
            )
    return await call_next(request)


# AENDERUNG [19.09.2026]: BH-02 — Host-Allowlist als aeusserste Schicht.
# Root Cause: DNS-Rebinding. Eine Seite auf evil.tld, deren DNS-Eintrag auf
# 127.0.0.1 umgebogen wird, spricht die App mit Host: evil.tld an. Die
# Origin-Pruefung liess das durch (Origin = Host), und GET-Endpunkte wie
# /api/export/sqlite prueften gar nichts. Nach add_middleware registriert
# und damit ausserhalb der Origin-Pruefung: fremde Hosts erreichen keine
# Route und keine weitere Middleware.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=sorted(ERLAUBTE_HOSTS))


# ── Router includes ─────────────────────────────────────────────────────────

app.include_router(domain_router)
app.include_router(domain_review_router)
app.include_router(pipeline_router)
app.include_router(pipeline_jobs_router)
app.include_router(extract_router)
app.include_router(data_router)
app.include_router(settings_router)
app.include_router(exporters_router)
app.include_router(normalize_router)
app.include_router(validation_router)
app.include_router(gapfill_router)
app.include_router(export_router)
# AENDERUNG 10.06.2026: Trade-Data-Enrichment-Router
app.include_router(trade_router)
app.include_router(trade_jobs_router)


# ══════════════════════════════════════════════════════════════════════════════
# Dashboard Stats
# ══════════════════════════════════════════════════════════════════════════════


@app.get("/api/stats")
def get_stats():
    with get_db() as conn:
        stats = {}
        for table in [
            "chocolate_producer_domains",
            "roaster_lot_raw",
            "roaster_lot_clean",
            "importer_lot_raw",
            "importer_lot_clean",
            "lot_match",
            "error_log",
        ]:
            row = conn.execute(
                f"SELECT COUNT(*) as cnt FROM {safe_table(table)}"
            ).fetchone()
            stats[table] = row["cnt"]

        for stage, table in (
            ("raw", "roaster_lot_raw"),
            ("clean", "roaster_lot_clean"),
        ):
            row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM {table} "
                f"WHERE ({COCOA_PROFILE_CONTENT_WHERE_SQL})"
            ).fetchone()
            stats[f"cocoa_sourcing_{stage}"] = row["cnt"]

        # Confidence breakdown
        for level in ["high", "medium", "low"]:
            row = conn.execute(
                "SELECT COUNT(*) as cnt FROM lot_match WHERE confidence_level = ?",
                (level,),
            ).fetchone()
            stats[f"match_{level}"] = row["cnt"]

        # Crawled counts
        row = conn.execute(
            "SELECT COUNT(*) as cnt FROM chocolate_producer_domains WHERE crawled = 1"
        ).fetchone()
        stats["chocolate_producer_domains_crawled"] = row["cnt"]

        # Recent errors (last 24h)
        row = conn.execute(
            "SELECT COUNT(*) as cnt FROM error_log WHERE timestamp >= datetime('now', '-1 day')"
        ).fetchone()
        stats["errors_24h"] = row["cnt"]

    return stats


# ── Reset endpoint (for development) ────────────────────────────────────────


# AENDERUNG [25.08.2026]: F-01 des Fix-Plans — /api/reset verlangt einen
# expliziten Bestaetigungs-Body. Ein bodyloser POST loeschte bisher 15 Tabellen;
# der Endpoint ist im Frontend nirgends verlinkt und wird nur manuell gebraucht.
class ResetConfirm(BaseModel):
    confirm: str

    @field_validator("confirm")
    @classmethod
    def pruefe_bestaetigung(cls, wert: str) -> str:
        if wert != "RESET":
            raise ValueError("confirm muss exakt 'RESET' lauten")
        return wert


@app.post("/api/reset")
def reset_database(body: ResetConfirm):
    """Reset all data (development only). Verlangt {"confirm": "RESET"}."""
    tables = [
        "background_jobs",
        "lot_match",
        "roaster_lot_clean",
        "importer_lot_clean",
        "roaster_lot_raw",
        "importer_lot_raw",
        "roaster_domains",
        "chocolate_producer_domains",
        "importer_domains",
        "error_log",
        "audit_log",
        # AENDERUNG 10.06.2026: Trade-Data-Enrichment-Tabellen
        "exporter_trade_flow",
        "country_trade_flow",
        "ico_indicator_price",
        "exporter_profile",
        "exporter_report",
    ]
    # AENDERUNG [25.08.2026]: F-18 des Fix-Plans — laufenden Jobs zuerst den
    # Abbruch signalisieren. Vorher leerte der Reset nur die Caches; die
    # Threads liefen weiter, schrieben in die gerade geleerte Datenbank und
    # setzten Domains auf crawled=1. Zusammen mit dem Guard in cancel_check
    # (fehlender Job => True) beenden sie sich jetzt am naechsten Pruefpunkt.
    # AENDERUNG [19.09.2026]: BH-23 — gemeinsame Funktion mit dem Nachscrapen
    abgebrochen = beende_laufende_jobs()
    noch_laufend = sum(abgebrochen.values())

    deleted = {}
    with get_db() as conn:
        # AENDERUNG [25.08.2026]: F-54 des Fix-Plans — defer_foreign_keys statt
        # foreign_keys=OFF/ON.
        # Root Cause: SQLite ignoriert PRAGMA foreign_keys stillschweigend,
        # solange eine Transaktion aktiv ist. Das OFF am Anfang wirkte noch
        # (keine Transaktion offen), die DELETE-Statements starteten dann
        # implizit eine, und das abschliessende ON war folgenlos. Der Code
        # suggerierte eine Wiederherstellung, die nicht stattfand — heute ohne
        # Schaden, weil die Verbindung sofort geschlossen wird, aber eine
        # Falle, sobald sie wiederverwendet wuerde.
        # defer_foreign_keys wirkt INNERHALB einer Transaktion: die Pruefung
        # wird bis zum COMMIT aufgeschoben. Da die Loeschreihenfolge in
        # `tables` bereits Kind- vor Elterntabellen fuehrt, ist beim COMMIT
        # alles konsistent — und foreign_keys bleibt durchgehend aktiv.
        conn.execute("PRAGMA defer_foreign_keys=ON")
        for table in tables:
            try:
                cur = conn.execute(f"DELETE FROM {safe_table(table)}")
                deleted[table] = cur.rowcount
            except Exception as e:
                deleted[table] = f"error: {e}"
        try:
            conn.execute("DELETE FROM sqlite_sequence")
        except Exception:
            pass
    deleted["in_memory_crawl_jobs"] = clear_crawl_jobs_cache()
    deleted["in_memory_review_jobs"] = clear_review_jobs_cache()
    # AENDERUNG 10.06.2026: Trade-Jobs-Cache ebenfalls leeren
    deleted["in_memory_trade_jobs"] = clear_trade_jobs_cache()
    log_audit(
        "reset",
        f"Database reset: {deleted}; abgebrochene Jobs: {abgebrochen}",
    )
    meldung = "Datenbank zurueckgesetzt."
    if noch_laufend:
        meldung += (
            f" {noch_laufend} laufende(r) Job(s) wurden zum Abbruch aufgefordert — "
            f"sie beenden sich am naechsten Pruefpunkt."
        )
    return {
        "message": meldung,
        "deleted": deleted,
        "cancelled_jobs": abgebrochen,
    }


# ── Serve frontend ───────────────────────────────────────────────────────────

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def serve_frontend():
    """AENDERUNG [25.08.2026]: F-56 — Dokument aus Huelle und Seiten bauen.

    static/index.html hatte 967 Zeilen mit 14 Seiten darin. Die Seiten liegen
    jetzt einzeln unter static/pages/; das ausgelieferte Dokument ist
    unveraendert (siehe tests/test_frontend_assembly.py).
    """
    return HTMLResponse(baue_index_html())


# ── Run ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn

    # AENDERUNG [22.06.2026]: Port von 8000 auf 8008 umgestellt (8000 belegt)
    # AENDERUNG [25.08.2026]: F-01 des Fix-Plans — Bind auf 127.0.0.1 statt
    # 0.0.0.0. Die Oberflaeche wird ausschliesslich lokal benutzt; 0.0.0.0
    # machte die komplette API inklusive /api/export/sqlite fuer jeden
    # Rechner im selben Netz erreichbar.
    uvicorn.run(app, host="127.0.0.1", port=8008)
