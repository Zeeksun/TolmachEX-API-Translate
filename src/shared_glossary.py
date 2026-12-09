"""Named glossaries that outlive one document.

The editable glossary is scoped to a single book, so a novel translated one
chapter at a time starts every chapter from an empty one and has the same
renderings corrected by hand again. A shared glossary is the memory between
those runs: a name plus a language pair, holding the entries the user approved.

Preparation and Start use canonical forms for matching entries and include
canonical terms found in the book. Shared entries are updated separately by
explicit user actions.
"""

import sqlite3
from typing import Dict, Iterable, List, Optional, Tuple

from terminology import GlossaryTerm, TerminologyManager

MAX_NAME_LENGTH = 80

SCHEMA = '''
    CREATE TABLE IF NOT EXISTS shared_glossary_terms (
        name TEXT NOT NULL,
        source_lang TEXT NOT NULL,
        target_lang TEXT NOT NULL,
        -- The casefolded source term: the glossary parser already treats
        -- `Darcy` and `darcy` as one entry, so the store has to as well.
        source_key TEXT NOT NULL,
        source_term TEXT NOT NULL,
        target_term TEXT NOT NULL,
        enforcement_mode TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (name, source_lang, target_lang, source_key)
    );
    CREATE TABLE IF NOT EXISTS shared_glossaries (
        name TEXT NOT NULL,
        source_lang TEXT NOT NULL,
        target_lang TEXT NOT NULL,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        revision TEXT NOT NULL,
        PRIMARY KEY (name, source_lang, target_lang)
    );
    INSERT OR IGNORE INTO shared_glossaries
        (name, source_lang, target_lang, updated_at, revision)
        SELECT name, source_lang, target_lang, MAX(updated_at), lower(hex(randomblob(16)))
        FROM shared_glossary_terms
        GROUP BY name, source_lang, target_lang;
'''

Scope = Tuple[str, str, str]


