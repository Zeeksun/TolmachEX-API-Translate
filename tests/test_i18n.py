import html
import json
import os
import re
import subprocess
import threading
from pathlib import Path

import pytest
from flask import Flask, jsonify, request, send_from_directory
from werkzeug.serving import WSGIRequestHandler, make_server


ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / 'src' / 'static'
LANGUAGES = {
    'en': {'one', 'other'},
    'ru': {'one', 'few', 'many', 'other'},
    'es': {'one', 'many', 'other'},
    'fr': {'one', 'many', 'other'},
    'zh-CN': {'other'},
    'ar': {'zero', 'one', 'two', 'few', 'many', 'other'},
}
TOKEN = re.compile(r'\{(/?\d+|[A-Za-z_]\w*)\}')
RUNTIME_UI_ARGS = {
    'home.upload_the_source_text_with_1': {'upload', 'prepare'},
    'home.review_the_list_before_you_start': {'start'},
    'home.press_and_choose_a_language_pair': {
        'upload', 'settings', 'glossary', 'prepare', 'sync', 'start', 'continue',
    },
}
PROTECTED = re.compile(
    r'\b(?:TolmachEX(?:\.exe)?|KazKozDev|Zeeksun|Artem Kazakov Kozlov|WebView2|AGPL-3\.0-only|'
    r'OpenAI|Ollama|TranslateGemma|LaBSE|COMET-Kiwi|BGE-M3|GLiNER|Hugging Face|GPT-6 Luna|LOG_LEVEL=DEBUG|'
    r'HF_TOKEN|SOURCE\.zip|DISCLAIMER\.md|PORTABLE\.md|translations\.db|logs[\\/](?:desktop|translations|app|api)\.log)\b'
)


def unique_keys(pairs):
    result = dict(pairs)
    assert len(result) == len(pairs), 'Duplicate key in localization catalog'
    return result


def catalog(code):
    return json.loads((STATIC / 'locales' / f'{code}.json').read_text(encoding='utf-8'),
                      object_pairs_hook=unique_keys)


def render(code, key, args=None):
    message = catalog(code)[key]
    args = args or {}

    def replace(match):
        value = args[match.group(1)]
        if isinstance(value, dict):
            return render(code, value['key'], value.get('args'))
        return str(value)

    return re.sub(r'\{([A-Za-z_]\w*)\}', replace, message)


def slots_and_variables(text):
    tokens = TOKEN.findall(text)
    slots = set(tokens) & {str(i) for i in range(1, 100)}
    enclosing = {slot for slot in slots if '/' + slot in tokens}
    stack = []
    for token in tokens:
        if token in enclosing:
            stack.append(token)
        elif token.startswith('/'):
            assert stack and stack.pop() == token[1:], text
    assert not stack, text
    return sorted(tokens)


def test_current_job_instructions_reuse_localized_button_labels():
    page = (STATIC / 'index.html').read_text(encoding='utf-8')

    def args_for(key):
        tag = re.search(r'<p\b[^>]*data-i18n="' + re.escape(key) + r'"[^>]*>', page).group()
        encoded = re.search(r"data-i18n-args='([^']+)'", tag).group(1)
        return json.loads(encoded)

    upload_args = args_for('home.upload_the_source_text_with_1')
    start_args = args_for('home.review_the_list_before_you_start')
    assert upload_args == {
        'upload': {'key': 'home.1_upload', 'args': {}},
        'prepare': {'key': 'home.prepare', 'args': {}},
    }
    assert start_args == {'start': {'key': 'home.2_start', 'args': {}}}
    assert "JSON.parse(prepareStatus.dataset.i18nArgs || '{}')" in page

    for code in LANGUAGES:
        upload = render(code, 'home.upload_the_source_text_with_1', upload_args)
        review = render(code, 'home.review_the_list_before_you_start', start_args)
        labels = catalog(code)
        assert labels['home.1_upload'] in upload
        assert labels['home.prepare'] in upload
        assert labels['home.2_start'] in review
        if code != 'en':
            assert 'UPLOAD' not in upload and 'PREPARE' not in upload
            assert 'START' not in review


