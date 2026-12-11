"""Durable checkpoints for paid glossary preparation."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from glossary_api import SCHEMAS, validate_entries


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def init_tables(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS glossary_preparation (
            signature TEXT PRIMARY KEY,
            book_id TEXT NOT NULL,
            stage TEXT NOT NULL,
            state TEXT NOT NULL,
            reason TEXT
        );
        CREATE INDEX IF NOT EXISTS glossary_preparation_book
            ON glossary_preparation(book_id);
        CREATE TABLE IF NOT EXISTS glossary_preparation_batch (
            signature TEXT NOT NULL,
            stage TEXT NOT NULL,
            number INTEGER NOT NULL,
            prompt_hash TEXT NOT NULL,
            body TEXT NOT NULL,
            checksum TEXT NOT NULL,
            PRIMARY KEY (signature, stage, number),
            FOREIGN KEY (signature) REFERENCES glossary_preparation(signature) ON DELETE CASCADE
        );
    """)


class ProgressError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class GlossaryProgress:
    def __init__(self, database, book_id, signature, excerpt_total):
        self.database = database
        self.book_id = book_id
        self.signature = signature
        self.excerpt_total = excerpt_total
        self._lock = None

    def claim(self):
        # An OS lock is released even after a crash. Keep the lock file in
        # place so contenders always lock the same file.
        folder = Path(self.database).resolve().parent / 'glossary-locks'
        folder.mkdir(exist_ok=True)
        handle = (folder / (self.book_id + '.lock')).open('a+b')
        try:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            raise ProgressError('busy') from None
        self._lock = handle

    def release(self):
        if self._lock is not None:
            self._lock.close()
            self._lock = None

    def _connect(self):
        conn = sqlite3.connect(self.database)
        conn.execute('PRAGMA foreign_keys=ON')
        return conn

    def summary(self):
        with closing(self._connect()) as conn:
            row = conn.execute(
                'SELECT stage, state, reason FROM glossary_preparation WHERE signature=?',
                (self.signature,),
            ).fetchone()
            counts = dict(conn.execute(
                'SELECT stage, COUNT(*) FROM glossary_preparation_batch WHERE signature=? GROUP BY stage',
                (self.signature,),
            ))
            other = conn.execute(
                'SELECT 1 FROM glossary_preparation WHERE book_id=? AND signature<>? LIMIT 1',
                (self.book_id, self.signature),
            ).fetchone()
        return dict(compatible=row is not None, other_config=bool(other),
                    stage=row[0] if row else 'extracting', state=row[1] if row else 'new',
                    reason=row[2] if row else None, excerpts=counts.get('extracting', 0),
                    excerpt_total=self.excerpt_total, batches=counts.get('rendering', 0))

    def start(self, action):
        with closing(self._connect()) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            exists = conn.execute('SELECT 1 FROM glossary_preparation WHERE signature=?',
                                  (self.signature,)).fetchone()
            if action == 'resume' and not exists:
                raise ProgressError('incompatible')
            if action == 'new' and exists:
                raise ProgressError('confirm_restart')
            if action == 'restart':
                if not exists:
                    raise ProgressError('incompatible')
                conn.execute('DELETE FROM glossary_preparation WHERE signature=?', (self.signature,))
            conn.execute(
                """INSERT INTO glossary_preparation VALUES (?, ?, 'extracting', 'running', NULL)
                   ON CONFLICT(signature) DO UPDATE SET state='running', reason=NULL""",
                (self.signature, self.book_id),
            )

    def mark(self, stage, state='running', reason=None):
        with closing(self._connect()) as conn, conn:
            conn.execute('UPDATE glossary_preparation SET stage=?, state=?, reason=? WHERE signature=?',
                         (stage, state, reason, self.signature))

    def load(self, stage, number, prompt_hash, *, include_rejections=False):
        with closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT prompt_hash, body, checksum FROM glossary_preparation_batch
                   WHERE signature=? AND stage=? AND number=?""",
                (self.signature, stage, number),
            ).fetchone()
        if row is None:
            return None
        if row[0] != prompt_hash:
            raise ProgressError('incompatible')
        if digest(row[1]) != row[2]:
            raise ProgressError('damaged')
        try:
            record = json.loads(row[1])
            result = (validate_entries(record['entries'], stage), record['usage'])
            if include_rejections:
                rejected = record['rejected']
                if not isinstance(rejected, dict) or any(
                    type(value) is not int or value < 0 for value in rejected.values()
                ):
                    raise ValueError('Invalid rejection totals')
                return result[0], result[1], rejected
            return result
        except (ValueError, KeyError, TypeError):
            raise ProgressError('damaged') from None

    def save(self, stage, number, prompt_hash, entries, usage, *, rejected=None):
        body = {'entries': validate_entries(entries, stage), 'usage': usage}
        if rejected is not None:
            body['rejected'] = rejected
        body = json.dumps(body, ensure_ascii=False)
        with closing(self._connect()) as conn, conn:
            conn.execute('INSERT INTO glossary_preparation_batch VALUES (?, ?, ?, ?, ?, ?)',
                         (self.signature, stage, number, prompt_hash, body, digest(body)))
            conn.execute('UPDATE glossary_preparation SET stage=? WHERE signature=?',
                         (stage, self.signature))


def configuration_signature(book_id, text, settings, prompt_dir, split):
    stage_prompts = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                     for path in prompt_dir.glob('*.md')}
    # Version 2 has stateful rendering prompts and different validation rules.
    # Old jobs stay discoverable via other_config, with their rows intact.
    return digest([2, book_id, hashlib.sha256(text.encode('utf-8')).hexdigest(),
                   settings, stage_prompts, SCHEMAS, split])
