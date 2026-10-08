"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Daempfung des LiteLLM-Lograuschens — genau eine
              Meldung wird unterdrueckt, alles andere bleibt sichtbar.
"""
# AENDERUNG [25.08.2026]: Neue Datei.
# Im Roaster-Crawl vom 25.08.2026 erzeugte LiteLLM 104 Tracebacks in sechs
# Minuten, einen pro Modellaufruf. Sie ueberdeckten im Serverlog die echten
# Fehler. Der Filter ist bewusst eng — dieser Test haelt fest, dass er eng
# bleibt.

import logging

import pytest

from litellm_quiet import (
    ColdStorageRauschFilter,
    _LITELLM_LOGGER,
    daempfe_litellm_rauschen,
)


@pytest.fixture
def gefilterter_logger():
    """Ein Logger mit dem Filter und einem mitschreibenden Handler."""
    class Sammler(logging.Handler):
        def __init__(self):
            super().__init__()
            self.zeilen = []

        def emit(self, record):
            self.zeilen.append(record.getMessage())

    logger = logging.getLogger("test-litellm-quiet")
    logger.handlers.clear()
    logger.filters.clear()
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    sammler = Sammler()
    logger.addHandler(sammler)
    logger.addFilter(ColdStorageRauschFilter())
    yield logger, sammler
    logger.handlers.clear()
    logger.filters.clear()


class TestFilter:
    def test_die_bekannte_meldung_wird_unterdrueckt(self, gefilterter_logger):
        logger, sammler = gefilterter_logger
        logger.error("Error creating standard logging object - "
                     "No module named 'apscheduler'")
        assert sammler.zeilen == []

    def test_auch_die_nachfolgemeldung_wird_unterdrueckt(self, gefilterter_logger):
        """Nach apscheduler fehlte fastapi_sso — dieselbe Ursache, anderer Baustein."""
        logger, sammler = gefilterter_logger
        logger.error("Error creating standard logging object - "
                     "No module named 'fastapi_sso'")
        assert sammler.zeilen == []

    @pytest.mark.parametrize("meldung", [
        "429 Too Many Requests",
        "This model is unavailable for free",
        "OpenrouterException - {\"error\":{\"code\":404}}",
        "AuthenticationError: API Key not found",
        "Connection timed out",
    ])
    def test_echte_fehler_bleiben_sichtbar(self, gefilterter_logger, meldung):
        """Diese Meldungen steuern die Modellrotation — sie duerfen nie
        verschwinden (siehe llm_crawl_errors.py)."""
        logger, sammler = gefilterter_logger
        logger.error(meldung)
        assert sammler.zeilen == [meldung]

    def test_meldungen_mit_platzhaltern(self, gefilterter_logger):
        logger, sammler = gefilterter_logger
        logger.error("Error creating standard logging object - %s", "irgendwas")
        logger.error("Modell %s nicht verfuegbar", "x/y")
        assert sammler.zeilen == ["Modell x/y nicht verfuegbar"]

    def test_filter_wirft_niemals(self):
        """Ein Filter darf nicht selbst zur Fehlerquelle werden."""
        class KaputterRecord:
            def getMessage(self):
                raise RuntimeError("kaputt")

        assert ColdStorageRauschFilter().filter(KaputterRecord()) is True


class TestAnhaengen:
    def test_haengt_an_alle_litellm_logger(self):
        for name in _LITELLM_LOGGER:
            logging.getLogger(name).filters.clear()
        assert daempfe_litellm_rauschen() == len(_LITELLM_LOGGER)
        for name in _LITELLM_LOGGER:
            assert any(isinstance(f, ColdStorageRauschFilter)
                       for f in logging.getLogger(name).filters), name

    def test_mehrfaches_aufrufen_haengt_nicht_doppelt_an(self):
        for name in _LITELLM_LOGGER:
            logging.getLogger(name).filters.clear()
        daempfe_litellm_rauschen()
        assert daempfe_litellm_rauschen() == 0
        for name in _LITELLM_LOGGER:
            anzahl = sum(isinstance(f, ColdStorageRauschFilter)
                         for f in logging.getLogger(name).filters)
            assert anzahl == 1, f"{name} traegt den Filter {anzahl}-mal"

    def test_wird_beim_import_von_llm_config_angewendet(self):
        """llm_config wird von allen LLM-Pfaden importiert — Crawl, Vision,
        Review, Korrektur und Exporter-Recherche."""
        import llm_config  # noqa: F401

        assert any(isinstance(f, ColdStorageRauschFilter)
                   for f in logging.getLogger("LiteLLM").filters)
