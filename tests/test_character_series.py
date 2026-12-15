"""Book/series invariants. All examples and model replies are synthetic."""
import json
import sqlite3

import character_context as context
import character_store as store
import shared_glossary
from test_character_database import PAIR, character_project, create, enroll, manager, view  # noqa: F401


def test_exception_applies_only_inside_its_scope():
    text=['Ren enters.', 'Ren leaves.', 'Ren waits.']
    base=dict(name='Ren',aliases=[],evidence=[])
    shared=dict(base,id='canon',inherited=True,parent='local',facts={'agreement':dict(value='first')})
    local=dict(base,id='local',facts={'agreement':{'value':'second','from':2,'to':2,'override':True}})
    snap=dict(cards=[local,shared],rules=context.RULE_VERSION,textHash=store.digest(text),canonical={})
    scenes=context.Scenes(snap,text,text,[0,1,2])
    for i,expected in enumerate(['first','second','first']):
        hint,refs=scenes.select(i,text[i],'','')
        assert expected in hint and refs[0]['facts']==[('local' if i==1 else 'canon','agreement')]
    local['facts']['agreement'].update({'from':1,'to':3})
    assert 'second' in scenes.select(0,text[0],'','')[0]
    assert 'first' not in scenes.select(0,text[0],'','')[0]


def test_exchange_preserves_author_and_explicit_scope(project):
    client,path=project
    book=enroll(client)
    item=create(client,book,facts={'number':dict(value='singular',scope='chapter')})
    with store.connection(path) as db:
        db.execute("UPDATE character_cards SET body=json_set(body,'$.facts.number.author','verification') WHERE id=?",(item,))
    root='/api/characters/exchange/'
    packet=client.get(root+'export',query_string={'book':book}).json
    def preview():
        return client.post(root+'preview',query_string={'book':book},json={'packet':packet}).json['changes'][0]
    assert packet['version']==2 and preview()['state']=='same'
    packet['cards'][0]['facts']['number']['value']='plural'
    assert preview()['after']['facts']['number']['author']=='import'


def test_v9_upgrade_and_delete_preserve_book_terms_and_snapshots(project):
    client,path=project
    book=enroll(client)
    other=enroll(client,'Other Ren.')
    manager(client,'create','A')
    first=create(client,book)
    second=create(client,other)
    scope=('A','en','ru')
    with store.connection(path) as db:
        cid=store.collection(db,scope)['id']
        body=db.execute('SELECT body FROM character_cards WHERE id=?',(first,)).fetchone()[0]
        db.execute('INSERT INTO character_shared_cards VALUES (?,?,?,?,?)',('shared',cid,body,book,first))
        db.execute('INSERT INTO character_overlays VALUES (?,?,?,?)',(other,cid,'shared',second))
        shared_glossary.store(db,scope,[store.shared_glossary.GlossaryTerm('Ren','Рен')])
        db.execute("INSERT INTO translations(id,filename,source_lang,target_lang,model,status) VALUES (800,'a','en','ru','local','completed')")
        db.execute("INSERT INTO character_runs VALUES (800,?,?,0,?)",(book,cid,json.dumps({'original':True})))
        db.execute('DROP TABLE character_distinct')
        db.execute('DROP TABLE character_witness_decisions')
        db.execute('UPDATE character_schema SET version=9')
    with store.connection(path) as db:
        assert db.execute('SELECT version FROM character_schema').fetchone()[0]==10
        assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
    with sqlite3.connect(str(path)+'.before-characters-v10') as backup:
        assert backup.execute('SELECT version FROM character_schema').fetchone()[0]==9
    state=view(client,book,'A')
    response=client.post('/api/characters/shared/delete',query_string={**PAIR,'name':'A'},
                         json=dict(id='shared',collection=state['collection']))
    assert response.status_code==200
    with store.connection(path) as db:
        assert not db.execute('SELECT * FROM character_overlays').fetchall()
        assert {c['id'] for b in (book,other) for c in store.load_cards(db,b)}=={first,second}
        assert shared_glossary.load(db,scope)[0].target=='Рен'
        assert json.loads(db.execute('SELECT snapshot FROM character_runs').fetchone()[0])=={'original':True}


