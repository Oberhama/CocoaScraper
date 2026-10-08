/* ═══════════════════════════════════════════════════════════════════
   CSCTS — Pipeline, Normalization, ICO Detection, Export
   Depends on: app.js (clearChildren, toast, showLoading, hideLoading, api)
   ═══════════════════════════════════════════════════════════════════ */

// ── Pipeline (F-02 to F-09) ──────────────────────────────────────────

var PIPELINE_ENDPOINTS = {
    'parse': '/api/parse/reports',
    'parse-spotlist': '/api/parse/spotlist',
    'extract-roasters': '/api/extract/roasters',
    'extract-importers': '/api/extract/importers',
    // AENDERUNG [19.09.2026]: BH-46 — Extraktion, Normalisierung und Matching
    'folgeschritte': '/api/pipeline/folgeschritte',
};

// AENDERUNG 09.03.2026: crawl-importers nutzt jetzt async LLM-Crawl
document.querySelectorAll('.pipeline-step').forEach(function(step) {
    step.addEventListener('click', function() {
        // AENDERUNG [19.09.2026]: BH-39 — die Kachel "Roaster Crawlen" hatte
        // keinen Eintrag und meldete "Unbekannter Pipeline-Schritt".
        if (step.dataset.step === 'crawl-roasters') { runLlmCrawl(); }
        else if (step.dataset.step === 'crawl-importers') { runImporterLlmCrawl(); }
        else if (step.dataset.step) { runPipeline(step.dataset.step); }
    });
});

function appendPipelineLog(msg) {
    var log = document.getElementById('pipeline-log');
    var div = document.createElement('div');
    var time = new Date().toLocaleTimeString('de-DE');
    div.textContent = '[' + time + '] ' + msg;
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
}

// AENDERUNG 04.05.2026: Optionales Fehler-Propagieren fuer Full-Pipeline.
// Einzelne UI-Schritte loggen Fehler weiter lokal, Full-Pipeline bricht fail-fast ab.
async function runPipeline(step, options) {
    var propagateError = !!(options && options.propagateError);
    var endpoint = PIPELINE_ENDPOINTS[step];
    if (!endpoint) {
        var unknownStepMessage = 'Unbekannter Pipeline-Schritt: ' + step;
        appendPipelineLog('FEHLER: ' + unknownStepMessage);
        if (propagateError) throw new Error(unknownStepMessage);
        return;
    }

    document.querySelectorAll('.pipeline-step').forEach(function(s) { s.classList.remove('active-step'); });
    var stepEl = document.querySelector('.pipeline-step[data-step="' + step + '"]');
    if (stepEl) stepEl.classList.add('active-step');

    appendPipelineLog('Starte: ' + step + '...');
    showLoading();

    try {
        var result = await api(endpoint, { method: 'POST' });
        appendPipelineLog('Ergebnis: ' + result.message);
        // AENDERUNG [25.08.2026]: F-09 des Fix-Plans — Skip-Gruende ausgeben.
        // Die Endpoints liefern skipped_reasons seit jeher mit, angezeigt
        // wurde aber nur result.message. Verworfene Zeilen blieben dadurch
        // unsichtbar und der Nutzer konnte "0 extrahiert" nicht einordnen.
        if (result.skipped_reasons && Object.keys(result.skipped_reasons).length) {
            var gruende = Object.keys(result.skipped_reasons).map(function(k) {
                return k + '=' + result.skipped_reasons[k];
            }).join(', ');
            appendPipelineLog('  Uebersprungen: ' + gruende);
        }
        if (result.dedup_removed) {
            appendPipelineLog('  Dedup entfernt: ' + result.dedup_removed);
        }
        toast(result.message, 'success');
        if (stepEl) {
            stepEl.classList.remove('active-step');
            stepEl.classList.add('done');
        }
    } catch (e) {
        appendPipelineLog('FEHLER bei ' + step + ': ' + e.message);
        // AENDERUNG [25.08.2026]: F-49 des Fix-Plans — Schritt nicht dauerhaft
        // als "laufend" markiert lassen. Bei einem Fehler blieb die
        // CSS-Klasse active-step gesetzt.
        if (stepEl) stepEl.classList.remove('active-step');
        // Ohne propagateError endet der Fehler hier: den Toast hat api()
        // bereits gezeigt, und ein erneutes throw ergaebe ein unbehandeltes
        // Promise ("Uncaught (in promise)") in der Konsole.
        if (propagateError) throw e;
    } finally {
        hideLoading();
    }
}

