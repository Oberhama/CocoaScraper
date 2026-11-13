# CSCTS — Projektregeln fuer Claude Code

> Cocoa Supply Chain Traceability System (CSCTS)
> FastAPI + SQLite + Crawl4AI + LiteLLM

Der aktive Arbeitsablauf ist auf Kakao-Beschaffungsangaben von
Schokoladenherstellern ausgerichtet. Kaffee- und Trade-Module sowie deren
Tabellen bleiben als Legacy-Bestand erhalten, werden aber nicht durch die
Kakao-Oberflaeche oder automatische Kakao-Folgepipeline ausgefuehrt.

Dieses Dokument definiert verbindliche Regeln fuer alle Code-Aenderungen.
Siehe auch `AGENTS.md` fuer Verhaltens- und Kommunikationsregeln.

---

## Architektur

### Python Backend — Routen
- **app.py** — FastAPI App-Definition, Router-Includes, Settings, Reset, Dashboard-Stats
- **routes_domain.py** — Domain-CRUD (F-01/F-06)
- **routes_domain_review.py** — LLM-Domain-Reviewer: Job-Registry, Thread, Review-Override
- **domain_search.py** — Brave/Exa-Suche fuer Domain-Discovery
- **routes_pipeline.py** — Rescrape-Reset + Report-Parsing (F-03/F-04),
  Folgeschritte-Endpunkt `/api/pipeline/folgeschritte`
- **routes_pipeline_jobs.py** — LLM-Crawl-Background-Jobs, Status/Cancel/Liste (F-02/F-07)
- **pipeline_folgeschritte.py** — Cocoa-Folgeschritte nach Crawl:
  Cocoa-Extraktion und Normalisierung der berichteten Herkunftslaender
- **routes_extract.py** — Extraktion raw→clean inkl. Dedup (F-05/F-08/F-09)
- **extract_helpers.py** — Namensanreicherung + semantisches Dedup
- **routes_data.py** — Daten-Explorer (paginiert, inkl. Cocoa-Ansicht),
  Matching, ICO, manuelle Lots (F-10/F-11, F-18)
- **routes_exporters.py** — Exporter-Mapping-CRUD + Matching-Gewichte
- **routes_export.py** — CSV/SQLite-Export (F-14/F-15)
- **routes_settings.py** — Modellauswahl, API-Key-Zustand, PDF-Stages, Modelltest,
  Live-Abgleich des Modellkatalogs (`GET /api/settings/models/check`)
- **routes_normalize.py** — Batch-Normalisierung Einheiten/Laender/Species
  (F-12/F-13); Cocoa-Lieferanten- und Bohnenursprungslaender
- **routes_validation.py** — LLM-Korrektur-Pass + Auto-Fix fuer validation_flags
- **validation_helpers.py** — Flag-Einlesen, Korrekturpruefung, Quellenabruf, Korrektur-Prompt
- **routes_gapfill.py** — Gap-Filling leerer Felder per Re-Crawl: Route und Job
- **gapfill_helpers.py** — Zuordnung neu extrahierter Lots zu vorhandenen
  Zeilen (mehrsignalig, nicht zeichengleich) + Nachtragen (COALESCE-Schutz)
- **routes_trade.py** — Trade-Daten lesen: Summary, Flows, Drilldown, ICO-Preise
- **routes_trade_jobs.py** — Trade-Background-Jobs (trade_fetch, exporter_research)

### Python Backend — Kern
- **database.py** — SQLite-Verbindung, Job-Persistenz
- **db_schema.py** — Tabellendefinitionen (19 Tabellen, 7 Indizes)
- **db_migrations.py** — additive Schema-Migrationen (von init_db aufgerufen)
- **db_migrations_trade.py** — Rebuild-Migrationen der Trade-Tabellen (species, UCDA)
- **helpers.py** — Shared Utilities (log_error, log_audit, normalize_country, safe_table)
- **text_utils.py** — JSON-Reparatur, Produzenten-Normalisierung, Region/Kooperative-Split
- **error_responses.py** — generalisierte Fehlerantworten mit Referenz-ID (F-39)
- **verarbeitungsergebnis.py** — gemeinsame Ergebnismeldung: zaehlt die Wirkung,
  begruendet jedes Verwerfen (genutzt von save_lots, save_importer_lots,
  _apply_gap_fill)
