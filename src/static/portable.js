// The browser edition keeps its original storage. The Windows window uses
// the loopback server for durable settings and protected credentials.
const portableMode = Boolean(window.chrome?.webview);
const portableApi = '/api/portable';

function portableStorageRequest(path, payload) {
    const xhr = new XMLHttpRequest();
    xhr.open(payload === undefined ? 'GET' : 'POST', portableApi + path, false);
    if (payload !== undefined) xhr.setRequestHeader('Content-Type', 'application/json');
    xhr.send(payload === undefined ? null : JSON.stringify(payload));
    if (xhr.status !== 200) throw new Error(
        window.i18n?.t('error.preferences') || 'TolmachEX could not access its local storage.');
    return JSON.parse(xhr.responseText);
}

let portablePreferences = portableMode ? portableStorageRequest('/preferences') : null;
const workflowStorageKey = 'tolmachex.workflowSettings';
const credentialStorageKey = 'tolmachex.sessionCredentials';
const defaultApiBase = 'https://api.openai.com/v1';
const customFrontierBase = 'https://gapi.basisweb.ru/v1';

function normalizedLegacyPreferences(prefs) {
    prefs = {...prefs};
    if (['translation', 'openai_compatible'].includes(prefs.glossaryBackend)) {
        prefs.glossaryBackend = 'custom_api';
        for (const [suffix, fallback] of Object.entries({BaseUrl: defaultApiBase,
            Format: 'chat_completions', Model: 'gpt-6-luna', ReasoningEffort: 'auto'})) {
            prefs[`glossaryApi${suffix}`] ??= prefs[`translationApi${suffix}`] || fallback;
        }
    }
    if (prefs.frontierProvider === 'basisweb') {
        prefs.frontierProvider = 'custom';
        prefs.frontierBaseUrl = customFrontierBase;
        prefs.frontierApiFormat = 'responses';
        if (prefs['frontierModel:basisweb']) prefs['frontierModel:custom'] ??= prefs['frontierModel:basisweb'];
    }
    for (const role of ['translation', 'glossary']) {
        const base = (prefs[`${role}ApiBaseUrl`] || '').replace(/\/+$/, '');
        if (base.endsWith('/responses')) {
            prefs[`${role}ApiBaseUrl`] = base.slice(0, -'/responses'.length);
            prefs[`${role}ApiFormat`] = 'responses';
        }
    }
    return prefs;
}

function browserWorkflow() {
    return JSON.parse(localStorage.getItem(workflowStorageKey) || '{}');
}

function normalizedBrowserPreferences() {
    const prefs = {...normalizedLegacyPreferences(localStorage), ...browserWorkflow()};
    delete prefs[workflowStorageKey];
    return prefs;
}

const tolmachPrefs = portableMode ? {
    getItem: key => Object.hasOwn(portablePreferences, key) ? portablePreferences[key] : null,
    setItem: (key, value) => {
        const text = String(value);
        if (portablePreferences[key] !== text) {
            portablePreferences = portableStorageRequest('/preferences', {[key]: text});
        }
    },
    removeItem: key => {
        if (Object.hasOwn(portablePreferences, key)) {
            portablePreferences = portableStorageRequest('/preferences', {[key]: null});
        }
    },
} : {
    getItem: key => {
        const workflow = browserWorkflow();
        if (Object.hasOwn(workflow, key)) return workflow[key];
        if (!/^(?:translation|glossary|frontier|refinement|verifier|judge|generalInstruct)/.test(key)) {
            return localStorage.getItem(key);
        }
        const prefs = normalizedLegacyPreferences(localStorage);
        return Object.hasOwn(prefs, key) ? prefs[key] : null;
    },
    setItem: (key, value) => {
        const workflow = browserWorkflow();
        if (Object.hasOwn(workflow, key)) {
            workflow[key] = String(value);
            localStorage.setItem(workflowStorageKey, JSON.stringify(workflow));
        } else localStorage.setItem(key, value);
    },
    removeItem: key => {
        const workflow = browserWorkflow();
        if (Object.hasOwn(workflow, key)) {
            workflow[key] = null;
            localStorage.setItem(workflowStorageKey, JSON.stringify(workflow));
        } else localStorage.removeItem(key);
    },
};

