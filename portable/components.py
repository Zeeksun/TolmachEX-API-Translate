"""Install and validate the optional Windows neural runtime and model groups."""

import errno
import hashlib
import logging
import os
import shutil
import site
import subprocess
import sys
import threading
from pathlib import Path

from paths import read_json, write_json


LOG = logging.getLogger('portable.components')
HERE = Path(__file__).resolve().parent
STACK = 'neural-runtime'
STACK_DOWNLOAD_BYTES = 366_929_406
GROUPS = {
    STACK: ('Neural libraries', 'Shared CPU libraries for local neural features.', ()),
    'local-glossary': (
        'Local glossary preparation', 'GLiNER finds names and BGE-M3 groups related terms.',
        ('urchade/gliner_multi-v2.1', 'BAAI/bge-m3', 'microsoft/mdeberta-v3-base'),
    ),
    'labse': ('LaBSE', 'Checks whether aligned passages retain the same meaning.',
              ('sentence-transformers/LaBSE',)),
    'language-id': ('Language identification', 'Flags passages in the wrong language.',
                    ('papluca/xlm-roberta-base-language-detection',)),
    'comet': ('COMET-Kiwi', 'Estimates translation quality. Requires access to the gated model on Hugging Face.',
              ('Unbabel/wmt22-cometkiwi-da', 'xlm-roberta-large', 'FacebookAI/xlm-roberta-large')),
}
EVALUATION_GROUPS = {
    'labse_alignment': 'labse', 'language_id': 'language-id',
    'comet_kiwi': 'comet', 'comet_kiwi_final': 'comet',
}


class InstallationError(RuntimeError):
    pass


