"""Card-level acceptance through the real routes. No network, books or credentials required."""
import io
import json
import sqlite3

import pytest
import requests

import character_catalog as cast
import character_context as context
import character_store as store
import translator
from test_character_database import PAIR, character_project, create, enroll, manager, publish, view  # noqa:F401
from test_character_preparation import await_job
from test_shared_glossary_pipeline import ModelTransport, events


def form(name, at='s1',kind='name'):
    return dict(form=name,kind=kind,at=at)


def person(name,at='s1',relation='new',ref='',facts=(),forms=()):
    return dict(name=name,reference=ref,relation=relation,forms=[form(name,at),*forms],facts=list(facts))


def fact(word,at='s1',scope='book'):
    return dict(field='pronouns',value=word,mention=word,at=at,scope=scope)


def card(i,at='s1',word='',gender='unknown',pronouns=(),forms=(),scope='book',**overrides):
    data=dict(id=i,decision='approve',target='',proof=[at],forms=list(forms),number='singular',
              agreement=gender,witness=word,at=at,scope=scope,pronouns=[dict(form=v,at=at) for v in pronouns],reason='')
    return {**data,**overrides}


def submit(project,mp,source,people,answers,local=(True,True),shared='',book=None,before_review=None):
    client,path=project
    book=book or enroll(client,source)
    cid=(view(client,book,shared)['collection'] or {}).get('id','')
    route=f'/api/characters/books/{book}/preparation'
    calls=[]
    def request(session,method,url,**kwargs):
        data=kwargs['json']
        def response(value):
            r=requests.Response()
            r.status_code=200
            r._content=json.dumps(value).encode()
            return r
        local_call=url.startswith('http://localhost:11434/')
        if local_call:
            assert not session.trust_env and not kwargs['allow_redirects']
            if url.endswith('/show'):
                return response({'details':{'family':'fixture'}})
            prompt=data['prompt']
        else:
            assert url=='https://fixture.invalid/v1/chat/completions'
            prompt=data['messages'][-1]['content']
        extracting=prompt.startswith('Build the cast')
        assert local_call==local[0 if extracting else 1]
        assert data['model']==('cast-model' if extracting else 'audit-model')
        calls.append(extracting)
        packet=json.loads(prompt.split('\n')[-1])
        values=people if extracting else answers
        body=values if isinstance(values,str) else json.dumps(
            {'people' if extracting else 'cards':values(packet) if callable(values) else values})
        if local_call:
            return response(dict(done=True,response=body,prompt_eval_count=50,eval_count=20))
        return response({'choices':[{'message':{'content':body},'finish_reason':'stop'}],
                         'usage':{'prompt_tokens':50,'completion_tokens':20}})
    def post(suffix,body):
        r=client.post(route+suffix,json=body,query_string={'shared':shared})
        assert r.status_code==200,r.json
        return r.json
    external=dict(baseUrl='https://fixture.invalid/v1',confirmExternal=True)
    config={} if local[0] else dict(external,format='chat_completions',key='fixture-credential')
    verify={} if local[1] else dict(external,apiFormat='chat_completions',apiKey='fixture-credential')
    verify.update(provider='ollama' if local[1] else 'custom',model='audit-model')
    with mp.context() as m:
        m.setattr(requests.Session,'request',request)
        post('/start',dict(config,provider='ollama' if local[0] else 'custom_api',collection=cid,model='cast-model'))
        await_job(client,route+('?shared='+shared if shared else ''),'completed')
        before=client.get(route+'/cards',query_string={'shared':shared}).json
        if before_review:
            before_review(before,post)
        plan=post('/verification/preview',verify)
        assert plan['requests']==1,plan
        r=post('/verification/start',dict(verify,collection=cid,stamp=plan['stamp']))
        record=finish_any(path,r['job'])
    assert calls==[True,False]
    after=client.get(route+'/cards',query_string={'shared':shared}).json
    return book,before,after,record,post


def finish_any(path,job):
    import time
    for _ in range(120):
        with sqlite3.connect(path) as db:
            state=db.execute('SELECT state,report FROM character_verifications WHERE id=?',(job,)).fetchone()
        if state and state[0] in ('completed','completed_with_issues'):
            return json.loads(state[1])
        if state and state[0]=='interrupted':
            break
        time.sleep(.025)
    pytest.fail('verification did not commit '+str(state)[:80])


