"""Character identity, glossary ownership and manual evidence use only synthetic books."""
import hashlib
import io
import sqlite3

import pytest

import character_store as store
import shared_glossary
import translator
from terminology import GlossaryTerm


PAIR = {'sourceLanguage': 'en', 'targetLanguage': 'ru'}
BOOK = 'Captain Ren answered.\n\nRen watched the tide.'


@pytest.fixture(name="project")
def character_project(tmp_path, monkeypatch):
    path = tmp_path / 'translations.db'
    monkeypatch.setattr(translator, 'DB_PATH', str(path))
    monkeypatch.setattr(translator, 'UPLOAD_FOLDER', str(tmp_path))
    translator.init_db()
    return translator.app.test_client(), path


def enroll(client, text=BOOK):
    response = client.post('/api/characters/books', data={**PAIR, 'file': (io.BytesIO(text.encode()), 'synthetic.txt')})
    assert response.status_code == 200, response.data
    return response.json['id']


def view(client, book, shared=''):
    r = client.get('/api/characters/books/' + book, query_string={'shared': shared})
    assert r.status_code == 200, r.data
    return r.json


def create(client, book, name='Ren', **body):
    r = client.post('/api/characters/books/'+book+'/create', json={'revision': view(client, book)['revision'],
                    'card': {'name': name, **body}})
    assert r.status_code == 200, r.data
    return r.json['id']


def manager(client, action, name, **extra):
    r = client.post('/api/glossary-manager/'+action, json={**PAIR, 'name':name, **extra})
    assert r.status_code == 200, r.data
    return r.json


def publish(client, book, card, glossary):
    url = f'/api/characters/books/{book}/sync/'
    payload = {'id': card}
    preview = client.post(url+'preview', query_string={'shared': glossary}, json=payload)
    assert preview.status_code == 200, preview.data
    assert client.post(url+'apply', query_string={'shared': glossary}, json=payload).status_code == 409
    r = client.post(url+'apply', query_string={'shared': glossary}, json={**payload, 'confirmation': preview.json['confirmation']})
    assert r.status_code == 200, r.data


def test_short_form_canon_in_local_and_shared_editor(project):
    client, path = project
    book = enroll(client)
    manager(client, 'create', 'Series')
    card = create(client, book, 'Ren Silva', aliases=['Silva', 'Harbour pilot'])
    publish(client, book, card, 'Series')
    full = GlossaryTerm('Ren Silva', 'Рен Силва')
    with store.connection(path) as conn:
        shared_glossary.store(conn, ('Series', 'en', 'ru'), [full])
    def shared_card():
        return client.get('/api/characters/shared', query_string={**PAIR, 'name':'Series'}).json['cards'][0]
    for data in (view(client, book, 'Series')['cards'][0], shared_card()):
        assert data['missingShortForms'] == ['Silva']
        assert data['translations'] == {'Ren Silva':'Рен Силва'}
    assert view(client, book)['cards'][0]['missingShortForms'] == []
    with store.connection(path) as conn:
        shared_glossary.store(conn, ('Series', 'en', 'ru'), [full, GlossaryTerm('Silva', 'Силва')])
    assert shared_card()['missingShortForms'] == []
    assert view(client, book, 'Series')['cards'][0]['translations']['Silva'] == 'Силва'


def test_recoverable_legacy_migration_and_atomic_failure(project, monkeypatch):
    _, path = project
    with sqlite3.connect(path) as conn:
        shared_glossary.store(conn, ('Legacy','en','ru'), [GlossaryTerm('Ren','Рен')])
        conn.execute("INSERT INTO translations(filename,source_lang,target_lang,model,status,draft_chunks) VALUES ('old','en','ru','stub','interrupted','[]')")
    with monkeypatch.context() as m:
        m.setattr(store,'SCHEMA', (*store.SCHEMA, 'INVALID MIGRATION'))
        with pytest.raises(sqlite3.Error), store.connection(path):
            pass
    with sqlite3.connect(path) as conn:
        assert not store.exists(conn)
    with sqlite3.connect(str(path)+'.before-characters-v1') as copy:
        assert copy.execute('SELECT status FROM translations').fetchone()[0] == 'interrupted'
    with store.connection(path) as conn:
        original = store.collection(conn, ('Legacy','en','ru'))
    with store.connection(path) as conn:
        assert original == store.collection(conn, ('Legacy','en','ru'))
        assert conn.execute('SELECT target_term FROM shared_glossary_terms').fetchone()[0] == 'Рен'


