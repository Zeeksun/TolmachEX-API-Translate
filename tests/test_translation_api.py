"""Test the external model adapter and the Flask jobs that call it."""

import io
import json
import threading
import pytest
import requests
from functools import partial

from glossary_api import parse_entity_array, response_schema
from translation_api import REASONING_EFFORTS

from translation_api import (
    TranslationAPIError,
    build_translation_api_config,
    call_model_api,
)


class FakeResponse:
    def __init__(self, status_code=200, data=None, headers=None):
        self.status_code = status_code
        self._data = data or {}
        self.headers = headers or {}
        self.ok = 200 <= status_code < 300
        self.closed = False

    def json(self):
        return self._data

    def close(self):
        self.closed = True


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


def _config(**overrides):
    values = {
        'base_url': 'https://api.openai.com/v1',
        'model': 'gpt-6-luna',
        'api_key': 'test-secret',
        'reasoning_effort': 'none',
    }
    values.update(overrides)
    return build_translation_api_config(**values)


def _success(finish_reason='stop'):
    return FakeResponse(data={
        'choices': [{
            'message': {'content': 'Переведённый текст.'},
            'finish_reason': finish_reason,
        }],
        'usage': {
            'prompt_tokens': 123,
            'completion_tokens': 45,
            'prompt_tokens_details': {'cached_tokens': 20},
        },
    })


def test_build_config_appends_chat_completions_and_keeps_secret_out_of_identity():
    config = _config()
    assert config['endpoint'] == 'https://api.openai.com/v1/chat/completions'
    assert config['base_url'] == 'https://api.openai.com/v1'
    assert config['model'] == 'gpt-6-luna'
    assert config['api_key'] == 'test-secret'


def test_build_config_accepts_full_chat_completions_endpoint():
    config = _config(base_url='https://api.openai.com/v1/chat/completions')
    assert config['endpoint'] == 'https://api.openai.com/v1/chat/completions'
    assert config['base_url'] == 'https://api.openai.com/v1'


def test_remote_http_endpoint_is_rejected():
    with pytest.raises(TranslationAPIError, match='Use HTTPS'):
        _config(base_url='http://api.example.com/v1')


def test_localhost_http_endpoint_is_allowed():
    config = _config(base_url='http://localhost:8000/v1')
    assert config['endpoint'] == 'http://localhost:8000/v1/chat/completions'


def test_chat_completion_sends_auth_reasoning_and_returns_usage():
    client = FakeClient([_success()])
    text, usage = call_model_api(_config(), 'Translate this.', client=client)

    assert text == 'Переведённый текст.'
    assert usage == {
        'input_tokens': 123,
        'output_tokens': 45,
        'cached_input_tokens': 20,
    }
    url, kwargs = client.calls[0]
    assert url == 'https://api.openai.com/v1/chat/completions'
    assert kwargs['headers']['Authorization'] == 'Bearer test-secret'
    assert kwargs['json']['model'] == 'gpt-6-luna'
    assert kwargs['json']['reasoning_effort'] == 'none'
    assert 'temperature' not in kwargs['json']
    assert kwargs['json']['max_completion_tokens'] == 8192


def test_reasoning_mode_omits_temperature():
    client = FakeClient([_success()])
    call_model_api(_config(reasoning_effort='medium'), 'Translate.', client=client)
    payload = client.calls[0][1]['json']
    assert payload['reasoning_effort'] == 'medium'
    assert 'temperature' not in payload


def test_auto_effort_omits_reasoning_and_temperature():
    client = FakeClient([_success()])
    call_model_api(_config(reasoning_effort='auto'), 'Translate.', client=client)
    payload = client.calls[0][1]['json']
    assert 'reasoning_effort' not in payload
    assert 'temperature' not in payload


def test_temporary_server_error_is_retried(monkeypatch):
    sleeps = []
    monkeypatch.setattr('translation_api.time.sleep', sleeps.append)
    client = FakeClient([FakeResponse(503), _success()])

    text, usage = call_model_api(_config(), 'Translate.', client=client)

    assert text == 'Переведённый текст.'
    assert usage['input_tokens'] == 123
    assert len(client.calls) == 2
    assert sleeps == [2]


