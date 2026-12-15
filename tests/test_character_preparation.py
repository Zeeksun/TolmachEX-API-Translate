"""Only isolated databases and recorded model responses are used here."""
import json
import sqlite3
import threading
import time
from contextlib import closing

import pytest
import character_prepare as prep
import character_prepare_api as api
import character_store as store
from test_character_database import character_project, enroll, create, manager, view  # noqa: F401
from test_translation_api import FakeClient, FakeResponse
from translation_api import build_translation_api_config, call_model_api, TranslationAPIError


def proposal(text='Ren spoke.',field='agreement',value='feminine',**kw):
    return {'name':'Ren','mention':'Ren','quote':text,'offset':None,'field':field,'value':value,'basis':'direct',**kw}


def await_job(client,url,state):
    deadline=time.monotonic()+8
    while time.monotonic()<deadline:
        response=client.get(url)
        assert response.status_code==200,response.data
        if response.json['state']==state:
            return response.json
        time.sleep(.025)
    pytest.fail('Preparation did not reach '+state)


def test_full_coverage_reuse_and_protected_review(project,monkeypatch):
    client,path=project
    book=enroll(client,'Ren spoke. '+('A'*3600)+' Late Ren returned.')
    card=create(client,book,'Ren',facts={'agreement':{'value':'manual'}})
    manager(client,'create','Library')
    base=f'/api/characters/books/{book}/preparation'
    scope=view(client,book,'Library')['collection']['id']
    calls=[]
    def generate(prompt):
        data=json.loads(prompt.split('\n')[-1]);text=data['passage'];calls.append(text)
        if 'Ren spoke.' in text:
            return json.dumps([proposal()])
        if 'Late Ren returned.' in text:
            return json.dumps([proposal('Late Ren returned.','mention','')])
        return '[]'
    monkeypatch.setattr(api,'provider',lambda *_:({'provider':'ollama','model':'fixture'},generate))
    assert client.post(base+'/start?shared=Library',json={'collection':''}).status_code==409
    args={'collection':scope}
    result=client.post(base+'/start?shared=Library',json=args)
    assert result.status_code==200
    status=await_job(client,base+'?shared=Library','completed')
    assert all(r['state']=='accepted' for r in status['packets'])
    with store.connection(path) as db:
        chapters=json.loads(store.book_row(db,book)['chapters'])
    assert ''.join(calls)==''.join(chapters)
    assert len(status['proposals'])==2 and view(client,book)['revision']==1
    assert client.get(base).json['state']=='idle'
    job=status['job']
    assert client.post(base+'/start?shared=Library',json=args).json['job']==job and len(calls)==len(status['packets'])
    rows={r['field']:r for r in status['proposals']}
    body=dict(job=job,collection=scope,proposal=rows['agreement']['id'],action='accept',target=card,revision=1)
    assert client.post(base+'/review?shared=Library',json=body).json['error_code']=='protected'
    assert client.post(base+'/review',json=body).status_code==409
    # A user can explicitly choose a new identity for a homonym, without altering the established card.
    body.update(target=None)
    accepted=client.post(base+'/review?shared=Library',json=body)
    assert accepted.status_code==200,accepted.data
    assert client.post(base+'/review?shared=Library',json=body).status_code==409
    local=view(client,book)
    assert local['revision']==2 and len(local['cards'])==2
    assert local['cards'][0]['facts']['agreement']['value']=='manual'
    assert local['cards'][1]['evidence'][0]['offset']==0
    assert client.get('/api/characters/shared',query_string={'name':'Library','sourceLanguage':'en','targetLanguage':'ru'}).json['cards']==[]


