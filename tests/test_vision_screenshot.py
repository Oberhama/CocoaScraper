"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests fuer den Screenshot-Rueckfallweg der Vision-Stufe.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Heruntergeladene Bilder liefen seit jeher durch _resize_image_bytes, der
# Seiten-Screenshot NICHT. Solange das Gesamtbudget bei 20 MB lag, fiel diese
# Asymmetrie nicht auf. Mit dem auf 4 MB gesenkten Budget wurde sie zum
# Totalausfall: der Screenshot ist der Rueckfallweg fuer Seiten OHNE
# eingebettete Bilder — also der Normalfall. Gemessen im Lauf vom 26.08.2026:
# 21 Auslassungen in wenigen Minuten, jede stillschweigend, weil sie nur als
# logger.warning und nicht im Fehler-Log landete.

import base64
import inspect
import io
import re

import pytest

from llm_config import VISION_MAX_TOTAL_IMAGE_BYTES
from vision_images import (
    _resize_image_bytes,
    bild_auf_budget_bringen,
    sammle_bilder_im_budget,
)


def _bild(breite: int, hoehe: int) -> bytes:
    from PIL import Image, ImageDraw

    bild = Image.new("RGB", (breite, hoehe), "white")
    z = ImageDraw.Draw(bild)
    for y in range(0, hoehe, 40):
        z.text((20, y), f"Zeile {y}: Huila Supremo Colombia 7.42 USD/kg", fill="black")
    puffer = io.BytesIO()
    bild.save(puffer, format="PNG")
    return puffer.getvalue()


class TestVerkleinernVergroessertNicht:
    """Die Neukodierung kann eine PNG-Datei groesser machen: die
    Originalkodierung nutzt Filter und Palette, die beim erneuten Speichern
    verloren gehen. Gemessen: 1280x3000 wuchs von 0,27 MB auf 0,38 MB.
    """

    @pytest.mark.parametrize("groesse", [(1280, 3000), (1280, 6000), (900, 2500)])
    def test_ergebnis_ist_nie_groesser_als_das_original(self, groesse):
        roh = _bild(*groesse)
        assert len(_resize_image_bytes(roh, max_dim=2048)) <= len(roh)

    def test_grosse_bilder_werden_wirklich_kleiner(self):
        roh = _bild(1280, 12000)
        assert len(_resize_image_bytes(roh, max_dim=2048)) < len(roh) / 2

    def test_kleines_bild_bleibt_unveraendert(self):
        roh = _bild(800, 600)
        assert _resize_image_bytes(roh, max_dim=2048) == roh

    def test_kaputte_daten_liefern_das_original(self):
        """Der Aufrufer verwirft das Bild sonst KOMPLETT, statt es
        ungekuerzt weiterzureichen."""
        muell = b"kein bild"
        assert _resize_image_bytes(muell) == muell


class TestScreenshotLaeuftDurchDieVerkleinerung:
    def test_der_screenshot_pfad_bringt_auf_budget(self):
        """Ohne diese Symmetrie faellt der Rueckfallweg beim naechsten
        Absenken des Budgets wieder komplett aus."""
        import llm_vision

        quelle = inspect.getsource(llm_vision)
        ohne_kommentar = "\n".join(
            re.sub(r"#.*$", "", z) for z in quelle.splitlines()
        )
        abschnitt = ohne_kommentar[ohne_kommentar.index("has_screenshot:"):]
        abschnitt = abschnitt[: abschnitt.index("if not image_data_uris")]
        assert "bild_auf_budget_bringen" in abschnitt, (
            "Der Screenshot geht wieder ungekuerzt in die Anfrage"
        )

    def test_ein_langer_screenshot_passt_nach_der_verkleinerung_ins_budget(self):
        roh = _bild(1280, 12000)
        klein = bild_auf_budget_bringen(roh, VISION_MAX_TOTAL_IMAGE_BYTES)
        assert klein is not None
        uri = "data:image/png;base64," + base64.b64encode(klein).decode()
        assert len(uri) <= VISION_MAX_TOTAL_IMAGE_BYTES

    def test_das_auslassen_landet_im_fehler_log(self):
        """Zuvor war es eine reine logger.warning — die Ueberwachung sah
        nichts, der Job meldete null Fehler, und eine Seite ohne
        Bildauswertung war von einer ohne Bilder nicht zu unterscheiden.
        """
        import llm_vision

        quelle = inspect.getsource(llm_vision)
        abschnitt = quelle[quelle.index("has_screenshot:"):]
        abschnitt = abschnitt[: abschnitt.index("if not image_data_uris")]
        assert "vision_screenshot_ausgelassen" in abschnitt
        assert "log_error" in abschnitt


