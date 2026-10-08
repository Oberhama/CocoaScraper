"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Tests fuer die Zuordnung neu extrahierter Lots zu vorhandenen
              Datenbankzeilen im Gap-Filling.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
# Der Gap-Fill-Lauf vom 26.08.2026 fuellte nach 30 von 82 Seiten nur 8 Felder
# bei 403 betrachteten Lots. Das Log erklaerte warum:
#   144x  "kein eindeutiger Match"
#    11x  "keine Lots extrahiert"
# Die Neuextraktion LIEFERTE also — sie fand nur nicht, wohin die Daten
# gehoeren.
#
# Root Cause: _match_lot verlangte ZEICHENGLEICHHEIT des Kaffeenamens
# zwischen zwei unabhaengigen LLM-Laeufen. Dieselbe Seite liefert aber
# "Huila Supremo", "Huila Supremo, Colombia" oder "Finca La Paz Huila" —
# dasselbe Lot, nie derselbe String. ICO-Nummern sind selten, und der
# Trivialfall greift nur bei genau EINEM Lot je Seite.
#
# Die Gegenrichtung ist genauso wichtig: ein falscher Treffer schreibt fremde
# Werte in ein Lot, und anders als ein ausgelassenes Feld faellt das
# niemandem auf. Deshalb pruefen die Tests unten beide Seiten.

import pytest

from gapfill_helpers import _match_lot, _match_punkte


def _lot(**felder):
    basis = {"coffee_name": None, "origin_country": None, "producer": None,
             "report_year": None, "ico_number": None}
    basis.update(felder)
    return basis


class TestNamensvariantenWerdenErkannt:
    """Die konkreten Formen, an denen die alte Zuordnung scheiterte."""

    @pytest.mark.parametrize("variante", [
        "Huila Supremo",
        "Huila Supremo, Colombia",
        "huila supremo",
        "Supremo Huila",
        "Huila  Supremo ",
    ])
    def test_dieselbe_partie_in_anderer_schreibweise(self, variante):
        db = _lot(coffee_name="Huila Supremo", origin_country="Colombia")
        kandidaten = [
            _lot(coffee_name=variante, origin_country="Colombia", price_fob=7.42),
            _lot(coffee_name="Sidamo G2", origin_country="Ethiopia", price_fob=6.10),
        ]
        treffer = _match_lot(db, kandidaten)
        assert treffer is not None, f"'{variante}' wurde nicht zugeordnet"
        assert treffer["price_fob"] == 7.42

    def test_zusaetzliche_woerter_stoeren_nicht(self):
        db = _lot(coffee_name="Kirinyaga AA", origin_country="Kenya")
        kandidaten = [
            _lot(coffee_name="Kirinyaga AA Washed Lot 4", origin_country="Kenya",
                 price_fob=8.95),
            _lot(coffee_name="Sidamo G2", origin_country="Ethiopia"),
        ]
        assert _match_lot(db, kandidaten)["price_fob"] == 8.95


class TestFalscheTrefferWerdenVermieden:
    """Der teurere Fehler: ein falscher Treffer schreibt fremde Werte."""

    def test_zwei_aehnliche_lots_bleiben_unzugeordnet(self):
        """Zwei Partien derselben Farm mit fast gleichem Namen — hier ist
        Zurueckhaltung richtig."""
        db = _lot(coffee_name="Caballero Geisha", origin_country="Honduras")
        kandidaten = [
            _lot(coffee_name="Caballero Geisha", origin_country="Honduras",
                 price_fob=55.12),
            _lot(coffee_name="Caballero Geisha Honey", origin_country="Honduras",
                 price_fob=61.00),
        ]
        assert _match_lot(db, kandidaten) is None, (
            "Bei zwei fast gleichwertigen Kandidaten darf nicht geraten werden"
        )

    def test_voellig_anderes_lot_wird_nicht_zugeordnet(self):
        db = _lot(coffee_name="Huila Supremo", origin_country="Colombia")
        kandidaten = [_lot(coffee_name="Yirgacheffe", origin_country="Ethiopia",
                           price_fob=9.0),
                      _lot(coffee_name="Antigua", origin_country="Guatemala",
                           price_fob=8.0)]
        assert _match_lot(db, kandidaten) is None

    def test_leere_kandidatenliste(self):
        assert _match_lot(_lot(coffee_name="X"), []) is None