@pytest.mark.parametrize('limited',['chapter','passage'])
def test_stable_late_grammar_does_not_lift_a_pronoun_limit(limited):
    import character_card_review as review
    chapters=['Robin arrived.', 'Robin said she would stay.', 'Robin returned.']
    anchor=dict(chapter=2,offset=0,quote=chapters[1])
    facts=[dict(field=k,value=v,mention=w,anchor=anchor,scope=limited if k=='pronouns' else 'book')
           for k,v,w in [('pronouns','she','she'),('agreement','feminine','she'),('number','singular','Robin')]]
    p=dict(name='Robin',source='en',forms=[],facts=facts,evidence=[anchor],passages=[anchor])
    manual,_=cast.projected(p,dict(sourceLanguage='en',chapterCount=3),{'robin':{'r'}},'r')
    auto=dict(name='Robin',aliases=[],facts={},evidence=[])
    issues=set()
    review.apply_grammar(p,[dict(f,scope='book') for f in facts],p,[],auto,issues,3,verified=True)
    assert 'evidence' in issues
    for saved in [manual,auto]:
        assert 'pronouns' not in saved['facts']
        assert all(not store.restricted(saved['facts'][k],3) for k in ('agreement','number'))
        snap=dict(cards=[dict(saved,id='r',parent=None)],rules=context.RULE_VERSION,canonical={},
                  textHash=store.digest(chapters))
        scenes=context.Scenes(snap,chapters,chapters,[0,1,2])
        for i,chunk in enumerate(chapters):
            hint=scenes.select(i,chunk,'','')[0]
            assert 'feminine' in hint and 'singular' in hint
            assert '"she"' not in hint
    other=dict(chapter=3,offset=0,quote='Robin said she would leave.')
    unresolved=dict(facts={},evidence=[])
    review.apply_grammar(p,[dict(facts[0],anchor=other,scope='book')],p,[],unresolved,issues,3,verified=True)
    assert 'evidence' in issues and 'pronouns' not in unresolved['facts']


def test_manual_draft_excludes_rival_witness(project,monkeypatch):
    text='Paul Lane watched Zoe as she signed.'
    people=[person('Paul Lane',facts=[fact('she'),dict(fact('she'),field='agreement',value='feminine'),
                                      dict(fact('Paul Lane'),field='number',value='singular')]),person('Zoe')]
    _,before,_,_,_=submit(project,monkeypatch,text,people,[card('p1'),card('p2')])
    paul=next(g for g in before['groups'] if g['name']=='Paul Lane')
    assert 'evidence' in paul['issues'] and set(paul['card']['facts'])=={'number'}


@pytest.mark.parametrize('local',[(True,True),(True,False),(False,True),(False,False)])
def test_roles_identity_and_translation(project,monkeypatch,tmp_path,local):
    text='Mira Dale signed her name as she stood up. Mira opened the gate.'
    extracted=[person('Mira Dale',facts=[fact('she'),fact('her')]),person('Mira','s2'),person('he'),person('Captain')]
    def verify(packet):
        assert len(packet['projects'])==2
        assert packet['projects']['p1']['hints']==['Mira','Dale']
        return [card('p1','s1','she','feminine',['she','her'],[form('Mira','s2')]),
                card('p2','s2',decision='merge',target='p1',proof=['s1','s2'],reason='Continued action')]
    book,before,after,report,post=submit(project,monkeypatch,text,extracted,verify,local)
    assert len(before['groups'])==2 and report['merged']==1 and not after['groups']
    c,=after['cards']
    assert c['facts']['pronouns']['value']=='she/her'
    assert 'feminine' in c['facts']['agreement']['value'] and 'identity' not in c['facts']
    assert 'Mira' in c['aliases']
    if local!=(True,True):
        return
    client,path=project
    transport=ModelTransport()
    monkeypatch.setattr(translator,'cache',translator.TranslationCache(str(tmp_path/'cache.db')))
    monkeypatch.setattr(requests.Session,'request',lambda _,*args,**kw:transport.request(*args,**kw))
    import hashlib
    fingerprint=hashlib.sha256(text.encode()).hexdigest()
    token=client.get('/api/characters/selection',query_string={**PAIR,'fingerprint':fingerprint}).json['token']
    r=client.post('/translate',data={**PAIR,'model':'stub','genre':'fiction',
        'file':(io.BytesIO(text.encode()),'test.txt'),'useCharacters':'true','characterSelection':token})
    assert events(r)[-1]['status']=='stage1_completed'
    assert 'feminine' in transport.prompts[0][1] and 'she/her' in transport.prompts[0][1]


