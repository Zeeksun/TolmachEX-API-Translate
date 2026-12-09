"""Shared glossaries: terminology that carries over from one document to the next."""

import io
import json
import sqlite3
from pathlib import Path

import pytest

import shared_glossary
import translator as app_module
from terminology import GlossaryTerm


NOVEL = ('My novel', 'english', 'german')


def _record(source, target, mode='inflectable'):
    return {'source': source, 'target': target, 'mode': mode}


def test_only_entries_stage_0_found_are_overridden():
    """The rule the feature stands on: a shared glossary of 500 names must not
    put 500 names into the prompt of a chapter that mentions three of them."""
    records, applied = shared_glossary.apply(
        [_record('Darcy', 'Darcy-guess')],
        [
            GlossaryTerm('Darcy', 'Darcy', 'exact'),
            GlossaryTerm('Pemberley', 'Pemberley', 'exact'),
        ],
    )

    assert [record['source'] for record in records] == ['Darcy']
    assert applied == ['Darcy']


def test_the_whole_entry_is_taken_and_settled_entries_go_last():
    records, applied = shared_glossary.apply(
        [
            _record('Darcy', 'guess'),
            _record('Wickham', 'Wickham'),
            _record('lizzy', 'guess'),
            _record('Meryton', 'Meryton'),
        ],
        [
            GlossaryTerm('Lizzy', 'Lizzy', 'preferred', 'Elizabeth, to her family'),
            GlossaryTerm('Darcy', 'Darcy', 'exact'),
        ],
    )

    # New entries first, in Stage 0's order; then the settled ones, also in
    # Stage 0's order rather than the shared glossary's.
    assert [record['source'] for record in records] == [
        'Wickham', 'Meryton', 'Darcy', 'lizzy',
    ]
    assert applied == ['Darcy', 'lizzy']
    assert records[3] == {
        'source': 'lizzy', 'target': 'Lizzy', 'mode': 'preferred',
        'note': 'Elizabeth, to her family',
    }


def test_without_a_shared_glossary_the_records_are_untouched():
    records = [_record('Darcy', 'Darcy'), _record('Wickham', 'Wickham')]

    assert shared_glossary.apply(records, []) == (records, [])


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, 'DB_PATH', str(tmp_path / 'translations.db'))
    app_module.init_db()
    with sqlite3.connect(app_module.DB_PATH) as connection:
        yield connection


def test_writing_back_overwrites_matches_and_keeps_everything_else(conn):
    shared_glossary.store(conn, NOVEL, [
        GlossaryTerm('Darcy', 'Darcy', 'exact'),
        GlossaryTerm('Pemberley', 'Pemberley', 'exact'),
    ])

    written = shared_glossary.store(conn, NOVEL, [
        GlossaryTerm('darcy', 'Herr Darcy', 'preferred', 'formal register'),
        GlossaryTerm('Wickham', 'Wickham', 'inflectable'),
    ])

    assert written == 2
    assert shared_glossary.load(conn, NOVEL) == [
        GlossaryTerm('darcy', 'Herr Darcy', 'preferred', 'formal register'),
        GlossaryTerm('Pemberley', 'Pemberley', 'exact'),
        GlossaryTerm('Wickham', 'Wickham', 'inflectable'),
    ]


def test_terms_marked_local_are_not_written_back(conn):
    written = shared_glossary.store(
        conn, NOVEL,
        [GlossaryTerm('Darcy', 'Darcy', 'exact'), GlossaryTerm('Rose', 'Rosa', 'exact')],
        local_sources=['rose'],
    )

    assert written == 1
    assert [term.source for term in shared_glossary.load(conn, NOVEL)] == ['Darcy']


def test_a_local_edit_does_not_disturb_the_shared_entry(conn):
    """The case behind the flag: a name that is used differently in this one
    text. The run gets the edited rendering; later chapters keep the old one."""
    shared_glossary.store(conn, NOVEL, [GlossaryTerm('Rose', 'Rose', 'exact')])

    shared_glossary.store(
        conn, NOVEL, [GlossaryTerm('Rose', 'die Rose', 'exact')], local_sources=['Rose'],
    )

    assert shared_glossary.load(conn, NOVEL) == [GlossaryTerm('Rose', 'Rose', 'exact')]


