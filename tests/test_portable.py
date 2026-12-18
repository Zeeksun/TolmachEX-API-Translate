import io
import sqlite3
import sys
import threading
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from flask import Flask, g, request


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'portable'))
    import components
    import paths
    import server
    return SimpleNamespace(components=components, paths=paths, server=server)


def portable_root(tmp_path):
    root = tmp_path / 'TolmachEX — тест'
    root.mkdir()
    for folder in ('config', 'data', 'components', 'models', 'logs', 'cache', 'temp'):
        (root / folder).mkdir()
    return root


def test_native_dialogs_use_the_portable_interface_language(tmp_path, modules):
    from localization import language, translate

    root = portable_root(tmp_path)
    assert language(root) == 'en'
    assert translate(root, 'brand.descriptor') == 'Book Translator'
    modules.paths.write_json(root / 'config' / 'preferences.json', {'interfaceLanguage': 'ar'})
    assert language(root) == 'ar'
    assert translate(root, 'brand.descriptor') == 'مترجم الكتب'
    assert '\u2068fixture:9b\u2069' in translate(root, 'desktop.start_failed', details='fixture:9b')
    modules.paths.write_json(root / 'config' / 'preferences.json', {'interfaceLanguage': ['ar']})
    assert language(root) == 'en'


def test_loopback_credentials_and_port_independent_workspace(tmp_path, modules):
    root = portable_root(tmp_path)

    def launch():
        app = Flask(__name__)
        app.get('/')(lambda: 'TolmachEX')
        backend = SimpleNamespace(app=app, RUN_PAUSE_LOCK=threading.Lock(),
                                  RUN_PAUSE_EVENTS={}, SHUTDOWN_REQUESTED=threading.Event())
        desktop = modules.server.DesktopServer(backend, root)
        desktop.thread.start()
        return desktop

    app = launch()
    headers = {'X-Tolmach-Session': app.token}
    try:
        assert requests.get(app.origin, timeout=3).status_code == 403
        assert requests.get(app.origin, headers=headers, timeout=3).status_code == 200
        assert requests.get(app.origin, headers=dict(headers, Origin='https://invalid.test'),
                            timeout=3).status_code == 403
        base = app.origin + '/api/portable'
        prefs = requests.post(base + '/preferences', headers=headers, timeout=3, json={
            'theme': 'dark', 'translationModel': 'example', 'interfaceLanguage': 'ar',
            'translationApiKey': 'synthetic-secret',
            'translationApiBaseUrl': 'https://account:secret@invalid.test/v1',
        })
        assert prefs.json() == {'theme': 'dark', 'translationModel': 'example', 'interfaceLanguage': 'ar'}
        invalid = requests.post(base + '/preferences', headers=headers, timeout=3,
                                json={'interfaceLanguage': '../en'})
        assert invalid.json()['interfaceLanguage'] == 'ar'
        response = requests.post(base + '/settings', headers=headers, timeout=3, json={
            'preferences': {}, 'keys': {'translation': {'action': 'replace', 'remember': False,
                'binding': 'https://api.openai.com/v1', 'value': 'synthetic-secret'}},
        })
        assert response.ok and response.json()['keys']['translation']['available']
        assert 'synthetic-secret' not in response.text
        assert requests.put(base + '/document', headers=headers, timeout=3, files={
            'file': ('Книга с пробелами.txt', io.BytesIO(b'Example book')),
        }).status_code == 204
    finally:
        app.close()
    with pytest.raises(requests.ConnectionError):
        requests.get(app.origin, timeout=1)
    assert 'synthetic-secret' not in (root / 'config' / 'preferences.json').read_text(encoding='utf-8')

    restarted = launch()
    try:
        new_headers = {'X-Tolmach-Session': restarted.token}
        base = restarted.origin + '/api/portable'
        assert requests.get(base + '/preferences', headers=headers, timeout=3).status_code == 403
        prefs = requests.get(base + '/preferences', headers=new_headers, timeout=3).json()
        assert prefs == {'theme': 'dark', 'translationModel': 'example', 'interfaceLanguage': 'ar'}
        assert requests.get(base + '/document', headers=new_headers, timeout=3).content == b'Example book'
        assert requests.get(base + '/settings', headers=new_headers, timeout=3).json()['keys'] == {}
    finally:
        restarted.close()


