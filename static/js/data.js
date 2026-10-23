/* ═══════════════════════════════════════════════════════════════════
   CSCTS — Data Explorer, Matching, Error Log
   Depends on: app.js (clearChildren, formatDate, attachSortHandlers,
               toast, showLoading, hideLoading, api)
   ═══════════════════════════════════════════════════════════════════ */

// ── Data Explorer ────────────────────────────────────────────────────

var currentExplorerTab = 'cocoa-clean';
var explorerPage = 0;
var explorerPageSize = 50;
var explorerAllRows = [];
var explorerTotal = 0; // AENDERUNG 10.06.2026: Server-Pagination
var explorerConfig = null;
var _explorerAnfrage = 0;

function switchExplorerTab(btn) {
    document.querySelectorAll('#explorer-tabs .filter-tab').forEach(function(t) { t.classList.remove('active'); });
    btn.classList.add('active');
    currentExplorerTab = btn.dataset.tab;
    explorerPage = 0;
    loadExplorerData();
}

async function loadExplorerData() {
    var endpoints = {
        // AENDERUNG [15.10.2026]: Cocoa-Ansicht zeigt Quellenangaben statt Kaffee-Felder.
        'cocoa-clean': { url: '/api/lots/cocoa/clean', title: 'Kakao-Beschaffungseintraege',
            cols: ['report_year','company','individual_transaction_reported','product_type','product_source_type','product_source_country','product_source_region','bean_source_world_region','bean_source_country','bean_source_countries','bean_source_region','bean_source_village','bean_source_farm','product_volume_kg','quantity','reported_share_pct','reported_product_scope','product_price_fob','product_price_currency','label_Fairtrade','label_Rainforest_Alliance_UTZ','label_EU_Organic','label_Swiss_Bio','label_Organic','label_Demeter','label_Natureland','label_ISO_34101','label_Fair_for_Life','label_FSC','label_company_specific','project_name','lot_number','exporter_name','source_url'] },
        // AENDERUNG 31.03.2026: region + cooperative als separate Spalten
        // AENDERUNG 04.05.2026: source_url statt source_type (Quelle = echte Webseite)
        'roaster-clean': { url: '/api/lots/roaster/clean', title: 'Roaster Lots (Clean)',
            cols: ['id','company','product_type','product_source_type','product_price_fob','product_price_currency','product_volume_kg','cocoa_variety','product_source_country','product_source_region','quantity','bean_source_world_region','bean_source_country','bean_source_region','bean_source_village','bean_source_farm','bean_sort','label_Fairtrade','label_Rainforest_Alliance_UTZ','label_EU_Organic','label_Swiss_Bio','label_Demeter','label_Natureland','label_ISO_34101','label_Fair_for_Life','label_FSC','label_company_specific','source_of_information_type','source_of_information','project_name','lot_number','exporter_name','report_year','roaster_name','coffee_name','origin_country','region','cooperative','variety','species','processing_method','producer','volume_kg','price_fob','ico_number','source_url','cultivation_system','organic_status','altitude_masl'] },
        'roaster-raw': { url: '/api/lots/roaster/raw', title: 'Roaster Lots (Raw)',
            cols: ['id','company','product_type','product_source_type','product_price_fob','product_price_currency','product_volume_kg','cocoa_variety','product_source_country','product_source_region','quantity','bean_source_world_region','bean_source_country','bean_source_region','bean_source_village','bean_source_farm','bean_sort','label_Fairtrade','label_Rainforest_Alliance_UTZ','label_EU_Organic','label_Swiss_Bio','label_Demeter','label_Natureland','label_ISO_34101','label_Fair_for_Life','label_FSC','label_company_specific','source_of_information_type','source_of_information','project_name','lot_number','exporter_name','report_year','roaster_name','origin_country','region','cooperative','variety','species','processing_method','producer','volume_sacks','volume_kg','price_fob','source_type','source_url','ico_number','processed','cultivation_system','organic_status','altitude_masl'] },
        'importer-clean': { url: '/api/lots/importer/clean', title: 'Importer Lots (Clean)',
            cols: ['id','importer_name','coffee_name','lot_number','origin','region','cooperative','warehouse_location','volume_kg','ico_number','source_url','organic_status','altitude_masl'] },
        'importer-raw': { url: '/api/lots/importer/raw', title: 'Importer Lots (Raw)',
            cols: ['id','importer_name','coffee_name','lot_number','origin','region','cooperative','warehouse_location','volume_sacks','volume_kg','ico_number','source_url','parsed','organic_status','altitude_masl'] },
    };

    explorerConfig = endpoints[currentExplorerTab];
    if (!explorerConfig) return;

    document.getElementById('explorer-title').textContent = explorerConfig.title;
    var cocoaNote = document.getElementById('cocoa-table-note');
    cocoaNote.style.display = currentExplorerTab === 'cocoa-clean' ? '' : 'none';

    // AENDERUNG [19.09.2026]: BH-40 — nur die JUENGSTE Anfrage darf rendern.
    // Beim schnellen Tabwechsel kam sonst eine aeltere Antwort zuletzt an und
    // zeigte Raw-Daten unter dem Titel "Clean".
    var anfrage = ++_explorerAnfrage;
    try {
        // AENDERUNG 10.06.2026: Server-Pagination — Endpoint liefert {rows, total}
        var data = await api(explorerConfig.url + '?limit=' + explorerPageSize
            + '&offset=' + (explorerPage * explorerPageSize));
        if (anfrage !== _explorerAnfrage) return;
        explorerAllRows = data.rows || [];
        explorerTotal = data.total || 0;
        // AENDERUNG [19.09.2026]: BH-40 — schrumpft der Bestand (Dedup,
        // Reset), lag die gemerkte Seite hinter dem Ende: "Keine Daten" ohne
        // Pager. Dann auf die letzte vorhandene Seite springen.
        if (!explorerAllRows.length && explorerTotal > 0 && explorerPage > 0) {
            explorerPage = Math.ceil(explorerTotal / explorerPageSize) - 1;
            return loadExplorerData();
        }
        document.getElementById('explorer-count').textContent = explorerTotal;
        renderExplorerPage();
    } catch (e) { /* handled */ }
}

