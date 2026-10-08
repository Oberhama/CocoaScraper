/* ═══════════════════════════════════════════════════════════════════
   CSCTS Frontend Application — Core Utilities
   Coffee Supply Chain Traceability System

   This file provides shared utilities used by all other JS modules:
     domains.js, pipeline.js, data.js, settings.js

   Sicherheitsprinzip: Das DOM wird durchgehend ueber textContent aufgebaut,
   nie ueber innerHTML mit Fremddaten. Ausgehende Links laufen ueber
   safeHref()/createExternalLink() (Schema-Whitelist).

   AENDERUNG [25.08.2026]: F-50 des Fix-Plans — Kommentar korrigiert und
   escHtml() entfernt. Die Funktion wurde nirgends aufgerufen (toter Code),
   der alte Kommentar behauptete aber, alle dynamischen Inhalte liefen
   darueber. Kuenftige Aenderungen haetten sich faelschlich darauf verlassen;
   tatsaechlich ist textContent der bessere Schutz.
   ═══════════════════════════════════════════════════════════════════ */

const API = '';

// ── Utilities (defined first, used everywhere) ──────────────────────

// AENDERUNG [25.08.2026]: F-04 des Fix-Plans — Schema-Pruefung fuer ausgehende
// Links. Root Cause: An drei Stellen (data.js Quell-Link, trade.js Website und
// Report-Link) wurde `a.href` direkt aus Werten gesetzt, die aus gecrawlten
// Fremdseiten bzw. aus LLM-Antworten stammen. Ein Lot mit
// source_url = "javascript:fetch('/api/reset',{method:'POST'})" erzeugte damit
// einen anklickbaren Link, der Code im Origin der Anwendung ausfuehrt. Das war
// die einzige verbliebene XSS-Flaeche — der Rest des Frontends baut das DOM
// durchgehend ueber textContent auf.
function safeHref(url) {
    if (url === null || url === undefined) return null;
    try {
        var u = new URL(String(url), window.location.href);
        return (u.protocol === 'http:' || u.protocol === 'https:') ? u.href : null;
    } catch (e) {
        return null;
    }
}

/**
 * Baut einen externen Link. Ist das Ziel kein gueltiges http(s)-Schema,
 * entsteht bewusst ein <span> statt eines <a>: die Information bleibt
 * sichtbar und nachvollziehbar, nur eben nicht anklickbar.
 */
function createExternalLink(url, text, className) {
    var ziel = safeHref(url);
    var el;
    if (ziel) {
        el = document.createElement('a');
        el.href = ziel;
        el.target = '_blank';
        el.rel = 'noopener noreferrer';
        el.title = String(url);
    } else {
        el = document.createElement('span');
        el.className = 'unsafe-url';
        el.title = 'Kein gueltiges http(s)-Ziel — nicht anklickbar: ' + String(url);
    }
    if (className) {
        el.className = el.className ? el.className + ' ' + className : className;
    }
    el.textContent = (text === undefined || text === null || text === '')
        ? String(url) : String(text);
    return el;
}

function formatDate(iso) {
    if (!iso) return '';
    try {
        // SQLite returns "YYYY-MM-DD HH:MM:SS" — replace space with T for JS Date
        // AENDERUNG [25.08.2026]: F-43 des Fix-Plans — UTC kennzeichnen.
        // Root Cause: Die betroffenen Spalten werden mit DEFAULT (datetime('now'))
        // gefuellt; SQLite liefert dort UTC OHNE Zeitzonen-Suffix. JavaScript
        // interpretiert '2026-08-07T12:00:00' nach ES2015 als LOKALE Zeit. Ein
        // um 12:00 UTC protokollierter Fehler erschien in Deutschland als 12:00
        // statt 14:00; die Abweichung wechselt zur Zeitumstellung zwischen 1 und
        // 2 Stunden. Betroffen: Audit-Log, Error-Log, Domain-Liste. Die
        // Job-Zeitstempel sind korrekt, weil sie '+00:00' tragen — deshalb wird
        // das 'Z' nur angehaengt, wenn noch kein Suffix vorhanden ist.
        let normalized = iso.replace(' ', 'T');
        if (!/[Zz]|[+-]\d{2}:?\d{2}$/.test(normalized)) normalized += 'Z';
        const d = new Date(normalized);
        if (isNaN(d.getTime())) return iso;
        return d.toLocaleString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
    } catch { return iso; }
}

// ── Safe DOM helpers ────────────────────────────────────────────────

function clearChildren(el) {
    while (el.firstChild) el.removeChild(el.firstChild);
}