- **waehrung.py** — Waehrung von Lot-Preisen erkennen, EZB-Jahreskurse,
  Umrechnung nach USD bei der Uebernahme nach clean (BH-21)
- **net_utils.py** — SSRF-Sperre und Downloads mit Groessenobergrenze (F-05)
- **frontend_assembly.py** — setzt index.html aus Huelle und Seitenfragmenten zusammen
- **lookup_data.py** — statische Daten: DOMAIN_BLOCKLIST, COUNTRY_MAP, OPENROUTER_MODELS
- **product_filter.py** — erkennt Nicht-Kaffee-Artikel (Geraete, Abos, Probierpakete)
- **lot_persistence.py** — dedup_lots, save_lots (roaster_lot_raw)
- **cocoa_profile_persistence.py** — Cocoa-Persistenz: EIN Profil je Hersteller
  (Upsert in raw und clean, bei erneutem Crawl wird gemerged)
- **cocoa_profile_merge.py** — fasst mehrere Seiten-Profile einer Domain zu
  einem zusammen (Listen vereinigen, neuestes Jahr gewinnt, Konflikte im Log)
- **cocoa_profile_fields.py** — gemeinsame Cocoa-Spalten fuer Schema, Migration,
  Persistenz und Clean-Uebernahme: JSON-Listen, Mengen in Tonnen (`*_t`),
  je Label zwei Spalten (`label_<X>_cocoa_pct`, `label_<X>_company`)
- **lot_validator.py** — regelbasierte Plausibilitaetsvalidierung (validation_flags)
- **fingerprint_matching.py** — 7-Signal-Matching-Engine mit Boost-Regeln (F-10/F-11)
- **fingerprint_mapping.py** — Exporter-Mapping, REGION_TO_COUNTRY, Zertifikats-Abgleich
- **link_utils.py** — PDF-Link-Discovery, URL-Normalisierung
- **constants.py** — DEFAULT_LLM_MODEL

### Trade-Data-Enrichment (Exporter/Trader-Handelsdaten)
- **trade_models.py** — Pydantic-Records, Konnektor-Vertrag, Einheiten-Konstanten
- **trade_matching.py** — Quell-Exporteurnamen → exporter_mapping (Rechtsform-Stripping, Fuzzy)
- **trade_persistence.py** — idempotente UPSERTs (exporter_trade_flow, country_trade_flow, ico_indicator_price, exporter_profile, exporter_report)
- **trade_comtrade.py** — UN-Comtrade HS 0901 Land→Land (Key optional, sonst Preview-Endpoint)
- **trade_ico.py** — ICO-Indikatorpreise aus Coffee-Market-Report-PDFs
- **trade_trase.py** — Trase.earth Supply-Chains (Exporteur+Municipality+Ziel, BR/CO/PE/ID)
- **trade_cecafe.py** — CECAFE Brasilien Monats-Exporte nach Zielland + Art/Tipo (PDF)
- **trade_ucda.py** — UCDA Uganda Monats-Reports, Annex 4 Foreign Buyers (exporter-attribuiert, Robusta/Arabica)
- **trade_pipeline.py** — Orchestrierung run_trade_fetch (Fehler-Isolation pro Quelle)
- **llm_exporter_models.py** — Profil/Report/News-Schemas, Prompts, Link-Heuristiken
- **llm_exporter_research.py** — Orchestrierung der Recherche je Exporter-Gruppe
- **llm_exporter_sources.py** — Suche, LLM-JSON-Call, Berichte und News auswerten

### LLM-Crawler
- **llm_scraper.py** — EINE Roaster-Domain crawlen (crawl_domain_llm)
- **scraper_lauf.py** — der Lauf ueber ALLE Domains: Vorabpruefung, Schleife,
  wirkungsbasierte Zaehlung, Bilanz (crawl_all_roasters_llm)