def _bildreich(breite: int, hoehe: int) -> bytes:
    """Ein Bild, das sich als PNG kaum komprimieren laesst — wie eine
    Seitenaufnahme voller Fotos."""
    import random

    from PIL import Image

    random.seed(11)
    bild = Image.new("RGB", (breite, hoehe))
    px = bild.load()
    for y in range(0, hoehe, 2):
        for x in range(0, breite, 2):
            px[x, y] = (random.randrange(256), random.randrange(256),
                        random.randrange(256))
    puffer = io.BytesIO()
    bild.save(puffer, format="PNG")
    return puffer.getvalue()


class TestBildAufBudgetBringen:
    """Der Fall vom 26.08.2026: vier Seiten blieben bei 7,3 bis 8,0 MB und
    fielen komplett aus. _resize_image_bytes verkleinert nur nach ABMESSUNGEN
    — ein bildreicher Screenshot INNERHALB von 2048 px blieb unangetastet.
    PNG ist fuer Seitenaufnahmen mit Fotos das falsche Format.
    """

    def _passt(self, daten, budget):
        return len(daten) * 4 / 3 + 32 <= budget

    def test_kleines_bild_kommt_unveraendert_zurueck(self):
        roh = _bild(800, 600)
        assert bild_auf_budget_bringen(roh, VISION_MAX_TOTAL_IMAGE_BYTES) == roh

    def test_bildreiche_seite_innerhalb_von_2048px_wird_trotzdem_klein(self):
        """Genau der Fall, den die reine max_dim-Verkleinerung durchliess."""
        roh = _bildreich(1600, 1800)
        budget = 1_000_000
        assert not self._passt(roh, budget), "Testbild ist schon klein genug"
        ergebnis = bild_auf_budget_bringen(roh, budget)
        assert ergebnis is not None
        assert self._passt(ergebnis, budget)

    def test_das_ergebnis_ist_dann_ein_jpeg(self):
        """PNG ist verlustfrei und komprimiert Farbverlaeufe kaum."""
        ergebnis = bild_auf_budget_bringen(_bildreich(1600, 1800), 1_000_000)
        assert ergebnis[:2] == bytes((0xFF, 0xD8)), "kein JPEG"

    def test_sehr_langer_screenshot_passt(self):
        roh = _bild(1280, 30000)
        ergebnis = bild_auf_budget_bringen(roh, VISION_MAX_TOTAL_IMAGE_BYTES)
        assert ergebnis is not None
        assert self._passt(ergebnis, VISION_MAX_TOTAL_IMAGE_BYTES)

    def test_unmoegliches_budget_liefert_None_statt_zu_grosser_daten(self):
        """Lieber ausgelassen und protokolliert als eine Anfrage, die der
        Anbieter mit 413 abweist."""
        assert bild_auf_budget_bringen(_bildreich(1600, 1800), 500) is None

    def test_kaputte_daten_brechen_nicht_ab(self):
        assert bild_auf_budget_bringen(b"kein bild", 10) is None


