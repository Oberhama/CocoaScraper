/* ═══════════════════════════════════════════════════════════════════
   CSCTS — Gemeinsames Job-Polling (ein Muster statt vier Kopien)
   Depends on: nichts — Meldungen (Toasts) gehoeren bewusst in die
   Callbacks der Aufrufer, Polling selbst ist immer still.
   ═══════════════════════════════════════════════════════════════════ */
// AENDERUNG [30.08.2026]: Neue Datei — W2.1 des Fixplans.
// Root Cause: Dasselbe Status-Polling existierte viermal parallel (runs.js,
// runs_trade.js, trade.js, pipeline.js); die Fehlerzaehler-Logik stand
// dreimal wortgleich im Code, die Timer-Formatierung zweimal, und trade.js
// und runs_trade.js pollten zeitgleich DENSELBEN Endpunkt in zwei
// Intervallen. Jede Kopie driftete eigenstaendig (Toast-Verhalten,
// Abort-Timeouts). Diese Datei ist die eine Stelle fuer das Muster.

/**
 * Erzeugt einen Job-Status-Poller.
 *
 * config:
 *   url(jobId)   -> string   Status-Endpoint (Pflicht)
 *   intervalMs   Poll-Abstand (Default 3000)
 *   abortMs      Abort-Timeout je Einzel-Poll (Default 10000)
 *   maxErrors    Fehler IN FOLGE bis zur Aufgabe (Default 5)
 *   deadlineMs   optionales Gesamt-Timeout ab start()
 *   isDone(job)  -> bool     Default: job.status !== 'running'
 *   onUpdate(job)            jeder erfolgreiche Poll
 *   onDone(job)              nach stop(), wenn isDone zutrifft
 *   on404()                  nach stop(); Default: still
 *   onFailure(reason)        nach stop(); reason 'errors' | 'deadline'
 *
 * Rueckgabe: { start(jobId), stop(), isActive(), jobId() }
 */
function createPoller(config) {
    var intervalMs = config.intervalMs || 3000;
    var abortMs = config.abortMs || 10000;
    var maxErrors = config.maxErrors || 5;
    var isDone = config.isDone || function(job) { return job.status !== 'running'; };

    var timer = null;
    var currentJobId = null;
    var errCount = 0;
    var inFlight = false;
    var deadline = null;

    function stop() {
        if (timer) { clearInterval(timer); timer = null; }
        currentJobId = null;
        errCount = 0;
        deadline = null;
    }

    async function poll() {
        if (!currentJobId || inFlight) return;
        if (deadline && Date.now() >= deadline) {
            stop();
            if (config.onFailure) config.onFailure('deadline');
            return;
        }
        var myId = currentJobId;
        inFlight = true;
        try {
            var ctrl = new AbortController();
            var timeoutId = setTimeout(function() { ctrl.abort(); }, abortMs);
            var res = await fetch(config.url(myId), { signal: ctrl.signal });
            clearTimeout(timeoutId);
            // Waehrend des Requests neu gestartet oder gestoppt?
            // Dann gehoert die Antwort zu einem alten Job — verwerfen.
            if (currentJobId !== myId) return;
            if (res.status === 404) {
                stop();
                if (config.on404) config.on404();
                return;
            }
            if (!res.ok) throw new Error('HTTP ' + res.status);
            var job = await res.json();
            if (currentJobId !== myId) return;
            errCount = 0;
            if (config.onUpdate) config.onUpdate(job);
            if (isDone(job)) {
                stop();
                if (config.onDone) config.onDone(job);
            }
        } catch (e) {
            if (currentJobId !== myId) return;
            errCount++;
            if (errCount >= maxErrors) {
                stop();
                if (config.onFailure) config.onFailure('errors');
            }
        } finally {
            inFlight = false;
        }
    }

    return {
        start: function(jobId) {
            if (timer && currentJobId === jobId) return;
            stop();
            currentJobId = jobId;
            if (config.deadlineMs) deadline = Date.now() + config.deadlineMs;
            poll();
            timer = setInterval(poll, intervalMs);
        },
        stop: stop,
        isActive: function() { return timer !== null; },
        jobId: function() { return currentJobId; },
    };
}

/**
 * Promise-Huelle fuer sequenzielle Ablaeufe (runFullPipeline):
 * resolved mit dem FINALEN Job-Objekt (egal welcher Endstatus — die
 * Bewertung completed/error/cancelled trifft der Aufrufer), rejected nur
 * bei 404 (Error('404')) oder Aufgabe (Error('errors'|'deadline')).
 */
function pollJobToPromise(config, jobId) {
    return new Promise(function(resolve, reject) {
        var erweitert = Object.assign({}, config, {
            onDone: function(job) {
                if (config.onDone) config.onDone(job);
                resolve(job);
            },
            on404: function() {
                if (config.on404) config.on404();
                reject(new Error('404'));
            },
            onFailure: function(reason) {
                if (config.onFailure) config.onFailure(reason);
                reject(new Error(reason));
            },
        });
        createPoller(erweitert).start(jobId);
    });
}

/**
 * Laufzeit als "MM:SS" bzw. "H:MM:SS" (ersetzt die zweifach wortgleiche
 * Formatierung aus runs.js und runs_trade.js).
 */
function formatElapsed(startedAt) {
    if (!startedAt) return '00:00';
    var elapsed = Math.floor((Date.now() - startedAt.getTime()) / 1000);
    if (elapsed < 0) elapsed = 0;
    var h = Math.floor(elapsed / 3600);
    var m = Math.floor((elapsed % 3600) / 60);
    var s = elapsed % 60;
    return (h > 0 ? h + ':' : '')
        + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
}
