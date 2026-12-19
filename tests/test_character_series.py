"""Book/series invariants. All examples and model replies are synthetic."""
import json

import pytest

import character_context as context
import character_store as store
import shared_glossary
from test_character_database import PAIR, character_project, create, enroll, manager, view  # noqa: F401


@pytest.mark.parametrize('manual',[True,False])
def test_wolfe_from_cast_to_translation_and_next_book(project,monkeypatch,manual):
    from test_character_catalog import submit, person, card, fact, form
    import character_catalog as cast
    client,path=project
    series='Trilogy'
    manager(client,'create',series)
    chunks=['Jackson Wolfe waited.', 'Jackson Wolfe said he would stay.', 'Jackson Wolfe returned.',
            'Captain Wolfe called Alyson Winters.', 'Stevenson nodded.', 'Rauven listened.']
    raw=[fact('he','s2'),dict(fact('he','s2'),field='agreement',value='masculine'),
         dict(fact('Jackson Wolfe'),field='number',value='singular')]
    people=[person('Jackson Wolfe',facts=raw,forms=[form('Captain Wolfe','s4','title')]),
            person('Alyson Winters','s4'),person('Stevenson','s5'),person('Rauven','s6')]
    def accept(page,post):
        wolf=next(g for g in page['groups'] if g['name']=='Jackson Wolfe')
        assert all(f['scope']=='book' and 'spans' not in f for f in wolf['card']['facts'].values())
        post('/cards',dict(action='accept',items={wolf['id']:wolf['etag']},resolve=True,
                           job=page['job'],collection=page['collection'],card=wolf['card']))
    def answers(packet):
        out=[]
        for i,p in packet['projects'].items():
            if p['name']=='Jackson Wolfe':
                assert not manual
                out.append(card(i,'s2','he','masculine',['he'],[form('Captain Wolfe','s4','title')],proof=['s1','s2']))
            else:
                out.append(card(i,p['anchors'][0]))
        if manual:
            assert len(out)==3
            out.append(card('p4','s1',gender='feminine'))
        return out
    book,_,page,report,post=submit(project,monkeypatch,' '.join(chunks),people,answers,
                                  shared=series,before_review=accept if manual else None)
    assert 'per key in projects' in cast.VERIFY and 'Include ALL named persons' not in cast.VERIFY
    assert report['issues']==({'foreign_row':1} if manual else {})
    assert report['approved']==(3 if manual else 4) and report['unresolved']==0
    assert not page['groups'] and len(page['cards'])==4
    wolf=next(c for c in page['cards'] if c['name']=='Jackson Wolfe')
    expected={'agreement','pronouns','number'}
    assert set(wolf['facts'])==expected
    assert {q['field'] for q in wolf['evidence']} >= expected
    assert all(f['scope']=='book' and f['author']==('user' if manual else 'verification')
               for f in wolf['facts'].values())
    def check_translation(item,parts):
        with store.connection(path) as db:
            row=store.book_row(db,item)
            chapters=json.loads(row['chapters'])
            db.execute("INSERT INTO translations(id,filename,source_lang,target_lang,model,status) VALUES(301,'test','en','ru','local','in_progress')")
            snap=context.freeze(db,301,row['fingerprint'],'en','ru','Trial',chapters,(series,'en','ru'),[])
            scenes=context.Scenes(snap,chapters,parts,[0]*len(parts))
            for i,chunk in enumerate(parts):
                hint,refs=scenes.select(i,chunk,'','')
                assert 'masculine' in hint and 'singular' in hint and '"he"' in hint
                assert {k for ref in refs for _,k in ref['facts']}==expected
                assert 'Captain' not in hint
            db.rollback()
    check_translation(book,[chunks[0],'Jackson Wolfe said',chunks[2]])
    def update(state):
        result=post('/publish',dict(stamp=state['publishStamp'],revision=state['revision'],
                    collection=dict(id=state['collection'],revision=state['collectionRevision'])))
        assert result==state['comparison'] and not result['conflicts']
        return result
    assert update(page)['added']==4
    saved=client.get(f'/api/characters/books/{book}/preparation/cards',query_string={'shared':series}).json
    assert update(saved)['unchanged']==4
    shared=next(c['common'] for c in saved['cards'] if c['id']==wolf['id'])
    assert set(shared['facts'])==expected and 'Captain Wolfe' not in shared['aliases']
    sequel='Jackson Wolfe opened the door.'
    check_translation(enroll(client,sequel),[sequel])