- **scraper_links.py** — Crawl-Grenzwerte + Linkbewertung
- **llm_crawl.py** — Per-Page-Crawl mit Modell-Fallback (_crawl_single_page)
- **llm_crawl_parsing.py** — wertet ein fertiges Crawl4AI-Ergebnis aus
  (Fehlererkennung, JSON-Reparatur, Lot-Dicts, Linkbewertung)
- **llm_direktextraktion.py** — Rueckfall: ein Modellaufruf ueber den GANZEN
  Seitentext, wenn crawl4ais gestueckelte Strategie nichts findet
- **llm_crawl_errors.py** — Fehlererkennung: Rate-Limit vs. unbrauchbares Modell
- **llm_importer.py** — EINE Importer-Domain crawlen + Persistenz
- **importer_lauf.py** — der Lauf ueber ALLE Importer-Domains (crawl_all_importers_llm)
- **llm_importer_models.py** — ImporterLot-Schemas, Prompt, Link-Bewertung
- **provider_routing.py** — loest ein gespeichertes Modell in Anbieter, Schluessel
  und Basis-URL auf: OpenRouter (Vorgabe) oder das eigene RoutingPanel
  (Praefix `routingpanel:`). EINZIGE Stelle, die API-Schluessel liest.
- **llm_config.py** — LLM-Konfiguration, Extraction-Strategien, Modell-Auswahl
- **litellm_quiet.py** — daempft eine folgenlose LiteLLM-Fehlmeldung (Cold-Storage-Logging zieht den Proxy-Server nach)
- **llm_validation.py** — Pydantic-Schemas (CoffeeLot), ICO-Detection, lot_model_to_dict
- **llm_cocoa_models.py** — CocoaProfile-Schema (ein Profil je Hersteller) und
  Umwandlung fuer die Schokoladenhersteller-Crawlstrecke
- **llm_cocoa_prompts.py** — Extraktions- und Vision-Prompt fuer das Profilmodell
  (von llm_config re-exportiert)
- **llm_lookups.py** — ICO-Formate, Sorten, Aufbereitungen, Siebgroessen, Regionen
- **llm_field_checks.py** — Feld-Erkennung + Cross-Validierung vertauschter Felder
- **llm_species.py** — Varietaet→Art-Ableitung (Arabica/Robusta/Liberica)
- **llm_vision.py** — Vision/PDF-Extraktion: pdfplumber → LlamaParse → Vision-LLM
- **vision_text_extraction.py** — LLM-Extraktion aus PDF-Text
- **vision_llm_call.py** — Temp-PDF-Ablage + Vision-Modellaufruf
- **vision_images.py** — Bild-Filterung, Download als Base64, Resize
- **llm_review.py** — LLM-Domain-Reviewer (approved/false_positive)

### Frontend
- **static/shell.html** — SPA-Geruest (Sidebar, Topbar, Skript-Einbindung)
- **static/pages/page-*.html** — die 14 Seiten einzeln; Reihenfolge in frontend_assembly.SEITEN
- **static/js/filters.js** — Spaltenfilter fuer Tabellen (vor app.js laden)
- **static/js/app.js** — Utilities, Navigation (PAGE_REGISTRY), Dashboard, Sortierung, Init
- **static/js/polling.js** — gemeinsames Job-Polling (createPoller,
  pollJobToPromise, formatElapsed); nach app.js, vor allen
  Poll-Verbrauchern (domains, pipeline, normalize, runs, gapfill) laden
- **static/js/domains.js** — Domain-Verwaltung, Discovery, Review-Status
- **static/js/pipeline.js** — Cocoa-Pipeline-Steuerung (Crawl und Uebernahme)
- **static/js/normalize.js** — Normalisierung, ICO, Export, Plausibilisierung (nach pipeline.js laden)
- **static/js/runs.js** — Runs-Tab: Live-Crawl-Monitoring + Verlauf (Crawl+Trade)
- **static/js/runs_trade.js** — Runs-Tab: Live-Karte fuer Trade-Jobs (nach runs.js laden)
- **static/js/data.js** — Daten-Explorer (Server-Pagination), Matching, Fehler-Log
- **static/js/exporters.js** — Exporter-Mapping-CRUD
- **static/js/settings.js** — Multi-Modell-Konfiguration, Anbieterauswahl
- **static/js/settings_weights.js** — Matching-Gewichte (nach settings.js laden)
- **static/js/gapfill.js** — Gap-Fill-UI
- **static/js/trade.js** — Trade-Daten-Tab: Summary + Job-Steuerung
  (konsumiert das Polling aus runs_trade.js — nach runs_trade.js laden)
