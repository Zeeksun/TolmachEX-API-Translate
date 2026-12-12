"""Two-pass workflow, grounded decisions and durable receipts. All credentials/transports are fixtures."""
import json
import sqlite3
import time

import pytest
import requests

import character_context as context
import character_prepare_api as extract
import character_verify_api as api
import character_verification as verify
import character_store as store
from test_character_database import character_project, enroll, create, manager, view  # noqa:F401
from test_character_drafts import fact, entity
from test_character_preparation import await_job
from test_translation_api import FakeClient, FakeResponse


def fixture(client,monkeypatch,shared='',extra=()):
    sentences=['Nora Vale was a woman.', 'Nora Vale signed as Copper.', 'Copper spoke.', 'He waited.', 'Nora Vale watched them.']
    people=[entity('Nora Vale',[fact('agreement','Nora Vale','feminine',sentences[0]),
                                fact('pronouns','Nora Vale','them',sentences[4],'passage')]),
            entity('Copper',[fact('mention','Copper','',sentences[1])]),
            entity('He',[fact('mention','He','',sentences[3])])]
    for name in extra:
        sentence=name+' arrived.'
        sentences.append(sentence);people.append(entity(name,[fact('mention',name,'',sentence)]))
    source=' '.join(sentences)
    book=enroll(client,source)
    cid=(view(client,book,shared)['collection'] or {}).get('id','')
    root=f'/api/characters/books/{book}/preparation'
    def post(suffix,body):
        return client.post(root+suffix,query_string={'shared':shared},json=body)
    monkeypatch.setattr(extract,'provider',lambda *_:({'provider':'ollama','model':'extract'},lambda _:json.dumps({'entities':people})))
    assert post('/start',{'collection':cid}).status_code==200
    await_job(client,root+'?shared='+shared,'completed')
    return book,source,post,root


def answer(prompt):
    projects=json.loads(prompt.split('\n')[-1])['projects']
    decisions=[]
    for p in projects:
        for r in p['rows']:
            op='approve';dest='';name=p['name']
            if p['name']=='Copper':
                op='merge'
                dest=next(x['id'] for x in p['related'] if x['name']=='Nora Vale')
            elif p['name']=='He':
                op='reject'
            elif r['field']=='pronouns':
                op='defer'
            decisions.append(dict(id=r['id'],action=op,name=name,target=dest,value=r['value'],proof=r['quote'],reason='Recorded review.'))
    return json.dumps({'decisions':decisions}),dict(input_tokens=42,output_tokens=9)


def finish(path,run,state):
    until=time.monotonic()+8
    while time.monotonic()<until:
        with store.connection(path) as db:
            row=db.execute('SELECT * FROM character_verifications WHERE id=?',(run,)).fetchone()
            if row and row['state']==state:
                return dict(row)
        time.sleep(.025)
    pytest.fail('verification ended in '+str(row['state'])+' / '+str(row['reason']))


CONFIG=dict(provider='openai',model='verifier')


def start(post,only=None,retry=None):
    prev=post('/verification/preview',{**CONFIG,'only':only})
    assert prev.status_code==200,prev.json
    body=dict(**CONFIG,only=only,retry=retry,stamp=prev.json['stamp'],collection=prev.json['collection'],confirmExternal=True)
    return post('/verification/start',body),prev.json


