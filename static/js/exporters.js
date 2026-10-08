/* ═══════════════════════════════════════════════════════════════════
   CSCTS — Exporter Mapping CRUD
   Depends on: app.js (clearChildren, toast, showLoading, hideLoading, api)
   ═══════════════════════════════════════════════════════════════════ */
// AENDERUNG 10.03.2026: Neue Datei — Exporter-Mapping-Verwaltung

async function loadExporterMappings() {
    try {
        var rows = await api('/api/exporter-mappings');
        var tbody = document.getElementById('exporter-mappings-table');
        clearChildren(tbody);

        if (!rows.length) {
            var tr = document.createElement('tr');
            var td = document.createElement('td');
            td.colSpan = 6;
            td.style.textAlign = 'center';
            td.style.color = 'var(--light-roast)';
            td.textContent = 'Keine Mappings vorhanden. Fuegen Sie ein neues Mapping hinzu.';
            tr.appendChild(td);
            tbody.appendChild(tr);
            return;
        }

        rows.forEach(function(r) {
            var tr = document.createElement('tr');

            var td1 = document.createElement('td');
            td1.style.fontWeight = '500';
            td1.textContent = r.subsidiary_name || '';

            var td2 = document.createElement('td');
            var parentBadge = document.createElement('span');
            parentBadge.className = 'badge badge-success';
            parentBadge.textContent = r.parent_importer || '';
            td2.appendChild(parentBadge);

            var td3 = document.createElement('td');
            td3.style.fontSize = '0.8rem';
            td3.style.color = 'var(--light-roast)';
            td3.textContent = r.alias_brands || '';

            var td4 = document.createElement('td');
            td4.textContent = r.country || '';

            var td5 = document.createElement('td');
            td5.style.fontSize = '0.78rem';
            td5.style.color = 'var(--light-roast)';
            td5.textContent = r.notes || '';

            var td6 = document.createElement('td');
            var editBtn = document.createElement('button');
            editBtn.className = 'btn-icon';
            editBtn.title = 'Bearbeiten';
            editBtn.textContent = '\u270E';
            editBtn.onclick = (function(row) {
                return function() { editExporterMapping(row); };
            })(r);

            var delBtn = document.createElement('button');
            delBtn.className = 'btn-icon';
            delBtn.title = 'Loeschen';
            delBtn.textContent = '\u2715';
            delBtn.style.marginLeft = '0.3rem';
            delBtn.onclick = (function(id) {
                return function() { deleteExporterMapping(id); };
            })(r.id);

            td6.appendChild(editBtn);
            td6.appendChild(delBtn);

            tr.appendChild(td1); tr.appendChild(td2); tr.appendChild(td3);
            tr.appendChild(td4); tr.appendChild(td5); tr.appendChild(td6);
            tbody.appendChild(tr);
        });
    } catch (e) { /* api() zeigt Toast */ }
}

function showExporterForm() {
    document.getElementById('exporter-form-container').style.display = 'block';
    document.getElementById('exp-subsidiary').focus();
}

function hideExporterForm() {
    document.getElementById('exporter-form-container').style.display = 'none';
    document.getElementById('exp-subsidiary').value = '';
    document.getElementById('exp-parent').value = '';
    document.getElementById('exp-aliases').value = '';
    document.getElementById('exp-country').value = '';
    document.getElementById('exp-notes').value = '';
    document.getElementById('exp-edit-id').value = '';
}

function editExporterMapping(row) {
    showExporterForm();
    document.getElementById('exp-edit-id').value = row.id;
    document.getElementById('exp-subsidiary').value = row.subsidiary_name || '';
    document.getElementById('exp-parent').value = row.parent_importer || '';
    document.getElementById('exp-aliases').value = row.alias_brands || '';
    document.getElementById('exp-country').value = row.country || '';
    document.getElementById('exp-notes').value = row.notes || '';
}

async function saveExporterMapping() {
    var subsidiary = document.getElementById('exp-subsidiary').value.trim();
    var parent = document.getElementById('exp-parent').value.trim();
    if (!subsidiary || !parent) {
        toast('Tochter/Marke und Mutter-Importeur sind Pflichtfelder.', 'error');
        return;
    }

    var editId = document.getElementById('exp-edit-id').value;
    var payload = {
        subsidiary_name: subsidiary,
        parent_importer: parent,
        alias_brands: document.getElementById('exp-aliases').value.trim(),
        country: document.getElementById('exp-country').value.trim(),
        notes: document.getElementById('exp-notes').value.trim()
    };

    showLoading();
    try {
        if (editId) {
            await api('/api/exporter-mappings/' + editId, {
                method: 'PUT',
                body: JSON.stringify(payload)
            });
            toast('Mapping aktualisiert.', 'success');
        } else {
            await api('/api/exporter-mappings', {
                method: 'POST',
                body: JSON.stringify(payload)
            });
            toast('Mapping gespeichert.', 'success');
        }
        hideExporterForm();
        loadExporterMappings();
    } catch (e) { /* api() zeigt Toast */
    } finally {
        hideLoading();
    }
}

async function deleteExporterMapping(id) {
    if (!confirm('Mapping wirklich loeschen?')) return;
    showLoading();
    try {
        await api('/api/exporter-mappings/' + id, { method: 'DELETE' });
        toast('Mapping geloescht.', 'success');
        loadExporterMappings();
    } catch (e) { /* api() zeigt Toast */
    } finally {
        hideLoading();
    }
}