def test_preparation_retries_connect_timeout_and_logs_only_safe_diagnostics():
    waits, events = [], []
    client = FakeClient([requests.ConnectTimeout('private network details'), FakeResponse(503), _success()])
    call_model_api(_config(), 'private prompt', client=client, preparation_retry_wait=waits.append,
                   diagnostic=lambda event, **info: events.append((event, info)))
    assert waits == [2, 5]
    assert [event for event, _ in events] == [
        'dispatch', 'network_timeout', 'dispatch', 'http_error', 'dispatch', 'accepted',
    ]
    assert events[1][1]['category'] == 'ConnectTimeout'
    assert all(info['elapsed_ms'] >= 0 for event, info in events if event != 'dispatch')
    assert 'private' not in repr(events) and 'test-secret' not in repr(events)


def test_translation_retains_its_transport_retry_policy(monkeypatch):
    sleeps = []
    monkeypatch.setattr('translation_api.time.sleep', sleeps.append)
    client = FakeClient([requests.ReadTimeout(), requests.ConnectionError(), _success()])
    call_model_api(_config(), 'Translate.', client=client)
    assert sleeps == [2, 5] and len(client.calls) == 3


def test_retry_after_header_is_respected_with_cap(monkeypatch):
    sleeps = []
    monkeypatch.setattr('translation_api.time.sleep', sleeps.append)
    client = FakeClient([FakeResponse(429, headers={'Retry-After': '50'}), _success()])

    call_model_api(_config(), 'Translate.', client=client)

    assert sleeps == [30]


def test_truncated_output_is_not_accepted_as_translation():
    client = FakeClient([_success(finish_reason='length')])
    with pytest.raises(TranslationAPIError, match='may be incomplete'):
        call_model_api(_config(), 'Translate.', client=client)


def test_old_compatible_provider_can_use_max_tokens_alias(monkeypatch):
    sleeps = []
    monkeypatch.setattr('translation_api.time.sleep', sleeps.append)
    bad_request = FakeResponse(400, {
        'error': {'message': 'max_completion_tokens is unsupported; use max_tokens'}
    })
    client = FakeClient([bad_request, _success()])

    result, _ = call_model_api(_config(), 'Translate.', client=client)

    assert result == 'Переведённый текст.'
    assert 'max_completion_tokens' not in client.calls[1][1]['json']
    assert client.calls[1][1]['json']['max_tokens'] == 8192


def _responses(text, **overrides):
    data = {
        'status': 'completed',
        'output': [
            {'type': 'reasoning'},
            {'type': 'message', 'content': [{'type': 'output_text', 'text': text}]},
        ],
        'usage': {
            'input_tokens': 123,
            'output_tokens': 45,
            'input_tokens_details': {'cached_tokens': 20},
        },
    }
    data.update(overrides)
    return FakeResponse(data=data)


def _entity(surface='Darcy'):
    return {'surface': surface, 'kind': 'person', 'variants': [], 'evidence': []}


def _rendering():
    return {'source': 'Darcy', 'target': 'Дарси', 'kind': 'person', 'mode': 'inflectable'}


def _entries(*entries):
    return json.dumps({'entries': entries}, ensure_ascii=False)


def _chat(text, reason='stop', **message):
    return FakeResponse(data={'choices': [
        {'finish_reason': reason, 'message': {'content': text, **message}},
    ]})


def test_basisweb_responses_payload_and_usage():
    url = 'https://gapi.basisweb.ru/v1/responses'
    config = _config(base_url='https://gapi.basisweb.ru/v1/', api_format='responses', reasoning_effort='medium')
    client = FakeClient([_responses('Перевод.')])
    assert config['base_url'] == 'https://gapi.basisweb.ru/v1'
    assert call_model_api(config, 'Translate.', client=client) == (
        'Перевод.', {'input_tokens': 123, 'output_tokens': 45, 'cached_input_tokens': 20},
    )
    endpoint, request = client.calls[0]
    assert endpoint == url
    assert request['allow_redirects'] is False
    assert request['json'] == {
        'model': 'gpt-6-luna',
        'input': 'Translate.',
        'max_output_tokens': 8192,
        'reasoning': {'effort': 'medium'},
    }


