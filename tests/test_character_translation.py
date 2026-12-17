"""Exercise manual character snapshots through the existing Stage 1 transports."""
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest
import requests

import character_context as context
import character_store as store
import translator
from test_character_database import (BOOK, PAIR, create, enroll, manager, character_project, publish, view)  # noqa: F401
from test_shared_glossary_pipeline import ModelTransport, backend_fields, events, preview


@pytest.mark.parametrize('model,fmt',[('stub',None),('translategemma:4b',None),('stub','chat_completions'),('stub','responses')])
def test_character_transport_and_unlock(project, monkeypatch, tmp_path, model, fmt):
    client,path=project
    book=enroll(client)
    create(client,book,facts={'agreement':{'value':'женский род'}})
    manager(client,'create','Series')
    transport=ModelTransport()
    monkeypatch.setattr(translator,'cache',translator.TranslationCache(str(tmp_path/'cache.db')))
    monkeypatch.setattr(requests.Session,'request',lambda _,*args,**kw:transport.request(*args,**kw))
    checked=[]
    def on_reply(n,prompt):
        with sqlite3.connect(path) as conn:
            job=conn.execute('SELECT translation_id FROM character_runs WHERE locked=1').fetchone()[0]
        assert client.post('/pause/'+str(job)).status_code==200
        assert client.post('/api/characters/books/'+book+'/create',json={'revision':1,'card':{'name':'X'}}).status_code==409
        assert client.delete('/shared-glossaries/Series',query_string=PAIR).status_code==409
        blocked=client.post('/api/glossary-manager/save',json={**PAIR,'name':'Series','revision':version,
                   'entries':[{'source':'Ren','target':'Чужой','mode':'preferred','note':''}]})
        assert blocked.status_code==409,blocked.data
        assert client.post('/resume/'+str(job)).status_code==200
        checked.append(n)
        return 200
    version=manager(client,'open','Series')['revision']
    transport.before_reply=on_reply
    fingerprint=hashlib.sha256(BOOK.encode()).hexdigest()
    token=client.get('/api/characters/selection',query_string={**PAIR,'fingerprint':fingerprint,'shared':'Series'}).json['token']
    fields=backend_fields(fmt) if fmt else {}
    review=preview(client,BOOK,'')
    response=client.post('/translate',data={**PAIR,**fields,'model':model,'genre':'fiction',
        'file':(io.BytesIO(BOOK.encode()),'test.txt'),'sharedGlossary':'Series','sharedTerminologyReview':review['review'],
        'useCharacters':'true','characterSelection':token})
    assert events(response)[-1]['status']=='stage1_completed'
    assert checked and 'женский род' in transport.prompts[0][1]
    with sqlite3.connect(path) as conn:
        job=conn.execute('SELECT translation_id FROM character_runs').fetchone()[0]
    receipt=client.get(f'/translations/{job}/character-context').json
    entry=receipt['chunks'][0]
    assert entry['verified'] and entry['state']=='response'
    assert entry['block'] in transport.prompts[0][1]
    assert entry['included'][0]['facts'][0]['origin']=='local'
    assert 'synthetic-test-key' not in json.dumps(receipt)
    assert BOOK not in json.dumps(receipt)
    assert client.post('/api/characters/books/'+book+'/create', json={'revision':1,'card':{'name':'Pending'}}).status_code==409
    list(translator.BookTranslator(model_name='stub').translate_stage2(job,'en','ru',mode='skip'))
    create(client,book,name='After draft')
    with sqlite3.connect(path) as conn:
        snap,locked=conn.execute('SELECT snapshot,locked FROM character_runs').fetchone()
        assert locked==0 and 'After draft' not in snap
        assert json.loads(conn.execute('SELECT context FROM character_chunk_context').fetchone()[0])[0]['forms']==['Ren']