def scope(name, source_lang, target_lang) -> Scope:
    """Validate what identifies one shared glossary; raise ValueError if not."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError('Shared glossary name is required')
    name = name.strip()
    if len(name) > MAX_NAME_LENGTH:
        raise ValueError(
            f'Shared glossary name exceeds {MAX_NAME_LENGTH} characters'
        )
    if any(not char.isprintable() for char in name):
        raise ValueError('Shared glossary name contains control characters')
    if not isinstance(source_lang, str) or not source_lang.strip():
        raise ValueError('Source language is required')
    if not isinstance(target_lang, str) or not target_lang.strip():
        raise ValueError('Target language is required')
    return name, source_lang.strip(), target_lang.strip()


def load(conn: sqlite3.Connection, shared: Scope) -> List[GlossaryTerm]:
    rows = conn.execute(
        '''
        SELECT source_term, target_term, enforcement_mode, note
        FROM shared_glossary_terms
        WHERE name = ? AND source_lang = ? AND target_lang = ?
        ORDER BY rowid
        ''',
        shared,
    ).fetchall()
    return [GlossaryTerm(*row) for row in rows]


def store(
    conn: sqlite3.Connection,
    shared: Scope,
    terms: Iterable[GlossaryTerm],
    local_sources: Iterable[str] = (),
) -> int:
    """Write approved terms back; return how many were written.

    A term already stored is overwritten — the latest edit is the one the user
    just approved. Terms named in ``local_sources`` are specific to this text
    and are left out, so they do not leak into every later chapter.
    """
    local = {source.casefold() for source in local_sources}
    rows = [
        (*shared, term.source.casefold(), term.source, term.target, term.mode, term.note)
        for term in terms
        if term.source.casefold() not in local
    ]
    conn.executemany(
        '''
        INSERT INTO shared_glossary_terms (
            name, source_lang, target_lang, source_key,
            source_term, target_term, enforcement_mode, note, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(name, source_lang, target_lang, source_key)
        DO UPDATE SET
            source_term = excluded.source_term,
            target_term = excluded.target_term,
            enforcement_mode = excluded.enforcement_mode,
            note = excluded.note,
            updated_at = CURRENT_TIMESTAMP
        ''',
        rows,
    )
    if rows:
        touch(conn, shared)
    return len(rows)


def touch(conn: sqlite3.Connection, shared: Scope) -> None:
    conn.execute(
        '''
        INSERT INTO shared_glossaries (name, source_lang, target_lang, revision)
        VALUES (?, ?, ?, lower(hex(randomblob(16))))
        ON CONFLICT(name, source_lang, target_lang) DO UPDATE SET
            revision = excluded.revision, updated_at = CURRENT_TIMESTAMP
        ''',
        shared,
    )


def revision(conn: sqlite3.Connection, shared: Scope) -> Optional[str]:
    row = conn.execute(
        'SELECT revision FROM shared_glossaries WHERE name = ? AND source_lang = ? AND target_lang = ?',
        shared,
    ).fetchone()
    return row[0] if row else None


def list_all(conn: sqlite3.Connection) -> List[Dict]:
    rows = conn.execute(
        '''
        SELECT g.name, g.source_lang, g.target_lang, COUNT(t.source_key), g.updated_at
        FROM shared_glossaries g
        LEFT JOIN shared_glossary_terms t USING (name, source_lang, target_lang)
        GROUP BY g.name, g.source_lang, g.target_lang
        ORDER BY g.updated_at DESC, g.name, g.source_lang, g.target_lang
        ''',
    ).fetchall()
    return [
        {'name': name, 'sourceLanguage': source, 'targetLanguage': target,
         'terms': count, 'updated_at': updated_at}
        for name, source, target, count, updated_at in rows
    ]


def listing(conn: sqlite3.Connection, source_lang: str, target_lang: str) -> List[Dict]:
    """Every shared glossary for one language pair, most recently used first."""
    rows = conn.execute(
        '''
        SELECT g.name, COUNT(t.source_key), g.updated_at
        FROM shared_glossaries g
        LEFT JOIN shared_glossary_terms t USING (name, source_lang, target_lang)
        WHERE g.source_lang = ? AND g.target_lang = ?
        GROUP BY g.name
        ORDER BY g.updated_at DESC, g.name
        ''',
        (source_lang, target_lang),
    )
    return [
        {'name': name, 'terms': count, 'updated_at': updated_at}
        for name, count, updated_at in rows
    ]


def clear_terms(conn: sqlite3.Connection, shared: Scope) -> int:
    return conn.execute(
        '''
        DELETE FROM shared_glossary_terms
        WHERE name = ? AND source_lang = ? AND target_lang = ?
        ''',
        shared,
    ).rowcount


def delete(conn: sqlite3.Connection, shared: Scope) -> int:
    deleted = clear_terms(conn, shared)
    conn.execute(
        'DELETE FROM shared_glossaries WHERE name = ? AND source_lang = ? AND target_lang = ?',
        shared,
    )
    return deleted


def to_text(terms: Iterable[GlossaryTerm]) -> str:
    return '\n'.join(
        TerminologyManager.format_line(term.source, term.target, term.mode, term.note)
        for term in terms
    )


def resolve_for_book(book_terms, shared_terms, source_text=''):
    """Return effective terminology and the canonical entries used in it."""
    canonical = {term.source.casefold(): term for term in shared_terms}
    effective = []
    inherited = []
    for book_term in book_terms:
        shared_term = canonical.pop(book_term.source.casefold(), None)
        if shared_term is None:
            effective.append(book_term)
            continue
        term = GlossaryTerm(book_term.source, shared_term.target, shared_term.mode, shared_term.note)
        effective.append(term)
        inherited.append({'source': term.source, 'canonical': to_text([term]),
                          'book': to_text([book_term]) if term != book_term else None})
    for term in TerminologyManager(list(canonical.values())).relevant_terms(source_text):
        effective.append(term)
        inherited.append({'source': term.source, 'canonical': to_text([term]), 'book': None, 'added': True})
    return TerminologyManager(effective), inherited


def apply(
    records: List[Dict], shared_terms: Iterable[GlossaryTerm], source_text: str = '',
) -> Tuple[List[Dict], List[str]]:
    """Merge the terms Stage 0 proposed with relevant shared entries.

    The sources returned alongside the records identify all inherited terms.
    Put inherited terms last, with the original proposal order preserved.
    """
    by_key: Dict[str, GlossaryTerm] = {
        term.source.casefold(): term for term in shared_terms
    }
    fresh, settled = [], []
    proposed_keys = set()
    for record in records:
        key = record['source'].casefold()
        proposed_keys.add(key)
        term: Optional[GlossaryTerm] = by_key.get(key)
        if term is None:
            fresh.append(record)
            continue
        settled.append({
            **record,
            'target': term.target,
            'mode': term.mode,
            'note': term.note,
        })
    missing = TerminologyManager([term for key, term in by_key.items() if key not in proposed_keys])
    settled.extend(
        {'source': term.source, 'target': term.target, 'mode': term.mode, 'note': term.note}
        for term in missing.relevant_terms(source_text)
    )
    return fresh + settled, [record['source'] for record in settled]
