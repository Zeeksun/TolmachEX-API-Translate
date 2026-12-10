// All catalogs are shipped in static/locales and served by the app itself.
const i18n = (() => {
    const languages = new Map([
        ['en', 'English'], ['ru', 'Русский'], ['es', 'Español'],
        ['fr', 'Français'], ['zh-CN', '简体中文'], ['ar', 'العربية'],
    ]);
    const preference = 'interfaceLanguage';
    const catalogs = new Map();
    const pluralRules = new Map();
    const numberFormats = new Map();
    const attributes = ['title', 'aria-label', 'placeholder', 'alt', 'data-default', 'label'];
    const selector = ['[data-i18n]', '[data-i18n-rich]', ...attributes.map(name => `[data-i18n-${name}]`)].join(',');
    const bindings = new WeakMap();
    const messages = new WeakMap();
    const slots = new WeakMap();
    const root = document.documentElement;
    const escape = value => String(value).replace(/[&<>"']/g, c => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    })[c]);
    const normalize = value => (value || '').trim().replace(/\s+/g, ' ');
    const rtl = code => code === 'ar';

    function catalogUrl(code) {
        return `/locales/${code}.json`;
    }

    // Load the initial locale before page scripts create their first statuses.
    // These are small, local files even when running in a browser.
    function loadInitial(code) {
        try {
            const request = new XMLHttpRequest();
            request.open('GET', catalogUrl(code), false);
            request.send();
            if (request.status === 200) catalogs.set(code, JSON.parse(request.responseText));
        } catch (error) {
            console.warn('Could not load interface catalog', code, error);
        }
    }

    let locale = 'en';
    try {
        const saved = tolmachPrefs.getItem(preference);
        if (languages.has(saved)) locale = saved;
    } catch (error) {
        console.warn('Could not read interface language', error);
    }
    loadInitial('en');
    if (locale !== 'en') loadInitial(locale);
    if (!catalogs.has(locale)) locale = 'en';

    const sourceMessages = new Map();
    const sourceTemplates = [];
    for (const [key, source] of Object.entries(catalogs.get('en') || {})) {
        if (typeof source !== 'string') continue;
        if (!source.includes('{')) {
            if (!sourceMessages.has(source)) sourceMessages.set(source, key);
        } else if (key.startsWith('server.')) {
            const names = [];
            const pattern = source.split(/(\{[a-zA-Z_]\w*\})/).map(piece => {
                if (piece.startsWith('{') && piece.endsWith('}')) {
                    names.push(piece.slice(1, -1));
                    return '([\\s\\S]+?)';
                }
                return piece.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
            }).join('');
            if (names.length && !source.startsWith('{')) sourceTemplates.push([key, new RegExp(`^${pattern}$`), names]);
        }
    }

    function direction() {
        root.lang = locale;
        root.dir = rtl(locale) ? 'rtl' : 'ltr';
    }
    direction();

    function template(code, key, args) {
        const entry = catalogs.get(code)?.[key];
        if (typeof entry === 'string') return entry;
        if (!entry || !Number.isFinite(args.count)) return undefined;
        if (!pluralRules.has(code)) pluralRules.set(code, new Intl.PluralRules(code));
        return entry[pluralRules.get(code).select(args.count)] ?? entry.other;
    }

    function format(code, key, args = {}) {
        if (key === 'internal.join') {
            return args.parts.map(part => part?.key && part?.args ? format(code, part.key, part.args) : part ?? '').join('');
        }
        const message = template(code, key, args) ?? template('en', key, args) ?? key;
        return message.replace(/\{([a-zA-Z_]\w*)\}/g, (original, name) => {
            if (!Object.hasOwn(args, name)) return original;
            let value = args[name] ?? '';
            if (value?.key && value?.args) return format(code, value.key, value.args);
            if (name === 'count' && Number.isFinite(value)) {
                if (!numberFormats.has(code)) numberFormats.set(code, new Intl.NumberFormat(code));
                value = numberFormats.get(code).format(value);
            }
            return rtl(code) && value !== '' ? `\u2068${value}\u2069` : String(value);
        });
    }

    function t(key, args) {
        return format(locale, key, args);
    }

    function paintRich(element, key, args) {
        if (!slots.has(element)) {
            slots.set(element, new Map(Array.from(element.querySelectorAll('[data-i18n-slot]'),
                node => [node.dataset.i18nSlot, node])));
        }
        const nodes = slots.get(element);
        const render = (message) => {
            const parts = message.split(/(\{\/?\d+\})/);
            const used = new Set();
            let index = 0;
            function read(parent) {
                const content = [];
                while (index < parts.length) {
                    const part = parts[index++];
                    const slot = /^\{(\/?)(\d+)\}$/.exec(part);
                    if (!slot) {
                        if (part) content.push(part);
                        continue;
                    }
                    const [, closing, id] = slot;
                    if (closing) {
                        if (id !== parent) throw new Error('Unmatched localization slot');
                        return content;
                    }
                    if (!nodes.has(id) || used.has(id)) throw new Error('Invalid localization slot');
                    used.add(id);
                    content.push({node: nodes.get(id), children: parts.includes(`{/${id}}`) ? read(id) : null});
                }
                if (parent) throw new Error('Unclosed localization slot');
                return content;
            }
            const content = read();
            if (used.size !== nodes.size) throw new Error('Missing localization slot');
            return content;
        };
        let content;
        try {
            content = render(t(key, args));
        } catch (error) {
            console.warn('Invalid rich interface message', key, error);
            try { content = render(format('en', key, args)); } catch { return; }
        }
        function write(parent, items) {
            parent.replaceChildren(...items.map(item => {
                if (typeof item === 'string') return item;
                if (item.children) write(item.node, item.children);
                return item.node;
            }));
        }
        write(element, content);
    }

    function paint(element) {
        let record = bindings.get(element);
        if (!record) {
            record = new Map();
            bindings.set(element, record);
        }
        let markupArgs = {};
        if (element.dataset.i18nArgs) {
            try { markupArgs = JSON.parse(element.dataset.i18nArgs); } catch { /* use catalog defaults */ }
        }
        for (const name of ['', ...attributes]) {
            const key = element.getAttribute(name ? `data-i18n-${name}` : 'data-i18n');
            if (!key) continue;
            const args = messages.get(element)?.get(name) ?? (!name || name === 'data-default' ? markupArgs : {});
            const current = name ? element.getAttribute(name) : element.textContent;
            const previous = record.get(name);
            const english = format('en', key, args);
            const localized = t(key, args);
            const value = element.tagName === 'TITLE' && !name ? `${localized} · V${TOLMACHEX_VERSION}` : localized;
            // Some workspace labels are subsequently replaced with user data.
            if (current && current !== previous && normalize(current) !== english
                    && current !== localized && current !== value) continue;
            if (current !== value) {
                if (name) element.setAttribute(name, value);
                else element.textContent = value;
            }
            record.set(name, value);
        }
        if (element.dataset.i18nRich && record.get('rich') !== locale) {
            record.set('rich', locale);
            paintRich(element, element.dataset.i18nRich, markupArgs);
        }
    }

    function apply(container) {
        if (container.nodeType === Node.ELEMENT_NODE && container.matches(selector)) paint(container);
        container.querySelectorAll(selector).forEach(paint);
    }

    function bind(element, key, args = {}, attribute = '') {
        const marker = attribute ? `data-i18n-${attribute}` : 'data-i18n';
        element.setAttribute(marker, key);
        if (!messages.has(element)) messages.set(element, new Map());
        messages.get(element).set(attribute, args);
        const value = t(key, args);
        if (attribute) element.setAttribute(attribute, value);
        else element.textContent = value;
        if (!bindings.has(element)) bindings.set(element, new Map());
        bindings.get(element).set(attribute, value);
    }

    function unbind(element, attribute = '') {
        element.removeAttribute(attribute ? `data-i18n-${attribute}` : 'data-i18n');
        bindings.get(element)?.delete(attribute);
        messages.get(element)?.delete(attribute);
    }

    function message(key, args = {}) {
        return {key, args};
    }

    // At API display boundaries, legacy English messages still arrive alongside
    // provider diagnostics. Match only known messages and leave diagnostics intact.
    function ui(value) {
        if (typeof value !== 'string' || !value) return value;
        const key = sourceMessages.get(value);
        if (key) return message(key);
        if (value.length > 2048) return value;
        for (const [id, pattern, names] of sourceTemplates) {
            const match = pattern.exec(value);
            if (match) return message(id, Object.fromEntries(names.map((name, index) => [name, match[index + 1]])));
        }
        return value;
    }

    function join(...parts) {
        return message('internal.join', {parts});
    }

    function resolve(value) {
        return value?.key && value?.args ? t(value.key, value.args) : value;
    }

    function write(element, value, attribute = '') {
        if (value?.key && value?.args) {
            bind(element, value.key, value.args, attribute);
        } else {
            unbind(element, attribute);
            if (attribute) element.setAttribute(attribute, value);
            else element.textContent = value;
        }
        return value;
    }

    function markup(key, args = {}) {
        return `data-i18n="${escape(key)}" data-i18n-args="${escape(JSON.stringify(args))}"`;
    }

    function html(key, args = {}) {
        return `<span ${markup(key, args)}>${escape(t(key, args))}</span>`;
    }

    function option(value, label) {
        const element = new Option('', value);
        write(element, ui(label));
        return element;
    }

    let change = 0;
    const channel = portableMode && typeof BroadcastChannel !== 'undefined'
        ? new BroadcastChannel('tolmachex-interface-language') : null;

    async function setLocale(code, persist = true) {
        if (!languages.has(code)) return false;
        const request = ++change;
        if (code === locale) return true;
        if (!catalogs.has(code)) {
            const response = await fetch(catalogUrl(code));
            if (!response.ok) throw new Error(`Could not load locale ${code}`);
            catalogs.set(code, await response.json());
        }
        if (request !== change) return false;
        if (persist) tolmachPrefs.setItem(preference, code);
        locale = code;
        direction();
        apply(document);
        document.dispatchEvent(new CustomEvent('tolmach:language', {detail: code}));
        if (persist) channel?.postMessage(code);
        return true;
    }

    function sync(code) {
        if (window.tolmachPreviewLocale) return;
        setLocale(languages.has(code) ? code : 'en', false).catch(console.warn);
    }
    window.addEventListener('storage', event => {
        if (!portableMode && [preference, workflowStorageKey].includes(event.key)) sync(tolmachPrefs.getItem(preference));
    });
    if (channel) channel.onmessage = event => sync(event.data);

    function addSelector(brand) {
        const control = document.createElement('details');
        control.className = 'language-picker';
        control.innerHTML = `<summary>
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                 stroke-width="1.7" aria-hidden="true" focusable="false">
                <circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/>
                <path d="M3 12h18"/>
            </svg>
            <span class="language-current"></span><span class="language-chevron" aria-hidden="true"></span>
        </summary><div class="language-options"></div>`;
        const summary = control.querySelector('summary');
        const name = control.querySelector('.language-current');
        const list = control.querySelector('.language-options');
        for (const [code, label] of languages) {
            const button = document.createElement('button');
            button.type = 'button';
            button.lang = code;
            button.dataset.locale = code;
            const text = document.createElement('bdi');
            text.textContent = label;
            const tick = document.createElement('span');
            tick.setAttribute('aria-hidden', 'true');
            tick.textContent = '✓';
            button.append(text, tick);
            list.append(button);
            button.addEventListener('click', async () => {
                control.open = false;
                summary.focus();
                try {
                    if (window.tolmachPreviewLocale) await window.tolmachPreviewLocale(code);
                    else await setLocale(code);
                } catch (error) {
                    console.warn('Could not change interface language', error);
                    alert(t('nav.language_change_failed'));
                }
            });
        }
        function update() {
            name.lang = locale;
            name.dir = rtl(locale) ? 'rtl' : 'ltr';
            name.textContent = languages.get(locale);
            summary.setAttribute('aria-label', `${t('nav.language')} — ${name.textContent}`);
            list.querySelectorAll('button').forEach(button => {
                button.setAttribute('aria-pressed', String(button.dataset.locale === locale));
            });
        }
        control.addEventListener('keydown', event => {
            if (event.key === 'Escape' && control.open) {
                control.open = false;
                summary.focus();
                event.preventDefault();
            }
        });
        document.addEventListener('click', event => {
            if (!control.contains(event.target)) control.open = false;
        });
        document.addEventListener('tolmach:language', update);
        brand.append(control);
        update();
    }

    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('.brand').forEach(addSelector);
        apply(document);
        new MutationObserver(records => {
            for (const record of records) {
                for (const node of record.addedNodes) {
                    if (node.nodeType === Node.ELEMENT_NODE) apply(node);
                }
            }
        }).observe(document.body, {subtree: true, childList: true});
    }, {once: true});

    return {get locale() { return locale; }, supports: code => languages.has(code),
        t, bind, unbind, message, ui, join, resolve, write, html, markup, option, setLocale,
        publishLocale: code => channel?.postMessage(code)};
})();
window.i18n = i18n;
