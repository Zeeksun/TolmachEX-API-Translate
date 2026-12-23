"""Durable state for book operations whose observers may leave the page."""

import json
import sqlite3
import threading
import uuid
from collections import deque
from contextlib import closing


_OWNER = uuid.uuid4().hex
_LIVE = set()
_LIVE_LOCK = threading.Lock()


class ProgressFeed:
    """Bounded replay for observers of a live translation, with no shared cursor."""

    def __init__(self):
        self._events = deque(maxlen=32)
        self._next = 0
        self._closed = False
        self._available = threading.Condition()

    def put(self, event):
        with self._available:
            self._events.append(event)
            self._next += 1
            self._available.notify_all()

    def close(self):
        with self._available:
            self._closed = True
            self._available.notify_all()

    def events(self, heartbeat=20):
        cursor = 0
        while True:
            with self._available:
                available = self._available.wait_for(lambda: cursor < self._next or self._closed, heartbeat)
                if cursor < self._next:
                    first = self._next - len(self._events)
                    cursor = max(cursor, first)
                    items = list(self._events)[cursor - first:]
                    cursor = self._next
                elif available:
                    return
                else:
                    items = [None]
            yield from items


def init_job_tables(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS workspace_jobs (
            sequence INTEGER PRIMARY KEY,
            job_id TEXT UNIQUE NOT NULL,
            kind TEXT NOT NULL,
            subject TEXT NOT NULL,
            owner TEXT NOT NULL,
            state TEXT NOT NULL,
            snapshot TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS workspace_jobs_subject
            ON workspace_jobs(kind, subject, sequence);
    """)


class WorkspaceJobs:
    def __init__(self, path):
        self.path = path

    @staticmethod
    def _subject(subject):
        return json.dumps(subject, ensure_ascii=False, separators=(',', ':'))

    def _connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _snapshot(row):
        if row is None:
            return None
        payload = json.loads(row['snapshot'])
        state = row['state']
        with _LIVE_LOCK:
            live = row['owner'] == _OWNER and row['job_id'] in _LIVE
        if state == 'running' and not live:
            state = 'interrupted'
            payload = {**payload, 'error_code': 'process_interrupted'}
        return {**payload, 'job_id': row['job_id'], 'state': state}

    def latest(self, kind, subject):
        with closing(self._connect()) as conn:
            return self._snapshot(conn.execute(
                'SELECT * FROM workspace_jobs WHERE kind=? AND subject=? ORDER BY sequence DESC LIMIT 1',
                (kind, self._subject(subject)),
            ).fetchone())

    def start(self, kind, subject, job_id, snapshot):
        context = subject
        subject = self._subject(subject)
        with closing(self._connect()) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            active = conn.execute(
                """SELECT * FROM workspace_jobs WHERE kind=? AND subject=? AND owner=?
                   AND state='running' ORDER BY sequence DESC LIMIT 1""",
                (kind, subject, _OWNER),
            ).fetchone()
            active = self._snapshot(active)
            if active and active['state'] == 'running':
                return active, False
            if kind == 'prepare':
                draft = conn.execute(
                    '''SELECT glossary,revision FROM workspace_glossaries
                       WHERE document_fingerprint=? AND source_lang=? AND target_lang=?''', context,
                ).fetchone()
                if draft is not None and not draft['glossary'].strip():
                    snapshot = {**snapshot, 'empty_draft_revision': draft['revision']}
            conn.execute(
                'INSERT INTO workspace_jobs (job_id,kind,subject,owner,state,snapshot) VALUES (?,?,?,?,?,?)',
                (job_id, kind, subject, _OWNER, 'running', json.dumps(snapshot, ensure_ascii=False)),
            )
            with _LIVE_LOCK:
                _LIVE.add(job_id)
        return {**snapshot, 'job_id': job_id, 'state': 'running'}, True

    def update(self, job_id, snapshot, state='running'):
        with closing(self._connect()) as conn, conn:
            self._update(conn, job_id, snapshot, state)
        if state != 'running':
            self.release(job_id)

    @staticmethod
    def release(job_id):
        with _LIVE_LOCK:
            _LIVE.discard(job_id)

    @staticmethod
    def _update(conn, job_id, snapshot, state):
        changed = conn.execute(
            """UPDATE workspace_jobs SET snapshot=?, state=?
               WHERE job_id=? AND owner=? AND state='running'""",
            (json.dumps(snapshot, ensure_ascii=False), state, job_id, _OWNER),
        ).rowcount
        if changed != 1:
            raise RuntimeError('Workspace job is no longer active')

    def complete_preparation(self, job_id, context, result, checkpoint_signature=None, *, empty_revision=None):
        """Store result, optional editable draft and paid completion atomically."""
        with closing(self._connect()) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            applied = False
            if result['glossary']:
                applied = bool(conn.execute(
                    """INSERT INTO workspace_glossaries
                           (document_fingerprint,source_lang,target_lang,glossary,updated_at)
                       VALUES (?,?,?,?,CURRENT_TIMESTAMP)
                       ON CONFLICT(document_fingerprint,source_lang,target_lang) DO UPDATE SET
                         glossary=excluded.glossary, updated_at=CURRENT_TIMESTAMP,
                         revision=workspace_glossaries.revision+1
                       WHERE workspace_glossaries.revision=? AND trim(workspace_glossaries.glossary,
                             char(9,10,11,12,13,32))=''""",
                    (*context, result['glossary'], empty_revision),
                ).rowcount)
            if checkpoint_signature:
                conn.execute(
                    """UPDATE glossary_preparation SET stage='conflicts',state='completed',reason=NULL
                       WHERE signature=?""", (checkpoint_signature,),
                )
            result = {**result, 'draft_applied': applied}
            self._update(conn, job_id, result, 'completed')
        self.release(job_id)
        return result

    def dismiss(self, kind, subject, job_id):
        with closing(self._connect()) as conn, conn:
            return bool(conn.execute(
                """UPDATE workspace_jobs SET state='dismissed'
                   WHERE job_id=? AND kind=? AND subject=? AND state='completed'""",
                (job_id, kind, self._subject(subject)),
            ).rowcount)
