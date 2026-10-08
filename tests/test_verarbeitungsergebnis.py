"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests fuer die gemeinsame Ergebnismeldung und ihre drei
              Verwendungsstellen.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Innerhalb von zwei Tagen ist DREIMAL derselbe Fehler aufgetreten:
#   save_importer_lots   meldete 2 Lots,   gespeichert waren 0
#   save_lots            meldete 1233 Lots, gespeichert 1078
#   _apply_gap_fill      meldete 2355 Felder, gefuellt rund 209
# Jedes Mal wurde die ABSICHT gezaehlt statt der WIRKUNG. Diese Tests halten
# die gemeinsame Form fest, damit es kein viertes Mal gibt.

import pytest

from verarbeitungsergebnis import Verarbeitungsergebnis


class TestZaehlung:
    def test_frisches_ergebnis_ist_leer(self):
        e = Verarbeitungsergebnis()
        assert e.erledigt == 0
        assert e.verworfen == {}
        assert e.betrachtet == 0

    def test_zaehlen(self):
        e = Verarbeitungsergebnis()
        e.zaehle()
        e.zaehle(4)
        assert e.erledigt == 5

    def test_verwerfen_sammelt_je_grund(self):
        e = Verarbeitungsergebnis()
        e.verwirf("duplikat")
        e.verwirf("duplikat")
        e.verwirf("ohne_feld")
        assert e.verworfen == {"duplikat": 2, "ohne_feld": 1}

    def test_verwerfen_ohne_grund_ist_verboten(self):
        """Ein Verwerfen ohne Begruendung waere genau der stille Verlust, um
        den es hier geht."""
        e = Verarbeitungsergebnis()
        with pytest.raises(ValueError):
            e.verwirf("")

    def test_betrachtet_ist_die_summe(self):
        e = Verarbeitungsergebnis()
        e.zaehle(3)
        e.verwirf("a", 2)
        e.verwirf("b")
        assert e.betrachtet == 6

    def test_uebernehmen_fuehrt_teilergebnisse_zusammen(self):
        gesamt = Verarbeitungsergebnis()
        for _ in range(3):
            teil = Verarbeitungsergebnis()
            teil.zaehle(2)
            teil.verwirf("bereits_belegt")
            gesamt.uebernimm(teil)
        assert gesamt.erledigt == 6
        assert gesamt.verworfen == {"bereits_belegt": 3}

    def test_als_dict_hat_die_erwartete_form(self):
        e = Verarbeitungsergebnis()
        e.zaehle(2)
        e.verwirf("duplikat")
        assert e.als_dict() == {"gespeichert": 2, "verworfen": {"duplikat": 1}}

    def test_schluessel_ist_waehlbar(self):
        """Bei Feldern heisst es 'gefuellt', bei Lots 'gespeichert'."""
        e = Verarbeitungsergebnis()
        e.zaehle(7)
        assert e.als_dict("gefuellt") == {"gefuellt": 7, "verworfen": {}}

    def test_als_dict_liefert_eine_kopie(self):
        """Sonst koennte ein Aufrufer den Zaehlerstand nachtraeglich aendern."""
        e = Verarbeitungsergebnis()
        e.verwirf("x")
        d = e.als_dict()
        d["verworfen"]["x"] = 99
        assert e.verworfen == {"x": 1}


class TestAlleDreiStellenNutzenDieForm:
    """Ohne diese Pruefung driften die drei Stellen wieder auseinander."""

    def test_save_lots(self):
        from database import get_db
        from lot_persistence import save_lots

        try:
            assert save_lots([], "X") == {"gespeichert": 0, "verworfen": {}}
        finally:
            with get_db() as conn:
                conn.execute("DELETE FROM roaster_lot_raw")

    def test_save_importer_lots(self):
        from llm_importer import save_importer_lots

        assert save_importer_lots([], "X") == {"gespeichert": 0, "verworfen": {}}

    def test_apply_gap_fill_liefert_ein_ergebnisobjekt(self):
        import inspect

        from routes_gapfill import _apply_gap_fill

        rueckgabe = inspect.signature(_apply_gap_fill).return_annotation
        assert rueckgabe is Verarbeitungsergebnis or \
            rueckgabe == "Verarbeitungsergebnis", rueckgabe

    def test_keine_stelle_zaehlt_mehr_die_angebotenen_felder(self):
        """`return len(...)` ueber die Eingabe war die Wurzel aller drei Faelle.

        Geprueft wird der SYNTAXBAUM, nicht der Text: die Begruendung im
        Docstring nennt das alte Muster ausdruecklich und wuerde eine
        Textsuche stets ausloesen.
        """
        import ast
        import inspect
        import textwrap

        import routes_gapfill

        for funktion in (routes_gapfill._apply_gap_fill,):
            baum = ast.parse(textwrap.dedent(inspect.getsource(funktion)))
            for knoten in ast.walk(baum):
                if not isinstance(knoten, ast.Return):
                    continue
                wert = knoten.value
                ist_len = (isinstance(wert, ast.Call)
                           and isinstance(wert.func, ast.Name)
                           and wert.func.id == "len")
                assert not ist_len, (
                    f"{funktion.__name__} zaehlt wieder die Eingabemenge "
                    f"statt der Wirkung (Zeile {knoten.lineno})"
                )


