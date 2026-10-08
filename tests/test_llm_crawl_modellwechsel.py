"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Erkennung, wann ein Modellwechsel hilft —
              Rate-Limit (429) und unbrauchbares Modell (404/402).
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.3 des Fix-Plans.
# Am 25.08.2026 beim Importer-Crawl aufgefallen: von den sieben konfigurierten
# Fallback-Modellen existierten VIER bei OpenRouter nicht mehr, darunter das
# eingestellte Hauptmodell. Die API antwortet darauf mit 404 ("This model is
# unavailable for free ... use this slug instead"). Rotiert wurde aber
# ausschliesslich bei 429 — der Crawl lief ueber 98 Seiten und lieferte null
# Lots, ohne dass irgendwo ein Fehler sichtbar wurde.

import pytest

# AENDERUNG [25.08.2026]: F-56 — die Erkennung liegt jetzt in
# llm_crawl_errors.py.
from llm_crawl_errors import (
    _ist_modell_unbrauchbar,
    _is_rate_limit_error,
    _modellwechsel_noetig,
)


class _Ergebnis:
    """Minimaler Ersatz fuer das Crawl4AI-Result."""

    def __init__(self, error_message=None, extracted_content=None):
        self.error_message = error_message
        self.extracted_content = extracted_content


# Die Meldung, die OpenRouter am 25.08.2026 tatsaechlich geliefert hat.
ECHTE_MELDUNG = (
    'litellm.NotFoundError: NotFoundError: OpenrouterException - '
    '{"error":{"message":"This model is unavailable for free. The paid version '
    'is available now - use this slug instead: openai/gpt-oss-120b","code":404}}'
)


class TestIstModellUnbrauchbar:
    def test_die_echte_openrouter_meldung_wird_erkannt(self):
        assert _ist_modell_unbrauchbar(error=RuntimeError(ECHTE_MELDUNG)) is True

    @pytest.mark.parametrize("meldung", [
        "This model is unavailable for free",
        "No endpoints found for meta-llama/llama-3.3-70b-instruct:free",
        "model not found",
        "openai/gpt-oss-20b:free is not a valid model",
        "The model does not exist",
        "No allowed providers are available for the selected model",
        "Insufficient credits for this model",
        "402 Payment Required for model x/y",
    ])
    def test_typische_meldungen(self, meldung):
        assert _ist_modell_unbrauchbar(error=RuntimeError(meldung)) is True

    def test_auch_aus_dem_result_objekt(self):
        assert _ist_modell_unbrauchbar(_Ergebnis(ECHTE_MELDUNG)) is True

    @pytest.mark.parametrize("meldung", [
        "Connection timed out",
        "SSL certificate verify failed",
        "Page returned 404 Not Found",
        "HTTP 500 Internal Server Error",
        "",
    ])
    def test_andere_fehler_sind_kein_modellproblem(self, meldung):
        """Ein Netz- oder Seitenfehler scheitert mit jedem Modell gleich —
        ein Wechsel waere reine Geldverschwendung."""
        assert _ist_modell_unbrauchbar(error=RuntimeError(meldung)) is False

    def test_nackte_404_der_gecrawlten_seite_loest_keinen_wechsel_aus(self):
        """Genau die Verwechslung, die den Code teuer machen wuerde."""
        assert _ist_modell_unbrauchbar(
            _Ergebnis("Failed to fetch https://roaster.de/x: 404")) is False

    def test_ohne_eingabe(self):
        assert _ist_modell_unbrauchbar() is False

    def test_grossschreibung_egal(self):
        assert _ist_modell_unbrauchbar(
            error=RuntimeError("MODEL NOT FOUND")) is True


class TestModellwechselNoetig:
    def test_rate_limit_loest_weiterhin_aus(self):
        for meldung in ("rate limit exceeded", "429 Too Many Requests"):
            assert _modellwechsel_noetig(error=RuntimeError(meldung)) is True

    def test_unbrauchbares_modell_loest_jetzt_auch_aus(self):
        assert _modellwechsel_noetig(error=RuntimeError(ECHTE_MELDUNG)) is True

    def test_gewoehnlicher_fehler_loest_nicht_aus(self):
        assert _modellwechsel_noetig(error=RuntimeError("Connection reset")) is False

    def test_ist_die_vereinigung_beider_faelle(self):
        faelle = [
            "rate limit exceeded", "429", ECHTE_MELDUNG, "model not found",
            "Connection reset", "SSL error", "",
        ]
        for meldung in faelle:
            fehler = RuntimeError(meldung)
            assert _modellwechsel_noetig(error=fehler) == (
                _is_rate_limit_error(error=fehler)
                or _ist_modell_unbrauchbar(error=fehler)
            )

    @pytest.mark.parametrize("nutzdaten", [
        '[{"coffee_name":"Geisha","volume_kg":4290}]',
        '{"altitude_masl": 1429}',
        '[{"ico_number": "12/4290/1"}]',
    ])
    def test_rate_limit_erkennung_bleibt_unveraendert(self, nutzdaten):
        """F-13 darf durch die Erweiterung nicht aufgeweicht werden: die
        Ziffernfolge 429 im EXTRAHIERTEN INHALT ist ein Datenwert, kein
        Fehlerhinweis."""
        ergebnis = _Ergebnis(extracted_content=nutzdaten)
        assert _is_rate_limit_error(ergebnis) is False
        assert _modellwechsel_noetig(ergebnis) is False