def test_incomplete_responses_output_is_rejected():
    client = FakeClient([_responses('Незаконченный', status='incomplete')])
    with pytest.raises(TranslationAPIError, match='may be incomplete'):
        call_model_api(_config(base_url='https://gapi.basisweb.ru/v1', api_format='responses'), 'Translate.', client=client)


@pytest.fixture
def api_jobs(tmp_path, monkeypatch):
    import translator

    def no_ollama(*args, **kwargs):
        raise AssertionError('This job does not need Ollama')

    db = tmp_path / 'translations.db'
    monkeypatch.setattr(translator, 'DB_PATH', str(db))
    monkeypatch.setattr(translator, 'UPLOAD_FOLDER', str(tmp_path))
    monkeypatch.setattr(translator, 'cache', translator.TranslationCache(str(tmp_path / 'cache.db')))
    monkeypatch.setattr(requests, 'get', no_ollama)
    monkeypatch.setattr('translation_api.time.sleep', lambda _: None)
    translator.init_db()
    return translator.app.test_client(), db


def _upload(prefix):
    return {
        'file': (io.BytesIO(b'Darcy entered. Darcy left.'), 'darcy.txt'),
        'sourceLanguage': 'en',
        'targetLanguage': 'ru',
        'genre': 'fiction',
        f'{prefix}Backend': 'openai_compatible',
        f'{prefix}ApiBaseUrl': 'https://gapi.basisweb.ru/v1/responses',
        f'{prefix}ApiFormat': 'responses',
        f'{prefix}ApiModel': 'test-model',
        f'{prefix}ApiKey': 'session-only-test-key',
    }


def _events(response):
    assert response.status_code == 200
    return [
        json.loads(line[6:]) for line in response.get_data(as_text=True).splitlines()
        if line.startswith('data: ')
    ]


def test_external_translation_resumes_after_exhausting_503_retries(api_jobs, monkeypatch):
    import translator

    client, db = api_jobs
    monkeypatch.setattr(
        translator.BookTranslator, 'split_into_chunks',
        lambda self, text: ['Darcy entered.', 'Darcy left.'],
    )
    upstream = FakeClient([
        _responses('Дарси вошёл.'), *[FakeResponse(503) for _ in range(4)],
        _responses('Дарси ушёл.'),
    ])
    monkeypatch.setattr(requests, 'post', upstream.post)
    events = _events(client.post('/translate', data={
        **_upload('translation'), 'glossary': 'Darcy => Дарси | exact {имя героя}',
    }))
    job_id = events[0]['translation_id']
    assert 'HTTP 503' in events[-1]['error']
    archived = client.get(f'/translations/{job_id}').get_json()
    assert archived['status'] == 'interrupted'
    assert json.loads(archived['draft_chunks']) == ['Дарси вошёл.']
    assert archived['translation_api_input_tokens'] == 123
    assert 'имя героя' in archived['glossary']
    assert client.post(f'/resume-translation/{job_id}', json={}).status_code == 400

    resumed = _events(client.post(
        f'/resume-translation/{job_id}', json={'translation_api_key': 'session-only-test-key'},
    ))
    assert resumed[-1]['status'] == 'stage1_completed'
    assert resumed[-1]['api_usage']['input_tokens'] == 246
    assert all(url == 'https://gapi.basisweb.ru/v1/responses' for url, _ in upstream.calls)
    assert len(upstream.calls) == 6
    assert b'session-only-test-key' not in db.read_bytes()
    finished = _events(client.post(f'/refine/{job_id}', json={'mode': 'skip'}))
    assert finished[-1]['status'] == 'completed'


