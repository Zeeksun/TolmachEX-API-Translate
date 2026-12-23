import hashlib
import io
import json
import os
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from werkzeug.serving import WSGIRequestHandler, make_server

import translator
import workspace_jobs
from workspace_jobs import ProgressFeed, WorkspaceJobs


BOOK = b'Darcy arrived in Meryton. Darcy left Meryton.'
FINGERPRINT = hashlib.sha256(BOOK).hexdigest()
PAIR = ('en', 'ru')


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    database = tmp_path / 'translations.db'
    monkeypatch.setattr(translator, 'DB_PATH', str(database))
    monkeypatch.setattr(translator, 'UPLOAD_FOLDER', str(tmp_path))
    monkeypatch.setattr(translator, 'cache', translator.TranslationCache(str(tmp_path / 'cache.db')))
    translator.init_db()
    return translator.app.test_client(), database


class Reply:
    headers = {}
    status_code = 200

    def __init__(self, entries):
        self.content = json.dumps({'entries': entries}, ensure_ascii=False)

    def json(self):
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': self.content}}]}

    def close(self):
        pass


class ControlledProvider:
    def __init__(self):
        self.released = threading.Event()
        self.calls = []

    def post(self, url, **kwargs):
        assert url == 'https://example.invalid/v1/chat/completions'
        self.calls.append(kwargs['json'])
        if len(self.calls) == 1:
            assert self.released.wait(15)
            return Reply([
                {'surface': source, 'kind': kind, 'variants': [], 'evidence': []}
                for source, kind in [('Darcy', 'person'), ('Meryton', 'place')]
            ])
        assert len(self.calls) == 2, 'The same book was submitted twice'
        return Reply([
            {'source': source, 'target': target, 'kind': kind, 'mode': 'exact'}
            for source, target, kind in [
                ('Darcy', 'Дарси', 'person'), ('Darcy', 'Дарцi', 'person'), ('Meryton', 'Меритон', 'place'),
            ]
        ])


def _form(**extra):
    return {
        'file': (io.BytesIO(BOOK), 'novel.txt'), 'sourceLanguage': PAIR[0], 'targetLanguage': PAIR[1],
        'genre': 'fiction', 'glossaryBackend': 'custom_api', 'glossaryApiKey': 'only-for-test',
        'glossaryApiBaseUrl': 'https://example.invalid/v1', 'glossaryApiModel': 'mock',
        'glossaryApiFormat': 'chat_completions', 'prepareAction': 'auto', 'prepareDelivery': 'status', **extra,
    }


def _status_url():
    return f'/workspace-jobs/{FINGERPRINT}?sourceLanguage=en&targetLanguage=ru'


def _await_result(client, kind='prepare'):
    # Preparation commits several SQLite checkpoints. Avoid opening the
    # status database 50 times a second while a Windows runner is writing it.
    deadline = time.monotonic() + 30
    delay = 0.02
    while True:
        job = client.get(_status_url()).get_json()[kind]
        if job and job['state'] != 'running':
            return job
        if time.monotonic() >= deadline:
            stage = job.get('stage') if job else 'missing'
            raise AssertionError(f'{kind} did not finish in 30 seconds (last stage: {stage})')
        time.sleep(delay)
        delay = min(delay * 2, 0.25)


def test_stop_is_job_scoped_and_resume_reuses_the_paid_response(workspace, monkeypatch):
    client, database = workspace
    provider = ControlledProvider()
    entered, rendering, finish = threading.Event(), threading.Event(), threading.Event()

    def post(url, **kwargs):
        if provider.calls:
            rendering.set()
            assert finish.wait(5)
        entered.set()
        return provider.post(url, **kwargs)

    monkeypatch.setattr(requests, 'post', post)
    first = client.post('/prepare', data=_form()).get_json()['job']['job_id']
    stop = '/prepare/cancel/' + first
    try:
        assert entered.wait(3)
        assert client.post('/prepare/cancel/prepare-unknown').status_code == 404
        assert not client.get(_status_url()).get_json()['prepare']['stopping']
        for _ in range(2):
            assert client.post(stop).get_json() == {'stopping': True}
        assert not translator.pause_run(first)
        pending = translator.app.test_client().get(_status_url()).get_json()['prepare']
        assert pending['state'] == 'running' and pending['stopping'] and not pending['paused']
        provider.released.set()
        saved = _await_result(client)
        assert saved['error_code'] == 'cancelled' and saved['checkpoint']['excerpts'] == 1
        assert len(provider.calls) == 1
        resume = _form(prepareAction='resume', prepareSignature=saved['checkpoint']['signature'])
        second = client.post('/prepare', data=resume).get_json()['job']['job_id']
        assert second != first and rendering.wait(3)
        assert client.post(stop).status_code == 404
        assert not client.get(_status_url()).get_json()['prepare']['stopping']
    finally:
        provider.released.set()
        finish.set()
    assert _await_result(client)['state'] == 'completed'
    assert len(provider.calls) == 2
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT stage FROM glossary_preparation_batch ORDER BY stage').fetchall() == [
            ('extracting',), ('rendering',),
        ]


