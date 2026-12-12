"""Preview, scope identity, concurrency and atomic import of confirmed manual cards."""
import copy
import hashlib

import character_context
import character_store as store
from test_character_database import BOOK, PAIR, character_project, create, enroll, manager, publish, view  # noqa: F401


def exchange(client, action, scope, **payload):
    url='/api/characters/exchange/'+action
    if action=='export':
        return client.get(url,query_string=scope)
    return client.post(url,query_string=scope,json=payload)


def test_scoped_shared_exchange_and_note_opt_in(project):
    client,path=project
    book=enroll(client)
    other=enroll(client,'Other project.')
    manager(client,'create','A');manager(client,'create','B')
    local=create(client,book,facts={'address':{'value':'Captain'},'agreement':{'value':'feminine'}})
    publish(client,book,local,'A')
    assert 'address' not in view(client,other,'A')['cards'][0]['facts']
    url=f'/api/characters/books/{book}/sync/'
    payload={'id':local,'publishNotes':True}
    confirmation=client.post(url+'preview?shared=A',json=payload).json['confirmation']
    assert client.post(url+'apply?shared=A',json={**payload,'confirmation':confirmation}).status_code==200
    packet=exchange(client,'export',{**PAIR,'shared':'A'}).json
    assert packet['cards'][0]['facts']['address']['value']=='Captain'
    scope={**PAIR,'shared':'B'}
    plan=exchange(client,'preview',scope,packet=packet).json
    assert plan['independentCopy'] and not view(client,other,'B')['cards']
    target=plan['changes'][0]['id'];assert target!=packet['cards'][0]['id']
    choice={'packet':packet,'selected':[target],'confirmation':plan['confirmation']}
    assert exchange(client,'apply',scope,**choice).status_code==409
    assert exchange(client,'apply',scope,**choice,copyConfirmed=True).status_code==200
    assert view(client,other,'B')['cards'][0]['id']==target
    second=exchange(client,'preview',scope,packet=packet).json
    assert second['changes'][0]['state']=='same'
    updated=copy.deepcopy(packet);updated['cards'][0]['facts']['address']['value']='Admiral'
    proposal=exchange(client,'preview',scope,packet=updated).json
    assert proposal['changes'][0]['state']=='changed' and proposal['changes'][0]['before']['facts']['address']['value']=='Captain'
    with store.connection(path) as conn:
        job=conn.execute("INSERT INTO translations(filename,source_lang,target_lang,model,status) VALUES ('other','en','ru','local','in_progress')").lastrowid
        character_context.freeze(conn,job,hashlib.sha256(b'Other project.').hexdigest(),'en','ru','other',['Other project.'],('B','en','ru'),[])
        conn.execute("UPDATE translations SET status='stage1_completed' WHERE id=?",(job,))
    chosen={'packet':updated,'selected':[target],'confirmation':proposal['confirmation'],'copyConfirmed':True}
    assert exchange(client,'apply',scope,**chosen).status_code==409
    with store.connection(path) as conn:
        conn.execute("UPDATE translations SET status='completed' WHERE id=?",(job,))
    assert exchange(client,'apply',scope,**chosen).status_code==200
    assert exchange(client,'apply',scope,**chosen).status_code==409
    assert view(client,other,'A')['cards'][0]['facts']['address']['value']=='Captain'
    assert view(client,other,'B')['cards'][0]['facts']['address']['value']=='Admiral'


def test_book_exchange_preserves_evidence_and_unselected_fields(project):
    client,_=project
    book=enroll(client);other=enroll(client,'Different text.')
    first=create(client,book,evidence=[{'chapter':1,'offset':8,'quote':'Ren','field':'mention'}])
    second=create(client,book,name='Another')
    scope={'book':book}
    packet=exchange(client,'export',scope).json
    assert packet['scope']['fingerprint']==hashlib.sha256(BOOK.encode()).hexdigest()
    assert exchange(client,'preview',{'book':other},packet=packet).status_code==409
    bad=copy.deepcopy(packet);bad['cards'][0]['evidence'][0]['offset']=0
    assert exchange(client,'preview',scope,packet=bad).status_code==400
    cycle=copy.deepcopy(packet);cycle['cards'][0]['parent']=second;cycle['cards'][1]['parent']=first
    assert exchange(client,'preview',scope,packet=cycle).status_code==409
    for card in packet['cards']:card['aliases']=['Imported']
    plan=exchange(client,'preview',scope,packet=packet).json
    assert all(c['state']=='changed' for c in plan['changes'])
    response=exchange(client,'apply',scope,packet=packet,confirmation=plan['confirmation'],selected=[first])
    assert response.json=={'count':1}
    cards=view(client,book)['cards']
    assert cards[0]['evidence']==packet['cards'][0]['evidence'] and cards[0]['aliases']==['Imported']
    assert cards[1]['aliases']==[]
