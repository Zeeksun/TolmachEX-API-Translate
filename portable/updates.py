"""Discover, download and stage a complete Windows Portable release."""

import hashlib
import http.client
import json
import logging
import os
import re
import shutil
import ssl
import stat
import subprocess
import threading
import urllib.error
import urllib.request
import zipfile
import zlib
from dataclasses import dataclass
from urllib.parse import urlsplit

from app_version import APP_VERSION, VERSION_FILE, archive_name, read_version


REPOSITORY = 'Zeeksun/TolmachEX-API-Translate'
RELEASES = f'https://api.github.com/repos/{REPOSITORY}/releases'
DOWNLOADS = f'https://github.com/{REPOSITORY}/releases/download/'
CDN_HOSTS = {'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}
PROGRAM_FILES = {
    'TolmachEX.exe', 'Import Legacy Data.exe', 'PORTABLE.md', 'LICENSE',
    'DISCLAIMER.md', 'THIRD-PARTY-NOTICES.txt', 'SOURCE.zip',
}
PACKAGE_VERSION = f'runtime/app/src/{VERSION_FILE}'
REQUIRED_FILES = PROGRAM_FILES | {
    'runtime/TolmachEX.Desktop.exe', 'runtime/TolmachEX.Desktop.exe.config',
    'runtime/TolmachEX.Update.exe', 'runtime/python3.dll', 'runtime/app/desktop.py',
    'runtime/app/server.py', 'runtime/app/updates.py', 'runtime/app/src/translator.py',
    PACKAGE_VERSION,
}
REQUIRED_FILES.update(f'runtime/app/src/static/{file}' for file in (
    'index.html', 'guide.html', 'settings.html', 'logs.html', 'glossary-manager.html',
    'update.js', 'portable.js', 'i18n.js', 'i18n.css',
    *(f'locales/{code}.json' for code in ('en', 'ru', 'es', 'fr', 'zh-CN', 'ar')),
))
CHUNK = 256 * 1024
RESERVE = 16 * 1024 * 1024
MAX_UNPACKED = 16 * 1024**3
UNSAFE_PATH = re.compile(r'[<>:"|?*\\\x00-\x1f]|[. ]$')
DEVICE = re.compile(r'(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])$', re.I)


class UpdateError(Exception):
    """The exception value is a localization key suffix."""


@dataclass(frozen=True)
class Release:
    tag: str
    name: str
    size: int
    digest: str
    url: str
    notes: str


def version_tuple(text):
    if not isinstance(text, str) or not re.fullmatch(r'v?[0-9]{1,9}(?:\.[0-9]{1,9}){1,2}', text):
        return None
    parts = tuple(map(int, text.removeprefix('v').split('.')))
    return (*parts, *(0 for _ in range(3 - len(parts))))


def select_release(releases, current=APP_VERSION):
    best = None
    newest = version_tuple(current.split('-beta.', 1)[0])
    for item in releases:
        if (not isinstance(item, dict) or item.get('draft') is not False
                or item.get('prerelease') is not False or not item.get('published_at')):
            continue
        tag = item.get('tag_name')
        version = version_tuple(tag)
        if version is None or version <= newest:
            continue
        # v1.0 shipped before the archive gained a patch component. The
        # next two-part tag, v1.1, already used v1.1.0 in its filename.
        name = 'TolmachEX-v1.0-Windows-x64-Portable.zip' if tag == 'v1.0' else archive_name(tag) + '.zip'
        url = f'{DOWNLOADS}{tag}/{name}'
        assets = item.get('assets')
        for asset in assets if isinstance(assets, list) else ():
            if (not isinstance(asset, dict) or asset.get('name') != name
                    or asset.get('state') != 'uploaded' or asset.get('browser_download_url') != url):
                continue
            size, digest = asset.get('size'), asset.get('digest')
            if (type(size) is not int or not 0 < size < 2 * 1024**3 or not isinstance(digest, str)
                    or not re.fullmatch(r'sha256:[a-fA-F0-9]{64}', digest)):
                continue
            notes = item.get('body')
            best = Release(tag, name, size, digest[7:].lower(), url,
                           notes[:125_000] if isinstance(notes, str) else '')
            newest = version
            break
    return best


class GitHubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        origin = urlsplit(req.full_url)
        if (not (req.full_url.startswith(DOWNLOADS) or origin.netloc in CDN_HOSTS)
                or target.scheme != 'https' or target.netloc not in CDN_HOSTS):
            raise UpdateError('network')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def github_open(url, *, api=False):
    if not (url.startswith(RELEASES + '?') if api else url.startswith(DOWNLOADS)):
        raise UpdateError('network')
    headers = {'User-Agent': f'TolmachEX/{APP_VERSION}', 'Accept-Encoding': 'identity'}
    if api:
        headers.update({'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'})
    opener = urllib.request.build_opener(
        GitHubRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )
    return opener.open(urllib.request.Request(url, headers=headers), timeout=12)


def check_release(open_url=github_open):
    releases = []
    page = 1
    while True:
        with open_url(f'{RELEASES}?per_page=100&page={page}', api=True) as response:
            body = response.read(24 * 1024**2 + 1)
            if len(body) > 24 * 1024**2:
                raise UpdateError('network')
            batch = json.loads(body)
            if not isinstance(batch, list):
                raise UpdateError('network')
            releases.extend(batch)
            if 'rel="next"' not in response.headers.get('Link', ''):
                break
            page += 1
    return select_release(releases)


def is_link(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return bool(stat.S_ISLNK(info.st_mode) or
                getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def require_space(folder, size):
    if shutil.disk_usage(folder).free < size + RESERVE:
        raise UpdateError('space')


def download(release, path, cancelled, progress, open_url=github_open):
    require_space(path.parent, release.size)
    digest = hashlib.sha256()
    received = 0
    try:
        with open_url(release.url) as response, path.open('xb') as output:
            while True:
                cancelled()
                try:
                    chunk = response.read1(CHUNK)
                except (OSError, http.client.HTTPException) as exc:
                    raise UpdateError('network') from exc
                if not chunk:
                    break
                received += len(chunk)
                if received > release.size:
                    raise UpdateError('integrity')
                output.write(chunk)
                digest.update(chunk)
                progress(received)
    except (urllib.error.URLError, http.client.HTTPException) as exc:
        raise UpdateError('network') from exc
    if received != release.size or digest.hexdigest() != release.digest:
        raise UpdateError('integrity')


def archive_entries(bundle, release):
    prefix = release.name.removesuffix('.zip')
    files = set()
    names = {}
    entries = []
    for entry in bundle.infolist():
        parts = entry.orig_filename.removesuffix('/').split('/')
        if (parts[0] != prefix or any(not part or part in {'.', '..'} or UNSAFE_PATH.search(part)
                                     or DEVICE.fullmatch(part.split('.')[0].rstrip(' ')) for part in parts)):
            raise UpdateError('archive')
        kind = stat.S_IFMT(entry.external_attr >> 16)
        if (kind not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
                or entry.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT or entry.flag_bits & 1):
            raise UpdateError('archive')
        relative = '/'.join(parts[1:])
        if len(parts) == 1:
            if entry.is_dir():
                continue
            raise UpdateError('archive')
        if parts[1] not in PROGRAM_FILES | {'runtime'}:
            raise UpdateError('archive')
        if parts[1] in PROGRAM_FILES and (len(parts) != 2 or entry.is_dir()):
            raise UpdateError('archive')
        for n in range(2, len(parts) + 1):
            actual = '/'.join(parts[1:n])
            parent_or_directory = n < len(parts) or entry.is_dir()
            previous = names.setdefault(actual.casefold(), (actual, parent_or_directory))
            if previous != (actual, parent_or_directory):
                raise UpdateError('archive')
        if not entry.is_dir():
            if relative in files:
                raise UpdateError('archive')
            files.add(relative)
            entries.append((entry, parts[1:]))
    if not REQUIRED_FILES.issubset(files):
        raise UpdateError('archive')
    return entries


def unpack(path, stage, release, cancelled):
    try:
        with zipfile.ZipFile(path) as bundle:
            entries = archive_entries(bundle, release)
            unpacked = sum(entry.file_size for entry, _ in entries)
            if unpacked > MAX_UNPACKED:
                raise UpdateError('archive')
            require_space(path.parent, unpacked + 65536 * len(entries))
            stage.mkdir()
            for entry, parts in entries:
                cancelled()
                destination = stage.joinpath(*parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(entry) as source, destination.open('xb') as output:
                    while chunk := source.read(CHUNK):
                        cancelled()
                        output.write(chunk)
            if version_tuple(read_version(stage / PACKAGE_VERSION)) != version_tuple(release.tag):
                raise UpdateError('archive')
    except (ValueError, zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, zlib.error) as exc:
        raise UpdateError('archive') from exc


class Updates:
    def __init__(self, root, *, trial=False):
        self.root = root
        self.folder = root / 'temp' / 'update'
        self.apply_marker = self.folder / 'apply'
        self.trial = trial
        self.lock = threading.Lock()
        self.cancelled = threading.Event()
        self.worker = None
        self.release = None
        self.phase = 'idle'
        self.received = 0

    @classmethod
    def for_installation(cls, root, entrypoint, **kwargs):
        # A private preview is updated by extracting a separate archive.
        if '-beta.' in APP_VERSION:
            return None
        runtime = root / 'runtime'
        if (os.name == 'nt' and entrypoint == runtime / 'app' / 'desktop.py'
                and (runtime / 'TolmachEX.Update.exe').is_file() and (root / 'TolmachEX.exe').is_file()):
            return cls(root, **kwargs)
        return None

    @property
    def validating(self):
        return (self.trial and self.apply_marker.is_file()
                and not (self.folder / 'committed').is_file())

    def check(self):
        def worker():
            try:
                release = check_release()
            except Exception:
                logging.warning('Could not check the official TolmachEX release', exc_info=True)
                release = None
            finally:
                with self.lock:
                    self.release = release
                    self.phase = 'idle'

        self.phase = 'checking'
        threading.Thread(target=worker, name='tolmach-update-check', daemon=True).start()

    def status(self, *, consume_result=False):
        with self.lock:
            release = self.release
            result = self.root / 'temp' / 'update-rolled-back'
            rolled_back = consume_result and result.is_file()
            if rolled_back:
                try:
                    result.unlink()
                except OSError:
                    logging.warning('Could not clear the update result', exc_info=True)
            return {
                'available': {'version': release.tag.removeprefix('v'), 'size': release.size,
                              'notes': release.notes} if release else None,
                'current': APP_VERSION, 'phase': self.phase, 'received': self.received,
                'validating': self.validating, 'rolledBack': rolled_back,
            }

    def start(self, version):
        with self.lock:
            if (not self.release or version != self.release.tag.removeprefix('v')
                    or self.phase in {'ready', 'restarting'} or (self.worker and self.worker.is_alive())):
                raise UpdateError('unavailable')
            self.received = 0
            self.phase = 'downloading'
            self.cancelled.clear()
            self.worker = threading.Thread(target=self.prepare, args=(self.release,), daemon=True)
            self.worker.start()

    def cancel(self):
        with self.lock:
            if self.phase != 'restarting':
                self.cancelled.set()
                if self.phase == 'ready':
                    self.phase = 'cancelled'
                    try:
                        shutil.rmtree(self.folder)
                    except OSError:
                        logging.warning('Could not remove the cancelled update', exc_info=True)

    def shutdown(self):
        self.cancel()
        if self.worker:
            self.worker.join()

    def prepare(self, release):
        def cancelled():
            if self.cancelled.is_set():
                raise UpdateError('cancelled')

        def progress(received):
            with self.lock:
                self.received = received

        cleanup = False
        try:
            if (is_link(self.folder.parent) or is_link(self.folder) or self.apply_marker.exists()):
                raise UpdateError('files')
            if self.folder.exists():
                shutil.rmtree(self.folder)
            self.folder.mkdir()
            cleanup = True
            path = self.folder / release.name
            download(release, path, cancelled, progress)
            with self.lock:
                self.phase = 'verifying'
            unpack(path, self.folder / 'stage', release, cancelled)
            path.unlink()
            with self.lock:
                cancelled()
                self.phase = 'ready'
            return
        except UpdateError as exc:
            phase = str(exc)
            if phase != 'cancelled':
                logging.warning('Could not prepare the TolmachEX update: %s', phase, exc_info=True)
        except Exception:
            phase = 'files'
            logging.exception('Could not prepare the TolmachEX update')
        if cleanup:
            shutil.rmtree(self.folder, ignore_errors=True)
        with self.lock:
            self.phase = phase

    def handoff(self):
        with self.lock:
            if self.phase != 'ready':
                raise UpdateError('unavailable')
            worker = self.folder.parent / 'update-worker.exe'
            pending = worker.with_suffix('.tmp')
            source = self.root / 'runtime' / 'TolmachEX.Update.exe'
            published = False
            try:
                if any(is_link(path) for path in (self.folder.parent, self.folder, worker, pending, source)):
                    raise OSError('Unexpected link in update paths')
                shutil.copyfile(source, pending)
                pending.replace(worker)
                with self.apply_marker.open('x') as marker:
                    published = True
                    marker.flush()
                    os.fsync(marker.fileno())
                subprocess.Popen([str(worker)], cwd=self.root, creationflags=subprocess.CREATE_NO_WINDOW)
            except OSError as exc:
                if published:
                    self.apply_marker.unlink(missing_ok=True)
                raise UpdateError('files') from exc
            self.phase = 'restarting'