class TestDieStarkenSignaleBleibenVorne:
    def test_ico_nummer_schlaegt_alles(self):
        """Eine ICO-Nummer bezeichnet die Partie eindeutig."""
        db = _lot(coffee_name="Voellig anderer Name", ico_number="16CM0017")
        kandidaten = [
            _lot(coffee_name="Voellig anderer Name", price_fob=1.0),
            _lot(coffee_name="Passt nicht", ico_number="16CM0017", price_fob=7.42),
        ]
        assert _match_lot(db, kandidaten)["price_fob"] == 7.42

    def test_ein_einziger_kandidat_wird_zugeordnet(self):
        """Trivialfall: eine Seite, ein Lot."""
        db = _lot(coffee_name="Irgendwas")
        assert _match_lot(db, [_lot(coffee_name="Anders", price_fob=5.0)])["price_fob"] == 5.0

    def test_herkunft_und_jahr_stuetzen_die_zuordnung(self):
        """Signale, die das Lot ohnehin traegt — sie kosten nichts extra."""
        mit = _match_punkte(
            _lot(coffee_name="Huila", origin_country="Colombia", report_year=2024),
            _lot(coffee_name="Huila", origin_country="Colombia", report_year=2024))
        ohne = _match_punkte(
            _lot(coffee_name="Huila"),
            _lot(coffee_name="Huila"))
        assert mit > ohne

    def test_widersprechende_herkunft_senkt_die_punkte(self):
        gleich = _match_punkte(
            _lot(coffee_name="Huila", origin_country="Colombia"),
            _lot(coffee_name="Huila", origin_country="Colombia"))
        verschieden = _match_punkte(
            _lot(coffee_name="Huila", origin_country="Colombia"),
            _lot(coffee_name="Huila", origin_country="Kenya"))
        assert gleich > verschieden


class TestDieSchwellenSindBenannt:
    def test_mindestpunkte_und_vorsprung_stehen_als_konstanten(self):
        """Zwei Zahlen, die eine Abwaegung ausdruecken — sie gehoeren
        sichtbar an eine Stelle, nicht in den Code verstreut."""
        import gapfill_helpers

        assert gapfill_helpers._MATCH_MINDESTPUNKTE > 0
        assert gapfill_helpers._MATCH_VORSPRUNG > 0

    def test_der_vorsprung_verhindert_das_raten(self):
        """Ohne Vorsprungsregel wuerde bei zwei gleich guten Kandidaten der
        erstbeste gewinnen — reine Reihenfolge statt Sachgrund."""
        import gapfill_helpers

        db = _lot(coffee_name="Huila", origin_country="Colombia")
        gleichwertig = [
            _lot(coffee_name="Huila", origin_country="Colombia", price_fob=1.0),
            _lot(coffee_name="Huila", origin_country="Colombia", price_fob=2.0),
        ]
        assert _match_lot(db, gleichwertig) is None
        assert gapfill_helpers._MATCH_VORSPRUNG >= 10


