"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Regressionstests fuer die Sicherheits-Fixes der Welle 1
              (F-01 CSRF/Origin-Pruefung und Reset-Bestaetigung).
              Neue Datei — die bestehende Suite deckte keinen der Befunde ab.
"""
# AENDERUNG [25.08.2026]: Neue Datei zu F-01 des Fix-Plans.

import pytest
from fastapi.testclient import TestClient

from app import app

# AENDERUNG [19.09.2026]: BH-02 — die App nimmt nur noch die Hosts
# 127.0.0.1 und localhost an; der Standard-Host "testserver" wird abgelehnt.
client = TestClient(app, base_url="http://127.0.0.1:8008")


# ── F-01: CSRF-Schutz ueber Origin-Pruefung ─────────────────────────────────


def test_fremder_origin_wird_abgelehnt():
    """Ein Cross-Site-POST von einer Fremdseite muss 403 liefern.

    Root Cause vor dem Fix: bodyloser POST /api/reset von einer beliebigen
    Webseite loeschte 15 Tabellen.
    """
    res = client.post(
        "/api/reset",
        json={"confirm": "RESET"},
        headers={"Origin": "https://evil.example.com"},
    )
    assert res.status_code == 403
    assert "fremder Herkunft" in res.json()["error"]


def test_fremde_sec_fetch_site_wird_abgelehnt():
    """Browser senden Sec-Fetch-Site: cross-site — auch das muss greifen."""
    res = client.post(
        "/api/reset",
        json={"confirm": "RESET"},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert res.status_code == 403


def test_eigener_origin_wird_durchgelassen():
    """Der Origin der Anwendung selbst darf nicht blockiert werden."""
    res = client.post(
        "/api/reset",
        json={"confirm": "RESET"},
        headers={"Origin": "http://127.0.0.1:8008"},
    )
    assert res.status_code == 200


def test_fehlender_origin_wird_durchgelassen():
    """Nicht-Browser-Clients (curl, TestClient) senden keinen Origin.

    Sie sind kein CSRF-Vektor, weil sie keine fremden Cookies mitsenden —
    ein Blockieren wuerde nur die Bedienbarkeit kosten.
    """
    res = client.post("/api/reset", json={"confirm": "RESET"})
    assert res.status_code == 200


def test_lesende_requests_bleiben_unberuehrt():
    """GET darf die Pruefung nie ausloesen, auch nicht von fremder Herkunft."""
    res = client.get("/api/stats", headers={"Origin": "https://evil.example.com"})
    assert res.status_code == 200


@pytest.mark.parametrize(
    "pfad,methode",
    [
        ("/api/pipeline/rescrape?scope=all", "post"),
        ("/api/settings", "post"),
    ],
)
def test_weitere_zustandsaendernde_endpoints_geschuetzt(pfad, methode):
    """Die Middleware wirkt global, nicht nur auf /api/reset."""
    res = getattr(client, methode)(
        pfad, json={}, headers={"Origin": "https://evil.example.com"}
    )
    assert res.status_code == 403


# ── F-01: Reset verlangt eine explizite Bestaetigung ────────────────────────


def test_reset_ohne_body_wird_abgelehnt():
    """Der bodylose POST war der eigentliche CSRF-Hebel."""
    res = client.post("/api/reset")
    assert res.status_code == 422


def test_reset_mit_falscher_bestaetigung_wird_abgelehnt():
    res = client.post("/api/reset", json={"confirm": "ja"})
    assert res.status_code == 422


# ── F-07: Keine destruktive Selbstheilung beim Serverstart ──────────────────


def test_defekter_foreign_key_bricht_start_ab_statt_zu_loeschen(tmp_path):
    """_fix_broken_fks fuehrte bei jedem init_db() ein DROP TABLE aus.

    Root Cause: Zeigte ein FK auf eine nicht existierende Tabelle, wurde die
    referenzierende Tabelle samt Inhalt geloescht — ohne Backup und ohne
    Rueckfrage. Nach dem Datenverlust-Vorfall vom 10.06.2026 ist das nicht
    vertretbar; jetzt gilt Fail-Fast.
    """
    import sqlite3

    import database

    db_pfad = tmp_path / "defekt.db"
    conn = sqlite3.connect(db_pfad)
    conn.execute("CREATE TABLE eltern (id INTEGER PRIMARY KEY)")
    conn.execute(
        "CREATE TABLE kind (id INTEGER PRIMARY KEY, eltern_id INTEGER,"
        " FOREIGN KEY (eltern_id) REFERENCES eltern(id))"
    )
    conn.execute("INSERT INTO kind (id, eltern_id) VALUES (1, NULL)")
    conn.commit()
    # Ziel-Tabelle entfernen -> FK zeigt ins Leere
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("DROP TABLE eltern")
    conn.commit()

    with pytest.raises(RuntimeError) as exc:
        database._fix_broken_fks(conn)
    assert "kind -> eltern" in str(exc.value)

    # Entscheidend: die Daten sind noch da
    verbleibend = conn.execute("SELECT COUNT(*) FROM kind").fetchone()[0]
    assert verbleibend == 1, "Tabelle wurde geloescht statt den Start abzubrechen"
    conn.close()


def test_intaktes_schema_laeuft_durch():
    from database import get_db
    import database

    with get_db() as conn:
        database._fix_broken_fks(conn)  # darf nicht werfen


# AENDERUNG [25.08.2026]: F-39 — Regressionstest fuer die beim Umbau in
# Welle 5 uebersehene Stelle. Sie behandelt keine Exception, sondern einen
# regulaeren Nicht-200-Status, und ist deshalb durch das damalige Raster
# gefallen.
class TestModelltestGibtKeineRohantwortPreis:
    def test_nicht_200_antwort_landet_nicht_beim_client(self, monkeypatch):
        import routes_settings

        geheim = "org_acct_9912 quota exceeded for key sk-or-v1-ABCDEF"

        class FakeResponse:
            status_code = 500
            text = geheim

        class FakeRequests:
            @staticmethod
            def post(*args, **kwargs):
                return FakeResponse()

        monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
        monkeypatch.setitem(__import__("sys").modules, "requests", FakeRequests)

        ergebnis = routes_settings.test_model_connection()

        assert ergebnis["success"] is False
        assert geheim not in ergebnis["error"], (
            "Die rohe OpenRouter-Antwort darf den Client nicht erreichen"
        )
        assert "Referenz" in ergebnis["error"], (
            "Der Nutzer braucht die Referenz-ID, um den Eintrag im Fehler-Log zu finden"
        )


# ── BH-02 (19.09.2026): DNS-Rebinding ───────────────────────────────────────
# Root Cause: _fremder_origin verglich Origin mit dem Host-Header. Beide
# bestimmt der Angreifer: nach einem DNS-Rebinding von evil.tld auf 127.0.0.1
# gilt Host = Origin = evil.tld, und die Pruefung liess durch. GET-Endpunkte
# (/api/export/sqlite) wurden gar nicht geprueft.


def test_fremder_host_wird_abgelehnt():
    res = client.get("/api/stats", headers={"Host": "evil.tld:8008"})
    assert res.status_code == 400


def test_rebinding_mit_gleichem_origin_und_host_wird_abgelehnt():
    res = client.post(
        "/api/reset",
        json={"confirm": "RESET"},
        headers={"Host": "evil.tld:8008", "Origin": "http://evil.tld:8008"},
    )
    assert res.status_code in (400, 403)


def test_export_ueber_fremden_host_wird_abgelehnt():
    res = client.get("/api/export/sqlite", headers={"Host": "evil.tld:8008"})
    assert res.status_code == 400


@pytest.mark.parametrize("host", ["127.0.0.1:8008", "localhost:8008"])
def test_eigene_hosts_bleiben_erreichbar(host):
    res = client.post(
        "/api/reset",
        json={"confirm": "RESET"},
        headers={"Host": host, "Origin": f"http://{host}"},
    )
    assert res.status_code == 200


def test_fremder_origin_bei_eigenem_host_wird_abgelehnt():
    """Origin wird gegen die feste Liste geprueft, nicht gegen den Host."""
    res = client.post(
        "/api/reset",
        json={"confirm": "RESET"},
        headers={"Origin": "http://evil.tld:8008"},
    )
    assert res.status_code == 403


def test_legacy_schluessel_wird_aus_app_settings_entfernt():
    """Aeltere Installationen trugen openrouter_api_key in app_settings —
    er ginge ueber /api/export/sqlite mit hinaus."""
    from database import get_db
    from db_migrations import run_migrations

    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_settings (key, value) "
            "VALUES ('openrouter_api_key', 'sk-or-alt')"
        )
        run_migrations(conn)
        zeile = conn.execute(
            "SELECT 1 FROM app_settings WHERE key = 'openrouter_api_key'"
        ).fetchone()
    assert zeile is None
