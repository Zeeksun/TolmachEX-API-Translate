"""Synthetic attribution, safe series updates, and explicit follow-up selection."""
import json
import sqlite3
import threading
import time

import character_context
import character_verify_api
import shared_glossary
from test_character_catalog import card, fact, finish_any, person, submit
from test_character_database import PAIR, character_project, create, enroll, manager, publish, view  # noqa:F401


def test_adler_known_possessive_and_series_additions(project,monkeypatch):
    client,_=project
    manager(client,'create','Cycle')
    text='Adler was surprised to be asked her opinion. Adler left.'
    book,_,page,report,post=submit(project,monkeypatch,text,[person('Adler')],
        [card('p1','s1','her','feminine',['her'])],shared='Cycle')
    actor,=page['cards']
    assert not report['unresolved'] and 'feminine' in actor['facts']['agreement']['value']
    assert any(q['field']=='agreement' for q in actor['evidence'])
    assert all(f['scope']=='book' and 'from' not in f for f in actor['facts'].values())
    block=character_context.Scenes(dict(rules=character_context.RULE_VERSION,cards=[actor],canonical={},
        textHash=character_context.digest([text])),[text],['Adler left.'],[0]).select(0,'Adler left.','','')[0]
    assert 'feminine' in block and 'her' in block
    assert post('/publish',dict(collection=view(client,book,'Cycle')['collection'],revision=page['revision'],
                                stamp=page['publishStamp']))['added']==1
    assert set(client.get('/api/characters/shared',query_string=dict(PAIR,name='Cycle')).json['cards'][0]['facts'])==set(actor['facts'])


def test_dole_reported_ship_and_speaker(project,monkeypatch):
    text='“She is speeding up,” Dole said as he raised his hand toward the ship. Dole waited.'
    result=card('p1','s1','he','masculine',['he','his'],
                excluded=[dict(at='s1',mention='she',owner='ship',reason='The ship is accelerating.')])
    _,_,page,report,_=submit(project,monkeypatch,text,[person('Dole',facts=[fact('she')])],[result])
    assert not report['unresolved'] and report['decisions'][0]['excluded']
    actor,=page['cards']
    assert actor['facts']['pronouns']['value']=='he/his'
    assert 'masculine' in actor['facts']['agreement']['value']


def test_epsen_disagreement_survives_repeat_then_manual_resolution(project,monkeypatch):
    client,path=project
    text='Epsen turned to her terminal. Epsen raised his voice.'
    result=card('p1','s2','his','masculine',['his'],proof=['s1','s2'],
                excluded=[dict(at='s1',mention='her',owner='terminal',reason='Not the person.')])
    raw=[fact('her'),fact('his','s2'),dict(fact('her'),field='agreement',value='feminine'),
         dict(fact('his','s2'),field='agreement',value='masculine')]
    book,_,page,report,post=submit(project,monkeypatch,text,[person('Epsen',facts=raw)],[result])
    assert report['unresolved']==1 and set(page['cards'][0]['facts'])=={'number'}
    cfg=dict(mode='unresolved',provider='ollama',model='audit-model')
    monkeypatch.setattr(character_verify_api,'provider',lambda *_:(
        character_verify_api.profile(cfg),lambda prompt:(json.dumps({'cards':[result]}),{})))
    preview=post('/verification/preview',cfg)
    run=post('/verification/start',dict(cfg,stamp=preview['stamp'],collection=''))
    assert finish_any(path,run['job'])['unresolved']==1
    url=f'/api/characters/books/{book}/preparation/cards'
    page=client.get(url).json
    g,=page['groups']
    proposed=dict(g['card'],facts=dict(pronouns=dict(value='his'),agreement=dict(value='masculine')))
    post('/cards',dict(job=page['job'],collection='',items={g['id']:g['etag']},resolve=True,action='accept',card=proposed))
    assert post('/verification/preview',cfg)['requests']==0
    saved=client.get(url).json['cards'][0]
    assert saved['facts']['agreement']['author']=='user'
    assert saved['facts']['pronouns']['scope']=='book'


