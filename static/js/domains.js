/* ═══════════════════════════════════════════════════════════════════
   CSCTS — Chocolate Producer Domain Management & Search
   Depends on: app.js (clearChildren, attachSortHandlers,
               toast, showLoading, hideLoading, api, loadDomains),
               polling.js (createPoller)
   ═══════════════════════════════════════════════════════════════════ */

// ── Domain CRUD ──────────────────────────────────────────────────────

async function addDomains(type) {
    var inputId = type + '-domain-input';
    var text = document.getElementById(inputId).value.trim();
    if (!text) { toast('Bitte Domains eingeben.', 'warning'); return; }

    showLoading();
    try {
        var result = await api('/api/' + type + '-domains', {
            method: 'POST',
            body: JSON.stringify({ domains: text }),
        });
        var msg = result.inserted + ' Domains gespeichert.';
        if (result.invalid && result.invalid.length) msg += ' ' + result.invalid.length + ' ungueltig.';
        if (result.duplicates && result.duplicates.length) msg += ' ' + result.duplicates.length + ' Duplikate.';
        toast(msg, result.inserted > 0 ? 'success' : 'warning');
        document.getElementById(inputId).value = '';
        loadDomains(type);
    } finally { hideLoading(); }
}

async function loadDomains(type) {
    try {
        var rows = await api('/api/' + type + '-domains');
        var tbody = document.getElementById(type + '-domains-table');
        var countEl = document.getElementById(type + '-domain-count');
        countEl.textContent = rows.length;
        clearChildren(tbody);

        if (!rows.length) {
            var tr = document.createElement('tr');
            var td = document.createElement('td');
            // AENDERUNG [25.08.2026]: F-49 — die Tabelle hat sechs Spalten
            td.colSpan = 6;
            td.style.textAlign = 'center';
            td.style.color = 'var(--light-roast)';
            td.textContent = 'Keine Domains vorhanden';
            tr.appendChild(td);
            tbody.appendChild(tr);
            return;
        }

        var renderDomainBody = function(sortedRows) {
            clearChildren(tbody);
            sortedRows.forEach(function(r) {
                var tr = document.createElement('tr');

                var td1 = document.createElement('td');
                td1.style.fontFamily = "'JetBrains Mono', monospace";
                td1.style.fontSize = '0.78rem';
                td1.textContent = r.id;

                var td2 = document.createElement('td');
                var strong = document.createElement('strong');
                strong.textContent = r.domain_url;
                if (r.domain_title) {
                    var titleSpan = document.createElement('div');
                    titleSpan.style.fontSize = '0.75rem';
                    titleSpan.style.color = 'var(--light-roast)';
                    titleSpan.textContent = r.domain_title;
                    td2.appendChild(strong);
                    td2.appendChild(titleSpan);
                } else {
                    td2.appendChild(strong);
                }

                // Review-Status-Spalte
                var tdReview = document.createElement('td');
                var reviewBadge = document.createElement('span');
                if (r.review_status === 'approved') {
                    reviewBadge.className = 'badge badge-success';
                    reviewBadge.textContent = 'Approved';
                    reviewBadge.style.cursor = 'pointer';
                    reviewBadge.title = r.review_reason || 'Klicken zum Aendern';
                    // AENDERUNG [25.08.2026]: F-11 — Domain-Typ mitgeben, sonst
                    // trifft der Override die gleichnamige ID der anderen Tabelle.
                    reviewBadge.addEventListener('click', (function(domId, domType) {
                        return function() { toggleReviewStatus(domId, 'false_positive', domType); };
                    })(r.id, 'producer'));
                } else if (r.review_status === 'false_positive') {
                    // AENDERUNG 10.06.2026: badge-error statt badge-danger (badge-danger existiert nicht im CSS)
                    reviewBadge.className = 'badge badge-error';
                    reviewBadge.textContent = 'False Positive';
                    reviewBadge.style.cursor = 'pointer';
                    reviewBadge.title = r.review_reason || 'Klicken zum Aendern';
                    tr.style.opacity = '0.5';
                    reviewBadge.addEventListener('click', (function(domId, domType) {
                        return function() { toggleReviewStatus(domId, 'approved', domType); };
                    })(r.id, 'producer'));
                } else {
                    reviewBadge.className = 'badge';
                    reviewBadge.textContent = 'Ausstehend';
                    reviewBadge.style.background = 'var(--medium-roast)';
                    reviewBadge.style.color = '#fff';
                }
                tdReview.appendChild(reviewBadge);
                // AENDERUNG [25.08.2026]: F-34 des Fix-Plans — Fehlurteile
                // zuruecksetzbar machen. Ein Netzwerkfehler waehrend des
                // Reviews schloss eine Domain bisher DAUERHAFT vom Crawl aus,
                // korrigierbar nur per direktem DB-Zugriff.
                if (r.review_status) {
                    var resetBtn = document.createElement('button');
                    resetBtn.className = 'btn-icon';
                    resetBtn.textContent = '↺';
                    resetBtn.title = 'Review zuruecksetzen — Domain wird erneut geprueft';
                    resetBtn.style.marginLeft = '0.35rem';
                    resetBtn.addEventListener('click', (function(domId, domType) {
                        return function() { toggleReviewStatus(domId, 'pending', domType); };
                    })(r.id, 'producer'));
                    tdReview.appendChild(resetBtn);
                }

                var td3 = document.createElement('td');
                var badge = document.createElement('span');
                badge.className = r.crawled ? 'badge badge-success' : 'badge badge-warning';
                badge.textContent = r.crawled ? 'Gecrawlt' : 'Ausstehend';
                td3.appendChild(badge);

                var td4 = document.createElement('td');
                td4.style.fontSize = '0.8rem';
                td4.textContent = formatDate(r.created_at);

                var td5 = document.createElement('td');
                var btn = document.createElement('button');
                btn.className = 'btn-icon';
                btn.title = 'Loeschen';
                btn.textContent = '\u00D7';
                btn.addEventListener('click', (function(domType, domId) {
                    return function() { deleteDomain(domType, domId); };
                })(type, r.id));
                td5.appendChild(btn);

                tr.appendChild(td1);
                tr.appendChild(td2);
                tr.appendChild(tdReview);
                tr.appendChild(td3);
                tr.appendChild(td4);
                tr.appendChild(td5);
                tbody.appendChild(tr);
            });
        };

        renderDomainBody(rows);
        var domainTable = tbody.closest('table');
        if (domainTable) {
            attachSortHandlers(domainTable, rows, ['id', 'domain_url', 'review_status', 'crawled', 'created_at', null], renderDomainBody);
            // AENDERUNG 10.03.2026: Spaltenfilter fuer Domain-Tabelle
            attachFilterHandlers(domainTable, rows, ['id', 'domain_url', 'review_status', 'crawled', 'created_at', null], renderDomainBody);
        }
    } catch (e) { /* handled */ }
}