// ── Sortable Table Utility ──────────────────────────────────────────

var sortState = {};

/**
 * Make a table sortable by clicking column headers.
 * Uses event delegation so it only attaches one listener per table.
 * Can be called repeatedly with updated data/renderFn (e.g. on reload).
 *
 * options.tristate (default false): wenn true, durchlaeuft ein wiederholter
 *   Klick auf dieselbe Spalte aufsteigend -> absteigend -> unsortiert
 *   (Original-Reihenfolge wiederhergestellt). Ohne tristate bleibt das
 *   bisherige Verhalten (nur aufsteigend <-> absteigend) erhalten.
 */
// AENDERUNG 10.06.2026: 3-Zustands-Sortierung (opt-in via options.tristate)
function attachSortHandlers(tableEl, data, colKeys, renderBodyFn, options) {
    options = options || {};
    var tristate = options.tristate === true;
    var tableId = tableEl.id || ('sort-' + Math.random().toString(36).substr(2, 9));
    if (!tableEl.id) tableEl.id = tableId;

    // Store current data & render function (updated on each load)
    tableEl._sortData = data;
    tableEl._sortOriginal = data.slice();  // Original-Reihenfolge fuer Reset
    tableEl._sortRender = renderBodyFn;
    tableEl._sortKeys = colKeys;
    tableEl._sortTristate = tristate;

    var thead = tableEl.querySelector('thead');
    if (!thead) return;

    // Mark sortable columns
    var ths = thead.querySelectorAll('th');
    ths.forEach(function(th, i) {
        if (i < colKeys.length && colKeys[i]) th.classList.add('sortable');
    });

    // Only attach delegation listener once per table element
    if (!tableEl._sortAttached) {
        tableEl._sortAttached = true;
        thead.addEventListener('click', function(e) {
            var th = e.target.closest('th');
            if (!th || !th.classList.contains('sortable')) return;

            var allThs = thead.querySelectorAll('th');
            var index = Array.prototype.indexOf.call(allThs, th);
            var keys = tableEl._sortKeys;
            if (index < 0 || index >= keys.length || !keys[index]) return;

            // dir: 0 = unsortiert (Original), 1 = aufsteigend, 2 = absteigend
            var state = sortState[tableId] || { col: -1, dir: 0 };
            if (state.col === index) {
                state.dir += 1;
                if (state.dir > 2) state.dir = tableEl._sortTristate ? 0 : 1;
            } else {
                state.col = index;
                state.dir = 1;
            }
            sortState[tableId] = state;

            if (state.dir === 0) {
                // 3. Klick: Sortierung zuruecksetzen (Original-Reihenfolge)
                state.col = -1;
                tableEl._sortAktiv = null;
                updateSortArrows(tableEl, -1, true);
                // AENDERUNG [25.08.2026]: F-42 des Fix-Plans — aktive Filter
                // erhalten. Vorher wurde _sortOriginal direkt gerendert, also
                // der UNGEFILTERTE Stand; die Filter-Symbole blieben aber als
                // aktiv markiert. Der Nutzer glaubte, einen Ausschnitt zu
                // sehen, sah aber alles.
                if (typeof tableEl._reapplyFilters === 'function') {
                    tableEl._reapplyFilters();
                } else {
                    tableEl._sortData = tableEl._sortOriginal.slice();
                    tableEl._sortRender(tableEl._sortData);
                }
                return;
            }

            var asc = state.dir === 1;
            var key = keys[index];
            // AENDERUNG [19.09.2026]: BH-40 — aktive Sortierung merken, damit
            // ein Filterwechsel sie wieder anwendet (vorher blieb der Pfeil
            // stehen, die Zeilen kamen aber in Originalreihenfolge).
            tableEl._sortAktiv = { key: key, asc: asc };
            tableEl._sortData.sort(sortVergleich(key, asc));

            tableEl._sortRender(tableEl._sortData);
            updateSortArrows(tableEl, index, asc);
        });
    }
}

// AENDERUNG [19.09.2026]: BH-40 — Vergleich mit localeCompare: Umlaute
// ("Äthiopien" vor "Brasilien") und Zahlen in Texten ("Lot 9" vor "Lot 10");
// der Vergleich mit < sortierte nach Codepunkten.
var _SORT_COLLATOR = new Intl.Collator('de', { numeric: true, sensitivity: 'base' });