def test_equal_labels_and_undo(project,monkeypatch):
    text='Reed Vale opened his notebook. Reed Vale closed it as he felt the cold wind around him.'
    people=[person('Reed Vale'),person('Reed Vale','s2','uncertain')]
    answers=[card('p1','s2','he','masculine',['he','him']),
             card('p2','s1',pronouns=['his'],decision='merge',target='p1',proof=['s1','s2'],reason='Same notebook')]
    book,before,after,report,post=submit(project,monkeypatch,text,people,answers)
    assert report['merged']==1 and len(after['cards'])==1 and not after['groups']
    forms=after['cards'][0]['facts']['pronouns']
    assert forms['value']=='he/him/his' and forms['scope']=='book' and 'spans' not in forms
    post('/verification/undo',{'job':after['reports'][0]['id']})
    assert not view(project[0],book)['cards']


def test_contextual_decoys_and_namesakes(project,monkeypatch):
    text=('Paul Lane watched his sister Zoe as she signed her own name. '
          'Mira Dale stayed inside the house. A different Dale waited outside in the rain. '
          'Lee Park spoke to the guards. Another Lee Park spoke to the clerk. '
          'Arthur Dale was a stranger.')
    people=[person('Paul Lane'),person('Mira Dale','s2'),person('Dale','s3'),person('Lee Park','s4'),
            person('Lee Park','s5','distinct'),person('Arthur Dale','s6')]
    answers=[card('p1','s1','she','feminine',['she']),card('p2','s2'),
             card('p3','s3',decision='merge',target='p2',proof=['s2','s3'],reason='Surname'),
             card('p4','s4'),card('p5','s5'),card('p6','s6')]
    _,_,after,report,_=submit(project,monkeypatch,text,people,answers)
    assert report['merged']==0
    assert len([c for c in after['cards'] if c['name']=='Lee Park' and c['nameScoped']])==2
    paul=next(c for c in after['cards'] if c['name']=='Paul Lane')
    assert set(paul['facts'])=={'number'} and paul['partial']
    assert all('Dale' not in c['aliases'] for c in after['cards'])
    assert {g['name'] for g in after['groups']}=={'Paul Lane','Dale'}


def test_book_grammar_hides_late_identity_and_keeps_canon(project,monkeypatch):
    client,path=project
    manager(client,'create','Cycle')
    other=enroll(client,'Other book.')
    publish(client,other,create(client,other,'Clara Finch',facts={'number':{'value':'singular'}}),'Cycle')
    text='Raven arrived. Clara Finch admitted she worked as Raven.'
    book=enroll(client,text)
    before=view(client,book,'Cycle')['cards']
    owner=before[0]['id']
    people=[person('Clara Finch','s2',forms=[form('Raven','s1','callsign')])]
    answers=[card('p1','s2','she','feminine',['she'],[form('Raven','s1','callsign')],
                  decision='merge',target='p2',proof=['s1','s2'],reason='Same named alias')]
    _,_,_,_,_=submit(project,monkeypatch,text,people,answers,shared='Cycle',book=book)
    with store.connection(path) as db:
        item=store.book_row(db,book)
        db.execute("INSERT INTO translations(id,filename,source_lang,target_lang,model,status) VALUES(301,'test','en','ru','local','in_progress')")
        snap=context.freeze(db,301,item['fingerprint'],'en','ru','Trial',[text],('Cycle','en','ru'),[])
        first='Raven arrived.'
        hint=context.Scenes(snap,[text],[first],[0]).select(0,first,'','')[0]
        assert 'feminine' in hint and 'Clara' not in hint and 'Finch' not in hint
        assert 'agreement' not in next(c for c in store.shared_cards(db,snap['collection']['id']) if c['id']==owner)['facts']
        assert store.load_cards(db,book)[0]['name']=='Clara Finch'
        assert context.resume_snapshot(db,301)==snap