def test_a_glossary_belongs_to_its_name_and_its_language_pair(conn):
    shared_glossary.store(conn, NOVEL, [GlossaryTerm('Darcy', 'Darcy', 'exact')])

    assert shared_glossary.load(conn, ('Other novel', 'english', 'german')) == []
    assert shared_glossary.load(conn, ('My novel', 'english', 'french')) == []
    assert shared_glossary.listing(conn, 'english', 'french') == []
    listed = shared_glossary.listing(conn, 'english', 'german')
    assert [(entry['name'], entry['terms']) for entry in listed] == [('My novel', 1)]


@pytest.mark.parametrize(('name', 'message'), [
    ('', 'Shared glossary name is required'),
    ('   ', 'Shared glossary name is required'),
    ('x' * 81, 'Shared glossary name exceeds 80 characters'),
    ('two\nlines', 'Shared glossary name contains control characters'),
])
def test_an_unusable_name_is_refused(name, message):
    with pytest.raises(ValueError, match=message):
        shared_glossary.scope(name, 'english', 'german')


class StandInTranslator:
    """Completes each route without a model, proposing a fixed Stage 0 result."""

    proposed = []

    def __init__(self, model_name='default', *args, **kwargs):
        self.model_name = model_name

    @staticmethod
    def build_glossary_candidates(text, progress_callback=None):
        return [], []

    def adjudicate_entity_clusters(self, text, source_lang, candidates, review_queue=None):
        return candidates, []

    @classmethod
    def propose_proper_noun_records(cls, *args, **kwargs):
        return [dict(record) for record in cls.proposed]

    find_rendering_conflicts = staticmethod(
        app_module.BookTranslator.find_rendering_conflicts
    )

    def translate_stage1(self, *args, **kwargs):
        yield {'progress': 100, 'stage': 'stage1_completed'}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, 'DB_PATH', str(tmp_path / 'translations.db'))
    monkeypatch.setattr(app_module, 'UPLOAD_FOLDER', str(tmp_path / 'uploads'))
    monkeypatch.setattr(app_module, 'TRANSLATIONS_FOLDER', str(tmp_path / 'translations'))
    Path(app_module.UPLOAD_FOLDER).mkdir()
    Path(app_module.TRANSLATIONS_FOLDER).mkdir()
    app_module.init_db()
    monkeypatch.setattr(app_module, 'BookTranslator', StandInTranslator)
    StandInTranslator.proposed = []
    class AvailableOllama:
        def raise_for_status(self):
            pass

    monkeypatch.setattr(app_module.requests, 'get', lambda *args, **kwargs: AvailableOllama())
    app_module.app.config.update(TESTING=True)
    return app_module.app.test_client()


def _upload(**extra):
    return {
        'file': (io.BytesIO(b'Darcy met Wickham at Meryton.'), 'chapter.txt'),
        'sourceLanguage': 'english',
        'targetLanguage': 'german',
        'model': 'model',
        'genre': 'fiction',
        **extra,
    }


def _post(client, route, **extra):
    response = client.post(route, data=_upload(**extra), content_type='multipart/form-data')
    body = response.get_data(as_text=True)  # Consuming the stream lets the job finish.
    return response, body


def _review_before_start(client, **extra):
    preview, _ = _post(client, '/shared-terminology-preview', **extra)
    assert preview.status_code == 200
    return preview.get_json()


def _completed(body):
    for line in body.splitlines():
        if line.startswith('data: '):
            event = json.loads(line[len('data: '):])
            if event.get('stage') == 'completed':
                return event
    raise AssertionError('Prepare did not emit a completed event')


def _stored(name='My novel', target='german'):
    with sqlite3.connect(app_module.DB_PATH) as connection:
        return shared_glossary.to_text(
            shared_glossary.load(connection, (name, 'english', target))
        )


def _seed_shared(name='My novel', terms=()):
    with sqlite3.connect(app_module.DB_PATH) as connection:
        shared_glossary.store(connection, (name, 'english', 'german'), terms)


