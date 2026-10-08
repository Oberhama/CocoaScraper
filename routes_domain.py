"""
Author: rahn
Datum: 07.03.2026
Version: 1.2
Beschreibung: Domain-CRUD (F-01/F-06) und Domain-Reviewer.
              Brave/Exa-Suchlogik in domain_search.py.
"""

import sqlite3

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator

from database import get_db, rows_to_list
from helpers import log_error, log_audit
# AENDERUNG 10.06.2026: Suchlogik (Brave/Exa) nach domain_search.py
# ausgelagert (500-Zeilen-Regel).
# AENDERUNG [25.08.2026]: F-56 — der Reviewer liegt jetzt in
# routes_domain_review.py. Das CRUD startet ihn nach einer Domain-Suche
# weiterhin selbst; die Richtung ist CRUD -> Reviewer, der Reviewer kennt
# das CRUD nicht (kein Zyklus).
from routes_domain_review import _start_review_job
from domain_search import (
    DOMAIN_RE,
    ROASTER_SEARCH_QUERIES,
    IMPORTER_SEARCH_QUERIES,
    EXA_ROASTER_QUERIES,
    EXA_IMPORTER_QUERIES,
    _brave_search,
    _exa_search,
)

router = APIRouter()


def _normalisiere_domain(zeile: str) -> str:
    """Bringt eine eingegebene Domain in die kanonische Speicherform.

    Entfernt Schema, fuehrendes 'www.', Pfad und Port. Ohne diese
    Normalisierung landeten 'https://www.foo.com/x' und 'foo.com' als zwei
    verschiedene Zeilen in derselben Tabelle.
    """
    wert = zeile.strip().lower()
    if "//" in wert:
        wert = wert.split("//", 1)[1]
    wert = wert.split("/", 1)[0].split("?", 1)[0].split(":", 1)[0]
    if wert.startswith("www."):
        wert = wert[4:]
    return wert.strip(".")


class DomainInput(BaseModel):
    domains: str  # newline-separated domains

    @field_validator("domains")
    @classmethod
    def validate_not_empty(cls, v):
        if not v.strip():
            raise ValueError("Bitte geben Sie mindestens eine Domain ein.")
        return v


class SearchQuery(BaseModel):
    query: str | None = None


# ── F-01: Roaster Domain CRUD ────────────────────────────────────────────────


@router.get("/api/roaster-domains")
def list_roaster_domains():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM roaster_domains ORDER BY created_at DESC"
        ).fetchall()
    return rows_to_list(rows)


@router.post("/api/roaster-domains")
def add_roaster_domains(input: DomainInput):
    # AENDERUNG [25.08.2026]: F-24 des Fix-Plans — Domains normalisiert
    # ablegen. Verhindert nicht nur roaster_name 'Www', sondern auch, dass
    # 'foo.com' und 'www.foo.com' als zwei Eintraege nebeneinander stehen
    # (die UNIQUE-Constraint auf domain_url greift dort sonst nicht).
    lines = [
        _normalisiere_domain(line)
        for line in input.domains.strip().splitlines()
        if line.strip()
    ]
    results = {
        "inserted": 0,
        "invalid": [],
        "duplicates": [],
        "errors": [],
        "total_received": len(lines),
    }

    with get_db() as conn:
        for domain in lines:
            if not DOMAIN_RE.match(domain):
                results["invalid"].append(domain)
                log_error(
                    "F-01", "validation", f"Domain-Format ist ungueltig: {domain}",
                    conn=conn,
                )
                continue
            try:
                conn.execute(
                    "INSERT INTO roaster_domains (domain_url) VALUES (?)", (domain,)
                )
                results["inserted"] += 1
            except sqlite3.IntegrityError:
                results["duplicates"].append(domain)
            except Exception as exc:
                # AENDERUNG [25.08.2026]: F-48 des Fix-Plans — nur die
                # UNIQUE-Verletzung ist ein Duplikat.
                # Root Cause: Der pauschale except Exception fing jeden Fehler
                # — etwa "database is locked" bei paralleler Nutzung oder einen
                # Schemafehler nach einer fehlgeschlagenen Migration. Der
                # Nutzer bekam "N Duplikate" gemeldet und wiegte sich in
                # Sicherheit, dass die Domains bereits vorhanden seien, obwohl
                # sie gar nicht gespeichert wurden. In error_log stand nichts.
                results["errors"].append(domain)
                log_error("F-01", "db_error",
                          f"Domain {domain} nicht gespeichert: {exc}", conn=conn)

    log_audit(
        "roaster_domain_input",
        f"Inserted {results['inserted']}, Invalid {len(results['invalid'])}, "
        f"Duplicates {len(results['duplicates'])}, Errors {len(results['errors'])}, "
        f"Received {results['total_received']}",
    )
    # Auto-Review nach Adopt starten
    if results["inserted"] > 0:
        review = _start_review_job()
        if review.get("status") == "started":
            results["review_job_id"] = review["job_id"]
    return results


