/* ═══════════════════════════════════════════════════════════════════
   CSCTS — Runs-Tab: Crawl-Verlauf und Live-Monitoring
   AENDERUNG 08.03.2026: Neuer Runs-Tab fuer Live-Crawl-Monitoring
   Abhaengig von: app.js (clearChildren, toast, api, navigateTo),
   polling.js (createPoller, formatElapsed)
   ═══════════════════════════════════════════════════════════════════ */

// ── Modul-State ──────────────────────────────────────────────────────

var _runsLogMessages = [];
var _runsTimerInterval = null;
var _runsJobStartedAt = null;

// ── Sidebar-Indikator (pulsierender Punkt) ───────────────────────────

// AENDERUNG [30.08.2026]: W2.2 — Indikator als gemeinsamer Zustand.
// Root Cause: Crawl- und Trade-Pfad ueberschrieben denselben Punkt
// unabhaengig voneinander — endete der Crawl, waehrend ein Trade-Job lief,
// erlosch der Indikator faelschlich. Jetzt erlischt er erst, wenn ALLE
// Quellen fertig sind.
var _indicatorSources = { crawl: false, trade: false };

function setRunsIndicator(source, active) {
    _indicatorSources[source] = !!active;
    var any = _indicatorSources.crawl || _indicatorSources.trade;
    var navItem = document.querySelector('.nav-item[data-page="runs"]');
    if (navItem) navItem.classList.toggle('runs-active', any);
}

// ── Page laden (von app.js loadPageData aufgerufen) ──────────────────

async function loadRunsPage() {
    try {
        var data = await api('/api/crawl/jobs');
        var jobs = data.jobs || [];

        // AENDERUNG 10.06.2026: Trade-Jobs (Fetch/Recherche) mit anzeigen
        var tradeJobs = [];
        try {
            var tradeData = await api('/api/trade/jobs');
            tradeJobs = tradeData.jobs || [];
        } catch (e2) { /* Trade-Endpoint-Fehler blockiert Crawl-Anzeige nicht */ }

        _renderRunsHistory(jobs, tradeJobs);

        // Aktiven Crawl-Job live anzeigen (falls vorhanden)
        var runningJob = jobs.find(function(j) { return j.status === 'running'; });
        if (runningJob) {
            _startRunsPolling(runningJob.job_id);
        } else {
            _stopRunsPolling();
            var card = document.getElementById('runs-active-card');
            if (card) card.style.display = 'none';
        }

        // Aktiven Trade-Job live anzeigen (falls vorhanden)
        var runningTrade = tradeJobs.find(function(j) { return j.status === 'running'; });
        if (runningTrade) {
            _startTradeRunsPolling(runningTrade.job_id, runningTrade.job_type);
        } else {
            _stopTradeRunsPolling();
            var tcard = document.getElementById('runs-trade-card');
            if (tcard) tcard.style.display = 'none';
        }

        setRunsIndicator('crawl', !!runningJob);
        setRunsIndicator('trade', !!runningTrade);
    } catch (e) {
        // Fehler bereits durch api() als Toast angezeigt
    }
}

// ── Live-Polling fuer aktiven Job ────────────────────────────────────

// AENDERUNG [30.08.2026]: W2.2 — auf das gemeinsame Poller-Modul umgestellt
// (polling.js). Die frueheren _pollActiveJob/_pollErrCount-Kopien entfallen;
// AbortController, Fehlerzaehler und 404-Behandlung liegen im Poller.
var _crawlPoller = createPoller({
    url: function(id) { return '/api/crawl/llm/status/' + id; },
    onUpdate: _updateActiveJobUI,
    onDone: function(job) {
        _updateActiveJobUI(job);
        _stopRunsTimer();
        setRunsIndicator('crawl', false);
        loadRunsPage();
    },
    on404: function() {
        _stopRunsTimer();
        setRunsIndicator('crawl', false);
        toast('Job nicht mehr im Server-Speicher — Seite neu laden', 'warning');
    },
    onFailure: function() {
        _stopRunsTimer();
        toast('Verbindung zum Server verloren — bitte Seite neu laden', 'error');
    },
});

