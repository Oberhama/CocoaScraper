/* ═══════════════════════════════════════════════════════════════════
   CSCTS — Trade-Daten (Exporter/Trader-Enrichment)
   Depends on: app.js (clearChildren, toast, api),
   runs_trade.js (tradeJobStartMonitoring)
   ═══════════════════════════════════════════════════════════════════ */
// AENDERUNG 10.06.2026: Neue Datei — Trade-Data-Enrichment Phase 4
// AENDERUNG [30.08.2026]: W2.3 des Fixplans — trade.js pollt NICHT mehr
// selbst. Der einzige Poller fuer /api/trade/jobs/status/ liegt in
// runs_trade.js; dieser Tab konsumiert ueber tradeTabOnJobUpdate/-Done/-Gone
// (kein doppeltes 2,5-s-Intervall mehr auf demselben Endpunkt, keine
// Fehler-Toasts waehrend des Pollings).

var tradeCurrentJobId = null;
var tradeDrilldownGroup = null;
var tradeFlowsOffset = 0;
var tradeFlowsTotal = 0;
var TRADE_FLOWS_LIMIT = 100;

// ── Summary ─────────────────────────────────────────────────────────

// AENDERUNG 10.06.2026: Spaltenschluessel fuer die sortierbare Summary-Tabelle
// (Reihenfolge = <th>-Reihenfolge; null = nicht sortierbare Aktions-Spalte)
var TRADE_SUMMARY_KEYS = [
    'exporter_group', 'subsidiaries', 'flow_count', 'origin_count',
    // AENDERUNG [19.09.2026]: BH-40 — die Spalte zeigt Volumen JE QUELLE
    // (F-29); sortiert wurde aber nach der quellenuebergreifenden Summe, die
    // nirgends angezeigt wird. Jetzt nach dem groessten Einzelwert.
    'destination_count', '_groesstes_quellvolumen', 'latest_period',
    'profile_at', 'report_count', null
];

// AENDERUNG [25.08.2026]: F-29 des Fix-Plans — Volumen je Quelle statt Summe.
// Root Cause: Die Coverage-Tabelle summierte volume_kg ueber ALLE Quellen und
// ueber Jahres- wie Monatswerte hinweg. Fuer eine Gruppe mit Trase-Daten UND
// LLM-Recherche wurde die Gesamtschaetzung der Recherche (destination 'ALL')
// zu den nach Zielland aufgeschluesselten Trase-Mengen addiert — die
// angezeigte Tonnage konnte das Doppelte des realen Werts betragen. Im
// Bestand sichtbar: ECOM hat einen einzigen LLM-Record ueber 3 Mio. t neben
// 2952 Trase-Zeilen.
function _formatTonnen(kg) {
    if (!kg) return null;
    return Math.round(kg / 1000).toLocaleString('de-DE') + ' t';
}

function _volumenJeQuelleText(volumeBySource, fallbackKg) {
    var quellen = Object.keys(volumeBySource || {}).sort();
    if (!quellen.length) return _formatTonnen(fallbackKg) || '–';
    return quellen.map(function(q) {
        return q + ' ' + (_formatTonnen(volumeBySource[q]) || '0 t');
    }).join(' · ');
}

// AENDERUNG [19.09.2026]: BH-31 — nach einem Neuladen der Seite mit einem
// noch laufenden Job verbinden. Vorher blieben die Knoepfe aktiv (entgegen
// dem Kommentar in den Konsumenten-Hooks), und das Ende wurde nie gemeldet.
async function _verbindeLaufendenTradeJob() {
    if (tradeCurrentJobId) return;
    try {
        var antwort = await api('/api/trade/jobs');
        var laufend = ((antwort && antwort.jobs) || []).find(function(j) {
            return j.status === 'running';
        });
        if (laufend) trackTradeJob(laufend.job_id, laufend.job_type);
    } catch (e) { /* api() zeigt Toast */ }
}