def test_scopes_copy_switch_archive_and_recreate(project):
    client, path = project
    one, two = enroll(client), enroll(client, 'A second novel.')
    a = manager(client,'create','A')
    manager(client,'create','B')
    ida = view(client, one, 'A')['collection']['id']
    idb = view(client, one, 'B')['collection']['id']
    assert ida != idb
    assert view(client, one, 'A')['cards'] == []
    local = create(client, one, facts={'agreement':{'value':'женский род'},'address':{'value':'Captain'}})
    publish(client, one, local, 'A')
    assert len(view(client, one)['cards']) == 1
    assert [c['name'] for c in view(client, two, 'A')['cards']] == ['Ren']
    assert view(client, two, 'B')['cards'] == []
    assert [c['id'] for c in view(client, one, 'B')['cards']] == [local]
    assert client.post(f'/api/characters/books/{one}/sync/preview?shared=B', json={'id':local}).status_code == 409
    renamed = manager(client,'rename','A',newName='Renamed', revision=a['revision'])
    assert view(client, one,'Renamed')['collection']['id'] == ida
    for target, with_cards in [('Fresh', False), ('Copied', True)]:
        manager(client,'copy','Renamed',newName=target, revision=renamed['revision'],copyCharacters=with_cards)
        cloned = view(client, two,target)
        assert cloned['collection']['id'] != ida and bool(cloned['cards']) == with_cards
    # The explicit copy preserves its own facts, and does not disable updates
    # in the original shared glossary or import the character into Fresh.
    visible = view(client,one,'Renamed')['cards']
    assert len(visible)==1 and not visible[0].get('bindingConflict')
    assert client.post(f'/api/characters/books/{one}/save',json={'id':local,'revision':1,
                       'card':{'name':'Ren','facts':{'agreement':{'value':'clarified'}}}}).status_code==200
    # A renamed collection still protects existing user facts on the legacy route.
    url=f'/api/characters/books/{one}/sync/'
    preview=client.post(url+'preview?shared=Renamed',json={'id':local}).json
    assert preview['conflicts'][0]['fields']==['agreement']
    assert client.post(url+'apply?shared=Renamed',json={'id':local,'confirmation':preview['confirmation']}).status_code==409
    params={**PAIR,'name':'Renamed'}
    data=client.get('/api/characters/shared',query_string=params).json
    assert data['cards'][0]['facts']['agreement']['value']=='женский род'
    assert client.post('/api/characters/shared/save',query_string=params,json={
        'id':data['cards'][0]['id'],'collection':data['collection'],
        'card':{'name':'Ren','facts':{'agreement':{'value':'clarified'}}}}).status_code==200
    assert view(client,two,'Renamed')['cards'][0]['facts']['agreement']['value']=='clarified'
    assert view(client,two,'Copied')['cards'][0]['facts']['agreement']['value']=='женский род'
    assert not view(client,two,'Fresh')['cards']
    manager(client,'delete','Renamed',revision=renamed['revision'])
    manager(client,'create','Renamed')
    assert view(client,two,'Renamed')['cards'] == []
    assert view(client,two,'Renamed')['collection']['id'] != ida
    with sqlite3.connect(path) as conn:
        assert conn.execute('SELECT archived FROM character_collections WHERE id=?',(ida,)).fetchone() == (1,)
        assert conn.execute('SELECT count(*) FROM character_shared_cards WHERE collection_id=?',(ida,)).fetchone() == (1,)


def test_card_evidence_canonical_priority_merge_split_stale(project):
    client, path = project
    book = enroll(client)
    url = '/api/characters/books/'+book+'/'
    with sqlite3.connect(path) as conn:
        translator._store_workspace_glossary(conn,(hashlib.sha256(BOOK.encode()).hexdigest(),'en','ru'),'Ren => Рэн | preferred')
        shared_glossary.store(conn, ('Series','en','ru'), [GlossaryTerm('Ren','Рен')])
    first = create(client, book, aliases=['Captain'], evidence=[{'chapter':1,'offset':8,'quote':'Ren','field':'mention'}])
    second = create(client, book, name='Ren')
    publish(client,book,first,'Series')
    proposed = client.post(url+'sync/preview?shared=Series',json={'id':second}).json
    assert len(proposed['homonyms'])==1 and proposed['previous'] is None
    publish(client,book,second,'Series')
    inherited = view(client,enroll(client,'A separate synthetic book.'),'Series')['cards']
    assert len(inherited)==2 and len({c['id'] for c in inherited})==2
    assert {c['originCard'] for c in inherited}=={first,second}
    assert client.get(url+'chapter/1').json['text'][8:11] == 'Ren'
    assert view(client,book,'Series')['cards'][0]['translations']['Ren'] == 'Рен'
    assert view(client,book)['cards'][0]['translations']['Ren'] == 'Рэн'
    assert client.post(url+'merge', json={'id':first,'parent':second,'revision':1}).status_code == 409
    assert client.post(url+'merge', json={'id':first,'parent':second,'revision':2}).status_code == 200
    assert client.post(url+'split', json={'id':first,'revision':3}).status_code == 200
    cards = view(client,book)['cards']
    assert [c['id'] for c in cards] == [first,second] and cards[0]['evidence'][0]['offset']==8
    assert client.post(url+'save', json={'id':first,'revision':4,'card':{'name':'Ren','evidence':[{'chapter':1,'offset':0,'quote':'invented'}]}}).status_code == 400
