"""Exercise glossary review, job persistence and real Stage 1 request bodies."""

import io
import json
import sqlite3

import pytest
import requests

import shared_glossary
import translator
from frontier_glossary import FrontierResult
from terminology import GlossaryTerm


PAIR = {'sourceLanguage': 'en', 'targetLanguage': 'ru'}
SCOPE = ('Series', 'en', 'ru')
SELECTION = {**PAIR, 'sharedGlossary': SCOPE[0]}
MANAGER = {**PAIR, 'name': SCOPE[0]}


def response(data, status=200):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(data).encode('utf-8')
    result._content_consumed = True
    return result


class ModelTransport:
    def __init__(self):
        self.prompts = []
        self.before_reply = lambda *_: 200

    def request(self, method, url, **kwargs):
        method = method.lower()
        if method == 'get' and url == 'http://localhost:11434/api/ps':
            return response({'models': []})
        if method == 'post' and url == 'http://localhost:11434/api/show':
            return response({'parameters':'num_ctx 8192'})
        if method == 'get' and url == 'http://localhost:11434/api/tags':
            return response({'models': []})
        assert method == 'post', (method, url)
        body = kwargs['json']
        if url == 'http://localhost:11434/api/generate':
            prompt = body['prompt']
            data = {'response': 'Синтетический перевод.'}
        elif url == 'https://translation.example/v1/chat/completions':
            prompt = body['messages'][0]['content']
            data = {'choices': [{'message': {'content': 'Синтетический перевод.'}, 'finish_reason': 'stop'}]}
        elif url == 'https://translation.example/v1/responses':
            prompt = body['input']
            data = {'status': 'completed', 'output': [
                {'type': 'message', 'content': [{'type': 'output_text', 'text': 'Синтетический перевод.'}]},
            ]}
        else:
            pytest.fail(f'Unexpected network request: {method} {url}')
        self.prompts.append((url, prompt))
        return response(data, self.before_reply(len(self.prompts), prompt))


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    database = tmp_path / 'translations.db'
    monkeypatch.setattr(translator, 'DB_PATH', str(database))
    monkeypatch.setattr(translator, 'UPLOAD_FOLDER', str(tmp_path))
    monkeypatch.setattr(translator, 'TRANSLATIONS_FOLDER', str(tmp_path))
    monkeypatch.setattr(translator, 'cache', translator.TranslationCache(str(tmp_path / 'cache.db')))
    translator.init_db()
    transport = ModelTransport()
    monkeypatch.setattr(requests.Session, 'request', lambda _, *args, **kw: transport.request(*args, **kw))
    monkeypatch.setattr('translation_api.time.sleep', lambda _: None)
    return translator.app.test_client(), database, transport


def seed(database, *terms, scope=SCOPE):
    with sqlite3.connect(database) as conn:
        shared_glossary.store(conn, scope, terms)


def shared_snapshot(database):
    with sqlite3.connect(database) as conn:
        return (
            conn.execute('SELECT * FROM shared_glossaries ORDER BY name, source_lang, target_lang').fetchall(),
            conn.execute('SELECT * FROM shared_glossary_terms ORDER BY name, source_lang, target_lang, source_key').fetchall(),
        )


def upload(client, route, book, **fields):
    return client.post(route, data={
        **PAIR, 'model': 'stub', 'genre': 'fiction',
        'file': (io.BytesIO(book.encode('utf-8')), 'synthetic.txt'), **fields,
    })


def preview(client, book, glossary, **fields):
    reviewed = upload(client, '/shared-terminology-preview', book, **SELECTION, glossary=glossary, **fields)
    assert reviewed.status_code == 200, reviewed.get_json()
    return reviewed.get_json()


def events(result):
    assert result.status_code == 200
    return [json.loads(line[6:]) for line in result.get_data(as_text=True).splitlines() if line.startswith('data: ')]