@pytest.mark.parametrize('outcome, reason', [
    (requests.ConnectionError('lost POST'), 'uncertain'),
    (requests.ReadTimeout('no response'), 'uncertain'),
    (409, 'provider_conflict'),
])
def test_paid_glossary_does_not_repeat_an_ambiguous_request(workspace, monkeypatch, outcome, reason):
    client, _ = workspace
    attempts = []

    def post(url, **kwargs):
        attempts.append(kwargs['timeout'])
        if isinstance(outcome, Exception):
            raise outcome
        response = requests.Response()
        response.status_code, response._content = outcome, b'{}'
        return response

    monkeypatch.setattr(requests, 'post', post)
    assert client.post('/prepare', data=_form()).status_code == 202
    job = _await_result(client)
    assert job['state'] == 'interrupted' and job['error_code'] == reason
    assert job['checkpoint']['compatible'] and job['checkpoint']['excerpts'] == 0
    assert client.post('/prepare', data=_form()).get_json()['compatible']
    assert attempts == [(15, 300)]


@pytest.mark.parametrize('http', [429, 409])
def test_stop_wakes_retry_wait_and_takes_priority_over_late_error(workspace, monkeypatch, http):
    client, _ = workspace
    entered, release = threading.Event(), threading.Event()
    attempts = []

    def post(url, **kwargs):
        attempts.append(url)
        entered.set()
        if http == 409:
            assert release.wait(5)
        response = requests.Response()
        response.status_code, response._content = http, b'{}'
        response.headers['Retry-After'] = '30'
        return response

    monkeypatch.setattr(requests, 'post', post)
    job = client.post('/prepare', data=_form()).get_json()['job']
    assert entered.wait(3)
    assert client.post('/prepare/cancel/' + job['job_id']).status_code == 200
    release.set()
    assert _await_result(client)['error_code'] == 'cancelled'
    assert len(attempts) == 1


def test_detached_preparation_keeps_the_result_and_existing_draft(workspace, monkeypatch):
    client, database = workspace
    provider = ControlledProvider()
    monkeypatch.setattr(requests, 'post', provider.post)
    start = client.post('/prepare', data=_form())
    assert start.status_code == 202
    job = start.get_json()['job']
    assert client.get(_status_url()).get_json()['prepare']['job_id'] == job['job_id']
    duplicate = client.post('/prepare', data=_form())
    assert duplicate.status_code == 409 and duplicate.get_json()['job']['job_id'] == job['job_id']
    draft = '/workspace-glossary/' + FINGERPRINT
    saved = {'sourceLanguage': PAIR[0], 'targetLanguage': PAIR[1], 'glossary': 'Darcy => Авторский вариант'}
    assert client.put(draft, json=saved).status_code == 200
    provider.released.set()
    result = _await_result(translator.app.test_client())
    assert result['state'] == 'completed' and not result['draft_applied']
    assert 'Meryton => Меритон' in result['glossary']
    assert len(result['rendering_conflicts']) == 1
    monkeypatch.setattr(workspace_jobs, '_OWNER', 'restarted-process')
    assert translator.app.test_client().get(_status_url()).get_json()['prepare'] == result
    assert len(provider.calls) == 2
    with sqlite3.connect(database) as conn:
        assert conn.execute('SELECT glossary FROM workspace_glossaries').fetchone() == (saved['glossary'],)
        assert conn.execute('SELECT count(*) FROM workspace_jobs').fetchone() == (1,)


