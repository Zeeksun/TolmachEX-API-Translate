"""Recheck immutable snapshots only after an explicit selection. All projects are synthetic."""
import hashlib
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import character_context
import character_store as store
import translator
from test_character_database import character_project, create, enroll  # noqa: F401


@pytest.fixture
def changed(project, monkeypatch):
    client,path=project
    chunks=['Ren waited.', 'Falcon answered.', 'Rain fell.']
    text=' '.join(chunks)
    book=enroll(client,text)
    local=create(client,book,facts={'agreement':{'value':'masculine'}})
    draft=['Рен ждал.','Сокол ответил.','Шёл дождь.']
    with store.connection(path) as conn:
        job=conn.execute("""INSERT INTO translations(filename,source_lang,target_lang,model,status,
                            original_chunks,draft_chunks) VALUES ('book','en','ru','local','stage1_completed',?,?)""",
                         (json.dumps(chunks),json.dumps(draft))).lastrowid
        snapshot=character_context.freeze(conn,job,hashlib.sha256(text.encode()).hexdigest(),'en','ru','book',[text],None,[])
        scenes=character_context.Scenes(snapshot,[text],chunks,[0,0,0])
        for i,chunk in enumerate(chunks):
            _,refs=scenes.select(i,chunk,'','')
            conn.execute('INSERT INTO character_chunk_context VALUES (?,?,?)',(job,i,store.dump(refs)))
    list(translator.BookTranslator(model_name='local').translate_stage2(job,'en','ru',mode='skip'))
    def edit(rev,value):
        assert client.post(f'/api/characters/books/{book}/save',json={'id':local,'revision':rev,
            'card':{'name':'Ren','aliases':['Falcon'],'facts':{'agreement':{'value':value}}}}).status_code==200
    edit(1,'feminine')
    return client,path,job,draft,edit


def test_recheck_coverage_snapshot_and_explicit_apply(changed,monkeypatch):
    client,path,job,draft,edit=changed
    base=f'/translations/{job}'
    initial=client.get(base).json
    scope=client.post(base+'/character-checks').json
    assert [c['index'] for c in scope['chunks']]==[0,1]
    assert [c['previouslyUsed'] for c in scope['chunks']]==[True,False]
    stamp=scope['stamp']
    edit(2,'later correction')
    assert client.post(base+'/character-checks').json['stamp']!=stamp
    call=Mock(return_value=json.dumps([{'span':'ответил','replacement':'ответила','type':'grammar','severity':'major'}],ensure_ascii=False))
    monkeypatch.setattr(translator.BookTranslator,'_call_model',call)
    show=Mock(return_value=SimpleNamespace(status_code=200,json=lambda:{'model_info':{'architecture':'test'}}))
    monkeypatch.setattr(translator.requests,'post',show)
    url=base+'/character-checks/'+stamp
    assert client.post(url+'/2',json={'model':'local'}).status_code==400 and not show.called
    result=client.post(url+'/1',json={'model':'local'})
    assert result.status_code==200,result.data
    proposal=result.json
    assert len(call.call_args_list)==1 and 'feminine' in call.call_args.args[0] and 'later correction' not in call.call_args.args[0]
    assert proposal['base']==draft[1] and proposal['text']=='Сокол ответила.' and proposal['facts']['old']==[]
    assert initial['final_chunks']==client.get(base).json['final_chunks']
    patch={'expected_revision':proposal['revision'],'character_check':{'token':proposal['token'],'stamp':stamp}}
    route=base+'/review-chunks/1'
    assert client.patch(route,json={**patch,'text':'unrelated'}).status_code==400
    assert client.patch(route,json=patch).status_code==200
    updated=client.get(base).json
    assert updated['draft_chunks']==initial['draft_chunks'] and json.loads(updated['final_chunks'])==[draft[0],proposal['text'],draft[2]]
    assert client.patch(route,json=patch).status_code==409
    with sqlite3.connect(path) as conn:
        assert conn.execute('SELECT count(*) FROM character_rechecks').fetchone()==(2,)
        assert conn.execute('SELECT resolution_kind FROM chunk_reviews WHERE chunk_index=1').fetchone()==('character_check',)
    assert client.delete(base).status_code==200
    with sqlite3.connect(path) as conn:
        assert conn.execute('SELECT count(*) FROM character_suggestions').fetchone()==(0,)
        assert conn.execute('SELECT count(*) FROM character_rechecks').fetchone()==(0,)


