import io
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from flask import Flask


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
        response = requests.post(base + '/session', headers=headers, timeout=3, json={
            'key': 'translationApiKey', 'value': 'synthetic-secret',
        })
        assert response.json() == 'synthetic-secret'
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
        assert requests.post(base + '/session', headers=new_headers, timeout=3,
                             json={'key': 'translationApiKey'}).json() is None
    finally:
        restarted.close()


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
