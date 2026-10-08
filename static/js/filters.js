/* ═══════════════════════════════════════════════════════════════════
   CSCTS — Spaltenfilter fuer alle Tabellen
   Wiederverwendbare Filter-Logik mit Multiselect-Dropdown.

   Abhaengigkeiten: keine (standalone, vor app.js laden)
   Nutzung: attachFilterHandlers(tableEl, data, colKeys, renderBodyFn, opts)
   ═══════════════════════════════════════════════════════════════════ */

// AENDERUNG 10.03.2026: Spaltenfilter-System als Single Source of Truth

var filterOriginalData = {};
var filterState = {};

// Spalten die NIE einen Filter bekommen (numerisch, IDs, Aktionen)
var FILTER_SKIP_PATTERNS = [
    'id', 'volume_kg', 'volume_sacks', 'price_fob', 'match_score',
    'roaster_lot_id', 'importer_lot_id', 'processed', 'parsed',
];

/**
 * Prueft ob eine Spalte filterbar ist (Text-Spalte).
 */
function _isFilterableCol(colKey, opts) {
    if (!colKey) return false;
    if (FILTER_SKIP_PATTERNS.indexOf(colKey) >= 0) return false;
    if (opts && opts.excludeCols && opts.excludeCols.indexOf(colKey) >= 0) return false;
    return true;
}

/**
 * Kleines Funnel-SVG-Icon als DOM-Element (sicherer DOM-Aufbau).
 */
function _createFilterIcon() {
    var btn = document.createElement('span');
    btn.className = 'col-filter-icon';
    btn.title = 'Filtern';
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('width', '12');
    svg.setAttribute('height', '12');
    svg.setAttribute('viewBox', '0 0 16 16');
    svg.setAttribute('fill', 'currentColor');
    var path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', 'M1.5 1.5h13l-5 6v5l-3 2v-7z');
    svg.appendChild(path);
    btn.appendChild(svg);
    return btn;
}

/**
 * Schliesst alle offenen Filter-Dropdowns.
 */
function _closeAllFilterDropdowns() {
    document.querySelectorAll('.col-filter-dropdown').forEach(function(d) { d.remove(); });
    document.querySelectorAll('.col-filter-overlay').forEach(function(o) { o.remove(); });
}

/**
 * Sammelt alle einzigartigen Werte fuer eine Spalte.
 */
function _getUniqueValues(data, colKey) {
    // AENDERUNG [25.08.2026]: F-42 des Fix-Plans — Set statt Objektliteral.
    // Root Cause: Ein Objekt als Menge erbt von Object.prototype. Werte wie
    // 'constructor', 'toString' oder 'hasOwnProperty' sind darueber bereits
    // "wahr" und wurden aus der Filterliste verschluckt; '__proto__' laesst
    // sich gar nicht als Schluessel setzen.
    var seen = new Set();
    var values = [];
    data.forEach(function(row) {
        var val = row[colKey];
        var display = (val === null || val === undefined || val === '') ? '(Leer)' : String(val);
        if (!seen.has(display)) {
            seen.add(display);
            values.push(display);
        }
    });
    values.sort(function(a, b) {
        if (a === '(Leer)') return 1;
        if (b === '(Leer)') return -1;
        return a.toLowerCase().localeCompare(b.toLowerCase());
    });
    return values;
}

/**
 * Wendet alle aktiven Filter (AND) auf die Originaldaten an und ruft renderFn auf.
 */
function _applyFilters(tableId, tableEl, renderFn) {
    var original = filterOriginalData[tableId];
    if (!original) return;

    var state = filterState[tableId] || {};
    var activeFilters = {};
    Object.keys(state).forEach(function(colKey) {
        var allValues = _getUniqueValues(original, colKey);
        // Nur aktiv wenn nicht alle ausgewaehlt
        if (state[colKey].size < allValues.length) {
            activeFilters[colKey] = state[colKey];
        }
    });

    var filtered;
    if (Object.keys(activeFilters).length === 0) {
        filtered = original.slice();
    } else {
        filtered = original.filter(function(row) {
            return Object.keys(activeFilters).every(function(colKey) {
                var val = row[colKey];
                var display = (val === null || val === undefined || val === '') ? '(Leer)' : String(val);
                return activeFilters[colKey].has(display);
            });
        });
    }

    // AENDERUNG [19.09.2026]: BH-40 — aktive Sortierung auf das
    // Filterergebnis anwenden, statt die Originalreihenfolge zu zeigen.
    if (tableEl._sortAktiv) {
        filtered = filtered.slice().sort(
            sortVergleich(tableEl._sortAktiv.key, tableEl._sortAktiv.asc));
    }

    // Sort-System updaten
    if (tableEl._sortData) {
        tableEl._sortData.length = 0;
        filtered.forEach(function(r) { tableEl._sortData.push(r); });
    }

    renderFn(filtered);
    _updateFilterIcons(tableId, tableEl);
}