function sortVergleich(key, asc) {
    return function(a, b) {
        var va = a[key], vb = b[key];
        if (va == null && vb == null) return 0;
        if (va == null) return 1;
        if (vb == null) return -1;
        var ergebnis = (typeof va === 'number' && typeof vb === 'number')
            ? va - vb
            : _SORT_COLLATOR.compare(String(va), String(vb));
        return asc ? ergebnis : -ergebnis;
    };
}

function updateSortArrows(tableEl, activeIndex, asc) {
    var ths = tableEl.querySelectorAll('thead th');
    ths.forEach(function(th, i) {
        var arrow = th.querySelector('.sort-arrow');
        if (arrow) arrow.remove();
        if (i === activeIndex) {
            var span = document.createElement('span');
            span.className = 'sort-arrow';
            span.textContent = asc ? ' \u25B2' : ' \u25BC';
            th.appendChild(span);
        }
    });
}


// ── Navigation ──────────────────────────────────────────────────────

document.querySelectorAll('.nav-item[data-page]').forEach(item => {
    item.addEventListener('click', (e) => {
        e.preventDefault();
        navigateTo(item.dataset.page);
    });
});

// AENDERUNG [30.08.2026]: W2.5 des Fixplans — EINE Registry statt drei
// getrennt gepflegter Listen derselben 14 Seiten (Titel-Map, loadPageData-
// Switch, frontend_assembly.SEITEN). SEITEN in frontend_assembly.py bleibt
// die fuehrende Quelle; tests/test_frontend_assembly.py haelt diese
// Registry dagegen. `load: null` heisst: die Seite arbeitet rein ueber
// onclick-Handler und laedt nichts beim Betreten (pipeline, ico-detection,
// export) — das ist gewollt, kein Versehen.
// Loader als Closures, weil die Zielfunktionen erst in spaeter geladenen
// Dateien definiert werden.
var PAGE_REGISTRY = {
    'dashboard':        { title: 'Dashboard',
                          load: function() { loadStats(); loadAuditLog(); } },
    'roaster-domains':  { title: 'Roaster Domains (F-01)',
                          load: function() { loadDomains('roaster'); } },
    'importer-domains': { title: 'Importer Domains (F-06)',
                          load: function() { loadDomains('importer'); } },
    'pipeline':         { title: 'Crawling & Extraktion (F-02 bis F-09)',
                          load: null },
    'normalization':    { title: 'Normalisierung (F-12/F-13)',
                          load: function() { loadValidationSummary(); loadGapFillPreview(); } },
    'data-explorer':    { title: 'Daten-Explorer',
                          load: function() { loadExplorerData(); } },
    'matching':         { title: 'Fingerprint Matching (F-10/F-11)',
                          load: function() { loadMatches(); } },
    'exporter-mapping': { title: 'Exporter Mapping',
                          load: function() { loadExporterMappings(); } },
    'trade-data':       { title: 'Trade-Daten (Exporter/Trader)',
                          load: function() { loadTradeSummary(); } },
    'ico-detection':    { title: 'ICO-Erkennung (F-18)',
                          load: null },
    'export':           { title: 'Datenexport (F-14/F-15)',
                          load: null },
    'runs':             { title: 'Crawl-Runs',
                          load: function() { loadRunsPage(); } },
    'errors':           { title: 'Error Log (F-16/F-17)',
                          load: function() { loadErrors(); } },
    'settings':         { title: 'Einstellungen',
                          load: function() { loadSettings(); loadPdfStages(); } },
};

var _currentPage = 'dashboard';

function navigateTo(page) {
    document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
    const navItem = document.querySelector('.nav-item[data-page="' + page + '"]');
    if (navItem) navItem.classList.add('active');

    document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
    const pageEl = document.getElementById('page-' + page);
    if (pageEl) pageEl.classList.add('active');

    const eintrag = PAGE_REGISTRY[page];
    document.getElementById('page-title').textContent = eintrag ? eintrag.title : page;
    _currentPage = page;
    loadPageData(page);
}

function loadPageData(page) {
    var eintrag = PAGE_REGISTRY[page];
    if (eintrag && eintrag.load) eintrag.load();
}

// AENDERUNG [30.08.2026]: W2.5 — der Topbar-Refresh laedt die AKTIVE Seite
// neu; vorher rief er fest loadStats() und aktualisierte damit auf jeder
// Seite nur die (unsichtbaren) Dashboard-Kacheln.
function refreshActivePage() {
    loadPageData(_currentPage);
}

// ── Toast notifications ─────────────────────────────────────────────

function toast(message, type) {
    type = type || 'info';
    const container = document.getElementById('toast-container');
    const el = document.createElement('div');
    el.className = 'toast toast-' + type;
    el.textContent = message; // textContent is safe
    container.appendChild(el);
    setTimeout(function() { el.remove(); }, 4000);
}

