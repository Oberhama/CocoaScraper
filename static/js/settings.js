/* ═══════════════════════════════════════════════════════════════════
   CSCTS — Settings (LLM Model, API Key)
   Depends on: app.js (clearChildren, toast, showLoading, hideLoading, api)
   ═══════════════════════════════════════════════════════════════════ */

// AENDERUNG 05.05.2026: Persistente Custom-Models + Multi-Modell-Konfiguration
var _currentCustomModels = [];

// AENDERUNG [26.08.2026]: RoutingPanel-Routen als zusaetzliche Auswahl.
// Sie stehen bewusst in einer EIGENEN Gruppe: eine Route ist kein Modell,
// sondern eine Kette aus mehreren Anbietern. Wer sie waehlt, waehlt einen
// anderen Weg, nicht bloss ein anderes Modell.
var _panelRoutes = [];
// AENDERUNG [30.08.2026]: zweite Panel-Instanz auf dem VPS ("gateway:"-Praefix)
var _gatewayRoutes = [];

function _buildModelSelect(selectEl, allModels, customModels, currentValue, withEmpty) {
    clearChildren(selectEl);
    if (withEmpty) {
        var emptyOpt = document.createElement('option');
        emptyOpt.value = '';
        emptyOpt.textContent = '— Wie Extraktions-Modell —';
        if (!currentValue) emptyOpt.selected = true;
        selectEl.appendChild(emptyOpt);
    }
    var freeGroup = document.createElement('optgroup');
    freeGroup.label = 'Kostenlose Modelle';
    var paidGroup = document.createElement('optgroup');
    paidGroup.label = 'Bezahlte Modelle';
    var customGroup = document.createElement('optgroup');
    customGroup.label = 'Eigene Modelle';

    allModels.forEach(function(m) {
        var opt = document.createElement('option');
        opt.value = m.id;
        opt.textContent = m.name + (m.free ? '' : ' ($)') + ' — ' + Math.round(m.ctx / 1000) + 'K ctx';
        if (m.id === currentValue) opt.selected = true;
        if (m.free) { freeGroup.appendChild(opt); } else { paidGroup.appendChild(opt); }
    });
    customModels.forEach(function(m) {
        var opt = document.createElement('option');
        opt.value = m.id;
        opt.textContent = m.name + (m.free ? '' : ' ($)') + ' — ' + Math.round((m.ctx || 131072) / 1000) + 'K ctx';
        if (m.id === currentValue) opt.selected = true;
        customGroup.appendChild(opt);
    });

    selectEl.appendChild(freeGroup);
    selectEl.appendChild(paidGroup);
    if (customModels.length > 0) selectEl.appendChild(customGroup);

    if (_panelRoutes.length > 0) {
        var panelGroup = document.createElement('optgroup');
        panelGroup.label = 'RoutingPanel lokal (eigene Routen)';
        _panelRoutes.forEach(function(r) {
            var opt = document.createElement('option');
            opt.value = r.id;
            opt.textContent = r.route + ' — Anbieterkette ueber das lokale RoutingPanel';
            if (r.id === currentValue) opt.selected = true;
            panelGroup.appendChild(opt);
        });
        selectEl.appendChild(panelGroup);
    }
    // AENDERUNG [30.08.2026]: VPS-Panel als eigene Gruppe daneben
    if (_gatewayRoutes.length > 0) {
        var gwGroup = document.createElement('optgroup');
        gwGroup.label = 'RoutingPanel VPS (eigene Routen)';
        _gatewayRoutes.forEach(function(r) {
            var opt = document.createElement('option');
            opt.value = r.id;
            opt.textContent = r.route + ' — Anbieterkette ueber das VPS-Panel';
            if (r.id === currentValue) opt.selected = true;
            gwGroup.appendChild(opt);
        });
        selectEl.appendChild(gwGroup);
    }
    // Ein gespeichertes Modell, das in keiner Gruppe steht, ginge beim
    // naechsten Speichern still verloren — deshalb sichtbar nachtragen.
    // AENDERUNG [19.09.2026]: BH-41 — Wert escapen; eine Modell-ID mit '"'
    // warf sonst eine Ausnahme, und loadSettings brach ohne Meldung ab.
    if (currentValue && !selectEl.querySelector('option[value="' + CSS.escape(currentValue) + '"]')) {
        var fehlt = document.createElement('option');
        fehlt.value = currentValue;
        fehlt.textContent = currentValue + ' — EINGESTELLT, aber nicht verfuegbar';
        fehlt.selected = true;
        selectEl.appendChild(fehlt);
    }
}