async function deleteDomain(type, id) {
    try {
        await api('/api/' + type + '-domains/' + id, { method: 'DELETE' });
        toast('Domain geloescht.', 'success');
        loadDomains(type);
    } catch (e) { /* handled */ }
}


// ── Domain Discovery (Brave / Exa Search) ────────────────────────────

var lastSearchEngine = {};

function searchDomainsWithQuery(type, query) {
    var inputId = type + '-search-query';
    document.getElementById(inputId).value = query;
    searchDomains(type);
}

async function searchDomains(type, engine) {
    engine = engine || lastSearchEngine[type] || 'brave';
    lastSearchEngine[type] = engine;
    var queryInput = document.getElementById(type + '-search-query');
    var query = queryInput ? queryInput.value.trim() : '';

    var endpoint = '/api/search/' + type + '-domains';
    if (engine === 'exa') endpoint += '/exa';

    var engineLabel = engine === 'exa' ? 'Exa' : 'Brave';

    showLoading();
    try {
        var result = await api(endpoint, {
            method: 'POST',
            body: JSON.stringify({ query: query || null }),
        });
        renderSearchResults(type, result.results || []);
        toast(engineLabel + ': ' + result.total + ' Domains gefunden (' + result.query_count + ' Suchanfragen).', result.total > 0 ? 'success' : 'info');
        // AENDERUNG [19.09.2026]: BH-43 — gescheiterte Einzelanfragen nennen,
        // statt sie wie "keine Treffer" aussehen zu lassen.
        if (result.fehler && result.fehler.length) {
            toast(engineLabel + ': ' + result.fehler.length + ' von ' + result.query_count
                + ' Suchanfragen gescheitert — ' + result.fehler[0], 'warning');
        }
    } catch (e) {
        // api() already shows toast on error
    } finally {
        hideLoading();
    }
}