class TestGapFillZaehltNurEchteFuellungen:
    """Der konkrete Fall vom 26.08.2026: 2355 gemeldet, rund 209 gefuellt.

    Ursache war COALESCE — es ueberschreibt vorhandene Werte nicht, der
    Zaehler nahm sie aber trotzdem mit. Die Zahl las sich wie ein grosser
    Erfolg und verdeckte, dass volume_kg praktisch nicht beschaffbar ist
    (+1 von rund 400 Versuchen).
    """

    @pytest.fixture(autouse=True)
    def _aufraeumen(self):
        yield
        from database import get_db

        with get_db() as conn:
            conn.execute("DELETE FROM roaster_lot_clean")
            conn.execute("DELETE FROM roaster_lot_raw")

    def _lot(self, **felder):
        from database import get_db

        basis = {"roaster_name": "T", "coffee_name": "Huila",
                 "source_url": "https://x.de/1", "processed": 1}
        basis.update(felder)
        spalten = ", ".join(basis)
        with get_db() as conn:
            cur = conn.execute(
                f"INSERT INTO roaster_lot_raw ({spalten})"
                f" VALUES ({', '.join('?' for _ in basis)})",
                tuple(basis.values()))
            return cur.lastrowid

    def _fuelle(self, lot_id, angebot):
        from database import get_db
        from routes_gapfill import _apply_gap_fill

        with get_db() as conn:
            return _apply_gap_fill(conn, lot_id, angebot)

    def test_leeres_feld_wird_gefuellt_und_gezaehlt(self):
        lot = self._lot(price_fob=None)
        e = self._fuelle(lot, {"price_fob": 6.5})
        assert e.erledigt == 1
        assert e.verworfen == {}

    def test_belegtes_feld_zaehlt_NICHT_als_gefuellt(self):
        """Genau hier lag die elffache Ueberschaetzung."""
        lot = self._lot(price_fob=6.5)
        e = self._fuelle(lot, {"price_fob": 9.9})
        assert e.erledigt == 0, "Ein bereits belegtes Feld ist keine Fuellung"
        assert e.verworfen == {"bereits_belegt": 1}

    def test_belegter_wert_bleibt_unveraendert(self):
        from database import get_db

        lot = self._lot(price_fob=6.5)
        self._fuelle(lot, {"price_fob": 9.9})
        with get_db() as conn:
            assert conn.execute(
                "SELECT price_fob FROM roaster_lot_raw WHERE id = ?",
                (lot,)).fetchone()[0] == 6.5

    def test_gemischtes_angebot_wird_getrennt_gezaehlt(self):
        lot = self._lot(price_fob=6.5, volume_kg=None, region=None)
        e = self._fuelle(lot, {"price_fob": 9.9, "volume_kg": 690.0,
                               "region": "Huila"})
        assert e.erledigt == 2
        assert e.verworfen == {"bereits_belegt": 1}
        assert e.betrachtet == 3

    def test_leeres_angebot(self):
        lot = self._lot()
        assert self._fuelle(lot, {}).erledigt == 0

    def test_felder_ausserhalb_der_whitelist_werden_ignoriert(self):
        """SQL-Injection-Schutz — nur bekannte Spalten duerfen geschrieben werden."""
        lot = self._lot()
        e = self._fuelle(lot, {"id": 999, "gibt_es_nicht": "x"})
        assert e.erledigt == 0

    def test_verschwundenes_lot_wird_gemeldet(self):
        e = self._fuelle(999999, {"price_fob": 6.5})
        assert e.erledigt == 0
        assert e.verworfen == {"lot_verschwunden": 1}

    def test_leerer_text_gilt_als_ungefuellt(self):
        lot = self._lot(region="")
        assert self._fuelle(lot, {"region": "Huila"}).erledigt == 1
