"""One simulated HTTP submission per packet, including uncertain or damaged responses."""
import json
import logging

import pytest
import requests

import character_prepare_api as api
import character_store as store
from test_character_database import PAIR, character_project, create, enroll, manager, publish  # noqa: F401
from test_character_preparation import await_job
from test_translation_api import FakeClient, FakeResponse


@pytest.mark.parametrize('prompt,expected',[('Read the passage','entities'),('Review disputed identity','target')])
def test_local_role_and_schema(prompt,expected,monkeypatch):
    calls=[]
    def send(session,method,url,**options):
        assert not session.trust_env and options['allow_redirects'] is False
        body=options['json']
        assert body['model']=='fixture-instruct'
        calls.append(url.rsplit('/',1)[1])
        response=requests.Response()
        response.status_code=200
        if calls[-1]=='show':
            response._content=b'{}'
        else:
            assert expected in body['format']['required'] and body['prompt']==prompt
            response._content=b'{"done":true,"response":"{}","prompt_eval_count":17,"eval_count":3}'
        return response
    monkeypatch.setattr(requests.Session,'request',send)
    profile, generate=api.provider({'provider':'ollama','model':'fixture-instruct'},None)
    assert profile['model']=='fixture-instruct' and generate(prompt).usage=={'input_tokens':17,'output_tokens':3}
    assert calls==['show','generate']


def test_character_format_rejection_leaves_terminology_format_independent(monkeypatch):
    from translation_api import build_translation_api_config, call_model_api, TranslationAPIError
    from glossary_api import response_schema
    unsupported=FakeResponse(400,{'error':{'code':'unsupported_parameter','param':'response_format',
                                           'message':'json_schema is not supported'}})
    fake=FakeClient([unsupported,reply('{"entries":[]}'),reply('{"entities":[]}')])
    monkeypatch.setattr(requests,'post',fake.post)
    cfg=settings()|{'baseUrl':'https://format-isolation.invalid/v1'}
    _,generate=api.provider(cfg,lambda *args:'fixture')
    with pytest.raises(TranslationAPIError,match='structured response format'):
        generate('Read the passage')
    assert len(fake.calls)==1
    transport=build_translation_api_config(base_url=cfg['baseUrl'],model=cfg['model'],api_key='fixture')
    call_model_api(transport,'Return ONLY a JSON array',schema=response_schema('extracting'))
    generate('Read the passage')
    assert [opts['json']['response_format']['type'] for _,opts in fake.calls]==['json_schema','json_schema','json_object']


def test_selection_requires_confirmed_reference_in_the_current_book(project):
    import hashlib
    client,_=project
    owner=enroll(client,'Ren spoke.')
    manager(client,'create','North')
    publish(client,owner,create(client,owner,'Ren'),'North')
    def selection(text):
        q=PAIR|dict(shared='North',fingerprint=hashlib.sha256(text.encode()).hexdigest())
        return client.get('/api/characters/selection',query_string=q).json
    assert selection('Others left.')['needsBook']
    enroll(client,'Others left.')
    assert not selection('Others left.')['available']
    assert selection('Ren spoke.')['available']


def settings(fmt='chat_completions'):
    return dict(provider='custom_api', collection='', model='fixture-model', effort='high',
                baseUrl='https://fixture.invalid/v1', format=fmt, key='synthetic-key', confirmExternal=True)


def reply(content, status=200):
    return FakeResponse(status, {'choices':[{'message':{'content':content},'finish_reason':'stop'}],
                                 'usage':{'prompt_tokens':14,'completion_tokens':9}},
                        {'x-request-id':'request-17'})


@pytest.mark.parametrize('fmt',['chat_completions','responses'])
@pytest.mark.parametrize('operation, top', [('Read the passage','entities'),('Review disputed identity','target'),
                                          ('Extract character designations','entries')])
