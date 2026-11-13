"""
Author: rahn
Datum: 25.08.2026
Version: 1.0
Beschreibung: Tabellendefinitionen der SQLite-Datenbank als ein
              executescript-faehiges Skript.
              Aus database.py ausgelagert (500-Zeilen-Regel).
"""
# AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
# database.py lag bei 523 Zeilen, von denen ueber 300 reines DDL waren. Der
# Schnitt trennt "wie die Tabellen aussehen" von "wie verbunden, migriert und
# protokolliert wird". Additive Aenderungen gehoeren weiterhin nach
# db_migrations.py — dieses Skript beschreibt den Zustand einer NEUEN
# Datenbank, nicht den Weg dorthin.

from constants import DEFAULT_LLM_MODEL
from cocoa_profile_fields import COCOA_PROFILE_COLUMNS_SQL

SCHEMA_SQL = f"""
        -- Chocolate producer domains are the active domain source.
        CREATE TABLE IF NOT EXISTS chocolate_producer_domains (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain_url TEXT UNIQUE NOT NULL,
            crawled INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now'))
        );

        -- Legacy migration source only; active routes use producer domains.
        CREATE TABLE IF NOT EXISTS roaster_domains (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain_url TEXT UNIQUE NOT NULL,
            crawled INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now'))
        );

        -- Legacy domain archive retained for data compatibility, not routed.
        CREATE TABLE IF NOT EXISTS importer_domains (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain_url TEXT UNIQUE NOT NULL,
            crawled INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now'))
        );

        -- F-03/F-04/F-05: Roaster lot raw data (from PDF/HTML parsing)
        CREATE TABLE IF NOT EXISTS roaster_lot_raw (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            roaster_name TEXT,
            origin_country TEXT,
            region_cooperative TEXT,
            volume_kg REAL,
            volume_sacks REAL,
            price_fob REAL,
            source_url TEXT,
            source_type TEXT CHECK(source_type IN ('pdf', 'html', 'llm')),
            ico_number TEXT,
            coffee_name TEXT,
            variety TEXT,
            processing_method TEXT,
            producer TEXT,
            processed INTEGER DEFAULT 0,
            report_year INTEGER,
            extraction_ts TEXT DEFAULT (datetime('now')),
            {COCOA_PROFILE_COLUMNS_SQL},
            UNIQUE(source_url, roaster_name, origin_country, ico_number)
        );

        -- F-05: Roaster lot cleaned/normalized data
        CREATE TABLE IF NOT EXISTS roaster_lot_clean (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            raw_id INTEGER UNIQUE,
            roaster_name TEXT NOT NULL,
            origin_country TEXT,
            region_cooperative TEXT,
            volume_kg REAL,
            price_fob REAL,
            source_url TEXT,
            ico_number TEXT,
            coffee_name TEXT,
            variety TEXT,
            processing_method TEXT,
            producer TEXT,
            report_year INTEGER,
            extraction_ts TEXT DEFAULT (datetime('now')),
            {COCOA_PROFILE_COLUMNS_SQL},
            FOREIGN KEY (raw_id) REFERENCES roaster_lot_raw(id)
        );

        -- F-07/F-08: Importer lot raw data (from spot list)
        CREATE TABLE IF NOT EXISTS importer_lot_raw (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            importer_name TEXT,
            coffee_name TEXT,
            lot_number TEXT,
            origin TEXT,
            region_cooperative TEXT,
            warehouse_location TEXT,
            stock_available REAL,
            volume_kg REAL,
            volume_sacks REAL,
            ico_number TEXT,
            parsed INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now')),
            UNIQUE(importer_name, lot_number)
        );

        -- F-09: Importer lot cleaned/normalized data
        CREATE TABLE IF NOT EXISTS importer_lot_clean (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            raw_id INTEGER UNIQUE,
            importer_name TEXT NOT NULL,
            coffee_name TEXT,
            lot_number TEXT,
            origin TEXT,
            region_cooperative TEXT,
            warehouse_location TEXT,
            volume_kg REAL,
            ico_number TEXT,
            source_url TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (raw_id) REFERENCES importer_lot_raw(id)
        );

        -- F-10/F-11: Lot matching results
        CREATE TABLE IF NOT EXISTS lot_match (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            roaster_lot_id INTEGER NOT NULL,
            importer_lot_id INTEGER NOT NULL,
            name_score REAL,
            region_score REAL,
            match_score REAL NOT NULL,
            confidence_level TEXT CHECK(confidence_level IN ('high', 'medium', 'low', 'unknown')),
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (roaster_lot_id) REFERENCES roaster_lot_clean(id),
            FOREIGN KEY (importer_lot_id) REFERENCES importer_lot_clean(id),
            UNIQUE(roaster_lot_id, importer_lot_id)
        );

        -- F-16/F-17: Error logging
        CREATE TABLE IF NOT EXISTS error_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT DEFAULT (datetime('now')),
            module TEXT NOT NULL,
            error_type TEXT NOT NULL,
            message TEXT,
            url TEXT,
            stacktrace TEXT
        );

        -- Audit log for normalization and other operations
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT DEFAULT (datetime('now')),
            action TEXT NOT NULL,
            details TEXT
        );

        -- Application settings (key-value store)
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT DEFAULT (datetime('now'))
        );

        -- Exporter-Mapping: Tochter/Marke → Mutter-Importeur
        CREATE TABLE IF NOT EXISTS exporter_mapping (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subsidiary_name TEXT NOT NULL,
            parent_importer TEXT NOT NULL,
            alias_brands TEXT,
            country TEXT,
            notes TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        -- Zertifizierungs-Mapping
        CREATE TABLE IF NOT EXISTS certification_mapping (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cert_type TEXT NOT NULL CHECK(cert_type IN ('fairtrade','rainforest','organic','other')),
            cert_id TEXT NOT NULL,
            entity_name TEXT,
            entity_type TEXT CHECK(entity_type IN ('roaster','importer')),
            created_at TEXT DEFAULT (datetime('now')),
            UNIQUE(cert_type, cert_id, entity_name)
        );

        -- BoL/EUDR Platzhalter (nur Schema, Logik spaeter)
        CREATE TABLE IF NOT EXISTS bol_eudr (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lot_id INTEGER,
            lot_type TEXT CHECK(lot_type IN ('roaster','importer')),
            bol_number TEXT,
            eudr_reference TEXT,
            shipping_date TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        -- Background Jobs (Job-Persistenz fuer Restart-Sicherheit)
        CREATE TABLE IF NOT EXISTS background_jobs (
            job_id TEXT PRIMARY KEY,
            -- AENDERUNG 10.06.2026: Trade-Job-Typen ergaenzt (trade_fetch, exporter_research)
            -- AENDERUNG 19.09.2026: BH-44 — gap_fill und correction ergaenzt
            job_type TEXT NOT NULL CHECK(job_type IN ('roaster_crawl','importer_crawl','domain_review','trade_fetch','exporter_research','gap_fill','correction')),
            status TEXT NOT NULL CHECK(status IN ('running','completed','cancelled','error')),
            started_at TEXT NOT NULL,
            completed_at TEXT,
            progress_json TEXT,
            error_message TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_bg_jobs_status ON background_jobs(status);
        CREATE INDEX IF NOT EXISTS idx_bg_jobs_type ON background_jobs(job_type);

        -- AENDERUNG 10.06.2026: Trade-Data-Enrichment fuer Exporter/Trader
        -- Exporter-attribuierte Handelsfluesse (Quellen: Trase, CECAFE, LLM-Recherche).
        -- exporter_group = parent_importer-String (analog resolved_importer, kein FK
        -- moeglich da parent_importer in exporter_mapping nicht UNIQUE ist).
        -- Konventionen: origin_region '' = unspezifiziert (Teil des UPSERT-Keys),
        -- destination_country 'ALL' = Gesamtexport ohne Zielaufteilung.
        CREATE TABLE IF NOT EXISTS exporter_trade_flow (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exporter_group TEXT NOT NULL,
            exporter_name_source TEXT,
            mapping_id INTEGER,
            source TEXT NOT NULL CHECK(source IN ('trase','cecafe','llm','ucda')),
            origin_country TEXT NOT NULL,
            origin_region TEXT NOT NULL DEFAULT '',
            destination_country TEXT NOT NULL,
            period TEXT NOT NULL,
            period_type TEXT NOT NULL CHECK(period_type IN ('year','month')),
            -- AENDERUNG 10.06.2026: Kaffee-Art ('' = nicht angegeben, Teil des Keys)
            species TEXT NOT NULL DEFAULT '',
            volume_kg REAL,
            value_usd REAL,
            price_usd_per_kg REAL,
            match_method TEXT CHECK(match_method IN ('exact','alias','fuzzy','manual')),
            match_score REAL,
            source_url TEXT,
            source_detail TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (mapping_id) REFERENCES exporter_mapping(id),
            UNIQUE(exporter_group, source, origin_country, origin_region, destination_country, period, species)
        );
        CREATE INDEX IF NOT EXISTS idx_etf_group ON exporter_trade_flow(exporter_group);
        CREATE INDEX IF NOT EXISTS idx_etf_period ON exporter_trade_flow(period);

        -- UN-Comtrade-Referenz: Land-zu-Land-Fluesse HS 0901 (keine Firmenattribution)
        CREATE TABLE IF NOT EXISTS country_trade_flow (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reporter_country TEXT NOT NULL,
            partner_country TEXT NOT NULL,
            flow TEXT NOT NULL CHECK(flow IN ('export','import')),
            hs_code TEXT NOT NULL,
            period TEXT NOT NULL,
            period_type TEXT NOT NULL CHECK(period_type IN ('year','month')),
            -- AENDERUNG 10.06.2026: Kaffee-Art ('' = nicht angegeben, Teil des Keys)
            species TEXT NOT NULL DEFAULT '',
            volume_kg REAL,
            value_usd REAL,
            price_usd_per_kg REAL,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            UNIQUE(reporter_country, partner_country, flow, hs_code, period, species)
        );
        CREATE INDEX IF NOT EXISTS idx_ctf_reporter ON country_trade_flow(reporter_country);

        -- ICO-Indikatorpreise als Referenz-Zeitreihe (Monatsmittel, US-Cents/lb)
        CREATE TABLE IF NOT EXISTS ico_indicator_price (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            indicator TEXT NOT NULL CHECK(indicator IN
                ('composite','colombian_milds','other_milds','brazilian_naturals','robustas')),
            period TEXT NOT NULL,
            price_us_cents_lb REAL NOT NULL,
            price_usd_per_kg REAL NOT NULL,
            source_url TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            UNIQUE(indicator, period)
        );

        -- LLM-Firmenprofil je Exporter-Gruppe (versioniert, neueste Zeile = aktuell)
        CREATE TABLE IF NOT EXISTS exporter_profile (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exporter_group TEXT NOT NULL,
            job_id TEXT,
            website TEXT,
            headquarters TEXT,
            founded_year INTEGER,
            sourcing_countries TEXT,
            offices TEXT,
            estimated_annual_volume_kg REAL,
            volume_statement TEXT,
            certifications TEXT,
            farmer_programs TEXT,
            summary TEXT,
            sources_json TEXT,
            model TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_ep_group ON exporter_profile(exporter_group);

        -- Gefundene Berichte/News je Exporter-Gruppe mit Parse-Ergebnis
        CREATE TABLE IF NOT EXISTS exporter_report (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exporter_group TEXT NOT NULL,
            report_type TEXT NOT NULL CHECK(report_type IN
                ('sustainability_report','annual_report','news','press_release','other')),
            title TEXT,
            url TEXT NOT NULL,
            published_date TEXT,
            summary TEXT,
            findings_json TEXT,
            parse_status TEXT NOT NULL CHECK(parse_status IN ('found','parsed','failed')),
            model TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            UNIQUE(exporter_group, url)
        );
        CREATE INDEX IF NOT EXISTS idx_er_group ON exporter_report(exporter_group);

        -- Default settings (inserted only if not already set)
        -- AENDERUNG 10.06.2026: openrouter_api_key-Default entfernt (Key nur aus .env)
        INSERT OR IGNORE INTO app_settings (key, value) VALUES
            ('llm_model', '{DEFAULT_LLM_MODEL}');

        -- Default-Gewichte fuer Fingerprint-Matching
        INSERT OR IGNORE INTO app_settings (key, value) VALUES
            ('match_weight_name', '0.25'),
            ('match_weight_region', '0.15'),
            ('match_weight_ico', '0.25'),
            ('match_weight_exporter', '0.15'),
            ('match_weight_project', '0.10'),
            ('match_weight_lot_number', '0.05'),
            ('match_weight_cert', '0.05'),
            ('match_threshold', '55');
"""