// AENDERUNG [22.10.2026]: Speichern und Leeren fuer den Modellvergleich.
async function saveCocoaRun() {
    showLoading();
    try {
        var r = await api('/api/export/cocoa/save', { method: 'POST' });
        toast(r.rows + ' Eintraege gespeichert: ' + r.path, 'success');
    } catch (e) { /* api() zeigt Toast */ } finally { hideLoading(); }
}

async function clearCocoaData() {
    if (!confirm('Alle Kakao-Rohangaben und -Datensaetze loeschen und die Domains '
        + 'wieder als "nicht gecrawlt" markieren? Zuvor als CSV speichern!')) return;
    showLoading();
    try {
        await api('/api/pipeline/rescrape?scope=producer', { method: 'POST' });
        toast('Kakao-Tabellen geleert.', 'success');
        explorerPage = 0;
        loadExplorerData();
        if (typeof loadStats === 'function') loadStats();
    } catch (e) { /* api() zeigt Toast */ } finally { hideLoading(); }
}

/** Render a single cell in the explorer table based on column key. */
function _renderExplorerCell(td, col, val) {
    if (col === 'individual_transaction_reported') {
        td.textContent = val === true || val === 1 ? 'Ja' :
            (val === false || val === 0 ? 'Nein' : 'Nicht angegeben');
    } else if (col === 'bean_source_countries' && val) {
        try {
            var countries = JSON.parse(String(val));
            td.textContent = Array.isArray(countries) ? countries.join(', ') : String(val);
        } catch (e) {
            td.textContent = String(val);
        }
    } else if (col === 'reported_share_pct' && val != null) {
        td.style.fontFamily = "'JetBrains Mono', monospace";
        td.textContent = Number(val).toLocaleString('de-DE') + '%';
    } else if (col === 'ico_number' && val) {
        var span = document.createElement('span');
        span.className = 'ico-number';
        span.textContent = val;
        td.appendChild(span);
    } else if (col === 'source_url' && val) {
        var url = String(val);
        var domain = url;
        try { domain = new URL(url).hostname.replace(/^www\./, ''); } catch (e) { /* Fallback: Rohtext */ }
        // AENDERUNG [25.08.2026]: F-04 — Schema-Pruefung ueber createExternalLink.
        td.appendChild(createExternalLink(url, domain, 'source-link'));
    } else if (col === 'processed' || col === 'parsed') {
        var badge2 = document.createElement('span');
        badge2.className = val ? 'badge badge-success' : 'badge badge-warning';
        badge2.textContent = val ? 'Ja' : 'Nein';
        td.appendChild(badge2);
    } else if (col === 'volume_kg' && val != null) {
        td.style.fontFamily = "'JetBrains Mono', monospace";
        td.textContent = Number(val).toLocaleString('de-DE');
    } else if (['product_price_fob','product_volume_kg','quantity'].includes(col) && val != null) {
        td.style.fontFamily = "'JetBrains Mono', monospace";
        td.textContent = Number(val).toLocaleString('de-DE');
    } else if (col === 'price_fob' && val != null) {
        td.style.fontFamily = "'JetBrains Mono', monospace";
        td.textContent = '$' + Number(val).toFixed(2);
    } else if (col === 'altitude_masl' && val != null) {
        td.style.fontFamily = "'JetBrains Mono', monospace";
        td.textContent = Number(val).toLocaleString('de-DE') + ' m';
    } else if (col.indexOf('label_') === 0 && val != null) {
        td.textContent = val ? 'Ja' : 'Nein';
    } else {
        td.textContent = val != null ? String(val) : '';
    }
}