async function loadTradeSummary() {
    _verbindeLaufendenTradeJob();
    try {
        var data = await api('/api/trade/summary');
        var groups = data.groups || [];
        groups.forEach(function(g) {
            var werte = Object.values(g.volume_by_source || {});
            g._groesstes_quellvolumen = werte.length ? Math.max.apply(null, werte) : null;
        });
        renderTradeSummaryBody(groups);
        // AENDERUNG 10.06.2026: Sortierung je Spalte (3-Zustand: auf/ab/Reset)
        var table = document.getElementById('trade-summary-tbl');
        if (table) {
            attachSortHandlers(table, groups, TRADE_SUMMARY_KEYS,
                               renderTradeSummaryBody, { tristate: true });
        }
    } catch (e) { /* api() zeigt Toast */ }
}

function renderTradeSummaryBody(groups) {
    var tbody = document.getElementById('trade-summary-table');
    clearChildren(tbody);

    if (!groups.length) {
        var tr = document.createElement('tr');
        var td = document.createElement('td');
        td.colSpan = 10;
        td.style.textAlign = 'center';
        td.style.color = 'var(--light-roast)';
        td.textContent = 'Keine Exporter-Gruppen vorhanden.';
        tr.appendChild(td);
        tbody.appendChild(tr);
        return;
    }

    groups.forEach(function(g) {
        var tr = document.createElement('tr');

        var tdName = document.createElement('td');
        tdName.style.fontWeight = '500';
        tdName.textContent = g.exporter_group || '';
        tr.appendChild(tdName);

        ['subsidiaries', 'flow_count', 'origin_count', 'destination_count'].forEach(function(key) {
            var td = document.createElement('td');
            td.textContent = g[key] != null ? g[key] : 0;
            tr.appendChild(td);
        });

        var tdVol = document.createElement('td');
        // AENDERUNG [25.08.2026]: F-29 — je Quelle statt quellenuebergreifender Summe
        tdVol.textContent = _volumenJeQuelleText(g.volume_by_source, g.total_volume_kg);
        tdVol.style.whiteSpace = 'nowrap';
        tdVol.title = 'Volumen je Quelle — Quellen sind fachlich nicht summierbar '
                    + '(Trase: je Zielland, LLM: Gesamtschaetzung, UCDA: Monatswerte)';
        tr.appendChild(tdVol);

        var tdPeriod = document.createElement('td');
        tdPeriod.textContent = g.latest_period || '–';
        tr.appendChild(tdPeriod);

        var tdProfile = document.createElement('td');
        if (g.profile_at) {
            var badge = document.createElement('span');
            badge.className = 'badge badge-success';
            badge.textContent = String(g.profile_at).slice(0, 10);
            tdProfile.appendChild(badge);
        } else {
            tdProfile.textContent = '–';
        }
        tr.appendChild(tdProfile);

        var tdReports = document.createElement('td');
        tdReports.textContent = g.report_count != null ? g.report_count : 0;
        tr.appendChild(tdReports);

        var tdActions = document.createElement('td');
        var detailBtn = document.createElement('button');
        detailBtn.className = 'btn btn-secondary btn-sm';
        detailBtn.textContent = 'Details';
        detailBtn.onclick = (function(group) {
            return function() { openTradeDrilldown(group); };
        })(g.exporter_group);
        tdActions.appendChild(detailBtn);

        var researchBtn = document.createElement('button');
        // AENDERUNG [19.09.2026]: BH-31 — Klasse, damit laufende Jobs die
        // Zeilen-Knoepfe sperren koennen (siehe _setTradeButtonsRunning).
        researchBtn.className = 'btn btn-secondary btn-sm trade-row-research';
        researchBtn.disabled = _tradeJobLaeuft;
        researchBtn.style.marginLeft = '0.3rem';
        researchBtn.title = 'LLM-Recherche nur fuer diese Gruppe';
        researchBtn.textContent = '🤖';
        researchBtn.onclick = (function(group) {
            return function() { startTradeResearch(group); };
        })(g.exporter_group);
        tdActions.appendChild(researchBtn);
        tr.appendChild(tdActions);

        tbody.appendChild(tr);
    });
}

