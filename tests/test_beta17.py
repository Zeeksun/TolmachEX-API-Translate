"""Offline regression tests. No credentials, literary fixtures or live services."""
import io
import json
import re
import sqlite3
import threading
import zipfile

import pytest
import requests
from bs4 import BeautifulSoup
import character_agreement as grammar
import character_context as ctx
import character_identity as identity
import character_prepare as prep
import character_store as store
import character_verify_api as review
import context_budget as budget
import epub_io
import settings_schema
import translator
from terminology import normalize_dialogue, TerminologyManager
from test_character_catalog import card, person, fact, submit
from test_character_database import character_project, create, enroll, manager, publish  # noqa: F401
from test_character_verification import fixture, finish, start, answer, CONFIG
import test_shared_glossary_pipeline as shared_pipeline
from test_shared_glossary_pipeline import response, upload, events, backend_fields


pipeline = shared_pipeline.pipeline


def test_ollama_status_does_not_block_draft_dispatch(monkeypatch):
    from monitoring import AppMonitor
    monitor=AppMonitor()
    waiting=threading.Event()
    release=threading.Event()
    def stalled():
        waiting.set()
        release.wait(4)
        return {'status':'Unavailable'}
    monkeypatch.setattr(monitor,'get_ollama_gpu_metrics',stalled)
    poll=threading.Thread(target=monitor.get_metrics)
    worker=threading.Thread(target=monitor.set_active_model,args=('local',))
    poll.start()
    try:
        assert waiting.wait(2)
        worker.start()
        worker.join(1)
        assert not worker.is_alive() and monitor.active_model=='local'
    finally:
        release.set()
        poll.join(2)


def test_provider_windows(monkeypatch):
    official=dict(base_url='https://api.openai.com/v1')
    proxy=dict(base_url='https://custom.invalid/v1')
    assert budget.resolve('gpt-4.1',official).tokens==1047576
    assert budget.resolve('gpt-4.1-mini-custom',official).origin=='estimated'
    assert budget.resolve('gpt-6-luna',official).tokens==1050000
    assert budget.resolve('gpt-6-luna',proxy).origin=='estimated'
    assert budget.resolve('gpt-4o',official,200000).tokens==128000
    assert budget.resolve('private',proxy,'64000').tokens==64000
    monkeypatch.setattr(requests,'get',lambda *a,**k:response(dict(models=[
        dict(name='other',context_length=999),dict(name='book:latest',context_length=7168)])))
    assert budget.resolve('book').tokens==7168
    monkeypatch.setattr(requests,'post',lambda *a,**k:response(
        dict(parameters='temperature 0.8\nnum_ctx 12288',model_info={'general.architecture':'test','test.context_length':65536})))
    assert budget.resolve('other2').tokens==12288
    monkeypatch.setattr(requests,'post',lambda *a,**k:response(dict(model_info={'general.architecture':'test','test.context_length':65536})))
    assert budget.resolve('cold').tokens==4096
    assert budget.resolve('book',manual='3072').tokens==3072
    for value in ('12.5','1023','-1','9999999',' 3000','five'):
        assert settings_schema.validate_changes({'translationContextWindow':value},{})
        with pytest.raises(ValueError):
            budget.override(value)