def test_local_only_and_concurrent_edit(changed,monkeypatch):
    client,_,job,draft,_=changed
    base=f'/translations/{job}'
    stamp=client.post(base+'/character-checks').json['stamp']
    url=base+'/character-checks/'+stamp+'/1'
    monkeypatch.setattr(translator.requests,'post',lambda *a,**kw: SimpleNamespace(status_code=200,json=lambda:{'remote_host':'example.invalid'}))
    assert client.post(url,json={'model':'local'}).status_code==400
    assert client.post(url,json={'model':'remote:cloud'}).status_code==400
    monkeypatch.setattr(translator.requests,'post',lambda *a,**kw: SimpleNamespace(status_code=200,json=lambda:{'model_info':{'architecture':'test'}}))
    def concurrent(*args,**kwargs):
        assert client.patch(base+'/review-chunks/1',json={'text':'Правка редактора.','expected_revision':0}).status_code==200
        return [],None
    monkeypatch.setattr(translator.BookTranslator,'stage2_estimate',concurrent)
    assert client.post(url,json={'model':'local'}).status_code==409
    assert json.loads(client.get(base).json['final_chunks'])==[draft[0],'Правка редактора.',draft[2]]


def test_repeated_target_span_requires_manual_review(changed,monkeypatch):
    client,_,job,draft,_=changed
    base=f'/translations/{job}'
    repeated='Ответил один. Ответил другой.'
    assert client.patch(base+'/review-chunks/1',json={'text':repeated,'expected_revision':0}).status_code==200
    stamp=client.post(base+'/character-checks').json['stamp']
    monkeypatch.setattr(translator.requests,'post',lambda *a,**kw: SimpleNamespace(status_code=200,json=lambda:{'model_info':{'architecture':'test'}}))
    monkeypatch.setattr(translator.BookTranslator,'stage2_estimate',lambda *a,**kw:(
        [{'span':'Ответил','replacement':'Ответила','type':'grammar','severity':'major'}],None))
    result=client.post(base+'/character-checks/'+stamp+'/1',json={'model':'local'}).json
    assert result['text']==repeated and result['ambiguous']==['Ответил'] and not result['issues']
    assert json.loads(client.get(base).json['final_chunks'])==[draft[0],repeated,draft[2]]


def test_selecting_affected_chunks_in_edge(changed,monkeypatch,tmp_path):
    from test_character_editor import exercise_page
    client,_,job,draft,_=changed
    monkeypatch.setattr(translator.requests,'post',lambda *a,**kw: SimpleNamespace(status_code=200,json=lambda:{'model_info':{'architecture':'test'}}))
    monkeypatch.setattr(translator.BookTranslator,'stage2_estimate',lambda *a,**kw:(
        [{'span':'ответил','replacement':'ответила','type':'grammar','severity':'major'}],None))
    page="""<!doctype html><meta charset=utf-8><iframe src="/"></iframe><script>
    async function run(){
      const frame=document.querySelector('iframe').contentWindow,d=frame.document,get=id=>d.getElementById(id);
      const wait=async f=>{for(let n=0;n<150;n++){if(f())return;await new Promise(r=>setTimeout(r,60));}throw Error('timeout '+f+' '+get('cc-feedback').textContent);};
      await frame.loadTranslationIntoWorkspace(JOB,{scroll:false,silent:true});
      await wait(()=>!get('cc-panel').hidden&&!get('characterRevisionNotice').hidden);
      get('cc-prepare').click();await wait(()=>get('cc-scope').querySelectorAll('input').length===2);
      if(!get('cc-run').disabled)throw Error('selection was not explicit');
      get('cc-scope').querySelector('input[value="1"]').click();
      const model=get('refinementModel');model.add(new Option('test','synthetic:local'));model.value='synthetic:local';
      get('cc-run').click();await wait(()=>get('cc-results').textContent.includes('Сокол ответила.'));
      if(!get('cc-results').querySelector('button')||get('cc-results').querySelectorAll('blockquote').length!==2)throw Error('missing comparison');
    }
    document.querySelector('iframe').onload=()=>run().then(()=>fetch('/result',{method:'POST',body:'ok'})).catch(e=>fetch('/result',{method:'POST',body:String(e)}));
    </script>""".replace('JOB',str(job))
    exercise_page(page,tmp_path)
    assert json.loads(client.get(f'/translations/{job}').json['final_chunks'])==draft


def test_upgrade_v3_preserves_cards_and_draft(changed):
    client,path,job,_,_=changed
    base=f'/translations/{job}'
    original=client.get(base).json
    with sqlite3.connect(path) as conn:
        conn.execute('DROP TRIGGER character_delete_checks')
        conn.execute('DROP TABLE character_suggestions')
        conn.execute('DROP TABLE character_rechecks')
        conn.execute('UPDATE character_schema SET version=3')
    assert client.post(base+'/character-checks').status_code==200
    after=client.get(base).json
    assert all(after[k]==original[k] for k in ('draft_chunks','final_chunks','character_status','status'))
    with sqlite3.connect(path) as conn:
        assert conn.execute('PRAGMA integrity_check').fetchone()==('ok',)
        assert conn.execute('SELECT version FROM character_schema').fetchone()==(store.VERSION,)
