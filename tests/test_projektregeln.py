"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Prueft die verbindlichen Projektregeln aus CLAUDE.md maschinell —
              Dateigroesse, Author-Header und Aktualitaet der Modulliste.
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# Die Regeln standen bisher nur als Prosa in CLAUDE.md und sind entsprechend
# gedriftet: 16 Dateien lagen ueber der Groessengrenze, und die Modulliste
# nannte Dateien, die es nicht mehr gab (F-55 hat dasselbe fuer die README
# gezeigt). Eine Regel, die niemand prueft, wird zur Empfehlung.

import re
import subprocess
from pathlib import Path

WURZEL = Path(__file__).resolve().parent.parent
MAX_ZEILEN = 500


def _versionierte_dateien(*muster: str) -> list[Path]:
    """Nur was in Git liegt — data/, .venv/ und Caches bleiben aussen vor."""
    ausgabe = subprocess.run(
        ["git", "ls-files", *muster],
        cwd=WURZEL, capture_output=True, text=True, timeout=60,
    ).stdout
    return [WURZEL / z for z in ausgabe.splitlines() if z.strip()]


def test_keine_datei_ueber_500_zeilen():
    dateien = _versionierte_dateien("*.py", "*.js", "*.html", "*.css")
    assert dateien, "git ls-files lieferte nichts — laeuft der Test im Repo?"
    dateien = [
        p for p in dateien
        if p.name != "technical_report.html"
        and "technical_report_files" not in p.relative_to(WURZEL).parts
    ]
    zu_gross = []
    for p in dateien:
        try:
            n = len(p.read_text(encoding="utf-8").splitlines())
        except (OSError, UnicodeDecodeError):
            continue
        if n > MAX_ZEILEN:
            zu_gross.append(f"{p.relative_to(WURZEL).as_posix()} ({n})")
    assert not zu_gross, (
        "Ueber der 500-Zeilen-Grenze aus CLAUDE.md:\n  " + "\n  ".join(sorted(zu_gross))
    )


def test_jedes_python_modul_hat_einen_author_header():
    fehlend = []
    for p in _versionierte_dateien("*.py"):
        kopf = p.read_text(encoding="utf-8")[:600]
        if "Author:" not in kopf or "Beschreibung:" not in kopf:
            fehlend.append(p.relative_to(WURZEL).as_posix())
    assert not fehlend, "Ohne Author-Header (CLAUDE.md):\n  " + "\n  ".join(sorted(fehlend))


def test_modulliste_in_claude_md_stimmt_mit_dem_dateisystem_ueberein():
    """Verhindert die Drift, die F-55 fuer die README nachgewiesen hat."""
    text = (WURZEL / "CLAUDE.md").read_text(encoding="utf-8")
    genannt = set(re.findall(r"\*\*([a-z_0-9]+\.py)\*\*", text))
    # AENDERUNG [30.08.2026]: werkzeuge/ gehoert mit zur Modulliste. Das
    # versionierte werkzeuge/pruefe_vision_route.py fehlte in CLAUDE.md,
    # ohne dass dieser Test es merkte — er sah nur die Wurzel.
    vorhanden = {p.name for p in WURZEL.glob("*.py")}
    vorhanden |= {p.name for p in (WURZEL / "werkzeuge").glob("*.py")}
    assert not (genannt - vorhanden), (
        f"In CLAUDE.md dokumentiert, aber nicht vorhanden: {sorted(genannt - vorhanden)}"
    )
    assert not (vorhanden - genannt), (
        f"Vorhanden, aber in CLAUDE.md nicht dokumentiert: {sorted(vorhanden - genannt)}"
    )