def test_verified_returning_cast_and_distinct_choice(project,monkeypatch):
    from test_character_catalog import submit, person, card
    from test_character_database import publish
    client,path=project
    manager(client,'create','Cycle')
    first=enroll(client,'Earlier book.')
    publish(client,first,create(client,first,'Marion Leigh',aliases=['Leigh']),'Cycle')
    second,before,after,report,_=submit(project,monkeypatch,'Marion Leigh sat. Marion Leigh smiled.',
        [person('Marion Leigh')],[card('p1',decision='merge',target='p2',proof=['s1','s2'])],shared='Cycle')
    assert report['merged']==1
    common=before['cards'][0]['id']
    local,=[c for c in after['cards'] if not c.get('inherited')]
    assert local['linked'] and local['sharedId']==common
    with store.connection(path) as db:
        source=store.book_row(db,second)['fingerprint']
    overview=client.get('/api/characters/overview',query_string={**PAIR,'shared':'Cycle','fingerprint':source}).json
    assert overview['cards']==overview['series']==1
    third=enroll(client,'Leigh enters. Marion Leigh leaves.')
    one=create(client,third,'Leigh')
    two=create(client,third,'Marion Leigh')
    url='/api/characters/books/'+third+'/preparation/'
    def page():
        return client.get(url+'cards?shared=Cycle').json
    def change(action,item):
        data=page()
        return client.post(url+'link?shared=Cycle',json=dict(revision=data['revision'],id=item,
            action=action,target=common,collection={'id':data['collection'],'revision':data['collectionRevision']}))
    assert len(page()['comparison']['conflicts'])==2
    assert change('distinct',one).status_code==200
    assert change('link',two).status_code==200
    assert change('link',one).status_code==409
    assert not page()['comparison']['conflicts']
    assert change('unlink',two).status_code==200
    assert all(not c.get('linked') for c in page()['cards'])
    with store.connection(path) as db:
        assert len(store.excluded_pairs(db,third))==2
        assert len(store.load_cards(db,second))==1


def test_individual_witness_not_whole_draft(project,monkeypatch):
    from test_character_catalog import submit, person, card, fact
    client,_=project
    text='Did Stevenson arrive? Winters asked. I approved his transfer. He left for his cabin.'
    people=[person('Stevenson',facts=[fact('He','s4')]),person('Winters','s2')]
    answer=card('p1','s4','He','masculine',proof=['s1','s2','s3','s4'],pronouns=['He','his'])
    answer['pronouns'].append(dict(at='s3',form='his'))
    book,_,after,_,post=submit(project,monkeypatch,text,people,[answer,card('p2','s2')])
    group,=after['groups']
    question,=group['questions']
    body=dict(decision='accept',proposal=group['id'],etag=group['etag'],job=after['job'],
              witness=question['witness'],collection=None,revision=after['revision'])
    assert post('/witness',body)['ok']
    root='/api/characters/books/'+book+'/preparation/'
    assert client.post(root+'witness',json=body).status_code==409
    page=client.get(root+'cards').json
    assert page['groups']==[]
    owner=next(c for c in page['cards'] if c['name']=='Stevenson')
    assert owner['facts']['pronouns']['value']=='he/his' and not owner['partial']
    assert owner['facts']['agreement']['author']=='verification'
    assert any(q['quote']=='I approved his transfer.' for q in owner['evidence'])


