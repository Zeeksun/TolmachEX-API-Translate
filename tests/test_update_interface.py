import os
import subprocess
import threading
from pathlib import Path

import pytest
from flask import Flask, jsonify, request, send_from_directory
from werkzeug.serving import WSGIRequestHandler, make_server


STATIC = Path(__file__).resolve().parents[1] / 'src' / 'static'
PAGES = ['index.html', 'settings.html', 'guide.html', 'glossary-manager.html', 'logs.html']
HARNESS = r"""
<!doctype html><meta charset="utf-8"><pre id="result">running</pre>
<script>
const result = document.getElementById('result');
function report(text) {
    result.textContent = text;
    return fetch('/test-result', {method: 'POST', body: text});
}
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
function check(condition, message) { if (!condition) throw Error(message); }
async function until(get, name) {
    for (let attempt = 0; attempt < 100; ++attempt) {
        const found = get();
        if (found) return found;
        await wait(20);
    }
    throw Error('Timed out: ' + name);
}
async function show() {
    const frame = document.createElement('iframe');
    frame.style.cssText = 'width: 100%; height: 600px';
    document.body.append(frame);
    for (const page of ['index.html', 'settings.html', 'guide.html', 'glossary-manager.html', 'logs.html']) {
        frame.src = '/' + page;
        await new Promise(resolve => frame.onload = resolve);
        const doc = frame.contentDocument;
        const ui = frame.contentWindow.i18n;
        const button = await until(() => doc.querySelector('.portable-update-button'), page);
        const picker = doc.querySelector('.brand .language-picker');
        check(picker.nextElementSibling === button, page + ' button position');
        button.click();
        const dialog = await until(() => doc.querySelector('dialog[open].portable-update-dialog'), page + ' dialog');
        const notes = dialog.querySelector('.portable-release-notes');
        check(notes.textContent.includes('<img') && !notes.querySelector('img') &&
              !frame.contentWindow.ranReleaseNote, page + ' release notes must be text');
        for (const code of ['en', 'ru', 'es', 'fr', 'zh-CN', 'ar']) {
            await ui.setLocale(code);
            const catalog = await (await fetch('/locales/' + code + '.json')).json();
            const clean = text => text.replace(/[⁦-⁩]/g, '');
            check(clean(button.lastChild.textContent) === catalog['update.button'].replace('{version}', 'v1.10.0'),
                  page + ' ' + code + ' update label');
            check(doc.documentElement.dir === (code === 'ar' ? 'rtl' : 'ltr'), page + ' direction');
            check(button.getBoundingClientRect().left >= picker.getBoundingClientRect().right,
                  page + ' ' + code + ' button remains to the right');
            check(dialog.querySelector('h2').textContent === catalog['update.title'], page + ' dialog label');
        }
        doc.documentElement.classList.remove('theme-dark');
        const before = frame.contentWindow.getComputedStyle(dialog).backgroundColor;
        doc.documentElement.classList.add('theme-dark');
        check(before !== frame.contentWindow.getComputedStyle(dialog).backgroundColor, page + ' dark theme');
        dialog.querySelector('.portable-update-actions button:last-child').click();
        check(!dialog.open, page + ' cancellation');
    }
    frame.src = '/guide.html?noUpdate=1';
    await new Promise(resolve => frame.onload = resolve);
    await wait(100);
    check(!frame.contentDocument.querySelector('.portable-update-tools'), 'no empty space without update');
    await report('update-interface-passed');
}
show().catch(error => report(error.stack));
</script>
"""


class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


def test_update_button_and_dialog_in_edge(tmp_path):
    if os.name != 'nt':
        pytest.skip('Portable UI is exercised with Edge on Windows')
    edge = (Path(os.environ['ProgramFiles(x86)']) / 'Microsoft/Edge/Application/msedge.exe')
    if not edge.is_file():
        pytest.skip('Microsoft Edge is unavailable')

    app = Flask(__name__)
    preferences = {}
    writes = []
    browser_result = []
    finished = threading.Event()
    empty = {'available': None, 'current': '1.0.1', 'phase': 'idle', 'received': 0}
    available = dict(empty, available={
        'version': '1.10.0', 'size': 1000000, 'notes': '<img src=x onerror="window.ranReleaseNote=true">',
    })

    @app.get('/')
    def harness():
        return HARNESS

    @app.post('/test-result')
    def report():
        browser_result.append(request.get_data(as_text=True))
        finished.set()
        return '', 204

    @app.route('/api/portable/preferences', methods=['GET', 'POST'])
    def prefs():
        if request.method == 'POST':
            preferences.update(request.get_json())
        return jsonify(preferences)

    @app.get('/api/portable/update')
    def update_status():
        return jsonify(empty if 'noUpdate=1' in (request.referrer or '') else available)

    @app.post('/api/portable/update/<action>')
    def update_action(action):
        writes.append(action)
        return jsonify(available)

    @app.get('/<path:name>')
    def app_asset(name):
        if name in PAGES:
            page = (STATIC / name).read_text(encoding='utf-8')
            # Simulate the WebView marker injected before page scripts run.
            return page.replace('<head>', '<head><script>window.chrome.webview = {};</script>', 1)
        if name == 'api/portable/components':
            return jsonify([])
        if name == 'api/portable/document':
            return '', 404
        if name in ('models', 'metrics', 'frontier-providers', 'translations', 'api/glossary-manager'):
            return jsonify({'models': [], 'translations': [], 'providers': [], 'glossaries': [],
                            'languages': {}, 'modes': [], 'ollama': {}})
        return send_from_directory(STATIC, name)

    server = make_server('127.0.0.1', 0, app, threaded=True, request_handler=Quiet)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        browser = subprocess.Popen([
            str(edge), '--headless=new', '--disable-gpu', '--no-first-run',
            '--disable-background-networking', '--no-default-browser-check', '--no-proxy-server',
            '--disable-extensions', '--user-data-dir=' + str(tmp_path / 'edge'),
            '--window-size=1280,900', f'http://127.0.0.1:{server.server_port}/',
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            assert finished.wait(25), f'Edge did not report a result (process status {browser.poll()})'
            assert browser_result == ['update-interface-passed'], browser_result[0]
        finally:
            browser.terminate()
            browser.wait(timeout=10)
        assert not writes
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