function _startRunsPolling(jobId) {
    if (_crawlPoller.isActive() && _crawlPoller.jobId() === jobId) return;
    _stopRunsPolling();
    _runsLogMessages = [];
    // AENDERUNG [30.08.2026]: Stale-Karte — bei einem NEUEN Job den Body
    // leeren, bevor der erste Poll laeuft. Vorher blieb der Aufbau des
    // Vorgaengers stehen (alte Job-ID im Header, altes Log), weil der
    // Guard in _updateActiveJobUI nur auf "Body schon gebaut" prueft.
    var body = document.getElementById('runs-active-body');
    if (body) clearChildren(body);
    _crawlPoller.start(jobId);
}

function _stopRunsPolling() {
    _crawlPoller.stop();
    _stopRunsTimer();
}

// ── Aktiven Job UI aufbauen und aktualisieren ────────────────────────

function _updateActiveJobUI(job) {
    var card = document.getElementById('runs-active-card');
    var body = document.getElementById('runs-active-body');
    if (!card || !body) return;

    card.style.display = '';
    setRunsIndicator('crawl', job.status === 'running');

    // Status-Badge aktualisieren
    var badge = document.getElementById('runs-active-status');
    if (badge) {
        badge.textContent = _statusLabel(job.status);
        badge.className = 'badge badge-' + job.status;
    }

    // Body beim ersten Mal dynamisch aufbauen
    if (!body.querySelector('.runs-active-content')) {
        _buildActiveJobBody(body, job.job_id || _crawlPoller.jobId());
    }

    // Laufzeit-Timer starten (einmalig, basierend auf started_at)
    if (job.started_at && !_runsTimerInterval) {
        _runsJobStartedAt = new Date(job.started_at);
        _updateRunsTimer();
        _runsTimerInterval = setInterval(_updateRunsTimer, 1000);
    }

    // Fortschrittswerte aktualisieren
    var total = job.domains_total || 0;
    var crawled = job.domains_crawled || 0;
    var pct = total > 0 ? Math.round((crawled / total) * 100) : 0;

    _setEl(body, '#rd-domains', crawled + ' / ' + (total || '?'));
    _setEl(body, '#rd-lots', job.total_lots || 0);
    _setEl(body, '#rd-fail', job.domains_failed || 0);

    var bar = body.querySelector('#rd-bar');
    if (bar) {
        bar.style.width = pct + '%';
        bar.className = 'progress-bar' + (job.status !== 'running' ? ' ' + job.status : '');
    }

    var currentEl = body.querySelector('#rd-current');
    if (currentEl) {
        currentEl.textContent = job.current_domain ? 'Aktuell: ' + job.current_domain : '';
    }

    // Log-Eintrag (nur neue Meldungen)
    var msg = crawled + '/' + (total || '?') + ' Domains | '
        + (job.total_lots || 0) + ' Profile'
        + (job.current_domain ? ' \u2014 ' + job.current_domain : '');

    if (_runsLogMessages[_runsLogMessages.length - 1] !== msg) {
        _runsLogMessages.push(msg);
        var logEl = body.querySelector('#rd-log');
        if (logEl) {
            var entry = document.createElement('div');
            entry.className = 'runs-log-entry';
            entry.textContent = '[' + new Date().toLocaleTimeString('de-DE') + '] ' + msg;
            logEl.appendChild(entry);
            logEl.scrollTop = logEl.scrollHeight;
        }
    }
}

