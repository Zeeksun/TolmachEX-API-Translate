"""Exercise the actual glossary subtab with a fresh Edge profile and synthetic SQLite project."""
from pathlib import Path
import os
import subprocess
import threading

import pytest
from werkzeug.serving import make_server

import translator
from test_character_database import character_project, enroll, manager  # noqa: F401


def test_manual_character_card_in_edge(project, tmp_path):
    client, _ = project
    edge = Path(os.environ.get('ProgramFiles(x86)', '')) / 'Microsoft/Edge/Application/msedge.exe'
    if not edge.is_file():
        pytest.skip('Requires Microsoft Edge')
    enroll(client)
    manager(client,'create','A')
    html = """<meta charset=utf-8><iframe src="/glossary-manager.html#characters"></iframe><script>
    async function run() {
      const d=document.querySelector('iframe').contentDocument;
      const get=id=>d.getElementById(id);
      const wait=async test=>{for(let n=0;n<160;n++){if(test())return;await new Promise(r=>setTimeout(r,50));}throw Error('timed out: '+test+' / '+get('status').textContent);};
      await wait(()=>get('library').querySelector('button'));get('library').querySelector('button').click();
      await wait(()=>get('char-scope').textContent==='A' && !get('char-new-shared').disabled);
      if(get('char-book') || get('char-preparation') || get('char-new'))throw Error('Local controls in shared manager');
      get('char-new-shared').click();get('char-name').value='Ren';get('cf-agreement').value='женский род';
      get('char-translation').value='Рэн';get('char-form').requestSubmit();
      await wait(()=>get('char-list').innerText.includes('Рэн') && !get('char-form').hidden);
      get('char-close').click();if(!get('char-form').hidden)throw Error('Close');
      get('char-list').querySelector('button').click();
      if(get('char-name').value!=='Ren' || get('char-translation').value!=='Рэн')throw Error('Reopen');
      await document.querySelector('iframe').contentWindow.i18n.setLocale('ar');
      if(d.documentElement.dir!=='rtl')throw Error('RTL');
      get('char-exchange').open=true;get('char-exchange-export').click();
      await wait(()=>!get('char-exchange-action').hidden && get('char-exchange-view').textContent.includes('Ren'));
      get('library').querySelector('button').click();
      await wait(()=>get('char-scope').textContent==='A' && !get('character-panel').hidden);
      get('char-terms').click();if(!get('character-panel').hidden)throw Error('tab');
    }
    document.querySelector('iframe').onload=()=>run().then(()=>fetch('/result',{method:'POST',body:'ok'})).catch(e=>fetch('/result',{method:'POST',body:String(e)}));
    </script>"""
    exercise_page(html, tmp_path, edge)


def test_home_character_controls_follow_the_glossary_in_edge(project, tmp_path):
    client, _ = project
    from test_character_database import create, publish
    book = enroll(client)
    card = create(client, book, 'Ren')
    manager(client, 'create', 'Series A')
    manager(client, 'create', 'Series B')
    publish(client, book, card, 'Series A')
    html = """<meta charset=utf-8><iframe src="/"></iframe><script>
    const frame=document.querySelector('iframe');
    async function run(){
      const d=frame.contentDocument, w=frame.contentWindow, get=id=>d.getElementById(id);
      const wait=async(f)=>{for(let n=0;n<100;n++){if(f())return;await new Promise(r=>setTimeout(r,45));}throw Error('Missing: '+f);};
      const field=get('sharedGlossaryName'), prepare=get('prepareCharacters');
      frame.width=915;
      get('glossaryOptionsBtn').click();
      get('targetLanguage').value='ru';
      get('targetLanguage').dispatchEvent(new Event('change'));
      await w.i18n.setLocale('ru');
      for(const [name,count] of [['Series A',1],['Series B',0],['',0]]){
        field.value=name;field.dispatchEvent(new Event('input',{bubbles:true}));
        await wait(()=>get('characterCounts').textContent.replace(/[\\u2068\\u2069]/g,'').includes('карточек: '+count));
        if(field.getBoundingClientRect().width<100 || get('useCharacterCards').checked || !prepare.disabled)throw Error('Home controls');
        if(!get('characterCollection').textContent.includes(name || 'Только книга'))throw Error('Collection');
      }
    }
    frame.onload=()=>run().then(()=>fetch('/result',{method:'POST',body:'ok'})).catch(e=>fetch('/result',{method:'POST',body:String(e)}));
    </script>"""
    exercise_page(html, tmp_path)