def test_start_keeps_shared_glossary_unchanged_and_prepare_still_reads_it(client):
    """Start saves its book terminology without writing shared terms back."""
    _seed_shared('My novel', [
        GlossaryTerm('Darcy', 'Herr Darcy', 'exact', 'always formal'),
    ])
    fields = dict(sharedGlossary='My novel',
                  glossary='Darcy => Herr Darcy | exact {always formal}\nPemberley => Pemberley')
    preview = _review_before_start(client, **fields)
    response, _ = _post(client, '/translate', **fields, sharedTerminologyReview=preview['review'])
    assert response.status_code == 200
    assert _stored() == (
        'Darcy => Herr Darcy | exact {always formal}'
    )

    StandInTranslator.proposed = [
        _record('Darcy', 'Darcy'), _record('Wickham', 'Wickham'),
    ]
    response, body = _post(client, '/prepare', sharedGlossary='My novel')
    assert response.status_code == 200
    event = _completed(body)

    assert event['glossary'] == (
        'Wickham => Wickham | inflectable\n'
        'Darcy => Herr Darcy | exact {always formal}'
    )
    assert event['shared_glossary'] == {'name': 'My novel', 'applied': ['Darcy']}
    assert [entity['source'] for entity in event['entities']] == ['Wickham', 'Darcy']


def test_a_conflict_is_judged_on_the_renderings_the_run_will_use(client):
    """Stage 0 proposed two distinct targets; the shared entry makes them the
    same. The warning has to see that, since that is what Start would run."""
    _seed_shared('My novel', [GlossaryTerm('Dursley', 'Dursleys', 'inflectable')])
    StandInTranslator.proposed = [
        _record('Dursley', 'Dursley'), _record('Dursleys', 'Dursleys'),
    ]

    _, body = _post(client, '/prepare', sharedGlossary='My novel')

    assert _completed(body)['rendering_conflicts'] == [{
        'target': 'dursleys',
        'sources': ['Dursley', 'Dursleys'],
        'reason': 'distinct source entities have the same target rendering',
    }]


def test_prepare_without_a_shared_glossary_is_unchanged(client):
    StandInTranslator.proposed = [_record('Darcy', 'Darcy')]

    _, body = _post(client, '/prepare')
    event = _completed(body)

    assert event['glossary'] == 'Darcy => Darcy | inflectable'
    assert event['shared_glossary'] is None


def test_start_without_a_shared_glossary_writes_none(client):
    response, _ = _post(client, '/translate', glossary='Darcy => Darcy | exact')

    assert response.status_code == 200
    with sqlite3.connect(app_module.DB_PATH) as connection:
        assert connection.execute('SELECT COUNT(*) FROM shared_glossary_terms').fetchone()[0] == 0


def test_start_uses_reviewed_shared_terms_without_writing_back(client, monkeypatch):
    seen = []

    def translate(self, *args, terminology, **kwargs):
        seen.append(terminology.prompt_context('Darcy met Wickham.'))
        yield {'progress': 100, 'stage': 'stage1_completed'}

    monkeypatch.setattr(StandInTranslator, 'translate_stage1', translate)
    _seed_shared('My novel', [
        GlossaryTerm('Darcy', 'Herr Darcy', 'preferred', 'Canonical note'),
        GlossaryTerm('Wickham', 'Herr Wickham', 'exact'),
        GlossaryTerm('Pemberley', 'Pemberley', 'exact'),
    ])
    fields = dict(sharedGlossary='My novel', glossary='darcy => Darcy | exact\nRose => Rosa | exact')
    before = _stored()
    warning = client.post('/shared-terminology-preview', json={
        **fields, 'sourceLanguage': 'english', 'targetLanguage': 'german',
    }).get_json()
    assert warning['inherited'] == [{
        'source': 'darcy', 'book': 'darcy => Darcy | exact',
        'canonical': 'darcy => Herr Darcy | preferred {Canonical note}',
    }]
    preview = _review_before_start(client, **fields)
    assert preview['inherited'][-1] == {
        'source': 'Wickham', 'canonical': 'Wickham => Herr Wickham | exact',
        'book': None, 'added': True,
    }
    assert _post(client, '/translate', **fields)[0].status_code == 409
    response, _ = _post(client, '/translate', **fields, sharedTerminologyReview=preview['review'])

    assert response.status_code == 200
    assert len(seen) == 1
    assert all(value in seen[0] for value in ('Herr Darcy', 'Canonical note', 'Herr Wickham'))
    assert all(value not in seen[0] for value in ('Rosa', 'Pemberley'))
    assert _stored() == before
    with sqlite3.connect(app_module.DB_PATH) as connection:
        assert connection.execute(
            'SELECT source_term, target_term, enforcement_mode, note FROM translation_terms ORDER BY id'
        ).fetchall() == [
            ('darcy', 'Herr Darcy', 'preferred', 'Canonical note'),
            ('Rose', 'Rosa', 'exact', ''),
            ('Wickham', 'Herr Wickham', 'exact', ''),
        ]
        assert connection.execute(
            'SELECT COUNT(*) FROM workspace_glossaries'
        ).fetchone()[0] == 0


