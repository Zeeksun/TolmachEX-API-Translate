"""Intercept the prepared HTTP request for all five verification operations. No network."""
import json
import pytest
import requests

import character_verify_api
import frontier_glossary
import translator
from test_character_catalog import card, finish_any, person, submit
from test_character_database import character_project  # noqa: F401
from test_frontier_review import CASES


def reply(data, status=200):
    response=requests.Response()
    response.status_code=status
    response._content=json.dumps(data).encode()
    return response


@pytest.mark.parametrize('provider,fmt,model,level', [
    ('custom','responses','gpt-6.2-sol',level) for level in ('auto','low','medium','high','xhigh','max')
]+ [
    ('custom','chat_completions','audit-model','minimal'),
    ('custom','chat_completions','audit-model','none'),
    ('openai','responses','gpt-6.2-sol','high'),
    ('anthropic','anthropic','claude-sonnet-4-6','medium'),
    ('google','google','gemini-3.5-flash-lite','low'),
])
def test_prepared_http_in_all_verification_modes(project,monkeypatch,provider,fmt,model,level):
    client,path=project
    book,_,initial,_,post=submit(project,monkeypatch,'Robin said she would stay.',
        [person('Robin')],[card('p1',decision='defer',reason='uncertain')])
    post('/verification/undo',dict(job=initial['reports'][0]['id']))
    cfg=dict(provider=provider,apiFormat=fmt if provider=='custom' else 'responses',model=model,
             baseUrl='https://fixture.invalid/v1',apiKey='fixture-only',reasoningEffort=level)
    requests_seen=[]

    def send(session,request,**kwargs):
        body=json.loads(request.body)
        requests_seen.append(body)
        if 'input' in body:
            prompt=body['input']
        elif 'messages' in body:
            prompt=body['messages'][-1]['content']
        else:
            prompt=body['contents'][0]['parts'][0]['text']
        if prompt.startswith('Review these proposed'):
            target=json.loads(prompt.splitlines()[-1])['projects']['p1']
            if len(requests_seen)>1:
                assert 'followup' in target
            decision=card('p1',decision='defer',reason='still unclear')
            if len(requests_seen)==3:
                decision=card('p1','s1','she','feminine',['she'])
            text=json.dumps(dict(cards=[decision]))
        elif 'tools' in body:
            text='Robin => Робин | exact'
        else:
            text=json.dumps(dict(decisions=[dict(chunk_index=1,choices=[
                dict(issue_index=k,apply=False,reason='Preserve the wording.') for k in (0,1)])]))
        if fmt=='chat_completions':
            return reply(dict(choices=[dict(message=dict(content=text),finish_reason='stop')]))
        if fmt=='anthropic':
            return reply(dict(content=[dict(type='text',text=text)],usage=dict(server_tool_use=dict(web_search_requests=1))))
        if fmt=='google':
            return reply(dict(candidates=[dict(content=dict(parts=[dict(text=text)]),
                              groundingMetadata=dict(webSearchQueries=['fixture']))]))
        return reply(dict(output=[dict(type='web_search_call'),dict(type='message',content=[dict(type='output_text',text=text)])]))

    monkeypatch.setattr(requests.Session,'send',send)
    route=f'/api/characters/books/{book}/preparation/cards'
    for mode in ('normal','one','unresolved'):
        data=dict(cfg,confirmExternal=True)
        if mode=='one':
            data['only']=client.get(route).json['groups'][0]['id']
        if mode=='unresolved':
            data['mode']=mode
        plan=post('/verification/preview',data)
        assert plan['count']==plan['requests']==1 and plan['effort']==level
        run=post('/verification/start',dict(data,collection='',stamp=plan['stamp']))
        report=finish_any(path,run['job'])
        assert report['profile']['effort']==level
        assert report['unresolved']==int(mode!='unresolved')
    assert post('/verification/preview',dict(cfg,mode='unresolved'))['count']==0
    assert client.get(route).json['cards'][0]['facts']['pronouns']['value']=='she'
    result=client.post('/verify-glossary-frontier',json=dict(cfg,sourceLanguage='en',
        targetLanguage='ru',glossary='Robin => Робин | exact'))
    assert result.status_code==(400 if fmt=='chat_completions' else 200), result.json
    monkeypatch.setattr(translator,'_frontier_review_payload',lambda *a,**kw:(None,CASES,None))
    desk=client.post('/translations/1/review-chunks/frontier-decisions',json=cfg)
    assert desk.status_code==200,desk.json
    assert len(requests_seen)==(4 if fmt=='chat_completions' else 5)
    for i,body in enumerate(requests_seen):
        assert ('tools' in body)==(i==3 and fmt!='chat_completions')
        if level=='auto':
            assert not {'reasoning','reasoning_effort','output_config'} & body.keys()
        elif fmt=='responses':
            assert body['reasoning']=={'effort':level} and 'reasoning_effort' not in body
        elif fmt=='chat_completions':
            assert body['reasoning_effort']==level and 'reasoning' not in body
            assert 'max_completion_tokens' in body
        elif fmt=='anthropic':
            assert body['output_config']=={'effort':level}
        else:
            assert body['generationConfig']['thinkingConfig']=={'thinkingLevel':level.upper()}


@pytest.mark.parametrize('status',[400,422])
def test_rejected_effort_never_retried_without_it(monkeypatch,status):
    sent=[]
    def send(session,request,**kwargs):
        sent.append(json.loads(request.body))
        return reply({'error':dict(param='reasoning.effort',code='unsupported_value')},status)
    monkeypatch.setattr(requests.Session,'send',send)
    with pytest.raises(frontier_glossary.FrontierGlossaryError,match='reasoning effort'):
        frontier_glossary.verify_glossary('openai','check','ABC','fixture-only',reasoning_effort='high')
    assert len(sent)==1 and sent[0]['reasoning']['effort']=='high'
    with pytest.raises(character_verify_api.store.CharacterError,match='reasoning_unsupported'):
        character_verify_api.profile(dict(provider='custom',model='gpt-6.2-sol',reasoningEffort='none'))
    assert character_verify_api.profile(dict(provider='ollama',model='test',reasoningEffort='high'))['format']=='ollama'
