'use strict';

const $ = id => document.getElementById(id);
const fields = ['source', 'target', 'mode', 'note'];
const labels = ['Source', 'Translation', 'Mode', 'Note'];
const pageSize = 50;
const previewSize = 25;
const collator = new Intl.Collator(undefined, {sensitivity: 'base', numeric: true});
const emptyTerm = {source: '', target: '', mode: 'inflectable', note: '', key: '', issue: 'Source and translation are required.'};
let library = [];
let languages = {};
let modes = [];
let current = null;
let draft = [];
let visible = [];
let selected = new Set();
let dirty = false;
let busy = false;
let page = 0;
let nameAction;
let preview;
let analysisTimer;
const pending = new Set();
const visibleIssues = new Map();

function node(tag, text) {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    return element;
}

function option(value, text = value) {
    return new Option(text, value);
}

function scope(entry) {
    return {name: entry.name, sourceLanguage: entry.sourceLanguage, targetLanguage: entry.targetLanguage};
}

function samePair(a, b) {
    return a.sourceLanguage === b.sourceLanguage && a.targetLanguage === b.targetLanguage;
}

function pairLabel(entry) {
    return (languages[entry.sourceLanguage] || entry.sourceLanguage) + ' → '
        + (languages[entry.targetLanguage] || entry.targetLanguage);
}

function termsPayload(rows) {
    return rows.map(({source, target, mode, note}) => ({source, target, mode, note}));
}

async function api(action, body) {
    const base = '/api/glossary-manager';
    const response = action ? await fetch(base + '/' + action, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
    }) : await fetch(base, {cache: 'no-store'});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || 'The glossary request failed (' + response.status + ').');
    return data;
}

function message(text, error = false) {
    $('status').textContent = text;
    $('status').classList.toggle('error', error);
}

async function task(work, dialog) {
    if (busy) return;
    busy = true;
    $('workspace').inert = true;
    const controls = dialog ? Array.from(dialog.querySelectorAll('button:enabled, input:enabled, select:enabled')) : [];
    for (const control of controls) control.disabled = true;
    const errorBox = dialog?.querySelector('.dialog-error');
    if (errorBox) errorBox.textContent = '';
    message('');
    try {
        await work();
    } catch (error) {
        if (errorBox && dialog.open) errorBox.textContent = error.message;
        else message(error.message, true);
    } finally {
        for (const control of controls) control.disabled = false;
        $('workspace').inert = false;
        busy = false;
    }
}

function canLeave() {
    return !dirty || confirm('Discard all unsaved changes in this glossary?');
}

function renderLibrary() {
    const items = library.map(entry => {
        const button = node('button');
        button.type = 'button';
        const active = current && samePair(current, entry) && current.name === entry.name;
        if (active) button.setAttribute('aria-current', 'true');
        const updated = entry.updated_at ? new Date(entry.updated_at.replace(' ', 'T') + 'Z') : null;
        const date = updated && !Number.isNaN(updated.getTime()) ? ' · ' + updated.toLocaleString() : '';
        button.append(node('strong', entry.name), node('small', pairLabel(entry) + ' · ' + entry.terms + ' terms' + date));
        button.onclick = () => {
            if (!active && canLeave()) task(async () => loadDraft(await api('open', scope(entry))));
        };
        const item = node('li');
        item.append(button);
        return item;
    });
    if (!items.length) items.push(node('li', 'No shared glossaries yet.'));
    $('library').replaceChildren(...items);
}

async function refreshLibrary() {
    const data = await api();
    library = data.glossaries;
    languages = data.languages;
    modes = data.modes;
    renderLibrary();
}

function resetFilters() {
    $('search').value = '';
    $('mode-filter').value = '';
    $('issue-filter').value = '';
    $('sort').value = 'source';
    page = 0;
}

function loadDraft(entry, reset = true) {
    clearTimeout(analysisTimer);
    pending.clear();
    current = entry;
    draft = entry ? entry.entries.map(row => ({...row})) : [];
    selected.clear();
    dirty = false;
    $('editor').hidden = !entry;
    $('welcome').hidden = Boolean(entry);
    if (entry) {
        $('glossary-title').textContent = entry.name;
        $('glossary-pair').textContent = pairLabel(entry);
        if (reset) resetFilters();
        renderTerms();
    }
    renderLibrary();
}