@pytest.mark.skipif(sys.platform != 'win32', reason='Requires the Windows user DPAPI')
def test_settings_transaction_and_bound_dpapi_keys(tmp_path, modules, monkeypatch):
    import settings_store

    root = portable_root(tmp_path)
    modules.paths.write_json(root / 'config' / 'preferences.json', {'translationModel': 'legacy:12b'})

    def connect():
        app = Flask(__name__)
        app.post('/uses-key')(lambda: {'matched': g.portable_api_key(
            request.json['role'], request.json['base'], 'responses',
        ) == request.json['expected']})
        backend = SimpleNamespace(app=app, RUN_PAUSE_LOCK=threading.Lock(), RUN_PAUSE_EVENTS={})
        desktop = modules.server.DesktopServer(backend, root)
        desktop.http.server_close()
        client = app.test_client()
        headers = {'X-Tolmach-Session': desktop.token}

        def send(path='/api/portable/settings', **kwargs):
            return client.open(path, headers=headers, base_url=desktop.origin, **kwargs)

        return desktop, send

    def key(binding, remember=True, action='replace', value=''):
        return {'binding': binding, 'remember': remember, 'action': action, 'value': value}

    def save(send, preferences=None, keys=None):
        return send(method='POST', json={'preferences': preferences or {}, 'keys': keys or {}})

    def matched(send, role, base, expected):
        return send('/uses-key', method='POST', json={'role': role, 'base': base, 'expected': expected}).json['matched']

    desktop, send = connect()
    base = 'https://translation.invalid/v1'
    glossary_base = 'https://glossary.invalid/v1'
    secret = 'fixture-translation-4d2ec'
    settings = {'frontierApiReasoningEffort':'high', 'refinementMode': 'manual', 'generalInstructModel': 'fixture:8b', 'judgeModel': 'fixture:12b',
                'verifierModel': 'fixture:14b', 'refinementModel': 'fixture:9b', 'glossaryApiBaseUrl': glossary_base,
                'translationBackend': 'openai_compatible', 'translationApiBaseUrl': base,
                'frontierProvider': 'openai', 'frontierModel:openai': 'fixture-frontier'}
    keys = {'translation': key(base, value=secret),
            'glossary': key(glossary_base, remember=False, value='fixture-glossary-765fc'),
            'frontier:openai': key('openai', value='fixture-verification-e623b'),
            'review:openai': key('openai', value='fixture-review-34eac')}
    invalid = save(send, settings | {'judgeModel': ''}, keys)
    assert invalid.status_code == 400 and invalid.json['field'] == 'judgeModel'
    assert send().json['preferences'] == {'translationModel': 'legacy:12b'}
    assert not desktop.settings_store.path.exists()

    with monkeypatch.context() as patch:
        def fail_encrypt(*args, **kwargs):
            raise OSError('fixture DPAPI unavailable')

        patch.setattr(settings_store, 'dpapi', fail_encrypt)
        assert save(send, settings, keys).json['error'] == 'encryption_failed'
        assert not desktop.settings_store.path.exists()
        assert not desktop.settings_store.session

    saved = save(send, settings, keys)
    assert saved.status_code == 200 and saved.json['preferences'] == {'translationModel': 'legacy:12b'} | settings
    all_secrets = [entry['value'].encode() for entry in keys.values()]
    assert all(value not in saved.data for value in all_secrets)
    assert matched(send, 'translation', base + '/responses', secret)
    assert matched(send, 'glossary', glossary_base, 'fixture-glossary-765fc')
    assert matched(send, 'frontier:openai', '', 'fixture-verification-e623b')
    assert matched(send, 'review:openai', '', 'fixture-review-34eac')
    assert matched(send, 'frontier:anthropic', '', '')
    assert matched(send, 'glossary', base, '')
    assert matched(send, 'translation', 'https://another.invalid/v1', '')
    assert all(value not in path.read_bytes() for path in (root / 'config').iterdir() for value in all_secrets)

    with closing(sqlite3.connect(desktop.settings_store.path)) as db, db:
        db.execute("""CREATE TRIGGER blocked_write BEFORE INSERT ON credentials
            WHEN NEW.role = 'translation' BEGIN SELECT RAISE(ABORT, 'fixture write failure'); END""")
    failed = save(send, {'refinementMode': 'auto', 'judgeModel': 'fixture:2b'}, {
        'translation': key(base, value='fixture-unsaved-after-write-error'),
    })
    assert failed.status_code == 500 and send().json['preferences']['judgeModel'] == 'fixture:12b'
    assert matched(send, 'translation', base, secret)
    with closing(sqlite3.connect(desktop.settings_store.path)) as db, db:
        db.execute('DROP TRIGGER blocked_write')

    desktop, send = connect()
    assert send().json['preferences']['frontierApiReasoningEffort']=='high'
    assert matched(send, 'translation', base, secret)
    assert send().json['preferences']['judgeModel'] == 'fixture:12b'
    assert matched(send, 'glossary', glossary_base, '')
    assert matched(send, 'review:openai', '', 'fixture-review-34eac')
    new_base = 'https://another.invalid/v1'
    changed = save(send, {'translationApiBaseUrl': new_base, 'refinementMode': 'skip'})
    assert changed.status_code == 200 and changed.json['keys']['translation']['saved'] == base
    assert matched(send, 'translation', new_base, '')
    assert save(send, keys={'translation': key(base, action='keep')}).json['error'] == 'invalid_binding'
    assert save(send, {'translationApiBaseUrl': base}, {
        'translation': key(base, remember=False, action='keep'),
        'review:openai': key('openai', remember=False, action='remove'),
    }).status_code == 200
    assert matched(send, 'translation', base, secret)
    assert matched(send, 'review:openai', '', '')

    path = desktop.settings_store.path
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute('SELECT role FROM credentials').fetchall() == [('frontier:openai',)]
        # A blob encrypted with one role as DPAPI entropy cannot be read as another.
        db.execute("UPDATE credentials SET role = 'review:openai'")
    _, send = connect()
    assert matched(send, 'translation', base, '')
    assert matched(send, 'review:openai', '', '')
    assert send().json['keys']['review:openai']['unreadable']
    assert send().json['preferences']['refinementMode'] == 'skip'


