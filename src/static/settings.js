(() => {
    'use strict';

    const $ = id => document.getElementById(id);
    const saveButton = $('saveSettings');
    const discardButton = $('discardSettings');
    const status = $('saveStatus');
    const message = $('settingsMessage');
    const dialog = $('leaveSettingsDialog');
    const models = ['translationModel', 'generalInstructModel', 'refinementModel', 'judgeModel', 'verifierModel'];
    const defaults = {
        translationContextWindow:'', characterTimeout:'auto',
        translationBackend: 'ollama', glossaryBackend: 'ollama', refinementMode: 'auto',
        frontierBaseUrl: customFrontierBase, frontierApiFormat: 'responses', frontierApiReasoningEffort: 'auto',
    };
    for (const role of ['translation', 'glossary']) {
        defaults[`${role}ApiBaseUrl`] = defaultApiBase;
        defaults[`${role}ApiFormat`] = 'chat_completions';
        defaults[`${role}ApiModel`] = 'gpt-6-luna';
        defaults[`${role}ApiReasoningEffort`] = 'auto';
    }

    let baseline = {};
    let draft = {};
    let providers = [];
    let keyMetadata = {};
    let initialPreferences;
    let saving = false;
    let ready = false;
    let dirty = false;
    let savedTimer;
    let resolveLeave;
    let visualRevision = 0;
    const keyDrafts = new Map();
    const verifierHint = $('verifierHint');
    const verifierHintKey = verifierHint.dataset.i18n;
    const keyFields = [
        ['glossaryApiKey', () => 'glossary'],
        ['translationApiKey', () => 'translation'],
        ['frontierApiKey', () => draft.frontierProvider && `frontier:${draft.frontierProvider}`],
        ['reviewApiKey', () => draft.frontierProvider && `review:${draft.frontierProvider}`],
    ].map(([id, role]) => createKeyField($(id), role));

    function bindingFor(role) {
        const shared = role.includes(':');
        return apiCredentialBinding(role, draft[shared ? 'frontierBaseUrl' : `${role}ApiBaseUrl`],
            draft[shared ? 'frontierApiFormat' : `${role}ApiFormat`]);
    }

    function entryFor(role, binding) {
        const id = JSON.stringify([role, binding]);
        return keyDrafts.get(id) || {binding, value: '', remember: keyMetadata[role]?.saved === binding, remove: false};
    }

    function edits() {
        const preferences = Object.fromEntries(Object.entries(draft).filter(([key, value]) => value !== baseline[key]));
        const keys = {};
        for (const [id, entry] of keyDrafts) {
            const [role, binding] = JSON.parse(id);
            if (binding !== bindingFor(role)) continue;
            const savedHere = keyMetadata[role]?.saved === binding;
            if (entry.value || entry.remove || entry.remember !== savedHere) {
                keys[role] = {
                    binding, action: entry.remove ? 'remove' : entry.value ? 'replace' : 'keep',
                    remember: entry.remember, ...(entry.value && {value: entry.value}),
                };
            }
        }
        return {preferences, keys};
    }

    function beforeUnload(event) {
        event.preventDefault();
        event.returnValue = '';
    }

    function updateButtons() {
        const {preferences, keys} = edits();
        const next = Object.keys(preferences).length > 0 || Object.keys(keys).length > 0;
        if (next !== dirty) {
            dirty = next;
            if (portableMode) window.chrome.webview.postMessage(dirty ? 'settings-dirty' : 'settings-clean');
            else if (dirty) window.addEventListener('beforeunload', beforeUnload);
            else window.removeEventListener('beforeunload', beforeUnload);
            if (!dirty) i18n.unbind(status);
        }
        saveButton.disabled = discardButton.disabled = !ready || !dirty || saving;
        if (dirty) i18n.bind(status, 'settings.unsaved_changes');
        else if (!status.dataset.i18n) status.textContent = '';
    }

    function showMessage(key, values) {
        if (key) i18n.bind(message, `settings.${key}`, values);
        else {
            i18n.unbind(message);
            message.textContent = '';
        }
        message.hidden = !key;
    }

    function restoreNotice() {
        if (initialPreferences?.storageFailed) showMessage('storage_failed');
        else if (Object.values(keyMetadata).some(key => key.unreadable)) showMessage('key_unreadable');
        else showMessage();
    }

    function browserKeyMetadata() {
        return Object.fromEntries(Object.entries(browserCredentials()).filter(([, entry]) => entry)
            .map(([role, entry]) => [role, {available: entry.binding}]));
    }

    function createKeyField(input, roleForField) {
        const row = document.createElement('div');
        row.className = 'key-input';
        input.before(row);
        row.append(input);
        input.maxLength = 4096;
        const toggle = document.createElement('button');
        toggle.type = 'button';
        toggle.className = 'key-eye';
        toggle.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="2.5"/></svg>';
        row.append(toggle);
        const controls = document.createElement('div');
        controls.className = 'key-controls';
        const label = document.createElement('label');
        label.hidden = !portableMode;
        const remember = document.createElement('input');
        remember.type = 'checkbox';
        remember.id = `${input.id}Remember`;
        const caption = document.createElement('span');
        i18n.bind(caption, 'settings.remember_api_key');
        label.append(remember, caption);
        const remove = document.createElement('button');
        remove.className = 'save-action';
        remove.type = 'button';
        remove.id = `${input.id}Remove`;
        i18n.bind(remove, 'settings.remove_api_key');
        controls.append(label, remove);
        const info = document.createElement('p');
        info.className = 'key-availability';
        info.id = `${input.id}Status`;
        const hint = document.createElement('p');
        hint.className = 'hint';
        hint.id = `${input.id}Hint`;
        i18n.bind(hint, portableMode ? 'settings.portable_key_hint' : 'settings.browser_key_hint');
        input.setAttribute('aria-describedby', `${info.id} ${hint.id}`);
        row.after(controls, info, hint);

        function reveal(visible) {
            input.type = visible ? 'text' : 'password';
            toggle.setAttribute('aria-pressed', String(visible));
            const label = i18n.message(visible ? 'settings.hide_api_key' : 'settings.show_api_key');
            i18n.write(toggle, label, 'aria-label');
            i18n.write(toggle, label, 'title');
        }
        toggle.onclick = () => reveal(input.type === 'password');
        reveal(false);

        function render({reload = false} = {}) {
            const role = roleForField();
            const binding = role ? bindingFor(role) : '';
            const entry = entryFor(role, binding);
            const meta = keyMetadata[role];
            const saved = Boolean(binding && meta?.saved === binding);
            const available = Boolean(binding && meta?.available === binding);
            if (reload) {
                input.value = entry.value;
                reveal(false);
            }
            input.disabled = !ready || !role;
            toggle.disabled = !input.value || input.disabled;
            remember.checked = entry.remember;
            remember.disabled = !portableMode || input.disabled || !binding || entry.remove;
            remove.hidden = !saved && !available && !entry.remove;
            remove.disabled = input.disabled;
            i18n.bind(remove, entry.remove ? 'settings.undo_key_removal' : 'settings.remove_api_key');
            const provider = providers.find(item => draft.frontierProvider === item.id);
            const notice = entry.remove ? 'key_removal_pending'
                : saved && meta.unreadable ? 'key_unreadable'
                : saved ? 'key_remembered'
                : available ? 'key_for_session'
                : meta || [...keyDrafts.keys()].some(id => JSON.parse(id)[0] === role && JSON.parse(id)[1] !== binding)
                    ? 'key_different_endpoint'
                : role?.includes(':') && provider?.environment_key_available ? 'a_server_environment_key_is_available'
                : '';
            if (notice) i18n.bind(info, `settings.${notice}`);
            else {
                i18n.unbind(info);
                info.textContent = '';
            }
        }

        function edit(change) {
            if (saving) return;
            const role = roleForField();
            const binding = bindingFor(role);
            const entry = {...entryFor(role, binding), ...change};
            keyDrafts.set(JSON.stringify([role, binding]), entry);
            render();
            updateButtons();
        }
        input.addEventListener('input', () => edit({value: input.value.trim(), remove: false}));
        remember.addEventListener('change', () => edit({remember: remember.checked}));
        remove.addEventListener('click', () => {
            const role = roleForField();
            const binding = bindingFor(role);
            const wasRemoving = entryFor(role, binding).remove;
            input.value = '';
            reveal(false);
            edit({value: '', remember: wasRemoving && keyMetadata[role]?.saved === binding, remove: !wasRemoving});
        });
        return {render, input, roleForField};
    }

    function renderKeys() {
        keyFields.forEach(field => field.render({reload: true}));
    }

    function renderBackends() {
        const translation = draft.translationBackend === 'openai_compatible';
        const glossary = draft.glossaryBackend === 'custom_api';
        $('localTranslationModelGroup').hidden = translation;
        $('localGlossaryModelGroup').hidden = glossary;
        $('externalTranslationSettings').hidden = !translation;
        $('externalGlossarySettings').hidden = !glossary;
    }

    function effortOptions() {
        const provider = providers.find(p => p.id === draft.frontierProvider);
        const model = ($('frontierModel').value || provider?.model || '').toLowerCase();
        const rule = provider?.effort_rules?.find(([prefix]) => model.startsWith(prefix));
        const control = $('frontierApiReasoningEffort');
        for (const o of control.options) o.disabled = !!rule && o.value !== 'auto' && !rule[1].includes(o.value);
        const valid = !!control.selectedOptions[0] && !control.selectedOptions[0].disabled;
        control.setCustomValidity(valid ? '' : i18n.t('prepare.reason.reasoning_unsupported'));
        return valid;
    }

    function renderFrontier() {
        if (draft.frontierProvider) $('frontierProvider').value = draft.frontierProvider;
        $('frontierCustomSettings').hidden = draft.frontierProvider !== 'custom';
        $('frontierModel').value = draft[`frontierModel:${draft.frontierProvider}`] || '';
        effortOptions();
    }

    function renderVerifierHint() {
        const warning = draft.verifierModel && draft.verifierModel === draft.refinementModel;
        verifierHint.replaceChildren();
        i18n.unbind(verifierHint);
        if (warning) {
            const span = document.createElement('span');
            span.className = 'warning';
            i18n.bind(span, 'home.verifier_warning');
            verifierHint.append(span, ' ');
        }
        const details = document.createElement('span');
        i18n.bind(details, verifierHintKey);
        verifierHint.append(details);
    }

    function renderDraft() {
        for (const key of [...Object.keys(defaults), ...models]) {
            const control = $(key);
            if (models.includes(key)) {
                if (control.disabled) continue;
                control.querySelector('[data-imported-model]')?.remove();
                if (draft[key] && ![...control.options].some(option => option.value === draft[key])) {
                    const option = new Option(draft[key], draft[key]);
                    option.dataset.importedModel = '';
                    control.add(option);
                }
            }
            control.value = draft[key] ?? '';
        }
        renderAppearance();
        renderBackends();
        renderFrontier();
        renderKeys();
        renderVerifierHint();
        updateButtons();
    }

    function discard() {
        draft = {...baseline};
        keyDrafts.clear();
        clearImportMessage();
        clearTimeout(savedTimer);
        restoreNotice();
        renderDraft();
    }

    function reportError(error, field) {
        const keyField = keyFields.find(entry => entry.roleForField() === field);
        const control = $(field) || keyField?.input || (field?.startsWith('frontierModel:') ? $('frontierModel') : null);
        const label = control?.labels?.[0]?.dataset.i18n;
        showMessage(error, label ? {field: i18n.message(label)} : {field: ''});
        control?.focus();
    }

    async function saveDraft() {
        if(!$('translationContextWindow').reportValidity())return;
        if (!dirty) return true;
        if (saving || !ready) return false;
        if (!effortOptions()) {
            $('frontierApiReasoningEffort').reportValidity();
            return false;
        }
        const payload = edits();
        const custom = providers.find(provider => provider.id === 'custom');
        const customBinding = bindingFor('frontier:custom');
        if (custom?.environment_key_available && customBinding &&
                customBinding !== configuredApiBinding('frontier:custom', baseline) &&
                !confirm(i18n.t('settings.custom_environment_confirmation', {url: customBinding}))) return false;
        for (const [role, entry] of Object.entries(payload.keys)) {
            if (!entry.binding) {
                reportError('invalid_binding', role);
                return false;
            }
            if (entry.action === 'replace' && !/^[!-~]{1,4096}$/.test(entry.value)) {
                reportError('invalid_key', role);
                return false;
            }
        }
        saving = true;
        const groups = document.querySelectorAll('.settings-columns .form-group');
        updateButtons();
        showMessage();
        try {
            // Leave component controls available during the Settings transaction.
            groups.forEach(group => { group.inert = true; });
            let result;
            if (portableMode) {
                const response = await fetch(portableApi + '/settings', {
                    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload),
                });
                result = await response.json();
                if (!response.ok) return finishError(result);
                portablePreferences = result.preferences;
            } else {
                result = await saveBrowserSettings(payload.preferences, payload.keys);
                if (result.error) return finishError(result);
            }
            keyMetadata = portableMode ? result.keys : browserKeyMetadata();
            if (payload.preferences.interfaceLanguage) i18n.publishLocale(payload.preferences.interfaceLanguage);
            baseline = {...draft};
            keyDrafts.clear();
            clearImportMessage();
            restoreNotice();
        } catch {
            return finishError({error: 'storage_failed'});
        } finally {
            groups.forEach(group => { group.inert = false; });
            saving = false;
            updateButtons();
        }
        renderDraft();
        i18n.bind(status, 'settings.settings_saved');
        clearTimeout(savedTimer);
        savedTimer = setTimeout(() => {
            if (!dirty) {
                i18n.unbind(status);
                status.textContent = '';
            }
        }, 3300);
        return true;
    }

    function finishError(result) {
        // The form is unlocked by saveDraft before restoring focus.
        setTimeout(() => reportError(result.error || 'storage_failed', result.field), 0);
        return false;
    }

    function changePreference(key, value) {
        if (!ready || saving) return;
        const previousBindings = keyFields.map(({roleForField}) => roleForField() && bindingFor(roleForField()));
        draft[key] = value;
        renderBackends();
        if (key === 'frontierProvider') renderFrontier();
        if (key.startsWith('frontierModel:') || key === 'frontierApiReasoningEffort') effortOptions();
        keyFields.forEach((field, index) => {
            const role = field.roleForField();
            if (key === 'frontierProvider' || (role && previousBindings[index] !== bindingFor(role))) {
                field.render({reload: true});
            }
        });
        if (key === 'refinementModel' || key === 'verifierModel') renderVerifierHint();
        restoreNotice();
        updateButtons();
    }

    async function loadModels() {
        try {
            const response = await fetch('/models', {cache: 'no-store'});
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const {models: available, message} = await response.json();
            if (!available?.length) throw new Error(message || i18n.t('home.no_local_models_installed_in_ollama'));
            const preferred = 'translategemma:12b';
            const sorted = [...available].sort((a, b) => Number(b.name === preferred) - Number(a.name === preferred));
            const instruct = sorted.filter(item => !item.name.toLowerCase().includes('translategemma'));
            for (const id of models) {
                const select = $(id);
                const list = id === 'translationModel' ? sorted : instruct;
                if (!list.length) {
                    select.replaceChildren(i18n.option('', i18n.message('home.no_suitable_instruct_model_installed')));
                    continue;
                }
                select.replaceChildren(...list.map(item => i18n.option(item.name,
                    item.parameter_size ? `${item.name} — ${item.parameter_size}` : item.name)));
                const saved = tolmachPrefs.getItem(id);
                const chosen = list.some(item => item.name === saved) ? saved
                    : id === 'verifierModel' && baseline.judgeModel ? baseline.judgeModel
                    : list.some(item => item.name === baseline.translationModel) ? baseline.translationModel : list[0].name;
                baseline[id] = chosen;
                draft[id] ??= chosen;
                select.disabled = false;
            }
            renderDraft();
        } catch (error) {
            for (const id of models) $(id).replaceChildren(i18n.option('', i18n.ui(error.message)));
        }
    }

    async function loadProviders() {
        try {
            const response = await fetch('/frontier-providers', {cache: 'no-store'});
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            providers = (await response.json()).providers;
            if (!providers?.length) throw new Error(i18n.t('settings.no_providers_available'));
            const saved = tolmachPrefs.getItem('frontierProvider');
            baseline.frontierProvider = providers.some(provider => provider.id === saved) ? saved : providers[0].id;
            draft.frontierProvider ??= baseline.frontierProvider;
            for (const {id, model} of providers) {
                const key = `frontierModel:${id}`;
                baseline[key] = tolmachPrefs.getItem(key) || model;
                draft[key] ??= baseline[key];
            }
            $('frontierProvider').replaceChildren(...providers.map(provider => i18n.option(provider.id, provider.label)));
            $('frontierProvider').disabled = $('frontierModel').disabled = false;
            renderFrontier();
            renderKeys();
        } catch (error) {
            $('frontierProvider').replaceChildren(i18n.option('', i18n.message('settings.providers_unavailable', {
                reason: i18n.ui(error.message),
            })));
        }
    }

    window.tolmachCanLeaveSettings = async function () {
        if (saving) return false;
        if (!dirty) return true;
        if (resolveLeave) return false;
        dialog.returnValue = 'stay';
        const decision = new Promise(resolve => { resolveLeave = resolve; });
        dialog.showModal();
        const choice = await decision;
        if (choice === 'save') return saveDraft();
        if (choice !== 'discard') return false;
        discard();
        return true;
    };
    dialog.addEventListener('close', () => {
        const resolve = resolveLeave;
        resolveLeave = null;
        resolve(dialog.returnValue);
    });
    window.tolmachCloseSettings = async () => {
        if (await window.tolmachCanLeaveSettings()) window.chrome.webview.postMessage('settings-close');
    };
    window.tolmachNavigateSettings = async url => {
        if (await window.tolmachCanLeaveSettings()) location.assign(url);
    };
    document.addEventListener('click', event => {
        const link = event.target.closest('a[href]');
        if (!dirty || !link || event.defaultPrevented || event.button || event.ctrlKey || event.metaKey
                || event.shiftKey || event.altKey || link.target || link.download || link.origin !== location.origin) return;
        if (link.pathname === location.pathname && link.hash) return;
        event.preventDefault();
        window.tolmachNavigateSettings(link.href);
    });

    saveButton.onclick = saveDraft;
    discardButton.onclick = discard;
    for (const id of [...Object.keys(defaults), ...models, 'frontierProvider', 'frontierModel']) {
        const control = $(id);
        control.addEventListener(control.tagName === 'SELECT' ? 'change' : 'input', () => {
            changePreference(id === 'frontierModel' ? `frontierModel:${draft.frontierProvider}` : id, control.value.trim());
        });
    }

    const themeToggle = $('themeToggle');
    function renderAppearance() {
        const dark = draft.theme === 'dark';
        document.documentElement.classList.toggle('theme-dark', dark);
        const label = i18n.message(dark ? 'home.switch_to_light_mode' : 'home.switch_to_dark_mode');
        i18n.write(themeToggle, label, 'title');
        i18n.write(themeToggle, label, 'aria-label');
        i18n.setLocale(draft.interfaceLanguage, false).catch(() => showMessage('appearance_failed'));
    }
    themeToggle.onclick = () => {
        if (!ready || saving) return;
        changePreference('theme', draft.theme === 'dark' ? 'light' : 'dark');
        renderAppearance();
    };
    window.tolmachPreviewLocale = async code => {
        if (!ready || saving) return;
        const revision = ++visualRevision;
        const previous = draft.interfaceLanguage;
        changePreference('interfaceLanguage', code);
        try {
            await i18n.setLocale(code, false);
        } catch (error) {
            if (revision === visualRevision && draft.interfaceLanguage === code) {
                changePreference('interfaceLanguage', previous);
            }
            throw error;
        }
    };

    function clearImportMessage() {
        const notice = $('portableSettingsMessage');
        i18n.unbind(notice);
        notice.textContent = '';
    }

    window.tolmachStageSettingsImport = changes => {
        if (!ready || saving) return false;
        for (const [key, value] of Object.entries(changes)) {
            if (!Object.hasOwn(baseline, key)) baseline[key] = tolmachPrefs.getItem(key);
            draft[key] = value;
        }
        renderDraft();
        return true;
    };

    try {
        initialPreferences = portableMode ? portableStorageRequest('/settings') : {};
        keyMetadata = portableMode ? initialPreferences.keys : browserKeyMetadata();
        for (const [key, fallback] of Object.entries(defaults)) baseline[key] = tolmachPrefs.getItem(key) || fallback;
        baseline.theme = document.documentElement.classList.contains('theme-dark') ? 'dark' : 'light';
        baseline.interfaceLanguage = i18n.locale;
        draft = {...baseline};
        ready = true;
        renderDraft();
        restoreNotice();
        loadModels();
        loadProviders();
    } catch {
        showMessage('storage_failed');
    }
})();