def test_book_verification_partial_merge_reject_and_undo(project,monkeypatch):
    client,path=project
    manager(client,'create','North')
    book,source,post,root=fixture(client,monkeypatch,'North')
    calls=[]
    def transport(prompt):
        calls.append(prompt)
        return answer(prompt)
    monkeypatch.setattr(api,'provider',lambda *_:(api.profile(CONFIG),transport))
    response,preview=start(post)
    assert preview['requests']==1 and preview['count']==3
    run=response.json['job']; receipt=finish(path,run,'completed')
    report=json.loads(receipt['report'])
    assert [report[k] for k in ('created','approved','merged','rejected','unresolved','input','output')]==[1,1,1,1,1,42,9]
    page=client.get(root+'/cards?shared=North').json
    card,=page['cards']
    assert card['name']=='Nora Vale' and card['verified'] and card['partial']
    remaining,=page['groups']
    assert 'unresolved' in remaining['issues']
    assert post('/cards',dict(job=page['job'],collection=page['collection'],action='accept',
                              items={remaining['id']:remaining['etag']})).status_code==409
    assert 'pronouns' not in card['facts'] and card['facts']['agreement']['author']=='verification'
    assert any(q.get('form')=='Copper' for q in card.get('scopedForms',[])) or 'Copper' in card['aliases']
    assert client.get('/api/characters/shared?shared=North&name=North&sourceLanguage=en&targetLanguage=ru').json['cards']==[]
    assert post('/verification/preview',CONFIG).json['requests']==0
    assert post('/verification/preview',{**CONFIG,'only':page['groups'][0]['id']}).json['requests']==1
    assert post('/verification/undo',{'job':run}).status_code==200
    assert post('/verification/undo',{'job':run}).status_code==409
    assert not view(client,book)['cards'] and len(calls)==1
    response,_=start(post);run=response.json['job'];finish(path,run,'completed')
    create(client,book,'User edit')
    assert post('/verification/undo',{'job':run}).status_code==409


def test_unknown_outcome_receipts_and_no_automatic_resend(project,monkeypatch):
    client,path=project
    book,source,post,root=fixture(client,monkeypatch,extra=['Person '+str(i) for i in range(8)])
    calls=[]
    def transport(prompt):
        calls.append(prompt)
        if len(calls)==2:
            raise requests.Timeout()
        return answer(prompt)
    monkeypatch.setattr(api,'provider',lambda *_:(api.profile(CONFIG),transport))
    response,preview=start(post);run=response.json['job']
    assert preview['requests']>=2 and finish(path,run,'interrupted')['reason']=='timeout'
    assert not view(client,book)['cards']
    assert start(post)[0].status_code==409 and len(calls)==2
    resumed,remaining=start(post,retry=run)
    assert resumed.json['job']==run and remaining['requests']==preview['requests']-1
    finish(path,run,'completed')
    assert calls.count(calls[0])==1 and calls.count(calls[1])==2


def test_verification_transport_uses_glossary_verifier_without_tools(monkeypatch):
    response=FakeResponse(200,{'choices':[{'finish_reason':'stop','message':{'content':'{"decisions":[]}'}}],
                               'usage':{'prompt_tokens':19,'completion_tokens':6}})
    client=FakeClient([response]);monkeypatch.setattr(requests,'post',client.post)
    roles=[]
    def lookup(submitted,role,base,fmt):
        roles.append(role);return 'verification-fixture'
    config=dict(provider='custom',baseUrl='https://verification.invalid/v1',apiFormat='chat_completions',
                model='review-model',confirmExternal=True)
    _,generate=api.provider(config,lookup)
    assert generate('fixture')[1]==dict(input_tokens=19,output_tokens=6)
    url,options=client.calls[0];body=options['json']
    assert roles==['frontier:custom'] and body['model']=='review-model' and 'tools' not in body
    assert url.endswith('/chat/completions') and options['headers']['Authorization']=='Bearer verification-fixture'
    assert body['response_format']['json_schema']['name']=='character_verification'
    with pytest.raises(store.CharacterError):
        api.provider({**config,'confirmExternal':False},lookup)


