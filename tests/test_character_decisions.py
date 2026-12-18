"""Beta.15 decision boundaries. No files or provider replies from a real book."""
import hashlib
import json
import sqlite3

import pytest
import requests

import character_context as context
import character_store as store
import character_trace as trace
import character_verify_api
import translation_api
import translator
from test_character_catalog import card, fact, form, person, submit, finish_any
from test_character_database import character_project, enroll, create, manager, publish  # noqa:F401
from test_shared_glossary_pipeline import ModelTransport


def test_emil_local_observation_does_not_veto_independent_grammar(project,monkeypatch):
    text='Emil said he would wait. The corporal answered Emil.'
    raw=[fact('he'),dict(fact('he'),field='agreement',value='masculine'),
         dict(fact('the corporal','s2','passage'),field='agreement',value='masculine')]
    _,_,page,report,_=submit(project,monkeypatch,text,[person('Emil',facts=raw)],
        [card('p1','s1','he','masculine',['he'],[form('the corporal','s2','role')])])
    approved,=page['cards']
    assert approved['facts']['agreement']['scope']=='book'
    assert not page['groups'] and not report['partial']
    assert not approved['aliases']


@pytest.mark.parametrize('action',['accept','reject'])
def test_cal_specific_witness_keeps_independent_fields(project,monkeypatch,action):
    text='Cal nodded. Ivy asked. I asked him. Cal said he was ready.'
    answer=card('p1','s4','he','masculine',['he'],proof=['s1','s4'])
    answer['pronouns'].append(dict(at='s3',form='him',scope='book'))
    book,_,page,_,post=submit(project,monkeypatch,text,
        [person('Cal',facts=[fact('he','s4')]),person('Ivy','s2')],[answer,card('p2','s2')])
    group,=page['groups']
    question,=group['questions']
    assert question['value']=='him' and group['current']['pronouns']['value']=='he'
    assert question['effect']=='extend' and question['result']=='he/him'
    assert 'pronouns' not in group['card']['facts']
    post('/witness',dict(job=page['job'],collection=None,proposal=group['id'],etag=group['etag'],
                         revision=page['revision'],witness=question['witness'],decision=action))
    result=project[0].get(f'/api/characters/books/{book}/preparation/cards').json
    assert not result['groups']
    facts=next(c['facts'] for c in result['cards'] if c['name']=='Cal')
    assert facts['pronouns']['value']==('he/him' if action=='accept' else 'he')
    assert facts['agreement']['author']=='verification'


def test_subset_and_saved_review_do_not_replace_existing_facts(project,monkeypatch):
    text='Did Stevenson arrive? Ivy asked. I approved his transfer. Stevenson took his seat when he returned.'
    answer=card('p1','s4','he','masculine',['he','his'],proof=['s1','s4'])
    answer['pronouns'].append(dict(at='s3',form='his'))
    book,_,page,_,post=submit(project,monkeypatch,text,
        [person('Stevenson',facts=[fact('he','s4')]),person('Ivy','s2')],[answer,card('p2','s2')])
    root=f'/api/characters/books/{book}/preparation/cards'
    g,=page['groups']
    payload=dict(collection='',job=page['job'],items={g['id']:g['etag']},resolve=True)
    draft=dict(g['card'],facts={'pronouns':dict(value='he')})
    post('/cards',dict(payload,action='edit',card=draft))
    config=dict(provider='ollama',model='audit-model',only=g['id'])
    preview=post('/verification/preview',config)
    assert preview['requests']==1
    monkeypatch.setattr(character_verify_api,'provider',lambda *_:(
        character_verify_api.profile(config),lambda prompt:(json.dumps({'cards':[card('p1','s1')]}),{})))
    run=post('/verification/start',dict(config,stamp=preview['stamp'],collection=''))
    report=finish_any(project[1],run['job'])
    assert not report['approved'] and report['decisions'][0]['reason']=='draftReview'
    refreshed=project[0].get(root).json
    g,=refreshed['groups']
    assert g['current']['pronouns']['value']=='he/his'
    post('/cards',dict(payload,items={g['id']:g['etag']},action='accept',card=draft))
    after=project[0].get(root).json
    assert not after['groups']
    assert next(c for c in after['cards'] if c['name']=='Stevenson')['facts']['pronouns']['value']=='he/his'