function _buildActiveJobBody(body, jobId) {
    clearChildren(body);
    var w = document.createElement('div');
    w.className = 'runs-active-content';

    // Header: Job-ID + Cancel
    var header = document.createElement('div');
    header.className = 'run-header';
    var meta = document.createElement('span');
    meta.className = 'run-meta';
    meta.textContent = 'Job: ' + jobId;
    var cancelBtn = document.createElement('button');
    cancelBtn.className = 'btn btn-danger btn-sm';
    cancelBtn.textContent = '\u25A0 Abbrechen';
    cancelBtn.onclick = cancelRunsLlmCrawl;
    header.appendChild(meta);
    header.appendChild(cancelBtn);
    w.appendChild(header);

    // Statistik-Reihe
    var stats = document.createElement('div');
    stats.className = 'runs-stats';
    // AENDERUNG 08.03.2026: Laufzeit-Timer hinzugefuegt
    [
        { id: 'rd-domains', label: 'Domains',  val: '0 / ?' },
        { id: 'rd-lots',    label: 'Profile',  val: '0' },
        { id: 'rd-fail',    label: 'Fehler',   val: '0' },
        { id: 'rd-timer',   label: 'Laufzeit', val: '00:00' },
    ].forEach(function(def) {
        var item = document.createElement('div');
        item.className = 'runs-stat-item';
        var lbl = document.createElement('span');
        lbl.className = 'runs-stat-label';
        lbl.textContent = def.label;
        var val = document.createElement('span');
        val.className = 'runs-stat-value';
        val.id = def.id;
        val.textContent = def.val;
        item.appendChild(lbl);
        item.appendChild(val);
        stats.appendChild(item);
    });
    w.appendChild(stats);

    // Fortschrittsbalken
    var track = document.createElement('div');
    track.className = 'progress-track';
    var bar = document.createElement('div');
    bar.className = 'progress-bar';
    bar.id = 'rd-bar';
    bar.style.width = '0%';
    track.appendChild(bar);
    w.appendChild(track);

    // Aktuelle Domain
    var cur = document.createElement('div');
    cur.className = 'run-meta';
    cur.id = 'rd-current';
    cur.style.marginBottom = '0.5rem';
    w.appendChild(cur);

    // Log
    var log = document.createElement('div');
    log.className = 'runs-log';
    log.id = 'rd-log';
    w.appendChild(log);

    body.appendChild(w);
}

// ── Verlauf abgeschlossener Jobs ─────────────────────────────────────

// AENDERUNG 10.06.2026: Crawl- und Trade-Jobs gemeinsam im Verlauf
// (normalisierte Eintraege, sortiert nach Startzeit absteigend)
function _renderRunsHistory(jobs, tradeJobs) {
    var container = document.getElementById('runs-history-container');
    if (!container) return;
    clearChildren(container);

    var entries = [];
    (jobs || []).forEach(function(job) {
        if (job.status === 'running') return;
        entries.push({
            status: job.status,
            job_id: job.job_id,
            started_at: job.started_at,
            type_label: 'Crawl',
            info: (job.domains_crawled || 0) + ' / ' + (job.domains_total || '?')
                + ' Domains | ' + (job.total_lots || 0) + ' Profile'
                + (job.domains_failed ? ' | ' + job.domains_failed + ' Fehler' : ''),
        });
    });
    (tradeJobs || []).forEach(function(job) {
        if (job.status === 'running') return;
        entries.push({
            status: job.status,
            job_id: job.job_id,
            started_at: job.started_at,
            type_label: _tradeJobTypeLabel(job.job_type),
            info: tradeSummaryText(job),
        });
    });
    entries.sort(function(a, b) {
        return (b.started_at || '').localeCompare(a.started_at || '');
    });

    if (!entries.length) {
        var empty = document.createElement('div');
        empty.className = 'runs-empty';
        empty.textContent = 'Noch keine abgeschlossenen Jobs in dieser Sitzung.';
        container.appendChild(empty);
        return;
    }

    entries.forEach(function(entry) {
        var card = document.createElement('div');
        card.className = 'runs-history-card';

        // Kopfzeile: Badge + Typ + Job-ID + Startzeit
        var hdr = document.createElement('div');
        hdr.style.cssText = 'display:flex;align-items:center;gap:0.75rem;margin-bottom:0.5rem;';
        var badge = document.createElement('span');
        badge.className = 'badge badge-' + entry.status;
        badge.textContent = _statusLabel(entry.status);
        var typeBadge = document.createElement('span');
        typeBadge.className = 'badge';
        typeBadge.textContent = entry.type_label;
        var jid = document.createElement('span');
        jid.className = 'run-meta';
        jid.textContent = 'Job ' + entry.job_id;
        var time = document.createElement('span');
        time.className = 'run-meta';
        time.style.marginLeft = 'auto';
        if (entry.started_at) {
            try { time.textContent = new Date(entry.started_at).toLocaleString('de-DE'); }
            catch (e) { time.textContent = entry.started_at; }
        }
        hdr.appendChild(badge);
        hdr.appendChild(typeBadge);
        hdr.appendChild(jid);
        hdr.appendChild(time);
        card.appendChild(hdr);

        // Kennzahlen
        var info = document.createElement('div');
        info.className = 'run-meta';
        info.textContent = entry.info || '';
        card.appendChild(info);

        container.appendChild(card);
    });
}