def start(client, book, glossary, review=None, **fields):
    if review:
        fields = {**SELECTION, **fields, 'sharedTerminologyReview': review['review']}
    translated = events(upload(client, '/translate', book, glossary=glossary, **fields))
    assert translated[-1]['status'] == 'stage1_completed', translated[-1]
    return translated[0]['translation_id']


def saved_terms(database, job):
    with sqlite3.connect(database) as conn:
        return conn.execute(
            '''SELECT source_term, target_term, enforcement_mode, note
               FROM translation_terms WHERE translation_id = ? ORDER BY id''', (job,),
        ).fetchall()


def backend_fields(api_format):
    return {
        'translationBackend': 'openai_compatible', 'translationApiBaseUrl': 'https://translation.example/v1',
        'translationApiModel': 'stub', 'translationApiKey': 'synthetic-test-key', 'translationApiFormat': api_format,
    }


def test_prepare_includes_relevant_shared_terms_when_model_proposes_nothing(pipeline, monkeypatch):
    client, database, transport = pipeline
    terms = [
        GlossaryTerm('Task Force', 'Оперативная группа'),
        GlossaryTerm('Flagship', 'Флагман'),
        GlossaryTerm('Jump Drive', 'Прыжковый двигатель'),
    ]
    seed(database, *terms, GlossaryTerm('Escort', 'Эскорт'), scope=('Test Priority', 'en', 'ru'))
    book = ('The Task Force approached the enemy fleet. The Flagship ordered all vessels '
            'to activate their Jump Drive. Meanwhile, the Battlecruiser remained behind to protect the station.')
    monkeypatch.setattr(translator.BookTranslator, 'build_glossary_candidates', staticmethod(lambda *a, **k: ([], [])))
    monkeypatch.setattr(translator.BookTranslator, 'adjudicate_entity_clusters', lambda *a, **k: ([], []))
    monkeypatch.setattr(translator.BookTranslator, 'propose_proper_noun_records', lambda *a, **k: [])

    before = shared_snapshot(database)
    prepared = events(upload(client, '/prepare', book, sharedGlossary='Test Priority'))[-1]
    assert prepared['stage'] == 'completed'
    assert prepared['glossary'] == shared_glossary.to_text(terms)
    assert prepared['shared_glossary'] == {'name': 'Test Priority', 'applied': [term.source for term in terms]}
    assert prepared['entity_resolution']['added_by_model'] == []
    assert shared_snapshot(database) == before
    assert not transport.prompts


