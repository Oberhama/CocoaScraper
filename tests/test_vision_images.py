"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests fuer die Bildauswahl vor der Vision-Extraktion —
              Formaterkennung, Relevanzfilter und Verkleinerung.
"""
# AENDERUNG [25.08.2026]: Neue Datei — Welle 6.2 des Fix-Plans.
# vision_images.py lag bei 14 %. Der Filter bestimmt, welche Bilder an das
# Vision-Modell gehen — jedes Bild kostet Geld, und ein zu enger Filter laesst
# genau die Tabelle liegen, wegen der die Vision-Stufe ueberhaupt existiert.

import io

import pytest

from vision_images import (
    _MAGIC_BYTES,
    _content_type_aus_bytes,
    _filter_data_images,
    _resize_image_bytes,
)

PIL = pytest.importorskip("PIL", reason="Pillow nicht installiert")


def _bild_bytes(breite=100, hoehe=100, fmt="PNG"):
    from PIL import Image

    puffer = io.BytesIO()
    Image.new("RGB", (breite, hoehe), "white").save(puffer, format=fmt)
    return puffer.getvalue()


class TestContentTypeAusBytes:
    @pytest.mark.parametrize("signatur,typ", _MAGIC_BYTES)
    def test_magic_bytes_werden_erkannt(self, signatur, typ):
        assert _content_type_aus_bytes(signatur + b"\x00" * 20) == typ

    def test_webp_wird_erkannt(self):
        daten = b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP" + b"\x00" * 10
        assert _content_type_aus_bytes(daten) == "image/webp"

    def test_unbekanntes_format_faellt_auf_png(self):
        """Dokumentierter FALLBACK — bewusst, nicht versehentlich."""
        assert _content_type_aus_bytes(b"\x00\x01\x02\x03irgendwas") == "image/png"

    def test_leere_bytes_werfen_nicht(self):
        assert _content_type_aus_bytes(b"") == "image/png"

    def test_echtes_png_wird_erkannt(self):
        assert _content_type_aus_bytes(_bild_bytes()) == "image/png"

    def test_echtes_jpeg_wird_erkannt(self):
        assert _content_type_aus_bytes(_bild_bytes(fmt="JPEG")) == "image/jpeg"


class TestFilterDataImages:
    def test_ohne_bilder(self):
        assert _filter_data_images({}, "https://x.de") == []
        assert _filter_data_images({"images": []}, "https://x.de") == []

    def test_bild_ohne_src_wird_uebersprungen(self):
        assert _filter_data_images({"images": [{"alt": "transparency"}]}, "") == []

    def test_kleines_icon_ohne_stichwort_faellt_raus(self):
        media = {"images": [{"src": "/icon.png", "width": 32, "alt": "Logo"}]}
        assert _filter_data_images(media, "") == []

    def test_stichwort_genuegt_auch_ohne_groesse(self):
        media = {"images": [{"src": "/x.png", "alt": "Transparency Report 2024"}]}
        assert len(_filter_data_images(media, "")) == 1

    def test_grosses_bild_ohne_stichwort_kommt_durch(self):
        """Grosse Bilder sind oft Tabellen-Screenshots ohne sprechendes alt."""
        media = {"images": [{"src": "/x.png", "width": 1200, "alt": ""}]}
        assert len(_filter_data_images(media, "")) == 1

    def test_breite_als_zeichenkette(self):
        """Crawl4AI liefert width gelegentlich als String."""
        media = {"images": [{"src": "/x.png", "width": "1200", "alt": ""}]}
        assert len(_filter_data_images(media, "")) == 1

    def test_unbrauchbare_breite_wirft_nicht(self):
        media = {"images": [{"src": "/x.png", "width": "gross", "alt": "sourcing"}]}
        assert len(_filter_data_images(media, "")) == 1

    def test_hoechstens_fuenf_bilder(self):
        """Kostendeckel — eine Seite mit 50 Tabellen darf nicht 50 Calls ausloesen."""
        media = {"images": [
            {"src": f"/t{i}.png", "width": 1200, "alt": "transparency data table"}
            for i in range(20)
        ]}
        assert len(_filter_data_images(media, "")) == 5

    def test_bestes_bild_steht_vorn(self):
        media = {"images": [
            {"src": "/klein.png", "width": 450, "alt": ""},
            {"src": "/gross-daten.png", "width": 1600, "alt": "FOB price table"},
        ]}
        ergebnis = _filter_data_images(media, "")
        assert ergebnis[0]["src"] == "/gross-daten.png"

    def test_score_wird_mitgegeben(self):
        media = {"images": [{"src": "/x.png", "width": 1200, "alt": "sourcing"}]}
        assert _filter_data_images(media, "")[0]["_vision_score"] > 0


class TestResizeImageBytes:
    def test_kleines_bild_bleibt_unveraendert(self):
        roh = _bild_bytes(100, 100)
        assert _resize_image_bytes(roh, max_dim=2048) == roh

    def test_grosses_bild_wird_verkleinert(self):
        from PIL import Image

        roh = _bild_bytes(3000, 1500)
        klein = _resize_image_bytes(roh, max_dim=1024)
        assert max(Image.open(io.BytesIO(klein)).size) <= 1024

    def test_seitenverhaeltnis_bleibt(self):
        from PIL import Image

        klein = _resize_image_bytes(_bild_bytes(4000, 2000), max_dim=1000)
        b, h = Image.open(io.BytesIO(klein)).size
        assert abs(b / h - 2.0) < 0.05

    def test_defektes_bild_wird_unveraendert_zurueckgegeben(self):
        """Lieber das Original weiterreichen als den Crawl abbrechen."""
        muell = b"kein bild"
        try:
            assert _resize_image_bytes(muell) == muell
        except Exception as exc:
            pytest.fail(f"Verkleinerung darf nicht werfen: {exc}")
