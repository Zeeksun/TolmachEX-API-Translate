"""Test the external model adapter and the Flask jobs that call it."""

import io
import json
import pytest
import requests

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
    assert 'reasoning_effort' not in kwargs['json']
    assert 'temperature' not in kwargs['json']
    assert kwargs['json']['max_completion_tokens'] == 8192


def test_reasoning_mode_omits_temperature():
    client = FakeClient([_success()])
    call_model_api(_config(reasoning_effort='medium'), 'Translate.', client=client)
    payload = client.calls[0][1]['json']
    assert 'reasoning_effort' not in payload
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
        _responses('[{"surface":"Darcy","kind":"person"},{"surface":"Absent","kind":"person"}]'),
        _responses('[{"source":"Darcy","target":"Дарси","mode":"inflectable"}]'),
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
        FakeResponse(data={'choices': [{'message': {'content': '[{"surface":"Darcy","kind":"person"}]'}}]}),
        FakeResponse(data={'choices': [{'message': {'content': '[{"source":"Darcy","target":"Дарси","mode":"inflectable"}]'}}]}),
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
