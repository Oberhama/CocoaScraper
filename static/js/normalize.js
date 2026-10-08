/**
 * Author: rahn
 * Datum: 25.08.2026
 * Version: 1.0
 * Beschreibung: Normalisierung, ICO-Erkennung, Export und LLM-Plausibilisierung.
 *               Aus pipeline.js ausgelagert (500-Zeilen-Regel).
 *
 * AENDERUNG [25.08.2026]: Neue Datei — F-56 des Fix-Plans.
 * pipeline.js lag bei 632 Zeilen. Der Schnitt folgt der Oberflaeche: oben die
 * eigentliche Crawl-Pipeline (Schritte 0-2), hier die Nachbearbeitung, die im
 * Tab darunter sitzt. Muss NACH pipeline.js geladen werden — beide nutzen die
 * Utilities aus app.js.
 */


// ── Normalization (F-12/F-13) ────────────────────────────────────────

async function normalizeUnits() {
    showLoading();
    try {
        var result = await api('/api/normalize/units', { method: 'POST' });
        var el = document.getElementById('normalize-units-result');
        clearChildren(el);
        var badge = document.createElement('span');
        badge.className = 'badge badge-success';
        badge.textContent = result.message;
        el.appendChild(badge);
        toast(result.message, 'success');
    } finally { hideLoading(); }
}

async function normalizeCountries() {
    showLoading();
    try {
        var result = await api('/api/normalize/countries', { method: 'POST' });
        var el = document.getElementById('normalize-countries-result');
        clearChildren(el);
        var badge = document.createElement('span');
        badge.className = 'badge badge-success';
        badge.textContent = result.message;
        el.appendChild(badge);
        toast(result.message, 'success');
    } finally { hideLoading(); }
}


// ── Species Normalization (F-14) ─────────────────────────────────────

async function normalizeSpecies() {
    showLoading();
    try {
        var result = await api('/api/normalize/species', { method: 'POST' });
        var el = document.getElementById('normalize-species-result');
        clearChildren(el);
        var badge = document.createElement('span');
        badge.className = 'badge badge-success';
        badge.textContent = result.message;
        el.appendChild(badge);
        toast(result.message, 'success');
    } finally { hideLoading(); }
}


// ── ICO Detection (F-18) ─────────────────────────────────────────────

async function detectIco() {
    var text = document.getElementById('ico-text').value.trim();
    if (!text) { toast('Bitte Text eingeben.', 'warning'); return; }

    try {
        var result = await api('/api/detect/ico', { method: 'POST', body: JSON.stringify({ text: text }) });
        var el = document.getElementById('ico-result');
        clearChildren(el);

        if (result.count === 0) {
            var badge = document.createElement('span');
            badge.className = 'badge badge-warning';
            badge.textContent = 'Keine ICO-Nummern gefunden.';
            el.appendChild(badge);
        } else {
            var p = document.createElement('p');
            p.style.marginBottom = '0.5rem';
            p.style.fontWeight = '500';
            p.textContent = result.count + ' ICO-Nummer(n) erkannt:';
            el.appendChild(p);

            result.ico_numbers.forEach(function(n) {
                var span = document.createElement('span');
                span.className = 'ico-number';
                span.style.marginRight = '0.5rem';
                span.textContent = n;
                el.appendChild(span);
            });
        }
    } catch (e) { /* handled */ }
}

async function scanIcoAll() {
    showLoading();
    try {
        var result = await api('/api/detect/ico/scan', { method: 'POST' });
        var el = document.getElementById('ico-result');
        clearChildren(el);
        var badge = document.createElement('span');
        badge.className = 'badge badge-success';
        badge.textContent = result.message;
        el.appendChild(badge);
        toast(result.message, 'success');
    } finally { hideLoading(); }
}


// ── Export (F-14/F-15) ───────────────────────────────────────────────

function exportCsv() {
    // AENDERUNG 06.05.2026: Direkt als ZIP-Download oeffnen (wie Einzeltabellen-Export).
    window.open('/api/export/csv', '_blank');
}

function downloadCsv(table) {
    window.open('/api/export/csv/download/' + encodeURIComponent(table), '_blank');
}

function downloadSqlite() {
    window.open('/api/export/sqlite', '_blank');
}

// AENDERUNG 10.06.2026: CSV-Export der Trade-Coverage-Uebersicht
function downloadTradeSummary() {
    window.open('/api/export/trade/summary', '_blank');
}


// ── LLM-Plausibilisierung ─────────────────────────────────────────────

// AENDERUNG [30.08.2026]: Folgeschritt zu W2 des Fixplans — der Alt-Poller
// laeuft ueber das gemeinsame Poller-Modul (polling.js, nach pipeline.js
// geladen). Verhaltensaenderung bewusst: statt bei JEDEM Fehler sofort
// aufzugeben gilt die einheitliche 5-Fehler-in-Folge-Regel; das
// 60-Minuten-Limit bleibt als deadlineMs erhalten.
var _correctionPoller = createPoller({
    url: function(id) { return '/api/validate/correct/' + id; },
    deadlineMs: 60 * 60 * 1000,
    // AENDERUNG [19.09.2026]: BH-31 — nur Endzustaende beenden das Polling.
    // Der Standard (status !== 'running') galt auch fuer den Anfangsstatus
    // 'pending'; ein frueher Abruf beendete so die Verfolgung sofort.
    isDone: function(job) {
        return job.status === 'completed' || job.status === 'error'
            || job.status === 'cancelled';
    },
    onUpdate: _updateCorrectionUI,
    onDone: function(job) {
        _updateCorrectionUI(job);
        _finishCorrection(job);
    },
    on404: function() {
        _stopCorrectionWithError('LLM-Korrektur: Job nicht mehr im Server-Speicher.');
    },
    onFailure: function(reason) {
        _stopCorrectionWithError(reason === 'deadline'
            ? 'LLM-Korrektur: Statusabfrage nach 60 Minuten abgebrochen.'
            : 'LLM-Korrektur: Statusabfrage nach 5 Fehlversuchen in Folge aufgegeben.');
    },
});