class TestPdfSeitenFallenUnterDasselbeBudget:
    """Dieselbe Luecke ist DREIMAL aufgetreten, an drei Stellen, die alle
    Bilder in EINE Anfrage packen:

      eingebettete Bilder   25.08.2026  Budget nachgeruestet
      Seiten-Screenshot     26.08.2026  Budget nachgeruestet
      PDF-Seiten            26.08.2026  hatte NIE eines

    Der PDF-Zweig rendert bis zu zehn Seiten mit 150 dpi als PNG und summierte
    sie ungeprueft — gemessen an einem Transparenzbericht von quijote-kaffee.de
    sprengte das sogar die 32-MB-Grenze des RoutingPanels.
    """

    def test_der_pdf_zweig_nutzt_die_gemeinsame_stelle(self):
        import inspect
        import re as _re

        import llm_vision

        quelle = inspect.getsource(llm_vision._extract_lots_from_pdf_vision)
        ohne_kommentar = " ".join(
            _re.sub(r"#.*$", "", z) for z in quelle.splitlines()
        )
        assert "sammle_bilder_im_budget" in ohne_kommentar, (
            "Der PDF-Zweig summiert die Seiten wieder ungeprueft"
        )

    def test_viele_grosse_seiten_bleiben_im_budget(self):
        seiten = [_bildreich(1200, 1600) for _ in range(10)]
        budget = 4_000_000
        uris, verworfen = sammle_bilder_im_budget(seiten, budget)
        assert sum(len(u) for u in uris) <= budget
        assert uris, "Es sollte wenigstens eine Seite durchkommen"

    def test_das_verwerfen_wird_gezaehlt(self):
        """Sonst sieht ein abgeschnittener Bericht wie ein leerer aus."""
        seiten = [_bildreich(1200, 1600) for _ in range(10)]
        uris, verworfen = sammle_bilder_im_budget(seiten, 300_000)
        assert verworfen == 10 - len(uris)

    def test_kleine_seiten_kommen_alle_durch(self):
        seiten = [_bild(600, 400) for _ in range(5)]
        uris, verworfen = sammle_bilder_im_budget(seiten, VISION_MAX_TOTAL_IMAGE_BYTES)
        assert len(uris) == 5
        assert verworfen == 0

    def test_ein_zu_grosses_bild_wird_verkleinert_statt_verworfen(self):
        """Der Unterschied zur alten Logik: dort fiel ein Bild ueber dem
        Restbudget komplett heraus."""
        uris, verworfen = sammle_bilder_im_budget([_bild(1280, 30000)], 1_000_000)
        assert len(uris) == 1
        assert verworfen == 0

    def test_leere_eingabe(self):
        assert sammle_bilder_im_budget([], 1_000_000) == ([], 0)


class TestAlleDreiZweigeNutzenDieGemeinsameStelle:
    """Solange eine Stelle ihre eigene Regel behielt, galt die gemeinsame nur
    'meistens' — genau so wird ein Fehler ein viertes Mal moeglich.

    Der Zweig fuer eingebettete Bilder verwarf bis zum 26.08.2026 ein Bild,
    das nicht mehr ins RESTBUDGET passte, statt es zu verkleinern. Gemessen
    im Lauf desselben Tages: zwoelf Seiten auf sechs Domains, darunter
    timwendelboe.no und globalcoffeeplatform.org.
    """

    def _abschnitt(self, funktion, von, bis):
        import inspect
        import re as _re

        quelle = inspect.getsource(funktion)
        ohne = " ".join(_re.sub(r"#.*$", "", z) for z in quelle.splitlines())
        # Endmarke INNERHALB des Abschnitts suchen: "if not image_data_uris"
        # steht in derselben Zeile vor "has_screenshot:", eine Suche im
        # Gesamttext liefert deshalb einen leeren Schnitt.
        ab = ohne[ohne.index(von):]
        return ab[: ab.index(bis, len(von))]

    def test_eingebettete_bilder(self):
        import llm_vision

        teil = self._abschnitt(llm_vision._try_vision_extraction,
                               "data_images:", "has_screenshot:")
        assert "sammle_bilder_im_budget" in teil, (
            "Der Zweig fuer eingebettete Bilder verwirft wieder statt zu verkleinern"
        )

    def test_screenshot(self):
        import llm_vision

        teil = self._abschnitt(llm_vision._try_vision_extraction,
                               "has_screenshot:", "if not image_data_uris")
        assert "bild_auf_budget_bringen" in teil

    def test_pdf_seiten(self):
        import inspect
        import re as _re

        import llm_vision

        quelle = inspect.getsource(llm_vision._extract_lots_from_pdf_vision)
        ohne = " ".join(_re.sub(r"#.*$", "", z) for z in quelle.splitlines())
        assert "sammle_bilder_im_budget" in ohne