@pytest.mark.parametrize('extra', [
    {'glossary': 'Darcy is Herr Darcy'},
    {'glossary': 'Darcy => Darcy', 'file': (io.BytesIO(b'not a document'), 'broken.docx')},
])
def test_a_start_that_is_refused_changes_no_shared_glossary(client, extra):
    _seed_shared('My novel', [GlossaryTerm('Darcy', 'Herr Darcy')])
    fields = dict(sharedGlossary='My novel', glossary='Darcy => Herr Darcy')
    preview = _review_before_start(client, **fields)
    _post(client, '/translate', **fields, sharedTerminologyReview=preview['review'])

    response, _ = _post(client, '/translate', **{'sharedGlossary': 'My novel', **extra})

    assert response.status_code == 400
    assert _stored() == 'Darcy => Herr Darcy | inflectable'
    with sqlite3.connect(app_module.DB_PATH) as connection:
        assert connection.execute('SELECT COUNT(*) FROM translations').fetchone()[0] == 1


@pytest.mark.parametrize('route', ['/prepare', '/translate'])
def test_an_unusable_name_is_reported_instead_of_ignored(client, route):
    response, _ = _post(client, route, sharedGlossary='x' * 81)

    assert response.status_code == 400
    assert response.get_json()['error'] == 'Shared glossary name exceeds 80 characters'


def test_shared_glossaries_can_be_listed_read_and_deleted(client, monkeypatch):
    _seed_shared('My novel', [GlossaryTerm('Darcy', 'Darcy', 'exact')])
    _seed_shared('Essays', [GlossaryTerm('a', 'b'), GlossaryTerm('c', 'd')])

    # Managing stored glossaries is local bookkeeping and must not need Ollama.
    def unexpected_ollama_check(*args, **kwargs):
        raise AssertionError('shared glossary management must not call Ollama')

    monkeypatch.setattr(app_module.requests, 'get', unexpected_ollama_check)
    pair = {'sourceLanguage': 'english', 'targetLanguage': 'german'}

    listed = client.get('/shared-glossaries', query_string=pair).get_json()['glossaries']
    assert sorted((entry['name'], entry['terms']) for entry in listed) == [
        ('Essays', 2), ('My novel', 1),
    ]
    assert client.get('/shared-glossaries').status_code == 400

    assert client.get('/shared-glossaries/My novel', query_string=pair).get_json() == {
        'name': 'My novel', 'glossary': 'Darcy => Darcy | exact', 'terms': 1, 'found': True,
    }
    assert client.get('/shared-glossaries/Nothing', query_string=pair).get_json() == {
        'name': 'Nothing', 'glossary': '', 'terms': 0, 'found': False,
    }

    deleted = client.delete('/shared-glossaries/My novel', query_string=pair)
    assert deleted.get_json() == {'status': 'deleted', 'terms': 1}
    assert client.delete('/shared-glossaries/My novel', query_string=pair).status_code == 404
    remaining = client.get('/shared-glossaries', query_string=pair).get_json()['glossaries']
    assert [entry['name'] for entry in remaining] == ['Essays']


def test_start_names_the_shared_glossary_without_sending_writeback_fields():
    index_html = (
        Path(app_module.__file__).parent / 'static' / 'index.html'
    ).read_text(encoding='utf-8')

    assert 'id="sharedGlossaryName"' in index_html
    assert 'appendSharedGlossaryFields(formData);' in index_html
    assert 'sharedGlossaryLocal' not in index_html
    assert 'sharedGlossaryRevision' not in index_html
    assert 'shared_glossary.store(conn, shared, terminology.terms' not in Path(app_module.__file__).read_text(encoding='utf-8')