def test_home_prepares_characters_only_after_explicit_confirmation(project, tmp_path, monkeypatch):
    import json
    import threading
    import character_prepare_api as preparation_api

    client, _ = project
    manager(client, 'create', 'North')
    manager(client, 'create', 'South')
    arrived = threading.Event()
    calls = []
    def provider(settings, key_lookup):
        assert settings['provider'] == 'custom_api' and settings['confirmExternal'] is True
        def generate(prompt):
            calls.append(prompt)
            assert arrived.wait(10)
            return json.dumps({'entries': [{'name':'Ren','mention':'Ren','field':'mention','value':'',
                                            'basis':'direct','quote':'Ren spoke.','offset':None}]})
        return {'model':'fixture', 'provider':'custom_api'}, generate
    monkeypatch.setattr(preparation_api, 'provider', provider)
    html = r"""<meta charset=utf-8><iframe src="/"></iframe><script>
    const fr=document.querySelector('iframe'), win=()=>fr.contentWindow, get=id=>fr.contentDocument.getElementById(id);
    const sleep=ms=>new Promise(r=>setTimeout(r,ms));
    const wait=async(test)=>{for(let n=0;n<160;n++){if(await test())return;await sleep(50);}
      throw Error('Timed out: '+test+' / '+(get('characterCounts')?.textContent || get('status')?.textContent));};
    const set=(id,value)=>{const e=get(id);e.value=value;e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));};
    function upload(name,text){const dt=new DataTransfer();dt.items.add(new File([text],name));get('fileInput').files=dt.files;get('fileInput').dispatchEvent(new Event('change',{bubbles:true}));}
    const counts=(cards,pending)=>new RegExp('Confirmed cards: '+cards+' .*Awaiting review: '+pending).test((get('characterCounts')?.textContent||'').replace(/[\u2068\u2069]/g,''));
    async function run(){

      win().eval("tolmachPrefs.setItem('glossaryBackend','custom_api');tolmachPrefs.setItem('glossaryApiModel','fixture')");
      get('glossaryOptionsBtn').click();set('targetLanguage','ru');upload('First.txt','Ren spoke.');
      await wait(()=>win().eval('!!selectedDocumentFingerprint'));set('sharedGlossaryName','North');
      await wait(()=>counts(0,0)&&!get('useCharacterCards').disabled);
      if(!get('prepareCharacters').disabled || !get('characterWorkspace').inert)throw Error('Subsystem should start disabled');
      get('useCharacterCards').click();
      if(get('acceptCharacterRequest'))throw Error('Toggle requested preparation');
      win().dispatchEvent(new Event('focus'));
      get('prepareCharacters').click();await wait(()=>get('cancelCharacterRequest'));get('cancelCharacterRequest').click();
      await wait(()=>counts(0,0)&&!get('prepareCharacters').disabled);
      get('prepareCharacters').click();await wait(()=>get('acceptCharacterRequest'));
      if(!get('characterConfirmMessage').textContent.includes('fixture'))throw Error('Missing provider model');
      get('acceptCharacterRequest').click();
      await wait(()=>get('characterCounts').textContent.includes('Scanning'));
      if(!get('useCharacterCards').disabled || get('characterRail').hidden || get('characterRail').querySelector('p').textContent!==get('operationDetail').textContent)throw Error('Job lock or progress mismatch');
      await fetch('/fixture-release',{method:'POST'});
      await wait(()=>counts(0,1)&&get('prepareCharacters').disabled);
      get('openCharacterCards').click();await wait(()=>get('bookCardDialog').open);
      if(!get('bookCardHeading').textContent.includes('Ren'))throw Error('Review target');
      const choice=get('bookCardDetail').querySelector('select');if(choice)choice.value='new';
      get('bookCardActions').children[1].click();await wait(()=>counts(1,0));
      get('compareBookCards').click();await wait(()=>get('bookCardDialog').open && get('bookCardActions').children.length===1);
      get('bookCardActions').children[0].click();
      await wait(()=>get('bookCardList').textContent.includes(win().i18n.t('cards.linked')));
      if(get('closeBookCard').textContent!==win().i18n.t('update.close'))throw Error('Receipt');
      get('closeBookCard').click();
      fr.src='/';await wait(()=>get('openCharacterCards') && win().eval('!!selectedDocumentFingerprint') && counts(1,0));
      get('glossaryOptionsBtn').click();set('sharedGlossaryName','South');await wait(()=>counts(1,0)&&get('characterCounts').textContent.includes('Not started'));
      upload('Next.txt','Ren returned.');await wait(()=>win().eval("selectedFile?.name==='Next.txt' && !!selectedDocumentFingerprint") && counts(0,0));
      set('sharedGlossaryName','North');await wait(()=>counts(1,0));set('sharedGlossaryName','');await wait(()=>counts(0,0));
      if(!get('useCharacterCards').checked)throw Error('Mode was not restored');
      get('useCharacterCards').click();set('sharedGlossaryName','North');await wait(()=>counts(1,0));
      if(!get('characterWorkspace').inert || !get('prepareCharacters').disabled)throw Error('Disabled mode');
    }
    fr.addEventListener('load',()=>run().then(()=>fetch('/result',{method:'POST',body:'ok'})).catch(e=>fetch('/result',{method:'POST',body:String(e)})),{once:true});
    </script>"""
    with monkeypatch.context() as m:
        original = translator.app.wsgi_app
        def app(env, start):
            if env['PATH_INFO'] == '/fixture-release':
                arrived.set()
                start('204 No Content', [])
                return []
            return original(env,start)
        m.setattr(translator.app, 'wsgi_app', app)
        exercise_page(html,tmp_path)
    assert len(calls) == 1