// ── Jobs (Fetch + Recherche) ────────────────────────────────────────

function tradeSelectedSources() {
    var sources = [];
    // AENDERUNG 10.06.2026: ucda als 5. Quelle ergaenzt
    ['comtrade', 'ico', 'trase', 'cecafe', 'ucda'].forEach(function(s) {
        if (document.getElementById('trade-src-' + s).checked) sources.push(s);
    });
    return sources;
}

async function startTradeFetch() {
    var sources = tradeSelectedSources();
    if (!sources.length) {
        toast('Mindestens eine Quelle auswaehlen.', 'error');
        return;
    }
    var yearsBack = parseInt(document.getElementById('trade-years-back').value, 10) || 5;
    try {
        var res = await api('/api/trade/jobs/fetch', {
            method: 'POST',
            body: JSON.stringify({ sources: sources, years_back: yearsBack })
        });
        toast('Trade-Daten-Fetch gestartet (Job ' + res.job_id + ').', 'success');
        trackTradeJob(res.job_id, 'fetch');
    } catch (e) { /* api() zeigt Toast */ }
}

async function startTradeResearch(group) {
    var label = group ? ('"' + group + '"') : 'alle Gruppen';
    if (!confirm('LLM-Recherche fuer ' + label + ' starten? (nutzt Such- und LLM-APIs)')) return;
    try {
        var res = await api('/api/trade/jobs/research', {
            method: 'POST',
            body: JSON.stringify({ exporter_group: group || null })
        });
        toast('Exporter-Recherche gestartet (Job ' + res.job_id + ').', 'success');
        trackTradeJob(res.job_id, 'research');
    } catch (e) { /* api() zeigt Toast */ }
}

function trackTradeJob(jobId, jobType) {
    tradeCurrentJobId = jobId;
    _setTradeButtonsRunning(true);
    // AENDERUNG [30.08.2026]: W2.3 — das Polling uebernimmt runs_trade.js;
    // dieser Tab wird ueber tradeTabOnJobUpdate/-Done zurueckgerufen.
    tradeJobStartMonitoring(jobId, jobType);
}

function stopTradeJobTracking() {
    tradeCurrentJobId = null;
    _setTradeButtonsRunning(false);
}

// AENDERUNG [19.09.2026]: BH-31 — Zustand fuer neu gerenderte Tabellenzeilen.
var _tradeJobLaeuft = false;

function _setTradeButtonsRunning(laeuft) {
    _tradeJobLaeuft = laeuft;
    // AENDERUNG [19.09.2026]: BH-31 — auch die Recherche-Knoepfe je Zeile.
    // Vorher liess sich waehrend eines Fetch-Jobs eine Recherche starten;
    // der einzige Poller wechselte auf den neuen Job, und das Ende des
    // Fetch-Jobs wurde nie gemeldet.
    document.querySelectorAll('.trade-row-research').forEach(function(b) {
        b.disabled = laeuft;
    });
    var cancelBtn = document.getElementById('trade-cancel-btn');
    if (cancelBtn) cancelBtn.style.display = laeuft ? '' : 'none';
    var fetchBtn = document.getElementById('trade-fetch-btn');
    if (fetchBtn) fetchBtn.disabled = laeuft;
    var researchBtn = document.getElementById('trade-research-btn');
    if (researchBtn) researchBtn.disabled = laeuft;
}

/**
 * Baut eine kompakte Fortschritts-Textzeile aus einem Trade-Progress-Dict.
 * Gemeinsam genutzt von trade.js (Tab-Anzeige) und runs.js (Runs-Tab).
 */