- **static/js/trade_drilldown.js** — Profil, Toechter, Berichte, Fluesse (nach trade.js laden)

### Import-Kette (keine Zyklen)
```
constants ← db_schema ← database ← db_migrations (← db_migrations_trade)
database ← helpers (← lookup_data) ← text_utils, error_responses, net_utils
lookup_data ← product_filter ← lot_persistence, llm_importer
helpers ← lot_persistence, cocoa_profile_persistence
waehrung ← llm_validation, routes_extract
llm_lookups ← llm_field_checks ← llm_validation (← fingerprint_mapping, llm_species)
llm_validation, litellm_quiet ← llm_config
provider_routing ← llm_config, llm_review, vision_text_extraction,
                   llm_vision, vision_llm_call,
                   llm_exporter_sources, validation_helpers, routes_settings
llm_config, llm_cocoa_models, llm_validation, text_utils,
provider_routing, vision_llm_call ← vision_text_extraction ← llm_vision
vision_images ← llm_vision
llm_vision, llm_crawl_errors, llm_direktextraktion,
llm_crawl_parsing ← llm_crawl
llm_crawl ← scraper_links ← llm_scraper ← scraper_lauf
llm_crawl ← llm_importer (← llm_importer_models) ← importer_lauf
helpers, llm_validation ← llm_cocoa_models ← llm_config, llm_crawl, llm_vision
verarbeitungsergebnis ← llm_crawl, llm_scraper, scraper_lauf, lot_persistence,
                        trade_persistence, llm_exporter_sources
helpers ← trade_models ← trade_matching (← fingerprint_mapping) ← trade_persistence
trade_models ← trade_comtrade/trade_ico/trade_trase/trade_cecafe/trade_ucda ← trade_pipeline (← trade_persistence)
llm_config ← llm_exporter_sources ← llm_exporter_research (← llm_exporter_models, domain_search)
validation_helpers ← routes_validation; extract_helpers ← routes_extract
gapfill_helpers ← routes_gapfill
routes_domain_review ← routes_domain
routes_extract, routes_normalize, routes_data ← pipeline_folgeschritte
  ← routes_pipeline, routes_pipeline_jobs, routes_gapfill
app ← frontend_assembly, routes_* ← helpers, database
```

### Tests
- **tests/conftest.py** — leitet DB_PATH auf Temp-DB um; Tests duerfen NIEMALS
  gegen data/cscts.db laufen (Datenverlust-Vorfall 10.06.2026)

### Werkzeuge (CLI, versioniert — nicht zu verwechseln mit dem unversionierten scripts/)
- **pruefe_vision_route.py** (in werkzeuge/) — prueft, ob eine
  RoutingPanel-Route wirklich Bilder liest (HTTP 200 genuegt nicht als
  Nachweis)

### LLM-Anbieter
Ein gespeichertes Modell traegt seinen Anbieter im Namen:

| Wert in `app_settings` | Weg |
|---|---|
| `google/gemini-3.7-flash` | direkt ueber OpenRouter (Vorgabe) |
| `routingpanel:vision` | ueber das LOKALE RoutingPanel, Route `vision` |
| `gateway:standard` | ueber das RoutingPanel auf dem VPS, Route `standard` |

Standard-Belegung der vier Modell-Slots seit 30.08.2026 (je Aufgabenschritt
eine eigene, unabhaengig tunebare Panel-Route; im Testlauf verifiziert —
173 Roaster-Lots, 665 Importer-Lots, 0 LLM-Fehler):