def test_home_sync_and_update_shared_terms_in_edge(project, tmp_path):
    import shared_glossary
    from terminology import GlossaryTerm
    from character_store import connection

    client, database = project
    manager(client, 'create', 'North')
    with connection(database) as db:
        shared_glossary.store(db, ('North','en','ru'), [GlossaryTerm('Harbor','Гавань','exact')])
    html = r"""<meta charset=utf-8><iframe src="/"></iframe><script>
    async function run(){
      const fr=document.querySelector('iframe'), w=fr.contentWindow, d=fr.contentDocument, get=id=>d.getElementById(id);
      const wait=async(f)=>{for(let n=0;n<150;n++){if(f())return;await new Promise(r=>setTimeout(r,40));}throw Error('Missing: '+f);};
      const set=(id,value)=>{const e=get(id);e.value=value;e.dispatchEvent(new Event('input',{bubbles:true}));};
      get('glossaryOptionsBtn').click();get('targetLanguage').value='ru';get('targetLanguage').dispatchEvent(new Event('change'));
      set('sharedGlossaryName','North');set('glossary','Harbor => Порт | exact\nSignal => Сигнал | exact');
      get('syncSharedGlossaryBtn').click();await wait(()=>get('glossary').value.includes('Harbor => Гавань'));
      if(!get('glossary').value.includes('Signal => Сигнал'))throw Error('New term lost on sync');
      get('updateSharedGlossaryBtn').click();await wait(()=>!get('sharedGlossaryReview').hidden);
      if(!get('sharedGlossaryChangeList').textContent.includes('Signal'))throw Error('Update preview missing');
      get('saveSharedGlossaryChanges').click();await wait(()=>get('sharedGlossaryReview').hidden);
      for(const lc of ['ru','es','fr','zh-CN','ar','en']){
        await w.i18n.setLocale(lc);
        const catalog=await (await fetch('/locales/'+lc+'.json')).json();
        for(const [id,key] of [['prepareBtn','home.prepare'],['prepareCharacters','characters.home_prepare'],['openCharacterCards','characters.home_review']])
          if(get(id).textContent!==catalog[key])throw Error(lc+' '+key);
        if(get('useCharacterCards').role!=='switch' || get('bookCardsTitle').textContent!==catalog['cards.title'])throw Error('Translation option '+lc);
        if(get('sharedGlossaryName').getBoundingClientRect().width<100 || (d.documentElement.dir==='rtl')!==(lc==='ar'))throw Error('Layout '+lc);
      }
    }
    const fr=document.querySelector('iframe');fr.width=915;
    fr.onload=()=>run().then(()=>fetch('/result',{method:'POST',body:'ok'})).catch(e=>fetch('/result',{method:'POST',body:String(e)}));
    </script>"""
    exercise_page(html,tmp_path)
    saved=manager(client,'open','North')['entries']
    assert {(t['source'],t['target']) for t in saved} == {('Harbor','Гавань'),('Signal','Сигнал')}


def exercise_page(html, tmp_path, edge=None):
    if edge is None:
        edge = Path(os.environ.get('ProgramFiles(x86)', '')) / 'Microsoft/Edge/Application/msedge.exe'
    if not edge.is_file():
        pytest.skip('Requires Microsoft Edge')
    finished, outcome = threading.Event(), []
    def app(env, start):
        if env['PATH_INFO'] == '/harness':
            start('200 OK', [('Content-Type','text/html; charset=utf-8')])
            return [html.encode()]
        if env['PATH_INFO'] == '/result':
            outcome.append(env['wsgi.input'].read(int(env['CONTENT_LENGTH'])).decode())
            finished.set()
            start('204 No Content', [])
            return []
        return translator.app(env,start)
    server = make_server('127.0.0.1',0,app,threaded=True)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    browser = subprocess.Popen([str(edge),'--headless=new','--disable-gpu','--no-first-run','--disable-background-networking',
                                '--disable-extensions','--no-proxy-server','--no-default-browser-check',
                                '--user-data-dir='+str(tmp_path/'edge'),f'http://127.0.0.1:{server.server_port}/harness'],
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        assert finished.wait(35) and outcome == ['ok'], outcome
    finally:
        browser.terminate()
        browser.wait(timeout=10)
        server.shutdown()
        thread.join(timeout=5)
