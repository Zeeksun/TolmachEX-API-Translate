import hashlib
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import threading
import time
import urllib.error
import zipfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask

from portable import updates
from portable.build import compile_native


def release(tag='v1.10.0', *, body=None, **overrides):
    name = updates.archive_name(tag) + '.zip'
    return {
        'tag_name': tag, 'draft': False, 'prerelease': False, 'published_at': '2026-01-01',
        'body': '<b>Release notes</b>', 'assets': [{
            'name': name, 'size': len(body) if body else 42, 'state': 'uploaded',
            'browser_download_url': f'{updates.DOWNLOADS}{tag}/{name}',
            'digest': 'sha256:' + (hashlib.sha256(body).hexdigest() if body else '1' * 64),
        }],
        **overrides,
    }


def test_stable_release_selection_uses_numeric_versions_and_exact_assets():
    assert updates.select_release([release('v1.9.9'), release('v1.8.0')], '1.9.9') is None
    valid = release()
    missing_digest = release('v9.0.0')
    del missing_digest['assets'][0]['digest']
    substituted = release('v8.0.0')
    substituted['assets'][0]['browser_download_url'] = valid['assets'][0]['browser_download_url']
    assert updates.select_release([
        valid, release('v1.9.0'), release('v10.0.0', prerelease=True),
        release('v11.0.0', draft=True), release('v12.0.0', published_at=None),
        release('v13.0.0-beta.1'), release('v14.0.0', assets=[]), missing_digest, substituted,
    ], '1.9.9').tag == 'v1.10.0'
    assert updates.version_tuple('v1.2.10') > updates.version_tuple('1.2.9')
    assert updates.version_tuple('v1.2') == updates.version_tuple('1.2.0')
    assert updates.version_tuple('v1.1') < updates.version_tuple('v1.1.1')
    first = release('v1.0')
    original = 'TolmachEX-v1.0-Windows-x64-Portable.zip'
    first['assets'][0].update(name=original, browser_download_url=f'{updates.DOWNLOADS}v1.0/{original}')
    assert updates.select_release([first], '0.9.0').name == original
    assert updates.select_release([release('v1.1')], '1.0.1').name == 'TolmachEX-v1.1.0-Windows-x64-Portable.zip'
    assert updates.select_release([release('v2.0.0')], '1.2.1').tag == 'v2.0.0'


def test_private_beta_isolated_from_stable_updates(tmp_path, monkeypatch):
    from app_version import read_version
    version = tmp_path / 'version.js'
    version.write_text("const TOLMACHEX_VERSION = '1.3.0-beta.1';", encoding='ascii')
    beta = read_version(version)
    assert beta == '1.3.0-beta.1'
    assert updates.archive_name(beta) == 'TolmachEX-v1.3.0-beta.1-Windows-x64-Portable'
    assert updates.select_release([release('v'+beta)], '1.2.1') is None
    monkeypatch.setattr(updates, 'APP_VERSION', beta)
    runtime = tmp_path / 'runtime'
    runtime.mkdir()
    (runtime/'TolmachEX.Update.exe').touch()
    (tmp_path/'TolmachEX.exe').touch()
    assert updates.Updates.for_installation(tmp_path, runtime/'app'/'desktop.py') is None


def test_release_api_is_public_and_paginates_without_following_external_urls():
    calls = []

    def fake_open(url, *, api):
        assert api
        calls.append(url)
        if len(calls) == 1:
            response = io.BytesIO(json.dumps([release('v3.0.0', prerelease=True)]).encode())
            response.headers = {'Link': '<https://ignored.invalid>; rel="next"'}
        else:
            response = io.BytesIO(json.dumps([release('v2.10.0')]).encode())
            response.headers = {}
        return response

    assert updates.check_release(fake_open).tag == 'v2.10.0'
    assert calls == [f'{updates.RELEASES}?per_page=100&page={page}' for page in [1, 2]]