function _renderFallbackList(allModels, customModels, selected) {
    var container = document.getElementById('settings-fallback-list');
    clearChildren(container);
    var combined = allModels.concat(customModels);
    combined.forEach(function(m) {
        var row = document.createElement('label');
        row.style.cssText = 'display:flex;align-items:center;gap:0.5rem;padding:0.3rem 0.25rem;font-size:0.85rem;cursor:pointer;';
        var cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.value = m.id;
        cb.checked = selected.indexOf(m.id) !== -1;
        var span = document.createElement('span');
        span.textContent = m.name + (m.free ? '' : ' ($)');
        var idSpan = document.createElement('span');
        idSpan.style.cssText = 'font-size:0.75rem;color:var(--light-roast);font-family:monospace;margin-left:auto;';
        idSpan.textContent = m.id;
        row.appendChild(cb);
        row.appendChild(span);
        row.appendChild(idSpan);
        container.appendChild(row);
    });
}

function _renderCustomModelsTable(customModels) {
    var tbody = document.getElementById('settings-custom-models-table');
    clearChildren(tbody);
    if (!customModels.length) {
        var tr = document.createElement('tr');
        var td = document.createElement('td');
        td.colSpan = 5;
        td.style.cssText = 'text-align:center;color:var(--light-roast);font-size:0.85rem;';
        td.textContent = 'Noch keine eigenen Modelle hinterlegt.';
        tr.appendChild(td);
        tbody.appendChild(tr);
        return;
    }
    customModels.forEach(function(m) {
        var tr = document.createElement('tr');
        var makeTd = function(text) { var td = document.createElement('td'); td.textContent = text; return td; };
        tr.appendChild(makeTd(m.name || ''));
        var idTd = document.createElement('td');
        idTd.style.cssText = 'font-size:0.78rem;font-family:monospace;';
        idTd.textContent = m.id;
        tr.appendChild(idTd);
        tr.appendChild(makeTd(Math.round((m.ctx || 131072) / 1000) + 'K'));
        var typeTd = document.createElement('td');
        var badge = document.createElement('span');
        badge.className = m.free ? 'badge badge-success' : 'badge';
        badge.style.fontSize = '0.7rem';
        badge.textContent = m.free ? 'Free' : 'Paid';
        typeTd.appendChild(badge);
        tr.appendChild(typeTd);
        var actionTd = document.createElement('td');
        var btn = document.createElement('button');
        btn.className = 'btn btn-secondary btn-sm';
        btn.style.cssText = 'font-size:0.75rem;padding:0.15rem 0.5rem;';
        btn.textContent = 'Entfernen';
        btn.onclick = (function(modelId) { return function() { removeCustomModel(modelId); }; })(m.id);
        actionTd.appendChild(btn);
        tr.appendChild(actionTd);
        tbody.appendChild(tr);
    });
}