@pytest.mark.parametrize('draft_change', ['prepared', 'manual', 'verification', 'deleted', 'omitted'])
def test_preparation_draft_and_verification_reach_the_real_model_prompt(pipeline, monkeypatch, draft_change):
    client, database, transport = pipeline
    seed(database, GlossaryTerm('Darcy', 'Канонический Дарси', 'exact', 'Canonical note'))
    before = shared_snapshot(database)
    proposed = [{'source': 'Pemberley', 'target': 'Новый Пемберли', 'mode': 'preferred'}]
    if draft_change != 'omitted':
        proposed.append({'source': 'Darcy', 'target': 'Вариант подготовки', 'mode': 'preferred'})
    book = 'Darcy visited Pemberley.'
    monkeypatch.setattr(translator.BookTranslator, 'build_glossary_candidates', staticmethod(lambda *a, **k: ([], [])))
    monkeypatch.setattr(translator.BookTranslator, 'adjudicate_entity_clusters', lambda *a, **k: ([], []))
    monkeypatch.setattr(translator.BookTranslator, 'propose_proper_noun_records', lambda *a, **k: proposed)
    prepared = events(upload(client, '/prepare', book, **SELECTION))[-1]
    assert prepared['stage'] == 'completed'
    assert prepared['shared_glossary']['applied'] == ['Darcy']
    assert 'Вариант подготовки' not in prepared['glossary']
    assert 'Darcy => Канонический Дарси | exact {Canonical note}' in prepared['glossary']
    assert prepared['entity_resolution']['added_by_model'] == (
        ['pemberley'] if draft_change == 'omitted' else ['darcy', 'pemberley']
    )
    draft = prepared['glossary']
    if draft_change == 'manual':
        draft = draft.replace('Канонический Дарси', 'Ручной вариант')
    elif draft_change == 'verification':
        alternative = draft.replace('Канонический Дарси', 'Вариант проверки')
        monkeypatch.setattr(translator, 'verify_glossary', lambda *a, **kw:
                            FrontierResult(alternative, 'custom', 'Stub', 'stub', [], False))
        verified = client.post('/verify-glossary-frontier', json={**PAIR, 'provider': 'custom', 'glossary': draft})
        assert verified.status_code == 200
        draft = verified.get_json()['glossary']
        assert 'Вариант проверки' in draft
    elif draft_change == 'deleted':
        draft = '\n'.join(line for line in draft.splitlines() if not line.startswith('Darcy'))

    warning = client.post('/shared-terminology-preview', json={**SELECTION, 'glossary': draft}).get_json()
    assert bool(warning['inherited'] and warning['inherited'][0]['book']) == (draft_change in {'manual', 'verification'})
    reviewed = preview(client, book, draft)
    assert bool(reviewed['inherited'][0].get('added')) == (draft_change == 'deleted')
    assert not transport.prompts
    denied = upload(client, '/translate', book, glossary=draft, **SELECTION)
    assert denied.status_code == 409
    assert not transport.prompts
    with sqlite3.connect(database) as conn:
        assert conn.execute('SELECT COUNT(*) FROM translations').fetchone() == (0,)
    job = start(client, book, draft, reviewed)
    assert set(saved_terms(database, job)) == {
        ('Darcy', 'Канонический Дарси', 'exact', 'Canonical note'),
        ('Pemberley', 'Новый Пемберли', 'preferred', ''),
    }
    assert len(transport.prompts) == 1
    prompt = transport.prompts[0][1]
    assert 'Канонический Дарси' in prompt and 'Canonical note' in prompt and 'Новый Пемберли' in prompt
    assert all(value not in prompt for value in ('Вариант подготовки', 'Ручной вариант', 'Вариант проверки'))
    assert shared_snapshot(database) == before


def test_changes_before_start_require_review_and_running_job_keeps_snapshot(pipeline, monkeypatch):
    client, database, transport = pipeline
    seed(database, GlossaryTerm('Darcy', 'Первый канон'))
    book = 'Darcy entered.\n\nDarcy left.'
    draft = 'Darcy => Первый канон'
    old_review = preview(client, book, draft)
    seed(database, GlossaryTerm('Darcy', 'Канон на момент старта', 'exact', 'Frozen note'))
    before_start = shared_snapshot(database)
    stale = upload(client, '/translate', book, glossary=draft, **SELECTION,
                   sharedTerminologyReview=old_review['review'], **backend_fields('responses'))
    assert stale.status_code == 409 and not transport.prompts
    assert shared_snapshot(database) == before_start
    reviewed = preview(client, book, draft)
    assert reviewed['inherited'][0]['canonical'] == 'Darcy => Канон на момент старта | exact {Frozen note}'
    monkeypatch.setattr(translator.BookTranslator, 'split_into_chunks', lambda _, text: text.split('\n\n'))

    def interrupt(call_number, _):
        if call_number == 1:
            with translator.app.test_client() as manager:
                details = manager.post('/api/glossary-manager/open', json=MANAGER).get_json()
                saved = manager.post('/api/glossary-manager/save', json={
                    **MANAGER, 'revision': details['revision'], 'merge': True,
                    'entries': [{'source': 'Darcy', 'target': 'Поздний канон', 'mode': 'preferred', 'note': ''}],
                })
                assert saved.status_code == 200
            return 200
        return 503

    transport.before_reply = interrupt
    interrupted = events(upload(client, '/translate', book, glossary=draft, **SELECTION,
                                sharedTerminologyReview=reviewed['review'], **backend_fields('responses')))
    job = interrupted[0]['translation_id']
    assert 'HTTP 503' in interrupted[-1]['error']
    assert len(transport.prompts) == 5
    assert all('Канон на момент старта' in prompt and 'Поздний канон' not in prompt
               for _, prompt in transport.prompts)
    current = shared_snapshot(database)
    assert current != before_start

    transport.before_reply = lambda *_: 200
    resumed = events(client.post(f'/resume-translation/{job}', json={'translation_api_key': 'synthetic-test-key'}))
    assert resumed[-1]['status'] == 'stage1_completed'
    assert len(transport.prompts) == 6 and 'Darcy left.' in transport.prompts[-1][1]
    assert 'Канон на момент старта' in transport.prompts[-1][1]
    assert 'Поздний канон' not in transport.prompts[-1][1]
    assert saved_terms(database, job) == [('Darcy', 'Канон на момент старта', 'exact', 'Frozen note')]
    assert shared_snapshot(database) == current


