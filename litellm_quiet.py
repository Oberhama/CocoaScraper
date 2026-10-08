"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Unterdrueckt eine einzelne, nachweislich folgenlose
              Fehlermeldung von LiteLLM, die sonst jeden Modellaufruf mit
              einem Traceback begleitet.
"""
# AENDERUNG [25.08.2026]: Neue Datei.
# Beobachtet im Roaster-Crawl vom 25.08.2026: 104 Tracebacks in sechs Minuten,
# einer pro Modellaufruf:
#
#   ERROR LiteLLM: Error creating standard logging object -
#   No module named 'apscheduler'
#
# Root Cause (aus dem vollstaendigen Traceback):
#   get_standard_logging_object_payload
#     -> StandardLoggingPayloadSetup._generate_cold_storage_object_key
#       -> ColdStorageHandler._get_configured_cold_storage_custom_logger
#         -> from litellm.proxy.proxy_server import general_settings
#
# LiteLLMs NICHT-Proxy-Logging-Pfad importiert also den kompletten
# Proxy-Server. Dessen Abhaengigkeiten stecken bei LiteLLM im Extra "proxy",
# das wir nicht installieren — wir rufen nur litellm.completion auf.
#
# Nachinstallieren hilft nicht: nach apscheduler fehlte sofort fastapi_sso,
# danach der naechste Baustein. Das waere die gesamte Proxy-Abhaengigkeitskette
# fuer eine Funktion, die dieses Projekt nicht nutzt.
#
# Der Fehler ist folgenlos — LiteLLM faengt ihn selbst ab und gibt None
# zurueck; der Modellaufruf laeuft normal weiter. Schaedlich ist nur das
# Rauschen: 104 Tracebacks ueberdecken im Serverlog die echten Fehler, auf die
# es ankommt.
#
# Bewusst ein FILTER auf genau diese Meldung und nicht das Hochsetzen des
# LiteLLM-Loglevels: 429-Meldungen, Modellfehler und Anbieter-Ausfaelle
# muessen sichtbar bleiben — sie steuern die Modellrotation
# (llm_crawl_errors.py) und landen im Fehler-Log der Anwendung.

import logging

# Genau der Meldungsanfang, den LiteLLM in litellm_logging.py:4483 erzeugt.
_UNTERDRUECKTE_MELDUNG = "Error creating standard logging object"

# Die Logger, ueber die LiteLLM diese Meldung ausgibt.
_LITELLM_LOGGER = ("LiteLLM", "LiteLLM Router", "LiteLLM Proxy")


class ColdStorageRauschFilter(logging.Filter):
    """Laesst alles durch ausser der bekannten Cold-Storage-Fehlmeldung."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            return _UNTERDRUECKTE_MELDUNG not in record.getMessage()
        except Exception:
            # Ein Filter darf niemals selbst zur Fehlerquelle werden.
            return True


def daempfe_litellm_rauschen() -> int:
    """Haengt den Filter an die LiteLLM-Logger. Liefert deren Anzahl.

    Mehrfaches Aufrufen ist unschaedlich — ein bereits vorhandener Filter
    wird nicht erneut angehaengt.
    """
    angehaengt = 0
    for name in _LITELLM_LOGGER:
        logger = logging.getLogger(name)
        if any(isinstance(f, ColdStorageRauschFilter) for f in logger.filters):
            continue
        logger.addFilter(ColdStorageRauschFilter())
        angehaengt += 1
    return angehaengt
