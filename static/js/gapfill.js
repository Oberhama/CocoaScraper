/* ═══════════════════════════════════════════════════════════════════
   CSCTS — Gap-Fill UI
   Depends on: app.js (clearChildren, toast, api), polling.js (createPoller)
   ═══════════════════════════════════════════════════════════════════ */
// AENDERUNG [30.08.2026]: Folgeschritt zu W2 des Fixplans — der Alt-Poller
// (eigenes setInterval + eigene 404-Behandlung) laeuft jetzt ueber das
// gemeinsame Poller-Modul. Verhaltensaenderung bewusst: statt endlosem
// Weiterversuchen bei Nicht-404-Fehlern gilt die einheitliche
// 5-Fehler-in-Folge-Regel.

async function loadGapFillPreview() {
    var minMissing = parseInt(document.getElementById('gapfill-min-missing').value) || 3;
    var previewEl = document.getElementById('gapfill-preview');
    var countEl = document.getElementById('gapfill-candidate-count');
    if (previewEl) clearChildren(previewEl);
    try {
        var data = await api('/api/gapfill/preview?min_missing=' + minMissing);
        var candidates = data.candidates || 0;

        if (countEl) {
            countEl.textContent = candidates + ' Kandidaten';
            countEl.style.display = candidates > 0 ? '' : 'none';
        }
        if (!previewEl) return;

        if (candidates === 0) {
            var ok = document.createElement('span');
            ok.className = 'badge badge-success';
            ok.textContent = 'Keine Luecken-Kandidaten (min. ' + minMissing + ' leere Pflichtfelder).';
            previewEl.appendChild(ok);
            return;
        }

        var info = document.createElement('div');
        info.style.cssText = 'margin-bottom:0.5rem;font-size:0.88rem;color:var(--dark-roast);';
        info.textContent = candidates + ' von ' + (data.total_lots || '?') + ' Lots haben mind. ' + minMissing + ' leere Pflichtfelder.';
        previewEl.appendChild(info);

        var counts = data.by_missing_field || {};
        var tags = document.createElement('div');
        tags.style.cssText = 'display:flex;flex-wrap:wrap;gap:0.4rem;';
        Object.entries(counts).sort(function(a,b){return b[1]-a[1];}).forEach(function(entry) {
            if (entry[1] === 0) return;
            var tag = document.createElement('span');
            tag.className = 'badge badge-warning';
            tag.textContent = entry[0] + ': ' + entry[1] + ' leer';
            tags.appendChild(tag);
        });
        previewEl.appendChild(tags);
    } catch(e) { /* api() zeigt Toast */ }
}

var _currentGapFillJobId = null;

async function cancelGapFill() {
    if (!_currentGapFillJobId) return;
    var cancelBtn = document.getElementById('btn-gapfill-cancel');
    if (cancelBtn) { cancelBtn.disabled = true; cancelBtn.textContent = 'Bricht ab...'; }
    try {
        await api('/api/gapfill/' + _currentGapFillJobId + '/cancel', { method: 'POST' });
        toast('Abbruch angefordert.', 'info');
    } catch(e) { /* api() zeigt Toast */ }
}

async function startGapFill() {
    var minMissing = parseInt(document.getElementById('gapfill-min-missing').value) || 3;
    var btn = document.getElementById('btn-gapfill-start');
    var cancelBtn = document.getElementById('btn-gapfill-cancel');
    if (btn) btn.disabled = true;
    if (cancelBtn) { cancelBtn.style.display = ''; cancelBtn.disabled = false; cancelBtn.textContent = 'Abbrechen'; }
    var resultEl = document.getElementById('gapfill-result');
    if (resultEl) clearChildren(resultEl);
    var runStatusEl = document.getElementById('gapfill-run-status');
    if (runStatusEl) { runStatusEl.className = 'badge badge-warning'; runStatusEl.textContent = '● Laeuft...'; }
    try {
        var data = await api('/api/gapfill/start?min_missing=' + minMissing, { method: 'POST' });
        if (data.started === false) {
            toast(data.message, 'info');
            _gapFillStartZuruecksetzen();
            return;
        }
        _currentGapFillJobId = data.job_id;
        toast(data.message || 'Gap-Fill gestartet.', 'info');
        _pollGapFillJob(data.job_id);
    } catch(e) {
        _gapFillStartZuruecksetzen();
    }
}

// AENDERUNG [19.09.2026]: BH-31 — ein gescheiterter oder abgelehnter Start
// (409/500 oder started:false) liess "Abbrechen" und "● Laeuft..." stehen,
// obwohl kein Job lief. Jetzt kehrt die Anzeige in den Ruhezustand zurueck.
function _gapFillStartZuruecksetzen() {
    var btn = document.getElementById('btn-gapfill-start');
    var cancelBtn = document.getElementById('btn-gapfill-cancel');
    var runStatusEl = document.getElementById('gapfill-run-status');
    if (btn) btn.disabled = false;
    if (cancelBtn) cancelBtn.style.display = 'none';
    if (runStatusEl) { runStatusEl.className = ''; runStatusEl.textContent = ''; }
}

