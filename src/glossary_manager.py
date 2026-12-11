"""Editing and interchange for the existing shared glossary store."""

import csv
from dataclasses import asdict
from io import StringIO

import character_store
import shared_glossary
from languages import LANG_NAMES
from terminology import GlossaryTerm, TerminologyManager


FIELDS = ('source', 'target', 'mode', 'note')
HEADER = ('Source', 'Translation', 'Mode', 'Note')
DELIMITERS = {'tsv': '\t', 'csv': ','}


class ManagerError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def describe_term(term):
    """Keep the original fields visible, even for an invalid legacy row."""
    issue = ''
    try:
        if not term.source.strip() or not term.target.strip():
            raise ValueError('Source and translation are required.')
        if term.mode not in TerminologyManager.VALID_MODES:
            raise ValueError('Choose an application mode.')
        if any('\x00' in value or any(0xD800 <= ord(char) <= 0xDFFF for char in value)
               for value in (term.source, term.target, term.note)):
            raise ValueError('Fields must contain valid UTF-8 text.')
        parsed = TerminologyManager.from_text(shared_glossary.to_text([term])).terms
        if parsed != [term]:
            raise ValueError('This entry cannot be represented in the Tolmach glossary format.')
    except ValueError as error:
        issue = str(error).removeprefix('Glossary line 1: ')
    return {**asdict(term), 'key': term.source.strip().casefold(), 'issue': issue}


def read_entries(entries):
    if not isinstance(entries, list):
        raise ManagerError('Expected a list of terms.')
    terms = []
    for row in entries:
        if not isinstance(row, dict) or any(not isinstance(row.get(field), str) for field in FIELDS):
            raise ManagerError('Each term must have a source, translation, mode, and note.')
        terms.append(GlossaryTerm(*(row[field] for field in FIELDS)))
    return terms


def validate_entries(terms):
    keys = set()
    for number, term in enumerate(terms, 1):
        row = describe_term(term)
        if row['issue']:
            raise ManagerError(f"Term {number}: {row['issue']}")
        if row['key'] in keys:
            raise ManagerError(f"Term {number}: duplicate source term. Choose which entry to keep.")
        keys.add(row['key'])


def preview_import(content, file_format):
    if not isinstance(content, str):
        raise ManagerError('Expected UTF-8 glossary text.')
    content = content.removeprefix('\ufeff')
    if file_format == 'txt':
        rows = []
        for number, line in enumerate(content.splitlines(), 1):
            try:
                terms = TerminologyManager.from_text(line).terms
            except ValueError as error:
                rows.append({'issue': str(error).removeprefix('Glossary line 1: '),
                             'raw': line, 'line': number})
                continue
            if terms:
                rows.append({**describe_term(terms[0]), 'line': number})
        return rows
    if not isinstance(file_format, str) or file_format not in DELIMITERS:
        raise ManagerError('Choose TXT, TSV, or CSV.')

    reader = csv.reader(StringIO(content, newline=''), delimiter=DELIMITERS[file_format], strict=True)
    rows = []
    first = True
    try:
        for values in reader:
            if first and tuple(value.strip().casefold() for value in values) == (
                    'source', 'translation', 'mode', 'note'):
                first = False
                continue
            first = False
            if len(values) != len(FIELDS):
                rows.append({'issue': 'Expected four columns: Source, Translation, Mode, Note.',
                             'raw': repr(values), 'line': reader.line_num})
                continue
            rows.append({**describe_term(GlossaryTerm(*values)), 'line': reader.line_num})
    except csv.Error as error:
        raise ManagerError(f'Could not read the file at line {reader.line_num}: {error}') from error
    return rows


def export_terms(terms, file_format):
    if file_format == 'txt':
        validate_entries(terms)
        return shared_glossary.to_text(terms)
    if not isinstance(file_format, str) or file_format not in DELIMITERS:
        raise ManagerError('Choose TXT, TSV, or CSV.')
    output = StringIO(newline='')
    writer = csv.writer(output, delimiter=DELIMITERS[file_format])
    writer.writerow(HEADER)
    writer.writerows((term.source, term.target, term.mode, term.note) for term in terms)
    return output.getvalue()


def request_scope(body, new=False):
    if not isinstance(body, dict):
        raise ManagerError('Expected a glossary name and language pair.')
    scope = shared_glossary.scope(body.get('name'), body.get('sourceLanguage'), body.get('targetLanguage'))
    if new and any(lang not in LANG_NAMES for lang in scope[1:]):
        raise ManagerError('Choose a supported source and target language.')
    return scope


def glossary_details(conn, scope):
    revision = shared_glossary.revision(conn, scope)
    if revision is None:
        raise ManagerError('Shared glossary not found.', 404)
    return {
        'name': scope[0], 'sourceLanguage': scope[1], 'targetLanguage': scope[2],
        'revision': revision, 'entries': [describe_term(term) for term in shared_glossary.load(conn, scope)],
    }