async function loadSettings() {
    try {
        var data = await api('/api/settings');
        var settings = data.settings || {};
        var models = data.available_models || [];
        var customModels = data.custom_models || [];
        _currentCustomModels = customModels.slice();
        // AENDERUNG [26.08.2026]: Fehlenden Block von fehlendem Token trennen.
        // Root Cause: 'data.routingpanel || {}' machte aus einer Antwort OHNE
        // den Block eine Antwort MIT leerem Block — und die Statuszeile nannte
        // daraufhin die einzige Ursache, die sie kannte: "kein
        // ROUTINGPANEL_TOKEN in .env". Am 26.08.2026 stand der Token laengst
        // in der .env; der Server lief nur noch mit dem Stand von vor dem
        // Update und kannte die Funktion nicht. Die Meldung schickte damit in
        // die falsche Richtung — genau das, was CLAUDE.md mit "keine
        // versteckten Fallback-Werte" meint.
        var panelBekannt = Object.prototype.hasOwnProperty.call(data, 'routingpanel');
        var panel = data.routingpanel || {};
        _panelRoutes = panel.routen || [];
        // AENDERUNG [30.08.2026]: VPS-Panel — gleiche Trennung von
        // "Server kennt den Block nicht" und "Token fehlt" wie beim lokalen.
        var gatewayBekannt = Object.prototype.hasOwnProperty.call(data, 'gateway');
        var gateway = data.gateway || {};
        _gatewayRoutes = gateway.routen || [];

        var currentModel = settings.llm_model || '';
        var validationModel = settings.validation_model || '';
        var visionModel = settings.vision_model || '';
        var fallbackModels = Array.isArray(settings.fallback_models) ? settings.fallback_models : [];

        var gapFillModel = settings.gap_fill_model || '';

        _buildModelSelect(document.getElementById('settings-model-select'), models, customModels, currentModel, false);
        _buildModelSelect(document.getElementById('settings-validation-model-select'), models, customModels, validationModel, true);
        _buildModelSelect(document.getElementById('settings-gapfill-model-select'), models, customModels, gapFillModel, false);
        _buildModelSelect(document.getElementById('settings-vision-model-select'), models, customModels, visionModel, false);
        _renderFallbackList(models, customModels, fallbackModels);
        _renderCustomModelsTable(customModels);

        // API-Status
        var apiStatusEl = document.getElementById('settings-api-status');
        clearChildren(apiStatusEl);
        // AENDERUNG [25.08.2026]: F-44 des Fix-Plans — echte Zustaende statt
        // hartkodiertem ok:true. Der Tab meldete den OpenRouter-Key immer als
        // vorhanden; fehlte er, brach der Crawl sofort ab und die einzige
        // Pruefstelle hatte den Nutzer belogen.
        var keys = data.api_keys_set || {};
        var statusLines = [
            { label: 'OpenRouter API Key', ok: !!keys.openrouter_api_key,
              hint: keys.openrouter_api_key ? '(aus .env geladen)' : 'FEHLT in .env — Crawl nicht moeglich' },
            { label: 'Brave API Key', ok: !!keys.brave_api_key,
              hint: keys.brave_api_key ? '(aus .env geladen)' : 'nicht gesetzt — Domain-Suche eingeschraenkt' },
            { label: 'Exa API Key', ok: !!keys.exa_api_key,
              hint: keys.exa_api_key ? '(aus .env geladen)' : 'nicht gesetzt — Domain-Suche eingeschraenkt' },
            { label: 'Comtrade API Key', ok: !!keys.comtrade_api_key,
              hint: keys.comtrade_api_key ? '(aus .env geladen)' : 'nicht gesetzt — nur Preview-Endpoint' },
            { label: 'LlamaParse API Key', ok: !!keys.llama_cloud_api_key,
              hint: keys.llama_cloud_api_key ? '(aus .env geladen)' : 'nicht gesetzt — PDF-Stage 2 inaktiv' },
            { label: 'Extraktions-Modell', ok: !!currentModel, hint: currentModel || 'nicht gesetzt' },
            { label: 'Validierungs-Modell', ok: !!validationModel, hint: validationModel || '(wie Extraktion)' },
            { label: 'Vision-Modell', ok: !!visionModel, hint: visionModel || '(Standard: gemini-2.5-flash-lite)' },
            { label: 'RoutingPanel lokal', ok: panelBekannt && !!panel.konfiguriert && _panelRoutes.length > 0,
              hint: !panelBekannt
                  ? 'Server kennt die Anbieterauswahl noch nicht — Server-Neustart noetig'
                  : (!panel.konfiguriert
                      ? 'kein ROUTINGPANEL_TOKEN in .env — nicht waehlbar'
                      : (_panelRoutes.length
                          ? _panelRoutes.length + ' Route(n) unter ' + panel.url
                          : 'Token gesetzt, aber ' + panel.url + ' antwortet nicht')) },
            { label: 'RoutingPanel VPS', ok: gatewayBekannt && !!gateway.konfiguriert && _gatewayRoutes.length > 0,
              hint: !gatewayBekannt
                  ? 'Server kennt das VPS-Panel noch nicht — Server-Neustart noetig'
                  : (!gateway.konfiguriert
                      ? 'kein LLM_GATEWAY_TOKEN in .env — nicht waehlbar'
                      : (_gatewayRoutes.length
                          ? _gatewayRoutes.length + ' Route(n) unter ' + gateway.url
                          : 'Token gesetzt, aber ' + gateway.url + ' antwortet nicht')) },
        ];
        statusLines.forEach(function(s) {
            var p = document.createElement('p');
            p.style.marginBottom = '0.4rem';
            p.textContent = (s.ok ? '\u2705' : '\u274C') + ' ' + s.label + ': ' + s.hint;
            apiStatusEl.appendChild(p);
        });

        // Models overview table
        renderModelsTable(models, currentModel);

        // Clear result area
        clearChildren(document.getElementById('settings-model-result'));

        // AENDERUNG 10.03.2026: Matching-Gewichte laden
        loadMatchWeights();

    } catch (e) { /* api() zeigt Toast */ }
}