def test_current_job_instructions_render_in_portable_edge(tmp_path):
    if os.name != 'nt':
        pytest.skip('Portable interface is rendered with Edge on Windows')
    edge = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft/Edge/Application/msedge.exe'
    if not edge.is_file():
        pytest.skip('Microsoft Edge is unavailable')

    app = Flask(__name__)
    result = []
    finished = threading.Event()
    preferences = {'interfaceLanguage': 'ru'}
    requests = []
    harness = r'''<!doctype html><meta charset="utf-8"><body><script>
localStorage.setItem('interfaceLanguage','ru');
const frame=document.createElement('iframe'); document.body.append(frame);
async function verifyInstructions() {
  try {
    const doc = frame.contentDocument, ui = frame.contentWindow.i18n;
    const clean = value => value.replace(/[\u2068\u2069]/g, '');
    const ru = await (await fetch('/locales/ru.json')).json();
    const initialUpload = clean(doc.getElementById('prepareStatus').textContent);
    const initialStart = clean(doc.querySelector('[data-i18n="home.review_the_list_before_you_start"]').textContent);
    if (!initialUpload.includes(clean(ru['home.1_upload'])) || !initialUpload.includes(clean(ru['home.prepare'])) ||
        !initialStart.includes(clean(ru['home.2_start'])) || /\b(?:UPLOAD|PREPARE|START)\b/.test(initialUpload + ' ' + initialStart))
      throw Error('Initial Russian Current Job instructions are not localized: ' + initialUpload + ' ' + initialStart);
    for (const code of ['en','ru','es','fr','zh-CN','ar']) {
      await ui.setLocale(code);
      const catalog = await (await fetch('/locales/' + code + '.json')).json();
      const sidebar = doc.querySelector('[data-i18n-rich="home.press_and_choose_a_language_pair"]');
      for (const [slot, id, english] of [['1', 'uploadHeaderBtn', 'UPLOAD'], ['8', 'translateBtn', 'START']]) {
        const label = sidebar.querySelector('[data-i18n-slot="' + slot + '"]').textContent;
        const expected = code === 'en' ? english : doc.getElementById(id).textContent;
        if (label !== expected) throw Error(code + ': Current Job label differs from ' + id + ': ' + label);
      }
      const upload = clean(doc.getElementById('prepareStatus').textContent);
      const uploadDefault = clean(doc.getElementById('prepareStatus').getAttribute('data-default'));
      const start = clean(doc.querySelector('[data-i18n="home.review_the_list_before_you_start"]').textContent);
      for (const key of ['home.1_upload','home.prepare'])
        if (!upload.includes(clean(catalog[key])) || !uploadDefault.includes(clean(catalog[key])))
          throw Error(code + ': Current Job is missing ' + key + ': ' + upload + ' | default: ' + uploadDefault);
      if (!start.includes(clean(catalog['home.2_start']))) throw Error(code + ': Current Job is missing home.2_start: ' + start);
      if (code !== 'en' && /\b(?:UPLOAD|PREPARE|START)\b/.test(upload + ' ' + start))
        throw Error(code + ': English button label remains in Current Job: ' + upload + ' ' + start);
      const status = doc.getElementById('prepareStatus');
      const actions = doc.getElementById('prepareCheckpointActions');
      frame.contentWindow.showPrepareCheckpoint(status, {
        compatible: true, stage: 'rendering', excerpts: 30, excerpt_total: 33, batches: 2,
        reason: 'json_syntax',
      });
      if (actions.hidden || doc.getElementById('resumePrepare').hidden ||
          doc.getElementById('resumePrepare').textContent !== catalog['prepare.resume'] ||
          doc.getElementById('restartPrepare').textContent !== catalog['prepare.restart'] ||
          doc.getElementById('stopPrepare').textContent !== catalog['prepare.stop'] ||
          !clean(status.textContent).includes(catalog['prepare.stage.rendering']) ||
          !clean(status.textContent).includes(catalog['prepare.reason.json_syntax']))
        throw Error(code + ': localized glossary checkpoint actions or status are missing');
      const direction = frame.contentWindow.getComputedStyle(actions).direction;
      if (direction !== (code === 'ar' ? 'rtl' : 'ltr'))
        throw Error(code + ': wrong direction for glossary checkpoint actions');
      const review = doc.getElementById('glossaryRenderingReview');
      frame.contentWindow.showGlossaryRenderingReview([{
        type: 'entity', canonical: 'Fenwick',
        choices: [{source: 'Fenwick', target: 'Фенвик', mode: 'exact', approved: true},
                  {source: 'Phennick', target: 'Фенник', mode: 'inflectable'}],
      }]);
      const renderedReview = clean(review.querySelector('li').textContent);
      const approved = clean(ui.t('prepare.review_approved_choice', {source:'Fenwick', target:'Фенвик', mode:'exact'}));
      if (review.hidden || !review.open || !renderedReview.includes(approved) ||
          !renderedReview.includes('Фенник') ||
          review.querySelector('summary').textContent !== catalog['prepare.review_title'] ||
          frame.contentWindow.getComputedStyle(review).direction !== (code === 'ar' ? 'rtl' : 'ltr'))
        throw Error(code + ': missing localized conflict alternatives or incorrect review direction');
      frame.contentWindow.showGlossaryRenderingReview([]);
      if (!review.hidden) throw Error(code + ': an empty conflict review should be hidden');
      frame.contentWindow.showPrepareCheckpoint(status, {compatible: false, other_config: true});
      if (!doc.getElementById('resumePrepare').hidden || status.textContent !== catalog['prepare.other_config'])
        throw Error(code + ': incompatible checkpoint is not explained');
      actions.hidden = true;
      ui.bind(status, status.dataset.i18nDataDefault, JSON.parse(status.dataset.i18nArgs || '{}'));
      if (!clean(status.textContent).includes(clean(catalog['home.1_upload'])) ||
          !clean(status.textContent).includes(clean(catalog['home.prepare'])))
        throw Error(code + ': reset status did not retain localized button labels');
    }
    await fetch('/test-result', {method:'POST', body:'current-job-edge-passed'});
  } catch (error) {
    await fetch('/test-result', {method:'POST', body:error.stack || String(error)});
  }
}
frame.addEventListener('load', verifyInstructions, {once:true});
frame.src='/index.html';
</script>'''

    @app.get('/')
    def harness_page():
        return harness

    @app.get('/index.html')
    def page():
        contents = (STATIC / 'index.html').read_text(encoding='utf-8')
        contents = contents.replace(
            '<head>', '<head><script>window.chrome.webview={};</script>', 1,
        )
        return contents

    @app.route('/api/portable/preferences', methods=['GET', 'POST'])
    def prefs():
        if request.method == 'POST':
            preferences.update(request.get_json())
        return jsonify(preferences)

    @app.post('/api/portable/session')
    def session():
        return jsonify(None)

    @app.post('/test-result')
    def report():
        result.append(request.get_data(as_text=True))
        finished.set()
        return '', 204

    @app.before_request
    def record_request():
        requests.append(request.path)

    @app.get('/<path:name>')
    def app_asset(name):
        if name in ('models', 'metrics', 'frontier-providers', 'translations'):
            return jsonify({'models': [], 'translations': [], 'providers': [], 'ollama': {}})
        if name == 'api/portable/components':
            return jsonify([])
        if name == 'api/portable/document':
            return '', 404
        return send_from_directory(STATIC, name)

    class Quiet(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    server = make_server('127.0.0.1', 0, app, threaded=True, request_handler=Quiet)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    browser = subprocess.Popen([
        str(edge), '--headless=new', '--disable-gpu', '--no-first-run',
        '--disable-background-networking', '--no-default-browser-check', '--no-proxy-server',
        '--disable-extensions', '--user-data-dir=' + str(tmp_path / 'edge'),
        f'http://127.0.0.1:{server.server_port}/',
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert finished.wait(25), (
            f'Edge did not report rendered instructions (process status {browser.poll()}, requests={requests})'
        )
        assert result == ['current-job-edge-passed'], result[0]
    finally:
        browser.terminate()
        browser.wait(timeout=10)
        server.shutdown()
        thread.join()
        server.server_close()


def test_settings_draft_controls_in_all_languages(tmp_path):
    if os.name != 'nt':
        pytest.skip('Portable interface is rendered with Edge on Windows')
    edge = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft/Edge/Application/msedge.exe'
    if not edge.is_file():
        pytest.skip('Microsoft Edge is unavailable')

    app = Flask(__name__)
    result, saves = [], []
    finished = threading.Event()
    harness = r'''<!doctype html><meta charset="utf-8"><iframe width="860" height="600"></iframe><script>
const frame = document.querySelector('iframe');
frame.onload = async () => {
    const w = frame.contentWindow;
    const $ = id => w.document.getElementById(id);
    const tick = () => new Promise(resolve => setTimeout(resolve, 25));
    const until = async predicate => {
        for (let i = 0; i < 80; i++) {
            if (predicate()) return;
            await tick();
        }
        throw Error('Timed out waiting for Settings');
    };
    const check = (condition, detail) => { if (!condition) throw Error(detail); };
    const field = (id, value) => {
        const element = $(id);
        element.value = value;
        element.dispatchEvent(new Event(element.tagName === 'SELECT' ? 'change' : 'input', {bubbles:true}));
    };
    try {
        await until(() => !$('frontierProvider').disabled && !$('judgeModel').disabled);
        const save = $('saveSettings');
        const discard = $('discardSettings');
        const remember = $('translationApiKeyRemember');
        check(save.disabled && discard.disabled && !remember.checked, 'Buttons and key default');
        for (const code of ['en','ru','es','fr','zh-CN','ar']) {
            field('translationBackend', 'openai_compatible');
            field('refinementMode', 'skip');
            remember.click();
            await w.tolmachPreviewLocale(code);
            check(remember.checked && $('refinementMode').value === 'skip', code + ' lost draft');
            const catalog = await (await fetch('/locales/' + code + '.json')).json();
            check(save.textContent === catalog['settings.save_settings'] && !save.disabled, code + ' save');
            check(discard.textContent === catalog['settings.discard_changes'] && !discard.disabled, code + ' discard');
            check(remember.labels[0].textContent === catalog['settings.remember_api_key'], code + ' remember');
            check(w.document.dir === (code === 'ar' ? 'rtl' : 'ltr'), code + ' direction');
            const key = $('translationApiKey');
            const eye = key.nextElementSibling.getBoundingClientRect();
            const input = key.getBoundingClientRect();
            check(eye.left >= input.right - parseFloat(w.getComputedStyle(key).paddingRight), code + ' eye overlap');
            w.scrollTo(0, 1000);
            await tick();
            check(save.getBoundingClientRect().top >= 0 && save.getBoundingClientRect().bottom < 140,
                code + ' sticky controls');
            discard.click();
            await until(() => w.i18n.locale === 'en');
            check(save.disabled && !remember.checked && $('refinementMode').value === 'auto', code + ' restore');
        }
        field('glossaryBackend', 'custom_api');
        field('translationBackend', 'openai_compatible');
        field('refinementMode', 'skip');
        field('judgeModel', 'second:8b');
        field('frontierModel', 'frontier-fixture');
        field('frontierApiReasoningEffort', 'high');
        check(!$('frontierApiReasoningEffort').querySelector('[value=high]').disabled, 'High unavailable');
        check($('frontierApiReasoningEffort').querySelector('[value=max]').disabled, 'Max unavailable on fixture');
        field('translationApiKey', 'synthetic-in-ui');
        remember.click();
        const pending = w.tolmachCanLeaveSettings();
        check($('leaveSettingsDialog').open, 'Leave prompt');
        $('leaveSettingsDialog').querySelector('[value=stay]').click();
        check(!await pending && remember.checked, 'Leave prompt lost draft');
        save.click();
        await until(() => $('settingsMessage').textContent.includes('storage'));
        check(!$('settingsMessage').hidden && $('translationApiKey').value === 'synthetic-in-ui'
            && remember.checked && !save.disabled, 'Failed save lost draft');
        save.click();
        await until(() => $('saveStatus').textContent === 'Settings saved');
        check(save.disabled && discard.disabled && !$('translationApiKey').value, 'Saved state');
        await fetch('/test-result', {method:'POST', body:'settings-passed'});
    } catch (error) {
        await fetch('/test-result', {method:'POST', body:error.stack || String(error)});
    }
};
frame.src = '/settings.html';
</script>'''

    @app.get('/')
    def harness_page():
        return harness

    @app.get('/settings.html')
    def settings_page():
        return (STATIC / 'settings.html').read_text(encoding='utf-8').replace(
            '<head>', '<head><script>window.chrome.webview={postMessage(){}};</script>', 1,
        )

    @app.get('/api/portable/preferences')
    def preferences():
        return jsonify({})

    @app.route('/api/portable/settings', methods=['GET', 'POST'])
    def settings():
        if request.method == 'POST':
            saves.append(request.get_json())
            if len(saves) == 1:
                return jsonify(error='storage_failed'), 500
            return jsonify(preferences=saves[-1]['preferences'], keys={})
        return jsonify(preferences={}, keys={})

    @app.get('/models')
    def models():
        return jsonify(models=[{'name': 'first:8b'}, {'name': 'second:8b'}])

    @app.get('/frontier-providers')
    def providers():
        return jsonify(providers=[{'id': 'openai', 'label': 'OpenAI', 'model': 'sample',
                                    'effort_rules': [['frontier-', ['high']]]}])

    @app.post('/test-result')
    def report():
        result.append(request.get_data(as_text=True))
        finished.set()
        return '', 204

    @app.get('/<path:name>')
    def asset(name):
        if name == 'api/portable/components':
            return jsonify([])
        return send_from_directory(STATIC, name)

    server = make_server('127.0.0.1', 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        with subprocess.Popen([
            str(edge), '--headless=new', '--disable-gpu', '--no-first-run', '--no-proxy-server',
            '--disable-background-networking', '--disable-extensions', '--user-data-dir=' + str(tmp_path / 'edge'),
            f'http://127.0.0.1:{server.server_port}/',
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as browser:
            try:
                assert finished.wait(25), 'Edge did not report the Settings UI result'
                assert result == ['settings-passed']
            finally:
                browser.terminate()
                browser.wait(timeout=10)
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
    assert len(saves) == 2 and saves[0] == saves[1]
    assert saves[1]['preferences'] == {'translationBackend': 'openai_compatible', 'glossaryBackend': 'custom_api',
                                      'refinementMode': 'skip', 'judgeModel': 'second:8b',
                                      'frontierModel:openai': 'frontier-fixture', 'frontierApiReasoningEffort': 'high'}
    assert saves[1]['keys']['translation']['remember'] is True


@pytest.mark.parametrize('code', LANGUAGES)
def test_catalog_keys_and_parameters(code):
    english, translated = catalog('en'), catalog(code)
    assert translated.keys() == english.keys(), (
        sorted(english.keys() - translated.keys()), sorted(translated.keys() - english.keys()),
    )
    for key, source in english.items():
        target = translated[key]
        if isinstance(source, dict):
            assert isinstance(target, dict) and 'other' in target and target.keys() <= LANGUAGES[code], key
            variants = target.values()
            source = source['other']
        else:
            variants = [target]
        for text in variants:
            assert isinstance(text, str) and text.strip() and '\ufffd' not in text, key
            assert not re.search(r'\?{2,}|(?<=\w)\?(?=\w)', text), key
            source_tokens = set(slots_and_variables(source))
            translated_tokens = set(slots_and_variables(text))
            assert source_tokens <= translated_tokens, key
            runtime_args = RUNTIME_UI_ARGS.get(key, set()) if code != 'en' else set()
            assert translated_tokens - source_tokens == runtime_args, key
            assert all(name in text for name in PROTECTED.findall(source)), key


def test_review_walkthrough_names_the_actual_controls():
    # Matching keys and placeholders alone cannot detect shifted button labels.
    for code in LANGUAGES:
        strings = catalog(code)
        walkthrough = strings['guide.in_review_desk_start_with_needs']
        for key in ('home.needs_review', 'home.review_chunk_automatically', 'home.review_all_automatically'):
            assert strings[key].removesuffix(' (API)') in walkthrough, (code, key)
        assert strings['home.save_final'] in strings['guide.apply_changes_one_finding_apply_proposed'], code


def test_static_labels_match_the_initial_translation_guard():
    """i18n.paint leaves changed labels alone to avoid overwriting live data."""
    english = catalog('en')
    for page in STATIC.glob('*.html'):
        source = page.read_text(encoding='utf-8')
        for key, initial in re.findall(r'data-i18n="([\w.]+)"[^>]*>([^<]+)</', source):
            if initial.strip() and '{' not in english[key]:
                assert ' '.join(html.unescape(initial).split()) == english[key], (page.name, key)


def test_all_pages_and_native_launchers_use_bundled_catalogs():
    english = catalog('en')
    expected_pages = {'index', 'guide', 'settings', 'glossary-manager', 'logs'}
    for page in expected_pages:
        contents = (STATIC / f'{page}.html').read_text(encoding='utf-8')
        assert '<script src="/i18n.js"></script>' in contents
        assert 'class="brand"' in contents
    native_files = [ROOT / 'portable' / name for name in ('desktop.py', 'paths.py', 'Launcher.cs')]
    files = [*STATIC.glob('*.html'), *STATIC.glob('*.js'), *native_files]
    markers = r'data-i18n(?:-[a-z-]+)?="([a-z][a-z0-9_]+\.[a-z0-9_]+)"'
    message_calls = r'''i18n\.(?:message|t|html|markup)\(\s*['"]([a-z_]+\.[a-z0-9_]+)['"](?!\s*\+)'''
    binding_calls = r'''i18n\.bind\([^\n]*?,\s*['"]([a-z_]+\.[a-z0-9_]+)['"]'''
    native_refs = r'''['"](desktop\.[a-z_]+)['"]'''
    for file in files:
        contents = file.read_text(encoding='utf-8')
        refs = set()
        for expression in (markers, message_calls, binding_calls, native_refs):
            refs.update(re.findall(expression, contents))
        refs.discard('desktop.log')
        assert refs <= english.keys(), (file.name, sorted(refs - english.keys()))


def test_portable_source_staging_includes_localization(tmp_path):
    from portable.build import copy_sources

    copy_sources(tmp_path)
    staged = tmp_path / 'src' / 'static'
    for name in ['i18n.js', 'i18n.css', *(f'locales/{code}.json' for code in LANGUAGES)]:
        assert (staged / name).read_bytes() == (STATIC / name).read_bytes()
    assert (tmp_path / 'localization.py').is_file()