def test_approved_names_with_examples_and_competing_owners(project):
    client,path=project
    parts=['Jackson Wolfe waited.','Jackson paused.','Jackson answered.']
    text=' '.join(parts)
    book=enroll(client,text)
    manager(client,'create','Trilogy')
    places=[dict(form='Jackson',kind='alias',chapter=1,offset=text.index(parts[1]),quote='Jackson',scope='passage')]
    item=create(client,book,'Jackson Wolfe',aliases=['Jackson'],scopedForms=places,
                facts={'agreement':dict(value='masculine')})
    publish(client,book,item,'Trilogy')
    with store.connection(path) as db:
        series=store.collection(db,('Trilogy','en','ru'))
        common,=store.shared_cards(db,series['id'])
        assert common['aliases']==['Jackson']
        cards=context.with_canon(db,book,series['id'],store.load_cards(db,book))
    assert cards[0]['facts']['agreement']['seriesId']==common['id']
    snap=dict(cards=cards,rules=context.RULE_VERSION,canonical={},textHash=store.digest([text]))
    def select(data):
        return context.Scenes(data,[text],parts,[0]*3).select(2,parts[2],'','')[0]
    assert 'masculine' in select(snap) and 'Wolfe' not in select(snap)
    with pytest.raises(store.CharacterError,match='legacy_snapshot'):
        select(dict(snap,rules=7))
    assert not select(dict(snap,canonical={'jackson':{'note':'Ambiguous'}}))
    assert not select(dict(snap,cards=cards+[dict(cards[0],name='Jackson Smith',id='x')]))


def test_shorter_name_can_survive_unbound_rank_and_budget():
    text='Colonel Blake called Colonel Blake.'
    card_data=dict(id='one',name='Blake',aliases=[],evidence=[],facts={'number':dict(value='singular')},
                   scopedForms=[dict(chapter=1,scope='passage',kind='title',offset=text.rindex('Colonel'),
                                     quote='Colonel Blake',form='Colonel Blake')])
    snap=dict(cards=[card_data],canonical={},rules=context.RULE_VERSION,textHash=store.digest([text]))
    s=context.Scenes(snap,[text],[text],[0])
    t={}
    assert 'singular' in s.select(0,text,'','',trace=t)[0]
    assert any(reason=='scope' for _,reason,_,_ in t['omitted'])
    t={}
    assert s.select(0,text,'x'*8500,'',trace=t)==('',[])
    assert any(reason=='budget' for _,reason,_,_ in t['omitted'])


def test_trace_transport_errors_and_resume_order(project,monkeypatch,tmp_path):
    client,path=project
    parts=['Ren listened.','Ren watched Zoe.']
    text=' '.join(parts)
    book=enroll(client,text)
    create(client,book,facts={'number':dict(value='singular')})
    with store.connection(path) as db:
        job=db.execute("""INSERT INTO translations(filename,source_lang,target_lang,model,status,original_chunks,
                          draft_chunks,chunk_chapter_map,original_text,genre)
                          VALUES ('test','en','ru','local','interrupted',?,?,'[0,0]',?,'fiction')""",
                       (json.dumps(parts),json.dumps(['Рен слушала.']),text)).lastrowid
        snap=context.freeze(db,job,hashlib.sha256(text.encode()).hexdigest(),'en','ru','test',[text],None,[])
        db.executemany("""INSERT INTO translation_terms(translation_id,source_term,target_term,enforcement_mode,note,status)
                         VALUES(?,?,?,'inflectable','','verified')""",[(job,'Zoe','Зоя'),(job,'Ren','Рен')])
    stamp=store.digest(snap)
    receipt=trace.Receipt(path,job,1,stamp)
    transport=ModelTransport()
    monkeypatch.setattr(requests.Session,'request',lambda _,*args,**kw:transport.request(*args,**kw))
    config=translation_api.build_translation_api_config(base_url='https://translation.example/v1',
        model='stub',api_key='not-a-real-key',api_format='responses')
    transport.before_reply=lambda *_:400
    with pytest.raises(translation_api.TranslationAPIError):
        translation_api.call_model_api(config,'fixture',before_send=receipt.dispatch,diagnostic=receipt.api_event,single_attempt=True)
    receipt.dispatch('fixture')
    pending=client.get(f'/translations/{job}/character-context').json['chunks'][1]
    assert pending['state']=='unknown' and len(pending['attempts'])==2
    assert pending['attempts'][0]['http']==400 and pending['attempts'][0]['reason']=='http_error'
    transport.before_reply=lambda *_:200
    monkeypatch.setattr(translator,'cache',translator.TranslationCache(str(tmp_path/'cache.db')))
    result=client.post(f'/resume-translation/{job}')
    assert result.status_code==200 and 'stage1_completed' in result.get_data(as_text=True)
    prompt=transport.prompts[-1][1]
    assert prompt.index('Зоя')<prompt.index('Рен',prompt.index('Zoe'))
    info=client.get(f'/translations/{job}/character-context').json
    assert [a['state'] for a in info['chunks'][1]['attempts']]==['error','unknown','response']
    # Recovering the same saved input must use the same key without another dispatch.
    with sqlite3.connect(path) as db:
        db.execute("UPDATE translations SET status='interrupted',draft_chunks=? WHERE id=?",
                   (json.dumps(['Рен слушала.']),job))
    before=len(transport.prompts)
    assert 'stage1_completed' in client.post(f'/resume-translation/{job}').get_data(as_text=True)
    info=client.get(f'/translations/{job}/character-context').json
    assert len(transport.prompts)==before and info['chunks'][1]['state']=='cache'
    assert not info['chunks'][1]['verified']