/**
 * Aktualisiert die Icon-Farben (aktiv/inaktiv).
 */
function _updateFilterIcons(tableId, tableEl) {
    var state = filterState[tableId] || {};
    var original = filterOriginalData[tableId] || [];
    var thead = tableEl.querySelector('thead');
    if (!thead) return;

    thead.querySelectorAll('.col-filter-icon').forEach(function(icon) {
        var colKey = icon.dataset.colKey;
        if (!colKey || !state[colKey]) {
            icon.classList.remove('active');
            return;
        }
        var allValues = _getUniqueValues(original, colKey);
        icon.classList.toggle('active', state[colKey].size < allValues.length);
    });
}

/**
 * Erstellt und zeigt das Filter-Dropdown fuer eine Spalte.
 */
function _openFilterDropdown(tableId, tableEl, colKey, iconEl, renderFn) {
    _closeAllFilterDropdowns();

    var original = filterOriginalData[tableId] || [];
    var allValues = _getUniqueValues(original, colKey);
    var currentState = filterState[tableId][colKey] || new Set(allValues);

    // Overlay zum Schliessen
    var overlay = document.createElement('div');
    overlay.className = 'col-filter-overlay';
    overlay.addEventListener('click', function() { _closeAllFilterDropdowns(); });
    document.body.appendChild(overlay);

    // Dropdown Container
    var dropdown = document.createElement('div');
    dropdown.className = 'col-filter-dropdown';

    // Position relativ zum Icon
    var rect = iconEl.getBoundingClientRect();
    dropdown.style.top = (rect.bottom + 4) + 'px';
    dropdown.style.left = Math.max(4, rect.left - 100) + 'px';

    // -- Suchfeld --
    var searchInput = document.createElement('input');
    searchInput.type = 'text';
    searchInput.className = 'col-filter-search';
    searchInput.placeholder = 'Suchen...';
    dropdown.appendChild(searchInput);

    // -- "Alle" Checkbox --
    var allLabel = document.createElement('label');
    allLabel.className = 'col-filter-option col-filter-all';
    var allCb = document.createElement('input');
    allCb.type = 'checkbox';
    allCb.checked = currentState.size === allValues.length;
    var allText = document.createElement('span');
    allText.textContent = 'Alle auswaehlen';
    allText.style.fontWeight = '600';
    allLabel.appendChild(allCb);
    allLabel.appendChild(allText);
    dropdown.appendChild(allLabel);

    // -- Scrollbarer Optionsbereich --
    var optionsWrap = document.createElement('div');
    optionsWrap.className = 'col-filter-options';

    var checkboxes = [];
    allValues.forEach(function(val) {
        var label = document.createElement('label');
        label.className = 'col-filter-option';
        label.dataset.searchVal = val.toLowerCase();
        var cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = currentState.has(val);
        cb.dataset.val = val;
        var span = document.createElement('span');
        span.textContent = val;
        label.appendChild(cb);
        label.appendChild(span);
        optionsWrap.appendChild(label);
        checkboxes.push({ cb: cb, label: label, val: val });
    });
    dropdown.appendChild(optionsWrap);

    // "Alle"-Checkbox Logik
    allCb.addEventListener('change', function() {
        var visible = checkboxes.filter(function(c) { return c.label.style.display !== 'none'; });
        visible.forEach(function(c) { c.cb.checked = allCb.checked; });
    });

    // Sync "Alle"-Checkbox wenn einzelne geaendert werden
    function syncAllCheckbox() {
        var visible = checkboxes.filter(function(c) { return c.label.style.display !== 'none'; });
        var allChecked = visible.length > 0 && visible.every(function(c) { return c.cb.checked; });
        allCb.checked = allChecked;
    }
    checkboxes.forEach(function(c) {
        c.cb.addEventListener('change', syncAllCheckbox);
    });

    // Suchfeld Live-Filter
    searchInput.addEventListener('input', function() {
        var q = searchInput.value.toLowerCase();
        checkboxes.forEach(function(c) {
            c.label.style.display = (!q || c.label.dataset.searchVal.indexOf(q) >= 0) ? '' : 'none';
        });
        syncAllCheckbox();
    });

    // -- Footer --
    var footer = document.createElement('div');
    footer.className = 'col-filter-footer';

    var applyBtn = document.createElement('button');
    applyBtn.className = 'btn btn-sm';
    applyBtn.style.cssText = 'background:var(--amber);color:#fff;border:none;padding:0.3rem 0.8rem;border-radius:6px;cursor:pointer;font-size:0.8rem;';
    applyBtn.textContent = 'Anwenden';
    applyBtn.addEventListener('click', function() {
        var selected = new Set();
        checkboxes.forEach(function(c) {
            if (c.cb.checked) selected.add(c.val);
        });
        filterState[tableId][colKey] = selected;
        _closeAllFilterDropdowns();
        _applyFilters(tableId, tableEl, renderFn);
    });

    var resetLink = document.createElement('a');
    resetLink.href = '#';
    resetLink.style.cssText = 'font-size:0.8rem;color:var(--light-roast);text-decoration:underline;cursor:pointer;';
    resetLink.textContent = 'Zuruecksetzen';
    resetLink.addEventListener('click', function(e) {
        e.preventDefault();
        filterState[tableId][colKey] = new Set(allValues);
        _closeAllFilterDropdowns();
        _applyFilters(tableId, tableEl, renderFn);
    });

    footer.appendChild(resetLink);
    footer.appendChild(applyBtn);
    dropdown.appendChild(footer);

    document.body.appendChild(dropdown);

    // Sicherstellen dass Dropdown im Viewport bleibt
    var dropRect = dropdown.getBoundingClientRect();
    if (dropRect.right > window.innerWidth - 8) {
        dropdown.style.left = Math.max(4, window.innerWidth - dropRect.width - 8) + 'px';
    }
    if (dropRect.bottom > window.innerHeight - 8) {
        dropdown.style.top = (rect.top - dropRect.height - 4) + 'px';
    }

    searchInput.focus();
}

