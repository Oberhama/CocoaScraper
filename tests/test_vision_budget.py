"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests fuer das Groessenbudget der Vision-Anfragen.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Am 26.08.2026 scheiterte JEDE Vision-Anfrage mit HTTP 413. Zwei Ursachen
# hintereinander:
#   1. Das RoutingPanel begrenzte den Request-Body auf Fastifys Vorgabe von
#      1 MiB (dort behoben).
#   2. Danach wies der Anbieter HINTER der Route ab: gemessen nimmt OpenRouter
#      ~4,6 MB an, Hugging Face weist ab ~5,0 MB ab. Welches Ziel drankommt,
#      wechselt pro Anfrage — massgeblich ist deshalb der kleinste Anbieter
#      der Kette, nicht der grosszuegigste.
# Das Budget lag bei 20 MB und damit weit darueber.

from llm_config import (
    VISION_MAX_IMAGE_SIZE,
    VISION_MAX_TOTAL_IMAGE_BYTES,
    VISION_MIN_IMAGE_SIZE,
)


class TestBudgetPasstZuDenAnbietern:
    def test_gesamtbudget_liegt_unter_der_kleinsten_anbietergrenze(self):
        """Gemessen: Hugging Face weist ab rund 5,0 MB mit 413 ab."""
        assert VISION_MAX_TOTAL_IMAGE_BYTES <= 4_500_000, (
            "Budget wieder ueber der gemessenen Anbietergrenze — die Fehler "
            "treten dann mal auf und mal nicht, je nach gewaehltem Ziel"
        )

    def test_die_download_grenze_ist_vom_budget_entkoppelt(self):
        """AENDERUNG [26.08.2026]: Frueher forderte dieser Test, dass ein
        maximal grosses Einzelbild kodiert ins Gesamtbudget passt — sonst
        haette die Download-Grenze nichts bewirkt, weil das Budget das Bild
        anschliessend ohnehin verworfen haette.

        Seit vision_images.bild_auf_budget_bringen JEDES Bild auf das Budget
        bringt, gilt das nicht mehr: die Download-Grenze schuetzt Bandbreite
        und Speicher, das Budget die Anfrage. Die Kopplung kostete messbar —
        auf counterculturecoffee.com wurden fuenf Bilder von 4,1 bis 13,8 MB
        gar nicht erst geladen, obwohl der Verkleinerer sie nutzbar gemacht
        haette.
        """
        assert VISION_MAX_IMAGE_SIZE > VISION_MAX_TOTAL_IMAGE_BYTES, (
            "Die Download-Grenze wurde wieder an das Anfrage-Budget gekoppelt"
        )

    def test_budget_reicht_fuer_mehr_als_ein_kleines_bild(self):
        """Ein Transparenzbericht besteht oft aus mehreren Tabellenbildern."""
        assert VISION_MAX_TOTAL_IMAGE_BYTES >= 8 * VISION_MIN_IMAGE_SIZE

    def test_die_grenzen_stehen_in_sinnvoller_reihenfolge(self):
        assert VISION_MIN_IMAGE_SIZE < VISION_MAX_IMAGE_SIZE


class TestDieDownloadgrenzeZiehtMit:
    def test_net_utils_passt_zur_einzelbildgrenze(self):
        """net_utils.MAX_IMAGE_BYTES ist der Vorgabewert fuer Bild-Abrufe und
        traegt den Verweis auf VISION_MAX_IMAGE_SIZE im Kommentar. Laufen die
        beiden auseinander, laedt CSCTS Bilder herunter, die es anschliessend
        garantiert verwirft — Bandbreite und Zeit fuer nichts.
        """
        from net_utils import MAX_IMAGE_BYTES

        assert abs(MAX_IMAGE_BYTES - VISION_MAX_IMAGE_SIZE) < 600_000, (
            f"net_utils erlaubt {MAX_IMAGE_BYTES/1e6:.1f} MB, die Vision-Stufe "
            f"nur {VISION_MAX_IMAGE_SIZE/1e6:.1f} MB"
        )


class TestAusgelasseneBilderBleibenSichtbar:
    def test_das_verwerfen_wird_protokolliert(self):
        """Ein engeres Budget laesst haeufiger Bilder aus. Still darf das
        nicht geschehen: sonst sieht eine Seite mit abgeschnittener
        Bildauswahl genauso aus wie eine ohne Bilder.
        """
        import inspect

        import llm_vision

        quelle = inspect.getsource(llm_vision)
        assert "vision_bilder_ausgelassen" in quelle
        assert "verworfen_zu_gross" in quelle