def test_atomic_comparison_stamps_and_permanent_terms(project):
    client,path=project
    manager(client,'create','Series')
    book=enroll(client)
    item=create(client,book,'Ren',facts={'pronouns':dict(value='her/she'),'number':dict(value='singular',scope='chapter')})
    base='/api/characters/books/'+book+'/preparation/'
    def page():
        return client.get(base+'cards?shared=Series').json
    def send(state):
        return client.post(base+'publish?shared=Series',json=dict(revision=state['revision'],stamp=state['publishStamp'],
            collection={'id':state['collection'],'revision':state['collectionRevision']}))
    before=page()
    with store.connection(path) as db:
        shared_glossary.store(db,('Series','en','ru'),[shared_glossary.GlossaryTerm('Ren','Рен')])
    assert send(before).status_code==409
    state=page()
    assert send(state).json==state['comparison']
    current=page()
    assert current['comparison']['unchanged']==1
    c=current['cards'][0]
    assert 'number' not in c['common']['facts']
    c['facts']['pronouns']['value']='she/her'
    assert client.post('/api/characters/books/'+book+'/save',json=dict(
        revision=current['revision'],id=item,card=c)).status_code==200
    assert page()['comparison']['unchanged']==1


def test_same_full_names_require_resolution_with_preview_parity(project,monkeypatch):
    from test_character_catalog import submit, person, card
    client,_=project
    manager(client,'create','Cycle')
    scope={**PAIR,'name':'Cycle'}
    for alias in ('Red','Blue'):
        state=client.get('/api/characters/shared',query_string=scope).json
        assert client.post('/api/characters/shared/create',query_string=scope,json=dict(
            collection=state['collection'],card=dict(name='Morgan North',aliases=[alias]))).status_code==200
    _,_,page,report,post=submit(project,monkeypatch,'Morgan North sat. Morgan North waved.',
        [person('Morgan North')],[card('p1',decision='merge',target='p2',proof=['s1','s2'])],shared='Cycle')
    assert all(c['inherited'] for c in page['cards'])
    assert report['merged']==0 and page['comparison']['skipped']==1
    assert post('/publish',dict(stamp=page['publishStamp'],revision=page['revision'],
        collection=dict(id=page['collection'],revision=page['collectionRevision'])))==page['comparison']


def test_four_cards_partial_series_and_repeated_publish(project,monkeypatch):
    from test_character_catalog import submit, person, card, fact
    client,_=project
    manager(client,'create','Black Fleet Trilogy')
    text='Did Stevenson arrive? Alyson Winters asked. I approved his transfer. He left for his cabin.'
    people=[person('Stevenson',facts=[fact('He','s4')]),person('Alyson Winters','s2')]
    answer=card('p1','s4','He','masculine',proof=['s1','s2','s3','s4'],pronouns=['He','his'])
    answer['pronouns'].append(dict(at='s3',form='his'))
    name='Black Fleet Trilogy'
    book,_,initial,_,post=submit(project,monkeypatch,text,people,[answer,card('p2','s2')],shared=name)
    assert len(initial['groups'])==1
    create(client,book,'Jackson Wolfe',aliases=['Wolfe','Captain'],facts={'pronouns':dict(value='he/his')})
    create(client,book,'Rauven',facts={'number':dict(value='singular')})
    def page():
        return client.get(f'/api/characters/books/{book}/preparation/cards',query_string={'shared':name}).json
    def publish(state):
        report=post('/publish',dict(stamp=state['publishStamp'],revision=state['revision'],
            collection=dict(id=state['collection'],revision=state['collectionRevision'])))
        assert report==state['comparison']
        return report
    assert publish(page())['added']==4
    state=page()
    assert len(state['cards'])==4 and all(c['linked'] for c in state['cards'])
    assert all('Captain' not in c['common']['aliases'] for c in state['cards'])
    assert publish(state)['unchanged']==4
    group,=state['groups']
    question,=group['questions']
    post('/witness',dict(decision='reject',proposal=group['id'],etag=group['etag'],job=state['job'],
                         witness=question['witness'],collection=dict(id=state['collection'],revision=state['collectionRevision']),
                         revision=state['revision']))
    result=page()
    assert not result['groups']
    stevenson=next(c for c in result['cards'] if c['name']=='Stevenson')
    assert stevenson['facts']['pronouns']['value']=='he/his' and not stevenson['partial']