// AENDERUNG 10.03.2026: Nachscrapen — Domains zuruecksetzen + Lots loeschen
async function runRescrape(scope) {
    var label = scope === 'all' ? 'Roaster- und Importer-' :
        scope === 'roaster' ? 'Roaster-' : 'Importer-';
    if (!confirm('Achtung: Alle ' + label + 'Lots werden geloescht und alle Domains '
        + 'neu gecrawlt. Fortfahren?')) return;
    appendPipelineLog('Nachscrapen: Setze Domains und Lots zurueck (' + scope + ')...');
    showLoading();
    try {
        var res = await api('/api/pipeline/rescrape?scope=' + scope, { method: 'POST' });
        appendPipelineLog('Reset abgeschlossen: ' + JSON.stringify(res.stats));
        toast(res.message, 'success');
    } catch (e) {
        appendPipelineLog('Fehler beim Zuruecksetzen: ' + e.message);
    } finally { hideLoading(); }
}

// AENDERUNG 10.03.2026: Nachscrapen-Checkbox in Full-Pipeline integriert
async function runFullPipeline() {
    // AENDERUNG [19.09.2026]: BH-46 — die Kette endete nach der Extraktion;
    // Normalisierung und Matching fehlten. 'folgeschritte' fuehrt Extraktion,
    // Normalisierung und Matching serverseitig in fester Reihenfolge aus.
    var syncSteps = ['parse', 'parse-spotlist', 'folgeschritte'];
    clearChildren(document.getElementById('pipeline-log'));

    // Nachscrapen-Check: Vor Pipeline alle Domains+Lots zuruecksetzen
    var rescrapeCheck = document.getElementById('rescrape-check');
    if (rescrapeCheck && rescrapeCheck.checked) {
        appendPipelineLog('Nachscrapen aktiv — setze Domains und Lots zurueck...');
        try {
            var res = await api('/api/pipeline/rescrape?scope=all', { method: 'POST' });
            appendPipelineLog('Reset: ' + JSON.stringify(res.stats));
        } catch (e) {
            appendPipelineLog('Reset-Fehler: ' + e.message);
            toast('Nachscrapen fehlgeschlagen: ' + e.message, 'error');
            return;
        }
    }

    appendPipelineLog('=== Starte vollstaendige Pipeline (Schritt 1-6) ===');

    // AENDERUNG 04.05.2026: Fail-Fast — Fehler aus LLM-Crawl/Importer-Crawl
    // werden propagiert, Pipeline bricht bei Fehler ab statt blind weiterzulaufen.
    try {
        // Schritt 1: Roaster LLM-Crawl (async)
        await runLlmCrawl({ propagateError: true });
        await new Promise(function(r) { setTimeout(r, 300); });

        // Schritt 2: Importer LLM-Crawl (async)
        await runImporterLlmCrawl({ propagateError: true });
        await new Promise(function(r) { setTimeout(r, 300); });

        // Schritte 3-6: Synchrone Pipeline-Schritte
        for (var i = 0; i < syncSteps.length; i++) {
            await runPipeline(syncSteps[i], { propagateError: true });
            await new Promise(function(r) { setTimeout(r, 300); });
        }

        appendPipelineLog('=== Pipeline abgeschlossen ===');
        toast('Pipeline vollstaendig durchgefuehrt!', 'success');
    } catch (e) {
        appendPipelineLog('Pipeline abgebrochen: ' + e.message);
        toast('Pipeline abgebrochen: ' + e.message, 'error');
    }
}

// AENDERUNG 07.03.2026: Gibt jetzt ein Promise zurueck das bei Abschluss resolved.
// Damit kann runFullPipeline() den LLM-Crawl korrekt awaiten bevor Schritt 2 startet.
// AENDERUNG 07.03.2026: Cancel-Button Anzeige/Verstecken + aktuelle Job-ID tracking
// AENDERUNG 07.03.2026: Cancel-Button ins Loading-Overlay verschoben
// Der Button in der Pipeline-Kette ist hinter dem Overlay nicht klickbar.
// Overlay-Button (btn-cancel-crawl-overlay) wird bei LLM-Crawl ein-/ausgeblendet.
var _currentCrawlJobId = null;

