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
    if (text !== undefined) i18n.write(element, text);
    return element;
}

function option(value, text = value) {
    return i18n.option(value, text);
}

function scope(entry) {
    return {name: entry.name, sourceLanguage: entry.sourceLanguage, targetLanguage: entry.targetLanguage};
}

function samePair(a, b) {
    return a.sourceLanguage === b.sourceLanguage && a.targetLanguage === b.targetLanguage;
}

function pairLabel(entry) {
    return i18n.message('glossary.language_pair', {
        source: i18n.ui(languages[entry.sourceLanguage] || entry.sourceLanguage),
        target: i18n.ui(languages[entry.targetLanguage] || entry.targetLanguage),
    });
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
    if (!response.ok) throw new Error(data.error || i18n.t("glossary.the_glossary_request_failed", {status: response.status}));
    return data;
}

function message(text, error = false) {
    i18n.write($('status'), i18n.ui(text));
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
        if (errorBox && dialog.open) i18n.write(errorBox, i18n.ui(error.message));
        else message(error.message, true);
    } finally {
        for (const control of controls) control.disabled = false;
        $('workspace').inert = false;
        busy = false;
    }
}

function canLeave() {
    if (window.characterEditor && !window.characterEditor.mayLeave()) return false;
    return !dirty || confirm(i18n.t("glossary.discard_all_unsaved_changes_in_this"));
}

function renderLibrary() {
    const items = library.map(entry => {
        const button = node('button');
        button.type = 'button';
        const active = current && samePair(current, entry) && current.name === entry.name;
        if (active) button.setAttribute('aria-current', 'true');
        const updated = entry.updated_at ? new Date(entry.updated_at.replace(' ', 'T') + 'Z') : null;
        const date = updated && !Number.isNaN(updated.getTime()) ? ' · ' + updated.toLocaleString() : '';
        button.append(node('strong', entry.name), node('small', i18n.message("glossary.terms", {value1: pairLabel(entry), terms: entry.terms, date})));
        button.onclick = () => {
            if (!active && canLeave()) task(async () => loadDraft(await api('open', scope(entry))));
        };
        const item = node('li');
        item.append(button);
        return item;
    });
    if (!items.length) items.push(node('li', i18n.message("glossary.no_shared_glossaries_yet")));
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
        i18n.write($('glossary-pair'), pairLabel(entry));
        if (reset) resetFilters();
        renderTerms();
    }
    renderLibrary();
    window.characterEditor?.selectionChanged();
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
        i18n.write(indicator, i18n.join(i18n.ui(row.issue), row.issue && matches.has(row) ? ' · ' : '', i18n.ui(matches.get(row))));
    }
    i18n.write($('counts'), i18n.message("glossary.terms_selected_matching_invalid", {length: draft.length, size: selected.size, value3: matches.size, value4: draft.filter(row => row.issue).length}));
    const onPage = visible.filter(row => selected.has(row)).length;
    $('select-page').checked = visible.length > 0 && onPage === visible.length;
    $('select-page').indeterminate = onPage > 0 && onPage < visible.length;
    $('select-page').disabled = !visible.length;
    $('remove-selected').disabled = !selected.size;
    $('save').disabled = !dirty;
    $('discard').disabled = !dirty;
    i18n.write($('draft-status'), dirty ? i18n.message("home.unsaved_changes") : '');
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
    i18n.write(checkbox, i18n.message("glossary.select_term", {value1: row.source ? ' ' + row.source : ''}), "aria-label");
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
            if (!modes.includes(row.mode)) control.append(option(row.mode, row.mode || i18n.message("glossary.invalid_mode")));
            control.append(...modes.map(mode => option(mode)));
        }
        control.value = row[field];
        if (field !== 'mode') control.dir = 'auto';
        const label = i18n.ui(labels[index]);
        i18n.write(control, row.source ? i18n.message('glossary.field_for_term', {label, source: row.source}) : label, 'aria-label');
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
    const remove = node('button', i18n.message("home.delete"));
    remove.type = 'button';
    i18n.write(remove, i18n.message("glossary.delete_term", {value1: row.source ? ' ' + row.source : ''}), "aria-label");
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
        const cell = node('td', draft.length ? i18n.message("glossary.no_terms_match_these_filters") : i18n.message("glossary.no_terms_in_this_glossary"));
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
        if (action !== 'create') message(i18n.message("glossary.save_or_discard_your_draft_before"), true);
        return;
    }
    nameAction = action;
    $('char-copy-label').hidden = action !== 'copy';
    $('char-copy').checked = false;
    i18n.write($('name-title'), i18n.ui({create: 'New glossary', rename: 'Rename glossary', copy: 'Copy glossary'}[action]));
    $('language-fields').hidden = action !== 'create';
    $('name').value = action === 'rename' ? current.name : '';
    $('name-dialog').querySelector('.dialog-error').textContent = '';
    $('name-dialog').showModal();
    $('name').focus();
    $('name').select();
}

