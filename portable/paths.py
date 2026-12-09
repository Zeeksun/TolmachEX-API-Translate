"""Root-relative paths shared by the shell and the component installer."""

import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path


def write_json(path, value):
    pending = path.with_suffix('.tmp')
    try:
        pending.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


@contextmanager
def instance_lock(root):
    import msvcrt

    with (root / '.tolmachex.lock').open('a+b') as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError('TolmachEX уже работает в этой папке.') from exc
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def configure(root):
    for folder in ('config', 'data', 'components', 'models', 'logs', 'cache', 'temp'):
        (root / folder).mkdir(exist_ok=True)
    temporary = root / 'temp'
    for previous in temporary.glob('session-*'):
        if previous.is_dir() and not _is_link(previous):
            shutil.rmtree(previous, ignore_errors=True)
    scratch = Path(tempfile.mkdtemp(prefix='session-', dir=temporary))
    relative_env = {
        'TOLMACH_PORTABLE_CONFIG': 'config',
        'TOLMACH_PORTABLE_DATA': 'data',
        'TOLMACH_LOG_DIR': 'logs',
        'XDG_CACHE_HOME': 'cache',
        'PIP_CACHE_DIR': 'cache/pip',
        'HF_HOME': 'cache/huggingface',
        'HF_HUB_CACHE': 'models/hub',
        'HUGGINGFACE_HUB_CACHE': 'models/hub',
        'TRANSFORMERS_CACHE': 'models/hub',
        'TORCH_HOME': 'cache/torch',
        'TORCH_EXTENSIONS_DIR': 'cache/torch/extensions',
        'SACREBLEU': 'cache/sacrebleu',
        'MPLCONFIGDIR': 'cache/matplotlib',
        'NUMBA_CACHE_DIR': 'cache/numba',
        'TORCHINDUCTOR_CACHE_DIR': 'cache/torch/inductor',
        'TRITON_CACHE_DIR': 'cache/torch/triton',
    }
    for name, folder in relative_env.items():
        os.environ[name] = str(root / folder)
    for name in ('HF_TOKEN_PATH', 'HF_ASSETS_CACHE', 'HF_XET_CACHE', 'HF_ENDPOINT', 'SENTENCE_TRANSFORMERS_HOME',
                 'WEBVIEW2_BROWSER_EXECUTABLE_FOLDER', 'WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'):
        os.environ.pop(name, None)
    os.environ.update({
        'HOST': '127.0.0.1',
        'TMP': str(scratch),
        'TEMP': str(scratch),
        'TMPDIR': str(scratch),
        'HF_HUB_OFFLINE': '1',
        'HF_HUB_DISABLE_TELEMETRY': '1',
        'HF_HUB_DISABLE_XET': '1',
        'TOKENIZERS_PARALLELISM': 'false',
        'PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION': 'python',
        'WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS': '--no-proxy-server --disable-background-networking',
        'WEBVIEW2_USER_DATA_FOLDER': str(scratch / 'webview2'),
    })
    tempfile.tempdir = str(scratch)
    return scratch


def import_legacy(source, root):
    """Snapshot an old checkout into an unused Portable directory."""
    source = source.resolve(strict=True)
    if source == root or not (source / 'translations.db').is_file():
        raise ValueError('Выберите папку исходной версии, содержащую translations.db.')
    destinations = {
        'translations.db': 'data/translations.db',
        'cache.db': 'data/cache.db',
        'uploads': 'data/uploads',
        'translations': 'data/translations',
        'books': 'data/books',
        'glossaries': 'data/glossaries',
        'logs': 'logs',
        'models': 'models',
    }
    with tempfile.TemporaryDirectory(prefix='legacy-', dir=root / 'temp') as temporary:
        staged = Path(temporary)
        files = []
        for name, relative in destinations.items():
            original = source / name
            target = staged / relative
            if not original.exists():
                continue
            if name.endswith('.db'):
                target.parent.mkdir(parents=True, exist_ok=True)
                with closing(sqlite3.connect(original.as_uri() + '?mode=ro', uri=True)) as db:
                    with closing(sqlite3.connect(target)) as backup:
                        db.backup(backup)
                        if backup.execute('PRAGMA quick_check').fetchone() != ('ok',):
                            raise sqlite3.DatabaseError('Проверка копии SQLite не пройдена.')
                files.append(target)
            else:
                # Mirror regular user files. Linked external folders can be moved
                # separately under the user's control.
                for directory, subfolders, names in os.walk(original):
                    subfolders[:] = [
                        folder for folder in subfolders
                        if not _is_link(Path(directory) / folder)
                    ]
                    for filename in names:
                        item = Path(directory) / filename
                        if _is_link(item) or not item.is_file():
                            continue
                        copy = target / item.relative_to(original)
                        copy.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(item, copy)
                        files.append(copy)
        if any((root / file.relative_to(staged)).exists() for file in files):
            raise FileExistsError('В Portable уже есть данные. Для импорта распакуйте ZIP в новую папку.')
        committed = []
        try:
            for file in files:
                destination = root / file.relative_to(staged)
                destination.parent.mkdir(parents=True, exist_ok=True)
                file.rename(destination)
                committed.append(destination)
        except OSError:
            for item in reversed(committed):
                item.unlink()
            raise


def _is_link(path):
    return path.is_symlink() or path.is_junction()