function renderModelsTable(models, currentModel) {
    var tbody = document.getElementById('settings-models-table');
    clearChildren(tbody);
    models.forEach(function(m) {
        var tr = document.createElement('tr');
        if (m.id === currentModel) tr.style.background = 'rgba(22,163,74,0.06)';

        var td1 = document.createElement('td');
        td1.style.fontWeight = '500';
        td1.textContent = m.name;

        var td2 = document.createElement('td');
        td2.style.fontSize = '0.8rem';
        td2.style.fontFamily = "'JetBrains Mono', monospace";
        td2.textContent = m.id;

        var td3 = document.createElement('td');
        td3.textContent = Math.round(m.ctx / 1000) + 'K';

        var td4 = document.createElement('td');
        if (m.free) {
            var badge = document.createElement('span');
            badge.className = 'badge badge-success';
            badge.style.fontSize = '0.7rem';
            badge.textContent = 'Free';
            td4.appendChild(badge);
        } else {
            var badge2 = document.createElement('span');
            badge2.className = 'badge';
            badge2.style.fontSize = '0.7rem';
            badge2.style.background = 'rgba(234,179,8,0.15)';
            badge2.style.color = '#a16207';
            badge2.textContent = 'Paid';
            td4.appendChild(badge2);
        }

        var td5 = document.createElement('td');
        if (m.id === currentModel) {
            var activeBadge = document.createElement('span');
            activeBadge.className = 'badge badge-success';
            activeBadge.style.fontSize = '0.7rem';
            activeBadge.textContent = 'Aktiv';
            td5.appendChild(activeBadge);
        } else {
            var btn = document.createElement('button');
            btn.className = 'btn btn-secondary btn-sm';
            btn.style.fontSize = '0.75rem';
            btn.style.padding = '0.15rem 0.5rem';
            btn.textContent = 'Waehlen';
            btn.onclick = (function(modelId) {
                return function() { selectModelFromTable(modelId); };
            })(m.id);
            td5.appendChild(btn);
        }

        tr.appendChild(td1); tr.appendChild(td2); tr.appendChild(td3);
        tr.appendChild(td4); tr.appendChild(td5);
        tbody.appendChild(tr);
    });
}

function selectModelFromTable(modelId) {
    document.getElementById('settings-model-select').value = modelId;
    saveModelSetting();
}

async function saveModelSetting() {
    var model = document.getElementById('settings-model-select').value;
    if (!model) { toast('Kein Modell ausgewaehlt.', 'error'); return; }
    showLoading();
    try {
        var result = await api('/api/settings', { method: 'POST', body: JSON.stringify({ llm_model: model }) });
        toast(result.message || 'Extraktions-Modell gespeichert.', 'success');
        loadSettings();
    } catch (e) { /* api() zeigt Toast */ } finally { hideLoading(); }
}