function renderSearchResults(type, results) {
    var container = document.getElementById(type + '-search-results');
    var adoptBtn = document.getElementById(type + '-adopt-btn');
    clearChildren(container);

    if (!results.length) {
        var empty = document.createElement('div');
        empty.style.padding = '1.5rem';
        empty.style.textAlign = 'center';
        empty.style.color = 'var(--light-roast)';
        var p = document.createElement('p');
        p.textContent = 'Keine Domains gefunden. Versuchen Sie einen anderen Suchbegriff.';
        empty.appendChild(p);
        container.appendChild(empty);
        adoptBtn.style.display = 'none';
        return;
    }

    adoptBtn.style.display = '';

    var table = document.createElement('table');
    var thead = document.createElement('thead');
    var headerRow = document.createElement('tr');

    // Select-all checkbox
    var thCheck = document.createElement('th');
    thCheck.style.width = '40px';
    var selectAll = document.createElement('input');
    selectAll.type = 'checkbox';
    selectAll.title = 'Alle auswaehlen';
    selectAll.addEventListener('change', function () {
        var checkboxes = table.querySelectorAll('tbody input[type="checkbox"]');
        for (var i = 0; i < checkboxes.length; i++) {
            if (!checkboxes[i].disabled) {
                checkboxes[i].checked = selectAll.checked;
            }
        }
        updateAdoptCount(type);
    });
    thCheck.appendChild(selectAll);
    headerRow.appendChild(thCheck);

    ['Domain', 'Titel', 'Beschreibung', 'Status'].forEach(function (label) {
        var th = document.createElement('th');
        th.textContent = label;
        headerRow.appendChild(th);
    });
    thead.appendChild(headerRow);
    table.appendChild(thead);

    var tbody = document.createElement('tbody');

    results.forEach(function (r) {
        var tr = document.createElement('tr');
        if (r.already_saved) tr.style.opacity = '0.5';

        var tdCheck = document.createElement('td');
        var cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.dataset.domain = r.domain;
        cb.disabled = !!r.already_saved;
        if (r.already_saved) cb.title = 'Bereits gespeichert';
        cb.addEventListener('change', function () { updateAdoptCount(type); });
        tdCheck.appendChild(cb);
        tr.appendChild(tdCheck);

        var tdDomain = document.createElement('td');
        var strong = document.createElement('strong');
        strong.textContent = r.domain;
        tdDomain.appendChild(strong);
        tr.appendChild(tdDomain);

        var tdTitle = document.createElement('td');
        tdTitle.style.fontSize = '0.82rem';
        tdTitle.style.maxWidth = '220px';
        tdTitle.style.overflow = 'hidden';
        tdTitle.style.textOverflow = 'ellipsis';
        tdTitle.style.whiteSpace = 'nowrap';
        tdTitle.textContent = r.title || '';
        tdTitle.title = r.title || '';
        tr.appendChild(tdTitle);

        var tdSnippet = document.createElement('td');
        tdSnippet.style.fontSize = '0.78rem';
        tdSnippet.style.color = 'var(--light-roast)';
        tdSnippet.style.maxWidth = '280px';
        tdSnippet.style.overflow = 'hidden';
        tdSnippet.style.textOverflow = 'ellipsis';
        tdSnippet.style.whiteSpace = 'nowrap';
        tdSnippet.textContent = r.snippet || '';
        tdSnippet.title = r.snippet || '';
        tr.appendChild(tdSnippet);

        var tdStatus = document.createElement('td');
        var badge = document.createElement('span');
        if (r.already_saved) {
            badge.className = 'badge badge-success';
            badge.textContent = 'Gespeichert';
        } else {
            badge.className = 'badge badge-warning';
            badge.textContent = 'Neu';
        }
        tdStatus.appendChild(badge);
        tr.appendChild(tdStatus);

        tbody.appendChild(tr);
    });

    // AENDERUNG 04.05.2026: Select-All + Adopt-Button deaktivieren wenn keine adoptierbaren Zeilen
    // disabled/title immer setzen (nicht nur im false-Fall) — adoptBtn ist ein persistentes DOM-Element
    // und wuerde sonst nach einer "alles-gespeichert"-Suche dauerhaft deaktiviert bleiben.
    var hasAdoptable = tbody.querySelectorAll('input[type="checkbox"]:not(:disabled)').length > 0;
    selectAll.disabled = !hasAdoptable;
    selectAll.title = hasAdoptable ? 'Alle auswaehlen' : 'Alle Domains bereits gespeichert';
    adoptBtn.disabled = !hasAdoptable;
    adoptBtn.title = hasAdoptable ? '' : 'Keine neuen Domains verfuegbar';

    table.appendChild(tbody);

    var wrap = document.createElement('div');
    wrap.className = 'table-wrap';
    wrap.appendChild(table);
    container.appendChild(wrap);
}

