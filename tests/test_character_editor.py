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
    book = enroll(client)
    manager(client,'create','A')
    html = """<meta charset=utf-8><iframe src="/glossary-manager.html#characters"></iframe><script>
    async function run() {
      const d=document.querySelector('iframe').contentDocument;
      const get=id=>d.getElementById(id);
      const wait=async test=>{for(let n=0;n<160;n++){if(test())return;await new Promise(r=>setTimeout(r,50));}throw Error('timed out: '+test+' / '+get('status').textContent);};
      await wait(()=>get('char-book')?.options.length>1);
      get('char-book').value='BOOKID';get('char-book').dispatchEvent(new Event('change'));
      await wait(()=>!get('char-new').disabled);
      get('char-new').click();get('char-name').value='Ren';get('cf-agreement').value='женский род';
      get('char-sources').open=true;await wait(()=>get('char-source-text').value.includes('Captain'));
      get('char-source-text').setSelectionRange(8,11);get('char-anchor').click();
      get('char-form').requestSubmit();
      await wait(()=>get('char-list').innerText.includes('Ren') && !get('char-form').hidden);
      get('char-sources').open=true;await wait(()=>get('char-evidence').innerText.includes('Ren'));
      await document.querySelector('iframe').contentWindow.i18n.setLocale('ar');
      if(d.documentElement.dir!=='rtl')throw Error('RTL');
      get('char-exchange').open=true;get('char-exchange-export').click();
      await wait(()=>!get('char-exchange-action').hidden && get('char-exchange-view').textContent.includes('Ren'));
      get('library').querySelector('button').click();
      await wait(()=>get('char-scope').textContent==='A' && !get('character-panel').hidden);
      get('char-terms').click();if(!get('character-panel').hidden)throw Error('tab');
    }
    document.querySelector('iframe').onload=()=>run().then(()=>fetch('/result',{method:'POST',body:'ok'})).catch(e=>fetch('/result',{method:'POST',body:String(e)}));
    </script>""".replace('BOOKID', book)
    exercise_page(html, tmp_path, edge)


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
