"""Build a Windows x64 onedir distribution from pinned Python and wheels."""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path


PORTABLE = Path(__file__).resolve().parent
REPO = PORTABLE.parent
BUILD = REPO / 'build'
DOWNLOADS = BUILD / 'portable-downloads'
WHEELS = BUILD / 'portable-wheels312'
DIST = REPO / 'dist'
RELEASE = 'TolmachEX-Portable-win-x64'
PYTHON_ZIP = 'python-3.12.10-embed-amd64.zip'
PYTHON_DIGEST = '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'
PROXY_SOURCE = 'proxy_tools-0.1.0.tar.gz'
PROXY_DIGEST = 'ccb3751f529c047e2d8a58440d86b205303cf0fe8146f784d1cbcd94f0a28010'
CORE_LOCK = PORTABLE / 'requirements-lock.txt'


def digest(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def fetch(destination, url, expected):
    if not destination.is_file() or digest(destination) != expected:
        with urllib.request.urlopen(url, timeout=90) as response:
            with destination.open('wb') as file:
                shutil.copyfileobj(response, file)
        if digest(destination) != expected:
            raise RuntimeError(f'SHA-256 mismatch: {destination.name}')


def pip(python, *args, **kwargs):
    env = dict(os.environ, PIP_CONFIG_FILE=os.devnull, SOURCE_DATE_EPOCH='1767225600',
               TEMP=str(BUILD), TMP=str(BUILD))
    subprocess.run([str(python), '-m', 'pip', '--isolated', '--disable-pip-version-check',
                    '--cache-dir', str(DOWNLOADS / 'pip-cache'), *map(str, args)],
                   env=env, check=True, **kwargs)


def get_wheels():
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    WHEELS.mkdir(parents=True, exist_ok=True)
    expected = {
        row.split('--hash=sha256:')[1].strip()
        for row in CORE_LOCK.read_text(encoding='ascii').splitlines() if row.strip()
    }
    cached = {digest(path): path for path in WHEELS.glob('*.whl')}
    if not expected.issubset(cached):
        pip(sys.executable, 'download', '--only-binary=:all:', '--no-deps',
            '--platform', 'win_amd64', '--python-version', '3.12', '--implementation', 'cp',
            '--abi', 'cp312', '--require-hashes', '--index-url', 'https://pypi.org/simple',
            '--dest', WHEELS, '-r', CORE_LOCK)
        cached = {digest(path): path for path in WHEELS.glob('*.whl')}
    if not expected.issubset(cached):
        raise RuntimeError('One or more required wheels did not match the build lock.')
    proxy = WHEELS / 'proxy_tools-0.1.0-py3-none-any.whl'
    if not proxy.is_file():
        with tempfile.TemporaryDirectory(dir=BUILD) as folder:
            requirements = Path(folder) / 'proxy-source.txt'
            requirements.write_text(f'proxy_tools==0.1.0 --hash=sha256:{PROXY_DIGEST}\n', encoding='ascii')
            pip(sys.executable, 'download', '--no-deps', '--no-binary=:all:',
                '--require-hashes', '--index-url', 'https://pypi.org/simple',
                '--dest', DOWNLOADS, '-r', requirements)
        source = DOWNLOADS / PROXY_SOURCE
        if digest(source) != PROXY_DIGEST:
            raise RuntimeError('Unexpected proxy_tools source archive.')
        pip(sys.executable, 'wheel', '--no-deps', '--wheel-dir', WHEELS,
            '--index-url', 'https://pypi.org/simple', source)
    return [cached[sha] for sha in sorted(expected)] + [proxy]


def copy_sources(app):
    def exclude(folder, names):
        types = {'.py', '.md', '.html', '.css', '.js', '.svg', '.png'}
        return [name for name in names if name.startswith(('.', '__pycache__')) or
                ((Path(folder) / name).is_file() and Path(name).suffix not in types)]

    shutil.copytree(REPO / 'src', app / 'src', ignore=exclude)
    for name in ('desktop.py', 'server.py', 'paths.py', 'components.py', 'verify_component.py',
                 'requirements-neural.txt'):
        shutil.copy2(PORTABLE / name, app / name)


def archive(root, destination, paths, prefix=''):
    with zipfile.ZipFile(destination, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as result:
        for path in sorted(paths, key=lambda item: item.as_posix()):
            result.write(path, prefix + path.relative_to(root).as_posix())


def source_release(stage):
    names = ('LICENSE', 'README.md', 'DISCLAIMER.md', 'pyproject.toml', 'requirements-core.txt',
             'requirements.txt', 'requirements-dev.txt', 'launch.py', 'Launch Book-Translator.bat',
             'Launch Book-Translator.command', 'Launch Book-Translator.sh', 'install.sh')
    paths = [REPO / name for name in names]
    paths.extend(path for path in PORTABLE.iterdir()
                 if path.is_file() and path.suffix in {'.py', '.cs', '.md', '.txt', '.manifest'})
    paths.extend(REPO / 'src' / path.relative_to(stage / 'runtime' / 'app' / 'src')
                 for path in (stage / 'runtime' / 'app' / 'src').rglob('*') if path.is_file())
    archive(REPO, stage / 'SOURCE.zip', paths)


def build():
    if sys.platform != 'win32' or sys.version_info < (3, 12):
        raise RuntimeError('The build requires Windows and Python 3.12 or newer.')
    DIST.mkdir(exist_ok=True)
    final = DIST / RELEASE
    output = DIST / (RELEASE + '.zip')
    if final.exists() or output.exists():
        raise FileExistsError('Move the previous distribution and ZIP away from dist before rebuilding.')
    wheels = get_wheels()
    python_archive = DOWNLOADS / PYTHON_ZIP
    fetch(python_archive, 'https://www.python.org/ftp/python/3.12.10/' + PYTHON_ZIP, PYTHON_DIGEST)
    with tempfile.TemporaryDirectory(dir=BUILD, prefix='portable-release-') as temporary:
        stage = Path(temporary) / RELEASE
        runtime = stage / 'runtime'
        with zipfile.ZipFile(python_archive) as bundle:
            bundle.extractall(runtime)
        (runtime / 'python312._pth').write_text(
            'python312.zip\n.\nsite-packages\napp\n', encoding='ascii',
        )
        pip_wheel = next(item for item in wheels if item.name.startswith('pip-'))
        with zipfile.ZipFile(pip_wheel) as bundle:
            bundle.extractall(runtime / 'site-packages')
        pip(runtime / 'python.exe', 'install', '--no-index', '--no-deps', '--no-compile',
            '--target', runtime / 'site-packages', *(item for item in wheels if item != pip_wheel))
        copy_sources(runtime / 'app')
        compiler = (Path(os.environ['WINDIR']) / 'Microsoft.NET' / 'Framework64'
                    / 'v4.0.30319' / 'csc.exe')
        launcher = stage / 'TolmachEX.exe'
        subprocess.run([str(compiler), '/nologo', '/target:winexe', '/platform:x64', '/optimize+',
                        '/reference:System.Windows.Forms.dll', '/out:' + str(launcher),
                        str(PORTABLE / 'Launcher.cs')], check=True)
        shutil.copy2(launcher, stage / 'Import Legacy Data.exe')
        shutil.copy2(PORTABLE / 'PORTABLE.md', stage / 'PORTABLE.md')
        shutil.copy2(REPO / 'LICENSE', stage / 'LICENSE')
        shutil.copy2(REPO / 'DISCLAIMER.md', stage / 'DISCLAIMER.md')
        (stage / 'THIRD-PARTY-NOTICES.txt').write_text(
            'TolmachEX is based on book-translator by KazKozDev. See SOURCE.zip and LICENSE.\n'
            'Python copyright and license: runtime/LICENSE.txt.\n'
            'Bundled Python packages: runtime/site-packages/*.dist-info, including license files and metadata.\n'
            'Microsoft WebView2 Runtime is provided by Microsoft and maintained independently.\n',
            encoding='utf-8',
        )
        source_release(stage)
        packed = Path(temporary) / output.name
        archive(stage, packed, (item for item in stage.rglob('*') if item.is_file()), RELEASE + '/')
        stage.rename(final)
        packed.rename(output)
    print(output)


if __name__ == '__main__':
    build()