def test_large_scene_bounded_by_whole_prompt_not_actor_count():
    names=['Actor'+str(i) for i in range(80)]
    source='\n\n'.join(f'{name} received Cargo{i}.' for i,name in enumerate(names))
    terms=TerminologyManager.from_text('\n'.join(f'Cargo{i} => груз{i} | exact' for i in range(90)))
    cards=[dict(id=n,name=n,aliases=[],evidence=[],facts={
        'agreement':dict(value=prep.AGREEMENT['masculine' if i%2 else 'feminine']),
        'pronouns':dict(value='he' if i%2 else 'she'),'number':dict(value='singular')})
        for i,n in enumerate(names+['Absent'])]
    snap=dict(cards=cards,rules=ctx.RULE_VERSION,canonical={},textHash=store.digest([source]))
    previous=('Дежурная вахта приняла донесение. '*150)+'Последняя строка.'
    model=translator.BookTranslator.__new__(translator.BookTranslator)
    model.translation_api_config={'model':'test'}
    def prompt(s,p,t):
        return model._primary_prompt(s,'en','ru',p,'fiction',t)
    def send(text,window,prev):
        scene=ctx.Scenes(snap,[source],[text],[0])
        terms_block=terms.prompt_context(text)
        hints,refs=scene.select(0,text,prev,terms_block)
        trace={}
        keep,block=budget.fit(window,text,prev,terms_block,hints,prompt,trace,
                              lambda:ctx.render_block(scene.cards,[dict(r,compact=True) for r in refs]))
        body=prompt(text,keep,'\n\n'.join([terms_block,block]))
        assert window.tokens>=trace['inputBytes']+96+trace['outputReserve']
        assert trace['inputBytes']==len(body.encode()) and trace['estimatedInput']!=trace['inputBytes']
        assert 'Absent' not in body and 'Cargo88' not in body
        assert keep.endswith('Последняя строка.')
        if len(text)>100 and window.tokens>=8192:
            assert len(keep.encode())>=min(len(prev.encode()),window.tokens//4)
        assert len(refs)==len(re.findall('Actor[0-9]+',text))==block.count('"agreement"')
        assert all(t.target in body for t in terms.relevant_terms(text))
        return keep,body
    wide,body=send(source,budget.Window(128000,'manual'),previous)
    assert previous==wide and send(source,budget.Window(1050000,'openai'),previous)[1]==body
    for size in (4096,8192,16384):
        pending=[source]
        done=[]
        while pending:
            part=pending.pop(0)
            try:
                send(part,budget.Window(size,'manual'),previous)
            except budget.Insufficient:
                left,right=budget.split(part)
                pending[:0]=[left,right]
            else:
                done.append(part)
        assert len(done)>1 and '\n\n'.join(done)==source


def test_context_split_checkpoints_and_uncertain_resume(pipeline):
    client,path,transport=pipeline
    source='\n\n'.join(('A message number '+str(i)+' was sent to the other shore.') for i in range(20))
    def interrupt(n,_):
        if n==2:
            raise requests.ReadTimeout()
        return 200
    transport.before_reply=interrupt
    result=events(upload(client,'/translate',source,translationContextWindow='2048',**backend_fields('responses')))
    job=result[0]['translation_id']
    assert len(transport.prompts)==2
    with sqlite3.connect(path) as db:
        data=db.execute("SELECT original_chunks,chunk_chapter_map,draft_chunks,translation_api_uncertain FROM translations WHERE id=?",(job,)).fetchone()
        assert '\n\n'.join(json.loads(data[0]))==source
        assert len(json.loads(data[0]))==len(json.loads(data[1]))>1
        assert len(json.loads(data[2]))==1 and data[3]==1
    route=f'/resume-translation/{job}'
    config=dict(translation_api_key='test',translationContextWindow='2048')
    assert client.post(route,json=config).status_code==409 and len(transport.prompts)==2
    assert events(client.post(route,json=dict(config,retryUnknown=True)))[-1]['status']=='stage1_completed'
    assert sum(t==transport.prompts[0] for t in transport.prompts)==1
    assert transport.prompts[1]==transport.prompts[2]
    with sqlite3.connect(path) as db:
        assert db.execute('select translation_api_uncertain from translations where id=?',(job,)).fetchone()==(0,)


def test_no_paid_dispatch_if_no_safe_boundary(pipeline):
    client,_,transport=pipeline
    assert not budget.split('Dr. Brown spoke.')
    result=events(upload(client,'/translate','x'*800,translationContextWindow='1024',**backend_fields('responses')))
    assert 'Insufficient context' in str(result) and not transport.prompts


def test_name_scope_and_competing_titles():
    p=dict(name='Reed',evidence=[])
    owner=dict(name='Mira Reed')
    assert identity.book_candidate(p,owner,set(),'Reed arrived. Reed smiled.')==2
    assert not identity.book_candidate(p,owner,{'other'},'Reed')
    assert not identity.book_candidate(p,owner,set(),'Mr. Reed came in. Mrs. Reed spoke.')
    assert not identity.book_candidate(p,owner,set(),'Mr. and Mrs. Reed stood.')
    assert not identity.book_candidate(dict(p,checks=[{}]),owner,set(),'Reed')
    assert not identity.book_candidate(dict(p,name='Captain'),owner,set(),'Captain')
    assert not identity.book_candidate(dict(p,name='Shade'),owner,set(),'Shade')
    src='Reed answered.'
    a=dict(owner,id='a',evidence=[],aliases=['Reed'],facts=dict(agreement=dict(value='feminine')))
    b=dict(a,name='John Reed',id='b',aliases=[])
    snap=dict(cards=[a,b],canonical={},rules=ctx.RULE_VERSION,textHash=store.digest([src]))
    assert not ctx.Scenes(snap,[src],[src],[0]).select(0,src,'','')[0]


@pytest.mark.parametrize('series,choice',[(False,None),(False,'passage'),(True,None)])
def test_confirm_unique_surname_once(project,monkeypatch,series,choice):
    client,path=project
    text='Linden arrived. The watch changed. Linden spoke.'
    book=enroll(client,text)
    shared='Cycle' if series else ''
    if series:
        manager(client,'create',shared)
        other=enroll(client,'Ari Linden spoke.')
        owner=create(client,other,'Ari Linden',facts={'number':dict(value='singular')})
        publish(client,other,owner,shared)
    else:
        create(client,book,'Ari Linden',facts={'number':dict(value='singular')})
    _,_,page,_,post=submit(project,monkeypatch,text,[person('Linden')],
        [card('p1',decision='defer')],shared=shared,book=book)
    g,=page['groups']
    candidate,=g['choices']
    assert candidate['bookMentions']==2
    req=dict(items={g['id']:g['etag']},job=page['job'],collection=page['collection'] or '',action='accept',
             target=candidate['id'],resolve=True,card=dict(g['card'],facts={}))
    if choice:
        req['nameScope']=choice
    post('/cards',req)
    with store.connection(path) as db:
        cards=store.load_cards(db,book)
        if series:
            inherited,=store.shared_cards(db,page['collection'])
            assert not inherited['aliases']
            cards=ctx.with_canon(db,book,page['collection'],cards)
    snap=dict(cards=cards,canonical={},rules=ctx.RULE_VERSION,textHash=store.digest([text]))
    parts=['Linden arrived.','The watch changed.','Linden spoke.']
    scene=ctx.Scenes(snap,[text],parts,[0]*3)
    assert 'singular' in scene.select(0,parts[0])[0]
    assert ('singular' in scene.select(2,parts[2])[0])==(choice is None)
    assert not scene.select(1,parts[1])[0]


def test_local_diagnostic_only_direct_unambiguous_singular():
    rules={'норр':True,'сильва':False}
    bad=['— крикнула Сильва.', '— сказала лейтенант Сильва с мостика.', '— Сильва повернулась.',
         'Сильва пробежалась по списку.', '— доложил Норр.', '— ответил Норр с улыбкой.', '— спросила Сильва.']
    for example in bad:
        result,=grammar.inspect(example,rules)
        assert result['test']=='agreement' and 'replacement' not in result
    good=['— крикнул Сильва.', '— Сильва повернулся.', 'Норр ответила.', '— доложила Норр.',
          '— Сильва, — ответила Норр.', 'Вслед за Сильва повернулась Норр.', 'Он ответил Норр.',
          '— сказал Сильва и посмотрел на Норр.', '— ответил Норр и Сильва.', 'Норр и Сильва спросили.',
          'О Сильва спросила Норр.', '— сказала Норр, — и он ответил.', 'Голос Норр сказал.',
          'Норр спросили, Сильва ответил.', '— сказал Норр-младший.', 'Для Норр крикнул Сильва.']
    assert not grammar.inspect('\n'.join(good),rules)
    snap=dict(cards=[dict(id=n,facts=dict(agreement=dict(value=prep.AGREEMENT[g]))) for n,g in
                     [('a','masculine'),('b','feminine')]],canonical={'a':dict(target='Норр'),'b':dict(target='Норр')})
    refs=[dict(character=n,forms=[n],facts=[(n,'agreement')]) for n in ('a','b')]
    assert not grammar.rules_for(snap,refs)


def test_deduplicate_proof_and_keep_expanded_review(project,monkeypatch):
    text='Did Kaden arrive? Ivy asked. I approved his transfer. Kaden took his seat when he returned.'
    result=card('p1','s4','he','masculine',['he','his'],proof=['s1','s4'])
    result['pronouns'].append(dict(at='s3',form='his'))
    book,_,page,report,post=submit(project,monkeypatch,text,
        [person('Kaden',facts=[fact('he','s4')]),person('Ivy','s2')],[result,card('p2','s2')])
    g,=page['groups']
    assert not g['questions'] and not g['recheck'] and g['extraProofs'] and g['optionalOnly']
    assert report['optional']==1 and not report['unresolved'] and report['changedFields']>0
    config=dict(provider='ollama',model='audit-model')
    assert not post('/verification/preview',dict(config,mode='unresolved'))['requests']
    assert post('/verification/preview',dict(config,mode='expanded'))['requests']==1


def test_local_speech_cannot_veto_independent_agreement(project,monkeypatch):
    text='Nolan said he was ready. “You arrived,” Lars said.'
    raw=[fact('he'),dict(fact('he'),field='agreement',value='masculine'),
         dict(fact('You','s2','passage'),field='agreement',value='neutral')]
    _,_,page,report,_=submit(project,monkeypatch,text,[person('Nolan',facts=raw)],
        [card('p1','s1','he','masculine',['he'])])
    assert page['cards'][0]['facts']['agreement']['value']==prep.AGREEMENT['masculine']
    assert not report['unresolved']


def test_recovery_survives_local_apply_and_other_model(project,monkeypatch):
    client,path=project
    _,_,post,_=fixture(client,monkeypatch,extra=['Person '+str(i) for i in range(18)])
    sent=[]
    def send(prompt):
        sent.append(prompt)
        if len(sent)==2:
            raise requests.Timeout()
        return answer(prompt)
    monkeypatch.setattr(review,'provider',lambda body,*_:(review.profile(body),send))
    res,preview=start(post)
    run=res.json['job']
    finish(path,run,'interrupted')
    prior=post('/verification/preview',CONFIG).json
    assert prior['retry']==run and prior['saved']==1
    local=post('/verification/start',dict(CONFIG,collection='',stamp=prior['stamp'],localOnly=True))
    finish(path,local.json['job'],'completed_with_issues')
    other=dict(CONFIG,model='other')
    plan=post('/verification/preview',other).json
    assert plan['retry']==run and plan['uncertainCount'] and plan['remaining']
    req=dict(other,confirmExternal=True,collection='',stamp=plan['stamp'])
    assert post('/verification/start',req).status_code==409
    safe=post('/verification/start',dict(req,continueOnly=True))
    finish(path,safe.json['job'],'completed_with_issues')
    assert len(sent)==2+plan['remaining']
    assert post('/verification/preview',other).json['retry']==run


@pytest.mark.parametrize('effort,setting,expected',[('max','auto',600),('xhigh','auto',300),('max','900',900)])
def test_read_timeout_and_no_internal_resend(monkeypatch,effort,setting,expected):
    calls=[]
    def send(url,**kwargs):
        calls.append(kwargs['timeout'])
        raise requests.ReadTimeout()
    monkeypatch.setattr(requests,'post',send)
    cfg=dict(provider='custom',baseUrl='https://verification.invalid/v1',apiFormat='responses',
             model='custom-1',reasoningEffort=effort,confirmExternal=True,timeoutSeconds=setting)
    _,generate=review.provider(cfg,lambda *_:'fake-key')
    with pytest.raises(Exception,match='timed out'):
        generate('fixture')
    assert calls==[(15,expected)]


def test_rich_text_and_russian_export():
    html='<body><p><b>R</b>iver <em>flows</em>!<br/>Next.</p><blockquote><p>Once</p></blockquote></body>'
    assert epub_io.document_text(BeautifulSoup(html,'html.parser'))=='River flows!\nNext.\n\nOnce'
    src='—Да!\n— «Нет».\nМир—цел.\n—12\n—…'
    formatted=normalize_dialogue(src,'ru')
    assert formatted=='— Да!\n— «Нет».\nМир—цел.\n—12\n— …' and normalize_dialogue(formatted,'ru')==formatted
    assert normalize_dialogue(src,'en')==src
    with zipfile.ZipFile(io.BytesIO(epub_io.build_epub_from_chapters([formatted],'Пример','Автор','ru'))) as z:
        assert '<dc:language>ru</dc:language>' in z.read('OEBPS/content.opf').decode()
        assert all('xml:lang="ru"' in z.read(n).decode() for n in z.namelist() if n.endswith('.xhtml'))


def test_terms_boundaries_relations_and_repetition():
    m=TerminologyManager.from_text('Ark => «Ark» | exact\nCity => город\nRiver => Ривер\nRiver City => город Ривэр')
    assert not m.relevant_terms('Mark dark park citywide')
    assert [t.source for t in m.relevant_terms("Ark’s cities")]==['Ark','City']
    text='Marked «Ark», Ark.'
    once,changes=m.enforce_exact_source_forms(text)
    assert changes[0]['count']==1 and once=='Marked «Ark», «Ark».'
    assert m.enforce_exact_source_forms(once)==(once,[])
    assert [(a.source,b.source) for a,b in m.related_warnings()]==[('River','River City')]
    nested=TerminologyManager.from_text('Red => красный | exact\nRed Sea => «Red Sea» | exact')
    first,_=nested.enforce_exact_source_forms('Red Sea / Red / «Red Sea»')
    assert first=='«Red Sea» / красный / «Red Sea»'
    assert nested.enforce_exact_source_forms(first)==(first,[])


def test_split_preserves_later_local_anchor_and_hidden_identity():
    parts=['Robin waited.','The captain turned.','The captain slept.']
    source=' '.join(parts)
    name='Hidden Hero'
    location=dict(form='captain',chapter=1,offset=source.index('captain'),quote='captain',kind='title',scope='passage')
    hidden=dict(name=name,id='h',aliases=[],evidence=[],scopedForms=[location],facts={'number':dict(value='singular')})
    snap=dict(cards=[hidden],canonical={},rules=ctx.RULE_VERSION,textHash=store.digest([source]))
    initial=' '.join(parts[:2])
    scene=ctx.Scenes(snap,[source],[initial,parts[-1]],[0,0])
    scene.split_position(0,initial,budget.split(initial))
    for i,t in enumerate(parts):
        block,_=scene.select(i,t)
        assert bool(block)==(i==1) and name not in block


def test_recovery_keeps_previous_unresolved_witness(project,monkeypatch):
    text='Cal nodded. Ivy asked. I asked him. Cal said he was ready.'
    result=card('p1','s4','he','masculine',['he'],proof=['s1','s4'])
    result['pronouns'].append(dict(at='s3',form='him',scope='book'))
    book,_,page,_,post=submit(project,monkeypatch,text,[person('Cal',facts=[fact('he','s4')]),person('Ivy','s2')],
                                [result,card('p2','s2')])
    import character_verification as verification
    original,=page['groups']
    with store.connection(project[1]) as db:
        prior=db.execute('SELECT run FROM character_verify_seen WHERE proposal=?',(original['id'],)).fetchone()[0]
        plan=verification.plan(db,book,None,None,True)
        ident=original['id']
        db.execute("""INSERT INTO character_verifications(id,book,collection,extraction,signature,profile,state,started)
            SELECT 'partial',book,collection,extraction,signature,profile,'running',started FROM character_verifications WHERE id=?""",(prior,))
        pieces=[(part,{ident:verification.protocol.deferred({'id':ident},'no_response')})
                for batch in plan['packets'] for part in batch]
        verification.apply_answers(db,book,None,'partial',pieces,plan['signatures'])
        assert db.execute('SELECT run FROM character_verify_seen WHERE proposal=?',(ident,)).fetchone()[0]==prior
    after=project[0].get(f'/api/characters/books/{book}/preparation/cards').json
    assert after['groups'][0]['questions']==original['questions']
    assert after['groups'][0]['current']==original['current']