def test_partial_publish_selection_and_explicit_replacement(project):
    client,path=project
    book=enroll(client,'Adler and Ren spoke.')
    manager(client,'create','Series')
    a=create(client,book,'Adler',facts={'number':dict(value='singular')})
    b=create(client,book,'Ren',facts={'agreement':dict(value='masculine'),'pronouns':dict(value='he')})
    for i in (a,b):
        publish(client,book,i,'Series')
    for i in (a,b):
        card_data=next(c for c in view(client,book,'Series')['cards'] if c['id']==i)
        card_data['facts'].update(agreement=dict(value='feminine',override=True),pronouns=dict(value='her',override=True))
        assert client.post(f'/api/characters/books/{book}/save',json=dict(id=i,
            revision=view(client,book,'Series')['revision'],termRevision=view(client,book,'Series')['termRevision'],
            card=card_data,**({'translation':'Адлер'} if i==a else {}))).status_code==200
    with sqlite3.connect(path) as db:
        shared_glossary.store(db,('Series','en','ru'),[shared_glossary.GlossaryTerm('Adler','Адлерр')])
    url=f'/api/characters/books/{book}/preparation/'
    def page():
        return client.get(url+'cards?shared=Series').json
    def transfer(selection):
        state=page()
        return client.post(url+'publish?shared=Series',json=dict(selection=selection,revision=state['revision'],
            stamp=state['publishStamp'],collection=view(client,book,'Series')['collection']))
    def canon(name):
        return next(c['common']['facts'] for c in page()['cards'] if c['name']==name)
    assert transfer({a:{'pronouns':'skip'}}).json['updated']==1
    assert 'pronouns' not in canon('Adler') and canon('Adler')['agreement']['value']=='feminine'
    assert transfer({}).json['updated']==1
    assert canon('Adler')['pronouns']['value']=='her' and canon('Ren')['pronouns']['value']=='he'
    assert transfer({b:{'agreement':'replace'}}).status_code==409
    assert canon('Ren')['agreement']['value']=='masculine'
    assert transfer({b:{'agreement':'replace','pronouns':'replace'}}).json['updated']==1
    assert canon('Ren')['pronouns']['value']=='her'
    assert transfer({}).json['updated']==0


def test_repeat_pending_only_pause_resume_and_stable_profile(project,monkeypatch):
    _,path=project
    _,_,page,first,post=submit(project,monkeypatch,'Alice waited. Tony sighed. Logan left.',
        [person('Alice'),person('Tony','s2'),person('Logan','s3')],
        [card('p1',decision='defer',reason='uncertain'),card('p2','s2',decision='defer',reason='uncertain'),
         card('p3','s3')])
    assert first['unresolved']==2 and {g['name'] for g in page['groups'] if g['recheck']}=={'Alice','Tony'}
    cfg=dict(mode='unresolved',provider='ollama',model='audit-model')
    started=threading.Event()
    release=threading.Event()
    sent=[]
    def generate(prompt):
        (ident,data),=json.loads(prompt.splitlines()[-1])['projects'].items()
        assert 'followup' in data
        sent.append(data['name'])
        started.set()
        assert release.wait(5)
        return json.dumps(dict(cards=[card(ident,data['anchors'][0])])),{}
    monkeypatch.setattr(character_verify_api,'provider',lambda *_:(character_verify_api.profile(cfg),generate))
    def start(plan):
        return post('/verification/start',dict(cfg,collection='',stamp=plan['stamp']))['job']
    preview=post('/verification/preview',cfg)
    assert preview['requests']==preview['count']==preview['disputes']==2
    run=start(preview)
    try:
        assert started.wait(5)
        post('/verification/pause',dict(collection='',job=run))
    finally:
        release.set()
    for _ in range(120):
        with sqlite3.connect(path) as db:
            if db.execute('SELECT state FROM character_verifications WHERE id=?',(run,)).fetchone()==('paused',):
                break
        time.sleep(.025)
    else:
        raise AssertionError('not paused')
    other=post('/verification/preview',dict(cfg,model='other-model'))
    assert other['requests']==2 and not other['localCurrent'] and 'audit-model' in other['savedProfile']
    resume=post('/verification/preview',cfg)
    assert resume['saved']==resume['requests']==1 and start(resume)==run
    assert finish_any(path,run)['unresolved']==0
    assert sorted(sent)==['Alice','Tony']
    assert post('/verification/preview',cfg)['requests']==0