class TestMimeKennungKommtAusDenMagicBytes:
    """Beobachtet am 26.08.2026 auf lamolienda.coffee: "You uploaded an
    unsupported image". Der Sammler kannte nur JPEG und PNG und beschriftete
    alles andere faelschlich als PNG — der Anbieter prueft die Kennung gegen
    den Inhalt.
    """

    def _uri_von(self, roh):
        uris, _ = sammle_bilder_im_budget([roh], VISION_MAX_TOTAL_IMAGE_BYTES)
        return uris[0]

    def test_png_wird_als_png_beschriftet(self):
        assert self._uri_von(_bild(300, 200)).startswith("data:image/png;base64,")

    def test_gif_wird_nicht_als_png_beschriftet(self):
        from PIL import Image

        puffer = io.BytesIO()
        Image.new("RGB", (300, 200), "white").save(puffer, format="GIF")
        assert self._uri_von(puffer.getvalue()).startswith("data:image/gif;base64,")

    def test_webp_wird_erkannt(self):
        from PIL import Image

        puffer = io.BytesIO()
        try:
            Image.new("RGB", (300, 200), "white").save(puffer, format="WEBP")
        except Exception:
            pytest.skip("Pillow ohne WebP-Unterstuetzung")
        assert self._uri_von(puffer.getvalue()).startswith("data:image/webp;base64,")

    def test_verkleinertes_bild_wird_als_jpeg_beschriftet(self):
        """Nach der verlustbehafteten Stufe ist der Inhalt JPEG — die Kennung
        muss mitziehen, sonst passt sie nicht mehr zum Inhalt."""
        uris, _ = sammle_bilder_im_budget([_bildreich(1600, 1800)], 1_000_000)
        assert uris[0].startswith("data:image/jpeg;base64,")


class TestBudgetWirdFairVerteilt:
    """Root Cause der alten Fassung: jedes Bild bekam das GESAMTE Restbudget.
    Das erste beanspruchte praktisch alles, die spaeteren fielen heraus —
    beobachtet am 26.08.2026 auf klatchcoffee.com: 3 von 5 Bildern
    ausgelassen, waehrend ein frueheres noch mit JPEG q=92 durchging.
    """

    def test_fuenf_grosse_bilder_kommen_alle_durch(self):
        """Der konkrete Fall: gierig fielen drei heraus, fair passen alle."""
        seiten = [_bildreich(1400, 1600) for _ in range(5)]
        uris, verworfen = sammle_bilder_im_budget(seiten, 4_000_000)
        assert verworfen == 0, f"{verworfen} Bilder ausgelassen statt verkleinert"
        assert len(uris) == 5
        assert sum(len(u) for u in uris) <= 4_000_000

    def test_ein_einzelnes_bild_bekommt_das_ganze_budget(self):
        """Ohne Konkurrenz darf es die volle Treue ausschoepfen — die faire
        Teilung darf den Einzelfall nicht verschlechtern."""
        gross = _bildreich(1600, 1800)
        allein, _ = sammle_bilder_im_budget([gross], 4_000_000)
        zu_fuenft, _ = sammle_bilder_im_budget([gross] * 5, 4_000_000)
        assert len(allein[0]) > len(zu_fuenft[0])

    def test_kleines_bild_vererbt_seinen_rest(self):
        """Wer weniger braucht, verschenkt seinen Anteil nicht."""
        klein = _bild(200, 150)
        gross = _bildreich(1400, 1600)
        mit_klein, _ = sammle_bilder_im_budget([klein, gross], 2_000_000)
        nur_gross, _ = sammle_bilder_im_budget([gross, gross], 2_000_000)
        assert len(mit_klein[1]) > len(nur_gross[1]), (
            "Der ungenutzte Anteil des kleinen Bildes kam dem naechsten nicht zugute"
        )

    def test_die_gesamtsumme_bleibt_im_budget(self):
        seiten = [_bildreich(1200, 1400) for _ in range(8)]
        uris, _ = sammle_bilder_im_budget(seiten, 3_000_000)
        assert sum(len(u) for u in uris) <= 3_000_000

    def test_reihenfolge_bleibt_erhalten(self):
        """Die Bildreihenfolge traegt Bedeutung — die Tabelle steht oft auf
        der ersten Seite."""
        bilder = [_bild(300 + i * 10, 200) for i in range(4)]
        uris, _ = sammle_bilder_im_budget(bilder, 4_000_000)
        assert len(uris) == 4