function apiCredentialBinding(role, base, format) {
    if (role.includes(':') && !role.endsWith(':custom')) return role.split(':')[1];
    const clean = (base || '').trim().replace(/\/+$/, '');
    const match = clean.match(/^(https?):\/\/([^/?#]+)([^?#]*)$/i);
    if (!match || /[\s\\]/.test(clean) || match[2].includes('@')) return '';
    const suffix = format === 'responses' ? '/responses' : '/chat/completions';
    const path = match[3].endsWith(suffix) ? match[3].slice(0, -suffix.length) : match[3];
    return `${match[1].toLowerCase()}://${match[2]}${path}`.replace(/\/+$/, '');
}

function configuredApiBinding(role, prefs) {
    const frontier = role.includes(':');
    const base = prefs[frontier ? 'frontierBaseUrl' : `${role}ApiBaseUrl`];
    const format = prefs[frontier ? 'frontierApiFormat' : `${role}ApiFormat`];
    return apiCredentialBinding(role, base || (frontier ? customFrontierBase : defaultApiBase),
        format || (frontier ? 'responses' : 'chat_completions'));
}

function browserCredentials() {
    const keys = JSON.parse(sessionStorage.getItem(credentialStorageKey) || '{}');
    const prefs = normalizedBrowserPreferences();
    const old = localStorage.getItem('glossaryBackend');
    const legacy = {
        translation: sessionStorage.getItem('translationApiKey'),
        glossary: sessionStorage.getItem('glossaryApiKey') ||
            (['translation', 'openai_compatible'].includes(old) && sessionStorage.getItem('translationApiKey')),
    };
    for (const provider of ['openai', 'custom', 'anthropic', 'google']) {
        const key = sessionStorage.getItem(`frontierApiKey:${provider}`) ||
            (provider === 'custom' && localStorage.getItem('frontierProvider') === 'basisweb'
                && sessionStorage.getItem('frontierApiKey:basisweb'));
        legacy[`frontier:${provider}`] = key;
        legacy[`review:${provider}`] = key;
    }
    for (const [role, key] of Object.entries(legacy)) {
        if (key && !Object.hasOwn(keys, role)) keys[role] = {key, binding: configuredApiBinding(role, prefs)};
    }
    return keys;
}

function browserApiKey(role, base, format) {
    if (portableMode) return '';
    const entry = browserCredentials()[role];
    const binding = apiCredentialBinding(role, base, format);
    return binding && entry?.binding === binding ? entry.key : '';
}

async function saveBrowserSettings(preferences, changes) {
    const response = await fetch('/validate-workflow-settings', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(preferences),
    });
    if (!response.ok) return response.json();
    const previous = sessionStorage.getItem(credentialStorageKey);
    const credentials = browserCredentials();
    for (const [role, edit] of Object.entries(changes)) {
        if (edit.action === 'replace') credentials[role] = {key: edit.value, binding: edit.binding};
        if (edit.action === 'remove') credentials[role] = null;
    }
    const snapshot = browserWorkflow();
    for (const [key, value] of Object.entries(normalizedBrowserPreferences())) {
        if (!Object.hasOwn(snapshot, key) && localStorage.getItem(key) !== value) snapshot[key] = value;
    }
    sessionStorage.setItem(credentialStorageKey, JSON.stringify(credentials));
    try {
        localStorage.setItem(workflowStorageKey, JSON.stringify({...snapshot, ...preferences}));
    } catch (error) {
        if (previous === null) sessionStorage.removeItem(credentialStorageKey);
        else sessionStorage.setItem(credentialStorageKey, previous);
        throw error;
    }
    return {};
}

// Keep the fork's public identity and version consistent on every app page.
function applyTolmachEXBranding() {
    document.querySelectorAll('[data-app-version]').forEach(element => {
        if (element.dataset.appVersion) {
            i18n.bind(element, element.dataset.appVersion, {version: TOLMACHEX_VERSION});
        } else {
            element.textContent = `TolmachEX v${TOLMACHEX_VERSION}`;
        }
    });
    document.querySelectorAll('.brand').forEach(brand => {
        const name = brand.querySelector('.brand-name') || brand.querySelector('a');
        if (name) {
            name.textContent = 'TolmachEX';
            name.dataset.i18nAriaLabel = 'brand.home';
        }
        let descriptor = brand.querySelector('.brand-descriptor');
        if (!descriptor) {
            descriptor = document.createElement('span');
            descriptor.className = 'brand-descriptor';
            brand.append(descriptor);
        }
        descriptor.dataset.i18n = 'brand.descriptor';
        let version = brand.querySelector('.brand-version');
        if (!version) {
            version = document.createElement('span');
            version.className = 'brand-version';
            brand.append(version);
        }
        version.textContent = `V${TOLMACHEX_VERSION}`;
        version.dir = 'ltr';
    });
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', applyTolmachEXBranding, {once:true});
else applyTolmachEXBranding();

const preferenceKeys = /^(?:translationContextWindow|characterTimeout|theme|interfaceLanguage|(?:workspaceSourceLanguage|workspaceTargetLanguage|workspaceGenre)|refinementMode|(?:translation|entity|judge|refinement|verifier|glossary|generalInstruct)Model|(?:translation|glossary)Backend|glossaryApiIndependentMigrationV1|frontier(?:Provider|BaseUrl|ApiFormat|ApiReasoningEffort)|(?:translation|glossary)Api(?:BaseUrl|Format|Model|ReasoningEffort)|(?:frontierModel|sharedGlossary|sharedGlossaryMarks):[A-Za-z0-9:_-]{1,160})$/;

function importablePreference(key, value) {
    if (!preferenceKeys.test(key) || typeof value !== 'string' || value.length > 400000) return false;
    if (key === 'interfaceLanguage') return i18n.supports(value);
    if (value && key.endsWith('BaseUrl')) {
        try {
            const url = new URL(value);
            return ['https:', 'http:'].includes(url.protocol)
                && !url.username && !url.password && !url.search && !url.hash;
        } catch { return false; }
    }
    return true;
}

let portableDocumentWrites = Promise.resolve();
function storePortableDocument(file) {
    portableDocumentWrites = portableDocumentWrites.catch(() => {}).then(async () => {
        const body = file ? new FormData() : undefined;
        if (file) body.append('file', file);
        const response = await fetch(portableApi + '/document', {
            method: file ? 'PUT' : 'DELETE', body,
        });
        if (!response.ok) throw new Error('Could not save the selected document in the workspace.');
    });
    return portableDocumentWrites.catch(error => console.warn(error.message));
}

async function loadPortableDocument() {
    try {
        await portableDocumentWrites;
        const response = await fetch(portableApi + '/document');
        if (response.ok) {
            const name = decodeURIComponent(response.headers.get('X-Document-Name'));
            return new File([await response.blob()], name);
        }
    } catch (error) {
        console.warn('Could not restore the selected document:', error);
    }
    return null;
}

async function componentRequest(path = '', data) {
    const response = await fetch(portableApi + '/components' + path, data === undefined ? {} : {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || 'Component operation failed.');
    return payload;
}

function confirmInstallation(entry) {
    const stack = Math.round(entry.runtimeDownloadBytes / 1000000);
    const runtime = stack ? i18n.message('portable.shared_libraries_size', {size: stack}) : '';
    const weights = entry.id !== 'neural-runtime' ? i18n.message('portable.model_download_size') : '';
    return confirm(i18n.t("portable.install_an_internet_connection_is_required", {
        name: i18n.ui(entry.name), description: i18n.ui(entry.description), runtime, weights,
    }));
}

async function installComponent(entry) {
    let hfToken;
    if (entry.id === 'comet') {
        hfToken = await new Promise(resolve => {
            const dialog = document.createElement('dialog');
            const form = document.createElement('form');
            form.method = 'dialog';
            const label = document.createElement('label');
            const labelText = document.createElement('span');
            i18n.bind(labelText, 'portable.hugging_face_read_token_optional_when');
            const input = document.createElement('input');
            input.type = 'password';
            input.autocomplete = 'off';
            input.maxLength = 1024;
            label.append(labelText, ' ', input);
            const start = document.createElement('button');
            start.value = 'install';
            i18n.write(start, i18n.message("portable.install"));
            const cancel = document.createElement('button');
            cancel.value = 'cancel';
            i18n.write(cancel, i18n.message("home.cancel"));
            form.append(label, ' ', start, ' ', cancel);
            dialog.append(form);
            dialog.addEventListener('close', () => {
                resolve(dialog.returnValue === 'install' ? input.value.trim() : null);
                dialog.remove();
            }, {once: true});
            document.body.append(dialog);
            dialog.showModal();
        });
        if (hfToken === null) return null;
    }
    return componentRequest(`/${entry.id}/install`, {hfToken});
}

async function ensurePortableComponent(id, status) {
    if (!portableMode || !id) return true;
    try {
        let entry = (await componentRequest()).find(item => item.id === id);
        if (entry.status === 'Installed') return true;
        if (entry.status !== 'Installing') {
            if (!confirmInstallation(entry)) return false;
            entry = await installComponent(entry);
            if (!entry) return false;
        }
        const label = document.createElement('span');
        const cancel = document.createElement('button');
        cancel.type = 'button';
        i18n.write(cancel, i18n.message("portable.cancel_installation"));
        cancel.className = 'btn-small';
        cancel.addEventListener('click', async () => {
            cancel.disabled = true;
            try { await componentRequest(`/${id}/cancel`, {}); }
            catch (error) { i18n.write(label, i18n.ui(error.message)); }
        });
        status.replaceChildren(label, ' ', cancel);
        while (entry.status === 'Installing') {
            i18n.write(label, i18n.ui(entry.phase) || i18n.message("portable.installing"));
            await new Promise(resolve => setTimeout(resolve, 750));
            entry = (await componentRequest()).find(item => item.id === id);
        }
        i18n.write(status, i18n.ui(entry.phase) || (entry.status === 'Installed' ? i18n.message("portable.installed") : i18n.message("portable.installation_cancelled")));
        return entry.status === 'Installed';
    } catch (error) {
        i18n.write(status, i18n.ui(error.message));
        return false;
    }
}

document.addEventListener('DOMContentLoaded', () => {
    const management = document.getElementById('manageComponents');
    if (management && portableMode) {
        management.hidden = false;
        document.getElementById('sourceNeuralComponents').hidden = true;
        const list = document.getElementById('componentList');
        const message = document.getElementById('componentMessage');
        let previous = '';
        let updating = false;
        async function render() {
            if (updating) return;
            updating = true;
            try {
                const entries = await componentRequest();
                const next = JSON.stringify(entries);
                if (previous === next) return;
                previous = next;
                list.replaceChildren(...entries.map(entry => {
                    const row = document.createElement('div');
                    row.className = 'neural-row';
                    const name = document.createElement('strong');
                    i18n.write(name, i18n.ui(entry.name));
                    const details = document.createElement('p');
                    details.className = 'neural-role';
                    const size = entry.bytes ? i18n.message('portable.component_size', {size: (entry.bytes / 1048576).toFixed(0)}) : '';
                    i18n.bind(details, 'portable.component_summary', {
                        description: i18n.ui(entry.description), status: i18n.ui(entry.status), size,
                    });
                    const phase = document.createElement('p');
                    phase.className = 'hint';
                    i18n.write(phase, entry.pendingRemoval ? i18n.message("portable.restart_tolmachex_to_finish_removal") : i18n.ui(entry.phase) || '');
                    phase.hidden = !phase.textContent;
                    const actions = document.createElement('div');
                    actions.className = 'component-actions';
                    function addAction(label, action, disabled = false) {
                        const button = document.createElement('button');
                        button.type = 'button';
                        button.className = 'save-action';
                        i18n.write(button, label);
                        button.disabled = disabled;
                        button.onclick = async () => {
                            if (action === 'install' && !confirmInstallation(entry)) return;
                            if (action === 'remove' && !confirm(i18n.t("portable.remove", {name: i18n.ui(entry.name)}))) return;
                            button.disabled = true;
                            try {
                                if (action === 'install') await installComponent(entry);
                                else await componentRequest(`/${entry.id}/${action}`, {confirmed: true});
                                message.textContent = '';
                                await render();
                                if (button.isConnected) button.disabled = false;
                            } catch (error) {
                                i18n.write(message, i18n.ui(error.message));
                                button.disabled = false;
                            }
                        };
                        actions.append(button);
                    }
                    if (entry.status === 'Installing') addAction(i18n.message("home.cancel"), 'cancel');
                    else if (!entry.pendingRemoval) {
                        if (entry.status !== 'Installed') addAction(entry.status === 'Error' ? i18n.message("portable.retry") : i18n.message("portable.install"), 'install', entry.installBusy);
                        if (entry.status === 'Installed' || entry.bytes) addAction(i18n.message("portable.remove_2"), 'remove', entry.installBusy);
                    }
                    row.append(name, details, phase, actions);
                    return row;
                }));
            } catch (error) {
                i18n.write(message, i18n.ui(error.message));
            } finally {
                updating = false;
            }
        }
        render();
        setInterval(render, 1500);
    }

    const exportButton = document.getElementById('exportPortableSettings');
    if (!exportButton) return;
    const importInput = document.getElementById('importPortableSettings');
    const message = document.getElementById('portableSettingsMessage');
    exportButton.onclick = () => {
        const entries = Object.entries(portableMode ? portablePreferences : normalizedBrowserPreferences())
            .filter(([key, value]) => importablePreference(key, value));
        const file = new Blob([JSON.stringify(Object.fromEntries(entries), null, 2)], {type: 'application/json'});
        const url = URL.createObjectURL(file);
        const anchor = document.createElement('a');
        anchor.href = url;
        anchor.download = 'tolmachex-settings.json';
        anchor.click();
        setTimeout(() => URL.revokeObjectURL(url), 30000);
    };
    document.getElementById('pickPortableSettings').onclick = () => importInput.click();
    importInput.onchange = async () => {
        try {
            const file = importInput.files[0];
            if (!file) return;
            if (file.size > 4_000_000) throw new Error(i18n.t("portable.settings_file_is_too_large"));
            const data = JSON.parse(await file.text());
            const allowed = Object.fromEntries(Object.entries(data)
                .filter(([key, value]) => importablePreference(key, value)));
            if (!Object.keys(allowed).length) throw new Error(i18n.t("portable.no_supported_settings_in_this_file"));
            if (!window.tolmachStageSettingsImport?.(normalizedLegacyPreferences(allowed))) {
                throw new Error(i18n.t('settings.import_unavailable'));
            }
            i18n.bind(message, 'settings.import_staged');
        } catch (error) {
            i18n.write(message, i18n.ui(error.message));
        } finally {
            importInput.value = '';
        }
    };
});
