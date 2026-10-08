"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer das Groessenbudget der Vision-Anfragen — mehrere
              Bilder duerfen die Anbietergrenze nicht gemeinsam sprengen.
"""
# AENDERUNG [25.08.2026]: Neue Datei.
# Im Roaster-Crawl vom 25.08.2026 beobachtet:
#   litellm.APIError: OpenrouterException -
#   {"error":{"message":"Downloaded image content cannot exceed 30MB","code":413}}
# auf counterculturecoffee.com/pages/transparency-report-2025 — ausgerechnet
# der Seite, die die Linkbewertung mit Score 45 als beste des Laufs erkannt
# hatte.
#
# Root Cause: VISION_MAX_IMAGE_SIZE begrenzte nur das EINZELBILD auf 10 MB.
# _filter_data_images liefert bis zu fuenf Bilder, die alle in DIESELBE
# Anfrage gehen — im unguenstigsten Fall 50 MB roh, als Base64 rund 67 MB.

import pytest

from llm_config import VISION_MAX_TOTAL_IMAGE_BYTES


class TestGrenzwerte:
    def test_gesamtbudget_liegt_unter_der_anbietergrenze(self):
        """OpenRouter lehnt ueber 30 MB ab; der Abstand traegt Prompt und
        JSON-Rahmen."""
        assert VISION_MAX_TOTAL_IMAGE_BYTES < 30_000_000

    def test_mehrere_bilder_kommen_durch(self):
        """AENDERUNG [26.08.2026]: Frueher verglich dieser Test das Budget mit
        der DOWNLOAD-Grenze. Seit bild_auf_budget_bringen jedes Bild passend
        macht, sagt dieser Vergleich nichts mehr ueber die Anzahl aus —
        geprueft wird jetzt die Aussage selbst.
        """
        from vision_images import sammle_bilder_im_budget

        import io

        from PIL import Image

        def klein():
            b = Image.new("RGB", (400, 300), "white")
            p = io.BytesIO(); b.save(p, format="PNG")
            return p.getvalue()

        uris, verworfen = sammle_bilder_im_budget([klein() for _ in range(4)],
                                                  VISION_MAX_TOTAL_IMAGE_BYTES)
        assert len(uris) == 4 and verworfen == 0

    def test_das_alte_verhalten_haette_die_grenze_gesprengt(self):
        """Haelt die Groessenordnung fest, um die es ging.

        AENDERUNG [26.08.2026]: Die historische Zahl steht jetzt ausdruecklich
        da, statt aus VISION_MAX_IMAGE_SIZE gelesen zu werden. Der Test sollte
        den VERGANGENEN Fall festhalten; solange er die aktuelle Konstante
        benutzte, aenderte er mit jeder Anpassung seine eigene Aussage — und
        schlug fehl, als die Einzelbildgrenze auf 3 MB sank, obwohl an dem
        beschriebenen Vorfall nichts anders geworden war.
        """
        EINZELBILD_GRENZE_BIS_26_08_2026 = 10_000_000
        base64_faktor = 4 / 3
        assert 5 * EINZELBILD_GRENZE_BIS_26_08_2026 * base64_faktor > 30_000_000


def _budget_anwenden(uris: list[str]) -> tuple[list[str], int]:
    """Bildet die Auswahllogik aus llm_vision nach.

    Bewusst nachgebaut statt die async-Funktion aufzurufen: dort haengen
    Crawler, Netzwerk und Modellaufruf mit dran. Geprueft wird die
    Entscheidungsregel; dass llm_vision sie benutzt, sichert
    test_llm_vision_nutzt_das_budget ab.
    """
    gewaehlt, gesamt, verworfen = [], 0, 0
    for uri in uris:
        if gesamt + len(uri) > VISION_MAX_TOTAL_IMAGE_BYTES:
            verworfen += 1
            continue
        gewaehlt.append(uri)
        gesamt += len(uri)
    return gewaehlt, verworfen


class TestBudgetlogik:
    def test_kleine_bilder_kommen_alle_durch(self):
        # AENDERUNG [26.08.2026]: 1 MB -> 400 KB je Bild. Mit dem auf 4 MB
        # gesenkten Budget sind fuenf Bilder à 1 MB nicht mehr "klein" —
        # der Test haette sonst geprueft, ob das Budget wirkungslos ist.
        uris = ["x" * 400_000 for _ in range(5)]
        gewaehlt, verworfen = _budget_anwenden(uris)
        assert len(gewaehlt) == 5
        assert verworfen == 0

    def test_grosse_bilder_werden_abgeschnitten(self):
        """Der reale Fall: fuenf Bilder von je 8 MB."""
        uris = ["x" * 8_000_000 for _ in range(5)]
        gewaehlt, verworfen = _budget_anwenden(uris)
        assert sum(len(u) for u in gewaehlt) <= VISION_MAX_TOTAL_IMAGE_BYTES
        assert verworfen == 5 - len(gewaehlt)

    def test_die_summe_bleibt_immer_im_budget(self):
        for groesse in (500_000, 3_000_000, 9_000_000, 19_000_000):
            gewaehlt, _ = _budget_anwenden(["x" * groesse] * 5)
            assert sum(len(u) for u in gewaehlt) <= VISION_MAX_TOTAL_IMAGE_BYTES

    def test_erstes_bild_kommt_durch_auch_wenn_es_gross_ist(self):
        """Die Bilder sind nach Relevanz sortiert — das beste zuerst."""
        gewaehlt, _ = _budget_anwenden(["x" * (VISION_MAX_TOTAL_IMAGE_BYTES - 10)])
        assert len(gewaehlt) == 1

    def test_ein_uebergrosses_bild_wird_ausgelassen_statt_zu_sprengen(self):
        gewaehlt, verworfen = _budget_anwenden(["x" * 25_000_000])
        assert gewaehlt == []
        assert verworfen == 1

    def test_kleineres_bild_nach_einem_uebergrossen_kommt_noch_durch(self):
        """Ein Ausreisser darf nicht die ganze Seite kosten."""
        gewaehlt, _ = _budget_anwenden(["x" * 25_000_000, "x" * 1_000_000])
        assert len(gewaehlt) == 1

    def test_leere_liste(self):
        assert _budget_anwenden([]) == ([], 0)


class TestVerdrahtung:
    def test_llm_vision_nutzt_das_budget(self):
        import inspect

        import llm_vision

        quelle = inspect.getsource(llm_vision)
        assert "VISION_MAX_TOTAL_IMAGE_BYTES" in quelle, (
            "llm_vision prueft das Gesamtbudget nicht"
        )

    def test_auch_der_screenshot_faellt_unter_das_budget(self):
        import inspect

        import llm_vision

        # AENDERUNG [26.08.2026]: Anker von "screenshot_uri" auf
        # "has_screenshot" umgestellt. Der Rueckfallweg baut die Data-URI
        # nicht mehr selbst, sondern reicht die Bytes durch
        # bild_auf_budget_bringen — die Absicht des Tests ist unveraendert,
        # nur der Variablenname war verschwunden.
        quelle = inspect.getsource(llm_vision._try_vision_extraction)
        nach_screenshot = quelle[quelle.index("has_screenshot:"):]
        assert "VISION_MAX_TOTAL_IMAGE_BYTES" in nach_screenshot, (
            "Der Screenshot-Rueckfallweg umgeht das Budget"
        )

    def test_ausgelassene_bilder_werden_protokolliert(self):
        """Sonst sieht eine Seite mit abgeschnittener Bildauswahl genauso aus
        wie eine ohne Bilder."""
        import inspect

        import llm_vision

        quelle = inspect.getsource(llm_vision._try_vision_extraction)
        assert "vision_bilder_ausgelassen" in quelle


@pytest.mark.parametrize("anzahl,groesse", [(5, 8_000_000), (3, 12_000_000),
                                            (2, 15_000_000)])
def test_kein_fall_sprengt_die_anbietergrenze(anzahl, groesse):
    """Die Kombinationen, die vorher zu HTTP 413 gefuehrt haetten."""
    gewaehlt, _ = _budget_anwenden(["x" * groesse] * anzahl)
    assert sum(len(u) for u in gewaehlt) < 30_000_000
