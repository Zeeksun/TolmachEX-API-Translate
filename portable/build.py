"""Build a Windows x64 onedir distribution from pinned Python and wheels."""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path


PORTABLE = Path(__file__).resolve().parent
REPO = PORTABLE.parent
sys.path.insert(0, str(REPO / 'src'))
from app_version import APP_VERSION, archive_name  # noqa: E402

BUILD = REPO / 'build'
DOWNLOADS = BUILD / 'portable-downloads'
WHEELS = BUILD / 'portable-wheels312'
DIST = REPO / 'dist'
RELEASE = archive_name(APP_VERSION)
PYTHON_ZIP = 'python-3.12.10-embed-amd64.zip'
PYTHON_DIGEST = '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'
PROXY_SOURCE = 'proxy_tools-0.1.0.tar.gz'
PROXY_DIGEST = 'ccb3751f529c047e2d8a58440d86b205303cf0fe8146f784d1cbcd94f0a28010'
CORE_LOCK = PORTABLE / 'requirements-lock.txt'
PYTHON_PATHS = 'python312.zip\n.\nsite-packages\napp\n'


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
            source = DOWNLOADS / PROXY_SOURCE
            if not source.is_file() or digest(source) != PROXY_DIGEST:
                pip(sys.executable, 'download', '--no-deps', '--no-binary=:all:',
                    '--require-hashes', '--index-url', 'https://pypi.org/simple',
                    '--dest', DOWNLOADS, '-r', requirements)
        if digest(source) != PROXY_DIGEST:
            raise RuntimeError('Unexpected proxy_tools source archive.')
        pip(sys.executable, 'wheel', '--no-deps', '--wheel-dir', WHEELS,
            '--index-url', 'https://pypi.org/simple', source)
    return [cached[sha] for sha in sorted(expected)] + [proxy]


def prepared_runtime():
    wheels = get_wheels()
    fingerprint = hashlib.sha256(
        '\n'.join([PYTHON_DIGEST, PYTHON_PATHS, *(digest(wheel) for wheel in wheels)]).encode('ascii'),
    ).hexdigest()
    cache = BUILD / 'portable-runtime'
    runtime = cache / fingerprint
    if runtime.is_dir():
        print('Используется готовый Python и зависимости из кэша.', flush=True)
        return runtime

    print('Подготовка встроенного Python и зависимостей.', flush=True)
    python_archive = DOWNLOADS / PYTHON_ZIP
    fetch(python_archive, 'https://www.python.org/ftp/python/3.12.10/' + PYTHON_ZIP, PYTHON_DIGEST)
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as temporary:
        stage = Path(temporary) / 'runtime'
        with zipfile.ZipFile(python_archive) as bundle:
            bundle.extractall(stage)
        (stage / 'python312._pth').write_text(PYTHON_PATHS, encoding='ascii')
        pip_wheel = next(item for item in wheels if item.name.startswith('pip-'))
        with zipfile.ZipFile(pip_wheel) as bundle:
            bundle.extractall(stage / 'site-packages')
        pip(stage / 'python.exe', 'install', '--no-index', '--no-deps', '--no-compile',
            '--target', stage / 'site-packages', *(item for item in wheels if item != pip_wheel))
        try:
            stage.rename(runtime)
        except FileExistsError:
            # Another build published the same prepared runtime first.
            if not runtime.is_dir():
                raise
    return runtime


def runtime_exclusions(folder, names):
    path = Path(folder)
    if 'site-packages' not in path.parts:
        return []
    # pip writes absolute build-machine paths into its CLI wrappers and
    # direct_url.json. Portable runs the modules via its embedded interpreter.
    return [name for name in names if name in ('tests', '__pycache__')
            or path.name == 'site-packages' and (name in ('bin', 'Scripts') or name.endswith('.whl'))
            or name == 'direct_url.json' and path.name.endswith('.dist-info')
            or path.name in ('_pyinstaller', '__pyinstaller') and name.startswith('test_')]


