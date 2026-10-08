"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests fuer die Normalisierung von Laendernamen — insbesondere
              deutsche Umlaute gegenueber der umschriebenen Form.
"""
# AENDERUNG [26.08.2026]: Neue Datei — aus tests/test_helpers.py ausgelagert
# (500-Zeilen-Regel).

class TestUmlauteInLaendernamen:
    """Gefunden bei der Pruefung des Crawls vom 25.08.2026.

    COUNTRY_MAP fuehrt deutsche Laendernamen in der UMSCHRIEBENEN Form
    ('aethiopien'). Schreibt eine Quelle den Namen mit Umlaut — also so, wie
    er im Deutschen gesetzt wird —, griff die Zuordnung nicht. Zwei Lots
    trugen 'Äthiopien' neben 144 mit 'Ethiopia'; in einer Auswertung nach
    Herkunft waeren das zwei verschiedene Laender.
    """

    def test_umlautform_wird_wie_die_umschriebene_behandelt(self):
        from helpers import normalize_country

        assert normalize_country("Äthiopien") == normalize_country("Aethiopien")
        assert normalize_country("Äthiopien") == "Ethiopia"

    def test_tuerkiye(self):
        from helpers import normalize_country

        assert normalize_country("Türkiye") == normalize_country("Tuerkiye")

    def test_leerzeichen_und_grossschreibung_stoeren_nicht(self):
        from helpers import normalize_country

        assert normalize_country("  ÄTHIOPIEN  ") == "Ethiopia"

    def test_bekannte_namen_bleiben_unveraendert(self):
        from helpers import normalize_country

        for name in ("Ethiopia", "Colombia", "Brazil", "Kenya"):
            assert normalize_country(name) == name

    def test_unbekannter_name_bleibt_erhalten(self):
        """Kein stilles Verwerfen — nur getrimmt."""
        from helpers import normalize_country

        assert normalize_country("  Phantasieland  ") == "Phantasieland"

    def test_jeder_umschriebene_schluessel_hat_seine_umlautform(self):
        """Verhindert, dass beim Ergaenzen der Tabelle die Umlautform vergisst."""
        from helpers import normalize_country
        from lookup_data import COUNTRY_MAP

        ersatz = {"ae": "ä", "oe": "ö", "ue": "ü"}
        for schluessel, ziel in COUNTRY_MAP.items():
            for um, echt in ersatz.items():
                if um in schluessel:
                    variante = schluessel.replace(um, echt, 1)
                    assert normalize_country(variante) == ziel, (
                        f"{variante!r} wird nicht wie {schluessel!r} behandelt"
                    )
                    break