class TestRotationsstellenNutzenDieNeueErkennung:
    def test_keine_rotationsstelle_prueft_mehr_nur_auf_429(self):
        """Sonst faellt eine Stelle zurueck und der Fehler kehrt dort wieder."""
        import inspect

        import llm_crawl

        quelle = inspect.getsource(llm_crawl)
        assert "_is_rate_limit_error" not in quelle, (
            "Eine Rotationsstelle in llm_crawl prueft weiterhin nur auf "
            "Rate-Limit statt auf _modellwechsel_noetig"
        )
        assert quelle.count("_modellwechsel_noetig(") >= 5, (
            "Es wurden weniger Rotationsstellen gefunden als erwartet — "
            "wurde eine uebersehen?"
        )


class TestGuthabenErschoepft:
    """Am 26.08.2026 mit einer kostenfrei provozierten 402 geprueft.

    OpenRouter formuliert es anders als erwartet — weder "insufficient
    credits" noch "payment required", sondern:
      "This request requires more credits, or fewer max_tokens. You requested
       up to 128000 tokens, but can only afford 103927."
    Weder _ist_modell_unbrauchbar noch _modellwechsel_noetig schlugen an. Eine
    Luecke im Fix vom Vortag.
    """

    # Wortlaut der echten OpenRouter-Antwort vom 26.08.2026.
    ECHTE_402 = (
        'litellm.APIError: OpenrouterException - {"error":{"message":'
        '"This request requires more credits, or fewer max_tokens. You '
        'requested up to 128000 tokens, but can only afford 103927.",'
        '"code":402}}'
    )

    def test_die_echte_meldung_wird_erkannt(self):
        from llm_crawl_errors import _ist_guthaben_erschoepft

        assert _ist_guthaben_erschoepft(error=RuntimeError(self.ECHTE_402)) is True

    @pytest.mark.parametrize("meldung", [
        "This request requires more credits",
        "Insufficient credits on your account",
        "insufficient_quota",
        "You exceeded your current quota",
        "402 Payment Required",
        "Please add credits to continue",
    ])
    def test_weitere_formulierungen(self, meldung):
        from llm_crawl_errors import _ist_guthaben_erschoepft

        assert _ist_guthaben_erschoepft(error=RuntimeError(meldung)) is True

    def test_loest_KEINEN_modellwechsel_aus(self):
        """Der eigentliche Punkt: ist das Konto leer, scheitert jedes Modell
        desselben Anbieters gleichermassen. Die RoutingPanel-Route fuehrt alle
        fuenf Vision-Ziele ueber OpenRouter und weicht bei 402 selbst schon auf
        alle aus — wuerde CSCTS danach dreimal rotieren, waeren das acht
        vergebliche Anlaeufe je Seite ueber hunderte Seiten.
        """
        assert _modellwechsel_noetig(error=RuntimeError(self.ECHTE_402)) is False

    @pytest.mark.parametrize("meldung", [
        "429 Too Many Requests",
        "This model is unavailable for free",
        "Connection timed out",
    ])
    def test_andere_fehler_bleiben_unberuehrt(self, meldung):
        from llm_crawl_errors import _ist_guthaben_erschoepft

        assert _ist_guthaben_erschoepft(error=RuntimeError(meldung)) is False

    def test_rate_limit_rotiert_weiterhin(self):
        """Die Erweiterung darf den 429-Fall nicht aushebeln."""
        assert _modellwechsel_noetig(error=RuntimeError("rate limit exceeded")) is True

    def test_der_crawl_meldet_es_und_bricht_die_seite_ab(self):
        """Ohne Meldung sieht ein leergelaufenes Konto im Job-Summary aus wie
        'auf dieser Seite gab es nichts'."""
        import inspect

        import llm_crawl

        quelle = inspect.getsource(llm_crawl)
        assert "_ist_guthaben_erschoepft" in quelle
        assert "_melde_guthaben_erschoepft" in quelle

    def test_meldung_ist_gedrosselt(self):
        """Bei hunderten Seiten wuerde sie sich sonst selbst zuschreiben."""
        import llm_crawl

        llm_crawl._guthaben_zuletzt_gemeldet = 0.0
        llm_crawl._melde_guthaben_erschoepft("https://x.de/1", RuntimeError("requires more credits"))
        erste = llm_crawl._guthaben_zuletzt_gemeldet
        assert erste > 0
        llm_crawl._melde_guthaben_erschoepft("https://x.de/2", RuntimeError("requires more credits"))
        assert llm_crawl._guthaben_zuletzt_gemeldet == erste, "zweite Meldung nicht gedrosselt"