def test_unknown_paid_packet_and_pause_survive_navigation(project,monkeypatch):
    client,path=project
    book=enroll(client,'Z '*3500);url=f'/api/characters/books/{book}/preparation'
    started=threading.Event(); release=threading.Event();calls=[]
    def generate(prompt):
        calls.append(prompt)
        if len(calls)==1:
            started.set();assert release.wait(5)
        if len(calls)==2:
            raise TimeoutError
        return '[]'
    monkeypatch.setattr(api,'provider',lambda *_:({'provider':'custom_api','model':'fixture'},generate))
    job=client.post(url+'/start',json={'collection':''}).json['job']
    assert started.wait(4)
    assert client.get(url).json['state']=='running'
    with closing(sqlite3.connect(path)) as conn:
        assert api.update_blocked(path,conn)
    assert client.post(url+'/start',json={'collection':''}).status_code==409
    assert client.post(url+'/pause',json={'collection':'','job':job}).status_code==200
    release.set();paused=await_job(client,url,'paused')
    assert [r['state'] for r in paused['packets']].count('accepted')==1
    assert client.post(url+'/start',json={'collection':''}).status_code==200
    state=await_job(client,url,'interrupted')
    seq=next(p['seq'] for p in state['packets'] if p['state']=='sent')
    assert client.post(url+'/start',json={'collection':''}).json['error_code']=='retry_decision'
    assert client.post(url+'/start',json={'collection':'','retry':[job,seq+1]}).status_code==409
    assert client.post(url+'/start',json={'collection':'','retry':[job,seq]}).status_code==200
    done=await_job(client,url,'completed')
    assert len(calls)==len(done['packets'])+1 and calls[1]==calls[2]


def test_atomic_migration_from_v4(project,monkeypatch):
    _,path=project
    with store.connection(path) as conn:
        for name in ('character_proposals','character_packets','character_preparations'):
            conn.execute('DROP TABLE '+name)
        conn.execute('UPDATE character_schema SET version=4')
    original=prep.add_schema
    def fail(conn):
        original(conn)
        raise sqlite3.OperationalError('simulated interruption')
    with monkeypatch.context() as patch:
        patch.setattr(prep,'add_schema',fail)
        with pytest.raises(sqlite3.OperationalError),store.connection(path):
            pass
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute('SELECT version FROM character_schema').fetchone()==(4,)
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='character_packets'").fetchone()
    with store.connection(path) as conn:
        assert conn.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not conn.execute('PRAGMA foreign_key_check').fetchall()


def test_evidence_unicode_duplicates_invalid_rows_and_no_partial_acceptance():
    text='🚢 Ren spoke. Ren spoke.'
    with pytest.raises(ValueError):prep.validate(json.dumps([proposal()]),text,2,20)
    rows=prep.validate(json.dumps([proposal(offset=text.rindex('Ren'))]),text,2,20)
    assert rows[0]['offset']==20+text.rindex('Ren') and rows[0]['chapter']==2
    for bad in [proposal('Ren wandered.'),proposal(value='invented'),proposal(offset=True),dict(proposal(),extra='x')]:
        with pytest.raises(ValueError):
            prep.validate(json.dumps([proposal(offset=2),bad]),text,2,20)



def test_mixed_batch_keeps_only_exact_grounded_rows():
    quote='Ren spoke.'
    invalid=[]
    raw={'entries':[proposal(offset=5),proposal('Ren never came.'),proposal(mention='en'),proposal(field='pronouns',value='man')]}
    actual=prep.validate(json.dumps(raw),quote,3,200,'en',invalid)
    assert [r['offset'] for r in actual]==[200]
    assert [r['entry'] for r in invalid]==[1,2,3]
    assert prep.validate('{"entries":[]}',quote,3,200,'en',[])==[]
    with pytest.raises(ValueError):
        prep.validate(json.dumps({'entries':[],'unreviewed':'field'}),quote,3,200,'en',[])
    with pytest.raises(ValueError):
        prep.validate(json.dumps([proposal(offset=4)]),quote+' '+quote,3,200)


def test_locked_book_cannot_promote_a_prepared_fact(project,monkeypatch):
    client,path=project;book=enroll(client,'Ren spoke.');base=f'/api/characters/books/{book}/preparation'
    monkeypatch.setattr(api,'provider',lambda *_:({'provider':'ollama','model':'mock'},lambda _:json.dumps([proposal()])))
    job=client.post(base+'/start',json={'collection':''}).json['job']
    status=await_job(client,base,'completed')
    with store.connection(path) as conn:
        row=conn.execute("""INSERT INTO translations(filename,source_lang,target_lang,model,status)
                            VALUES('fixture','en','ru','mock','paused')""")
        conn.execute("""INSERT INTO character_runs(translation_id,book_id,collection_id,snapshot,locked)
                        VALUES(?,?,NULL,'{}',1)""",(row.lastrowid,book))
    body={'job':job,'collection':'','proposal':status['proposals'][0]['id'],'action':'accept','target':None,'revision':0}
    assert client.post(base+'/review',json=body).json['error_code']=='locked'
    assert view(client,book)['revision']==0 and client.get(base).json['counts']=={'pending':1}