def test_external_glossary_preparation_extracts_and_renders(api_jobs, monkeypatch):
    client, db = api_jobs
    upstream = FakeClient([
        _responses(_entries(_entity(), _entity('Absent'))),
        _responses(_entries(_rendering())),
    ])
    monkeypatch.setattr(requests, 'post', upstream.post)
    events = _events(client.post('/prepare', data={
        **_upload('glossary'), 'glossaryBackend': 'custom_api',
    }))
    completed = events[-1]
    assert completed['stage'] == 'completed'
    assert 'Darcy => Дарси' in completed['glossary']
    assert 'Absent' not in completed['glossary']
    assert completed['glossary_api_usage']['input_tokens'] == 246
    assert len(upstream.calls) == 2
    assert b'session-only-test-key' not in db.read_bytes()


def test_custom_glossary_api_uses_its_own_endpoint_and_credentials(api_jobs, monkeypatch):
    client, db = api_jobs
    upstream = FakeClient([
        _chat(_entries(_entity())),
        _chat(_entries(_rendering())),
    ])
    monkeypatch.setattr(requests, 'post', upstream.post)
    data = {
        **_upload('glossary'),
        'glossaryBackend': 'custom_api',
        'glossaryApiBaseUrl': 'https://glossary.example/v2',
        'glossaryApiFormat': 'chat_completions',
        'glossaryApiModel': 'glossary-model',
        'glossaryApiKey': 'glossary-only-secret',
    }
    events = _events(client.post('/prepare', data=data))

    assert events[-1]['stage'] == 'completed'
    assert len(upstream.calls) == 2
    assert all(url == 'https://glossary.example/v2/chat/completions' for url, _ in upstream.calls)
    assert all(call['headers']['Authorization'] == 'Bearer glossary-only-secret'
               for _, call in upstream.calls)
    assert all(call['json']['model'] == 'glossary-model' for _, call in upstream.calls)
    assert b'glossary-only-secret' not in db.read_bytes()


@pytest.mark.parametrize('api_format', ['chat_completions', 'responses'])
@pytest.mark.parametrize('effort', sorted(REASONING_EFFORTS))
def test_reasoning_effort_reaches_both_configurable_roles(api_jobs, monkeypatch, api_format, effort):
    import translator

    client, _ = api_jobs
    reply = _chat if api_format == 'chat_completions' else _responses
    upstream = FakeClient([reply(_entries(_entity())), reply(_entries(_rendering())),
                           reply('Дарси вошёл. Дарси ушёл.')])
    monkeypatch.setattr(requests, 'post', upstream.post)
    monkeypatch.setattr(translator.BookTranslator, 'split_into_chunks', lambda self, text: [text])
    for role, endpoint, expected_stage in (
        ('glossary', '/prepare', 'completed'), ('translation', '/translate', 'stage1_completed'),
    ):
        data = _upload(role)
        data.update({
            f'{role}ApiBaseUrl': 'https://reasoning.example/v1',
            f'{role}ApiFormat': api_format,
            f'{role}ApiReasoningEffort': effort,
        })
        if role == 'glossary':
            data['glossaryBackend'] = 'custom_api'
        events = _events(client.post(endpoint, data=data))
        assert expected_stage in (events[-1].get('stage'), events[-1].get('status'))
    assert len(upstream.calls) == 3
    for _, request in upstream.calls:
        body = request['json']
        if api_format == 'chat_completions':
            assert body.get('reasoning_effort') == (None if effort == 'auto' else effort)
        else:
            assert body.get('reasoning') == (None if effort == 'auto' else {'effort': effort})


def _structured(client, config=None, diagnostic=None):
    return call_model_api(
        config or _config(base_url='https://structured.example/v1'), 'Return ONLY a JSON array.',
        client=client, schema=response_schema('extracting'), diagnostic=diagnostic,
        validate=partial(parse_entity_array, stage='extracting'),
    )


