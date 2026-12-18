"""Book-scale identity cases. The source and model replies are synthetic."""
from collections import Counter
import json

import character_context as context
import character_card_review as review
import character_catalog as cast
import character_identity as identity
import character_store as store
from test_character_catalog import card, fact, form, person, submit
from test_character_database import character_project  # noqa:F401


class Empty:
    def execute(self, *_):
        return []


def ingest(catalog, seq, text, rows):
    packet = json.loads(catalog.prepare([text], 1, 0, len(text), [], [], 'en', 'ru').splitlines()[-1])
    payload = rows(packet) if callable(rows) else rows
    return catalog.consume(json.dumps(dict(people=payload)), 'en', seq)


def test_late_cast_after_thousands_of_new_and_repeated_same():
    catalog = identity.BookCatalog(Empty(), 'book', [])
    ingest(catalog, 0, 'Jackson Wolfe met Celesta Wright.', [person('Jackson Wolfe'), person('Celesta Wright')])
    for seq in range(1, 81):
        def repeat(data):
            ref = next(i for i, p in data['known'].items() if p['name']=='Jackson Wolfe')
            return [person('Jackson Wolfe', f's{k}', 'same' if k%3 else 'new', ref if k%3 else '')
                    for k in range(1, 31)]
        accepted, rejected = ingest(catalog, seq, 'Jackson Wolfe waited. '*30, repeat)
        assert not rejected and len(accepted)==30
    assert len(catalog.items)==2
    text = 'Celesta Wright’s ship arrived. Irene Wade opened the door.'
    data = json.loads(catalog.prepare([text],1,0,len(text),[],[],'en','ru').splitlines()[-1])
    assert list(data['known'].values())[0]['name']=='Celesta Wright'
    ingest(catalog,81,text,[person('Celesta Wright'),person('Irene Wade','s2')])
    assert Counter(p['name'] for p in catalog.items.values())==Counter(['Jackson Wolfe','Celesta Wright','Irene Wade'])


def test_mixed_crew_and_generic_titles_cannot_become_global(project,monkeypatch):
    text = 'Ed Rawls met Jackson Wolfe. Dole reported. The OPS officer nodded. The helmsman smiled.'
    wrong = [form('Jackson Wolfe'),form('Dole','s2')]
    people = [person('Ed Rawls',forms=wrong),person('Dole','s2'),
              person('OPS officer','s3'),person('helmsman','s4')]
    _,before,after,report,_ = submit(project,monkeypatch,text,people,
                                      [card('p1',forms=wrong),card('p2','s2')])
    assert len(before['groups'])==2
    ed=next(c for c in after['cards'] if c['name']=='Ed Rawls')
    assert not ed['aliases'] and not ed.get('scopedForms')
    assert report['projects']==2
    assert all(c['name'] not in ('helmsman','OPS officer') for c in after['cards'])


def test_independent_scopes_and_unavailable_sentence(project,monkeypatch):
    text = 'Celesta Wright said she would stay. Celesta waved.'
    result = card('p1','s1','she','feminine',forms=[form('Celesta','s2')],
                  proof=['s1','s99'],pronouns=['she'])
    result['pronouns'][0]['scope']='passage'
    _,_,page,report,_=submit(project,monkeypatch,text,[person('Celesta Wright')],[result])
    c,=page['cards']
    assert 'pronouns' not in c['facts'] and page['groups'][0]['questions'][0]['value']=='she'
    assert c['facts']['agreement']['scope']=='book'
    assert report['issues']['foreign_proof']==1
    snap=dict(cards=[c],rules=context.RULE_VERSION,canonical={},textHash=store.digest([text]))
    hints,_=context.Scenes(snap,[text],['Celesta waved.'],[0]).select(0,'Celesta waved.','','')
    assert 'feminine' in hints and 'pronouns' not in hints and 'Wright' not in hints


def test_full_book_resume_and_fragment_signatures(project,monkeypatch):
    import character_prepare_api as api
    import character_verification as verification
    from test_character_database import enroll
    from test_character_preparation import await_job
    client,path=project
    source=' '.join('Jackson Wolfe returned from the distant orbital weather station on day '+str(i)+'.' for i in range(500))
    book=enroll(client,source)
    route=f'/api/characters/books/{book}/preparation'
    calls=[]
    def mock(prompt):
        request=json.loads(prompt.splitlines()[-1])
        calls.append(request)
        if len(calls)==2:
            raise TimeoutError()
        return json.dumps(dict(people=[person('Jackson Wolfe',a) for a,line in request['sentences'].items()
                                       if 'Jackson Wolfe' in line]))
    monkeypatch.setattr(api,'provider',lambda *_: (dict(protocol=cast.PROTOCOL,provider='ollama',model='test'),mock))
    for state in ('interrupted','completed'):
        assert client.post(route+'/start',json={'collection':''}).status_code==200
        await_job(client,route,state)
    assert calls[1]==calls[2] and len(calls[1]['known'])==1
    with store.connection(path) as db:
        assert db.execute('select count(*) from character_units').fetchone()[0]==500
        p=verification.plan(db,book,None)
        assert p['count']==1 and len(p['packets'])>1
        assert all(len(review.prompt(batch))<=16000 for batch in p['packets'])
        parts=[]
        for batch in p['packets']:
            part,=batch
            data=review.Packet(batch).message['projects']['p1']
            a=data['anchors'][0]
            links=[dict(at=k,proof=[a,k],decision='same',reason='Continuation of this journey')
                   for k in data['check']]
            answers,issues=review.decode(dict(cards=[card('p1',a,links=links)]),batch)
            assert not issues
            parts.append((part,answers))
        project_id=parts[0][0]['project']
        root,answers=review.joined(parts)[0]
        assert len(root['base'])==500 and answers[project_id]['action']=='approve'
        parts[-1][1][project_id]['action']='reject'
        d=review.joined(parts)[0][1][project_id]
        assert d['action']=='defer' and d['reason']=='part_conflict'