def test_migration_preserves_ids_and_immutable_legacy_snapshot(project):
    client,path=project
    book=enroll(client,'Nora came back.')
    ident=create(client,book,'Nora',facts={'agreement':{'value':'feminine'}})
    with sqlite3.connect(path) as db:
        body=json.loads(db.execute('SELECT body FROM character_cards WHERE id=?',(ident,)).fetchone()[0])
        body['facts']['voice']={'value':'obsolete'}
        body['evidence']=[dict(field='voice',chapter=1,offset=0,quote='Nora'),dict(field='mention',chapter=1,offset=0,quote='Nora')]
        db.execute('UPDATE character_cards SET body=? WHERE id=?',(store.dump(body),ident))
        db.execute('UPDATE character_schema SET version=6')
        snapshot=store.dump(dict(cards=[dict(id=ident,**body)],rules=4))
        job=db.execute("INSERT INTO translations(filename,source_lang,target_lang,model,status) VALUES('fixture','en','ru','local','interrupted')").lastrowid
        db.execute('INSERT INTO character_runs VALUES(?,?,NULL,1,?)',(job,book,snapshot))
    with store.connection(path) as db:
        saved,=store.load_cards(db,book)
        assert saved['id']==ident and set(saved['facts'])=={'agreement'} and [e['field'] for e in saved['evidence']]==['mention']
        assert db.execute('SELECT snapshot FROM character_runs').fetchone()[0]==snapshot
        with pytest.raises(store.CharacterError,match='legacy_snapshot'):
            context.resume_snapshot(db,job)
        with pytest.raises(store.CharacterError,match='legacy_snapshot'):
            context.frozen_hints(db,job)
    with sqlite3.connect(str(path)+'.before-characters-v7') as backup:
        assert backup.execute('SELECT version FROM character_schema').fetchone()==(6,)
    assert 'voice' not in json.dumps(extract.ENTITY_FORMAT) and 'psycholog' not in verify.INSTRUCTIONS


def test_grounding_requires_explicit_identity_and_prevents_chains():
    assert verify.identity_proof('Admiral Field','Dana Field','Admiral Dana Field took the stand.')
    assert verify.identity_proof('Pine','Dana Field','Dana Field, also known as Pine, waited.')
    assert not verify.identity_proof('Field','Dana Field','Field and Dana Field reported for duty.')
    assert not verify.identity_proof('Vale','Vale','Vale spoke to Vale.')
    assert not verify.identity_proof('Field','Dana Field','Field (Dana Field was absent) left.')


def test_split_correct_conflicts_and_transitive_links(project,monkeypatch):
    client,path=project
    sentences=['Rin Vale was with Kira Grey.', 'Rin Vale was a woman.', 'Kira Grey arrived.',
               'Kira Grey signed as Bronze.', 'Bronze signed as Oak.', 'Jory remained silent.']
    people=[entity('Rin Vale',[fact('mention','Rin Vale','',sentences[0]),
                               fact('mention','Kira Grey','',sentences[0]),
                               fact('agreement','Rin Vale','masculine',sentences[1])]),
            entity('Kira Grey',[fact('mention','Kira Grey','',sentences[2])]),
            entity('Bronze',[fact('mention','Bronze','',sentences[3])]),
            entity('Oak',[fact('mention','Oak','',sentences[4])]),
            entity('Jory',[fact('mention','Jory','',sentences[5])])]
    source=' '.join(sentences)
    book=enroll(client,source);root=f'/api/characters/books/{book}/preparation'
    def post(suffix,body):return client.post(root+suffix,json=body)
    monkeypatch.setattr(extract,'provider',lambda *_:({'provider':'ollama','model':'extract'},lambda _:json.dumps({'entities':people})))
    assert post('/start',{'collection':''}).status_code==200
    await_job(client,root,'completed')
    def transport(prompt):
        result=[]
        for p in json.loads(prompt.split('\n')[-1])['projects']:
            for r in p['rows']:
                op='approve';dest='';name=p['name'];value=r['value']
                if name in ('Oak','Bronze'):
                    target='Bronze' if name=='Oak' else 'Kira Grey'
                    dest=next(x['id'] for x in p['related'] if x['name']==target);op='merge'
                if name=='Rin Vale' and r['mention']=='Kira Grey':
                    # A split into a name already represented by another draft must stay unresolved.
                    op='split';name='Kira Grey'
                if r['field']=='agreement':
                    op='correct';value='feminine'
                result.append(dict(id=r['id'],action=op,target=dest,name=name,value=value,proof=r['quote'],reason='Review'))
        return json.dumps({'decisions':result}),{}
    monkeypatch.setattr(api,'provider',lambda *_:(api.profile(CONFIG),transport))
    res,_=start(post);report=json.loads(finish(path,res.json['job'],'completed')['report'])
    assert report['merged']==1 and report['corrected']==1 and report['unresolved']==2
    cards={c['name']:c for c in view(client,book)['cards']}
    assert 'Oak' not in cards and cards['Jory']['facts']=={}
    assert cards['Rin Vale']['facts']['agreement']['value'].startswith('Use feminine')