def change_glossary(conn, action, scope, body):
    terms = read_entries(body.get('entries')) if action == 'save' else []
    if action == 'save':
        validate_entries(terms)

    conn.execute('BEGIN IMMEDIATE')
    revision = shared_glossary.revision(conn, scope)
    if action == 'create':
        if revision is not None:
            raise ManagerError('A glossary already has this name and language pair.', 409)
        shared_glossary.touch(conn, scope)
    elif revision is None or body.get('revision') != revision:
        raise ManagerError('This glossary changed in another window or translation. Reload it to see the latest version.', 409)
    elif action == 'delete':
        shared_glossary.delete(conn, scope)
        return {'deleted': True}
    elif action == 'save':
        if body.get('merge') is True:
            shared_glossary.store(conn, scope, terms)
        else:
            keep = {t.source.casefold() for t in terms}
            conn.executemany('DELETE FROM shared_glossary_terms WHERE name=? AND source_lang=? AND target_lang=? AND source_key=?',
                [(*scope,t.source.casefold()) for t in shared_glossary.load(conn,scope) if t.source.casefold() not in keep])
            if not shared_glossary.store(conn, scope, terms):
                shared_glossary.touch(conn, scope)
    else:
        destination = shared_glossary.scope(body.get('newName'), *scope[1:])
        if shared_glossary.revision(conn, destination) is not None:
            raise ManagerError('A glossary already has this name and language pair.', 409)
        if action == 'rename':
            conn.execute(
                '''UPDATE shared_glossary_terms SET name = ?
                   WHERE name = ? AND source_lang = ? AND target_lang = ?''',
                (destination[0], *scope),
            )
            conn.execute('UPDATE shared_glossaries SET name=? WHERE name=? AND source_lang=? AND target_lang=?',
                         (destination[0], *scope))
            shared_glossary.touch(conn, destination)
        elif not shared_glossary.store(conn, destination, shared_glossary.load(conn, scope)):
            shared_glossary.touch(conn, destination)
        if action == 'copy':
            character_store.copy_collection(conn, scope, destination, body.get('copyCharacters') is True)
        scope = destination
    return glossary_details(conn, scope)


def run(conn, action, body):
    if not isinstance(body, dict):
        raise ManagerError('Expected a JSON object.')
    if action == 'analyze':
        return {'entries': [describe_term(term) for term in read_entries(body.get('entries'))]}
    if action == 'import':
        return {'entries': preview_import(body.get('content'), body.get('format'))}
    if action == 'merge':
        scope = request_scope(body)
        names = body.get('names')
        if not isinstance(names, list) or not names:
            raise ManagerError('Select at least one other glossary.')
        sources = [shared_glossary.scope(name, *scope[1:]) for name in names]
        if scope in sources or len(set(sources)) != len(sources):
            raise ManagerError('Select distinct source glossaries.')
        conn.execute('BEGIN')
        return {'entries': [
            {**row, 'origin': other[0]}
            for other in sources for row in glossary_details(conn, other)['entries']
        ]}

    scope = request_scope(body, new=action == 'create')
    if action == 'sync-book':
        content = body.get('glossary')
        rows = preview_import(content, 'txt')
        for row in rows:
            if row['issue']:
                raise ManagerError(f"Line {row['line']}: {row['issue']}")
        conn.execute('BEGIN')
        saved = glossary_details(conn, scope)
        shared_terms = shared_glossary.load(conn, scope)
        synced = matching = new = 0
        output = []
        for raw in content.removeprefix('\ufeff').splitlines(keepends=True):
            ending = '\r\n' if raw.endswith('\r\n') else raw[-1:] if raw.endswith(('\n', '\r')) else ''
            line = raw[:-len(ending)] if ending else raw
            terms = TerminologyManager.from_text(line).terms
            if not terms:
                output.append(raw)
                continue
            term = terms[0]
            effective, inherited = shared_glossary.resolve_for_book([term], shared_terms)
            if not inherited:
                new += 1
                output.append(raw)
                continue
            canonical = effective.terms[0]
            if canonical == term:
                matching += 1
                output.append(raw)
                continue
            synced += 1
            leading = line[:len(line) - len(line.lstrip())]
            trailing = line[len(line.rstrip()):]
            output.append(leading + TerminologyManager.format_line(
                canonical.source, canonical.target, canonical.mode, canonical.note
            ) + trailing + ending)
        return {
            'glossary': ''.join(output), 'revision': saved['revision'],
            'synced': synced, 'matching': matching, 'new': new,
        }
    if action == 'preview-book-update':
        rows = preview_import(body.get('glossary'), 'txt')
        for row in rows:
            if row['issue']:
                raise ManagerError(f"Line {row['line']}: {row['issue']}")
        terms = read_entries(rows)
        validate_entries(terms)
        conn.execute('BEGIN')
        saved = glossary_details(conn, scope)
        existing = {row['key']: row for row in saved['entries']}
        changes = []
        for term in terms:
            previous = existing.get(term.source.casefold())
            same = previous and all(previous[field] == getattr(term, field) for field in FIELDS[1:])
            changes.append({
                'term': asdict(term), 'previous': previous,
                'kind': 'new' if previous is None else 'same' if same else 'changed',
            })
        return {'revision': saved['revision'], 'changes': changes}
    if action in {'create', 'save', 'delete', 'rename', 'copy'}:
        return change_glossary(conn, action, scope, body)
    if action in {'open', 'export'}:
        conn.execute('BEGIN')
        if action == 'open':
            return glossary_details(conn, scope)
        if shared_glossary.revision(conn, scope) is None:
            raise ManagerError('Shared glossary not found.', 404)
        return {'content': export_terms(shared_glossary.load(conn, scope), body.get('format'))}
    raise ManagerError('Unknown glossary operation.', 404)
