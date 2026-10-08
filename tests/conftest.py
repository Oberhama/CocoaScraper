"""
Author: rahn
Datum: 10.06.2026
Version: 1.0
Beschreibung: Pytest-Fixtures fuer DB-Isolation. Leitet database.DB_PATH fuer die
              gesamte Test-Session auf eine temporaere Datei um, damit Tests
              NIEMALS die Produktiv-DB (data/cscts.db) veraendern.
"""
# AENDERUNG 10.06.2026: Root-Cause-Fix Datenverlust durch Testlaeufe.
# test_app_reset.py rief reset_database() gegen data/cscts.db auf und loeschte
# dabei alle Produktivdaten. Diese Session-Fixture wird VOR allen Tests
# ausgefuehrt (autouse) und biegt den DB-Pfad auf eine Wegwerf-Datei um.

import pytest

import database


@pytest.fixture(autouse=True, scope="session")
def isolated_test_db(tmp_path_factory):
    """Alle Tests laufen gegen eine temporaere SQLite-DB statt data/cscts.db."""
    db_dir = tmp_path_factory.mktemp("cscts_test_db")
    original_path = database.DB_PATH
    database.DB_PATH = str(db_dir / "test_cscts.db")
    database.init_db()
    yield
    database.DB_PATH = original_path


# AENDERUNG [26.08.2026]: Waechter gegen zurueckgelassene Hintergrund-Threads.
#
# Am 26.08.2026 blieb die Suite reproduzierbar bei 52 % stehen — ohne
# Fehlermeldung. Ursache: tests/test_routes_domain_crud.py rief
# add_roaster_domains auf, und das startet nach jedem erfolgreichen Anlegen
# automatisch einen echten Review-Thread mit Netz- und Modellaufrufen
# (routes_domain.py:134 -> routes_domain_review.py:206). Die Threads liefen
# weiter; spaeter blockierte tests/test_security.py beim Reset, weil
# reset_database -> cancel_running_review_jobs auf die Job-Sperre wartete, die
# ein solcher Thread gerade hielt.
#
# Einzeln lief jede Datei durch — genau deshalb war es so schwer zu finden.
# Dieser Waechter meldet die Ursache dort, wo sie entsteht: beim Test, der den
# Thread hinterlaesst.
# AENDERUNG [30.08.2026]: Namen an die realen Thread-Funktionen angeglichen.
# Root Cause: Die Liste nannte "_run_crawl_thread" und "_run_trade_thread" —
# beide Funktionen existieren nicht. Real heissen sie _run_llm_crawl_thread,
# _run_importer_crawl_thread, _run_trade_fetch_thread und _run_research_thread.
# Der Waechter verfehlte damit 4 von 7 Job-Typen — ausgerechnet die
# Fehlerklasse (hinterlassene Threads), gegen die er gebaut wurde.
# Drift-Schutz: tests/test_projektregeln.py prueft die Liste per AST gegen
# alle threading.Thread(target=...)-Aufrufe in routes_*.py.
_JOB_THREAD_ZIELE = (
    "_run_review_thread",
    "_run_correction_thread",
    "_run_gapfill_thread",
    "_run_llm_crawl_thread",
    "_run_importer_crawl_thread",
    "_run_trade_fetch_thread",
    "_run_research_thread",
)


def _laufende_job_threads() -> list[str]:
    """Namen der laufenden Threads, die zu einem unserer Job-Laeufe gehoeren."""
    import threading

    gefunden = []
    for t in threading.enumerate():
        ziel = getattr(t, "_target", None)
        name = getattr(ziel, "__name__", "") if ziel else ""
        if name in _JOB_THREAD_ZIELE and t.is_alive():
            gefunden.append(name)
    return gefunden


@pytest.fixture(autouse=True)
def keine_hintergrund_threads(request):
    """Schlaegt an, wenn ein Test einen echten Job-Thread hinterlaesst.

    Tests duerfen keine Netz- oder Modellaufrufe ausloesen. Wer eine Funktion
    prueft, die im Hintergrund einen Job startet, muss den Start abfangen —
    siehe die Fixture _kein_echter_review in test_routes_domain_crud.py.
    """
    vorher = set(_laufende_job_threads())
    yield
    neu = [n for n in _laufende_job_threads() if n not in vorher]
    assert not neu, (
        f"{request.node.name} hinterlaesst laufende Hintergrund-Threads: "
        f"{sorted(set(neu))}. Tests duerfen keine echten Jobs starten — "
        f"den Start abfangen (monkeypatch)."
    )


# AENDERUNG [26.08.2026]: Tests duerfen das RoutingPanel nicht befragen.
# get_settings() und check_models() fragen die freigegebenen Routen live ab.
# Steht in der Umgebung des Entwicklerrechners ein ROUTINGPANEL_TOKEN, wuerde
# die Testsuite gegen das laufende Panel sprechen: langsamer, netzabhaengig
# und je nach Konfiguration des Panels ein anderes Ergebnis. Tests, die den
# Weg pruefen wollen, setzen den Token selbst (siehe
# tests/test_provider_routing.py).
@pytest.fixture(autouse=True)
def kein_routingpanel_aus_der_umgebung(monkeypatch):
    monkeypatch.delenv("ROUTINGPANEL_TOKEN", raising=False)
    monkeypatch.delenv("ROUTINGPANEL_URL", raising=False)
    # AENDERUNG [30.08.2026]: gilt genauso fuer das VPS-Panel (gateway:*)
    monkeypatch.delenv("LLM_GATEWAY_TOKEN", raising=False)
    monkeypatch.delenv("LLM_GATEWAY_URL", raising=False)