async function saveValidationModel() {
    var model = document.getElementById('settings-validation-model-select').value;
    showLoading();
    try {
        var result = await api('/api/settings', { method: 'POST', body: JSON.stringify({ validation_model: model }) });
        toast(model ? 'Validierungs-Modell gespeichert: ' + model : 'Validierungs-Modell zurueckgesetzt (nutzt Extraktions-Modell).', 'success');
        loadSettings();
    } catch (e) { /* api() zeigt Toast */ } finally { hideLoading(); }
}

async function saveGapFillModel() {
    var model = document.getElementById('settings-gapfill-model-select').value;
    if (!model) { toast('Kein Gap-Fill-Modell ausgewaehlt.', 'error'); return; }
    showLoading();
    try {
        var result = await api('/api/settings', { method: 'POST', body: JSON.stringify({ gap_fill_model: model }) });
        toast('Gap-Fill-Modell gespeichert: ' + model, 'success');
        loadSettings();
    } catch (e) { /* api() zeigt Toast */ } finally { hideLoading(); }
}

async function saveVisionModel() {
    var model = document.getElementById('settings-vision-model-select').value;
    if (!model) { toast('Kein Vision-Modell ausgewaehlt.', 'error'); return; }
    showLoading();
    try {
        var result = await api('/api/settings', { method: 'POST', body: JSON.stringify({ vision_model: model }) });
        toast('Vision-Modell gespeichert: ' + model, 'success');
        loadSettings();
    } catch (e) { /* api() zeigt Toast */ } finally { hideLoading(); }
}

async function loadPdfStages() {
    var el = document.getElementById('pdf-stages-status');
    if (!el) return;
    try {
        var data = await api('/api/settings/pdf-stages');
        var stages = [
            { label: 'Stage 1: pdfplumber (lokal, kostenlos)', active: data.stage1_pdfplumber },
            { label: 'Stage 2: LlamaParse' + (data.stage2_key_set ? '' : ' (LLAMA_CLOUD_API_KEY fehlt)'), active: data.stage2_llamaparse },
            { label: 'Stage 3: Vision-LLM', active: data.stage3_vision },
        ];
        clearChildren(el);
        stages.forEach(function(s) {
            var row = document.createElement('div');
            row.style.cssText = 'display:flex;align-items:center;gap:0.5rem;';
            var badge = document.createElement('span');
            badge.className = s.active ? 'badge badge-success' : 'badge badge-warning';
            badge.textContent = s.active ? 'aktiv' : 'inaktiv';
            var label = document.createElement('span');
            label.style.fontSize = '0.88rem';
            label.textContent = s.label;
            row.appendChild(badge);
            row.appendChild(label);
            el.appendChild(row);
        });
    } catch(e) { /* api() zeigt Toast */ }
}

async function saveFallbackModels() {
    var container = document.getElementById('settings-fallback-list');
    var checked = Array.from(container.querySelectorAll('input[type=checkbox]:checked')).map(function(cb) { return cb.value; });
    showLoading();
    try {
        await api('/api/settings', { method: 'POST', body: JSON.stringify({ fallback_models: checked }) });
        toast(checked.length ? checked.length + ' Fallback-Modelle gespeichert.' : 'Fallback-Liste geleert (nutzt automatisch alle freien Modelle).', 'success');
        loadSettings();
    } catch (e) { /* api() zeigt Toast */ } finally { hideLoading(); }
}

function clearFallbackModels() {
    document.getElementById('settings-fallback-list').querySelectorAll('input[type=checkbox]').forEach(function(cb) { cb.checked = false; });
}