| Slot | Route (lokales Panel) | Erstes Ziel |
|---|---|---|
| `llm_model` | `routingpanel:coffee-extraktion@pl` | Cerebras gpt-oss-120b |
| `vision_model` | `routingpanel:coffee-vision@pl` | OpenRouter gemini-3.7-flash (Bild-Lese-Test bestanden) |
| `validation_model` | `routingpanel:coffee-validierung@pl` | Cerebras gpt-oss-120b |
| `gap_fill_model` | `routingpanel:coffee-gapfill@pl` | NVIDIA kimi-k3 (bewusst ANDERE Modellfamilien als die Extraktion — zweiter Durchgang findet so eher Neues) |

Lehren aus der Routen-Erstellung (fuer kuenftige Routen): Retries je Ziel
auf 1 (der Panel-Assistent setzt 0), kein Ziel eines Providers mit
no_credit-Ausfall an Position 1, und Gratis-Ziele mit stark schwankender
Latenz (NVIDIA free: 0,3 s bis >120 s) ans Kettenende — ein Haenger loest
KEINEN Fallback aus, weil kein Fehlerstatus kommt.

Ohne Praefix bleibt alles wie bisher — bestehende Einstellungen brechen nicht.
Beide RoutingPanel-Instanzen sind ZUSAETZLICHE Moeglichkeiten, kein Ersatz:
faellt ein Panel aus, muss der direkte Weg ueber OpenRouter weiter
funktionieren. Das lokale Panel (Testphase) haengt an `ROUTINGPANEL_TOKEN`/
`ROUTINGPANEL_URL` (Vorgabe `http://127.0.0.1:8080/v1`), das VPS-Panel an
`LLM_GATEWAY_TOKEN`/`LLM_GATEWAY_URL` (Vorgabe
`https://routingpanel.geodev.ch/v1`; Token `rp_...` vom Panel-Admin). Das
`model`-Feld traegt bei beiden den ROUTEN-Namen aus dem Panel, kein echtes
Modell; `GET <url>/models` listet die freigegebenen Routen. Besondere
Fehlerbilder des VPS-Panels (429 `x-rp-budget-exceeded` = Monatsbudget
erschoepft, Retry zwecklos; 502 `route_chain_exhausted` = alle Ziele dauerhaft
weg) erkennt `llm_crawl_errors`.

Regel: **keine neue Stelle liest `OPENROUTER_API_KEY`, `ROUTINGPANEL_TOKEN`
oder `LLM_GATEWAY_TOKEN` oder baut ein Anbieter-Praefix selbst.** Das gehoert
ausschliesslich in `provider_routing`;
`tests/test_provider_routing.py` prueft das per Syntaxbaum. Grund: vor der
Zusammenfuehrung taten es fuenf Stellen einzeln — ein zweiter Anbieter waere an
jeder nachzuziehen gewesen.

### Datenpipeline
`roaster_lot_raw` (Extraktion) → `roaster_lot_clean` (Normalisierung)

Die aktiven Cocoa-Routen verwenden weiterhin diese Legacy-Tabellen, trennen
Kakao-Eintraege aber ueber `COCOA_PROFILE_CONTENT_WHERE_SQL` und eigene Felder.
Kakao-Eintraege werden nicht nach Kaffee-Pflichtfeldern wie Preis oder Jahr
gefiltert; fehlende Werte bleiben leer. Die automatische Cocoa-Folgepipeline
uebernimmt Herstellerangaben und normalisiert nur die berichteten
Herkunftslaender. Sie fuehrt weder Kaffee-Einheiten-/Artnormalisierung noch
Matching oder Trade-Enrichment aus.

Die historische Kaffee-Extraktion, Gap-Fill-Strecke und Importer-Tabellen
bleiben fuer Altbestand und Kompatibilitaet erhalten. Sie gehoeren nicht zum
aktiven Cocoa-Arbeitsablauf.

## Sprache

- Kommunikation, Code-Kommentare und Commit-Messages: **Deutsch**
- Variablennamen und Funktionsnamen: **Englisch** (Python/JS-Konvention)
- Ausnahme: nur bei expliziter anderslautender Anweisung