function groupBySource(rows) {
    const groups = new Map();
    for (const row of rows) {
        if (!row.key) continue;
        if (!groups.has(row.key)) groups.set(row.key, []);
        groups.get(row.key).push(row);
    }
    return groups;
}

function matchingIssues() {
    const issues = new Map();
    for (const group of groupBySource(draft).values()) {
        if (group.length > 1) {
            const different = group.some(row => row.target !== group[0].target);
            for (const row of group) issues.set(row, different ? 'Conflicting translations' : 'Duplicate source');
        }
    }
    return issues;
}

function updateIndicators(matches) {
    for (const [row, indicator] of visibleIssues) {
        indicator.textContent = [row.issue, matches.get(row)].filter(Boolean).join(' · ');
    }
    $('counts').textContent = draft.length + ' terms · ' + selected.size + ' selected · ' + matches.size
        + ' matching · ' + draft.filter(row => row.issue).length + ' invalid';
    const onPage = visible.filter(row => selected.has(row)).length;
    $('select-page').checked = visible.length > 0 && onPage === visible.length;
    $('select-page').indeterminate = onPage > 0 && onPage < visible.length;
    $('select-page').disabled = !visible.length;
    $('remove-selected').disabled = !selected.size;
    $('save').disabled = !dirty;
    $('discard').disabled = !dirty;
    $('draft-status').textContent = dirty ? 'Unsaved changes' : '';
}

function scheduleAnalysis(row) {
    dirty = true;
    pending.add(row);
    clearTimeout(analysisTimer);
    analysisTimer = setTimeout(async () => {
        const candidates = Array.from(pending);
        const snapshot = termsPayload(candidates);
        const glossary = current;
        pending.clear();
        try {
            const data = await api('analyze', {entries: snapshot});
            if (glossary !== current) return;
            candidates.forEach((candidate, index) => {
                if (fields.every(field => candidate[field] === snapshot[index][field])) {
                    candidate.key = data.entries[index].key;
                    candidate.issue = data.entries[index].issue;
                }
            });
            if ($('terms').contains(document.activeElement)) updateIndicators(matchingIssues());
            else renderTerms();
        } catch (error) {
            if (glossary === current) message(error.message, true);
        }
    }, 250);
    updateIndicators(matchingIssues());
}

function termRow(row) {
    const tr = node('tr');
    const checkbox = node('input');
    checkbox.type = 'checkbox';
    checkbox.setAttribute('aria-label', 'Select term' + (row.source ? ' ' + row.source : ''));
    checkbox.checked = selected.has(row);
    checkbox.onchange = () => {
        if (checkbox.checked) selected.add(row);
        else selected.delete(row);
        updateIndicators(matchingIssues());
    };
    const selection = node('td');
    selection.className = 'selection';
    selection.append(checkbox);
    tr.append(selection);
    fields.forEach((field, index) => {
        const cell = node('td');
        const control = node(field === 'mode' ? 'select' : 'input');
        if (field === 'mode') {
            if (!modes.includes(row.mode)) control.append(option(row.mode, row.mode || 'Invalid mode'));
            control.append(...modes.map(mode => option(mode)));
        }
        control.value = row[field];
        control.setAttribute('aria-label', labels[index] + (row.source ? ' for ' + row.source : ''));
        control.oninput = () => {
            row[field] = control.value;
            scheduleAnalysis(row);
        };
        if (field === 'source') {
            const issue = node('small');
            issue.className = 'row-issue';
            visibleIssues.set(row, issue);
            cell.append(control, issue);
        } else {
            cell.append(control);
        }
        tr.append(cell);
    });
    const remove = node('button', 'Delete');
    remove.type = 'button';
    remove.setAttribute('aria-label', 'Delete term' + (row.source ? ' ' + row.source : ''));
    remove.onclick = () => removeTerms(new Set([row]));
    const actions = node('td');
    actions.append(remove);
    tr.append(actions);
    return tr;
}