function renderExplorerPage() {
    var config = explorerConfig;
    var rows = explorerAllRows;
    var wrap = document.getElementById('explorer-table-wrap');
    clearChildren(wrap);

    if (!rows.length) {
        var empty = document.createElement('div');
        empty.className = 'empty-state';
        var icon = document.createElement('div');
        icon.className = 'empty-icon';
        icon.textContent = '\u2615';
        var p = document.createElement('p');
        p.textContent = 'Keine Daten vorhanden. Fuehren Sie zuerst die Pipeline aus.';
        empty.appendChild(icon);
        empty.appendChild(p);
        wrap.appendChild(empty);
        return;
    }

    var colLabels = {
        id: 'ID', roaster_name: 'Roaster', importer_name: 'Importer', coffee_name: 'Kaffee',
        company: 'Company', product_type: 'Product type', product_source_type: 'Source type',
        // AENDERUNG [15.10.2026]: Kennzeichnet explizit belegte Einzeltransaktionen tri-state.
        individual_transaction_reported: 'Individual transaction explicitly reported',
        bean_source_countries: 'Bean-origin country group',
        reported_share_pct: 'Reported share (%)',
        reported_product_scope: 'Share scope',
        product_price_fob: 'FOB price', product_price_currency: 'Currency',
        product_volume_kg: 'Product volume (kg)', cocoa_variety: 'Cocoa variety',
        product_source_country: 'Supplier country', product_source_region: 'Supplier region',
        quantity: 'Annual quantity (kg)', bean_source_world_region: 'Bean world region',
        bean_source_country: 'Bean country', bean_source_region: 'Bean region',
        bean_source_village: 'Bean village', bean_source_farm: 'Bean farm', bean_sort: 'Bean sort',
        label_Fairtrade: 'Fairtrade', label_Rainforest_Alliance_UTZ: 'Rainforest Alliance / UTZ',
        label_EU_Organic: 'EU Organic', label_Swiss_Bio: 'Swiss Bio',
        label_Organic: 'Organic (unspecified scheme)', label_Demeter: 'Demeter',
        label_Natureland: 'Natureland', label_ISO_34101: 'ISO 34101',
        label_Fair_for_Life: 'Fair for Life', label_FSC: 'FSC',
        label_company_specific: 'Other company label',
        source_of_information_type: 'Source type', source_of_information: 'Source information',
        origin_country: 'Herkunft', origin: 'Herkunft',
        region: 'Region', cooperative: 'Kooperative', region_cooperative: 'Region/Coop',
        volume_kg: 'Menge (kg)', volume_sacks: 'Saecke', price_fob: 'Preis FOB',
        source_url: 'Quelle', ico_number: 'ICO#', variety: 'Varietaet', species: 'Ursprungsart',
        processing_method: 'Aufbereitung', producer: 'Produzent', report_year: 'Jahr',
        processed: 'Status', parsed: 'Status',
        lot_number: 'Lot#', warehouse_location: 'Lager',
        cultivation_system: 'Anbausystem', organic_status: 'Bio-Status', altitude_masl: 'Hoehe (m)',
    };

    // AENDERUNG 10.06.2026: Server-Pagination — rows IST bereits die aktuelle Seite
    var totalPages = Math.max(1, Math.ceil(explorerTotal / explorerPageSize));
    var startIdx = explorerPage * explorerPageSize;
    var endIdx = startIdx + rows.length;
    var pageRows = rows;

    var table = document.createElement('table');
    // AENDERUNG [25.08.2026]: F-42 des Fix-Plans — stabile Tabellen-ID.
    // Root Cause: renderExplorerPage erzeugte bei JEDEM Seitenwechsel ein
    // neues <table> ohne id; attachSortHandlers und attachFilterHandlers
    // vergaben daraufhin eine ZUFAELLIGE id und legten darunter eine
    // vollstaendige Kopie der Seitendaten plus ein Set je Spalte in drei
    // globalen Objekten ab — entfernt wurde nie etwas. Wer 200 Seiten
    // durchblaettert, haelt 200 Datenkopien im Speicher, obwohl die
    // zugehoerigen DOM-Elemente laengst verworfen sind. Nebeneffekt: Sortier-
    // und Filtereinstellung gingen bei jedem Blaettern verloren, weil die id
    // wechselte.
    // Mit einer stabilen id pro Tab existiert hoechstens ein Eintrag je Tab,
    // und die Einstellungen ueberleben den Seitenwechsel.
    table.id = 'explorer-tbl-' + currentExplorerTab;
    var thead = document.createElement('thead');
    var headerRow = document.createElement('tr');
    config.cols.forEach(function(c) {
        var th = document.createElement('th');
        th.textContent = colLabels[c] || c;
        headerRow.appendChild(th);
    });
    thead.appendChild(headerRow);
    table.appendChild(thead);

    var tbodyEl = document.createElement('tbody');
    table.appendChild(tbodyEl);

    // AENDERUNG 10.06.2026: Sort/Filter wirken auf die geladene Seite
    // (Server-Pagination, gleiches Verhalten wie Matches-Tabelle)
    var renderExplorerBody = function(sortedRows) {
        explorerAllRows = sortedRows;
        clearChildren(tbodyEl);
        sortedRows.forEach(function(r) {
            var tr = document.createElement('tr');
            config.cols.forEach(function(c) {
                var td = document.createElement('td');
                _renderExplorerCell(td, c, r[c]);
                tr.appendChild(td);
            });
            tbodyEl.appendChild(tr);
        });
    };

    // Render current page
    clearChildren(tbodyEl);
    pageRows.forEach(function(r) {
        var tr = document.createElement('tr');
        config.cols.forEach(function(c) {
            var td = document.createElement('td');
            _renderExplorerCell(td, c, r[c]);
            tr.appendChild(td);
        });
        tbodyEl.appendChild(tr);
    });

    wrap.appendChild(table);
    attachSortHandlers(table, rows, config.cols, renderExplorerBody);
    // AENDERUNG 10.03.2026: Spaltenfilter fuer Explorer-Tabelle
    attachFilterHandlers(table, rows, config.cols, renderExplorerBody);

    // Pagination controls
    if (totalPages > 1) {
        var pager = document.createElement('div');
        pager.style.cssText = 'display:flex;align-items:center;justify-content:center;gap:0.75rem;margin-top:1rem;padding:0.75rem;';

        // AENDERUNG 10.06.2026: Blaettern laedt die naechste Seite vom Server
        var prevBtn = document.createElement('button');
        prevBtn.className = 'btn btn-secondary btn-sm';
        prevBtn.textContent = '\u25C0 Zurueck';
        prevBtn.disabled = explorerPage === 0;
        prevBtn.addEventListener('click', function() { explorerPage--; loadExplorerData(); });

        var info = document.createElement('span');
        info.style.cssText = "font-size:0.85rem;font-family:'JetBrains Mono',monospace;";
        info.textContent = 'Seite ' + (explorerPage + 1) + ' / ' + totalPages + '  (' + (startIdx + 1) + '-' + endIdx + ' von ' + explorerTotal + ')';

        var nextBtn = document.createElement('button');
        nextBtn.className = 'btn btn-secondary btn-sm';
        nextBtn.textContent = 'Weiter \u25B6';
        nextBtn.disabled = explorerPage >= totalPages - 1;
        nextBtn.addEventListener('click', function() { explorerPage++; loadExplorerData(); });

        pager.appendChild(prevBtn);
        pager.appendChild(info);
        pager.appendChild(nextBtn);
        wrap.appendChild(pager);
    }
}