# AENDERUNG [30.08.2026]: Drift-Schutz fuer den Thread-Waechter in conftest.
# Root Cause: _JOB_THREAD_ZIELE nannte "_run_crawl_thread" und
# "_run_trade_thread" — beide Funktionen existieren nicht (real:
# _run_llm_crawl_thread, _run_importer_crawl_thread, _run_trade_fetch_thread,
# _run_research_thread). Der Waechter verfehlte damit 4 von 7 Job-Typen und
# niemand merkte es, weil die Liste nur Prosa war. Dieser Test haelt sie per
# AST gegen die tatsaechlichen threading.Thread(target=...)-Aufrufe
# (Muster der Quelltext-Pruefung: tests/test_provider_routing.py).
def test_thread_waechter_kennt_alle_job_threads():
    import ast

    from tests.conftest import _JOB_THREAD_ZIELE

    # Der Waechter vergleicht t._target.__name__ — massgeblich sind also die
    # FUNKTIONEN, die als Thread-Target laufen. Direkt erkennbar sind
    # (a) alle Runner-Definitionen nach der Namenskonvention _run_*_thread und
    # (b) direkte threading.Thread(target=<Modulfunktion>)-Aufrufe. Der
    # generische _start_job in routes_trade_jobs reicht sein target als
    # Parameter durch — dort greift (a).
    runner_defs: set[str] = set()
    direkte_targets: set[str] = set()
    for pfad in _versionierte_dateien("routes_*.py"):
        baum = ast.parse(pfad.read_text(encoding="utf-8"), filename=str(pfad))
        modul_funktionen = {
            k.name for k in ast.walk(baum)
            if isinstance(k, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        runner_defs |= {
            name for name in modul_funktionen
            if re.fullmatch(r"_run_\w+_thread", name)
        }
        for knoten in ast.walk(baum):
            if not (
                isinstance(knoten, ast.Call)
                and isinstance(knoten.func, ast.Attribute)
                and knoten.func.attr == "Thread"
            ):
                continue
            for kw in knoten.keywords:
                if (
                    kw.arg == "target"
                    and isinstance(kw.value, ast.Name)
                    and kw.value.id in modul_funktionen
                ):
                    direkte_targets.add(kw.value.id)

    erwartet = runner_defs | direkte_targets
    assert erwartet, "Keine Job-Thread-Funktionen gefunden — Suchmuster pruefen"
    fehlen = erwartet - set(_JOB_THREAD_ZIELE)
    assert not fehlen, (
        f"Job-Threads ohne Eintrag im Waechter (tests/conftest.py): {sorted(fehlen)}"
    )
    veraltet = set(_JOB_THREAD_ZIELE) - erwartet
    assert not veraltet, (
        f"Waechter-Eintraege ohne existierenden Thread: {sorted(veraltet)}"
    )


# AENDERUNG [30.08.2026]: SSOT-Wache fuer die Flow-Quellen. Die Liste
# existierte vierfach (trade_models.FLOW_SOURCES, das Literal in
# TradeFlowRecord.source, der CHECK in db_schema.py, die Rebuilds in
# db_migrations_trade.py); FLOW_SOURCES speist jetzt das Literal, und dieser
# Test haelt die eingefrorenen DDL-Strings dagegen.
def test_flow_sources_stimmen_mit_db_schema_ueberein():
    from db_schema import SCHEMA_SQL
    from trade_models import FLOW_SOURCES

    m = re.search(r"source TEXT NOT NULL CHECK\(source IN \(([^)]*)\)\)",
                  SCHEMA_SQL)
    assert m, "source-CHECK in db_schema.SCHEMA_SQL nicht gefunden"
    im_schema = set(re.findall(r"'(\w+)'", m.group(1)))
    assert im_schema == set(FLOW_SOURCES), (
        f"FLOW_SOURCES {sorted(FLOW_SOURCES)} != CHECK {sorted(im_schema)}"
    )


def test_keine_verbotenen_dateinamen():
    """CLAUDE.md verbietet *_fixed, *_new, *_final und aehnliche Suffixe."""
    verboten = re.compile(r"_(fixed|new|updated|korrigiert|final|latest|backup)\.(py|js|css|html)$")
    treffer = [
        p.relative_to(WURZEL).as_posix()
        for p in _versionierte_dateien("*.py", "*.js", "*.html", "*.css")
        if verboten.search(p.name)
    ]
    assert not treffer, f"Verbotene Duplikat-Dateinamen: {treffer}"