@pytest.mark.parametrize('api_format', ['chat_completions', 'responses'])
def test_explicit_format_fallback_is_remembered(api_format):
    address = f'https://format-{api_format}.example/v1'
    config = _config(base_url=address, api_format=api_format)
    reply = _chat if api_format == 'chat_completions' else _responses
    unsupported_schema = FakeResponse(400, {
        'error': {'param': 'response_format', 'message': 'json_schema is unsupported'},
    })
    unsupported_parameter = FakeResponse(422, {
        'error': {'param': 'response_format', 'code': 'unsupported_parameter'},
    })
    provider = FakeClient([unsupported_schema, unsupported_parameter, reply('[]'), reply('[]')])

    assert _structured(provider, config)[0] == []
    assert _structured(provider, config)[0] == []
    payloads = [request['json'] for _, request in provider.calls]
    modes = [
        (body.get('response_format') or body.get('text', {}).get('format') or {}).get('type')
        for body in payloads
    ]
    assert modes == ['json_schema', 'json_object', None, None]
    assert 'entries' in json.dumps(payloads[0])


@pytest.mark.parametrize(('response', 'code'), [
    (FakeResponse(400, {'error': {'param': 'reasoning_effort', 'code': 'unsupported_value'}}), 'reasoning_unsupported'),
    (FakeResponse(401, {'error': {'message': 'response_format is unsupported'}}), 'auth'),
    (FakeResponse(429, {'error': {'code': 'insufficient_quota'}}), 'billing'),
    (FakeResponse(400, {'error': {'code': 'invalid_json_schema', 'param': 'response_format'}}), 'api_error'),
    (_chat(None, refusal='synthetic refusal'), 'refusal'),
    (_chat(_entries(), reason='content_filter'), 'filtered'),
])
def test_permanent_failures_avoid_all_retries(response, code):
    upstream = FakeClient([response])
    with pytest.raises(TranslationAPIError) as error:
        _structured(upstream)
    assert error.value.code == code
    assert len(upstream.calls) == 1


def test_corrective_retry_and_reasoning_parts():
    messages = [
        {'type': 'reasoning', 'text': 'Private synthetic scratchpad [x]'},
        {'type': 'text', 'text': _entries(_entity())},
    ]
    provider = FakeClient([_chat('broken ['), _chat(messages, reasoning_content='[separate]')])
    trace = []
    entries, _ = _structured(provider, diagnostic=lambda code, **data: trace.append((code, data)))
    assert entries == [_entity()]
    assert [code for code, _ in trace] == ['json_syntax', 'accepted']
    assert type(trace[0][1]['position']) is int
    assert 'close every bracket' in provider.calls[1][1]['json']['messages'][0]['content']
    assert 'scratchpad' not in str(trace)


def test_explicit_truncation_increases_budget_once():
    upstream = FakeClient([_chat('unfinished', 'length'), _chat('unfinished', 'length')])
    with pytest.raises(TranslationAPIError) as error:
        _structured(upstream)
    assert error.value.code == 'truncated'
    assert [call['json']['max_completion_tokens'] for _, call in upstream.calls] == [8192, 16384]