## Dateigroesse

- **Maximum 500 Zeilen pro Datei**
- Vor jeder neuen Funktionalitaet pruefen ob die Datei unter 500 Zeilen bleibt
- Bei Ueberschreitung: sofortiges Refactoring in logische Module aufteilen
- Stand 25.08.2026: alle Dateien eingehalten (vorher 16 Verstoesse).
  Pruefbefehl: `git ls-files '*.py' '*.js' '*.html' '*.css' | xargs wc -l | sort -rn | head`
- Gemeinsame Funktionen in separate Utility-Dateien auslagern

## Keine Duplikat-Dateien

- Bei Fixes NIEMALS neue Dateien mit Suffix erstellen (`*_fixed`, `*_new`, `*_updated`, `*_korrigiert`)
- Defekte Dateien direkt editieren und ueberschreiben
- Versionierung nur mit Nummern wenn wirklich noetig: `*_v1`, `*_v2`
- VERBOTEN: `*_final`, `*_latest`, `*_backup`

## Author-Header

Jede Python-Datei benoetigt diesen Header:
```python
"""
Author: rahn
Datum: [TT.MM.YYYY]
Version: [X.X]
Beschreibung: [Kurze Funktionsbeschreibung]
"""
```

## Aenderungsdokumentation

Jede Aenderung im Code kommentieren:
```python
# AENDERUNG [TT.MM.YYYY]: [Begruendung]
# [Beschreibung der Aenderung]
```

## Code-Qualitaet

### Naming
- Variablen: aussagekraeftige Namen (`user_login_data`, `test_ergebnis`)
- Funktionen: Verben verwenden (`prüfe_login`, `sende_formular`)
- Konstanten: GROSSBUCHSTABEN (`MAX_RETRY_COUNT`, `DEFAULT_TIMEOUT`)
- Dateien: lowercase mit underscores (`login_test.py`)

### Single Source of Truth
- Keine Code-Duplikation — wiederverwendbare Funktionen statt Copy-Paste
- Wiederkehrende Strukturen in Utility-Funktionen auslagern

### Error Handling
- Jede Funktion mit try-except/try-catch ausstatten
- Aussagekraeftige Fehlermeldungen
- Logging bei kritischen Fehlern
- Fail-Fast Prinzip: bei Problemen sofort stoppen

### Keine Dummy- und Fallback-Werte
- Hardcodierte Dummy-Werte ohne Kennzeichnung sind VERBOTEN
- Versteckte Fallback-Werte bei Fehlern sind VERBOTEN
- Falls absolut noetig: eindeutig kennzeichnen mit `# DUMMY-WERT` oder `# FALLBACK`

## Root-Cause-Fixes

- **IMMER Root-Cause beheben, nie nur Symptome fixen**
- Problem bis zur Quelle zurueckverfolgen
- Keine Workarounds die das eigentliche Problem verschleiern
- Diese Regel gilt ausnahmslos bei jedem Issue

## Git / Versionierung

- NUR bei funktionierenden Aenderungen committen
- NUR auf explizite Anweisung committen — NIEMALS automatisch
- Commit-Messages auf Deutsch, beschreibend und konkret
- Format: `[Bereich] - [Kurze Beschreibung der Aenderung]`
- Sensible Daten (.env, API-Keys) NIEMALS committen

## Konfiguration

- API-Keys ueber Umgebungsvariablen (`.env`)
- `.env` immer in `.gitignore`
- Keine Passwoerter oder Keys im Code

## Wortwahl

- Keine martialischen Begriffe ("Kill the process", "toete den Prozess")
- Neutral formulieren ("stop the process", "beende den Prozess")

## Workflow

1. Problem analysieren und relevante Dateien finden
2. Plan erstellen (bei nicht-trivialen Aufgaben)
3. Plan zur Ueberpruefung vorlegen
4. Aufgaben nacheinander abarbeiten, jede als erledigt markieren
5. Einfachheit bevorzugen — minimale Aenderungen, keine massive Umbauten
6. Abschluss: Zusammenfassung + Git-Commit anbieten