def test_shared_term_marks_are_saved_with_the_document_not_with_the_page():
    index_html = (
        Path(app_module.__file__).parent / 'static' / 'index.html'
    ).read_text(encoding='utf-8')

    assert 'function sharedMarksStorageKey()' in index_html
    assert '`sharedGlossaryMarks:${context.documentFingerprint}:`' in index_html
    # Saved on every change, restored by both ways a document gets its identity.
    assert index_html.count('saveSharedMarks();') >= 3
    assert index_html.count('loadSharedMarks();') == 2


def test_the_remembered_name_is_read_after_the_languages_are_restored():
    """The name is remembered per language pair. Read before the saved pair is
    back in the form, it was looked up under the default pair, came back
    empty, and a reload silently switched the shared glossary off."""
    index_html = (
        Path(app_module.__file__).parent / 'static' / 'index.html'
    ).read_text(encoding='utf-8')
    startup = index_html.split("document.addEventListener('DOMContentLoaded'")[1]

    assert (
        startup.index('restoreWorkspaceFields();')
        < startup.index('restoreSharedGlossaryChoice();')
        < startup.index('restoreSelectedDocument();')
    )


MANAGED = {'name': 'Northern lands', 'sourceLanguage': 'en', 'targetLanguage': 'ru'}
TERM = {'source': 'Straße', 'target': 'Улица', 'mode': 'exact', 'note': 'Реплика: «Да», | →'}


def _manage(client, action, payload):
    return client.post(f'/api/glossary-manager/{action}', json=payload)


def test_manager_creates_edits_copies_renames_and_deletes(client, monkeypatch):
    def offline(*args, **kwargs):
        raise AssertionError('the glossary manager must work with Ollama stopped')

    monkeypatch.setattr(app_module.requests, 'get', offline)
    assert client.get('/glossary-manager.html').status_code == 200
    with sqlite3.connect(app_module.DB_PATH) as connection:
        shared_glossary.delete(connection, NOVEL)
    response = _manage(client, 'create', MANAGED)
    assert response.status_code == 200
    original = response.get_json()
    assert original['entries'] == []
    assert client.get('/api/glossary-manager').get_json()['glossaries'][0]['terms'] == 0
    assert _manage(client, 'create', MANAGED).status_code == 409

    response = _manage(client, 'save', {**original, 'entries': [TERM]})
    assert response.status_code == 200
    saved = response.get_json()
    assert saved['entries'][0] == {**TERM, 'key': 'strasse', 'issue': ''}
    assert _manage(client, 'delete', original).status_code == 409
    copied = _manage(client, 'copy', {**saved, 'newName': 'Copy'}).get_json()
    renamed = _manage(client, 'rename', {**saved, 'newName': 'Renamed'}).get_json()
    assert renamed['entries'] == copied['entries'] == saved['entries']
    assert _manage(client, 'open', MANAGED).status_code == 404

    empty = _manage(client, 'save', {**renamed, 'entries': []}).get_json()
    assert empty['entries'] == []
    assert _manage(client, 'delete', empty).status_code == 200
    assert _manage(client, 'open', copied).get_json()['entries'] == saved['entries']


@pytest.mark.parametrize('file_format', ['txt', 'tsv', 'csv'])
def test_manager_round_trips_utf8_fields(client, file_format):
    created = _manage(client, 'create', MANAGED).get_json()
    saved = _manage(client, 'save', {**created, 'entries': [TERM]}).get_json()
    content = _manage(client, 'export', {**saved, 'format': file_format}).get_json()['content']
    preview = _manage(client, 'import', {'format': file_format, 'content': '\ufeff' + content}).get_json()
    assert preview['entries'] == [{**saved['entries'][0], 'line': 1 if file_format == 'txt' else 2}]