def test_repetition_is_bounded_and_late_people_survive():
    class Empty:
        def execute(self,*_):return []
    source=('Mira Dale closed her book. '*4000)+'A new guest arrived. Irene Wade opened the door.'
    c=cast.Catalog(Empty(),'job',[])
    for ch,left,right in cast.ranges([source]):
        c.prepare([source],ch,left,right,[],[],'en','ru')
        ref=next(iter(c.refs),'')
        observations=[fact('her',i) for i,a in c.lines.items() if 'Mira Dale' in a['quote']]
        people=[person('Mira Dale',relation='same' if ref else 'new',ref=ref,facts=observations)] if observations else []
        if 'Irene Wade' in source[left:right]:
            people.append(person('Irene Wade',next(k for k,a in c.lines.items() if 'Irene Wade' in a['quote'])))
        c.consume(json.dumps(dict(people=people)),'en')
    assert [p['name'] for p in c.items.values()]==['Mira Dale','Irene Wade']
    assert len(next(iter(c.items.values()))['facts'])==2


def test_lone_surname_cannot_override_distinct_evidence(project,monkeypatch):
    text='Mira Dale stayed inside the house. A different Dale waited outside in the rain.'
    people=[person('Mira Dale'),person('Dale','s2')]
    answers=[card('p1'),card('p2','s2',decision='merge',target='p1',proof=['s1','s2'],reason='Dale')]
    _,_,after,report,_=submit(project,monkeypatch,text,people,answers)
    assert report['merged']==0 and report['unresolved']==1
    assert [g['name'] for g in after['groups']]==['Dale'] and not after['cards'][0]['aliases']


def test_agreement_has_an_independent_witness(project,monkeypatch):
    text=('Did Morgan leave? Ivy asked. I approved his transfer. He left.')
    people=[person('Morgan'),person('Ivy','s2')]
    answers=[card('p1','s3','his','masculine',proof=['s1'],
                  pronouns=['his']),card('p2','s2')]
    answers[0]['pronouns'].append(dict(form='He',at='s4'))
    _,_,after,report,_=submit(project,monkeypatch,text,people,answers)
    owner=next(p for p in after['cards'] if p['name']=='Morgan')
    assert report['unresolved']==1 and owner['facts']['pronouns']['value']=='he'
    assert 'masculine' in owner['facts']['agreement']['value']
    assert [e['quote'] for e in owner['evidence'] if e['field']=='agreement']==['He left.']
    question,=after['groups'][0]['questions']
    assert question['value']=='his' and question['quote']=='I approved his transfer.'


def test_broken_review_is_recoverable(project,monkeypatch):
    _,_,after,report,post=submit(project,monkeypatch,'Tara Finch left.',[person('Tara Finch')],'broken')
    assert report['unresolved']==1 and not after['cards'] and report['issues']['response_json']
    assert post('/verification/preview',dict(provider='ollama',model='audit-model'))['requests']==1


def test_new_rank_and_new_fact_survive_long_repetition():
    class Empty:
        def execute(self,*_):return []
    c=cast.Catalog(Empty(),'job',[])
    chapters=['Captain Lane stood.']*30+['Admiral Lane left.','He was early.']
    for ch,left,right in cast.ranges(chapters):
        c.prepare(chapters,ch,left,right,[],[],'en','ru')
        ref=next(iter(c.refs),'')
        if ch==len(chapters):
            entry=dict(name='Lane',reference=ref,relation='same',forms=[],facts=[fact('he')])
        else:
            title=chapters[ch-1].split()[0]
            entry=person('Lane',relation='same' if ref else 'new',ref=ref,
                         forms=[form(title,kind='title'),form(title+' Lane',kind='title')])
        _,invalid=c.consume(json.dumps(dict(people=[entry])),'en')
        assert not invalid
    owner,=c.items.values()
    assert [f['form'] for f in owner['forms']]==['Lane','Captain','Captain Lane','Admiral','Admiral Lane']
    assert owner['facts'][0]['anchor']['chapter']==32


