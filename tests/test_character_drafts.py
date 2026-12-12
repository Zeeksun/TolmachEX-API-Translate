"""Semantic extraction and explicit review, using synthetic source and recorded responses."""
import json
import threading

import character_prepare_api as api
import character_store as store
from test_character_database import character_project, enroll, create, manager, publish, view  # noqa: F401
from test_character_preparation import await_job


def fact(field,mention,value,quote,scope='book'):
    return dict(field=field,mention=mention,value=value,quote=quote,offset=None,basis='direct',scope=scope)


def entity(name,facts,kind='name',relation='new',ref=''):
    return dict(name=name,kind=kind,relation=relation,reference=ref,facts=facts)


def test_distant_identity_role_source_canon_and_atomic_approval(project,monkeypatch):
    client,path=project
    intro='Nora Vale signed as Copper. Nora Vale was the Captain.'
    end='Copper spoke. Nora Vale was a woman.'
    book=enroll(client,intro+' '+('Clouds drifted. '*245)+end)
    calls=[]
    def generate(prompt):
        data=json.loads(prompt.split('\n')[-1])
        text=data['passage']
        calls.append(text)
        rows=[]
        if intro in text:
            rows=[entity('Nora Vale',[fact('alias','Copper','Copper','Nora Vale signed as Copper.'),
                        fact('role','Captain','Captain','Nora Vale was the Captain.','passage')])]
        if end in text:
            identity=next(c for c in data['identities'] if c['name']=='Nora Vale')
            rows=[entity('Nora Vale',[fact('agreement','Nora Vale','feminine','Nora Vale was a woman.')],relation='same',ref=identity['id']),
                  entity('Copper',[fact('mention','Copper','','fabricated citation')])]
        return api.Reply(json.dumps({'entities':rows}),{'input_tokens':12,'output_tokens':7})
    monkeypatch.setattr(api,'provider',lambda *_:({'model':'mock','provider':'ollama'},generate))
    url=f'/api/characters/books/{book}/preparation'
    run=client.post(url+'/start',json={'collection':''}).json['job']
    state=await_job(client,url,'completed')
    assert state['counts']['invalid']==2
    group,=client.get(url+'/cards').json['groups']
    assert group['issues']==[] and group['card']['aliases']==['Copper'] and group['card']['scopedForms'][0]['form']=='Captain'
    assert len(group['card']['evidence'])==3 and len(calls)==len(state['packets'])
    body=dict(action='accept',items={group['id']:group['etag']},collection='',job=run)
    assert client.post(url+'/cards',json={**body,'items':{group['id']:'old'}}).status_code==409
    edited={**group['card'],'aliases':[*group['card']['aliases'],'User spelling']}
    assert client.post(url+'/cards',json={**body,'action':'edit','card':edited}).status_code==200
    updated,=client.get(url+'/cards').json['groups']
    assert updated['id']==group['id'] and updated['etag']!=group['etag'] and not view(client,book)['cards']
    assert client.post(url+'/cards',json=body).status_code==409
    body['items'][group['id']]=updated['etag']
    assert client.post(url+'/cards',json=body).status_code==200
    assert client.post(url+'/cards',json=body).status_code==409
    card,=view(client,book)['cards']
    assert card['facts']['agreement']['value'].startswith('Use feminine')
    assert card['id']==group['id'] and 'User spelling' in card['aliases']
    assert client.post(url+'/start',json={'collection':''}).json['job']==run
    assert len(calls)==len(state['packets'])
    with store.connection(path) as db:
        assert db.execute('SELECT input_tokens FROM character_activity').fetchone()[0]==len(calls)*12
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'