def copy_sources(app):
    def exclude(folder, names):
        types = {'.py', '.md', '.html', '.css', '.js', '.svg', '.png', '.ico'}
        if Path(folder) == REPO / 'src' / 'static' / 'locales':
            types.add('.json')
        return [name for name in names if name.startswith(('.', '__pycache__')) or
                ((Path(folder) / name).is_file() and Path(name).suffix not in types)]

    shutil.copytree(REPO / 'src', app / 'src', ignore=exclude)
    for name in ('desktop.py', 'server.py', 'settings_store.py', 'paths.py', 'components.py', 'verify_component.py', 'localization.py',
                 'updates.py',
                 'requirements-neural.txt'):
        shutil.copy2(PORTABLE / name, app / name)


def archive(root, destination, paths, prefix=''):
    with zipfile.ZipFile(destination, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as result:
        for path in sorted(paths, key=lambda item: item.as_posix()):
            result.write(path, prefix + path.relative_to(root).as_posix())


def source_release(stage):
    names = ('LICENSE', 'README.md', 'DISCLAIMER.md', 'pyproject.toml', 'requirements-core.txt',
             'requirements.txt', 'requirements-dev.txt', 'launch.py', 'Launch Book-Translator.bat',
             'Launch Book-Translator.command', 'Launch Book-Translator.sh', 'Build-portable.bat',
             'install.sh')
    paths = [REPO / name for name in names]
    paths.extend(REPO.glob('README.*.md'))
    paths.extend([REPO / 'SECURITY.md', REPO / 'CONTRIBUTING.md', REPO / 'CHANGELOG.md'])
    paths.extend((REPO / 'assets' / 'screenshots').glob('*.jpg'))
    paths.extend(path for path in PORTABLE.iterdir()
                 if path.is_file() and (path.name != 'BETA_RU.md' or '-beta.' in APP_VERSION)
                 and path.suffix in {'.py', '.cs', '.md', '.txt', '.manifest', '.config'})
    paths.extend(REPO / 'src' / path.relative_to(stage / 'runtime' / 'app' / 'src')
                 for path in (stage / 'runtime' / 'app' / 'src').rglob('*') if path.is_file())
    archive(REPO, stage / 'SOURCE.zip', paths)


def compile_native(stage, compiler):
    flags = [str(compiler), '/nologo', '/target:winexe', '/platform:x64', '/optimize+',
             '/reference:System.Windows.Forms.dll', '/reference:System.Web.Extensions.dll',
             '/win32icon:' + str(REPO / 'src' / 'static' / 'assets' / 'tolmachex.ico')]
    shared = [str(PORTABLE / name) for name in ('Launcher.cs', 'UpdatePaths.cs')]
    numeric, _, beta = APP_VERSION.partition('-beta.')
    components = numeric.split('.')
    file_version = '.'.join([*components, *(['0'] * (3 - len(components))), beta or '0'])
    metadata = (
        'using System.Reflection;\n'
        f'[assembly: AssemblyVersion("{file_version}")]\n'
        f'[assembly: AssemblyFileVersion("{file_version}")]\n'
        f'[assembly: AssemblyInformationalVersion("{APP_VERSION}")]\n'
        '[assembly: AssemblyTitle("TolmachEX")]\n'
        '[assembly: AssemblyProduct("TolmachEX")]\n'
        '[assembly: AssemblyCompany("Zeeksun")]\n'
    )
    with tempfile.TemporaryDirectory(prefix='tolmachex-version-') as temporary:
        assembly_info = Path(temporary) / 'AssemblyInfo.cs'
        assembly_info.write_text(metadata, encoding='ascii')
        subprocess.run([*flags, '/out:' + str(stage / 'TolmachEX.exe'), *shared,
                        str(assembly_info)], check=True)
        subprocess.run([*flags, '/main:UpdateWorker',
                        '/out:' + str(stage / 'runtime' / 'TolmachEX.Update.exe'),
                        *shared, str(PORTABLE / 'UpdateWorker.cs'),
                        str(PORTABLE / 'TrialProcess.cs'), str(assembly_info)], check=True)


def build(*, make_zip=False):
    if sys.platform != 'win32' or sys.version_info < (3, 12):
        raise RuntimeError('Для сборки нужны Windows x64 и Python 3.12 или новее.')
    compiler = (Path(os.environ['WINDIR']) / 'Microsoft.NET' / 'Framework64'
                / 'v4.0.30319' / 'csc.exe')
    if not compiler.is_file():
        raise RuntimeError(f'Компилятор .NET Framework не найден: {compiler}')
    DIST.mkdir(exist_ok=True)
    dependency_runtime = prepared_runtime()
    final = DIST / datetime.now().strftime('portable-%Y%m%d-%H%M%S-%f')
    with tempfile.TemporaryDirectory(dir=BUILD, prefix='portable-release-') as temporary:
        bundle = Path(temporary) / 'result'
        stage = bundle / 'TolmachEX'
        runtime = stage / 'runtime'
        print('Сборка приложения из текущих исходников.', flush=True)
        shutil.copytree(dependency_runtime, runtime, ignore=runtime_exclusions)
        (runtime / 'pythonw.exe').rename(runtime / 'TolmachEX.Desktop.exe')
        shutil.copy2(PORTABLE / 'TolmachEX.Desktop.exe.config', runtime)
        copy_sources(runtime / 'app')
        launcher = stage / 'TolmachEX.exe'
        compile_native(stage, compiler)
        shutil.copy2(launcher, stage / 'Import Legacy Data.exe')
        shutil.copy2(PORTABLE / 'PORTABLE.md', stage / 'PORTABLE.md')
        if '-beta.' in APP_VERSION:
            shutil.copy2(PORTABLE / 'BETA_RU.md', stage / 'BETA_RU.md')
        shutil.copy2(REPO / 'LICENSE', stage / 'LICENSE')
        shutil.copy2(REPO / 'DISCLAIMER.md', stage / 'DISCLAIMER.md')
        (stage / 'THIRD-PARTY-NOTICES.txt').write_text(
            'TolmachEX is an independently maintained fork of Tolmach Book Translator.\n'
            'TolmachEX modifications and development: Copyright (C) 2026 Zeeksun.\n'
            'Original project: Tolmach Book Translator by Artem Kazakov Kozlov (KazKozDev), Copyright (C) 2024-2026.\n'
            'See SOURCE.zip, DISCLAIMER.md, and LICENSE.\n'
            'Python copyright and license: runtime/LICENSE.txt.\n'
            'Bundled Python packages: runtime/site-packages/*.dist-info, including license files and metadata.\n'
            'proxy_tools 0.1.0: Jonathan Tushman, https://github.com/jtushman/proxy_tools (MIT metadata).\n'
            'Proxy extracted from Werkzeug, copyright (c) 2013 Armin Ronacher, adapted by Jonathan Tushman in 2014.\n'
            'See runtime/site-packages/proxy_tools/__init__.py and the Werkzeug BSD license in its dist-info directory.\n'
            'pywebview includes the Microsoft WebView2 SDK and managed dependencies in webview/lib.\n'
            'Microsoft WebView2 Runtime is provided by Microsoft and maintained independently.\n',
            encoding='utf-8',
        )
        source_release(stage)
        if make_zip:
            print('Создание ZIP дистрибутива.', flush=True)
            package = bundle / (RELEASE + '.zip')
            archive(stage, package,
                    (item for item in stage.rglob('*') if item.is_file()), RELEASE + '/')
            package.with_suffix('.zip.sha256').write_text(
                f'{digest(package)}  {package.name}\n', encoding='ascii',
            )
        bundle.rename(final)
    print(f'Сборка завершена. Приложение: {final / stage.name / launcher.name}')
    if make_zip:
        print(f'ZIP дистрибутива: {final / (RELEASE + ".zip")}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Сборка TolmachEX Portable для Windows x64.')
    parser.add_argument('--zip', action='store_true', help='создать ZIP дистрибутива')
    args = parser.parse_args()
    try:
        build(make_zip=args.zip)
    except (OSError, RuntimeError, subprocess.CalledProcessError, zipfile.BadZipFile) as error:
        sys.exit(f'Ошибка сборки: {error}')