// ── Trade-Jobs: Live-Karte in runs_trade.js (500-Zeilen-Regel) ───────
// _startTradeRunsPolling/_stopTradeRunsPolling/_tradeJobTypeLabel werden
// dort definiert (Laden nach runs.js, Aufruf erst zur Laufzeit).

// ── Cancel aus Runs-Tab ──────────────────────────────────────────────

async function cancelRunsLlmCrawl() {
    var jobId = _crawlPoller.jobId();
    if (!jobId) { toast('Kein laufender Crawl.', 'warning'); return; }
    // AENDERUNG 04.05.2026: AbortController (10s Timeout) + klare Fehlermeldung mit Retry-Hinweis
    try {
        var ctrl = new AbortController();
        var timeoutId = setTimeout(function() { ctrl.abort(); }, 10000);
        var res = await fetch('/api/crawl/llm/cancel/' + jobId,
            { method: 'POST', signal: ctrl.signal });
        clearTimeout(timeoutId);
        if (!res.ok) throw new Error('HTTP ' + res.status);
        var data = await res.json();
        toast(data.message || 'Abbruch gesendet.', 'info');
    } catch (e) {
        var msg = e.name === 'AbortError'
            ? 'Server antwortet nicht (Timeout) — bitte erneut versuchen.'
            : 'Fehler beim Abbrechen: ' + e.message + ' — Seite neu laden und erneut versuchen.';
        toast(msg, 'error');
    }
}

// ── Hilfsfunktionen ──────────────────────────────────────────────────

function _statusLabel(status) {
    var labels = { 'running': 'Laeuft', 'completed': 'Abgeschlossen', 'cancelled': 'Abgebrochen', 'error': 'Fehler' };
    return labels[status] || status;
}

function _setEl(parent, selector, text) {
    var el = parent.querySelector(selector);
    if (el) el.textContent = text;
}

function _updateRunsTimer() {
    if (!_runsJobStartedAt) return;
    // AENDERUNG [30.08.2026]: Formatierung liegt in polling.js (formatElapsed)
    var el = document.getElementById('rd-timer');
    if (el) el.textContent = formatElapsed(_runsJobStartedAt);
}

function _stopRunsTimer() {
    if (_runsTimerInterval) {
        clearInterval(_runsTimerInterval);
        _runsTimerInterval = null;
    }
    _runsJobStartedAt = null;
}

// ── Oeffentliche API fuer pipeline.js ────────────────────────────────

/**
 * Wird von pipeline.js nach Job-Start aufgerufen.
 * Startet Polling und wechselt zum Runs-Tab.
 */
function runsStartMonitoring(jobId) {
    _startRunsPolling(jobId);
    setRunsIndicator('crawl', true);
    navigateTo('runs');
}