def test_ambiguous_link_never_imports_second_owners_grammar(project,monkeypatch):
    text='Lee arrived. Lee said she had a question.'
    people=[person('Lee'),person('Lee','s2',facts=[fact('she','s2')])]
    decision=card('p1','s2','she','feminine',['she'],proof=['s1','s2'],
                  links=[dict(at='s2',decision='uncertain',reason='Two possible owners',proof=['s1','s2'])])
    _,before,after,report,post=submit(project,monkeypatch,text,people,[decision])
    assert len(before['groups'])==1 and report['partial']==1
    saved,=after['cards']
    assert saved['nameScoped'] and 'agreement' not in saved['facts'] and 'pronouns' not in saved['facts']
    g,=after['groups']
    item,=g['disputes']
    post('/witness',dict(job=after['job'],collection=None,proposal=g['id'],etag=g['etag'],
                         revision=after['revision'],witness=item['witness'],decision='reject'))
    assert report['complete']==report['deferred']==0


def test_epsen_disagreement_does_not_decide_by_majority(project,monkeypatch):
    def grammar(w,at,value):
        return [fact(w,at),dict(fact(w,at),field='agreement',value=value)]
    people=[person('Epsen',facts=grammar('her','s1','feminine')+grammar('his','s2','masculine'))]
    text='Epsen returned to her terminal. Epsen raised his voice.'
    _,_,page,report,_=submit(project,monkeypatch,text,people,[card('p1','s2','his','masculine',['his'])])
    c,=page['cards']
    assert report['approved']==1 and report['partial']==1
    assert set(c['facts'])=={'number'}
    assert 'conflict' in report['decisions'][0]['problems']


def test_three_surnames_can_merge_only_with_their_own_evidence():
    source='Mira Dale arrived. Dale continued walking. Dale stopped.'
    anchors=list(cast.sentences(source,1))
    other=dict(id='full',name='Mira Dale')
    p=dict(name='Dale',project='short',distinct=[],version=2,
           related=[dict(id='full',samples=[anchors[0]])],base=[anchors[1]])
    d=dict(anchors=anchors[1:],reason='Same walk')
    assert not review.mergeable(p,d,other,{})
    d['anchors']=anchors[:2]
    assert review.mergeable(p,d,other,{})
    members={i:({'facts':[]},{}) for i in ('short','second','full')}
    people={'short':dict(name='Dale',distinct=['second']),'second':dict(name='Dale'),'full':other}
    terminal={'short':'full','second':'full'}
    review.validate_groups(members,terminal,people,{})
    assert not terminal


def test_metadata_and_front_matter_are_not_global_actors():
    catalog=identity.BookCatalog(Empty(),'book',[])
    for ix,text in enumerate(['Edited by Monique Happy Editorial Services', 'Afterword\nOtto von Bismarck.']):
        ingest(catalog,ix,text,[person('Monique Happy' if not ix else 'Otto von Bismarck')])
    assert not catalog.items


def test_addressing_someone_is_not_an_alias():
    for text in ['Ed Rawls called Jackson Wolfe.',
                 'Ed Rawls met Ben, also known as Jackson Wolfe.',
                 'Ed Rawls never worked as Jackson Wolfe.']:
        assert not identity.bridge('Ed Rawls','Jackson Wolfe',[dict(quote=text)])
    assert identity.bridge('Raven','Clara Finch',[dict(quote='Clara Finch admitted she worked as Raven.')])
    assert identity.bridge('Aston Lynch','Pike',[dict(quote='Aston Lynch was just as real as Pike.')])
    assert identity.bridge('Ariadne','Red',[dict(quote='Ariadne was called Red.')])


def test_scoped_role_not_shared_across_watch_owners(project,monkeypatch):
    first='Dole took his seat as OPS officer.'
    last='Leigh took her seat as OPS officer.'
    whole=first+' '+last
    people=[person('Dole'),person('Leigh','s2')]
    responses=[card('p1','s1','his','masculine',['his'],[form('OPS officer','s1','role')]),
               card('p2','s2','her','feminine',['her'],[form('OPS officer','s2','role')])]
    _,_,after,_,_=submit(project,monkeypatch,whole,people,responses)
    assert all(not c['aliases'] for c in after['cards'])
    snap=dict(cards=after['cards'],rules=context.RULE_VERSION,canonical={},textHash=store.digest([whole]))
    scenes=context.Scenes(snap,[whole],['OPS officer','OPS officer'],[0,0])
    assert 'masculine' in scenes.select(0,'OPS officer','','')[0]
    assert 'feminine' in scenes.select(1,'OPS officer','','')[0]
    mixed=context.Scenes(snap,[whole],[whole],[0]).select(0,whole,'','')[0]
    assert 'OPS officer' not in mixed