@pytest.mark.parametrize(('initial', 'edit', 'applied'), [
    ('', None, True), ('  \n', None, True), ('', '', False),
    ('', 'Darcy => Hand edit', False), ('Darcy => Original', None, False),
])
def test_preparation_fills_only_an_unchanged_empty_draft(workspace, monkeypatch, initial, edit, applied):
    client, database = workspace
    url = '/workspace-glossary/' + FINGERPRINT
    def save(text):
        assert client.put(url, json={'sourceLanguage':'en', 'targetLanguage':'ru', 'glossary':text}).status_code == 200
    save(initial)
    provider = ControlledProvider()
    monkeypatch.setattr(requests, 'post', provider.post)
    assert client.post('/prepare', data=_form()).status_code == 202
    if edit is not None:
        save(edit)
    provider.released.set()
    result = _await_result(client)
    assert result['draft_applied'] is applied
    want = result['glossary'] if applied else (initial if edit is None else edit)
    assert 'Meryton => Меритон' in result['glossary']
    assert client.get(url + '?sourceLanguage=en&targetLanguage=ru').json['glossary'] == want
    assert len(provider.calls) == 2


def test_restart_sees_an_abandoned_job_and_a_completed_result_independently(workspace, monkeypatch):
    client, database = workspace
    jobs = WorkspaceJobs(database)
    context = (FINGERPRINT, *PAIR)
    jobs.start('prepare', context, 'prepare-old', {'stage': 'extracting', 'progress': 18})
    monkeypatch.setattr(workspace_jobs, '_OWNER', 'restart')
    interrupted = client.get(_status_url()).get_json()['prepare']
    assert interrupted['state'] == 'interrupted' and interrupted['error_code'] == 'process_interrupted'
    jobs.start('prepare', context, 'prepare-current', {'stage': 'rendering', 'progress': 70})
    new = jobs.complete_preparation('prepare-current', context, {
        'stage': 'completed', 'glossary': 'Darcy => Дарси | exact', 'rendering_conflicts': [],
    })
    assert new['draft_applied']
    with sqlite3.connect(database) as conn:
        assert conn.execute('SELECT count(*) FROM workspace_glossaries').fetchone() == (1,)


def test_progress_observers_receive_their_own_copy_and_can_reconnect():
    feed = ProgressFeed()
    feed.put({'progress': 10})
    first = feed.events()
    second = feed.events()
    assert next(first) == next(second) == {'progress': 10}
    first.close()
    feed.put({'progress': 100})
    feed.close()
    assert list(second) == [{'progress': 100}]
    assert list(feed.events()) == [{'progress': 10}, {'progress': 100}]


def test_verification_result_survives_without_applying_to_the_draft(workspace, monkeypatch):
    client, database = workspace
    gate = threading.Event()
    calls = []

    def verify(*args, **kwargs):
        calls.append(True)
        assert gate.wait(5)
        return SimpleNamespace(glossary='Darcy => Дарси | exact', provider='openai',
                               provider_label='OpenAI', model='fake', changes=[], searched=True)

    monkeypatch.setattr(translator, 'verify_glossary', verify)
    submitted = {'background': True, 'documentFingerprint': FINGERPRINT, 'provider': 'openai',
                 'sourceLanguage': PAIR[0], 'targetLanguage': PAIR[1], 'glossary': 'Darcy => Дэрси'}
    try:
        original = client.post('/verify-glossary-frontier', json=submitted).get_json()['job']
        duplicate = client.post('/verify-glossary-frontier', json=submitted).get_json()['job']
        assert duplicate['job_id'] == original['job_id']
    finally:
        gate.set()
    completed = _await_result(translator.app.test_client(), 'verification')
    assert completed['result']['glossary'] == 'Darcy => Дарси | exact'
    assert len(calls) == 1
    with sqlite3.connect(database) as conn:
        assert conn.execute('SELECT count(*) FROM workspace_glossaries').fetchone() == (0,)
    url = _status_url().partition('?')
    dismissed = client.post(f'{url[0]}/verification/{completed["job_id"]}/dismiss?{url[2]}')
    assert dismissed.status_code == 204
    assert client.get(_status_url()).get_json()['verification']['state'] == 'dismissed'