function tradeProgressText(p) {
    p = p || {};
    var parts = [];
    if (p.source) parts.push('Quelle: ' + p.source);
    if (p.step) parts.push(p.step);
    if (p.records_fetched != null) parts.push(p.records_fetched + ' Records');
    if (p.records_upserted != null) parts.push(p.records_upserted + ' gespeichert');
    if (p.unmatched != null && p.unmatched > 0) parts.push(p.unmatched + ' nicht zugeordnet');
    if (p.current_group) parts.push('Gruppe: ' + p.current_group);
    if (p.groups_done != null && p.groups_total != null) {
        parts.push(p.groups_done + '/' + p.groups_total + ' Gruppen');
    }
    if (p.profiles != null) parts.push(p.profiles + ' Profile');
    if (p.reports != null) parts.push(p.reports + ' Reports');
    return parts.join(' · ');
}

/**
 * Kennzahlen-Zeile fuer abgeschlossene Trade-Jobs (aus Job-Summary).
 * Gemeinsam genutzt von runs.js (Verlaufs-Karten).
 */
function tradeSummaryText(job) {
    var s = job.summary || {};
    var parts = [];
    if (s.records_by_source) {
        var srcParts = [];
        Object.keys(s.records_by_source).forEach(function(src) {
            srcParts.push(src + ': ' + s.records_by_source[src]);
        });
        if (srcParts.length) parts.push(srcParts.join(', '));
    }
    if (s.unmatched_exporters && s.unmatched_exporters.length) {
        parts.push(s.unmatched_exporters.length + ' nicht zugeordnet');
    }
    if (s.groups_total != null) {
        parts.push((s.groups_done || 0) + '/' + s.groups_total + ' Gruppen');
        if (s.profiles != null) parts.push(s.profiles + ' Profile');
        if (s.reports != null) parts.push(s.reports + ' Reports');
        if (s.llm_flows) parts.push(s.llm_flows + ' LLM-Flows');
    }
    if (s.errors && s.errors.length) parts.push(s.errors.length + ' Fehler');
    return parts.join(' | ') || tradeProgressText(job.progress);
}

// ── Konsumenten-Hooks (aufgerufen vom Poller in runs_trade.js) ──────
// AENDERUNG [30.08.2026]: W2.3 — die Logik des frueheren pollTradeJob lebt
// hier weiter, nur ohne eigenes Intervall. Nebeneffekt-Fix: lief beim
// Seiten-Reload bereits ein Job, blieben die Buttons frueher aktiv — jetzt
// setzt jedes Update den Button-Zustand aus dem echten Job-Status.

function tradeTabOnJobUpdate(job) {
    tradeCurrentJobId = job.job_id;
    var statusEl = document.getElementById('trade-job-status');
    if (statusEl) statusEl.textContent = 'Job ' + job.job_id + ': ' + job.status;
    var progEl = document.getElementById('trade-job-progress');
    if (progEl) progEl.textContent = tradeProgressText(job.progress);
    _setTradeButtonsRunning(job.status === 'running');
}

function tradeTabOnJobDone(job) {
    stopTradeJobTracking();
    var summary = job.summary || {};
    var errCount = (summary.errors || []).length;
    if (job.status === 'completed') {
        toast('Job abgeschlossen' + (errCount ? ' (' + errCount + ' Quell-Fehler)' : '') + '.',
              errCount ? 'info' : 'success');
    } else if (job.status === 'error') {
        toast('Job fehlgeschlagen: ' + (job.error || 'unbekannt'), 'error');
    } else {
        toast('Job ' + job.status + '.', 'info');
    }
    loadTradeSummary();
}

function tradeTabOnJobGone() {
    stopTradeJobTracking();
    toast('Job-Verfolgung beendet — Status nicht mehr abrufbar.', 'warning');
}

async function cancelTradeJob() {
    if (!tradeCurrentJobId) return;
    try {
        await api('/api/trade/jobs/cancel/' + tradeCurrentJobId, { method: 'POST' });
        toast('Abbruch angefordert.', 'info');
    } catch (e) { /* api() zeigt Toast */ }
}
