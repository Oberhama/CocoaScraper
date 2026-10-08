/* ═══════════════════════════════════════════════════════════════════
   CSCTS — Runs-Tab: Live-Karte fuer Trade-Jobs (Fetch + Recherche)
   Depends on: app.js (clearChildren, toast), polling.js (createPoller,
   formatElapsed), runs.js (_statusLabel, _setEl, setRunsIndicator,
   loadRunsPage), trade.js (tradeProgressText, tradeTabOnJob* — laedt
   SPAETER, daher typeof-Guards)
   ═══════════════════════════════════════════════════════════════════ */
// AENDERUNG 10.06.2026: Neue Datei — aus runs.js ausgelagert (500-Zeilen-Regel)
// AENDERUNG [30.08.2026]: W2.3 des Fixplans — dieses Modul ist der EINZIGE
// Poller fuer /api/trade/jobs/status/. Vorher pollte trade.js denselben
// Endpunkt zusaetzlich alle 2,5 s in einem eigenen Intervall; beide liefen
// gleichzeitig, sobald man nach Job-Start auf den Runs-Tab wechselte.
// trade.js konsumiert jetzt ueber tradeTabOnJobUpdate/-Done/-Gone.

var _tradeRunsLog = [];
var _tradeRunsTimerInterval = null;
var _tradeRunsStartedAt = null;

function _tradeJobTypeLabel(jobType) {
    return jobType === 'research' ? 'Exporter-Recherche' : 'Trade-Daten-Fetch';
}

var _tradeRunsPoller = createPoller({
    url: function(id) { return '/api/trade/jobs/status/' + id; },
    onUpdate: function(job) {
        _updateTradeRunsUI(job);
        if (typeof tradeTabOnJobUpdate === 'function') tradeTabOnJobUpdate(job);
    },
    onDone: function(job) {
        _updateTradeRunsUI(job);
        _stopTradeRunsTimer();
        setRunsIndicator('trade', false);
        if (typeof tradeTabOnJobDone === 'function') tradeTabOnJobDone(job);
        loadRunsPage();
    },
    on404: function() {
        _stopTradeRunsTimer();
        setRunsIndicator('trade', false);
        if (typeof tradeTabOnJobGone === 'function') tradeTabOnJobGone();
    },
    onFailure: function() {
        _stopTradeRunsTimer();
        if (typeof tradeTabOnJobGone === 'function') tradeTabOnJobGone();
    },
});

function _startTradeRunsPolling(jobId, jobType) {
    if (_tradeRunsPoller.isActive() && _tradeRunsPoller.jobId() === jobId) return;
    _stopTradeRunsPolling();
    _tradeRunsLog = [];
    // AENDERUNG [30.08.2026]: Stale-Karte — Body bei neuem Job leeren
    // (gleicher Fix wie in runs.js._startRunsPolling).
    var body = document.getElementById('runs-trade-body');
    if (body) clearChildren(body);
    var title = document.getElementById('runs-trade-title');
    if (title) title.textContent = 'Aktiver Job: ' + _tradeJobTypeLabel(jobType);
    _tradeRunsPoller.start(jobId);
}

function _stopTradeRunsPolling() {
    _tradeRunsPoller.stop();
    _stopTradeRunsTimer();
}

function _stopTradeRunsTimer() {
    if (_tradeRunsTimerInterval) {
        clearInterval(_tradeRunsTimerInterval);
        _tradeRunsTimerInterval = null;
    }
    _tradeRunsStartedAt = null;
}

/**
 * Oeffentlicher Einstieg fuer trade.js: Job verfolgen + Indikator setzen.
 * (Analog runsStartMonitoring in runs.js, nur ohne Tab-Wechsel.)
 */
function tradeJobStartMonitoring(jobId, jobType) {
    _startTradeRunsPolling(jobId, jobType);
    setRunsIndicator('trade', true);
}

function _updateTradeRunsUI(job) {
    var card = document.getElementById('runs-trade-card');
    var body = document.getElementById('runs-trade-body');
    if (!card || !body) return;

    card.style.display = '';
    var badge = document.getElementById('runs-trade-status');
    if (badge) {
        badge.textContent = _statusLabel(job.status);
        badge.className = 'badge badge-' + job.status;
    }

    if (!body.querySelector('.runs-trade-content')) {
        _buildTradeRunsBody(body, job.job_id);
    }

    if (job.started_at && !_tradeRunsTimerInterval) {
        _tradeRunsStartedAt = new Date(job.started_at);
        _updateTradeRunsTimer();
        _tradeRunsTimerInterval = setInterval(_updateTradeRunsTimer, 1000);
    }

    var msg = tradeProgressText(job.progress) || 'Warte auf Fortschritt...';
    _setEl(body, '#rt-progress', msg);

    // Log-Eintrag (nur neue Meldungen)
    if (_tradeRunsLog[_tradeRunsLog.length - 1] !== msg) {
        _tradeRunsLog.push(msg);
        var logEl = body.querySelector('#rt-log');
        if (logEl) {
            var entry = document.createElement('div');
            entry.className = 'runs-log-entry';
            entry.textContent = '[' + new Date().toLocaleTimeString('de-DE') + '] ' + msg;
            logEl.appendChild(entry);
            logEl.scrollTop = logEl.scrollHeight;
        }
    }
}

function _buildTradeRunsBody(body, jobId) {
    clearChildren(body);
    var w = document.createElement('div');
    w.className = 'runs-trade-content';

    // Header: Job-ID + Laufzeit + Cancel
    var header = document.createElement('div');
    header.className = 'run-header';
    var meta = document.createElement('span');
    meta.className = 'run-meta';
    meta.textContent = 'Job: ' + jobId;
    var timer = document.createElement('span');
    timer.className = 'run-meta';
    timer.id = 'rt-timer';
    timer.textContent = 'Laufzeit: 00:00';
    var cancelBtn = document.createElement('button');
    cancelBtn.className = 'btn btn-danger btn-sm';
    cancelBtn.textContent = '■ Abbrechen';
    cancelBtn.onclick = cancelRunsTradeJob;
    header.appendChild(meta);
    header.appendChild(timer);
    header.appendChild(cancelBtn);
    w.appendChild(header);

    // Fortschritts-Textzeile
    var prog = document.createElement('div');
    prog.className = 'run-meta';
    prog.id = 'rt-progress';
    prog.style.marginBottom = '0.5rem';
    w.appendChild(prog);

    // Log
    var log = document.createElement('div');
    log.className = 'runs-log';
    log.id = 'rt-log';
    w.appendChild(log);

    body.appendChild(w);
}

function _updateTradeRunsTimer() {
    if (!_tradeRunsStartedAt) return;
    // AENDERUNG [30.08.2026]: Formatierung liegt in polling.js (formatElapsed)
    var el = document.getElementById('rt-timer');
    if (el) el.textContent = 'Laufzeit: ' + formatElapsed(_tradeRunsStartedAt);
}

async function cancelRunsTradeJob() {
    var jobId = _tradeRunsPoller.jobId();
    if (!jobId) { toast('Kein laufender Trade-Job.', 'warning'); return; }
    try {
        var res = await fetch('/api/trade/jobs/cancel/' + jobId, { method: 'POST' });
        if (!res.ok) throw new Error('HTTP ' + res.status);
        var data = await res.json();
        toast(data.message || 'Abbruch gesendet.', 'info');
    } catch (e) {
        toast('Fehler beim Abbrechen: ' + e.message, 'error');
    }
}
