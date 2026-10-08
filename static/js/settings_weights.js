/* ══════════════════════════════════════════════════════════════════
   CSCTS — Einstellungen: Matching-Gewichte (Fingerprint-Config)
   Nach settings.js laden.
   Depends on: app.js (toast, api)
   ══════════════════════════════════════════════════════════════════ */

// AENDERUNG [26.08.2026]: Aus settings.js ausgelagert (500-Zeilen-Regel).
// Die Datei lief mit der RoutingPanel-Auswahl auf 529 Zeilen. Die
// Matching-Gewichte sind der am klarsten abgegrenzte Teil: sie betreffen die
// Fingerprint-Engine, nicht die Modellauswahl, und teilen mit ihr keinen
// Zustand.

// ── Matching-Gewichte (Fingerprint-Config) ──────────────────────────
// AENDERUNG 10.03.2026: Gewichte + Threshold konfigurierbar

var _weightSignals = ['name', 'region', 'ico', 'exporter', 'project', 'lot_number', 'cert'];

async function loadMatchWeights() {
    try {
        var data = await api('/api/settings/match-weights');
        var weights = data.weights || {};
        _weightSignals.forEach(function(s) {
            var el = document.getElementById('w-' + s);
            if (el && weights[s] !== undefined) el.value = weights[s];
        });
        var thEl = document.getElementById('w-threshold');
        if (thEl && data.threshold !== undefined) thEl.value = data.threshold;
        updateWeightSum();
    } catch (e) {
        /* Defaults bleiben stehen */
    }
}

function updateWeightSum() {
    var sum = 0;
    _weightSignals.forEach(function(s) {
        var el = document.getElementById('w-' + s);
        if (el) sum += parseFloat(el.value) || 0;
    });
    var info = document.getElementById('weight-sum-info');
    if (info) {
        var ok = Math.abs(sum - 1.0) < 0.01;
        info.textContent = 'Summe: ' + sum.toFixed(2) + (ok ? ' \u2714' : ' (sollte 1.0 sein!)');
        info.style.color = ok ? 'var(--sage)' : 'var(--berry)';
    }
}

async function saveMatchWeights() {
    var weights = {};
    _weightSignals.forEach(function(s) {
        var el = document.getElementById('w-' + s);
        if (el) weights[s] = parseFloat(el.value) || 0;
    });
    var threshold = parseFloat(document.getElementById('w-threshold').value) || 55;

    var sum = 0;
    _weightSignals.forEach(function(s) { sum += weights[s]; });
    if (Math.abs(sum - 1.0) >= 0.01) {
        toast('Gewichte-Summe muss 1.0 ergeben (aktuell: ' + sum.toFixed(2) + ').', 'error');
        return;
    }

    showLoading();
    try {
        await api('/api/settings/match-weights', {
            method: 'PUT',
            body: JSON.stringify({ weights: weights, threshold: threshold })
        });
        toast('Matching-Gewichte gespeichert.', 'success');
    } catch (e) { /* api() zeigt Toast */
    } finally {
        hideLoading();
    }
}

function resetMatchWeights() {
    var defaults = { name: 0.25, region: 0.15, ico: 0.25, exporter: 0.15, project: 0.10, lot_number: 0.05, cert: 0.05 };
    _weightSignals.forEach(function(s) {
        var el = document.getElementById('w-' + s);
        if (el) el.value = defaults[s];
    });
    document.getElementById('w-threshold').value = 55;
    updateWeightSum();
    toast('Auf Standardwerte zurueckgesetzt (noch nicht gespeichert).', 'info');
}