def test_unavailable_github_is_silent_and_does_not_retry(tmp_path, monkeypatch, caplog):
    calls = []

    def offline():
        calls.append(True)
        raise urllib.error.HTTPError(updates.RELEASES, 403, 'rate limit', {}, None)

    monkeypatch.setattr(updates, 'check_release', offline)
    manager = updates.Updates(tmp_path)
    manager.check()
    wait_until(lambda: manager.status()['phase'] == 'idle')
    for _ in range(3):
        assert manager.status()['available'] is None
    assert calls == [True]
    assert 'Could not check the official TolmachEX release' in caplog.text


def make_zip(path, extra=None, *, version='1.10'):
    package_version = version if len(version.split('.')) == 3 else version + '.0'
    prefix = updates.archive_name(package_version) + '/'
    with zipfile.ZipFile(path, 'w') as package:
        for name in sorted(updates.REQUIRED_FILES):
            content = (f"const TOLMACHEX_VERSION = '{version}';"
                       if name == updates.PACKAGE_VERSION else name)
            package.writestr(prefix + name, content)
        if extra:
            extra(package, prefix)
    return updates.select_release([release('v' + package_version, body=path.read_bytes())], '1.0.1')


def test_extract_complete_archive_and_enforce_package_version(tmp_path):
    path = tmp_path / 'package.zip'
    info = make_zip(path)
    stage = tmp_path / 'stage'
    updates.unpack(path, stage, info, lambda: None)
    assert sorted(p.relative_to(stage).as_posix() for p in stage.rglob('*') if p.is_file()) == sorted(
        updates.REQUIRED_FILES,
    )
    info = make_zip(path, version='1.9.0')
    # Keep the archive tag at v1.10.0 so only its embedded version is wrong.
    prefix = updates.archive_name('1.10.0') + '/'
    with zipfile.ZipFile(path, 'w') as package:
        for name in sorted(updates.REQUIRED_FILES):
            content = ("const TOLMACHEX_VERSION = '1.9.0';"
                       if name == updates.PACKAGE_VERSION else name)
            package.writestr(prefix + name, content)
    info = updates.select_release([release('v1.10.0', body=path.read_bytes())], '1.0.1')
    with pytest.raises(updates.UpdateError, match='^archive$'):
        updates.unpack(path, tmp_path / 'mismatch', info, lambda: None)


@pytest.mark.parametrize('bad_name', [
    '../outside.txt', 'runtime/../outside.txt', 'runtime/..\\outside.txt',
    'runtime/COM1.txt', 'runtime/COM¹.txt', 'runtime/bad:stream', 'runtime/a. /b',
    'runtime/App/TolmachEX.bin', 'runtime/apP', 'config/preferences.json', 'data/translations.db',
])
def test_archive_rejects_unsafe_and_conflicting_paths(tmp_path, bad_name):
    path = tmp_path / 'package.zip'
    info = make_zip(path, lambda package, prefix: package.writestr(prefix + bad_name, 'bad'))
    with pytest.raises(updates.UpdateError, match='^archive$'):
        updates.unpack(path, tmp_path / 'stage', info, lambda: None)
    assert not (tmp_path / 'stage').exists()


def test_archive_rejects_links_and_invalid_zip(tmp_path):
    path = tmp_path / 'package.zip'

    def symlink(package, prefix):
        link = zipfile.ZipInfo(prefix + 'runtime/link')
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        package.writestr(link, '../../outside')

    info = make_zip(path, symlink)
    for content in [path.read_bytes(), b'not a zip']:
        path.write_bytes(content)
        with pytest.raises(updates.UpdateError, match='^archive$'):
            updates.unpack(path, tmp_path / 'stage', info, lambda: None)