function renderTerms() {
    const search = $('search').value.trim().toLowerCase();
    const mode = $('mode-filter').value;
    const filter = $('issue-filter').value;
    const sort = $('sort').value;
    const descending = sort.startsWith('-');
    const sortField = descending ? sort.slice(1) : sort;
    const matches = matchingIssues();
    const filtered = draft.filter(row => (!mode || row.mode === mode)
        && (!search || ['source', 'target', 'note'].some(field => row[field].toLowerCase().includes(search)))
        && (!filter || (filter === 'matches' ? matches.has(row) : row.issue)));
    filtered.sort((a, b) => collator.compare(a[sortField], b[sortField]) * (descending ? -1 : 1));
    const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
    page = Math.min(page, pages - 1);
    visible = filtered.slice(page * pageSize, (page + 1) * pageSize);
    visibleIssues.clear();
    const rows = visible.map(termRow);
    if (!rows.length) {
        const cell = node('td', draft.length ? 'No terms match these filters.' : 'No terms in this glossary.');
        cell.colSpan = 6;
        rows.push(node('tr'));
        rows[0].append(cell);
    }
    $('terms').replaceChildren(...rows);
    $('page').textContent = (page + 1) + ' / ' + pages;
    $('previous').disabled = page === 0;
    $('next').disabled = page + 1 >= pages;
    updateIndicators(matches);
}

function removeTerms(rows) {
    draft = draft.filter(row => !rows.has(row));
    for (const row of rows) {
        selected.delete(row);
        pending.delete(row);
    }
    dirty = true;
    renderTerms();
}

function openNameDialog(action) {
    if (action === 'create' ? !canLeave() : dirty) {
        if (action !== 'create') message('Save or discard your draft before renaming or copying this glossary.', true);
        return;
    }
    nameAction = action;
    $('name-title').textContent = {create: 'New glossary', rename: 'Rename glossary', copy: 'Copy glossary'}[action];
    $('language-fields').hidden = action !== 'create';
    $('name').value = action === 'rename' ? current.name : '';
    $('name-dialog').querySelector('.dialog-error').textContent = '';
    $('name-dialog').showModal();
    $('name').focus();
    $('name').select();
}

function describeVariant(row) {
    const origin = row.origin || (row.line ? 'Line ' + row.line : 'Current glossary');
    const description = row.raw ?? [row.source || '(empty source)', row.target || '(empty translation)',
        row.mode || '(empty mode)', row.note].filter(Boolean).join(' · ');
    return origin + ' — ' + description + (row.issue ? ' · ' + row.issue : '');
}

async function openPreview(title, incoming) {
    if (!incoming.length) {
        if ($('merge-dialog').open) $('merge-dialog').close();
        message('The selected source contains no terms.');
        return;
    }
    const analyzed = await api('analyze', {entries: termsPayload(draft)});
    analyzed.entries.forEach(({key, issue}, index) => Object.assign(draft[index], {key, issue}));
    const invalid = incoming.filter(row => row.issue);
    const existing = groupBySource(draft);
    const groups = [...groupBySource(incoming.filter(row => !row.issue))].map(([key, additions]) => {
        const originals = existing.get(key) || [];
        return {key, originals, additions, variants: [...originals, ...additions], choice: null};
    });
    const conflicts = groups.filter(group => group.variants.length > 1);
    preview = {groups, conflicts, invalid, page: 0};
    $('preview-title').textContent = title;
    $('strategy').value = 'manual';
    $('preview-filter').value = '';
    $('skip-label').hidden = !invalid.length;
    $('skip-invalid').checked = false;
    renderPreview();
    if ($('merge-dialog').open) $('merge-dialog').close();
    $('preview-dialog').showModal();
}

function updatePreviewSummary() {
    const manual = $('strategy').value === 'manual';
    const unresolved = manual ? preview.conflicts.filter(group => group.choice === null).length : 0;
    $('preview-counts').textContent = preview.groups.reduce((count, group) => count + group.additions.length, 0)
        + ' valid incoming entries · ' + preview.conflicts.length + ' matching terms · ' + preview.invalid.length
        + ' invalid entries' + (unresolved ? ' · ' + unresolved + ' choices remaining' : '');
    $('apply-preview').disabled = !preview.groups.length || unresolved > 0
        || (preview.invalid.length > 0 && !$('skip-invalid').checked);
}

