# CSCTS — Cocoa Supply Chain Traceability System

A web-based tool for discovering Swiss chocolate producers and collecting cocoa supply-chain data from their websites and reports.

## Overview

CSCTS automates the collection of cocoa sourcing data from Swiss chocolate producers. It uses a multi-stage pipeline:

1. **Search** — Discover chocolate-producer domains via Brave Search and Exa APIs
2. **Crawl** — Extract cocoa supplier and origin data from company websites and reports (Crawl4AI + LiteLLM/OpenRouter)
3. **Clean** — Normalize and deduplicate structured cocoa-source records
4. **Analyze** — Explore data through an interactive web dashboard

## Architecture

```
[Brave / Exa Search] → [chocolate producer domains] → [Crawl4AI + LLM] → [cocoa records in roaster_lot_raw] → [Cocoa clean-up] → [cocoa records in roaster_lot_clean]
                                              │
                                        Playwright-based crawling
                                        (JS rendering, dynamic pages)
                                              │
                                        LiteLLM → OpenRouter
                                        (provider-agnostic LLM calls)
                                              │
                                        Pydantic schema extraction
                                        (CocoaProfile structured JSON)
```

## Tech Stack

- **Backend**: Python, FastAPI, SQLite
- **LLM Extraction**: Crawl4AI, LiteLLM, OpenRouter (Modell in der
  Oberflaeche unter *Einstellungen* waehlbar; Startwert siehe
  `constants.DEFAULT_LLM_MODEL`)
- **Search**: Brave Search API, Exa API
- **Frontend**: Vanilla HTML/CSS/JS with interactive data tables

## Setup

### Prerequisites

- Python 3.10+
- API keys for: Brave Search, Exa, OpenRouter

### Installation

```bash
pip install -r requirements.txt

# Install Playwright browser for Crawl4AI
playwright install chromium
```

### Configuration

Create a `.env` file in the project root:

```env
BRAVE_API_KEY=your_brave_key
EXA_API_KEY=your_exa_key
OPENROUTER_API_KEY=your_openrouter_key
# Optional: UN-Comtrade-Key fuer vollstaendige Trade-Daten (Tab "Trade-Daten").
# Ohne Key wird der limitierte oeffentliche Preview-Endpoint genutzt.
# Registrierung: https://comtradedeveloper.un.org
COMTRADE_API_KEY=your_comtrade_key
# Optional: RoutingPanel auf dem VPS als zusaetzlicher LLM-Anbieter
# (Modelle mit Praefix "gateway:", z.B. "gateway:standard").
# Token ("rp_...") kommt vom Panel-Admin; die URL ist nur noetig, wenn sie
# von der Vorgabe abweicht.
LLM_GATEWAY_TOKEN=rp_your_token
# LLM_GATEWAY_URL=https://routingpanel.geodev.ch/v1
# Optional: lokales RoutingPanel (Testphase, Praefix "routingpanel:")
# ROUTINGPANEL_TOKEN=...
# ROUTINGPANEL_URL=http://127.0.0.1:8080/v1
```

### Run

```bash
# Windows (recommended for UTF-8 compatibility with Crawl4AI)
set PYTHONUTF8=1
python -m uvicorn app:app --host 127.0.0.1 --port 8008

# Linux / macOS
uvicorn app:app --host 127.0.0.1 --port 8008
```

Open `http://localhost:8008` in your browser.

## Pipeline

The active web interface is the Cocoa workflow. Kaffee-spezifische Tabellen
und bisherige Trade-Daten bleiben aus Kompatibilitaetsgruenden in der
Datenbank, werden aber nicht in die Kakao-Pipeline uebernommen.

| Step | Action | Description |
|------|--------|-------------|
| 0 | Producer domains | Manage Swiss chocolate-producer domains |
| 1 | Crawl (LLM) | Extract only manufacturer-reported cocoa sourcing data |
| 2 | Cocoa clean-up | Transfer cocoa records to clean data and normalize reported countries |
| 3 | Explore | Browse reported cocoa origins, regions, labels, quantities and prices |
| 4 | CSV export | Download only cocoa sourcing records |

The crawl does not infer unreported supply-chain intermediaries or split
multi-country origin statements into unsupported country-level transactions.
The full SQLite archive also retains legacy coffee and trade data.

## LLM Extraction

The LLM-based crawl (`llm_scraper.py`) extracts structured lot data:

- **Schema-based extraction**: Pydantic models capture manufacturer-reported cocoa sourcing, including origin, labels, quantities, prices and report year
- **Context-aware**: LLM understands page context — distinguishes retail pages from transparency reports
- **2-level link discovery**: Automatically finds transparency report links from blog indexes
- **Year tracking**: Extracts report year per lot for year-over-year analysis

Die Kosten je Voll-Crawl haengen vom gewaehlten Modell und Anbieter ab
(Einstellungen-Tab). Die fruehere Angabe (~$0.85 fuer 85 Domains) stammt aus
der Zeit vor RoutingPanel und Direktextraktion und ist nicht mehr belastbar;
eine Neu-Messung steht aus.

## Project Structure

Die verbindliche Modulübersicht steht in **`CLAUDE.md`** — dort sind alle
Backend-Module, Frontend-Dateien und die Importkette dokumentiert und werden
mit jeder Änderung nachgezogen.

AENDERUNG [25.08.2026]: F-55 des Fix-Plans — der frühere Strukturteil hier
nannte `scraper.py`, `analyze_data.py` und `_*.py`; keine dieser Dateien
existiert (der Regex-Scraper wurde beim Refactoring entfernt, die
Analyse-Skripte liegen im nicht versionierten `scripts/`). Auch der
Pipeline-Schritt „Crawl (Regex)" und die Angabe „Claude Haiku 4.5" waren
veraltet. Um die Drift nicht zu wiederholen, verweist die README jetzt auf die
eine gepflegte Quelle, statt sie zu duplizieren.

## Development

```bash
pytest                       # Testsuite (Konfiguration in pyproject.toml)
pytest --cov=. --cov-report=term
ruff check .                 # Linting
```

## License

Private project.