async function addCustomModel() {
    var id = document.getElementById('custom-model-id').value.trim();
    var name = document.getElementById('custom-model-name').value.trim();
    var ctx = parseInt(document.getElementById('custom-model-ctx').value) || 131072;
    var free = document.getElementById('custom-model-free').checked;
    if (!id || !name) { toast('Model-ID und Anzeigename sind Pflichtfelder.', 'error'); return; }
    if (_currentCustomModels.some(function(m) { return m.id === id; })) {
        toast('Dieses Modell ist bereits in der Liste.', 'error'); return;
    }
    var updated = _currentCustomModels.concat([{ id: id, name: name, ctx: ctx, free: free }]);
    showLoading();
    try {
        await api('/api/settings', { method: 'POST', body: JSON.stringify({ custom_models: updated }) });
        toast('Modell hinzugefuegt: ' + name, 'success');
        document.getElementById('custom-model-id').value = '';
        document.getElementById('custom-model-name').value = '';
        document.getElementById('custom-model-ctx').value = '131072';
        document.getElementById('custom-model-free').checked = false;
        loadSettings();
    } catch (e) { /* api() zeigt Toast */ } finally { hideLoading(); }
}

async function removeCustomModel(modelId) {
    var updated = _currentCustomModels.filter(function(m) { return m.id !== modelId; });
    showLoading();
    try {
        await api('/api/settings', { method: 'POST', body: JSON.stringify({ custom_models: updated }) });
        toast('Modell entfernt.', 'success');
        loadSettings();
    } catch (e) { /* api() zeigt Toast */ } finally { hideLoading(); }
}

async function testModelConnection() {
    var resultEl = document.getElementById('settings-model-result');
    clearChildren(resultEl);
    var loadingP = document.createElement('p');
    loadingP.style.color = 'var(--light-roast)';
    loadingP.textContent = '\u23F3 Teste Verbindung...';
    resultEl.appendChild(loadingP);

    try {
        var data = await api('/api/settings/test-model', { method: 'POST' });
        clearChildren(resultEl);

        var p = document.createElement('p');
        if (data.success) {
            p.style.color = '#16a34a';
            p.textContent = '\u2705 Verbindung OK! Modell: ' + (data.model || '') + ' — Antwort: "' + (data.reply || '') + '"';
        } else {
            p.style.color = '#dc2626';
            p.textContent = '\u274C Fehler: ' + (data.error || 'Unbekannt');
        }
        resultEl.appendChild(p);
    } catch (e) {
        clearChildren(resultEl);
        var pe = document.createElement('p');
        pe.style.color = '#dc2626';
        pe.textContent = '\u274C Fehler: ' + e.message;
        resultEl.appendChild(pe);
    }
}


// AENDERUNG [26.08.2026]: Live-Abgleich des Modellkatalogs.
// Am 26.08.2026 existierten elf der neunzehn angebotenen Modelle bei
// OpenRouter nicht mehr. Wer eines davon waehlte, bekam keinen Hinweis — jeder
// folgende Aufruf scheiterte still. Dieser Knopf macht den Zustand sichtbar.
async function checkModelCatalog() {
    try {
        var d = await api('/api/settings/models/check');
        var zeilen = [];
        if (d.nicht_mehr_vorhanden.length) {
            zeilen.push('Nicht mehr bei OpenRouter: ' + d.nicht_mehr_vorhanden.join(', '));
        }
        (d.abweichende_angaben || []).forEach(function(a) {
            zeilen.push(a.id + ': Katalog sagt free=' + a.katalog
                        + ', OpenRouter sagt ' + a.openrouter);
        });
        Object.keys(d.eingestellte_modelle || {}).forEach(function(k) {
            var e = d.eingestellte_modelle[k];
            if (!e.vorhanden) {
                zeilen.push('EINGESTELLT, ABER NICHT VORHANDEN — ' + k + ': '
                            + e.modell + ' (' + (e.anbieter || 'openrouter') + ')');
            }
        });
        if (d.alles_in_ordnung) {
            var panelHinweis = (d.routingpanel_routen || []).length
                ? ' RoutingPanel-Routen: ' + d.routingpanel_routen.join(', ') + '.'
                : '';
            if ((d.gateway_routen || []).length) {
                panelHinweis += ' VPS-Routen: ' + d.gateway_routen.join(', ') + '.';
            }
            toast('Alle ' + d.katalog_gesamt + ' Modelle im Katalog und alle '
                  + 'eingestellten Modelle sind verfuegbar.' + panelHinweis, 'success');
        } else {
            toast(zeilen.join(' | '), 'error');
        }
    } catch (e) { /* api() zeigt bereits einen Toast */ }
}