function describeVariant(row) {
    const origin = row.origin || (row.line ? i18n.message('glossary.import_line', {line: row.line}) : i18n.ui('Current glossary'));
    const description = row.raw ?? i18n.join(
        row.source || i18n.ui('(empty source)'), ' · ', row.target || i18n.ui('(empty translation)'),
        ' · ', row.mode || i18n.ui('(empty mode)'), row.note ? ' · ' + row.note : '',
    );
    return i18n.join(origin, ' — ', description, row.issue ? ' · ' : '', i18n.ui(row.issue));
}

async function openPreview(title, incoming) {
    if (!incoming.length) {
        if ($('merge-dialog').open) $('merge-dialog').close();
        message(i18n.message("glossary.the_selected_source_contains_no_terms"));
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
    i18n.write($('preview-title'), i18n.ui(title));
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
    i18n.write($('preview-counts'), i18n.message("glossary.valid_incoming_entries_matching_terms_invalid", {value1: preview.groups.reduce((count, group) => count + group.additions.length, 0), length: preview.conflicts.length, value3: preview.invalid.length, value4: unresolved ? i18n.message("glossary.choices_remaining", {unresolved}) : ''}));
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
            group.append(node('legend', i18n.join(entry.additions[0].source, ' — ',
                i18n.ui(different ? 'Conflicting translations' : 'Duplicate source'))));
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
                label.append(radio, ' ', node('span', describeVariant(row)));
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
    message(i18n.message("glossary.preview_applied_save_changes_to_update"));
}

function describeTheme() {
    const dark = document.documentElement.classList.contains('theme-dark');
    const description = i18n.message(dark ? 'home.switch_to_light_mode' : 'home.switch_to_dark_mode');
    i18n.write($('theme'), description, 'title');
    i18n.write($('theme'), description, 'aria-label');
}

$('theme').onclick = () => {
    const dark = document.documentElement.classList.toggle('theme-dark');
    try { tolmachPrefs.setItem('theme', dark ? 'dark' : 'light'); } catch (error) {}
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
        : {...scope(current), newName: name, revision: current.revision, copyCharacters: nameAction === 'copy' && $('char-copy').checked};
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
    message(i18n.message("glossary.shared_glossary_saved"));
});
$('discard').onclick = () => {
    if (canLeave()) loadDraft(current, false);
};
$('delete').onclick = () => {
    const detail = dirty ? i18n.message('glossary.delete_unsaved') : '';
    if (!confirm(i18n.t("glossary.delete_and_all_its_saved_terms", {name: current.name, detail}) + '\n' + i18n.t('characters.archive'))) return;
    task(async () => {
        await api('delete', {...scope(current), revision: current.revision});
        loadDraft(null);
        await refreshLibrary();
        message(i18n.message("glossary.shared_glossary_deleted"));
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
    if (confirm(i18n.t("glossary.delete_selected_terms_from_the_draft", {size: selected.size}))) removeTerms(selected);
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
        if (!['txt', 'tsv', 'csv'].includes(format)) throw new Error(i18n.t("glossary.choose_a_txt_tsv_or_csv"));
        let content;
        try {
            content = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer());
        } catch (error) {
            throw new Error(i18n.t("glossary.could_not_read_the_file_save"));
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
    message(i18n.message("glossary.saved_glossary_exported"));
});
$('merge').onclick = () => task(async () => {
    await refreshLibrary();
    const candidates = library.filter(entry => samePair(entry, current) && entry.name !== current.name);
    if (!candidates.length) {
        message(i18n.message("glossary.there_are_no_other_shared_glossaries"));
        return;
    }
    const options = candidates.map(entry => {
        const label = node('label');
        const checkbox = node('input');
        checkbox.type = 'checkbox';
        checkbox.value = entry.name;
        label.append(checkbox, ' ', node('bdi', entry.name), ' · ',
            node('span', i18n.message('home.archive_glossary_terms', {count: entry.terms})));
        return label;
    });
    $('merge-sources').replaceChildren(node('legend', i18n.message("glossary.source_glossaries")), ...options);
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