def test_namesakes_advice_and_shared_book_overlay(project,monkeypatch):
    client,path=project
    manager(client,'create','A');manager(client,'create','B')
    old=enroll(client,'Other book.')
    for name in ('Nora Vale','Ben Vale'):
        publish(client,old,create(client,old,name),'A')
    source='Nora Vale signed as Copper. Vale walked. Captain spoke.'
    book=enroll(client,source)
    cid=view(client,book,'A')['collection']['id']
    base=f'/api/characters/books/{book}/preparation'
    calls=[]
    def generate(prompt):
        calls.append(prompt)
        data=json.loads(prompt.split('\n')[-1])
        if 'choices' in data:
            return json.dumps(dict(reason='Insufficient evidence.',target='',quotes=['Vale walked.']))
        ref=next(k['id'] for k in data['identities'] if k['name']=='Nora Vale')
        return json.dumps({'entities':[entity('Nora Vale',[fact('alias','Copper','Copper','Nora Vale signed as Copper.')],relation='same',ref=ref),
            entity('Vale',[fact('mention','Vale','','Vale walked.')],'surname','uncertain'),
            entity('Captain',[fact('mention','Captain','','Captain spoke.')])]})
    monkeypatch.setattr(api,'provider',lambda *_:({'model':'mock','provider':'ollama'},generate))
    def post(suffix,body):
        return client.post(base+suffix+'?shared=A',json=body)
    run=post('/start',{'collection':cid}).json['job'];await_job(client,base+'?shared=A','completed')
    def groups():return client.get(base+'/cards?shared=A').json['groups']
    ready,=[g for g in groups() if not g['issues']]
    disputed=next(g for g in groups() if g['name']=='Vale')
    assert len(disputed['choices'])==2 and len(calls)==1
    common=dict(job=run,collection=cid)
    assert post('/cards',{**common,'action':'accept','items':{g['id']:g['etag'] for g in groups()}}).status_code==409
    advice={**common,'etag':disputed['etag']}
    for _ in range(2):
        assert post('/advice',advice).json['advice']['target']==''
    assert len(calls)==2
    assert post('/cards',{**common,'action':'accept','items':{ready['id']:ready['etag']}}).status_code==200
    remaining=groups()
    assert len(remaining)==2 and all('ambiguous' in g['issues'] for g in remaining)
    assert next(g for g in remaining if g['name']=='Vale')['advice']
    local,=view(client,book,'B')['cards']
    assert local['aliases']==['Copper'] and not local.get('inherited')
    collection=client.get('/api/characters/shared?name=A&sourceLanguage=en&targetLanguage=ru').json['cards']
    assert len(collection)==2 and not any('Copper' in c['aliases'] for c in collection)
    assert client.get(base+'/cards?shared=B').json['groups']==[]
    rank=next(g for g in remaining if g['name']=='Captain')
    assert rank['card']['nameScoped'] and rank['card']['scopedForms'][0]['scope']=='passage'
    assert post('/cards',{**common,'action':'accept','items':{rank['id']:rank['etag']},'resolve':True}).status_code==200
    chosen=next(c for c in view(client,book,'A')['cards'] if c['id']==rank['id'])
    assert chosen['nameScoped']
    from character_context import Scenes, RULE_VERSION
    chapters=[source, 'Another Captain returned.']
    chosen['facts']={'number':{'value':'singular','from':1,'to':2}}
    snapshot=dict(cards=[chosen],rules=RULE_VERSION,canonical={},textHash=store.digest(chapters))
    scenes=Scenes(snapshot,chapters,chapters,[0,1])
    assert 'Captain' in scenes.select(0,source,'','')[0]
    assert not scenes.select(1,chapters[1],'','')[0]
    # Two indistinguishable bare mentions in one translator request cannot share a hint.
    repeated=source+' Another Captain returned.'
    scenes=Scenes({**snapshot,'textHash':store.digest([repeated])},[repeated],[repeated],[0])
    assert not scenes.select(0,repeated,'','')[0]