def test_frozen_selection_and_collision(project):
    client,path=project
    book=enroll(client)
    manager(client,'create','A')
    manager(client,'create','B')
    card=create(client,book,aliases=['Captain','Raven'],facts={'agreement':{'value':'feminine'}})
    publish(client,book,card,'A')
    book2=enroll(client,'Raven answered.')
    with store.connection(path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        job=conn.execute("INSERT INTO translations(filename,source_lang,target_lang,model,status) VALUES ('x','en','ru','stub','in_progress')").lastrowid
        snap=context.freeze(conn,job,hashlib.sha256(b'Raven answered.').hexdigest(),'en','ru','x',['Raven answered.'],('A','en','ru'),[])
    assert view(client,book2,'B')['cards']==[]
    with store.connection(path) as conn:
        assert context.resume_snapshot(conn,job)==snap
        assert snap['cards'][0]['aliases']==['Raven']
        single=context.Scenes(snap,['Raven answered.'],['Raven answered.'],[0])
        assert 'feminine' in single.select(0,'Raven answered.','','')[0]
        ambiguous=json.loads(json.dumps(snap))
        twin=dict(ambiguous['cards'][0],id='twin',name='Another captain')
        ambiguous['cards'].append(twin)
        assert not context.Scenes(ambiguous,['Raven answered.'],['Raven answered.'],[0]).select(0,'Raven answered.','','')[0]
        assert 'Ren' not in single.select(0,'Raven answered.','','')[0]


def test_interrupted_run_releases_only_one_reader_and_reuses_snapshot(project):
    client,path=project
    book=enroll(client)
    local=create(client,book,facts={'agreement':{'value':'feminine'}})
    manager(client,'create','A')
    publish(client,book,local,'A')
    other=enroll(client,'Ren waited.')
    with store.connection(path) as conn:
        ids=[]
        for text in (BOOK,'Ren waited.'):
            job=conn.execute("INSERT INTO translations(filename,source_lang,target_lang,model,status) VALUES ('x','en','ru','stub','in_progress')").lastrowid
            context.freeze(conn,job,hashlib.sha256(text.encode()).hexdigest(),'en','ru','x',[text],('A','en','ru'),[])
            ids.append(job)
        conn.execute("UPDATE translations SET status='interrupted' WHERE id=?",(ids[0],))
    url='/api/characters/runs/'+str(ids[0])+'/release'
    with context.worker_guard(path,ids[0]):
        assert client.post(url).status_code==409
    with store.connection(path) as conn:
        assert context.resume_snapshot(conn,ids[0])['cards'][0]['name']=='Ren'
        conn.execute("UPDATE translations SET status='interrupted' WHERE id=?",(ids[0],))
    assert client.post(url).status_code==200
    assert client.post('/resume-translation/'+str(ids[0])).status_code in (400,409)
    assert view(client,book)['locks']==[]
    assert [r['id'] for r in view(client,other,'A')['locks']]==[ids[1]]
    create(client,book,name='New')
    with store.connection(path) as conn:
        old=json.loads(conn.execute('SELECT snapshot FROM character_runs WHERE translation_id=?',(ids[0],)).fetchone()[0])
        assert len(old['cards'])==1 and old['cards'][0]['name']=='Ren'
        assert conn.execute('SELECT status FROM translations WHERE id=?',(ids[0],)).fetchone()[0]=='cancelled'
        conn.execute("UPDATE translations SET status='stage1_completed' WHERE id=?",(ids[1],))
    assert view(client,other,'A')['locks'][0]['id']==ids[1]
    with store.connection(path) as conn:
        conn.execute("UPDATE translations SET status='completed' WHERE id=?",(ids[1],))
    assert not view(client,other,'A')['locks']


def saved_draft(client, path):
    book = enroll(client)
    create(client, book, facts={'agreement':{'value':'feminine'}})
    with store.connection(path) as conn:
        job = conn.execute("""INSERT INTO translations(filename,source_lang,target_lang,model,status,
                           original_chunks,draft_chunks) VALUES ('book','en','ru','stub','stage1_completed',?,?)""",
                           (json.dumps([BOOK]), json.dumps(['Черновик.']))).lastrowid
        context.freeze(conn, job, hashlib.sha256(BOOK.encode()).hexdigest(), 'en','ru','book',[BOOK],None,[])
    return book, job


def test_reopen_v2_with_waiting_draft(project):
    client, path = project
    book, job = saved_draft(client, path)
    # Reconstitute the actual v2 completion trigger and the state it left on disk.
    with closing(sqlite3.connect(path)) as conn, conn:
        original = conn.execute('SELECT snapshot FROM character_runs').fetchone()[0]
        conn.execute('DROP TRIGGER character_run_done')
        conn.execute("""CREATE TRIGGER character_run_done AFTER UPDATE OF status ON translations
            WHEN NEW.status IN ('stage1_completed','completed','error') BEGIN
            UPDATE character_runs SET locked=0 WHERE translation_id=NEW.id; END""")
        conn.execute('DROP TRIGGER character_delete_checks')
        conn.execute('DROP TABLE character_suggestions')
        conn.execute('DROP TABLE character_rechecks')
        conn.execute('UPDATE character_schema SET version=2')
        conn.execute("UPDATE translations SET status='stage1_completed' WHERE id=?", (job,))
        assert conn.execute('SELECT locked FROM character_runs').fetchone() == (0,)
    with store.connection(path) as conn:
        assert tuple(conn.execute('SELECT snapshot,locked FROM character_runs').fetchone()) == (original,1)
        assert conn.execute('SELECT version FROM character_schema').fetchone()[0] == store.VERSION
        assert json.loads(conn.execute('SELECT draft_chunks FROM translations').fetchone()[0]) == ['Черновик.']
    with closing(sqlite3.connect(str(path)+f'.before-characters-v{store.VERSION}')) as backup:
        assert backup.execute('SELECT version FROM character_schema').fetchone() == (2,)
        assert backup.execute('PRAGMA integrity_check').fetchone() == ('ok',)
    assert view(client,book)['locks'][0]['id'] == job
    assert client.delete('/translations/'+str(job)).status_code == 409


@pytest.mark.parametrize('mode', ['auto','manual','skip'])
def test_live_refinement_and_second_instance(project, monkeypatch, tmp_path, mode):
    client, path = project
    book, job = saved_draft(client, path)
    monkeypatch.setattr(translator,'cache',translator.TranslationCache(str(tmp_path/'cache.db')))
    monkeypatch.setattr(translator.BookTranslator,'_call_model',lambda *a,**kw:'[]' if mode!='skip' else pytest.fail('skip called model'))
    worker = translator.BookTranslator(model_name='stub').translate_stage2(job,'en','ru',mode=mode)
    try:
        # Keep the stage generator alive after its first chunk. Another process
        # can see only the SQL records and file lock, never the active-run set.
        assert next(worker)['stage'] == 'reflection_improvement'
        src = str(Path(translator.__file__).parent)
        probe = ('import sys,sqlite3; sys.path.insert(0,sys.argv[1]); import character_context as c; '
                 'db=sys.argv[2]; conn=sqlite3.connect(db); assert c.worker_busy(conn,db,int(sys.argv[3]))')
        subprocess.run([sys.executable,'-B','-c',probe,src,str(path),str(job)], check=True, timeout=15)
        with monkeypatch.context() as other:
            other.setattr(translator, 'is_run_active', lambda job: False)
            assert client.get('/translations').json['translations'][0]['status'] == 'in_progress'
            assert client.post('/refine/'+str(job), json={'mode':'skip'}).status_code == 409
            assert client.delete('/translations/'+str(job)).status_code == 409
            assert client.post('/api/characters/runs/'+str(job)+'/release').status_code == 409
        with pytest.raises(store.CharacterError, match='locked'):
            next(translator.BookTranslator(model_name='stub').translate_stage2(job,'en','ru',mode='skip'))
        assert view(client,book)['locks']
        assert list(worker)[-1]['status'] == 'completed'
    finally:
        worker.close()
    assert not view(client,book)['locks']


def test_cancelled_snapshot_cannot_be_resumed_or_refined(project):
    client, path = project
    book, job = saved_draft(client, path)
    with store.connection(path) as conn:
        conn.execute("UPDATE translations SET status='interrupted' WHERE id=?", (job,))
    assert client.post('/api/characters/runs/'+str(job)+'/release').status_code == 200
    with pytest.raises(store.CharacterError), store.connection(path) as conn:
        context.resume_snapshot(conn, job)
    with pytest.raises(store.CharacterError, match='cancelled'):
        next(translator.BookTranslator(model_name='stub').translate_stage2(job,'en','ru',mode='skip'))
    assert not view(client,book)['locks']
    with store.connection(path) as conn:
        assert tuple(conn.execute('SELECT status, draft_chunks FROM translations').fetchone()) == ('cancelled',json.dumps(['Черновик.']))


def test_refinement_uses_draft_facts_after_card_edit(project, monkeypatch, tmp_path):
    client, path = project
    book, job = saved_draft(client, path)
    with store.connection(path) as conn:
        snap = json.loads(conn.execute('SELECT snapshot FROM character_runs').fetchone()[0])
        card = snap['cards'][0]['id']
        hint, refs = context.Scenes(snap,[BOOK],[BOOK],[0]).select(0,BOOK,'','')
        conn.execute('INSERT INTO character_chunk_context VALUES (?,?,?)', (job,0,store.dump(refs)))
        assert context.frozen_hints(conn,job)[0] == hint
    engine = translator.BookTranslator(model_name='stub')
    monkeypatch.setattr(translator,'cache',translator.TranslationCache(str(tmp_path/'cache.db')))
    list(engine.translate_stage2(job,'en','ru',mode='skip'))
    assert client.post(f'/api/characters/books/{book}/save',json={'id':card,'revision':1,
                       'card':{'name':'Ren','facts':{'agreement':{'value':'revised agreement'}}}}).status_code==200
    before = client.get(f'/translations/{job}').json
    assert before['character_status']=={'changed':1,'archived':False}
    chunks = client.get(f'/translations/{job}/review-chunks').json['chunks']
    assert chunks[0]['character_hint'] == hint
    sent = []
    def answer(prompt, **kwargs):
        sent.append(prompt)
        return '[]'
    monkeypatch.setattr(engine,'_call_model',answer)
    list(engine.translate_stage2(job,'en','ru',mode='manual'))
    assert len(sent)==1 and hint in sent[0] and 'revised agreement' not in sent[0]
    after = client.get(f'/translations/{job}').json
    assert before['draft_chunks']==after['draft_chunks'] and before['final_chunks']==after['final_chunks']


def test_later_evidence_only_supplies_early_grammar():
    chapters=['The courier looked up.', 'The courier took off her mask. It was Lysa Thorn.']
    card={'id':'courier','name':'Lysa Thorn','aliases':['the courier'],'parent':None,
          'facts':{'agreement':{'value':'feminine','from':1,'to':2},
                   'identity':{'value':'Lysa Thorn'},'address':{'value':'Your Majesty','from':2,'to':2}},
          'evidence':[{'field':'agreement','chapter':2,'offset':chapters[1].index('her mask'),'quote':'her mask'}]}
    snap={'rules':context.RULE_VERSION,'textHash':store.digest(chapters),'cards':[card],'canonical':{}}
    early,refs=context.Scenes(snap,chapters,chapters,[0,1]).select(0,chapters[0],'','')
    assert refs[0]['facts']==[('courier','agreement')]
    assert 'feminine' in early and 'The courier' in early
    assert all(hidden not in early for hidden in ('Lysa','Thorn','mask','Your Majesty'))


def test_dense_scene_and_pronoun_evidence_do_not_reveal_names():
    text='“I agreed,” came the reply. Neri, Vale, Dora, Lex, Wren and Tao waited.'
    cards=[{'id':str(i),'parent':None,'name':name,'aliases':[],
            'facts':{'agreement':{'value':'feminine'},'address':{'value':'Your Excellency'}},
            'evidence':[]} for i,name in enumerate(('Secret Identity','Neri','Vale','Dora','Lex','Wren','Tao'))]
    cards[0]['evidence']=[{'field':'mention','chapter':1,'offset':1,'quote':'I'}]
    snap={'rules':1,'textHash':store.digest([text]),'cards':cards,'canonical':{}}
    scene=context.Scenes(snap,[text],[text],[0])
    hints,refs=scene.select(0,text,'','')
    assert len(refs)==7 and 'Secret Identity' not in hints
    assert all(any(k=='agreement' for _,k in r['facts']) for r in refs)
    assert scene.select(0,text,'x'*8500,'')==('',[])


def test_dense_scene_keeps_long_agreement_with_spare_context_and_resumes_old_rules():
    names=['Ava','Ben','Celia','Dax','Eve','Finn']
    text=', '.join(names)+' waited.'
    cards=[{'id':n,'name':n,'aliases':[],'evidence':[],
            'facts':{'agreement':{'value':'Женское согласование, когда оно выражено в переводе.'}}}
           for n in names]
    snapshot={'cards':cards,'canonical':{},'textHash':store.digest([text])}
    old=context.Scenes({**snapshot,'rules':1},[text],[text],[0])
    new=context.Scenes({**snapshot,'rules':context.RULE_VERSION},[text],[text],[0])
    assert len(old.select(0,text,'','')[1])<len(names)
    assert len(new.select(0,text,'','')[1])==len(names)
    assert new.select(0,text,'x'*8500,'')==('',[])
    three=context.Scenes({**snapshot,'rules':context.RULE_VERSION,'cards':cards[:3]},[text],[text],[0])
    assert len(three.select(0,text,'','')[1])==3


def test_separate_grounded_forms_and_lowercase_homographs_in_new_snapshots():
    text='Alex entered. North waited. The north is cold. Lou listened.'
    card={'id':'one','name':'Alex North','aliases':['Alex','North','Lou'],'parent':None,
          'facts':{'agreement':{'value':'neutral'}},'evidence':[]}
    def select(version,chunk,canonical):
        snap={'cards':[card],'canonical':canonical,'rules':version,'textHash':store.digest([chunk])}
        return context.Scenes(snap,[chunk],[chunk],[0]).select(0,chunk,'','')
    hints,refs=select(3,text,{'lou':{'note':'local context'}})
    assert [r['forms'] for r in refs]==[['Alex'],['North']]
    assert 'Alex North' not in hints and 'Lou' not in hints and 'north' not in hints
    assert select(3,'The north is cold.',{})==('',[])
    assert select(2,'The north is cold.',{})[1][0]['forms']==['north']
    assert select(2,text,{})[1][0]['forms']==['Alex','North','north','Lou']
    card['aliases'].append('north')
    assert select(3,'The north is cold.',{})[1][0]['forms']==['north']