def test_import_and_merge_preserve_candidates_until_a_valid_choice_is_saved(client):
    created = _manage(client, 'create', MANAGED).get_json()
    saved = _manage(client, 'save', {**created, 'entries': [TERM]}).get_json()
    source = _manage(client, 'create', {**MANAGED, 'name': 'Another book'}).get_json()
    alternative = {**TERM, 'source': 'STRASSE', 'target': 'Дорога', 'mode': 'preferred'}
    source = _manage(client, 'save', {**source, 'entries': [alternative]}).get_json()
    preview = _manage(client, 'import', {
        'format': 'txt', 'content': 'STRASSE => Дорога | preferred\nStraße => Улица\nbroken\n',
    }).get_json()['entries']
    assert [row['key'] for row in preview[:2]] == ['strasse', 'strasse']
    assert preview[2]['issue'] and preview[2]['raw'] == 'broken'
    assert _manage(client, 'import', {'format': 'csv', 'content': '"unclosed'}).status_code == 400
    merged = _manage(client, 'merge', {**saved, 'names': ['Another book']}).get_json()['entries']
    assert merged == [{**source['entries'][0], 'origin': 'Another book'}]
    assert _manage(client, 'save', {**saved, 'entries': [TERM, *merged]}).status_code == 400
    assert _manage(client, 'save', {**saved, 'entries': [{**TERM, 'target': ''}]}).status_code == 400
    assert _manage(client, 'open', saved).get_json() == saved
    accepted = _manage(client, 'save', {**saved, 'entries': merged}).get_json()
    assert accepted['entries'] == source['entries']
    assert _manage(client, 'open', source).get_json() == source


def test_legacy_rows_are_registered_without_rewriting_them(conn):
    conn.execute(
        '''INSERT INTO shared_glossary_terms VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        (*NOVEL, 'darcy', 'Darcy', 'Дарси', 'preferred', 'Literary form', '2020-02-01 12:00:00'),
    )
    conn.commit()
    app_module.init_db()
    revision = shared_glossary.revision(conn, NOVEL)
    assert revision
    assert shared_glossary.listing(conn, *NOVEL[1:]) == [
        {'name': NOVEL[0], 'terms': 1, 'updated_at': '2020-02-01 12:00:00'},
    ]
    assert shared_glossary.load(conn, NOVEL) == [GlossaryTerm('Darcy', 'Дарси', 'preferred', 'Literary form')]
    app_module.init_db()
    assert shared_glossary.revision(conn, NOVEL) == revision


def test_prepare_uses_manager_edits_and_start_does_not_change_shared_glossary(client):
    created = _manage(client, 'create', MANAGED).get_json()
    term = {**TERM, 'source': 'Darcy', 'target': 'Дарси'}
    saved = _manage(client, 'save', {**created, 'entries': [term]}).get_json()
    StandInTranslator.proposed = [_record('Darcy', 'Guess')]
    pair = {'sourceLanguage': 'en', 'targetLanguage': 'ru', 'sharedGlossary': MANAGED['name']}
    _, body = _post(client, '/prepare', **pair)
    event = _completed(body)
    assert event['glossary'] == 'Darcy => Дарси | exact {' + TERM['note'] + '}'

    fields = {**pair, 'glossary': event['glossary']}
    previous_preview = _review_before_start(client, **fields)
    changed = _manage(client, 'save', {**saved, 'entries': [{**term, 'target': 'Дэрси'}]}).get_json()
    stale, _ = _post(client, '/translate', **fields, sharedTerminologyReview=previous_preview['review'])
    assert stale.status_code == 409
    fresh = stale.get_json()
    assert fresh['inherited'][0]['canonical'] == 'Darcy => Дэрси | exact {' + TERM['note'] + '}'
    response, _ = _post(client, '/translate', **fields, sharedTerminologyReview=fresh['review'])
    assert response.status_code == 200
    assert _manage(client, 'open', changed).get_json() == changed
    with sqlite3.connect(app_module.DB_PATH) as connection:
        assert connection.execute('SELECT COUNT(*) FROM translations').fetchone() == (1,)
        assert connection.execute('SELECT target_term FROM translation_terms').fetchone() == ('Дэрси',)
        assert [row[0] for row in connection.execute(
            'SELECT target_term FROM shared_glossary_terms WHERE name = ?', (MANAGED['name'],)
        )] == ['Дэрси']


def test_manager_glossary_can_exceed_the_per_book_term_limit(client):
    glossary = _manage(client, 'create', MANAGED).get_json()
    terms = [{**TERM, 'source': f'Term {index}'} for index in range(2100)]
    saved = _manage(client, 'save', {**glossary, 'entries': terms}).get_json()
    assert len(saved['entries']) == 2100
    content = _manage(client, 'export', {**saved, 'format': 'txt'}).get_json()['content']
    imported = _manage(client, 'import', {'format': 'txt', 'content': content}).get_json()['entries']
    assert len(imported) == 2100 and imported[-1]['source'] == 'Term 2099'