def test_glossary_resumes_excerpt_31_and_later_rendering_without_rebilling(api_jobs, monkeypatch):
    import translator

    client, db = api_jobs
    excerpts = [f'Darcy entered room {number}. Alice arrived.' for number in range(1, 34)]
    book = ' '.join(excerpts).encode('ascii')
    monkeypatch.setattr(translator, 'split_book_for_api', lambda _: excerpts)
    monkeypatch.setattr(translator.BookTranslator, 'PREPARE_BATCH_TERMS', 1)
    entities = _entries(_entity(), _entity('Alice'))
    alice = {'source': 'Alice', 'target': 'Алиса', 'kind': 'person', 'mode': 'inflectable'}

    def submit(action='auto', effort='auto', signature=None, http=client):
        data = {
            **_upload('glossary'), 'file': (io.BytesIO(book), 'novel.txt'),
            'glossaryBackend': 'custom_api', 'glossaryApiReasoningEffort': effort,
            'glossaryApiFormat': 'chat_completions', 'glossaryApiBaseUrl': 'https://resume.example/v1',
            'prepareAction': action,
        }
        if signature:
            data['prepareSignature'] = signature
        return http.post('/prepare', data=data)

    first = FakeClient([_chat(entities) for _ in range(30)] + [_chat('['), _chat('[')])
    monkeypatch.setattr(requests, 'post', first.post)
    interrupted = _events(submit())[-1]
    assert interrupted['error_code'] == 'json_syntax'
    assert interrupted['checkpoint']['excerpts'] == 30
    assert len(first.calls) == 32

    # A new client and new BookTranslator rehydrate from the database, not the prior worker.
    restarted_client = translator.app.test_client()
    mismatch = submit(effort='low', http=restarted_client).get_json()
    assert mismatch['other_config'] and not mismatch['compatible']
    assert submit('restart').get_json()['error_code'] == 'confirm_restart'
    assert submit('restart', effort='low', signature=interrupted['checkpoint']['signature']).status_code == 409
    assert submit(http=restarted_client).get_json()['excerpts'] == 30

    second = FakeClient([_chat(entities) for _ in range(3)] + [_chat(_entries(alice)), _chat('['), _chat('[')])
    monkeypatch.setattr(requests, 'post', second.post)
    render_failed = _events(submit('resume', http=restarted_client))[-1]
    assert render_failed['checkpoint']['stage'] == 'rendering'
    assert render_failed['checkpoint']['excerpts'] == 33
    assert render_failed['checkpoint']['batches'] == 1
    assert len(second.calls) == 6
    for number, (_, request) in zip(range(31, 34), second.calls):
        assert f'room {number}.' in request['json']['messages'][0]['content']

    final = FakeClient([_chat(_entries(_rendering()))])
    monkeypatch.setattr(requests, 'post', final.post)
    completed = _events(submit('resume', http=restarted_client))[-1]
    assert completed['stage'] == 'completed'
    assert completed['glossary'].count('Darcy => Дарси') == 1
    assert completed['glossary'].count('Alice => Алиса') == 1
    assert len(final.calls) == 1
    assert b'session-only-test-key' not in db.read_bytes()


def test_stopping_preparation_saves_checked_in_flight_excerpt_without_starting_another(api_jobs, monkeypatch):
    import translator

    client, _ = api_jobs
    monkeypatch.setattr(translator, 'split_book_for_api', lambda _: ['Darcy entered.', 'Darcy left.'])
    entered = threading.Event()
    release = threading.Event()
    provider = FakeClient([_chat(_entries(_entity()))])

    def post(url, **request):
        entered.set()
        assert release.wait(5)
        return provider.post(url, **request)

    monkeypatch.setattr(requests, 'post', post)
    response = client.post('/prepare', data={
        **_upload('glossary'), 'glossaryBackend': 'custom_api',
        'glossaryApiBaseUrl': 'https://cancel.example/v1', 'glossaryApiFormat': 'chat_completions',
    })
    try:
        assert entered.wait(5)
        cancelled = client.post('/prepare/cancel/' + response.headers['X-Prepare-Id'])
        assert cancelled.get_json() == {'stopping': True}
    finally:
        release.set()
    interrupted = _events(response)[-1]
    assert interrupted['error_code'] == 'cancelled'
    assert interrupted['checkpoint']['excerpts'] == 1
    assert len(provider.calls) == 1