def test_save_pending_correction_preserves_evidence_and_checks_concurrency(project,monkeypatch):
    client,_=project
    book=enroll(client,'Ren spoke.'); url=f'/api/characters/books/{book}/preparation'
    monkeypatch.setattr(api,'provider',lambda *_:({'provider':'ollama','model':'fixture'},lambda _:json.dumps([proposal()])))
    job=client.post(url+'/start',json={'collection':''}).json['job']
    first=await_job(client,url,'completed')['proposals'][0]
    body={'collection':'','job':job,'proposal':first['id'],'etag':first['etag'],'action':'edit'}
    assert client.post(url+'/review',json={**body,'changes':{'mention':'never in the quote'}}).status_code==400
    assert client.post(url+'/review',json={**body,'changes':{'value':'neutral'}}).status_code==200
    updated=client.get(url).json['proposals'][0]
    assert updated['value']=='neutral' and updated['original']['value']=='feminine'
    assert updated['quote']==first['quote'] and updated['offset']==first['offset']
    assert view(client,book)['cards']==[]
    approve={**body,'action':'accept','target':None,'revision':0}
    assert client.post(url+'/review',json=approve).status_code==409
    assert client.post(url+'/review',json={**approve,'etag':updated['etag']}).status_code==200
    assert view(client,book)['cards'][0]['facts']['agreement']['value']==prep.AGREEMENT['neutral']


@pytest.mark.parametrize('fmt',['responses','chat_completions'])
def test_prepare_uses_glossary_role_model_format_and_effort(fmt,monkeypatch):
    seen={}
    def call(config,prompt,**options):
        seen.update(config);assert options['single_attempt'];return '[]',{}
    monkeypatch.setattr(api,'call_model_api',call)
    def lookup(posted,role,base,wire):
        assert (role,wire)==('glossary',fmt)
        return 'synthetic'
    profile,run=api.provider({'provider':'custom_api','model':'chosen-model','format':fmt,
                              'baseUrl':'https://fixture.invalid/v1','effort':'low','confirmExternal':True},lookup)
    assert run('input')=='[]'
    assert seen['model']==profile['model']=='chosen-model'
    assert seen['api_format']==profile['format']==fmt and seen['reasoning_effort']==profile['effort']=='low'
    assert 'api_key' not in profile and 'endpoint' not in profile


def test_preparation_tab_in_edge(project,tmp_path,monkeypatch):
    from test_character_editor import exercise_page
    client,_=project;book=enroll(client,'Ren spoke.')
    monkeypatch.setattr(api,'provider',lambda *_:({'provider':'ollama','model':'mock'},lambda _:json.dumps([proposal()])))
    base=f'/api/characters/books/{book}/preparation'
    assert client.post(base+'/start',json={'collection':''}).status_code==200
    await_job(client,base,'completed')
    html="""<meta charset=utf-8><iframe src="/"></iframe><script>
    async function run(){
      const frame=document.querySelector('iframe'),d=frame.contentDocument,el=id=>d.getElementById(id);
      const wait=async f=>{for(let n=0;n<200;n++){if(f())return;await new Promise(r=>setTimeout(r,60));}throw Error('timeout '+f);};
      const dt=new DataTransfer();dt.items.add(new File(['Ren spoke.'],'sample.txt'));
      el('targetLanguage').value='ru';el('targetLanguage').dispatchEvent(new Event('change'));
      el('fileInput').files=dt.files;el('fileInput').dispatchEvent(new Event('change'));
      el('glossaryOptionsBtn').click();
      await wait(()=>!el('useCharacterCards').disabled && el('bookCardList').querySelector('button'));
      el('useCharacterCards').click();
      if(el('sourceCoverage').hidden)throw Error('Missing source coverage');
      el('sourceCoverage').click();
      await wait(()=>el('bookCardDetail').textContent.includes('§ 1 [0, 10)'));
      el('closeBookCard').click();
      await wait(()=>!el('bookCardDialog').open);await new Promise(r=>setTimeout(r,60));
      el('openCharacterCards').click();
      const choice=el('bookCardDetail').querySelector('select');if(choice)choice.value='new';
      el('bookCardActions').children[1].click();
      await wait(()=>!el('bookCardDialog').open && el('verifyBookCards').disabled);
      el('bookCardList').querySelector('button').click();el('bookCardActions').children[0].click();
      await wait(()=>el('cf-agreement'));el('cf-agreement').value='neutral';
      el('char-sources').open=true;await wait(()=>el('char-source-text').value.includes('Ren'));
      el('char-source-text').setSelectionRange(0,3);el('char-anchor').click();
      if(!el('char-evidence').innerText.includes('Ren'))throw Error('Anchor');
      el('bookCardActions').children[0].click();
      await wait(()=>!el('bookCardDialog').open && el('bookCardList').textContent.includes(frame.contentWindow.i18n.t('characters.v_neutral')));
    }
    document.querySelector('iframe').onload=()=>run().then(()=>fetch('/result',{method:'POST',body:'ok'})).catch(e=>fetch('/result',{method:'POST',body:String(e)}));
    </script>"""
    exercise_page(html,tmp_path)


