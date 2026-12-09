"""The app has no login, so who can reach it is the whole of its access control."""

from io import BytesIO

import pytest
import requests

import translator as app_module


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, 'DB_PATH', str(tmp_path / 'translations.db'))
    monkeypatch.delenv('HOST', raising=False)
    app_module.init_db()
    app_module.app.config.update(TESTING=True)
    return app_module.app.test_client()


def test_the_server_listens_on_this_computer_unless_told_otherwise(monkeypatch):
    monkeypatch.delenv('HOST', raising=False)
    assert app_module.bind_host() == '127.0.0.1'

    monkeypatch.setenv('HOST', '0.0.0.0')
    assert app_module.bind_host() == '0.0.0.0'


@pytest.mark.parametrize('base_url', [
    'http://localhost:5001', 'http://127.0.0.1:5001', 'http://[::1]:5001',
])
def test_the_interface_reaches_its_own_server(client, base_url):
    assert client.get('/translations', base_url=base_url).status_code == 200
    # What the page's own fetch() sends on a POST or a DELETE.
    assert client.get(
        '/translations', base_url=base_url, headers={'Origin': base_url},
    ).status_code == 200


def test_another_sites_page_cannot_use_the_api(client):
    """A page on any site can send a request to localhost from the user's own
    browser. Deleting a job needs no response to be read, so withholding the
    CORS headers alone would not have stopped it."""
    refused = client.delete(
        '/translations/1', base_url='http://localhost:5001',
        headers={'Origin': 'https://example.com'},
    )

    assert refused.status_code == 403
    assert refused.get_json() == {'error': 'Cross-origin requests are not accepted'}
    assert 'Access-Control-Allow-Origin' not in refused.headers


def test_a_domain_pointed_at_this_computer_is_refused(client):
    """DNS rebinding: the attacker's own domain resolves to 127.0.0.1, so its
    Origin and Host agree with each other and only the name gives it away."""
    refused = client.get(
        '/translations', base_url='http://attacker.example:5001',
        headers={'Origin': 'http://attacker.example:5001'},
    )

    assert refused.status_code == 403
    assert refused.get_json() == {'error': 'This app only answers on this computer'}


def test_opening_the_app_to_the_network_is_an_explicit_choice(client, monkeypatch):
    monkeypatch.setenv('HOST', '0.0.0.0')
    by_address = 'http://192.168.1.20:5001'

    assert client.get('/translations', base_url=by_address).status_code == 200
    assert client.get(
        '/translations', base_url=by_address, headers={'Origin': by_address},
    ).status_code == 200
    # Still not for other sites' pages.
    assert client.get(
        '/translations', base_url=by_address, headers={'Origin': 'https://example.com'},
    ).status_code == 403


def test_no_cross_origin_headers_are_sent(client):
    response = client.get('/translations', headers={'Origin': 'http://localhost'})

    assert 'Access-Control-Allow-Origin' not in response.headers


def test_ollama_is_only_required_for_local_model_operations(client, monkeypatch):
    probes = []

    def offline(url, *, timeout):
        probes.append(url)
        raise requests.ConnectionError('Connection refused')

    def unexpected_metrics():
        pytest.fail('Ollama metrics were requested while Ollama is offline')

    monkeypatch.setattr(app_module.requests, 'get', offline)
    monkeypatch.setattr(app_module.monitor, 'get_ollama_gpu_metrics', unexpected_metrics)
    for path in ('/', '/settings.html', '/glossary-manager.html', '/translations', '/metrics?ollama=0'):
        assert client.get(path).status_code == 200
    assert probes == []

    response = client.get('/models')
    assert response.status_code == 200
    listing = response.get_json()
    assert listing['models'] == [] and listing['ollama_available'] is False
    assert 'Start Ollama' in listing['message']
    assert probes == ['http://localhost:11434/api/tags']

    for path in ('/prepare', '/translate'):
        response = client.post(path, data={'file': (BytesIO(b'Example.'), 'book.txt')})
        assert response.status_code == 503
        assert response.get_json()['error'] == listing['message']
    assert len(probes) == 3

    class AvailableOllama:
        def raise_for_status(self):
            pass

        def json(self):
            return {'models': [{'name': 'local:4b', 'details': {'parameter_size': '4B'}}]}

    monkeypatch.setattr(app_module.requests, 'get', lambda *args, **kwargs: AvailableOllama())
    listing = client.get('/models').get_json()
    assert listing['ollama_available'] is True
    assert [(model['name'], model['parameter_size']) for model in listing['models']] == [('local:4b', '4B')]