function updateAdoptCount(type) {
    var container = document.getElementById(type + '-search-results');
    var adoptBtn = document.getElementById(type + '-adopt-btn');
    // AENDERUNG 04.05.2026: Selektor auf tbody einschraenken — Header-Checkbox nicht mitzaehlen
    var checked = container.querySelectorAll('tbody input[type="checkbox"]:checked:not(:disabled)');
    if (checked.length > 0) {
        adoptBtn.textContent = checked.length + ' Domain(s) uebernehmen';
    } else {
        adoptBtn.textContent = 'Ausgewaehlte uebernehmen';
    }
    adoptBtn.style.display = '';
}

async function adoptDomains(type) {
    var container = document.getElementById(type + '-search-results');
    // AENDERUNG 04.05.2026: Selektor auf tbody einschraenken — Header-Checkbox nicht mitzaehlen
    var checked = container.querySelectorAll('tbody input[type="checkbox"]:checked:not(:disabled)');
    if (!checked.length) {
        toast('Bitte waehlen Sie mindestens eine Domain aus.', 'warning');
        return;
    }

    var domains = [];
    for (var i = 0; i < checked.length; i++) {
        var d = (checked[i].dataset.domain || '').trim();
        if (d) domains.push(d);
    }

    showLoading();
    try {
        var result = await api('/api/' + type + '-domains', {
            method: 'POST',
            body: JSON.stringify({ domains: domains.join('\n') }),
        });
        var total = domains.length;
        var msg = result.inserted + ' von ' + total + ' Domains gespeichert.';
        if (result.duplicates && result.duplicates.length)
            msg += ' ' + result.duplicates.length + ' Duplikat(e).';
        if (result.invalid && result.invalid.length)
            msg += ' ' + result.invalid.length + ' ungueltig (' + result.invalid.join(', ') + ').';
        var level = result.inserted === total ? 'success' : (result.inserted > 0 ? 'success' : 'warning');
        toast(msg, level);
        loadDomains(type);
        searchDomains(type);
        // AENDERUNG 09.03.2026: Auto-Review nach Adopt starten (Backend-Trigger)
        if (result.review_job_id) {
            _reviewJobId = result.review_job_id;
            toast('Domain Review laeuft automatisch...', 'info');
            pollReviewStatus();
        }
    } finally { hideLoading(); }
}