var _gapfillPoller = createPoller({
    url: function(id) { return '/api/gapfill/' + id; },
    isDone: function(job) {
        return job.status !== 'running' && job.status !== 'pending';
    },
    onUpdate: _updateGapFillUI,
    onDone: function(job) {
        _updateGapFillUI(job);
        _finishGapFill(job);
    },
    on404: _gapfillJobGone,
    onFailure: _gapfillJobGone,
});

function _pollGapFillJob(jobId) {
    var progressEl = document.getElementById('gapfill-progress');
    if (progressEl) progressEl.style.display = '';
    _gapfillPoller.start(jobId);
}

function _updateGapFillUI(job) {
    var statusEl = document.getElementById('gapfill-status');
    var barEl = document.getElementById('gapfill-bar');
    // AENDERUNG [25.08.2026]: F-46 des Fix-Plans — richtige Bezugsgroesse.
    // Die Variable hiess totalUrls, enthielt aber die LOT-Anzahl. Bei
    // 60 Lots auf 10 URLs zeigte der Balken 17 % statt 100 %, waehrend
    // der Text daneben korrekt job.total_urls nutzte.
    var totalUrls = job.total_urls || job.total || 0;
    var totalLots = job.total_lots || job.total || 0;
    var processedUrls = job.processed_urls || 0;
    var isDone = job.status !== 'running' && job.status !== 'pending';
    var pct = isDone ? 100 : (totalUrls > 0 ? Math.round((processedUrls / totalUrls) * 100) : 0);
    pct = Math.min(100, Math.max(0, pct));
    if (barEl) barEl.style.width = pct + '%';
    var totalUrlsCount = job.total_urls || totalUrls;
    var displayUrls = isDone ? totalUrlsCount : processedUrls;
    var statusText = displayUrls + ' / ' + totalUrlsCount + ' URLs gecrawlt'
        + ' | ' + totalLots + ' Lots geprueft'
        + ' | ' + (job.lots_updated || 0) + ' aktualisiert'
        + ' | ' + (job.lots_unchanged || 0) + ' unveraendert';
    if (!isDone && job.current_url) statusText += ' | ' + job.current_url.substring(0, 60);
    if (statusEl) statusEl.textContent = statusText;
}

function _finishGapFill(job) {
    _currentGapFillJobId = null;
    var btn = document.getElementById('btn-gapfill-start');
    var cancelBtn = document.getElementById('btn-gapfill-cancel');
    if (btn) btn.disabled = false;
    if (cancelBtn) cancelBtn.style.display = 'none';
    var runStatusEl = document.getElementById('gapfill-run-status');
    if (runStatusEl) {
        if (job.status === 'completed') {
            runStatusEl.className = 'badge badge-success';
            runStatusEl.textContent = '✓ Abgeschlossen';
        } else if (job.status === 'cancelled') {
            runStatusEl.className = 'badge badge-secondary';
            runStatusEl.textContent = '— Abgebrochen';
        } else {
            runStatusEl.className = 'badge badge-error';
            runStatusEl.textContent = '✗ Fehler';
        }
    }
    var resultEl = document.getElementById('gapfill-result');
    if (resultEl) {
        clearChildren(resultEl);
        var badge = document.createElement('span');
        badge.className = job.status === 'completed' ? 'badge badge-success' : 'badge badge-error';
        badge.textContent = job.status === 'completed'
            ? (job.lots_updated || 0) + ' Lots aktualisiert / '
              + (job.lots_unchanged || 0) + ' unveraendert | '
              + (job.fields_filled || 0) + ' Felder befuellt.'
            : 'Fehler: ' + (job.error || job.status);
        resultEl.appendChild(badge);
    }
    loadGapFillPreview();
    if (job.status === 'completed') {
        toast('Gap-Fill abgeschlossen: ' + (job.lots_updated || 0) + ' Lots aktualisiert.', 'success');
    }
}

// 404 (Server-Neustart/Reset) und aufgegebenes Polling enden gleich:
// Bedienung freigeben und den Nutzer informieren.
function _gapfillJobGone() {
    _currentGapFillJobId = null;
    var btn = document.getElementById('btn-gapfill-start');
    var cancelBtn = document.getElementById('btn-gapfill-cancel');
    if (btn) btn.disabled = false;
    if (cancelBtn) cancelBtn.style.display = 'none';
    var progressEl = document.getElementById('gapfill-progress');
    if (progressEl) progressEl.style.display = 'none';
    var runStatusEl = document.getElementById('gapfill-run-status');
    if (runStatusEl) { runStatusEl.className = ''; runStatusEl.textContent = ''; }
    toast('Gap-Fill-Status nicht mehr abrufbar (Server neu gestartet?). Bitte neu starten.', 'warning');
}