def test_preparation_formats_and_bound_credentials(fmt, operation, top, monkeypatch):
    cfg=settings(fmt)
    cfg.pop('key')
    def key_lookup(submitted, role, base, protocol):
        assert submitted is None and (role,base,protocol)==('glossary',cfg['baseUrl'],fmt)
        return 'isolated-test-key'
    answer='{"target":"","reason":"insufficient","quotes":[]}' if top=='target' else json.dumps({top:[]})
    response=reply(answer) if fmt=='chat_completions' else FakeResponse(data={'output':[{'type':'message','content':[{'type':'output_text','text':answer}]}],'status':'completed'})
    fake=FakeClient([response])
    monkeypatch.setattr(requests,'post',fake.post)
    profile, generate=api.provider(cfg,key_lookup)
    assert generate(operation)==answer
    (url, opts),=fake.calls
    assert url==cfg['baseUrl']+('/chat/completions' if fmt=='chat_completions' else '/responses')
    assert opts['headers']['Authorization']=='Bearer isolated-test-key' and 'key' not in profile
    body=opts['json']
    if fmt=='chat_completions':
        spec=body['response_format']['json_schema']
        assert body['messages'][0]['content']==operation and body['reasoning_effort']=='high'
    else:
        spec=body['text']['format']
        assert body['input']==operation and body['reasoning']=={'effort':'high'}
    assert body['model']==cfg['model'] and spec['strict'] and top in spec['schema']['required']


@pytest.mark.parametrize('first,reason', [
    (FakeResponse(401),'auth'), (FakeResponse(503),'temporary'), (requests.ReadTimeout(),'timeout'),
    (requests.ConnectionError(),'network'), (reply('broken'),'json_syntax'),
    (reply('{"entities":{}}'),'invalid_response'), (reply('{"entries":[]}'),'invalid_response')
])
def test_failure_recovery_and_safe_diagnostics(project, monkeypatch, caplog, first, reason):
    client,path=project
    source='Ren spoke of a hidden orchard. '*80
    book=enroll(client,source)
    route=f'/api/characters/books/{book}/preparation'
    fake=FakeClient([first,reply('{"entities":[]}'),reply('{"entities":[]}')])
    monkeypatch.setattr(requests,'post',fake.post)
    caplog.set_level(logging.INFO,logger='translation_logger')
    job=client.post(route+'/start',json=settings()).json['job']
    status=await_job(client,route,'interrupted')
    assert status['reason']==reason and status['packets'][0]['state']==('pending' if reason=='auth' else 'sent')
    assert len(fake.calls)==1
    if reason!='auth':
        assert client.post(route+'/start',json=settings()).json['error_code']=='retry_decision'
    assert status['uncertain']==(reason in ('timeout','temporary','network'))
    retry=settings()|{'retry':[job,0], 'smallerRetry':reason=='timeout'}
    assert client.post(route+'/start',json=retry).status_code==200
    done=await_job(client,route,'completed')
    assert len(done['packets'])==(2 if reason=='timeout' else 1)
    assert [r['state'] for r in done['packets']]==['accepted']*len(done['packets'])
    assert client.post(route+'/start',json=settings()).json['job']==job
    assert len(fake.calls)==1+len(done['packets'])
    with store.connection(path) as db:
        row=db.execute('SELECT input_tokens,output_tokens FROM character_activity WHERE job=?',(job,)).fetchone()
        counted=len(done['packets'])+int(reason in ('invalid_response','json_syntax'))
        assert tuple(row)==(14*counted,9*counted)
    messages=' '.join(r.getMessage() for r in caplog.records if r.name=='translation_logger')
    for label in [job,book,'dispatch','stage=waiting','reason='+reason,'resume','checkpoint=saved','consolidation','completed','request-17','elapsed_ms','sent_reasoning']:
        assert label in messages
    assert all(v not in messages for v in ['synthetic-key','Authorization','fixture.invalid','hidden orchard'])