def test_settings_retry_with_empty_database(tmp_path, modules):
    from settings_store import SettingsStore

    root = portable_root(tmp_path)
    store = SettingsStore(root / 'config')
    store.path.touch()
    reopened = SettingsStore(root / 'config')
    assert not reopened.read_failed
    reopened.apply({'refinementMode': 'manual'}, {}, {})
    assert SettingsStore(root / 'config').preferences == {'refinementMode': 'manual'}


def test_import_preserves_committed_wal_and_never_overwrites(tmp_path, modules):
    root = portable_root(tmp_path)
    legacy = tmp_path / 'Старый Толмач'
    legacy.mkdir()
    source = legacy / 'translations.db'
    with closing(sqlite3.connect(source)) as db:
        assert db.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
        db.execute('CREATE TABLE translations (title, state)')
        db.execute('INSERT INTO translations VALUES (?, ?)', ('Синтетическая книга', 'interrupted'))
        db.commit()
        assert (legacy / 'translations.db-wal').is_file()
        modules.paths.import_legacy(legacy, root)
        with pytest.raises(FileExistsError):
            modules.paths.import_legacy(legacy, root)
        assert db.execute('SELECT COUNT(*) FROM translations').fetchone() == (1,)
    relocated = root.rename(tmp_path / 'Новая папка с пробелами')
    with closing(sqlite3.connect(relocated / 'data' / source.name)) as db:
        assert db.execute('SELECT * FROM translations').fetchall() == [
            ('Синтетическая книга', 'interrupted'),
        ]


def test_component_failure_retry_and_restart(tmp_path, monkeypatch, modules):
    root = portable_root(tmp_path)
    components = modules.components
    monkeypatch.setattr(components.site, 'addsitedir', lambda *args: None)
    monkeypatch.setenv('PIP_CACHE_DIR', str(root / 'cache' / 'pip'))
    manager = components.Components(root, lambda: False)

    def fail(*args, **kwargs):
        raise components.InstallationError('Network unavailable')

    monkeypatch.setattr(manager, '_run', fail)
    manager.start('labse')
    manager.worker.join(timeout=3)
    assert manager.describe('labse')['status'] == 'Error'
    assert not manager.ready(components.STACK)

    calls = []

    def simulate(argv, phase, **kwargs):
        calls.append(phase)
        if argv[0] == '-m':
            stage = Path(argv[argv.index('--target') + 1])
            for name in ('torch', 'transformers', 'comet'):
                (stage / name).mkdir()
                (stage / name / '__init__.py').touch()
        elif argv[1] == 'labse':
            snapshot = manager._folders('labse')[0] / 'snapshots' / 'test'
            snapshot.mkdir(parents=True)
            (snapshot / 'weights.safetensors').write_bytes(b'synthetic model')

    monkeypatch.setattr(manager, '_run', simulate)
    manager.start('labse')
    manager.worker.join(timeout=3)
    assert len(calls) == 3
    assert manager.describe('labse')['status'] == 'Installed'
    relocated = root.rename(tmp_path / 'Перенесённый Толмач')
    restarted = components.Components(relocated, lambda: False)
    assert restarted.ready('labse')
    restarted.start('labse')
    assert restarted.worker is None
    with pytest.raises(components.InstallationError):
        restarted.remove(components.STACK)
    restarted.remove('labse')
    assert not restarted.ready('labse')