@router.delete("/api/roaster-domains/{domain_id}")
def delete_roaster_domain(domain_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM roaster_domains WHERE id = ?", (domain_id,))
    return {"status": "deleted"}


def _run_domain_search(
    table: str, queries: list[str], search_fn, delay: float, audit_label: str
):
    """Shared search logic for Brave/Exa domain discovery."""
    all_results, seen_domains = [], set()
    fehler: list[str] = []
    with get_db() as conn:
        existing = {
            row["domain_url"]
            for row in conn.execute(f"SELECT domain_url FROM {table}").fetchall()
        }
    for q in queries:
        # AENDERUNG [25.08.2026]: F-36 des Fix-Plans — kein eigenes sleep mehr.
        # Die Drosselung liegt jetzt in domain_search._brave_search selbst und
        # gilt damit auch fuer die Exporter-Recherche, die sie bisher umging.
        # Der delay-Parameter bleibt der Signatur wegen erhalten.
        # AENDERUNG [19.09.2026]: BH-43 des Fix-Plans vom 19.09.2026.
        # Root Cause: Jede HTTPException wurde mit continue verschluckt. Fehlte
        # BRAVE_API_KEY, kam HTTP 200 mit 0 Treffern — als gaebe es keine
        # Roester. Ein Konfigurationsfehler (503) gilt fuer jede Anfrage und
        # geht sofort an die Oberflaeche; Einzelausfaelle werden gemeldet.
        try:
            results = search_fn(q)
        except HTTPException as e:
            if e.status_code == 503:
                raise
            fehler.append(f"{q}: {e.detail}")
            continue
        for r in results:
            d = (r.get("domain") or "").strip()
            if d and d not in seen_domains:
                seen_domains.add(d)
                r["domain"] = d
                r["already_saved"] = d in existing
                all_results.append(r)
    log_audit(
        audit_label,
        f"Searched {len(queries)} queries, found {len(all_results)} domains",
    )
    return {
        "results": all_results,
        "query_count": len(queries),
        "total": len(all_results),
        "fehler": fehler,
    }


@router.post("/api/search/roaster-domains")
def search_roaster_domains(input: SearchQuery):
    queries = (
        [input.query.strip()]
        if input.query and input.query.strip()
        else ROASTER_SEARCH_QUERIES
    )
    return _run_domain_search(
        "roaster_domains",
        queries,
        lambda q: _brave_search(q, 10),
        1.1,
        "search_roaster_domains",
    )


@router.post("/api/search/roaster-domains/exa")
def exa_search_roaster_domains(input: SearchQuery):
    queries = (
        [input.query.strip()]
        if input.query and input.query.strip()
        else EXA_ROASTER_QUERIES
    )
    return _run_domain_search(
        "roaster_domains",
        queries,
        lambda q: _exa_search(q, 10),
        0.5,
        "exa_search_roaster_domains",
    )


# ── F-06: Importer Domain CRUD ────────────────────────────────────────────────


@router.get("/api/importer-domains")
def list_importer_domains():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM importer_domains ORDER BY created_at DESC"
        ).fetchall()
    return rows_to_list(rows)


@router.post("/api/importer-domains")
def add_importer_domains(input: DomainInput):
    # AENDERUNG [25.08.2026]: F-24 des Fix-Plans — Domains normalisiert
    # ablegen. Verhindert nicht nur roaster_name 'Www', sondern auch, dass
    # 'foo.com' und 'www.foo.com' als zwei Eintraege nebeneinander stehen
    # (die UNIQUE-Constraint auf domain_url greift dort sonst nicht).
    lines = [
        _normalisiere_domain(line)
        for line in input.domains.strip().splitlines()
        if line.strip()
    ]
    results = {
        "inserted": 0,
        "invalid": [],
        "duplicates": [],
        "errors": [],
        "total_received": len(lines),
    }

    with get_db() as conn:
        for domain in lines:
            if not DOMAIN_RE.match(domain):
                results["invalid"].append(domain)
                log_error(
                    "F-06", "validation", f"Domain-Format ist ungueltig: {domain}",
                    conn=conn,
                )
                continue
            try:
                conn.execute(
                    "INSERT INTO importer_domains (domain_url) VALUES (?)", (domain,)
                )
                results["inserted"] += 1
            except sqlite3.IntegrityError:
                results["duplicates"].append(domain)
            except Exception as exc:
                # AENDERUNG [25.08.2026]: F-48 — siehe add_roaster_domains
                results["errors"].append(domain)
                log_error("F-06", "db_error",
                          f"Domain {domain} nicht gespeichert: {exc}", conn=conn)

    log_audit(
        "importer_domain_input",
        f"Inserted {results['inserted']}, Invalid {len(results['invalid'])}, "
        f"Duplicates {len(results['duplicates'])}, Errors {len(results['errors'])}, "
        f"Received {results['total_received']}",
    )
    # Auto-Review nach Adopt starten
    if results["inserted"] > 0:
        review = _start_review_job()
        if review.get("status") == "started":
            results["review_job_id"] = review["job_id"]
    return results


@router.delete("/api/importer-domains/{domain_id}")
def delete_importer_domain(domain_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM importer_domains WHERE id = ?", (domain_id,))
    return {"status": "deleted"}


@router.post("/api/search/importer-domains")
def search_importer_domains(input: SearchQuery):
    queries = (
        [input.query.strip()]
        if input.query and input.query.strip()
        else IMPORTER_SEARCH_QUERIES
    )
    return _run_domain_search(
        "importer_domains",
        queries,
        lambda q: _brave_search(q, 10),
        1.1,
        "search_importer_domains",
    )


@router.post("/api/search/importer-domains/exa")
def exa_search_importer_domains(input: SearchQuery):
    queries = (
        [input.query.strip()]
        if input.query and input.query.strip()
        else EXA_IMPORTER_QUERIES
    )
    return _run_domain_search(
        "importer_domains",
        queries,
        lambda q: _exa_search(q, 10),
        0.5,
        "exa_search_importer_domains",
    )