// ── Loading overlay ─────────────────────────────────────────────────

function showLoading() { document.getElementById('loading').classList.add('show'); }
function hideLoading() { document.getElementById('loading').classList.remove('show'); }

// ── API helper ──────────────────────────────────────────────────────

async function api(url, options) {
    options = options || {};
    try {
        const res = await fetch(API + url, Object.assign({
            headers: { 'Content-Type': 'application/json' },
        }, options));
        if (!res.ok) {
            const err = await res.json().catch(function() { return { detail: res.statusText }; });
            // AENDERUNG [30.08.2026]: auch err.error auswerten — die
            // Job-Start-Endpoints melden 409/500 mit {"error": "..."} statt
            // FastAPIs {"detail": "..."}; vorher wurde daraus ein
            // JSON-String als Fehlermeldung.
            const e = new Error(err.detail || err.error || JSON.stringify(err));
            e.status = res.status;
            throw e;
        }
        return await res.json();
    } catch (e) {
        toast('Fehler: ' + e.message, 'error');
        throw e;
    }
}

// ── Dashboard ───────────────────────────────────────────────────────

async function loadStats() {
    try {
        const s = await api('/api/stats');
        const grid = document.getElementById('stats-grid');
        clearChildren(grid);

        var cards = [
            { label: 'Roaster Domains', value: s.roaster_domains, accent: 'amber' },
            { label: 'Importer Domains', value: s.importer_domains, accent: 'copper' },
            { label: 'Roaster Lots (Clean)', value: s.roaster_lot_clean, accent: 'sage' },
            { label: 'Importer Lots (Clean)', value: s.importer_lot_clean, accent: 'sky' },
            { label: 'Matches gesamt', value: s.lot_match, accent: 'sage' },
            { label: 'High Confidence', value: s.match_high, accent: 'sage' },
            { label: 'Medium Confidence', value: s.match_medium, accent: 'amber' },
            { label: 'Fehler (24h)', value: s.errors_24h, accent: 'berry' },
        ];

        cards.forEach(function(c) {
            var card = document.createElement('div');
            card.className = 'stat-card accent-' + c.accent;
            var lbl = document.createElement('div');
            lbl.className = 'stat-label';
            lbl.textContent = c.label;
            var val = document.createElement('div');
            val.className = 'stat-value';
            val.textContent = c.value;
            card.appendChild(lbl);
            card.appendChild(val);
            grid.appendChild(card);
        });
    } catch (e) { /* handled by api() */ }
}

async function loadAuditLog() {
    try {
        var rows = await api('/api/audit?limit=20');
        var tbody = document.getElementById('audit-table');
        clearChildren(tbody);

        if (!rows.length) {
            var tr = document.createElement('tr');
            var td = document.createElement('td');
            td.colSpan = 3;
            td.style.textAlign = 'center';
            td.style.color = 'var(--light-roast)';
            td.textContent = 'Keine Aktivitaeten';
            tr.appendChild(td);
            tbody.appendChild(tr);
            return;
        }

        var renderAuditBody = function(sortedRows) {
            clearChildren(tbody);
            sortedRows.forEach(function(r) {
                var tr = document.createElement('tr');

                var td1 = document.createElement('td');
                td1.style.whiteSpace = 'nowrap';
                td1.style.fontFamily = "'JetBrains Mono', monospace";
                td1.style.fontSize = '0.78rem';
                td1.textContent = formatDate(r.timestamp);

                var td2 = document.createElement('td');
                var badge = document.createElement('span');
                badge.className = 'badge badge-success';
                badge.textContent = r.action;
                td2.appendChild(badge);

                var td3 = document.createElement('td');
                td3.style.fontSize = '0.82rem';
                td3.textContent = r.details || '';

                tr.appendChild(td1);
                tr.appendChild(td2);
                tr.appendChild(td3);
                tbody.appendChild(tr);
            });
        };

        renderAuditBody(rows);
        var auditTable = tbody.closest('table');
        if (auditTable) {
            attachSortHandlers(auditTable, rows, ['timestamp', 'action', 'details'], renderAuditBody);
            // AENDERUNG 10.03.2026: Spaltenfilter fuer Audit-Tabelle
            attachFilterHandlers(auditTable, rows, ['timestamp', 'action', 'details'], renderAuditBody);
        }
    } catch (e) { /* handled */ }
}

// ── Initial load ────────────────────────────────────────────────────

loadStats();
loadAuditLog();