// AENDERUNG 08.03.2026: Loading-Overlay durch Runs-Tab ersetzt.
// _showCancelBtn/_hideCancelBtn entfernt — Cancel nur noch im Runs-Tab.
// AENDERUNG [30.08.2026]: W2.4 des Fixplans — duenner Wrapper um
// polling.js/pollJobToPromise statt einer eigenen (vierten) Poll-Schleife.
// Bewusste Vereinheitlichung: die fruehere Sonderklassifikation
// "retryable vs. fatal" entfaellt zugunsten der ueberall geltenden
// 5-Fehler-in-Folge-Regel des gemeinsamen Pollers.
function pollJobUntilComplete(jobId, stepEl, logPrefix, intervalMs, timeoutMs) {
    intervalMs = intervalMs || 5000;
    if (timeoutMs == null) timeoutMs = 2 * 60 * 60 * 1000;

    function finishStep(isCompleted) {
        _currentCrawlJobId = null;
        if (stepEl) {
            stepEl.classList.remove('active-step');
            if (isCompleted) stepEl.classList.add('done');
        }
    }

    return pollJobToPromise({
        url: function(id) { return '/api/crawl/llm/status/' + id; },
        intervalMs: intervalMs,
        deadlineMs: timeoutMs,
        maxErrors: 5,
    }, jobId).then(function(job) {
        var completed = job.status === 'completed';
        finishStep(completed);
        if (completed) {
            appendPipelineLog(logPrefix + ' abgeschlossen: ' + (job.domains_crawled || 0)
                + ' Domains, ' + (job.total_lots || 0) + ' Lots');
            return;
        }
        var failureMessage = job.error || job.error_message || ('Status: ' + job.status);
        appendPipelineLog(logPrefix + ' fehlgeschlagen: ' + failureMessage);
        throw new Error(failureMessage);
    }, function(err) {
        finishStep(false);
        var grund = err && err.message;
        var msg;
        if (grund === '404') {
            // Job aus dem Speicher gefallen (z.B. /api/reset, Serverneustart)
            msg = 'Job nicht mehr im Server-Speicher — '
                + 'wurde die Datenbank zurueckgesetzt?';
            appendPipelineLog(logPrefix + ' abgebrochen: ' + msg);
        } else if (grund === 'deadline') {
            msg = logPrefix + ' Timeout nach ' + Math.round(timeoutMs / 60000)
                + ' Minuten';
            appendPipelineLog(msg);
        } else {
            msg = logPrefix + ' Polling nach 5 Fehlversuchen in Folge aufgegeben';
            appendPipelineLog(msg);
        }
        throw new Error(msg);
    });
}

async function runLlmCrawl(options) {
    var propagateError = !!(options && options.propagateError);
    var stepEl = document.querySelector('.pipeline-step[data-step="crawl-roasters"]');
    if (stepEl) stepEl.classList.add('active-step');
    appendPipelineLog('Starte LLM-Crawl...');

    try {
        // AENDERUNG [30.08.2026]: W2.4 — api() statt rohem fetch.
        // Root Cause: res.ok wurde nie geprueft; ein HTTP-500 (oder 409 bei
        // laufendem Job) landete als undefiniertes startData und erschien
        // dem Nutzer als "Unbekannter Fehler". api() wirft mit der echten
        // Meldung und zeigt sie als Toast.
        var startData = await api('/api/crawl/roasters/llm', { method: 'POST' });

        var jobId = startData.job_id;
        if (!jobId) {
            var noJobMessage = startData.error || startData.message
                || 'Kein Job gestartet';
            appendPipelineLog('Kein Job gestartet: ' + noJobMessage);
            if (stepEl) stepEl.classList.remove('active-step');
            if (propagateError) throw new Error(noJobMessage);
            return;
        }
        _currentCrawlJobId = jobId;
        appendPipelineLog('Job ' + jobId + ' gestartet — Fortschritt im Runs-Tab.');
        runsStartMonitoring(jobId);

        // Warte auf Abschluss (fuer runFullPipeline Sequenz)
        await pollJobUntilComplete(jobId, stepEl, 'LLM-Crawl');

    } catch (e) {
        appendPipelineLog('FEHLER: ' + e.message);
        toast('LLM-Crawl Fehler: ' + e.message, 'error');
        _currentCrawlJobId = null;
        if (stepEl) stepEl.classList.remove('active-step');
        if (propagateError) throw e;
    }
}

// cancelLlmCrawl() entfernt — Cancel jetzt in runs.js (cancelRunsLlmCrawl)

// AENDERUNG 09.03.2026: Importer LLM-Crawl (async mit Polling, analog zu runLlmCrawl)
async function runImporterLlmCrawl(options) {
    var propagateError = !!(options && options.propagateError);
    var stepEl = document.querySelector('.pipeline-step[data-step="crawl-importers"]');
    if (stepEl) stepEl.classList.add('active-step');
    appendPipelineLog('Starte Importer LLM-Crawl...');

    try {
        // AENDERUNG [30.08.2026]: W2.4 — api() statt rohem fetch (siehe
        // runLlmCrawl).
        var startData = await api('/api/crawl/importers', { method: 'POST' });

        var jobId = startData.job_id;
        if (!jobId) {
            var noJobMessage = startData.error || startData.message
                || 'Kein Job gestartet';
            appendPipelineLog('Kein Job gestartet: ' + noJobMessage);
            if (stepEl) stepEl.classList.remove('active-step');
            if (propagateError) throw new Error(noJobMessage);
            return;
        }
        appendPipelineLog('Importer-Job ' + jobId + ' gestartet — Fortschritt im Runs-Tab.');
        runsStartMonitoring(jobId);

        await pollJobUntilComplete(jobId, stepEl, 'Importer-Crawl');
    } catch (e) {
        appendPipelineLog('FEHLER: ' + e.message);
        toast('Importer-Crawl Fehler: ' + e.message, 'error');
        if (stepEl) stepEl.classList.remove('active-step');
        if (propagateError) throw e;
    }
}