def test_manual_edits_and_jobs_stay_intact_in_previous_beta(project,monkeypatch):
    client,path=project
    book,_,after,_,_=submit(project,monkeypatch,'Alice came. Tony left.',
                             [person('Alice'),person('Tony','s2')],[card('p1'),card('p2','s2')])
    with store.connection(path) as db:
        db.execute("UPDATE character_cards SET body=json_set(body,'$.aliases',json_array('Al')) WHERE id=?",
                   (next(c['id'] for c in after['cards'] if c['name']=='Alice'),))
        db.execute("UPDATE character_schema SET version=8")
    response=client.get(f'/api/characters/books/{book}/preparation/cards')
    assert response.status_code==503 and response.json['error_code']=='schema'
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT json_extract(body,'$.aliases[0]') FROM character_cards WHERE json_extract(body,'$.name')='Alice'").fetchone()==('Al',)
        assert db.execute('SELECT count(*) FROM character_verifications').fetchone()==(1,)
        assert db.execute('SELECT count(*) FROM character_cards').fetchone()[0]==2
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'


def test_cloud_backed_model_is_refused(monkeypatch):
    import character_verify_api
    def request(session,method,url,**options):
        assert url.endswith('/api/show') and not session.trust_env and not options['allow_redirects']
        result=requests.Response()
        result.status_code=200
        result._content=b'{"remote_model":"fixture"}'
        return result
    monkeypatch.setattr(requests.Session,'request',request)
    _,review=character_verify_api.provider(dict(provider='ollama',model='local-tag'),None)
    with pytest.raises(store.CharacterError,match='provider'):
        review('Review these proposed cards')


def test_independent_character_models_in_edge(project,tmp_path):
    from test_character_editor import exercise_page
    html="""<meta charset=utf-8><iframe src="/"></iframe><script>
    const frame=document.querySelector('iframe');
    async function check(){
        const w=frame.contentWindow,d=frame.contentDocument, get=id=>d.getElementById(id);
        const choose=(id,value)=>{const s=get(id);s.value=value;s.dispatchEvent(new Event('change'));};
        const options=get('generalInstructModel');
        options.replaceChildren(new Option('A','test-a'),new Option('B','test-b'),new Option('C','test:cloud'));
        options.dispatchEvent(new Event('change'));
        if([...get('characterReviewerLocal').options].some(o=>o.value.includes(':cloud')))throw Error('Cloud tag');
        choose('characterExtractor','ollama');choose('characterExtractorLocal','test-a');
        choose('characterReviewer','ollama');choose('characterReviewerLocal','test-b');
        if(w.characterPreparationModel('')!=='test-a' || w.characterVerificationSettings().model!=='test-b')
            throw Error('Independent local settings');
        choose('characterExtractor','api');
        if(w.characterVerificationSettings().provider!=='ollama')throw Error('Review changed with preparation');
        choose('characterReviewer','api');choose('characterExtractor','ollama');choose('characterExtractorLocal','test-b');
        if(w.characterVerificationSettings().provider==='ollama' || w.characterPreparationModel('')!=='test-b')
            throw Error('Independent external settings');
        options.replaceChildren();options.dispatchEvent(new Event('change'));
        let blocked=false;
        try {w.characterPreparationModel('');} catch(e) {blocked=true;}
        if(!blocked || get('characterExtractor').value!=='ollama' ||
           get('characterExtractorLocal').value!=='test-b')throw Error('Offline model changed to API');
    }
    frame.onload=()=>check().then(()=>fetch('/result',{method:'POST',body:'ok'}))
        .catch(e=>fetch('/result',{method:'POST',body:String(e)}));
    </script>"""
    exercise_page(html,tmp_path)


def test_conflicting_merge_cannot_attach_alias_to_series(project,monkeypatch):
    client,_=project
    manager(client,'create','Cycle')
    origin=enroll(client,'Prior book.')
    publish(client,origin,create(client,origin,'Arden Vale',facts={'number':{'value':'singular'}}),'Cycle')
    text='Arden Vale returned. Arden Vale marched as a unit called Red.'
    people=[person('Arden Vale')]
    answers=[card('p1',decision='merge',target='p2',proof=['s1','s2'],number='collective',
                  forms=[form('Red','s2','callsign')],reason='Identical names')]
    _,_,after,report,_=submit(project,monkeypatch,text,people,answers,shared='Cycle')
    assert report['merged']==0 and report['unresolved']==1
    original,=after['cards']
    assert original['inherited'] and original['facts']['number']['value']=='singular'
    assert not original.get('scopedForms')