def test_stable_pronouns_survive_additional_witness(project,monkeypatch):
    source='Barton said he would stay. Barton kept his promise. Barton excused himself.'
    observed=[fact('he'),fact('his','s2','passage')]
    verdict=card('p1','s1','he','masculine',['he'])
    verdict['pronouns'].extend([dict(form='his',at='s2',scope='book'),
                                dict(form='himself',at='s3',scope='book')])
    _,_,after,report,_=submit(project,monkeypatch,source,[person('Barton',facts=observed)],[verdict])
    assert not after['groups'] and not report['questions']
    value=after['cards'][0]['facts']['pronouns']
    assert value['scope']=='book' and set(value['value'].split('/'))=={'he','his','himself'}


def test_groups_are_not_people_and_existing_rules_yield_space(project,monkeypatch):
    source='The crew listened. Marines waited. Ren nodded.'
    _,before,_,_,_=submit(project,monkeypatch,source,
        [person('crew'),person('Marines','s2'),person('Ren','s3')],[card('p1','s3')])
    assert [g['name'] for g in before['groups']]==['Ren']
    cards=[dict(name=name,id=name,aliases=[],evidence=[],facts={'number':dict(value=num)})
           for name,num in [('crew','collective'),('Ren','singular')]]
    snap=dict(cards=cards,canonical={},rules=context.RULE_VERSION,textHash=store.digest([source]))
    scenes=context.Scenes(snap,[source],[source],[0])
    assert 'collective' in scenes.select(0,source,'','')[0]
    log={}
    hints,refs=scenes.select(0,source,'','',600+512+len(source)+len(context.SHORT_HEADER)+48,trace=log)
    assert [r['character'] for r in refs]==['Ren'] and 'collective' not in hints
    assert any(root=='crew' and reason=='budget' for root,reason,_,_ in log['omitted'])


def test_mismatching_payload_stops_before_transport(project):
    client,path=project
    enroll(client)
    receipt=trace.Receipt(path,42,0,'stamp','expected character block')
    with pytest.raises(store.CharacterError):
        receipt.dispatch('unrelated request')
    with sqlite3.connect(path) as db:
        state,body=db.execute('SELECT state,details FROM character_attempts').fetchone()
    assert state=='mismatch' and 'unrelated request' not in body and 'expected character block' not in body


@pytest.mark.parametrize('before_send',[True,False])
def test_local_selection_and_timeout_are_distinct(project,monkeypatch,tmp_path,before_send):
    from test_shared_glossary_pipeline import upload, PAIR
    client,path=project
    text='Ren arrived.'
    book=enroll(client,text)
    create(client,book,facts={'number':dict(value='singular')})
    token=client.get('/api/characters/selection',query_string={
        **PAIR,'fingerprint':hashlib.sha256(text.encode()).hexdigest()}).json['token']
    transport=ModelTransport()
    def timeout(*_):
        raise requests.Timeout()
    transport.before_reply=timeout
    monkeypatch.setattr(requests.Session,'request',lambda _,*args,**kw:transport.request(*args,**kw))
    monkeypatch.setattr(translator,'cache',translator.TranslationCache(str(tmp_path/'cache.db')))
    if before_send:
        monkeypatch.setattr(translator.BookTranslator,'_stage1_prompt_default',timeout)
    result=upload(client,'/translate',text,useCharacters='true',characterSelection=token)
    stream=result.get_data(as_text=True)
    assert result.status_code==200 and ('stage1_completed' in stream)==(not before_send)
    with sqlite3.connect(path) as db:
        job=db.execute('SELECT translation_id FROM character_runs').fetchone()[0]
    data=client.get(f'/translations/{job}/character-context').json
    item=data['chunks'][0]
    assert item['state']==('selected' if before_send else 'unknown')
    assert item['verified']==(not before_send) and 'singular' in item['block']
    assert len(transport.prompts)==int(not before_send)
    if not before_send:
        assert data['summary']['failures']=={'timeout':1}