def test_glossary_reconciliation_replays_conflicts_and_references_after_restart(api_jobs, monkeypatch):
    import translator

    client, _ = api_jobs
    monkeypatch.setattr(translator.BookTranslator, 'PREPARE_BATCH_TERMS', 1)
    monkeypatch.setattr(translator.BookTranslator, 'harvest_proper_noun_candidates', lambda *a, **k: [])
    first_quote = 'Alice Fenwick, also called Miss Fenwick, visited Lantern Tower.'
    second_quote = 'Alise saw Alice Fenwick.'
    text = first_quote + ' ' + second_quote + ' Far from there stood West Reach.'
    extraction = _entries(
        _entity('Alice Fenwick') | {'variants': ['Fenwick', 'Miss Fenwick'], 'evidence': [first_quote]},
        _entity('Alise') | {'evidence': [second_quote]},
    )
    ruling = _entries({'group': 1, 'same_entity': True, 'canonical': 'Alice Fenwick'})

    def row(source, target):
        return _rendering() | {'source': source, 'target': target}

    first = _entries(row('Alice Fenwick', 'Алиса Фенвик'), row('Fenwick', 'Фенвик'),
                     row('Miss Fenwick', 'мисс Фенвик'),
                     row('Lantern Tower', 'Башня Фонаря'), row('West Reach', 'Западный Предел'))
    second = _entries(row('Alise', 'Элис'), row('Alice Fenwick', 'Алисия Фенуик'))

    def submit(action, model='test-model', http=client):
        return _events(http.post('/prepare', data={
            **_upload('glossary'), 'file': (io.BytesIO(text.encode()), 'book.txt'),
            'glossaryBackend': 'custom_api', 'glossaryApiFormat': 'chat_completions',
            'glossaryApiBaseUrl': 'https://reconcile.example/v1', 'glossaryApiModel': model,
            'prepareAction': action,
        }))

    interrupted_api = FakeClient([_chat(extraction), _chat(ruling), _chat(first), FakeResponse(402)])
    monkeypatch.setattr(requests, 'post', interrupted_api.post)
    interrupted = submit('new')[-1]
    assert interrupted['checkpoint']['batches'] == 1

    resumed_api = FakeClient([_chat(second)])
    monkeypatch.setattr(requests, 'post', resumed_api.post)
    restarted_client = translator.app.test_client()
    resumed = submit('resume', http=restarted_client)[-1]
    continuous_api = FakeClient([_chat(extraction), _chat(ruling), _chat(first), _chat(second)])
    monkeypatch.setattr(requests, 'post', continuous_api.post)
    uninterrupted = submit('new', model='continuous-model')[-1]
    assert resumed['stage'] == uninterrupted['stage'] == 'completed'
    for key in ('glossary', 'entities', 'entity_resolution', 'rendering_conflicts', 'rendering_statistics'):
        assert resumed[key] == uninterrupted[key]
    assert len(resumed_api.calls) == 1
    prompt = resumed_api.calls[0][1]['json']['messages'][0]['content']
    assert prompt == interrupted_api.calls[-1][1]['json']['messages'][0]['content']
    assert prompt == continuous_api.calls[-1][1]['json']['messages'][0]['content']
    assert 'Алиса Фенвик' in prompt and 'Alise' in prompt
    assert {row['source'] for row in resumed['entities']} == {'Alise', 'Lantern Tower'}
    assert [conflict['type'] for conflict in resumed['rendering_conflicts']] == ['source', 'entity']
    assert any(choice['target'] == 'мисс Фенвик' for choice in resumed['rendering_conflicts'][1]['choices'])
    first_stats, second_stats = resumed['rendering_statistics']
    assert first_stats['rejected'] == {'outside_batch_context': 1}
    assert first_stats['accepted_batch_candidates'] == 1 and first_stats['context_additions'] == 3
    assert second_stats['previously_processed_forms'] == second_stats['withheld_records'] == 1


def test_external_glossary_keeps_shared_approved_rendering(api_jobs, monkeypatch):
    import sqlite3
    from shared_glossary import load, revision, store
    from terminology import GlossaryTerm

    client, database = api_jobs
    scope = ('Series', 'en', 'ru')
    shared = GlossaryTerm('Darcy', 'Д’Арси', 'exact', 'approved series spelling')
    with sqlite3.connect(database) as conn:
        store(conn, scope, [shared])
        before = revision(conn, scope)
    provider = FakeClient([_chat(_entries(_entity())), _chat(_entries(_rendering()))])
    monkeypatch.setattr(requests, 'post', provider.post)
    completed = _events(client.post('/prepare', data={
        **_upload('glossary'), 'glossaryBackend': 'custom_api', 'glossaryApiFormat': 'chat_completions',
        'glossaryApiBaseUrl': 'https://shared-approved.example/v1', 'sharedGlossary': 'Series',
    }))[-1]
    assert 'Д’Арси' in provider.calls[-1][1]['json']['messages'][0]['content']
    assert completed['glossary'] == 'Darcy => Д’Арси | exact {approved series spelling}'
    assert completed['shared_glossary_revision'] == before
    assert completed['rendering_conflicts'][0]['choices'][0]['approved']
    with sqlite3.connect(database) as conn:
        assert load(conn, scope) == [shared]
        assert revision(conn, scope) == before