def test_download_checks_hash_size_cancellation_and_space(tmp_path, monkeypatch):
    payload = b'fixture archive bytes'
    candidate = updates.select_release([release(body=payload)], '1.0.1')
    received = []
    path = tmp_path / 'archive.zip'
    updates.download(candidate, path, lambda: None, received.append, lambda _: io.BytesIO(payload))
    assert received == [len(payload)]
    assert path.read_bytes() == payload
    with pytest.raises(updates.UpdateError, match='^integrity$'):
        updates.download(candidate, tmp_path / 'bad.zip', lambda: None, received.append,
                         lambda _: io.BytesIO(payload[::-1]))

    def cancel():
        raise updates.UpdateError('cancelled')

    with pytest.raises(updates.UpdateError, match='^cancelled$'):
        updates.download(candidate, tmp_path / 'cancelled.zip', cancel, received.append,
                         lambda _: io.BytesIO(payload))
    monkeypatch.setattr(updates.shutil, 'disk_usage', lambda _: SimpleNamespace(free=0))
    with pytest.raises(updates.UpdateError, match='^space$'):
        updates.download(candidate, tmp_path / 'no-space.zip', lambda: None, received.append)


def test_active_jobs_block_the_install_and_recheck_after_finishing(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(updates.__file__).parent))
    from server import DesktopServer
    from updates import Updates

    (tmp_path / 'config').mkdir()
    manager = Updates(tmp_path)
    handoff = []
    monkeypatch.setattr(manager, 'handoff', lambda: handoff.append(True))
    jobs = {'book': threading.Event()}
    backend = SimpleNamespace(app=Flask(__name__), RUN_PAUSE_LOCK=threading.Lock(),
                              RUN_PAUSE_EVENTS=jobs, SHUTDOWN_REQUESTED=threading.Event())
    service = DesktopServer(backend, tmp_path, manager)
    service.thread.start()
    try:
        client = service.app.test_client()
        endpoint = '/api/portable/update/install'
        base = {'base_url': service.origin, 'headers': {'X-Tolmach-Session': service.token}}
        assert client.post(endpoint, json={'confirmed': False}, **base).status_code == 400
        assert client.post(endpoint, json={'confirmed': True}, **base).json == {'error': 'busy'}
        assert not handoff
        jobs.clear()
        service.components.installing = 'example'
        assert client.post(endpoint, json={'confirmed': True}, **base).json == {'error': 'busy'}
        service.components.installing = None
        # A waiting character-assisted draft still owns its records after the
        # worker exits. Installing can be retried after refinement or Skip.
        backend.DB_PATH = tmp_path / 'translations.db'
        with sqlite3.connect(backend.DB_PATH) as db:
            db.execute('CREATE TABLE character_runs(locked INTEGER)')
            db.execute('INSERT INTO character_runs VALUES (1)')
        assert client.post(endpoint, json={'confirmed': True}, **base).json == {'error':'busy'}
        with sqlite3.connect(backend.DB_PATH) as db:
            db.execute('UPDATE character_runs SET locked=0')
        assert client.post(endpoint, json={'confirmed': True}, **base).status_code == 200
        assert handoff and service.update_restart.is_set()
        assert client.post('/api/portable/preferences', json={'theme': 'dark'}, **base).status_code == 503
    finally:
        service.close()