async function loadValidationSummary() {
    try {
        var data = await api('/api/validate/flags/summary');
        var countEl = document.getElementById('validation-flag-count');
        var summaryEl = document.getElementById('validation-flags-summary');
        var total = data.total_flagged_lots || 0;

        if (countEl) {
            countEl.textContent = total + ' geflaggt';
            countEl.style.display = total > 0 ? '' : 'none';
        }
        if (!summaryEl) return;
        clearChildren(summaryEl);
        if (total === 0) {
            var ok = document.createElement('span');
            ok.className = 'badge badge-success';
            ok.textContent = 'Keine offenen Flags — alle Werte plausibel.';
            summaryEl.appendChild(ok);
            return;
        }
        var counts = data.flag_counts || {};
        var list = document.createElement('div');
        list.style.cssText = 'display:flex;flex-wrap:wrap;gap:0.4rem;';
        Object.entries(counts).sort(function(a,b){return b[1]-a[1];}).forEach(function(entry) {
            var tag = document.createElement('span');
            tag.className = 'badge badge-warning';
            tag.textContent = entry[0] + ': ' + entry[1];
            list.appendChild(tag);
        });
        summaryEl.appendChild(list);
    } catch(e) { /* api() zeigt Toast */ }
}

async function startLlmCorrection() {
    var btn = document.getElementById('btn-llm-correct');
    if (btn) btn.disabled = true;
    try {
        var data = await api('/api/validate/correct', { method: 'POST' });
        if (!data.started && data.started !== undefined) {
            toast(data.message, 'info');
            if (btn) btn.disabled = false;
            return;
        }
        toast('LLM-Korrektur gestartet (' + (data.flagged_lots || 0) + ' Lots).', 'info');
        _pollCorrectionJob(data.job_id);
    } catch(e) {
        if (btn) btn.disabled = false;
    }
}

async function startAutoFix() {
    var btn = document.getElementById('btn-auto-fix');
    if (btn) btn.disabled = true;
    var resultEl = document.getElementById('auto-fix-result');
    if (resultEl) clearChildren(resultEl);
    try {
        var data = await api('/api/validate/autofix', { method: 'POST' });
        if (resultEl) {
            var badge = document.createElement('span');
            badge.className = 'badge badge-success';
            badge.textContent = data.message || (data.fixed_lots + ' Lots korrigiert.');
            resultEl.appendChild(badge);
        }
        toast(data.message, 'success');
        loadValidationSummary();
    } catch(e) { /* api() zeigt Toast */ }
    finally {
        if (btn) btn.disabled = false;
    }
}

function _pollCorrectionJob(jobId) {
    var progressEl = document.getElementById('llm-correction-progress');
    if (progressEl) progressEl.style.display = '';
    _correctionPoller.start(jobId);
}

function _updateCorrectionUI(job) {
    var statusEl = document.getElementById('llm-correction-status');
    var barEl = document.getElementById('llm-correction-bar');
    var pct = job.total > 0 ? Math.round((job.processed / job.total) * 100) : 0;
    if (barEl) barEl.style.width = pct + '%';
    if (statusEl) statusEl.textContent = (job.processed || 0) + ' / ' + (job.total || '?')
        + ' geprueft | ' + (job.corrected || 0) + ' korrigiert';
}

function _finishCorrection(job) {
    var btn = document.getElementById('btn-llm-correct');
    if (btn) btn.disabled = false;
    var resultEl = document.getElementById('llm-correction-result');
    if (resultEl) {
        clearChildren(resultEl);
        var badge = document.createElement('span');
        badge.className = job.status === 'completed' ? 'badge badge-success' : 'badge badge-error';
        badge.textContent = job.status === 'completed'
            ? (job.corrected || 0) + ' Lots korrigiert.'
            : 'Fehler: ' + (job.error || job.status);
        resultEl.appendChild(badge);
    }
    loadValidationSummary();
    if (job.status === 'completed') {
        toast('LLM-Korrektur abgeschlossen: ' + (job.corrected || 0) + ' Lots korrigiert.', 'success');
    } else {
        toast('LLM-Korrektur beendet: ' + (job.error || job.status), 'error');
    }
}

// AENDERUNG 05.05.2026: Polling bei Fehlern/Timeout sauber beenden.
function _stopCorrectionWithError(message) {
    var btn = document.getElementById('btn-llm-correct');
    if (btn) btn.disabled = false;
    var statusEl = document.getElementById('llm-correction-status');
    if (statusEl) statusEl.textContent = message;
    var resultEl = document.getElementById('llm-correction-result');
    if (resultEl) {
        clearChildren(resultEl);
        var badge = document.createElement('span');
        badge.className = 'badge badge-error';
        badge.textContent = message;
        resultEl.appendChild(badge);
    }
    loadValidationSummary();
    toast(message, 'error');
}
