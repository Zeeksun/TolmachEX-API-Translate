"""Read the version shared by the browser, desktop, terminal, and build."""

import re
from pathlib import Path


VERSION_FILE = 'static/version.js'


def read_version(path):
    source = path.read_text(encoding='ascii').strip()
    match = re.fullmatch(r"const TOLMACHEX_VERSION = '([0-9]+\.[0-9]+(?:\.[0-9]+(?:-beta\.[1-9][0-9]*)?)?)';", source)
    if not match:
        raise ValueError(f'Invalid application version in {path.name}')
    return match[1]


def archive_name(version):
    number = version.removeprefix('v')
    if len(number.split('.')) == 2:
        number += '.0'
    return f'TolmachEX-v{number}-Windows-x64-Portable'


APP_VERSION = read_version(Path(__file__).parent / VERSION_FILE)
RELEASE_VERSION = APP_VERSION + '.0' if APP_VERSION.count('.') == 1 else APP_VERSION