class TestGuthabenUeberStatuscode:
    """Ueber RoutingPanel gemessen, als der OpenAI-Anbieter ohne Guthaben war.

    Die Ausnahme trug status_code=402, der TEXT sagte aber nur
    "OpenAIException - openai error: undefined". Ein Gateway reicht die
    Anbietermeldung durch, und die ist mitunter nichtssagend — die reine
    Textpruefung genuegt deshalb nicht.
    """

    class _Fehler(Exception):
        def __init__(self, text, code=None):
            super().__init__(text)
            if code is not None:
                self.status_code = code

    def test_status_402_genuegt_ohne_sprechenden_text(self):
        from llm_crawl_errors import _ist_guthaben_erschoepft

        e = self._Fehler("litellm.APIError: OpenAIException - openai error: undefined", 402)
        assert _ist_guthaben_erschoepft(error=e) is True

    def test_status_402_loest_keinen_modellwechsel_aus(self):
        e = self._Fehler("openai error: undefined", 402)
        assert _modellwechsel_noetig(error=e) is False

    @pytest.mark.parametrize("code", [400, 401, 403, 404, 429, 500, 503])
    def test_andere_statuscodes_sind_kein_guthabenproblem(self, code):
        from llm_crawl_errors import _ist_guthaben_erschoepft

        assert _ist_guthaben_erschoepft(error=self._Fehler("irgendwas", code)) is False

    def test_429_rotiert_weiterhin_auch_mit_statuscode(self):
        """Die Erweiterung darf den Rate-Limit-Fall nicht aushebeln."""
        e = self._Fehler("rate limit exceeded", 429)
        assert _modellwechsel_noetig(error=e) is True

    def test_ausnahme_ohne_statuscode_wirft_nicht(self):
        from llm_crawl_errors import _ist_guthaben_erschoepft

        assert _ist_guthaben_erschoepft(error=RuntimeError("nur Text")) is False

    def test_text_und_statuscode_wirken_unabhaengig(self):
        """Beide Wege muessen fuer sich allein genuegen."""
        from llm_crawl_errors import _ist_guthaben_erschoepft

        assert _ist_guthaben_erschoepft(error=self._Fehler("x", 402)) is True
        assert _ist_guthaben_erschoepft(
            error=RuntimeError("requires more credits")) is True


# AENDERUNG [30.08.2026]: Fehlerbilder des VPS-Panels (Anbindungs-Anleitung).
class TestVpsPanelFehlerbilder:
    def test_budget_exceeded_ist_guthaben_nicht_ratelimit(self):
        """429 mit x-rp-budget-exceeded: Monatsbudget erschoepft — Retry und
        Modellrotation sind zwecklos."""
        from llm_crawl_errors import _ist_guthaben_erschoepft, _modellwechsel_noetig

        meldung = RuntimeError(
            "429 Too Many Requests: x-rp-budget-exceeded — project budget exceeded"
        )
        assert _ist_guthaben_erschoepft(error=meldung) is True
        assert _modellwechsel_noetig(error=meldung) is False

    def test_throttle_429_bleibt_ein_normales_ratelimit(self):
        """429 mit x-rp-throttled ist eine kurzfristige Drossel — hier DARF
        rotiert bzw. spaeter erneut versucht werden."""
        from llm_crawl_errors import _ist_guthaben_erschoepft, _modellwechsel_noetig

        meldung = RuntimeError("429 Too Many Requests: x-rp-throttled, retry-after 3")
        assert _ist_guthaben_erschoepft(error=meldung) is False
        assert _modellwechsel_noetig(error=meldung) is True

    def test_route_chain_exhausted_erzwingt_modellwechsel(self):
        """502 route_chain_exhausted: alle Ziele der Route dauerhaft weg —
        der Wechsel auf ein OpenRouter-Fallback ist die richtige Reaktion."""
        from llm_crawl_errors import _ist_modell_unbrauchbar, _modellwechsel_noetig

        meldung = RuntimeError('502 Bad Gateway: {"error": "route_chain_exhausted"}')
        assert _ist_modell_unbrauchbar(error=meldung) is True
        assert _modellwechsel_noetig(error=meldung) is True

    def test_route_chain_exhausted_ist_nicht_voruebergehend(self):
        """'Warten hilft nicht' — trotz 502 kein Retry desselben Ziels."""
        from llm_crawl_errors import _ist_voruebergehender_fehler

        meldung = RuntimeError('502 Bad Gateway: {"error": "route_chain_exhausted"}')
        assert _ist_voruebergehender_fehler(meldung) is False

    def test_gewoehnlicher_502_bleibt_voruebergehend(self):
        from llm_crawl_errors import _ist_voruebergehender_fehler

        assert _ist_voruebergehender_fehler(RuntimeError("HTTP error code: 502")) is True