# AENDERUNG [19.09.2026]: BH-06 des Fix-Plans vom 19.09.2026.
# Root Cause: Der Trivialfall "genau ein extrahiertes Lot" galt fuer JEDES
# DB-Lot derselben URL. Lieferte die Neuextraktion ein einziges Lot, bekamen
# alle Lots der Seite dessen Werte. Beleg: raw 4601 "FIRE IN THE DISCO"
# (Colombia) traegt den Produzenten von 4596 "CAVALO" (Brazil).
class TestZuordnungProSeiteIstEinsZuEins:
    def test_ein_extrahiertes_lot_fuellt_nicht_mehrere_db_lots(self):
        from gapfill_helpers import ordne_lots_zu

        db_lots = [
            _lot(id=4596, coffee_name="CAVALO", origin_country="Brazil"),
            _lot(id=4601, coffee_name="FIRE IN THE DISCO", origin_country="Colombia"),
            _lot(id=4602, coffee_name="LA SIERRITA", origin_country="Colombia"),
        ]
        extrahiert = [_lot(coffee_name="CAVALO", origin_country="Brazil",
                           producer="Corrego do Cavalo, Edivaldo")]
        zuordnung = ordne_lots_zu(db_lots, extrahiert)
        belegt = {db["id"]: treffer for db, treffer in zuordnung if treffer}
        assert set(belegt) == {4596}, f"falsch befuellt: {sorted(belegt)}"

    def test_trivialfall_nur_bei_einem_lot_auf_beiden_seiten(self):
        from gapfill_helpers import ordne_lots_zu

        db_lots = [_lot(id=1, coffee_name="Irgendwas")]
        extrahiert = [_lot(coffee_name="Anders", price_fob=5.0)]
        (db, treffer), = ordne_lots_zu(db_lots, extrahiert)
        assert treffer["price_fob"] == 5.0

    def test_kein_trivialfall_bei_mehreren_db_lots(self):
        from gapfill_helpers import ordne_lots_zu

        db_lots = [_lot(id=1, coffee_name="Alpha"), _lot(id=2, coffee_name="Beta")]
        extrahiert = [_lot(coffee_name="Gamma", price_fob=5.0)]
        assert all(t is None for _, t in ordne_lots_zu(db_lots, extrahiert))

    def test_doppelt_beanspruchtes_lot_wird_keinem_zugeordnet(self):
        """Zwei DB-Lots mit gleichem Namen (z. B. 'Blend') koennen nicht
        unterschieden werden — lieber nicht fuellen als raten."""
        from gapfill_helpers import ordne_lots_zu

        db_lots = [_lot(id=1, coffee_name="Blend", origin_country="Peru"),
                   _lot(id=2, coffee_name="Blend", origin_country="Peru")]
        extrahiert = [_lot(coffee_name="Blend", origin_country="Peru", price_fob=6.1),
                      _lot(coffee_name="Sidamo", origin_country="Ethiopia", price_fob=7.0)]
        assert all(t is None for _, t in ordne_lots_zu(db_lots, extrahiert))

    def test_eindeutige_paare_werden_alle_zugeordnet(self):
        from gapfill_helpers import ordne_lots_zu

        db_lots = [_lot(id=1, coffee_name="Huila Supremo", origin_country="Colombia"),
                   _lot(id=2, coffee_name="Sidamo G2", origin_country="Ethiopia")]
        extrahiert = [_lot(coffee_name="Sidamo G2", origin_country="Ethiopia", price_fob=6.1),
                      _lot(coffee_name="Huila Supremo", origin_country="Colombia", price_fob=7.4)]
        preise = {db["id"]: t["price_fob"] for db, t in ordne_lots_zu(db_lots, extrahiert)}
        assert preise == {1: 7.4, 2: 6.1}

    def test_einzelner_kandidat_auf_seite_mit_vielen_lots(self):
        """Gap-Fill uebergibt nur die Kandidaten einer URL. Ein Kandidat unter
        dreissig Lots ist kein Trivialfall."""
        from gapfill_helpers import ordne_lots_zu

        db_lots = [_lot(id=1, coffee_name="Alpha")]
        extrahiert = [_lot(coffee_name="Gamma", price_fob=5.0)]
        (_, treffer), = ordne_lots_zu(db_lots, extrahiert, lots_auf_seite=30)
        assert treffer is None