def test_split_into_new_named_identity_and_stale_translation_lock(project,monkeypatch):
    client,path=project;source='Ira Vale greeted Del Winn.'
    book=enroll(client,source);root=f'/api/characters/books/{book}/preparation'
    def post(suffix,body):return client.post(root+suffix,json=body)
    people=[entity('Ira Vale',[fact('mention',n,'',source) for n in ('Ira Vale','Del Winn')])]
    monkeypatch.setattr(extract,'provider',lambda *_:({'provider':'ollama','model':'extract'},lambda _:json.dumps({'entities':people})))
    post('/start',{'collection':''});await_job(client,root,'completed')
    def transport(prompt):
        project,=json.loads(prompt.split('\n')[-1])['projects']
        rows=[dict(id=r['id'],action='approve' if r['mention']==project['name'] else 'split',
                   name=r['mention'],target='',value='',proof=r['quote'],reason='Separate speakers') for r in project['rows']]
        return json.dumps(dict(decisions=rows)),{}
    monkeypatch.setattr(api,'provider',lambda *_:(api.profile(CONFIG),transport))
    res,_=start(post);run=res.json['job'];finish(path,run,'completed')
    assert {c['name'] for c in view(client,book)['cards']}=={'Ira Vale','Del Winn'}
    with store.connection(path) as db:
        row=store.book_row(db,book)
        job=db.execute("INSERT INTO translations(filename,source_lang,target_lang,model,status) VALUES('fixture','en','ru','local','in_progress')").lastrowid
        context.freeze(db,job,row['fingerprint'],'en','ru','fixture',[source],None,[])
    assert post('/verification/undo',{'job':run}).json['error_code']=='locked'
    with store.connection(path) as db:
        db.execute('DELETE FROM translations WHERE id=?',(job,))
    assert post('/verification/undo',{'job':run}).json['error_code']=='stale'


def test_invalid_response_never_partially_writes_or_uses_foreign_ids(project,monkeypatch):
    client,path=project;book,source,post,root=fixture(client,monkeypatch)
    calls=[]
    def damaged(prompt):
        calls.append(True)
        reply,usage=answer(prompt)
        data=json.loads(reply)
        data['decisions'][0]['id']='foreign-id'
        return json.dumps(data),usage
    monkeypatch.setattr(api,'provider',lambda *_:(api.profile(CONFIG),damaged))
    response,_=start(post);run=response.json['job']
    assert finish(path,run,'interrupted')['reason']=='invalid_response'
    assert calls==[True] and not view(client,book)['cards']
    assert len(client.get(root+'/cards').json['groups'])==3


def test_manual_draft_excluded_from_verification(project,monkeypatch):
    client,path=project;book,source,post,root=fixture(client,monkeypatch)
    page=client.get(root+'/cards').json
    original=next(g for g in page['groups'] if g['name']=='Nora Vale')
    revised={**original['card'],'aliases':['User correction']}
    assert post('/cards',dict(action='edit',card=revised,job=page['job'],collection='',
                              items={original['id']:original['etag']})).status_code==200
    with store.connection(path) as db:
        packets=verify.plan(db,book,'')['packets']
        assert original['id'] not in {g['project'] for batch in packets for g in batch}
        assert 'User correction' in next(g for g in client.get(root+'/cards').json['groups']
                                         if g['id']==original['id'])['card']['aliases']