def test_partial_manual_save_and_start_without_saving_or_selecting(pipeline):
    client, database, transport = pipeline
    seed(database, GlossaryTerm('Straße', 'Каноническая улица', 'exact', 'Original note'))
    book = 'STRASSE connects Elm and Oak.'
    draft = 'STRASSE => Книжный вариант\nElm => Вяз\nOak => Дуб'
    proposed = client.post('/api/glossary-manager/preview-book-update', json={
        **MANAGER, 'glossary': draft,
    })
    assert proposed.status_code == 200
    review = proposed.get_json()
    assert [change['kind'] for change in review['changes']] == ['changed', 'new', 'new']
    assert review['changes'][0]['previous']['source'] == 'Straße'
    duplicate = client.post('/api/glossary-manager/preview-book-update', json={
        **MANAGER, 'glossary': draft + '\nStraße => Повтор',
    })
    assert duplicate.status_code == 400
    assert 'duplicate source term' in duplicate.get_json()['error']
    before = shared_snapshot(database)
    job_without_save = start(client, book, draft, preview(client, book, draft), documentFingerprint='0' * 64)
    assert shared_snapshot(database) == before
    historical_terms = saved_terms(database, job_without_save)
    assert historical_terms[0] == ('STRASSE', 'Каноническая улица', 'exact', 'Original note')
    with sqlite3.connect(database) as conn:
        historical_job = conn.execute('SELECT * FROM translations WHERE id = ?', (job_without_save,)).fetchone()
        historical_draft = conn.execute('SELECT * FROM workspace_glossaries').fetchall()
    assert len(historical_draft) == 1

    partial = client.post('/api/glossary-manager/save', json={
        **MANAGER, 'revision': review['revision'], 'merge': True, 'entries': [review['changes'][1]['term']],
    })
    assert partial.status_code == 200
    assert [entry['source'] for entry in partial.get_json()['entries']] == ['Straße', 'Elm']
    after_save = shared_snapshot(database)
    start(client, book + ' It is new.', draft, preview(client, book + ' It is new.', draft))
    assert 'Вяз' in transport.prompts[-1][1] and 'Дуб' in transport.prompts[-1][1]
    assert 'Книжный вариант' not in transport.prompts[-1][1]
    assert shared_snapshot(database) == after_save

    no_selection = start(client, book, draft)
    assert 'Книжный вариант' in transport.prompts[-1][1]
    assert 'Каноническая улица' not in transport.prompts[-1][1]
    assert saved_terms(database, no_selection)[0] == ('STRASSE', 'Книжный вариант', 'inflectable', '')
    assert shared_snapshot(database) == after_save
    with sqlite3.connect(database) as conn:
        assert conn.execute('SELECT * FROM translations WHERE id = ?', (job_without_save,)).fetchone() == historical_job
        assert conn.execute('SELECT * FROM workspace_glossaries').fetchall() == historical_draft
    assert saved_terms(database, job_without_save) == historical_terms