function renderPreview() {
    const filter = $('preview-filter').value;
    const strategy = $('strategy').value;
    const groups = filter === 'invalid' ? [] : filter === 'matches' ? preview.conflicts : preview.groups;
    const invalid = filter === 'matches' ? [] : preview.invalid;
    const entries = [...groups, ...invalid];
    const pages = Math.max(1, Math.ceil(entries.length / previewSize));
    const items = entries.slice(preview.page * previewSize, (preview.page + 1) * previewSize).map((entry, index) => {
        const item = node('li');
        item.className = 'preview-entry section';
        if (!entry.variants) {
            const detail = node('p', describeVariant(entry));
            detail.className = 'warning';
            item.append(detail);
        } else if (entry.variants.length === 1) {
            item.append(node('p', describeVariant(entry.variants[0])));
        } else {
            const group = node('fieldset');
            const different = entry.variants.some(row => row.target !== entry.variants[0].target);
            group.append(node('legend', entry.additions[0].source + ' — '
                + (different ? 'conflicting translations' : 'duplicate source')));
            entry.variants.forEach((row, choice) => {
                const label = node('label');
                const radio = node('input');
                radio.type = 'radio';
                radio.name = 'preview-choice-' + index;
                radio.disabled = strategy !== 'manual';
                radio.checked = chosen(entry, strategy) === row;
                radio.onchange = () => {
                    entry.choice = choice;
                    updatePreviewSummary();
                };
                label.append(radio, ' ' + describeVariant(row));
                group.append(label);
            });
            item.append(group);
        }
        return item;
    });
    $('preview-entries').replaceChildren(...items);
    $('preview-entries').scrollTop = 0;
    $('preview-page').textContent = (preview.page + 1) + ' / ' + pages;
    $('preview-previous').disabled = preview.page === 0;
    $('preview-next').disabled = preview.page + 1 >= pages;
    updatePreviewSummary();
}

function chosen(group, strategy) {
    if (group.variants.length === 1 || strategy === 'keep') return group.variants[0];
    if (strategy === 'replace') return group.additions.at(-1);
    return group.variants[group.choice];
}

function resolveDraft(rows, groups, strategy) {
    const updates = new Map(groups.map(group => {
        const {origin, line, ...term} = chosen(group, strategy);
        return [group.key, term];
    }));
    const existingKeys = new Set();
    const merged = [];
    for (const row of rows) {
        if (!updates.has(row.key)) merged.push(row);
        else if (!existingKeys.has(row.key)) {
            merged.push(updates.get(row.key));
            existingKeys.add(row.key);
        }
    }
    for (const [key, row] of updates) {
        if (!existingKeys.has(key)) merged.push(row);
    }
    return merged;
}

function applyPreview() {
    draft = resolveDraft(draft, preview.groups, $('strategy').value);
    selected.clear();
    dirty = true;
    $('preview-dialog').close();
    resetFilters();
    renderTerms();
    message('Preview applied. Save changes to update the shared glossary.');
}

function describeTheme() {
    const dark = document.documentElement.classList.contains('theme-dark');
    $('theme').title = dark ? 'Switch to light mode' : 'Switch to dark mode';
    $('theme').setAttribute('aria-label', $('theme').title);
}

$('theme').onclick = () => {
    const dark = document.documentElement.classList.toggle('theme-dark');
    try { localStorage.setItem('theme', dark ? 'dark' : 'light'); } catch (error) {}
    describeTheme();
};
describeTheme();

