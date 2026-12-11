import sqlite3
import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

from glossary_api import SCHEMAS
from glossary_progress import GlossaryProgress, ProgressError, configuration_signature, digest, init_tables


def test_process_exit_rolls_back_active_write_and_releases_book_lock(tmp_path):
    database = tmp_path / 'translations.db'
    with sqlite3.connect(database) as conn:
        init_tables(conn)
    source = str(Path(__file__).resolve().parents[1] / 'src')
    process = subprocess.run([sys.executable, '-B', '-c', '''
import os
import sqlite3
import sys
sys.path.insert(0, sys.argv[1])
from glossary_progress import GlossaryProgress

progress = GlossaryProgress(sys.argv[2], 'book', 'run', 33)
progress.claim()
progress.start('new')
progress.save('extracting', 1, 'prompt', [], {'input_tokens': 10})
conn = sqlite3.connect(sys.argv[2])
conn.execute('BEGIN IMMEDIATE')
conn.execute("UPDATE glossary_preparation_batch SET body='unfinished'")
os._exit(73)
''', source, str(database)], capture_output=True, timeout=20)
    assert process.returncode == 73, process.stderr.decode(errors='replace')

    recovered = GlossaryProgress(database, 'book', 'run', 33)
    recovered.claim()
    try:
        assert recovered.summary()['excerpts'] == 1
        recovered.start('resume')
        assert recovered.load('extracting', 1, 'prompt') == ([], {'input_tokens': 10})
        other = GlossaryProgress(database, 'book', 'another_config', 33)
        with pytest.raises(ProgressError, match='busy'):
            other.claim()
        assert other.summary()['other_config']
    finally:
        recovered.release()


def test_restart_only_replaces_the_confirmed_configuration(tmp_path):
    database = tmp_path / 'translations.db'
    with sqlite3.connect(database) as conn:
        init_tables(conn)
        conn.execute('CREATE TABLE existing_glossary (body TEXT NOT NULL)')
        conn.execute("INSERT INTO existing_glossary VALUES ('original')")
    first = GlossaryProgress(database, 'book', 'first', 1)
    second = GlossaryProgress(database, 'book', 'second', 1)
    for checkpoint in (first, second):
        checkpoint.start('new')
        checkpoint.save('extracting', 1, 'prompt', [], {})
    with pytest.raises(ProgressError, match='confirm_restart'):
        first.start('new')
    first.start('restart')
    assert first.load('extracting', 1, 'prompt') is None
    assert second.load('extracting', 1, 'prompt') == ([], {})
    with sqlite3.connect(database) as conn:
        assert conn.execute('SELECT body FROM existing_glossary').fetchone() == ('original',)
        conn.execute("UPDATE glossary_preparation_batch SET body='damaged'")
    with pytest.raises(ProgressError, match='damaged'):
        second.load('extracting', 1, 'prompt')


def test_legacy_rendering_checkpoint_remains_available_but_incompatible(tmp_path):
    database = tmp_path / 'translations.db'
    with sqlite3.connect(database) as conn:
        init_tables(conn)
    text = 'Fenwick arrived.'
    settings = {'model': 'example', 'source': 'en', 'target': 'ru'}
    split = (16000, 700, 8)
    legacy = digest([1, 'book', hashlib.sha256(text.encode()).hexdigest(), settings, {}, SCHEMAS, split])
    old = GlossaryProgress(database, 'book', legacy, 1)
    old.start('new')
    old.save('rendering', 1, 'old-prompt', [], {})
    upgraded = GlossaryProgress(database, 'book', configuration_signature('book', text, settings, tmp_path, split), 1)
    assert upgraded.summary()['other_config'] and not upgraded.summary()['compatible']
    with pytest.raises(ProgressError, match='incompatible'):
        upgraded.start('resume')
    assert old.load('rendering', 1, 'old-prompt') == ([], {})