def test_review_desk_retains_revision_checked_proposals_after_client_leaves(workspace, monkeypatch):
    client, _ = workspace
    monkeypatch.setattr(translator, '_frontier_review_payload', lambda *args: (None, [{}], None))
    decision = {'chunk_index': 0, 'revision': 7, 'text': 'A proposed revision'}
    monkeypatch.setattr(translator, 'decide_review_cases', lambda *a, **k: SimpleNamespace(
        decisions=[decision], provider='openai', provider_label='OpenAI', model='fake',
    ))
    response = client.post('/translations/1/review-chunks/frontier-decisions', json={
        'provider': 'openai', 'background': True,
    })
    assert response.status_code == 202
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        job = translator.app.test_client().get('/translations/1/review-chunks/frontier-job').get_json()['job']
        if job['state'] == 'completed':
            break
        time.sleep(0.02)
    assert job['result']['decisions'] == [decision]
    assert job['job_id'] == response.get_json()['job']['job_id']


def test_logs_navigation_shows_running_and_finished_preparation_in_edge(workspace, monkeypatch, tmp_path):
    if os.name != 'nt':
        pytest.skip('Portable interface is rendered with Edge on Windows')
    edge = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft/Edge/Application/msedge.exe'
    if not edge.is_file():
        pytest.skip('Microsoft Edge is unavailable')

    client, _ = workspace
    assert client.put('/workspace-glossary/' + FINGERPRINT, json={
        'sourceLanguage': 'en', 'targetLanguage': 'ru', 'glossary': '',
    }).status_code == 200
    provider = ControlledProvider()
    monkeypatch.setattr(requests, 'post', provider.post)
    done = threading.Event()
    outcome = []
    harness = r'''<!doctype html><meta charset="utf-8"><body><script>
sessionStorage.setItem('glossaryApiKey', 'only-for-test');
localStorage.setItem('tolmachex.workflowSettings', JSON.stringify({
  glossaryBackend:'custom_api', glossaryApiBaseUrl:'https://example.invalid/v1',
  glossaryApiModel:'mock', glossaryApiFormat:'chat_completions', interfaceLanguage:'en',
  workspaceSourceLanguage:'en', workspaceTargetLanguage:'ru', workspaceGenre:'fiction'
}));
const frame = document.createElement('iframe');
document.body.append(frame);
const nav = path => new Promise(resolve => {
  frame.addEventListener('load', resolve, {once:true});
  frame.src = path;
});
const id = key => frame.contentDocument.getElementById(key);
async function until(check, label) {
  for (let i=0; i<160; i++) {
    if (await check()) return;
    await new Promise(resolve => setTimeout(resolve, 70));
  }
  throw Error(label);
}
async function main() {
  try {
    await nav('/');
    await until(() => id('fileInput'), 'Home did not load');
    const files = new DataTransfer();
    files.items.add(new File(['Darcy arrived in Meryton. Darcy left Meryton.'], 'novel.txt'));
    id('fileInput').files = files.files;
    id('fileInput').dispatchEvent(new Event('change', {bubbles:true}));
    await until(() => !id('prepareBtn').disabled, 'Prepare did not become available');
    id('glossary').value = 'Darcy => My temporary wording';
    id('glossary').dispatchEvent(new Event('input',{bubbles:true}));
    await until(async () => (await (await fetch('__DRAFT__')).json()).glossary.includes('temporary wording'),
                'Manual glossary did not save');
    id('glossary').value = '';
    id('glossary').dispatchEvent(new Event('input',{bubbles:true}));
    id('prepareBtn').click();
    await until(() => id('progressSection').style.display === 'block' && !id('stopPrepare').hidden, 'Job did not start');
    for (const page of ['/logs.html','/settings.html','/logs.html']) {
      await nav(page);
      await nav('/');
      await until(() => id('prepareBtn').disabled && !id('stopPrepare').hidden &&
                     id('progressSection').style.display === 'block', 'Running state was lost after ' + page);
    }
    await nav('/logs.html');
    await fetch('/test/release', {method:'POST'});
    await until(async () => (await (await fetch('__STATUS__')).json()).prepare?.state === 'completed',
                'Job did not finish in Logs');
    await nav('/');
    await until(() => id('glossary').value.includes('Meryton => Меритон') &&
                     !id('glossaryRenderingReview').hidden, 'Finished draft or conflicts were not restored');
    id('glossary').value = 'Meryton => Мой вариант | exact';
    id('glossary').dispatchEvent(new Event('input',{bubbles:true}));
    await until(async () => (await (await fetch('__DRAFT__')).json()).glossary.includes('Мой вариант'),
                'User edit did not save');
    await nav('/logs.html');
    await nav('/');
    await until(() => id('glossary').value.includes('Мой вариант') &&
                     !id('glossaryRenderingReview').hidden, 'Result overwrote the edited draft');
    await fetch('/test/result',{method:'POST',body:'passed'});
  } catch (error) {
    await fetch('/test/result',{method:'POST',body:error.stack || String(error)});
  }
}
main();
</script>'''
    harness = harness.replace('__STATUS__', _status_url()).replace(
        '__DRAFT__', _status_url().replace('/workspace-jobs/', '/workspace-glossary/'),
    )

    def app(environ, start_response):
        route = environ['PATH_INFO']
        if route == '/test':
            start_response('200 OK', [('Content-Type', 'text/html; charset=utf-8')])
            return [harness.encode('utf-8')]
        if route == '/test/release':
            provider.released.set()
            start_response('204 No Content', [])
            return []
        if route == '/test/result':
            outcome.append(environ['wsgi.input'].read(int(environ['CONTENT_LENGTH'])).decode())
            done.set()
            start_response('204 No Content', [])
            return []
        return translator.app(environ, start_response)

    class Quiet(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    server = make_server('127.0.0.1', 0, app, threaded=True, request_handler=Quiet)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    browser = subprocess.Popen([
        str(edge), '--headless=new', '--disable-gpu', '--no-first-run', '--no-proxy-server',
        '--disable-background-networking', '--disable-extensions', '--no-default-browser-check',
        f'--user-data-dir={tmp_path / "edge"}', f'http://127.0.0.1:{server.server_port}/test',
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert done.wait(40), f'Edge did not report the result, status {browser.poll()}'
        assert outcome == ['passed'], outcome
        assert len(provider.calls) == 2
    finally:
        provider.released.set()
        browser.terminate()
        browser.wait(timeout=10)
        server.shutdown()
        thread.join()
        server.server_close()


def test_translation_stream_navigation_pause_resume_and_drop_are_not_translation_errors(
        workspace, monkeypatch, tmp_path):
    if os.name != 'nt':
        pytest.skip('Portable interface is rendered with Edge on Windows')
    edge = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft/Edge/Application/msedge.exe'
    if not edge.is_file():
        pytest.skip('Microsoft Edge is unavailable')

    import json as json_module

    _, database = workspace
    generator_calls = []
    release = threading.Event()
    next_book_selected = threading.Event()

    def fake_stage1(self, text, source_lang, target_lang, translation_id, **kwargs):
        generator_calls.append(translation_id)
        translator.claim_run(translation_id)
        try:
            if 'fail' in text.lower():
                yield {
                    'translation_id': translation_id,
                    'error': 'Synthetic external API failure',
                }
                return
            with sqlite3.connect(database) as conn:
                conn.execute(
                    '''UPDATE translations SET original_chunks=?, draft_chunks=?,
                       machine_translation=?, current_chunk=1, total_chunks=1, progress=50,
                       translation_api_input_tokens=17, translation_api_output_tokens=5,
                       translation_api_cached_input_tokens=0 WHERE id=?''',
                    (json_module.dumps([text]), json_module.dumps(['Дарси пришёл.']),
                     'Дарси пришёл.', translation_id),
                )
            yield {
                'translation_id': translation_id, 'progress': 50, 'stage': 'translation',
                'current_chunk': 1, 'total_chunks': 1,
                'machine_translation_chunk': 'Дарси пришёл.',
                'api_usage': {'input_tokens': 17, 'output_tokens': 5, 'cached_input_tokens': 0},
            }
            translator.run_pause_checkpoint(str(translation_id))
            assert release.wait(40), 'Synthetic translation was not released'
            with sqlite3.connect(database) as conn:
                conn.execute(
                    "UPDATE translations SET status='stage1_completed', progress=100 WHERE id=?",
                    (translation_id,),
                )
            # The database may be committed before Edge sees the final SSE.
            # Force the next file selection into that gap without a timing guess.
            if len(generator_calls) == 1:
                assert next_book_selected.wait(15), 'Second book was not selected'
            yield {
                'translation_id': translation_id, 'progress': 100, 'stage': 'translation',
                'current_chunk': 1, 'total_chunks': 1, 'status': 'stage1_completed',
                'api_usage': {'input_tokens': 17, 'output_tokens': 5, 'cached_input_tokens': 0},
            }
        finally:
            translator.release_run(translation_id)

    monkeypatch.setattr(translator.BookTranslator, 'translate_stage1', fake_stage1)
    done = threading.Event()
    outcome = []
    alerts = []
    harness = r'''<!doctype html><meta charset="utf-8"><body><script>
const frame=document.createElement('iframe'); document.body.append(frame);
const id=key=>frame.contentDocument.getElementById(key);
const nav=path=>new Promise(resolve=>{frame.addEventListener('load',resolve,{once:true});frame.src=path;});
async function until(check,label){for(let i=0;i<240;i++){if(await check())return;await new Promise(r=>setTimeout(r,50));}throw Error(label);}
async function main(){try{
  localStorage.setItem('tolmachex.workflowSettings',JSON.stringify({
    translationBackend:'openai_compatible',translationApiBaseUrl:'https://example.invalid/v1',
    translationApiModel:'mock',translationApiFormat:'chat_completions',interfaceLanguage:'en',
    workspaceSourceLanguage:'en',workspaceTargetLanguage:'ru',workspaceGenre:'fiction'
  }));
  sessionStorage.setItem('translationApiKey','synthetic-only');
  await nav('/');
  const file=new DataTransfer();file.items.add(new File(['Darcy arrived.'],'novel.txt'));
  id('fileInput').files=file.files;id('fileInput').dispatchEvent(new Event('change',{bubbles:true}));
  await until(()=>!id('translateBtn').disabled&&id('sourceLanguage').value==='en','Home did not finish setup');
  localStorage.setItem('test.loseStartResponse','1');
  id('translateBtn').click();
  await until(()=>!id('pauseJobBtn').hidden&&id('progressInfo').textContent.includes('50%'),'Translation did not start');
  id('pauseJobBtn').click();
  await until(()=>id('pauseJobBtn').title.toLowerCase().includes('resume'),'Pause did not reach the server');
  await nav('/logs.html');
  localStorage.setItem('test.endNextTranslationStream','1');
  await nav('/');
  await new Promise(r=>setTimeout(r,1800));
  if(id('pauseJobBtn').hidden||!id('pauseJobBtn').title.toLowerCase().includes('resume')){
    const state=await(await fetch('/test/state')).json();
    throw Error('Paused job was not restored on Home: '+JSON.stringify({state,
      button:{hidden:id('pauseJobBtn').hidden,title:id('pauseJobBtn').title},
      status:id('progressInfo').textContent,alerts:localStorage.getItem('test.alertCount'),
      drops:localStorage.getItem('test.dropCount')}));
  }
  await new Promise(r=>setTimeout(r,700));
  id('pauseJobBtn').click();
  await until(()=>id('pauseJobBtn').title.toLowerCase().includes('pause'),'Resume did not reach the server');
  await fetch('/test/release',{method:'POST'});
  await until(async()=>{const s=await(await fetch('/test/state')).json();return s.status==='stage1_completed';},
              'Synthetic translation did not finish');
  const state=await(await fetch('/test/state')).json();
  if(state.current_chunk!==1||state.input_tokens!==17||state.output_tokens!==5)
    throw Error('Saved progress or token counters changed during observer recovery');
  if(state.generator_calls!==1)throw Error('The translation worker was restarted');
  if(Number(localStorage.getItem('test.endCount')||0)!==1)throw Error('Synthetic clean stream close was not exercised');
  if(Number(localStorage.getItem('test.startLostCount')||0)!==1)throw Error('Lost start response was not exercised');
  if(Number(localStorage.getItem('test.alertCount')||0)!==0)throw Error('A navigation or reconnect raised a false translation alert');
  const failed=new DataTransfer();failed.items.add(new File(['Fail this synthetic provider call.'],'provider-failure.txt'));
  id('fileInput').files=failed.files;id('fileInput').dispatchEvent(new Event('change',{bubbles:true}));
  await fetch('/test/next-book',{method:'POST'});
  await until(()=>!id('translateBtn').disabled,'Start did not become available for the API-error case');
  await until(()=>id('originalText').textContent.includes('Fail this synthetic provider call.'),
              'The previous stream replaced the newly selected book');
  id('translateBtn').click();
  await until(()=>Number(localStorage.getItem('test.alertCount')||0)===1,'A real provider error was hidden');
  if(!(localStorage.getItem('test.lastAlert')||'').includes('Synthetic external API failure'))
    throw Error('Unexpected provider alert: '+localStorage.getItem('test.lastAlert'));
  await fetch('/test/hold',{method:'POST'});
  const held=new DataTransfer();held.items.add(new File(['Darcy waits.'],'held-book.txt'));
  id('fileInput').files=held.files;id('fileInput').dispatchEvent(new Event('change',{bubbles:true}));
  await until(()=>!id('translateBtn').disabled,'Start did not become available for the disconnect case');
  id('translateBtn').click();
  await until(()=>!id('pauseJobBtn').hidden&&id('progressInfo').textContent.includes('50%'),'Third synthetic translation did not start');
  id('pauseJobBtn').click();
  await until(()=>id('pauseJobBtn').title.toLowerCase().includes('resume'),'Third job did not pause');
  await nav('/logs.html');
  localStorage.setItem('test.dropNextTranslationStream','1');
  localStorage.setItem('test.failStatusAfterDrop','1');
  await nav('/');
  await until(()=>Number(localStorage.getItem('test.alertCount')||0)===2,'A sustained local-server loss was not reported');
  const stateAfterLoss=await(await fetch('/test/state')).json();
  if(!(localStorage.getItem('test.lastAlert')||'').includes('connection to the local server'))
    throw Error('Local server loss was mislabeled: '+JSON.stringify({alert:localStorage.getItem('test.lastAlert'),state:stateAfterLoss}));
  if(stateAfterLoss.status!=='in_progress'||!stateAfterLoss.paused||stateAfterLoss.generator_calls!==3)
    throw Error('The server-side job or pause state changed during local transport failure');
  await nav('/');
  await until(()=>!id('pauseJobBtn').hidden&&id('pauseJobBtn').title.toLowerCase().includes('resume'),
              'Paused work was not restored after the local connection returned');
  id('pauseJobBtn').click();
  await until(()=>id('pauseJobBtn').title.toLowerCase().includes('pause'),'Third job did not resume');
  await fetch('/test/release',{method:'POST'});
  await until(async()=>{const s=await(await fetch('/test/state')).json();return s.status==='stage1_completed';},
              'Job did not finish after recovery');
  const finalState=await(await fetch('/test/state')).json();
  if(finalState.generator_calls!==3)throw Error('A translation operation was repeated during recovery');
  await fetch('/test/result',{method:'POST',body:'passed'});
}catch(error){await fetch('/test/result',{method:'POST',body:error.stack||String(error)});}}
main();
</script>'''
    injection = r'''<script>
window.alert=message=>{
  const count=Number(localStorage.getItem('test.alertCount')||0)+1;
  localStorage.setItem('test.alertCount',String(count));
      localStorage.setItem('test.lastAlert',String(message));
  fetch('/test/alert',{method:'POST',body:String(message)});
};
const nativeFetch=window.fetch.bind(window);
window.fetch=(input,init)=>{
  const url=typeof input==='string'?input:input.url;
    const method=(init&&init.method)||(input instanceof Request?input.method:'GET');
    if(url.endsWith('/translate')&&method==='POST'&&localStorage.getItem('test.loseStartResponse')==='1'){
      localStorage.removeItem('test.loseStartResponse');
      localStorage.setItem('test.startLostCount',String(Number(localStorage.getItem('test.startLostCount')||0)+1));
      return nativeFetch(input,init).then(response=>{
        if(response.body)response.body.cancel();
        return Promise.reject(new TypeError('network error'));
      });
    }
    if(url.includes('/translations/')&&url.endsWith('/stream')&&localStorage.getItem('test.endNextTranslationStream')==='1'){
      localStorage.removeItem('test.endNextTranslationStream');
      localStorage.setItem('test.endCount',String(Number(localStorage.getItem('test.endCount')||0)+1));
      const id=url.match(/\/translations\/(\d+)\/stream$/)?.[1]||'';
      return Promise.resolve(new Response('',{headers:{'X-Tolmach-Translation-ID':id}}));
    }
  if(url.includes('/translations/')&&url.endsWith('/stream')&&localStorage.getItem('test.dropNextTranslationStream')==='1'){
    localStorage.removeItem('test.dropNextTranslationStream');
    localStorage.setItem('test.dropCount',String(Number(localStorage.getItem('test.dropCount')||0)+1));
    if(localStorage.getItem('test.failStatusAfterDrop')==='1')
      localStorage.setItem('test.failTranslationStatus','1');
    return Promise.reject(new TypeError('Failed to fetch'));
  }
  if(/\/translations\/\d+$/.test(url)&&localStorage.getItem('test.failTranslationStatus')==='1'){
    const failures=Number(localStorage.getItem('test.failedStatusCount')||0)+1;
    localStorage.setItem('test.failedStatusCount',String(failures));
    if(failures===3)localStorage.removeItem('test.failTranslationStatus');
    return Promise.reject(new TypeError('network error'));
  }
  return nativeFetch(input,init);
};
</script>'''

    class Quiet(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    def app(environ, start_response):
        route = environ['PATH_INFO']
        if route == '/test':
            start_response('200 OK', [('Content-Type', 'text/html; charset=utf-8')])
            return [harness.encode('utf-8')]
        if route == '/test/alert':
            alerts.append(environ['wsgi.input'].read(int(environ['CONTENT_LENGTH'])).decode('utf-8'))
            start_response('204 No Content', [])
            return []
        if route == '/test/next-book':
            next_book_selected.set()
            start_response('204 No Content', [])
            return []
        if route == '/test/release':
            release.set()
            start_response('204 No Content', [])
            return []
        if route == '/test/hold':
            release.clear()
            start_response('204 No Content', [])
            return []
        if route == '/test/state':
            with sqlite3.connect(database) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute('''SELECT id,status,current_chunk,translation_api_input_tokens,
                    translation_api_output_tokens FROM translations ORDER BY id DESC LIMIT 1''').fetchone()
            payload = dict(row) if row else {}
            payload.update(input_tokens=payload.pop('translation_api_input_tokens', None),
                           output_tokens=payload.pop('translation_api_output_tokens', None),
                           generator_calls=len(generator_calls),
                           paused=translator.is_run_paused(row['id']) if row else False)
            body = json_module.dumps(payload).encode('utf-8')
            start_response('200 OK', [('Content-Type', 'application/json'), ('Content-Length', str(len(body)))])
            return [body]
        if route == '/test/result':
            outcome.append(environ['wsgi.input'].read(int(environ['CONTENT_LENGTH'])).decode('utf-8'))
            done.set()
            start_response('204 No Content', [])
            return []
        if route == '/':
            captured = {}
            def capture(status, headers, exc_info=None):
                captured['status'], captured['headers'] = status, headers
            body = b''.join(translator.app.wsgi_app(environ, capture))
            headers = [(key, value) for key, value in captured['headers'] if key.lower() != 'content-length']
            start_response(captured['status'], headers)
            return [body.replace(b'<head>', b'<head>' + injection.encode('utf-8'), 1)]
        return translator.app.wsgi_app(environ, start_response)

    server = make_server('127.0.0.1', 0, app, threaded=True, request_handler=Quiet)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    browser = subprocess.Popen([
        str(edge), '--headless=new', '--disable-gpu', '--no-first-run', '--no-proxy-server',
        '--disable-background-networking', '--disable-extensions', '--no-default-browser-check',
        f'--user-data-dir={tmp_path / "edge-translation"}', f'http://127.0.0.1:{server.server_port}/test',
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert done.wait(55), f'Edge did not report the result, status {browser.poll()}'
        assert outcome == ['passed'], outcome[0]
        assert generator_calls and len(generator_calls) == 3
        assert len(alerts) == 2, alerts
        assert 'Synthetic external API failure' in alerts[0]
        assert 'connection to the local server' in alerts[1]
    finally:
        next_book_selected.set()
        release.set()
        browser.terminate()
        browser.wait(timeout=10)
        server.shutdown()
        thread.join()
        server.server_close()
