/**
 * Author: rahn
 * Datum: 25.08.2026
 * Version: 1.0
 * Beschreibung: Trade-Drilldown — Exporteur-Profil, Tochtergesellschaften,
 *               Berichte und paginierte Handelsstroeme.
 *               Aus trade.js ausgelagert (500-Zeilen-Regel).
 *
 * AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
 * trade.js lag bei 584 Zeilen. Der Schnitt trennt die Uebersicht und die
 * Job-Steuerung (trade.js) von der Detailansicht eines einzelnen Exporteurs.
 * Muss NACH trade.js geladen werden.
 */


// ── Drilldown ───────────────────────────────────────────────────────

// AENDERUNG [19.09.2026]: BH-40 — Zaehler je Anfrageart. Wechselte der
// Nutzer schnell von Gruppe A zu B, kam die Antwort fuer A mitunter zuletzt
// an und erschien unter dem Titel von B. Nur die juengste Anfrage rendert.
var _drilldownAnfrage = 0;
var _flowsAnfrage = 0;

async function openTradeDrilldown(group) {
    var anfrage = ++_drilldownAnfrage;
    tradeDrilldownGroup = group;
    tradeFlowsOffset = 0;
    document.getElementById('trade-drilldown').style.display = '';
    document.getElementById('trade-drilldown-title').textContent = group;
    try {
        var data = await api('/api/trade/exporters?group=' + encodeURIComponent(group));
        if (anfrage !== _drilldownAnfrage) return;
        renderTradeProfile(data);
        renderTradeSubsidiaries(data.subsidiaries || []);
        renderTradeReports(data.reports || []);
        loadTradeFlows(0);
        document.getElementById('trade-drilldown').scrollIntoView({ behavior: 'smooth' });
    } catch (e) { /* api() zeigt Toast */ }
}

function closeTradeDrilldown() {
    tradeDrilldownGroup = null;
    document.getElementById('trade-drilldown').style.display = 'none';
}

function tradeProfileRow(label, value) {
    var row = document.createElement('div');
    row.style.marginBottom = '0.25rem';
    var b = document.createElement('strong');
    b.textContent = label + ': ';
    row.appendChild(b);
    row.appendChild(document.createTextNode(value));
    return row;
}

function renderTradeProfile(data) {
    var container = document.getElementById('trade-profile-card');
    clearChildren(container);

    var totals = data.totals || {};
    var totalsRow = tradeProfileRow(
        'Datenlage',
        (totals.flow_count || 0) + ' Flows' +
        (totals.first_period ? ', ' + totals.first_period + ' bis ' + totals.last_period : '')
    );
    container.appendChild(totalsRow);

    // AENDERUNG [25.08.2026]: F-29 — Volumen je Quelle einzeln ausweisen statt
    // eine quellenuebergreifende Summe zu bilden, die fachlich falsch waere.
    var jeQuelle = data.totals_by_source || [];
    if (jeQuelle.length) {
        var text = jeQuelle.map(function(s) {
            return s.source + ': ' + (_formatTonnen(s.volume_kg) || 'kein Volumen')
                 + ' (' + s.flow_count + ' Flows, ' + s.period_type + ')';
        }).join('  ·  ');
        container.appendChild(tradeProfileRow('Volumen je Quelle', text));
    }

    var p = data.profile;
    if (!p) {
        var hint = document.createElement('div');
        hint.style.color = 'var(--light-roast)';
        hint.style.fontSize = '0.85rem';
        hint.textContent = 'Noch kein LLM-Profil vorhanden — Recherche starten (🤖).';
        container.appendChild(hint);
        return;
    }

    if (p.summary) container.appendChild(tradeProfileRow('Profil', p.summary));
    if (p.headquarters) container.appendChild(tradeProfileRow('Hauptsitz', p.headquarters));
    if (p.website) {
        var row = document.createElement('div');
        row.style.marginBottom = '0.25rem';
        var b = document.createElement('strong');
        b.textContent = 'Website: ';
        row.appendChild(b);
        // AENDERUNG [25.08.2026]: F-04 — website stammt direkt aus der
        // LLM-Antwort (llm_exporter_research.py) und war ungeprueft.
        row.appendChild(createExternalLink(p.website, p.website));
        container.appendChild(row);
    }
    if (p.sourcing_countries && p.sourcing_countries.length) {
        container.appendChild(tradeProfileRow('Sourcing-Laender', p.sourcing_countries.join(', ')));
    }
    if (p.estimated_annual_volume_kg) {
        var volText = Math.round(p.estimated_annual_volume_kg / 1000).toLocaleString('de-DE') + ' t/Jahr';
        if (p.volume_statement) volText += ' — Beleg: "' + p.volume_statement + '"';
        container.appendChild(tradeProfileRow('Jahresvolumen (LLM)', volText));
    }
    if (p.certifications && p.certifications.length) {
        container.appendChild(tradeProfileRow('Zertifizierungen', p.certifications.join(', ')));
    }
    if (p.farmer_programs && p.farmer_programs.length) {
        container.appendChild(tradeProfileRow('Farmer-Programme', p.farmer_programs.join(', ')));
    }
    var meta = document.createElement('div');
    meta.style.fontSize = '0.75rem';
    meta.style.color = 'var(--light-roast)';
    meta.textContent = 'LLM-Profil vom ' + String(p.created_at || '').slice(0, 10) +
        (p.model ? ' (' + p.model + ')' : '');
    container.appendChild(meta);
}