def test_local_truncation_splits_only_the_incomplete_range(project,monkeypatch):
    client,_=project
    source=('Ren reached the door. '*18).strip()
    book=enroll(client,source)
    base=f'/api/characters/books/{book}/preparation'
    calls=[]
    def generate(prompt):
        text=json.loads(prompt.split('\n')[-1])['passage']
        calls.append(text)
        if text==source:
            raise prep.LocalOutputLimit('length')
        return '[]'
    monkeypatch.setattr(api,'provider',lambda *_:({'provider':'ollama','model':'mock'},generate))
    assert client.post(base+'/start',json={'collection':''}).status_code==200
    status=await_job(client,base,'completed')
    assert calls[0]==source and len(calls)==3 and ''.join(calls[1:])==source
    left,right=status['packets']
    assert left['state']==right['state']=='accepted'
    assert left['start']==0 and left['stop']==right['start'] and right['stop']==len(source)
    assert not status['proposals']
    assert client.post(base+'/start',json={'collection':''}).status_code==200 and len(calls)==3


def test_grounding_distinguishes_roles_pronouns_and_explicit_agreement():
    def check(text, field, value):
        return prep.validate(json.dumps([proposal(text,field,value)]),text,1,0,'en')[0]
    for field,value in [('identity','pilot'),('pronouns','woman'),('number','dual')]:
        with pytest.raises(ValueError):
            check('Ren was a pilot.', field, value)
    assert check('Ren was a pilot.', 'agreement', 'feminine')['basis']=='inferred'
    assert check('Ren was a woman.', 'agreement', 'feminine')['basis']=='direct'
    assert check('Ren said she would collect her bag.', 'pronouns', 'she/her')['value']=='she/her'


def test_saved_glossary_seeds_require_book_checksum_and_person_kind(project):
    from glossary_progress import digest, init_tables
    client, path = project
    book = enroll(client)
    with store.connection(path) as conn:
        init_tables(conn)
        owner = store.book_row(conn,book)
        for signature, fingerprint, valid in [('right', owner['fingerprint'], True),
                                               ('damaged', owner['fingerprint'], False),
                                               ('other', 'different-book', True)]:
            conn.execute("INSERT INTO glossary_preparation VALUES(?,?,'extracting','ready',NULL)",(signature,fingerprint))
            entries=[dict(surface=signature+' Ren',kind='person',variants=[signature+' R'],evidence=[]),
                     dict(surface='Town',kind='place',variants=[],evidence=[])]
            body=json.dumps({'entries':entries,'usage':{}})
            conn.execute("INSERT INTO glossary_preparation_batch VALUES(?,'extracting',1,'prompt',?,?)",
                         (signature,body,digest(body) if valid else 'invalid'))
        assert prep.seeds_for(conn, owner, None)==['right R','right Ren']


def test_external_prepare_sends_only_one_request_on_timeout_or_503():
    config=build_translation_api_config(base_url='https://fixture.invalid',model='fixture',api_key='fixture')
    fake=FakeClient([FakeResponse(503)])
    with pytest.raises(TranslationAPIError):
        call_model_api(config,'fixture',client=fake,single_attempt=True)
    assert len(fake.calls)==1