def test_preparations_share_one_installation_reservation(project,monkeypatch):
    from glossary_progress import GlossaryProgress
    client,path=project
    started,release=threading.Event(),threading.Event()
    a,b=[enroll(client,s) for s in ('One.','Two.')]
    def generate(_):
        started.set();assert release.wait(5)
        return '{"entities":[]}'
    monkeypatch.setattr(api,'provider',lambda *_:({'model':'mock','provider':'ollama'},generate))
    def url(book):return f'/api/characters/books/{book}/preparation'
    try:
        assert client.post(url(a)+'/start',json={'collection':''}).status_code==200 and started.wait(3)
        assert client.post(url(b)+'/start',json={'collection':''}).json['error_code']=='busy'
        # Term preparation uses this same OS reservation, including across launches.
        guard=GlossaryProgress(path,'book-preparation','',0)
        import pytest
        from glossary_progress import ProgressError
        with pytest.raises(ProgressError):guard.claim()
    finally:release.set()
    await_job(client,url(a),'completed')

def test_review_ready_cards_in_responsive_home(project,tmp_path,monkeypatch):
    from test_character_editor import exercise_page
    client,_=project
    source='Ada Wynn signed as Sable.'
    def generate(_):
        row=entity('Ada Wynn',[fact('alias','Sable','Sable',source)])
        return json.dumps({'entities':[row]})
    monkeypatch.setattr(api,'provider',lambda *_:({'model':'mock','provider':'ollama'},generate))
    book=enroll(client,source)
    base=f'/api/characters/books/{book}/preparation'
    assert client.post(base+'/start',json={'collection':''}).status_code==200
    await_job(client,base,'completed')
    html="""<meta charset=utf-8><iframe src="/"></iframe><script>
    const frame=document.querySelector('iframe');
    async function run(){
      const w=frame.contentWindow,d=frame.contentDocument,by=id=>d.getElementById(id);
      const wait=async(f)=>{for(let n=0;n<160;n++){if(f())return;await new Promise(r=>setTimeout(r,40));}throw Error('Missing '+f);};
      const dt=new DataTransfer();dt.items.add(new File(['Ada Wynn signed as Sable.'],'demo.txt'));
      by('targetLanguage').value='ru';by('targetLanguage').dispatchEvent(new Event('change'));
      by('fileInput').files=dt.files;by('fileInput').dispatchEvent(new Event('change'));
      by('glossaryOptionsBtn').click();
      await wait(()=>by('bookCardList').querySelector('button') && !by('useCharacterCards').disabled);
      if (!by('characterWorkspace').inert)throw Error('Off-mode actions');
      by('useCharacterCards').click();
      await wait(()=>!by('characterWorkspace').inert && !by('acceptBookCards').disabled);
      for(const lc of ['ar','ru','en']){
        await w.i18n.setLocale(lc);
        for(const [width,cols] of [[1450,3],[915,2],[450,1]]){
          frame.width=width;
          d.body.style.zoom=width===915?'125%':'100%';
          await new Promise(r=>setTimeout(r,50));
          const grid=d.querySelector('#glossaryPanel .more-panel');
          const header=grid.querySelector('.glossary-shared');
          if(width>=915 && header.offsetHeight>by('sharedGlossaryName').offsetHeight+36)throw Error('Expanded selector');
          if(!by('prepareCharacters').closest('h3') || !by('prepareBtn').closest('h3'))throw Error('Header actions');
          const styles=['borderTopWidth','borderRadius','paddingInlineStart','fontSize','backgroundColor'];
          if(styles.some(k=>w.getComputedStyle(by('compareBookCards'))[k]!==w.getComputedStyle(by('updateSharedGlossaryBtn'))[k]))throw Error('Footer style');
          if(w.getComputedStyle(grid).gridTemplateColumns.split(' ').length!==cols || grid.scrollWidth>grid.clientWidth+2)
            throw Error(lc+' layout '+width);
        }
      }
      by('bookCardList').querySelector('button').click();
      if(!by('bookCardDialog').open || !by('bookCardDetail').textContent.includes('Ada Wynn signed as Sable.'))throw Error('Evidence');
      by('closeBookCard').click();by('acceptBookCards').click();
      by('bookCardActions').querySelector('button').click();
      await wait(()=>!by('bookCardDialog').open && by('acceptBookCards').disabled);
      by('useCharacterCards').click();
      if(by('useCharacterCards').checked || !by('characterWorkspace').inert || !by('bookCardList').textContent.includes('Ada Wynn'))throw Error('Saved cards after disabling');
    }
    frame.onload=()=>run().then(()=>fetch('/result',{method:'POST',body:'ok'})).catch(e=>fetch('/result',{method:'POST',body:String(e)}));
    </script>"""
    exercise_page(html,tmp_path)
    assert view(client,book)['cards'][0]['aliases']==['Sable']