window.addEventListener('beforeunload', event => {
    if (dirty) {
        event.preventDefault();
        event.returnValue = '';
    }
});
for (const button of document.querySelectorAll('[data-close]')) {
    button.onclick = () => button.closest('dialog').close();
}
for (const dialog of document.querySelectorAll('dialog')) {
    dialog.addEventListener('cancel', event => { if (busy) event.preventDefault(); });
}
for (const action of ['create', 'rename', 'copy']) {
    $(action).onclick = () => openNameDialog(action);
}
$('name-form').onsubmit = event => {
    event.preventDefault();
    const name = $('name').value;
    const data = nameAction === 'create'
        ? {name, sourceLanguage: $('source-language').value, targetLanguage: $('target-language').value}
        : {...scope(current), newName: name, revision: current.revision};
    task(async () => {
        loadDraft(await api(nameAction, data));
        $('name-dialog').close();
        await refreshLibrary();
    }, $('name-dialog'));
};
$('reload').onclick = () => {
    if (canLeave()) task(async () => {
        loadDraft(await api('open', scope(current)), false);
        await refreshLibrary();
    });
};
$('save').onclick = () => task(async () => {
    loadDraft(await api('save', {...scope(current), revision: current.revision, entries: termsPayload(draft)}), false);
    await refreshLibrary();
    message('Shared glossary saved.');
});
$('discard').onclick = () => {
    if (canLeave()) loadDraft(current, false);
};
$('delete').onclick = () => {
    const detail = dirty ? ' Its unsaved edits will also be discarded.' : '';
    if (!confirm('Delete “' + current.name + '” and all its saved terms?' + detail)) return;
    task(async () => {
        await api('delete', {...scope(current), revision: current.revision});
        loadDraft(null);
        await refreshLibrary();
        message('Shared glossary deleted.');
    });
};
$('add').onclick = () => {
    draft.unshift({...emptyTerm});
    dirty = true;
    resetFilters();
    renderTerms();
    $('terms').querySelector('input:not([type=checkbox])')?.focus();
};
$('remove-selected').onclick = () => {
    if (confirm('Delete ' + selected.size + ' selected terms from the draft?')) removeTerms(selected);
};
$('select-page').onchange = () => {
    for (const row of visible) {
        if ($('select-page').checked) selected.add(row);
        else selected.delete(row);
    }
    renderTerms();
};
for (const filter of ['search', 'mode-filter', 'issue-filter', 'sort']) {
    $(filter).oninput = () => { page = 0; renderTerms(); };
}
$('previous').onclick = () => { page -= 1; renderTerms(); };
$('next').onclick = () => { page += 1; renderTerms(); };
$('import').onclick = () => $('file').click();
$('file').onchange = () => {
    const file = $('file').files[0];
    $('file').value = '';
    if (!file) return;
    task(async () => {
        const format = file.name.split('.').at(-1).toLowerCase();
        if (!['txt', 'tsv', 'csv'].includes(format)) throw new Error('Choose a TXT, TSV, or CSV file.');
        let content;
        try {
            content = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer());
        } catch (error) {
            throw new Error('Could not read the file. Save it as UTF-8 and try again.');
        }
        const data = await api('import', {content, format});
        await openPreview('Import preview', data.entries);
    });
};
$('export').onclick = () => task(async () => {
    const format = $('format').value;
    const data = await api('export', {...scope(current), format});
    const url = URL.createObjectURL(new Blob([data.content], {type: 'text/plain;charset=utf-8'}));
    const link = node('a');
    link.href = url;
    link.download = current.name + '.' + format;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    message('Saved glossary exported.');
});
$('merge').onclick = () => task(async () => {
    await refreshLibrary();
    const candidates = library.filter(entry => samePair(entry, current) && entry.name !== current.name);
    if (!candidates.length) {
        message('There are no other shared glossaries for this language pair.');
        return;
    }
    const options = candidates.map(entry => {
        const label = node('label');
        const checkbox = node('input');
        checkbox.type = 'checkbox';
        checkbox.value = entry.name;
        label.append(checkbox, ' ' + entry.name + ' · ' + entry.terms + ' terms');
        return label;
    });
    $('merge-sources').replaceChildren(node('legend', 'Source glossaries'), ...options);
    $('merge-dialog').querySelector('.dialog-error').textContent = '';
    $('merge-dialog').showModal();
});
$('merge-form').onsubmit = event => {
    event.preventDefault();
    const names = Array.from($('merge-sources').querySelectorAll('input:checked'), input => input.value);
    task(async () => {
        const data = await api('merge', {...scope(current), names});
        await openPreview('Merge preview', data.entries);
    }, $('merge-dialog'));
};
$('strategy').onchange = renderPreview;
$('preview-filter').onchange = () => { preview.page = 0; renderPreview(); };
$('preview-previous').onclick = () => { preview.page -= 1; renderPreview(); };
$('preview-next').onclick = () => { preview.page += 1; renderPreview(); };
$('skip-invalid').onchange = updatePreviewSummary;
$('apply-preview').onclick = applyPreview;

task(async () => {
    await refreshLibrary();
    for (const [code, name] of Object.entries(languages)) {
        $('source-language').add(option(code, name));
        $('target-language').add(option(code, name));
    }
    $('source-language').value = 'en';
    $('target-language').value = 'ru';
    $('mode-filter').append(...modes.map(mode => option(mode)));
});