// ── Domain Review (LLM-Vorpruefung) ──────────────────────────────────

var _reviewJobId = null;

// AENDERUNG [30.08.2026]: Folgeschritt zu W2 des Fixplans — der Alt-Poller
// laeuft ueber das gemeinsame Poller-Modul. Wie bisher endet das Polling
// bei Fehlern still (der Review laeuft serverseitig weiter; die Liste
// laesst sich jederzeit neu laden) — nur gilt jetzt die einheitliche
// 5-Fehler-in-Folge-Regel statt Abbruch beim ersten Fehler.
var _reviewPoller = createPoller({
    url: function(id) { return '/api/review/status/' + id; },
    intervalMs: 2000,
    onUpdate: function(s) {
        _reviewStatusEls().forEach(function(el) {
            el.textContent = 'Review: ' + (s.reviewed || 0) + '/' + (s.total || '?')
                + ' — ' + (s.current_domain || '');
        });
    },
    onDone: function(s) {
        // AENDERUNG [19.09.2026]: BH-16 — Endstatus auswerten. Vorher meldete
        // der Poller auch bei 'error' und 'cancelled' "Review fertig" als Erfolg.
        var msg;
        if (s.status === 'error') {
            msg = 'Review fehlgeschlagen: ' + (s.error || 'unbekannter Fehler');
            toast(msg, 'error');
        } else if (s.status === 'cancelled') {
            msg = 'Review abgebrochen nach ' + (s.reviewed || 0) + ' Domains';
            toast(msg, 'info');
        } else {
            msg = 'Review fertig: ' + (s.approved || 0) + ' approved, '
                + (s.false_positive || 0) + ' false positive';
            var reviewFailed = s.review_failed || 0;
            var unreachable = s.unreachable || 0;
            var updateErrors = s.errors || 0;
            var noVerdict = reviewFailed + unreachable + updateErrors;
            if (noVerdict) {
                msg += '; ohne Urteil: ' + reviewFailed + ' LLM-Fehler, '
                    + unreachable + ' nicht erreichbar, '
                    + updateErrors + ' Speicherfehler';
                toast(msg, 'warning');
            } else {
                toast(msg, 'success');
            }
        }
        _reviewStatusEls().forEach(function(el) { el.textContent = msg; });
        // AENDERUNG 09.03.2026: Beide Domain-Typen nach Review-Ende laden
        loadDomains('chocolate-producer');
    },
});

// Status-Text fuer den Producer-Domain-Review
function _reviewStatusEls() {
    return [
        document.getElementById('review-status-text'),
    ].filter(Boolean);
}

async function startReview() {
    try {
        var result = await api('/api/review/start', { method: 'POST' });
        if (result.error) {
            toast(result.error, 'warning');
            if (result.job_id) { _reviewJobId = result.job_id; pollReviewStatus(); }
            return;
        }
        _reviewJobId = result.job_id;
        toast('Domain Review gestartet...', 'info');
        pollReviewStatus();
    } catch (e) { /* handled */ }
}

function pollReviewStatus() {
    if (!_reviewJobId) return;
    _reviewPoller.start(_reviewJobId);
}

async function toggleReviewStatus(domainId, newStatus, domainType) {
    if (domainType !== 'producer') {
        toast('Domain-Typ fehlt — Review-Status nicht geaendert.', 'error');
        return;
    }
    try {
        await api('/api/review/' + domainType + '/' + domainId, {
            method: 'PUT',
            body: JSON.stringify({ review_status: newStatus, review_reason: 'Manuell geaendert' }),
        });
        toast(newStatus === 'pending'
              ? 'Review zurueckgesetzt — Domain wird erneut geprueft.'
              : 'Review-Status aktualisiert.', 'success');
        loadDomains('chocolate-producer');
    } catch (e) { /* handled */ }
}
