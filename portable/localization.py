"""Use the same bundled catalogs as the web UI in native Windows dialogs."""

import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from paths import read_json


LANGUAGES = {'en', 'ru', 'es', 'fr', 'zh-CN', 'ar'}
CATALOGS = Path(__file__).resolve().parent / 'src' / 'static' / 'locales'
if not CATALOGS.is_dir():
    CATALOGS = Path(__file__).resolve().parents[1] / 'src' / 'static' / 'locales'


def language(root):
    workflow = root / 'config' / 'workflow-settings.sqlite3'
    if workflow.is_file():
        try:
            with closing(sqlite3.connect(workflow.as_uri() + '?mode=ro', uri=True)) as db:
                entry = db.execute("SELECT value FROM preferences WHERE name = 'interfaceLanguage'").fetchone()
                if entry and entry[0] in LANGUAGES:
                    return entry[0]
        except sqlite3.Error:
            pass
    settings = read_json(root / 'config' / 'preferences.json', {})
    value = settings.get('interfaceLanguage') if isinstance(settings, dict) else None
    return value if isinstance(value, str) and value in LANGUAGES else 'en'


@lru_cache(maxsize=len(LANGUAGES))
def _catalog(code):
    return read_json(CATALOGS / f'{code}.json', {})


def translate(root, key, **values):
    code = language(root)
    text = _catalog(code).get(key) or _catalog('en').get(key) or key
    if code == 'ar':
        values = {name: f'\u2068{value}\u2069' for name, value in values.items()}
    return text.format(**values)