@pytest.mark.parametrize('k',store.BOOK_GRAMMAR)
def test_fragment_grammar_rejected_but_local_evidence_preserved(project,k):
    client,_=project
    book=enroll(client)
    proof=dict(chapter=1,offset=8,quote='Ren')
    base='/api/characters/books/'+book+'/create'
    for f in [dict(value='x',spans=[proof]),dict(value='x',scope='chapter')]:
        response=client.post(base,json=dict(revision=view(client,book)['revision'],card=dict(name='Ren',facts={k:f})))
        assert response.status_code==400 and response.json['error_code']=='range'
    create(client,book,'Ren',facts={k:dict(value='x')},evidence=[dict(proof,field=k)])
    c,=view(client,book)['cards']
    assert c['facts'][k]['scope']=='book' and c['evidence']==[dict(proof,field=k)]
    assert not {'from','to','spans'} & c['facts'][k].keys()


def test_explicit_exception_and_muting_apply_across_book():
    chapters=['Vale arrived.','Vale stayed.']
    base=dict(name='Vale',aliases=[],evidence=[])
    shared=dict(base,id='S',parent='L',inherited=True,facts={'agreement':dict(value='masculine'),'pronouns':dict(value='he')})
    local=dict(base,id='L',facts={'agreement':dict(value='neutral')},common=shared)
    def hint(i):
        snap=dict(cards=[local,shared],rules=context.RULE_VERSION,canonical={},textHash=store.digest(chapters))
        return context.Scenes(snap,chapters,chapters,[0,1]).select(i,chapters[i],'','')[0]
    assert 'masculine' in hint(0)
    local['facts']['agreement']['override']=True
    assert 'pronouns' not in context.effective(local,2)
    for i in range(2):
        assert 'neutral' in hint(i) and 'pronouns' not in hint(i)
    local['muted']=['agreement','pronouns']
    assert not hint(1) and not context.effective(local,2)


def test_exchange_preserves_author_and_explicit_scope(project):
    client,path=project
    book=enroll(client)
    item=create(client,book,facts={'number':dict(value='singular',scope='book')})
    with store.connection(path) as db:
        db.execute("UPDATE character_cards SET body=json_set(body,'$.facts.number.author','verification') WHERE id=?",(item,))
    root='/api/characters/exchange/'
    packet=client.get(root+'export',query_string={'book':book}).json
    def preview():
        return client.post(root+'preview',query_string={'book':book},json={'packet':packet}).json['changes'][0]
    assert packet['version']==2 and preview()['state']=='same'
    packet['cards'][0]['facts']['number']['value']='plural'
    assert preview()['after']['facts']['number']['author']=='import'


def test_delete_preserves_book_terms_and_snapshots(project):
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
        assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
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
    assert group['optionalOnly'] and not group['questions']
    question,=group['extraProofs']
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
    item=create(client,book,'Ren',facts={'pronouns':dict(value='her/she'),'number':dict(value='singular',scope='book')})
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
    assert c['common']['facts']['number']['value']=='singular'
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
    assert group['optionalOnly'] and not group['questions']
    question,=group['extraProofs']
    post('/witness',dict(decision='reject',proposal=group['id'],etag=group['etag'],job=state['job'],
                         witness=question['witness'],collection=dict(id=state['collection'],revision=state['collectionRevision']),
                         revision=state['revision']))
    result=page()
    assert not result['groups']
    stevenson=next(c for c in result['cards'] if c['name']=='Stevenson')
    assert stevenson['facts']['pronouns']['value']=='he/his' and not stevenson['partial']