def test_trial_boot_requires_readable_application_databases(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(updates.__file__).parent))
    from server import DesktopServer
    from updates import Updates

    (tmp_path / 'config').mkdir()
    manager = Updates(tmp_path, trial=True)
    manager.folder.mkdir(parents=True)
    manager.apply_marker.touch()
    backend = SimpleNamespace(
        app=Flask(__name__), RUN_PAUSE_LOCK=threading.Lock(), RUN_PAUSE_EVENTS={},
        SHUTDOWN_REQUESTED=threading.Event(), DB_PATH=tmp_path / 'translations.db',
        CACHE_DB_PATH=tmp_path / 'cache.db',
    )
    with closing(sqlite3.connect(backend.DB_PATH)) as db:
        db.execute('CREATE TABLE translations (id INTEGER, status TEXT)')
    service = DesktopServer(backend, tmp_path, manager)
    service.thread.start()
    try:
        client = service.app.test_client()
        base = {'base_url': service.origin, 'headers': {'X-Tolmach-Session': service.token}}
        boot = '/api/portable/update/boot'
        prefs = '/api/portable/preferences'
        assert client.post(prefs, json={'theme': 'dark'}, **base).status_code == 503
        assert client.post(boot, json={}, **base).status_code == 500
        assert not (manager.folder / 'boot-ok').exists()
        with closing(sqlite3.connect(backend.CACHE_DB_PATH)) as db:
            db.execute('CREATE TABLE translation_cache (id INTEGER)')
        with sqlite3.connect(backend.DB_PATH) as db:
            db.execute('CREATE TABLE character_schema(version INTEGER)')
            db.execute('INSERT INTO character_schema VALUES (3)')
        assert client.post(boot, json={}, **base).status_code == 409
        assert not (manager.folder / 'boot-ok').exists()
        from character_store import VERSION
        with sqlite3.connect(backend.DB_PATH) as db:
            db.execute('UPDATE character_schema SET version=?',(VERSION,))
            db.execute('CREATE TABLE character_runs(snapshot TEXT)')
            db.execute('CREATE TABLE character_rechecks(snapshot TEXT)')
            db.execute('CREATE TABLE character_suggestions(token TEXT)')
        assert client.post(boot, json={}, **base).status_code == 500
        assert not (manager.folder / 'boot-ok').exists()
        from character_prepare import add_schema as add_preparation_schema
        from character_verification import add_schema as add_verification_schema
        from character_store import add_series_schema
        with sqlite3.connect(backend.DB_PATH) as db:
            add_preparation_schema(db)
            add_verification_schema(db)
        assert client.post(boot, json={}, **base).status_code == 500
        assert not (manager.folder / 'boot-ok').exists()
        with sqlite3.connect(backend.DB_PATH) as db:
            add_series_schema(db)
        assert client.post(boot, json={}, **base).status_code == 200
        assert (manager.folder / 'boot-ok').is_file()
        (manager.folder / 'committed').touch()
        assert client.post(prefs, json={'theme': 'dark'}, **base).status_code == 200
    finally:
        service.close()


def wait_until(predicate, timeout=15):
    stop = time.monotonic() + timeout
    while time.monotonic() < stop:
        if predicate():
            return
        time.sleep(0.05)
    pytest.fail('Operation did not reach the expected state')


@pytest.fixture(scope='module')
def executables(tmp_path_factory):
    if os.name != 'nt':
        pytest.skip('Native Portable updater runs on Windows')
    compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    if not compiler.is_file():
        pytest.skip('Windows .NET Framework compiler is unavailable')
    folder = tmp_path_factory.mktemp('update-windows')
    (folder / 'runtime').mkdir()
    compile_native(folder, compiler)
    source = folder / 'Fixture.cs'
    source.write_text(r'''
using System;
using System.IO;
using System.Threading;
class Fixture
{
    static void Main(string[] args)
    {
        string version = File.ReadAllText(@"runtime\version");
        if (version == "old")
        {
            File.WriteAllText("old-restarted", version);
            return;
        }
        if (Array.IndexOf(args, "--update-trial") < 0)
            return;
        string behavior = File.ReadAllText("fixture-mode");
        if (behavior != "success")
        {
            File.WriteAllText(@"data\translations.db", "changed during migration");
            File.Delete(@"data\translations.db-wal");
            File.WriteAllText(@"data\cache.db-journal", "new sidecar");
            File.WriteAllText(@"config\preferences.json", "changed during migration");
        }
        File.WriteAllText("new-started", version);
        if (behavior == "interrupted")
            Thread.Sleep(60000);
        if (behavior != "success")
            return;
        File.WriteAllText(@"temp\update\boot-ok", version);
        for (int attempt = 0; attempt < 200 && Directory.Exists(@"temp\update"); attempt++)
            Thread.Sleep(50);
        File.WriteAllText("new-confirmed", version);
    }
}
''', encoding='utf-8')
    fixture = folder / 'runtime' / 'TolmachEX.Desktop.exe'
    subprocess.run([str(compiler), '/nologo', '/target:winexe', '/platform:x64', f'/out:{fixture}',
                    str(source)], check=True)
    return folder