/**
 * Haupt-Funktion: Filter-Icons und Logik an eine Tabelle haengen.
 * Analog zu attachSortHandlers — nach Sort aufrufen.
 *
 * @param {HTMLTableElement} tableEl - Die Tabelle
 * @param {Array} data - Datensaetze (werden intern kopiert)
 * @param {Array} colKeys - Spalten-Keys, null = ueberspringen
 * @param {Function} renderBodyFn - Render-Callback (wie bei Sort)
 * @param {Object} [opts] - { excludeCols: [...] }
 */
function attachFilterHandlers(tableEl, data, colKeys, renderBodyFn, opts) {
    var tableId = tableEl.id || ('filter-' + Math.random().toString(36).substr(2, 9));
    if (!tableEl.id) tableEl.id = tableId;

    // Originaldaten sichern (tiefe Kopie der Referenzen)
    filterOriginalData[tableId] = data.slice();

    // AENDERUNG [25.08.2026]: F-42 des Fix-Plans — Reapply-Callback am Element.
    // Root Cause: Sortierung und Filterung hielten zwei unabhaengige Kopien
    // des Originalzustands und wussten nichts voneinander. Im Tristate-Modus
    // (Trade-Coverage-Tabelle) stellte der dritte Sortier-Klick
    // tableEl._sortOriginal wieder her — den UNGEFILTERTEN Stand. Die Tabelle
    // zeigte wieder alle Zeilen, die Filter-Symbole blieben aber als aktiv
    // markiert: der Nutzer glaubte, einen Ausschnitt zu sehen, sah aber alles.
    tableEl._reapplyFilters = function() { _applyFilters(tableId, tableEl, renderBodyFn); };

    // Filter-State initialisieren (alle ausgewaehlt)
    filterState[tableId] = {};
    colKeys.forEach(function(colKey) {
        if (!_isFilterableCol(colKey, opts)) return;
        var allValues = _getUniqueValues(data, colKey);
        filterState[tableId][colKey] = new Set(allValues);
    });

    var thead = tableEl.querySelector('thead');
    if (!thead) return;

    // Alte Filter-Icons entfernen (bei Re-Attach)
    thead.querySelectorAll('.col-filter-icon').forEach(function(icon) { icon.remove(); });

    // Filter-Icons in die Header-Zellen einfuegen
    var ths = thead.querySelectorAll('th');
    ths.forEach(function(th, i) {
        if (i >= colKeys.length) return;
        var colKey = colKeys[i];
        if (!_isFilterableCol(colKey, opts)) return;

        var icon = _createFilterIcon();
        icon.dataset.colKey = colKey;
        icon.addEventListener('click', function(e) {
            e.stopPropagation(); // Sort nicht ausloesen
            _openFilterDropdown(tableId, tableEl, colKey, icon, renderBodyFn);
        });
        th.style.position = 'relative';
        th.appendChild(icon);
    });
}