class Components:
    def __init__(self, root, busy, *, trial=False):
        self.root = root
        self.components = root / 'components'
        self.hub = root / 'models' / 'hub'
        self.requirements = HERE / 'requirements-neural.txt'
        pins = self.requirements.read_text(encoding='ascii')
        digest = hashlib.sha256(pins.encode('ascii')).hexdigest()[:12]
        self.runtime = self.components / f'neural-{sys.version_info.major}{sys.version_info.minor}-{digest}'
        self.busy = busy
        self.lock = threading.RLock()
        self.worker = None
        self.installing = None
        self.process = None
        self.cancelled = threading.Event()
        self.phase = ''
        self.hf_token = None
        self.errors = {}
        self.sizes = {}
        pending = self.runtime / '.remove-on-restart'
        if not trial and pending.exists():
            shutil.rmtree(self.runtime)
        if self.ready(STACK):
            site.addsitedir(str(self.runtime))

    def _marker(self, group):
        if group == STACK:
            return self.runtime / '.verified.json'
        return self.components / (group + '.json')

    def _folders(self, group):
        if group == STACK:
            return [self.runtime]
        return [self.hub / ('models--' + model.replace('/', '--')) for model in GROUPS[group][2]]

    def ready(self, group):
        record = read_json(self._marker(group), {})
        if not isinstance(record, dict) or record.get('runtime') != self.runtime.name:
            return False
        try:
            if group == STACK:
                return not (self.runtime / '.remove-on-restart').exists() and all(
                    (self.runtime / path).is_file()
                    for path in ('torch/__init__.py', 'transformers/__init__.py', 'comet/__init__.py')
                )
            return self.ready(STACK) and bool(record['files']) and all(
                (self.hub / path).stat().st_size == size for path, size in record['files']
            )
        except (OSError, KeyError, TypeError, ValueError):
            return False

    def status(self):
        with self.lock:
            return [self.describe(group) for group in GROUPS]

    def describe(self, group):
        name, description, _ = GROUPS[group]
        with self.lock:
            installed = self.ready(group)
            installing = self.installing == group
            error = self.errors.get(group)
            if group not in self.sizes and not self.installing:
                try:
                    self.sizes[group] = sum(
                        item.stat().st_size
                        for folder in self._folders(group) if folder.is_dir()
                        for item in folder.rglob('*') if item.is_file() and not item.is_symlink()
                    )
                except OSError:
                    self.sizes[group] = None
            return {
                'id': group, 'name': name, 'description': description,
                'status': 'Installing' if installing else 'Error' if error else
                'Installed' if installed else 'Not installed',
                'phase': self.phase if installing else error,
                'bytes': self.sizes.get(group),
                'installBusy': self.installing is not None,
                'needsRuntime': group != STACK and not self.ready(STACK),
                'runtimeDownloadBytes': STACK_DOWNLOAD_BYTES if not self.ready(STACK) else 0,
                'pendingRemoval': group == STACK and (self.runtime / '.remove-on-restart').exists(),
            }

    def start(self, group, hf_token=None):
        with self.lock:
            if self.ready(group):
                return
            if self.installing:
                if self.installing == group:
                    return
                raise InstallationError('Wait for the current component installation to finish.')
            if (self.runtime / '.remove-on-restart').exists():
                raise InstallationError('Restart TolmachEX to finish removing the neural libraries.')
            self.cancelled.clear()
            self.hf_token = hf_token
            self.installing = group
            self.errors.pop(group, None)
            self.phase = 'Preparing installation…'
            self.worker = threading.Thread(target=self._install, args=(group,), daemon=True)
            self.worker.start()

    def cancel(self, group=None):
        with self.lock:
            if group is not None and group != self.installing:
                return
            self.cancelled.set()
            if self.process is not None and self.process.poll() is None:
                self.process.terminate()

    def remove(self, group):
        with self.lock:
            if self.installing or self.busy():
                raise InstallationError('Wait for active jobs and installations to finish.')
            if group == STACK:
                if any(self._marker(model).exists() for model in GROUPS if model != STACK):
                    raise InstallationError('Remove the model groups that use these libraries first.')
                if self.runtime.exists():
                    # Loaded DLLs may be locked by Windows until Python exits.
                    (self.runtime / '.remove-on-restart').touch()
            else:
                for folder in self._folders(group):
                    if folder.exists():
                        shutil.rmtree(folder)
                self._marker(group).unlink(missing_ok=True)
            self.errors.pop(group, None)
            self.sizes.pop(group, None)

    def _run(self, argv, phase, *, offline=False):
        with self.lock:
            if self.cancelled.is_set():
                raise InstallationError('Installation cancelled. Downloads can be reused on retry.')
            self.phase = phase
            env = dict(os.environ, HF_HUB_OFFLINE=str(int(offline)),
                       HF_ENDPOINT='https://huggingface.co', PIP_CONFIG_FILE=os.devnull)
            env.pop('HF_HUB_ENABLE_HF_TRANSFER', None)
            if self.hf_token and self.installing == 'comet' and not offline:
                env['HF_TOKEN'] = self.hf_token
            self.process = subprocess.Popen(
                [str(Path(sys.executable).with_name('python.exe')), *argv],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            child = self.process
        output = child.communicate()[0].decode('utf-8', errors='replace').lower()
        with self.lock:
            self.process = None
            if self.cancelled.is_set():
                raise InstallationError('Installation cancelled. Downloads can be reused on retry.')
        if child.returncode:
            if 'no space left' in output or 'not enough space' in output or 'disk full' in output:
                raise OSError(errno.ENOSPC, 'Not enough disk space')
            if 'gatedrepoerror' in output or '401 client error' in output or '403 client error' in output:
                raise InstallationError('Access denied. Confirm Hugging Face access and supply HF_TOKEN.')
            if any(fragment in output for fragment in ('connectionerror', 'timed out', 'failed to connect',
                                                       'name resolution', 'connection refused', 'network')):
                raise InstallationError('Connection failed. Check your internet connection and retry.')
            if 'no matching distribution' in output or 'resolutionimpossible' in output:
                raise InstallationError('No compatible Windows x64 packages were found for these requirements.')
            if 'winerror 126' in output or 'dll load failed' in output:
                raise InstallationError('A Windows library failed to load. Check the Microsoft Visual C++ x64 runtime.')
            LOG.warning('Component step failed (%s, exit %s).', phase, child.returncode)
            raise InstallationError('Component verification failed. Check available memory and retry.')

    def _install(self, group):
        stage = self.components / '.installing'
        try:
            if not self.ready(STACK):
                if stage.exists():
                    shutil.rmtree(stage)
                stage.mkdir()
                self._run([
                    '-m', 'pip', '--isolated', '--disable-pip-version-check', '--no-input',
                    '--cache-dir', os.environ['PIP_CACHE_DIR'], 'install',
                    '--only-binary=:all:', '--index-url', 'https://pypi.org/simple',
                    '--target', str(stage), '--no-compile', '--require-hashes',
                    '-r', str(self.requirements),
                ], 'Downloading and installing neural libraries…')
                self._run([str(HERE / 'verify_component.py'), STACK, str(stage)],
                          'Checking neural libraries…', offline=True)
                with self.lock:
                    write_json(stage / '.verified.json', {'runtime': self.runtime.name})
                    if self.runtime.exists():
                        # Keep a previous copy if a damaged or incomplete install is replaced.
                        import uuid
                        self.runtime.rename(self.components / ('previous-' + uuid.uuid4().hex))
                    stage.rename(self.runtime)
                    site.addsitedir(str(self.runtime))
            if group != STACK:
                command = [str(HERE / 'verify_component.py'), group, str(self.runtime)]
                try:
                    self._run(command, 'Checking locally cached model weights…', offline=True)
                except InstallationError:
                    if self.cancelled.is_set():
                        raise
                    self._run(command, 'Downloading model weights and checking the model…')
                with self.lock:
                    files = [
                        [item.relative_to(self.hub).as_posix(), item.stat().st_size]
                        for folder in self._folders(group)
                        for item in folder.glob('snapshots/**/*') if item.is_file()
                    ]
                    if not files:
                        raise InstallationError('Model files are missing from the local cache.')
                    write_json(self._marker(group), {'runtime': self.runtime.name, 'files': files})
        except InstallationError as exc:
            with self.lock:
                if not self.cancelled.is_set():
                    self.errors[group] = str(exc)
        except OSError as exc:
            LOG.warning('Component storage error (%s, %s).', group, exc.errno)
            with self.lock:
                self.errors[group] = ('Not enough disk space to install this component.'
                                      if exc.errno == errno.ENOSPC or getattr(exc, 'winerror', None) == 112
                                      else 'Could not write component files. Check folder permissions.')
        except Exception:
            LOG.exception('Unexpected installation error (%s).', group)
            with self.lock:
                self.errors[group] = 'Installation failed. Details are in logs/desktop.log.'
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            with self.lock:
                self.installing = None
                self.hf_token = None
                self.sizes.clear()
