"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests gegen die Sperren-Verschachtelung im Domain-Reviewer.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Am 26.08.2026 fror der Reviewer nach dem letzten geprueften Eintrag ein:
# die Schleife meldete 144/144, der Job blieb dauerhaft auf "running", und
# JEDER Zugriff auf /api/review/status, /cancel und /start blockierte
# unbegrenzt. Ein weiterer Review liess sich bis zum Serverneustart nicht
# starten.
#
# Ursache: _mark_review_job_done nimmt _review_jobs_lock selbst, wurde aber
# an zwei Stellen aufgerufen, waehrend der Aufrufer dieselbe Sperre bereits
# hielt. threading.Lock ist nicht reentrant — der Thread blockierte auf einer
# Sperre, die er selbst hielt.
#
# Die Urteile gingen dabei nicht verloren: sie werden je Domain geschrieben,
# nicht am Ende. Sichtbar war der Fehler nur daran, dass ein Endpoint
# haengte, waehrend andere normal antworteten.

import ast
import inspect
import textwrap
import threading

import pytest

import routes_domain_review as rdr


class TestDerHelferNimmtDieSperreSelbst:
    def test_ein_aufruf_ohne_gehaltene_sperre_kehrt_zurueck(self):
        rdr._review_jobs["t1"] = {"status": "running"}
        try:
            rdr._mark_review_job_done("t1", {"status": "completed"})
            assert rdr._review_jobs["t1"]["status"] == "completed"
            assert "_completed_at" in rdr._review_jobs["t1"]
        finally:
            rdr._review_jobs.pop("t1", None)

    def test_die_sperre_ist_danach_wieder_frei(self):
        rdr._review_jobs["t2"] = {"status": "running"}
        try:
            rdr._mark_review_job_done("t2", {"status": "completed"})
            assert rdr._review_jobs_lock.acquire(timeout=1), (
                "Die Sperre wurde nicht freigegeben"
            )
            rdr._review_jobs_lock.release()
        finally:
            rdr._review_jobs.pop("t2", None)

    def test_die_sperre_ist_bewusst_nicht_reentrant(self):
        """Ein RLock haette den Fall verdeckt, statt die Verschachtelung zu
        beseitigen — dann faende der naechste Leser den Fehler nicht mehr.
        """
        assert not isinstance(rdr._review_jobs_lock, type(threading.RLock())), (
            "Die Sperre wurde auf RLock umgestellt; damit wuerde eine "
            "Verschachtelung wieder unbemerkt durchgehen"
        )

    def test_verschachtelter_aufruf_wuerde_blockieren(self):
        """Beweist die Gefahr, ohne sie auszuloesen: die Sperre laesst sich
        vom selben Thread kein zweites Mal nehmen."""
        with rdr._review_jobs_lock:
            assert rdr._review_jobs_lock.acquire(timeout=0.2) is False


class TestKeineAufrufstelleHaeltDieSperre:
    """Der eigentliche Schutz: die Verschachtelung darf nicht zurueckkehren.

    Geprueft wird der SYNTAXBAUM des Hintergrund-Threads — eine Textsuche
    wuerde an den Begruendungen in den Kommentaren haengenbleiben, die den
    Fall ausdruecklich beschreiben.
    """

    def _aufrufe_innerhalb_der_sperre(self, funktion) -> list[str]:
        baum = ast.parse(textwrap.dedent(inspect.getsource(funktion)))
        treffer: list[str] = []

        class Besucher(ast.NodeVisitor):
            def visit_With(self, knoten):
                nimmt_sperre = any(
                    isinstance(p.context_expr, ast.Name)
                    and p.context_expr.id == "_review_jobs_lock"
                    for p in knoten.items
                )
                if nimmt_sperre:
                    for k in ast.walk(knoten):
                        if (isinstance(k, ast.Call) and isinstance(k.func, ast.Name)
                                and k.func.id in _SPERRENDE_HELFER):
                            treffer.append(k.func.id)
                self.generic_visit(knoten)

        Besucher().visit(baum)
        return treffer

    @pytest.mark.parametrize("name", ["_run_review_thread", "_start_review_job"])
    def test_kein_sperrender_helfer_innerhalb_der_sperre(self, name):
        funktion = getattr(rdr, name, None)
        if funktion is None:
            pytest.skip(f"{name} existiert nicht mehr")
        treffer = self._aufrufe_innerhalb_der_sperre(funktion)
        assert not treffer, (
            f"{name} ruft {treffer} auf, waehrend _review_jobs_lock gehalten "
            f"wird — genau der Deadlock vom 26.08.2026"
        )


# Helfer, die _review_jobs_lock selbst nehmen und deshalb nie innerhalb
# eines with-Blocks auf dieselbe Sperre aufgerufen werden duerfen.
_SPERRENDE_HELFER = {"_mark_review_job_done", "_cleanup_old_review_jobs"}


class TestDieHelferliste_stimmt:
    """Ohne diese Pruefung veraltet _SPERRENDE_HELFER stillschweigend."""

    @pytest.mark.parametrize("name", sorted(_SPERRENDE_HELFER))
    def test_der_helfer_nimmt_die_sperre_wirklich(self, name):
        quelle = inspect.getsource(getattr(rdr, name))
        assert "_review_jobs_lock" in quelle, (
            f"{name} nimmt die Sperre nicht mehr — dann gehoert er nicht "
            f"mehr in _SPERRENDE_HELFER"
        )
