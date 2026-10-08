"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tests for helper functions in helpers.py.
"""
import pytest
from helpers import (
    safe_table,
    _to_float,
    normalize_country,
    domain_to_roaster_name,
)
# AENDERUNG 10.06.2026: dedup_lots nach lot_persistence.py verschoben
from lot_persistence import dedup_lots


class TestSafeTable:
    """Tests for safe_table validation function."""

    def test_valid_table_roaster_domains(self):
        assert safe_table("roaster_domains") == "roaster_domains"

    def test_valid_table_importer_lot_clean(self):
        assert safe_table("importer_lot_clean") == "importer_lot_clean"

    def test_valid_table_background_jobs(self):
        assert safe_table("background_jobs") == "background_jobs"

    def test_invalid_table_raises(self):
        with pytest.raises(ValueError, match="Invalid table name"):
            safe_table("users")

    def test_invalid_table_sql_injection_attempt(self):
        with pytest.raises(ValueError, match="Invalid table name"):
            safe_table("roaster_domains; DROP TABLE")

    def test_empty_string_raises(self):
        with pytest.raises(ValueError, match="Invalid table name"):
            safe_table("")


class TestToFloat:
    """Tests for _to_float separator and locale handling."""

    def test_none_returns_none(self):
        assert _to_float(None) is None

    def test_integer_string(self):
        assert _to_float("42") == 42.0

    def test_float_string(self):
        assert _to_float("3.14") == 3.14

    def test_european_comma_decimal(self):
        """European format: 4,50 should become 4.50"""
        assert _to_float("4,50") == 4.50

    def test_european_thousands_and_decimal(self):
        assert _to_float("1.234,56") == 1234.56

    def test_us_thousands_and_decimal(self):
        assert _to_float("1,234.56") == 1234.56

    def test_us_thousands_only(self):
        assert _to_float("1,234") == 1234.0

    def test_european_thousands_only(self):
        assert _to_float("1.234") == 1234.0

    def test_value_with_currency_text(self):
        assert _to_float("USD 4,50/kg") == 4.5

    def test_invalid_string_returns_none(self):
        assert _to_float("not a number") is None

    def test_already_float(self):
        assert _to_float(3.14) == 3.14


class TestNormalizeCountry:
    """Tests for normalize_country F-13 implementation."""

    def test_german_ethiopia(self):
        assert normalize_country("Aethiopien") == "Ethiopia"

    def test_german_germany(self):
        assert normalize_country("Deutschland") == "Germany"

    def test_english_passthrough(self):
        assert normalize_country("Ethiopia") == "Ethiopia"

    def test_case_insensitive(self):
        assert normalize_country("aethiopien") == "Ethiopia"

    def test_unknown_country_unchanged(self):
        assert normalize_country("Atlantis") == "Atlantis"

    def test_none_returns_none(self):
        assert normalize_country(None) is None

    def test_empty_string_returns_empty(self):
        assert normalize_country("") == ""


class TestDedupLots:
    """Tests for dedup_lots duplicate removal."""

    def test_empty_list(self):
        assert dedup_lots([]) == []

    def test_duplicates_removed(self):
        lots = [
            {
                "origin_country": "Ethiopia",
                "ico_number": "07/2024/001",
                "coffee_name": "Test",
                "price_fob": 5.0,
            },
            {
                "origin_country": "Ethiopia",
                "ico_number": "07/2024/001",
                "coffee_name": "Test",
                "price_fob": 5.0,
            },
        ]
        result = dedup_lots(lots)
        assert len(result) == 1

    def test_different_lots_preserved(self):
        lots = [
            {
                "origin_country": "Ethiopia",
                "ico_number": "07/2024/001",
                "coffee_name": "Test1",
                "price_fob": 5.0,
            },
            {
                "origin_country": "Colombia",
                "ico_number": "08/2024/002",
                "coffee_name": "Test2",
                "price_fob": 6.0,
            },
        ]
        result = dedup_lots(lots)
        assert len(result) == 2


class TestDomainToRoasterName:
    """Tests for domain_to_roaster_name conversion."""

    def test_simple_domain(self):
        assert domain_to_roaster_name("nordicroasters.com") == "Nordicroasters"

    def test_domain_with_hyphens(self):
        assert domain_to_roaster_name("alpine-coffee.de") == "Alpine Coffee"

    def test_domain_with_underscores(self):
        assert domain_to_roaster_name("my_roaster.com") == "My Roaster"


# AENDERUNG [25.08.2026]: F-02 des Fix-Plans — Regressionstests fuer die
# verschachtelte DB-Verbindung in log_audit/log_error.
class TestLoggingInOffenerTransaktion:
    """log_audit/log_error innerhalb eines offenen Schreib-Blocks.

    Vor dem Fix oeffneten beide Funktionen immer eine eigene Verbindung. Im
    WAL-Modus wartete diese auf die Schreibsperre der aeusseren Verbindung,
    lief nach 30 Sekunden in den busy_timeout und verwarf den Eintrag still
    (`except Exception: pass`). Gemessen wurden 32,3 s bei 0 geschriebenen
    Zeilen.
    """

    def test_log_audit_mit_conn_ist_schnell_und_schreibt(self):
        import time
        from database import get_db
        from helpers import log_audit

        with get_db() as conn:
            conn.execute("DELETE FROM audit_log WHERE action = 'f02-test'")
            start = time.monotonic()
            log_audit("f02-test", "Eintrag aus offener Transaktion", conn=conn)
            dauer = time.monotonic() - start

        assert dauer < 1.0, f"log_audit brauchte {dauer:.1f}s (erwartet < 1s)"

        with get_db() as conn:
            treffer = conn.execute(
                "SELECT details FROM audit_log WHERE action = 'f02-test'"
            ).fetchall()
        assert len(treffer) == 1
        assert treffer[0][0] == "Eintrag aus offener Transaktion"

    def test_log_error_mit_conn_schreibt(self):
        from database import get_db
        from helpers import log_error

        with get_db() as conn:
            conn.execute("DELETE FROM error_log WHERE module = 'f02-test'")
            log_error("f02-test", "validation", "Fehler in offener Transaktion",
                      "https://example.com/x", conn=conn)

        with get_db() as conn:
            treffer = conn.execute(
                "SELECT message, url FROM error_log WHERE module = 'f02-test'"
            ).fetchall()
        assert len(treffer) == 1
        assert treffer[0][0] == "Fehler in offener Transaktion"
        assert treffer[0][1] == "https://example.com/x"

    def test_ohne_conn_weiterhin_moeglich(self):
        """Ausserhalb einer Transaktion muss der alte Aufrufweg gelten."""
        from database import get_db
        from helpers import log_audit

        with get_db() as conn:
            conn.execute("DELETE FROM audit_log WHERE action = 'f02-solo'")
        log_audit("f02-solo", "Eintrag ohne offene Transaktion")

        with get_db() as conn:
            n = conn.execute(
                "SELECT COUNT(*) FROM audit_log WHERE action = 'f02-solo'"
            ).fetchone()[0]
        assert n == 1

    def test_defekte_verbindung_bricht_die_anwendung_nicht(self):
        """Logging darf nie durchschlagen — aber nicht mehr stumm scheitern."""
        from helpers import log_audit

        class KaputteConn:
            def execute(self, *_args, **_kwargs):
                raise RuntimeError("Verbindung defekt")

        log_audit("f02-kaputt", "darf nicht werfen", conn=KaputteConn())


# AENDERUNG [25.08.2026]: F-04 des Fix-Plans — Schema-Pruefung fuer URLs.
class TestIsHttpUrl:
    """Serverseitiges Gegenstueck zu safeHref() im Frontend.

    Root Cause: `a.href` wurde an drei Stellen direkt aus gecrawlten bzw.
    LLM-generierten Werten gesetzt. Ein Lot mit
    source_url = "javascript:fetch('/api/reset',{method:'POST'})" erzeugte
    einen anklickbaren Link, der Code im Origin der Anwendung ausfuehrt.
    """

    def test_gueltige_schemata(self):
        from helpers import is_http_url

        assert is_http_url("https://example.com/report.pdf")
        assert is_http_url("http://example.com")
        assert is_http_url("  https://example.com/x  ")

    def test_gefaehrliche_schemata(self):
        from helpers import is_http_url

        assert not is_http_url("javascript:alert(1)")
        assert not is_http_url("javascript:fetch('/api/reset',{method:'POST'})")
        assert not is_http_url("data:text/html,<script>alert(1)</script>")
        assert not is_http_url("vbscript:msgbox(1)")
        assert not is_http_url("file:///etc/passwd")

    def test_unvollstaendige_werte(self):
        from helpers import is_http_url

        assert not is_http_url(None)
        assert not is_http_url("")
        assert not is_http_url("example.com")       # ohne Schema
        assert not is_http_url("https://")          # ohne Host
        assert not is_http_url(12345)               # kein String


# AENDERUNG [25.08.2026]: F-06 des Fix-Plans — CSV-Injection.
class TestCsvInjection:
    """rows_to_csv schrieb Werte unveraendert in die Datei.

    Excel/LibreOffice werten fuehrende =, +, - und @ als Formel aus. Die
    Inhalte stammen aus gecrawlten Fremdseiten und LLM-Antworten; ein
    praeparierter roaster_name lief damit im Tabellenprogramm des Empfaengers.
    """

    @staticmethod
    def _zeile(daten: dict):
        """Minimaler sqlite3.Row-Ersatz (keys() + dict())."""
        class Zeile(dict):
            def keys(self):
                return list(super().keys())
        return Zeile(daten)

    def test_formelartige_werte_werden_entschaerft(self):
        from helpers import rows_to_csv

        csv_text = rows_to_csv([self._zeile({
            "name": "=cmd|'/C calc'!A1",
            "url": "@SUM(1+1)",
            "plus": "+1+1",
            "minus": "-1-1",
        })])
        assert "'=cmd" in csv_text
        assert "'@SUM" in csv_text
        assert "'+1+1" in csv_text
        assert "'-1-1" in csv_text

    def test_zahlen_bleiben_unveraendert(self):
        """Sonst wuerde -12.5 zu Text und die Weiterverarbeitung braeche."""
        from helpers import rows_to_csv

        csv_text = rows_to_csv([self._zeile({
            "volume_kg": 1200.0, "price_fob": -12.5, "jahr": 2024,
        })])
        assert "'-12.5" not in csv_text
        assert "-12.5" in csv_text
        assert "1200.0" in csv_text

    def test_harmlose_texte_bleiben_unveraendert(self):
        from helpers import rows_to_csv

        csv_text = rows_to_csv([self._zeile({
            "name": "Nordic Roasters", "land": "Ethiopia",
        })])
        assert "'Nordic" not in csv_text
        assert "Nordic Roasters" in csv_text

    def test_leere_zeilenliste(self):
        from helpers import rows_to_csv

        assert rows_to_csv([]) == ""


# AENDERUNG [25.08.2026]: F-14 des Fix-Plans — Zahlenformate in _to_float.
class TestToFloatZahlenformate:
    """Die alte Heuristik las '2.500' immer als 2500 und kannte kein e-Format.

    Gemessen vor dem Fix: '2.500'->2500.0, '1e3'->1.0, '2.5e4'->2.5,
    '1,234,567'->None. Beim FOB-Preis war das besonders heikel: 2500 USD/kg
    wurde anschliessend von der Preis-Schranke verworfen, der Lot landete
    ganz ohne Preis in der Datenbank.
    """

    def test_mehrdeutiger_trenner_beim_preis_ist_dezimal(self):
        from helpers import _to_float

        assert _to_float("2.500", "price") == 2.5
        assert _to_float("2,500", "price") == 2.5
        assert _to_float("0.500", "price") == 0.5
        assert _to_float("-0.500", "price") == -0.5

    def test_mehrdeutiger_trenner_beim_volumen_ist_tausender(self):
        from helpers import _to_float

        assert _to_float("2.500", "volume") == 2500.0
        assert _to_float("2,500", "volume") == 2500.0

    def test_default_bleibt_volumen(self):
        """Bestehende Aufrufer ohne field_kind duerfen sich nicht aendern."""
        from helpers import _to_float

        assert _to_float("2.500") == 2500.0

    def test_exponentialformat(self):
        from helpers import _to_float

        assert _to_float("1e3") == 1000.0
        assert _to_float("2.5e4") == 25000.0
        assert _to_float("1.5E-2") == 0.015

    def test_mehrfach_gruppierte_tausendertrenner(self):
        from helpers import _to_float

        assert _to_float("1,234,567") == 1234567.0
        assert _to_float("1.234.567") == 1234567.0

    def test_gemischte_trenner_rechter_gewinnt(self):
        from helpers import _to_float

        assert _to_float("1.234,56") == 1234.56
        assert _to_float("1,234.56") == 1234.56

    def test_eindeutige_dezimalstellen_bleiben_dezimal(self):
        from helpers import _to_float

        assert _to_float("3.25", "volume") == 3.25
        assert _to_float("3,25", "volume") == 3.25

    def test_werte_mit_einheiten_und_zeichen(self):
        from helpers import _to_float

        assert _to_float("37,500 kg") == 37500.0
        assert _to_float("$6.50", "price") == 6.5
        assert _to_float("5'000") == 5000.0
        assert _to_float("12 345") == 12345.0

    def test_unbrauchbare_werte_liefern_none(self):
        """Kein stiller Teiltreffer — lieber kein Wert als ein falscher."""
        from helpers import _to_float

        assert _to_float("abc") is None
        assert _to_float("") is None
        assert _to_float(None) is None
        assert _to_float("1.2.3") is None

    def test_zahlen_werden_durchgereicht(self):
        from helpers import _to_float

        assert _to_float(1200) == 1200.0
        assert _to_float(6.5, "price") == 6.5


# AENDERUNG [25.08.2026]: F-24 des Fix-Plans — Domain zu Anzeigename.
class TestDomainToDisplayName:
    """Zwei Implementierungen desselben Konzepts, beide fehlerhaft.

    domain_to_roaster_name nahm das erste Label vor dem ersten Punkt:
    'www.flyingroasters.de' -> 'Www', 'shop.kaffee-meier.de' -> 'Shop',
    'https://www.foo.de' -> 'Https://Www'. Da roaster_name Teil des
    Dedup-Schluessels und des semantischen Dedups ist, vermischten sich Lots
    verschiedener Roester unter demselben Namen.
    domain_to_importer_name nutzte die SLD, scheiterte aber ebenso an
    Schemata und an mehrteiligen TLDs ('example.co.uk' -> 'Co').
    """

    def test_generische_subdomains_werden_entfernt(self):
        from helpers import domain_to_display_name

        assert domain_to_display_name("www.flyingroasters.de") == "Flyingroasters"
        assert domain_to_display_name("shop.kaffee-meier.de") == "Kaffee Meier"
        assert domain_to_display_name("store.example.com") == "Example"
        assert domain_to_display_name("blog.example.com") == "Example"

    def test_schema_und_pfad_werden_entfernt(self):
        from helpers import domain_to_display_name

        assert domain_to_display_name("https://www.foo.de") == "Foo"
        assert domain_to_display_name("http://foo.com/pfad?x=1") == "Foo"
        assert domain_to_display_name("foo.com:8080") == "Foo"

    def test_mehrteilige_tlds(self):
        from helpers import domain_to_display_name

        assert domain_to_display_name("example.co.uk") == "Example"
        assert domain_to_display_name("shop.example.com.br") == "Example"

    def test_einfache_domains_unveraendert(self):
        from helpers import domain_to_display_name

        assert domain_to_display_name("nordicroasters.com") == "Nordicroasters"
        assert domain_to_display_name("alpine-coffee.de") == "Alpine Coffee"
        assert domain_to_display_name("my_roaster.com") == "My Roaster"

    def test_leere_eingabe(self):
        from helpers import domain_to_display_name

        assert domain_to_display_name("") == ""
        assert domain_to_display_name(None) == ""

    def test_beide_aliasse_liefern_dasselbe(self):
        """Roaster- und Importer-Variante duerfen nicht wieder driften."""
        from helpers import domain_to_roaster_name
        from llm_importer_models import domain_to_importer_name

        for d in ("www.flyingroasters.de", "shop.kaffee-meier.de",
                  "https://www.foo.de", "example.co.uk"):
            assert domain_to_roaster_name(d) == domain_to_importer_name(d)