def test_semantic_bridge_with_changed_designation_needs_both_grounded_quotes(project,monkeypatch):
    client,_=project
    before='Iris Dane wore the silver kestrel badge.'
    after='The envoy touched the silver kestrel badge.'
    book=enroll(client,before+' '+('Water rose. '*320)+after)
    def generate(prompt):
        data=json.loads(prompt.split('\n')[-1])
        if before in data['passage']:
            people=[entity('Iris Dane',[fact('mention','Iris Dane','',before)])]
        else:
            prior=next(c for c in data['identities'] if c['name']=='Iris Dane')
            link=dict(previous=before,current=after,clue='silver kestrel badge',reason='Both passages identify the wearer of the same badge.')
            people=[entity('envoy',[fact('mention','envoy','',after)],'role','same',prior['id'])|{'bridge':link}]
        return json.dumps({'entities':people})
    monkeypatch.setattr(api,'provider',lambda *_:({'model':'mock','provider':'ollama'},generate))
    base=f'/api/characters/books/{book}/preparation'
    assert client.post(base+'/start',json={'collection':''}).status_code==200
    await_job(client,base,'completed')
    group,=client.get(base+'/cards').json['groups']
    assert group['name']=='Iris Dane' and not group['issues'] and group['card']['scopedForms'][0]['form']=='envoy'
    assert group['links'][0]['previous']['quote']==before and group['links'][0]['current']['quote']==after
    import character_drafts as drafts
    known=[dict(id='first',name='Iris Dane',forms=[],kind='name',proof=dict(quote=before,chapter=1,offset=0))]
    bad=entity('envoy',[fact('mention','envoy','',after)],'role','same','first')
    bad['bridge']=dict(previous='invented',current=after,clue='silver kestrel badge',reason='similar')
    _,unit,_=drafts.decode_entity(bad,0,'j',1,known,after,2,0,'en',[])
    assert not unit['target'] and unit['disputed']


def test_late_full_namesake_reopens_a_provisional_link(project,monkeypatch):
    client,_=project
    passages=['Robin West came aboard.','Robin West was a woman.','Another Robin West joined.']
    book=enroll(client,(' '+('Waves rolled. '*260)).join(passages))
    def generate(prompt):
        data=json.loads(prompt.split('\n')[-1])
        people=[]
        for i,q in enumerate(passages):
            if q not in data['passage']:
                continue
            prior=next((c['id'] for c in data['identities'] if c['name']=='Robin West'),'')
            field=fact('agreement','Robin West','feminine',q) if i==1 else fact('mention','Robin West','',q)
            people.append(entity('Robin West',[field],relation=('new','same','distinct')[i],ref=prior if i==1 else ''))
        return json.dumps({'entities':people})
    monkeypatch.setattr(api,'provider',lambda *_:({'model':'mock','provider':'ollama'},generate))
    base=f'/api/characters/books/{book}/preparation'
    assert client.post(base+'/start',json={'collection':''}).status_code==200
    await_job(client,base,'completed')
    groups=client.get(base+'/cards').json['groups']
    assert len(groups)==3 and all('ambiguous' in g['issues'] for g in groups)
    assert sum(bool(g['card']['facts']) for g in groups)==1 and not view(client,book)['cards']