// ── Errors (F-16/F-17) ──────────────────────────────────────────────

async function loadErrors() {
    try {
        // AENDERUNG [25.08.2026]: F-47 des Fix-Plans — Gesamtzahl anzeigen.
        // Root Cause: rows.length war durch das Limit gedeckelt; ab 100
        // Fehlern zeigte der Tab dauerhaft "100", ob 100 oder 12.000 Fehler
        // vorlagen war nicht mehr unterscheidbar.
        var antwort = await api('/api/errors?limit=100');
        var rows = antwort.rows || [];
        var gesamt = antwort.total != null ? antwort.total : rows.length;
        document.getElementById('error-count').textContent =
            gesamt > rows.length ? (gesamt + ' (neueste ' + rows.length + ')') : gesamt;
        var tbody = document.getElementById('errors-table');
        clearChildren(tbody);

        if (!rows.length) {
            var tr = document.createElement('tr');
            var td = document.createElement('td');
            td.colSpan = 5;
            td.style.textAlign = 'center';
            td.style.color = 'var(--light-roast)';
            td.textContent = 'Keine Fehler protokolliert';
            tr.appendChild(td);
            tbody.appendChild(tr);
            return;
        }

        var renderErrorBody = function(sortedRows) {
            clearChildren(tbody);
            sortedRows.forEach(function(r) {
                var tr = document.createElement('tr');

                var td1 = document.createElement('td');
                td1.style.whiteSpace = 'nowrap';
                td1.style.fontFamily = "'JetBrains Mono', monospace";
                td1.style.fontSize = '0.78rem';
                td1.textContent = formatDate(r.timestamp);

                var td2 = document.createElement('td');
                var b1 = document.createElement('span');
                b1.className = 'badge badge-warning';
                b1.textContent = r.module;
                td2.appendChild(b1);

                var td3 = document.createElement('td');
                var b2 = document.createElement('span');
                b2.className = 'badge badge-error';
                b2.textContent = r.error_type;
                td3.appendChild(b2);

                var td4 = document.createElement('td');
                td4.style.fontSize = '0.82rem';
                td4.textContent = r.message || '';

                var td5 = document.createElement('td');
                td5.style.fontSize = '0.78rem';
                td5.style.maxWidth = '200px';
                td5.style.overflow = 'hidden';
                td5.style.textOverflow = 'ellipsis';
                td5.textContent = r.url || '';

                tr.appendChild(td1); tr.appendChild(td2); tr.appendChild(td3);
                tr.appendChild(td4); tr.appendChild(td5);
                tbody.appendChild(tr);
            });
        };

        renderErrorBody(rows);
        var errorTable = tbody.closest('table');
        if (errorTable) {
            attachSortHandlers(errorTable, rows, ['timestamp', 'module', 'error_type', 'message', 'url'], renderErrorBody);
            // AENDERUNG 10.03.2026: Spaltenfilter fuer Error-Tabelle
            attachFilterHandlers(errorTable, rows, ['timestamp', 'module', 'error_type', 'message', 'url'], renderErrorBody);
        }
    } catch (e) { /* handled */ }
}