@pytest.mark.parametrize('outcome', ['success', 'failed', 'interrupted', 'locked'])
def test_native_replacement_and_recovery_with_user_data(tmp_path, executables, outcome):
    root = tmp_path / 'TolmachEX – тестовая папка'
    root.mkdir()
    worker = root / 'temp' / 'update-worker.exe'
    transaction = worker.parent / 'update'
    stage = transaction / 'stage'
    stage.mkdir(parents=True)
    for folder, version in [(root, 'old'), (stage, 'new')]:
        shutil.copytree(executables / 'runtime', folder / 'runtime')
        (folder / 'runtime' / 'version').write_text(version)
        shutil.copyfile(executables / 'TolmachEX.exe', folder / 'TolmachEX.exe')
        for name in updates.PROGRAM_FILES - {'TolmachEX.exe', 'THIRD-PARTY-NOTICES.txt'}:
            (folder / name).write_text(version)
    # An absent old file must be removed after rollback.
    (stage / 'THIRD-PARTY-NOTICES.txt').write_text('new')
    if outcome == 'success':
        # A long dependency filename fits in the transaction, but not if
        # cleanup adds a GUID to the path before walking the old runtime.
        backup_runtime = transaction / 'backup' / 'runtime'
        dependency = 'x' * max(1, 225 - len(str(backup_runtime))) + '.dll'
        (root / 'runtime' / dependency).write_bytes(b'old dependency')
    (root / 'fixture-mode').write_text(outcome)
    persistent = [
        'config/preferences.json', 'config/window.json',
        'data/translations.db', 'data/translations.db-wal',
        'data/cache.db', 'data/glossaries/book.json', 'data/glossaries/shared.json', 'data/workspace/book.txt',
        'data/translations/draft.txt', 'data/uploads/source.txt', 'components/neural/.verified.json',
        'models/weights.bin', 'logs/app.log', 'cache/other.bin', 'my own file.txt',
    ]
    for relative in persistent:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(relative.encode())
    from portable.settings_store import SettingsStore

    vault = SettingsStore(root / 'config')
    base = 'https://api.openai.com/v1'
    vault.apply({'refinementMode': 'skip'}, {'translation': {
        'action': 'replace', 'binding': base, 'remember': True, 'value': 'fixture-updater-key',
    }}, {})
    encrypted_settings = vault.path.read_bytes()
    shutil.copyfile(executables / 'runtime' / 'TolmachEX.Update.exe', worker)
    (transaction / 'apply').touch()
    handle = (root / 'LICENSE').open('rb') if outcome == 'locked' else None
    try:
        with subprocess.Popen([str(worker)], cwd=root) as process:
            try:
                if outcome == 'interrupted':
                    wait_until(lambda: (root / 'new-started').is_file())
                    process.kill()
                process.wait(timeout=20)
            finally:
                if process.poll() is None:
                    process.kill()
    finally:
        if handle:
            handle.close()
    if outcome == 'interrupted':
        # Recovery is reached through the real launcher, even after it was replaced.
        with subprocess.Popen([str(root / 'TolmachEX.exe')], cwd=root) as launcher:
            try:
                assert launcher.wait(timeout=10) == 0
            finally:
                if launcher.poll() is None:
                    launcher.kill()
    if outcome == 'success':
        wait_until(lambda: (root / 'new-confirmed').exists())
        assert (root / 'runtime' / 'version').read_text() == 'new'
        assert (root / 'THIRD-PARTY-NOTICES.txt').is_file()
        assert not (root / 'temp' / 'update-rolled-back').exists()
    else:
        wait_until(lambda: (root / 'old-restarted').exists())
        assert (root / 'runtime' / 'version').read_text() == 'old'
        assert (root / 'temp' / 'update-rolled-back').is_file()
        assert not (root / 'THIRD-PARTY-NOTICES.txt').exists()
    assert not transaction.exists()
    assert not any(entry.is_dir() for entry in worker.parent.iterdir())
    for relative in persistent:
        assert (root / relative).read_bytes() == relative.encode()
    assert vault.path.read_bytes() == encrypted_settings
    assert SettingsStore(root / 'config').key_for('translation', base, 'chat_completions') == 'fixture-updater-key'
    assert not (root / 'data' / 'cache.db-journal').exists()