def test_sync_book_glossary_uses_latest_shared_terms_without_writing_shared_glossary(pipeline):
    client, database, transport = pipeline
    seed(database,
         GlossaryTerm('Straße', 'Старый вариант'),
         GlossaryTerm('Oak', 'Старый дуб'))
    draft = ('# book notes\r\n'
             'STRASSE => Книжный вариант | inflectable {Ручное примечание}\r\n'
             'Oak => Дуб | preferred {Сохранить примечание}\r\n'
             'Elm => Вяз | exact\r\n')
    seed(database,
         GlossaryTerm('Straße', 'Каноническая улица', 'exact', 'Каноническое примечание'),
         GlossaryTerm('Oak', 'Дуб', 'preferred', 'Сохранить примечание'))
    before = shared_snapshot(database)

    response = client.post('/api/glossary-manager/sync-book', json={**MANAGER, 'glossary': draft})

    assert response.status_code == 200, response.get_json()
    result = response.get_json()
    assert result['glossary'] == ('# book notes\r\n'
                                  'STRASSE => Каноническая улица | exact {Каноническое примечание}\r\n'
                                  'Oak => Дуб | preferred {Сохранить примечание}\r\n'
                                  'Elm => Вяз | exact\r\n')
    assert (result['synced'], result['matching'], result['new']) == (1, 1, 1)
    assert shared_snapshot(database) == before
    assert not transport.prompts


@pytest.mark.parametrize('backend', ['ollama', 'responses', 'chat_completions'])
def test_payload_uses_selected_pair_unicode_modes_and_only_relevant_terms(pipeline, monkeypatch, backend):
    client, database, transport = pipeline
    seed(database, GlossaryTerm('Straße', 'Канон', 'exact', 'Canonical mode note'),
         GlossaryTerm('Brücke', 'Канонический мост', 'preferred'),
         *(GlossaryTerm(f'Unrelated-{i}', f'NO-SEND-{i}') for i in range(2200)))
    seed(database, GlossaryTerm('Straße', 'UNSELECTED'), scope=('Other series', 'en', 'ru'))
    seed(database, GlossaryTerm('Straße', 'WRONG-PAIR'), scope=('Series', 'en', 'de'))
    monkeypatch.setattr(translator.BookTranslator, 'split_into_chunks', lambda _, text: text.split('\n\n'))
    book = 'STRASSE is here.\n\nBrücke is elsewhere.'
    draft = 'strasse => Канон | preferred {Unconfirmed note}'
    reviewed = preview(client, book, draft)
    assert reviewed['inherited'][0]['book'] == draft
    before = shared_snapshot(database)
    fields = backend_fields(backend) if backend != 'ollama' else {}
    job = start(client, book, draft, reviewed, **fields)
    assert set(saved_terms(database, job)) == {
        ('strasse', 'Канон', 'exact', 'Canonical mode note'),
        ('Brücke', 'Канонический мост', 'preferred', ''),
    }
    assert len(transport.prompts) == 2
    assert all(url.endswith({'ollama': '/api/generate', 'responses': '/responses',
                             'chat_completions': '/chat/completions'}[backend]) for url, _ in transport.prompts)
    first, second = [prompt for _, prompt in transport.prompts]
    assert '"strasse" => "Канон" (use this target form exactly)' in first
    assert 'Canonical mode note' in first and 'Канонический мост' not in first
    assert 'Канонический мост' in second and 'Canonical mode note' not in second
    assert all(value not in first + second for value in ('NO-SEND-', 'UNSELECTED', 'WRONG-PAIR', 'Unconfirmed note'))
    assert shared_snapshot(database) == before