// AENDERUNG 10.06.2026: Tochtergesellschaften der Gruppe im Drilldown anzeigen
function renderTradeSubsidiaries(subsidiaries) {
    var container = document.getElementById('trade-subsidiaries');
    clearChildren(container);

    var heading = document.createElement('h4');
    heading.style.margin = '0.5rem 0';
    heading.textContent = 'Tochtergesellschaften (' + subsidiaries.length + ')';
    container.appendChild(heading);

    if (!subsidiaries.length) {
        var hint = document.createElement('div');
        hint.style.color = 'var(--light-roast)';
        hint.style.fontSize = '0.85rem';
        hint.textContent = 'Keine Tochtergesellschaften im Mapping hinterlegt.';
        container.appendChild(hint);
        return;
    }

    var wrap = document.createElement('div');
    wrap.className = 'table-wrap';
    var table = document.createElement('table');

    var thead = document.createElement('thead');
    var htr = document.createElement('tr');
    ['Name', 'Land', 'Marken / Aliase', 'Notiz'].forEach(function(label) {
        var th = document.createElement('th');
        th.textContent = label;
        htr.appendChild(th);
    });
    thead.appendChild(htr);
    table.appendChild(thead);

    var tbody = document.createElement('tbody');
    subsidiaries.forEach(function(s) {
        var tr = document.createElement('tr');

        var tdName = document.createElement('td');
        tdName.style.fontWeight = '500';
        tdName.textContent = s.subsidiary_name || '';
        tr.appendChild(tdName);

        var tdCountry = document.createElement('td');
        tdCountry.textContent = s.country || '–';
        tr.appendChild(tdCountry);

        var tdAlias = document.createElement('td');
        tdAlias.textContent = s.alias_brands ? s.alias_brands.split(',').join(', ') : '–';
        tr.appendChild(tdAlias);

        var tdNotes = document.createElement('td');
        tdNotes.style.color = 'var(--light-roast)';
        tdNotes.style.fontSize = '0.85rem';
        tdNotes.textContent = s.notes || '–';
        tr.appendChild(tdNotes);

        tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    container.appendChild(wrap);
}

function renderTradeReports(reports) {
    var container = document.getElementById('trade-reports-list');
    clearChildren(container);
    if (!reports.length) {
        container.textContent = 'Keine Berichte/News vorhanden.';
        container.style.color = 'var(--light-roast)';
        container.style.fontSize = '0.85rem';
        return;
    }
    container.style.color = '';
    reports.forEach(function(r) {
        var row = document.createElement('div');
        row.style.marginBottom = '0.4rem';
        row.style.fontSize = '0.85rem';

        var badge = document.createElement('span');
        badge.className = 'badge ' + (r.parse_status === 'parsed' ? 'badge-success' : 'badge-warning');
        badge.textContent = r.report_type || 'other';
        row.appendChild(badge);

        // AENDERUNG [25.08.2026]: F-04 — Report-URL stammt aus der LLM-Recherche.
        var a = createExternalLink(r.url, r.title || r.url);
        a.style.marginLeft = '0.4rem';
        row.appendChild(a);

        if (r.published_date) {
            row.appendChild(document.createTextNode(' (' + r.published_date + ')'));
        }
        if (r.summary) {
            var sum = document.createElement('div');
            sum.style.color = 'var(--light-roast)';
            sum.style.marginLeft = '0.2rem';
            sum.textContent = r.summary;
            row.appendChild(sum);
        }
        container.appendChild(row);
    });
}

// ── Flows (paginiert) ───────────────────────────────────────────────

async function loadTradeFlows(offset) {
    if (tradeDrilldownGroup == null) return;
    if (offset != null) tradeFlowsOffset = offset;
    var params = new URLSearchParams({
        exporter: tradeDrilldownGroup,
        limit: TRADE_FLOWS_LIMIT,
        offset: tradeFlowsOffset
    });
    var source = document.getElementById('trade-flow-source').value;
    var origin = document.getElementById('trade-flow-origin').value.trim();
    if (source) params.set('source', source);
    if (origin) params.set('origin', origin);

    var anfrage = ++_flowsAnfrage;
    try {
        var data = await api('/api/trade/flows?' + params.toString());
        if (anfrage !== _flowsAnfrage) return;
        var tbody = document.getElementById('trade-flows-table');
        clearChildren(tbody);

        if (!data.rows.length) {
            var tr = document.createElement('tr');
            var td = document.createElement('td');
            td.colSpan = 9;
            td.style.textAlign = 'center';
            td.style.color = 'var(--light-roast)';
            td.textContent = 'Keine Fluesse vorhanden — Strukturdaten abrufen oder Recherche starten.';
            tr.appendChild(td);
            tbody.appendChild(tr);
        }

        data.rows.forEach(function(f) {
            var tr = document.createElement('tr');
            // AENDERUNG 10.06.2026: Art-Spalte (Tooltip zeigt die Quelle bzw.
            // den Ableitungshinweis aus source_detail)
            [
                f.period,
                f.source,
                f.species || '–',
                f.origin_country,
                f.origin_region || '–',
                f.destination_country,
                f.volume_kg != null ? Math.round(f.volume_kg).toLocaleString('de-DE') : '–',
                f.value_usd != null ? Math.round(f.value_usd).toLocaleString('de-DE') : '–',
                f.price_usd_per_kg != null ? f.price_usd_per_kg.toFixed(2) : '–'
            ].forEach(function(value, idx) {
                var td = document.createElement('td');
                td.textContent = value != null ? value : '';
                if (idx === 2 && f.species && f.source_detail) {
                    td.title = f.source_detail;
                }
                tr.appendChild(td);
            });
            tbody.appendChild(tr);
        });

        tradeFlowsTotal = data.total;
        var from = data.total ? tradeFlowsOffset + 1 : 0;
        var to = Math.min(tradeFlowsOffset + TRADE_FLOWS_LIMIT, data.total);
        document.getElementById('trade-flows-pageinfo').textContent =
            from + '–' + to + ' von ' + data.total;
    } catch (e) { /* api() zeigt Toast */ }
}

function tradeFlowsPrev() {
    if (tradeFlowsOffset <= 0) return;
    tradeFlowsOffset = Math.max(0, tradeFlowsOffset - TRADE_FLOWS_LIMIT);
    loadTradeFlows(null);
}

function tradeFlowsNext() {
    if (tradeFlowsOffset + TRADE_FLOWS_LIMIT >= tradeFlowsTotal) return;
    tradeFlowsOffset += TRADE_FLOWS_LIMIT;
    loadTradeFlows(null);
}
