"""Preview and explicitly import confirmed cards into the currently selected scope."""
import json
import re
import uuid

import character_store as store


FORMAT = 'TolmachEX.characters'


def identity(value):
    if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{32}',value):
        raise store.CharacterError('invalid')
    return value


def target(conn, query):
    if query.get('shared'):
        scope=(query.get('shared'),query.get('sourceLanguage'),query.get('targetLanguage'))
        coll=store.collection(conn,scope)
        return {'kind':'shared','id':coll['id'],'name':scope[0],'source':scope[1],'target':scope[2]},coll['revision'],None
    book=store.book_row(conn,query.get('book'))
    return {'kind':'book','id':book['id'],'name':book['title'],'source':book['source_lang'],'target':book['target_lang'],
            'fingerprint':book['fingerprint'],'textHash':book['text_hash']},book['revision'],json.loads(book['chapters'])


def records(conn, scope):
    if scope['kind']=='book':
        return store.load_cards(conn,scope['id'])
    return [{k:c[k] for k in ('id','name','aliases','facts','evidence','parent')} for c in store.shared_cards(conn,scope['id'])]


def export(conn, query):
    conn.execute('BEGIN')
    scope,_,_=target(conn,query)
    cards=records(conn,scope)
    extended=any('scope' in f or f.get('override') for c in cards for f in c['facts'].values())
    return {'format':FORMAT,'version':2 if extended else 1,'scope':scope,'cards':cards}


def checked_packet(packet, scope, chapters):
    if not isinstance(packet,dict) or packet.get('format')!=FORMAT or packet.get('version') not in (1,2):
        raise store.CharacterError('invalid')
    origin=packet.get('scope')
    if not isinstance(origin,dict) or any(scope[k]!=origin.get(k) for k in ('kind','source','target')):
        raise store.CharacterError('binding_conflict',409)
    identity(origin.get('id'))
    if scope['kind']=='book' and any(scope[k]!=origin.get(k) for k in ('fingerprint','textHash')):
        raise store.CharacterError('source_changed',409)
    if not isinstance(packet.get('cards'),list):
        raise store.CharacterError('invalid')
    incoming={}
    for record in packet['cards']:
        if not isinstance(record,dict) or set(record)-{'scopedForms','nameScoped','muted'}!={'id','name','aliases','facts','evidence','parent'}:
            raise store.CharacterError('invalid')
        key=identity(record['id'])
        if key in incoming:
            raise store.CharacterError('invalid')
        if scope['kind']=='shared' and (record['parent'] or record['evidence'] or record.get('scopedForms') or record.get('muted')):
            raise store.CharacterError('invalid')
        # Shared facts are book independent. The common validator verifies their
        # type and length without accepting source citations from another book.
        body=store.validate(store.without_descriptions(record),chapters if chapters is not None else [''])
        if scope['kind']=='shared':
            for fact in body['facts'].values():
                if fact.get('override') or store.restricted(fact,1):
                    raise store.CharacterError('invalid')
                fact.pop('from',None);fact.pop('to',None);fact.pop('scope',None)
        incoming[key]={'id':key,'parent':identity(record['parent']) if record['parent'] is not None else None,**body}
    for record in incoming.values():
        parents=set()
        parent=record['parent']
        while parent:
            if parent==record['id'] or parent in parents or parent not in incoming:
                raise store.CharacterError('merge',409)
            parents.add(parent);parent=incoming[parent]['parent']
    return origin,incoming


def imported(conn, query, payload, apply):
    if not isinstance(payload,dict):
        raise store.CharacterError('invalid')
    conn.execute('BEGIN IMMEDIATE' if apply else 'BEGIN')
    scope,revision,chapters=target(conn,query)
    origin,incoming=checked_packet(payload.get('packet'),scope,chapters)
    foreign = scope['kind']=='shared' and scope['id'] != origin['id']
    current={c['id']:c for c in records(conn,scope)}
    preview=[]
    for source_id,record in incoming.items():
        key=uuid.uuid5(uuid.NAMESPACE_URL,'TolmachEX/'+scope['id']+'/'+origin['id']+'/'+source_id).hex if foreign else source_id
        after={**record,'id':key}
        before=current.get(key)
        for field,fact in after['facts'].items():
            old = before and before['facts'].get(field)
            # Ignore incoming authority. Preserve the trusted local provenance
            # only if the saved value and its applicability coincide.
            if old and dict(old,author='user',protected=True)==fact:
                after['facts'][field]=old
            else:
                fact['author']='import'
        preview.append({'id':key,'state':'new' if before is None else 'same' if before==after else 'changed',
                        'before':before,'after':after,
                        'homonym': before is None and any(c['name'].casefold()==after['name'].casefold() for c in current.values())})
    token=store.digest([scope,revision,payload['packet']])
    if not apply:
        return {'scope':scope,'origin':origin,'independentCopy':foreign,'changes':preview,'confirmation':token}
    if payload.get('confirmation')!=token:
        raise store.CharacterError('stale',409)
    selected=payload.get('selected')
    eligible={c['id']:c for c in preview if c['state']!='same'}
    if not isinstance(selected,list) or not selected or not all(isinstance(s,str) and s in eligible for s in selected):
        raise store.CharacterError('invalid')
    if foreign and payload.get('copyConfirmed') is not True:
        raise store.CharacterError('binding_conflict',409)
    chosen=[eligible[key]['after'] for key in dict.fromkeys(selected)]
    if scope['kind']=='shared':
        store.guard_collection(conn,scope['id'])
        for card in chosen:
            body={k:card[k] for k in ('name','aliases','facts','evidence')}
            # An imported ID must never update a row belonging to another collection.
            existing=conn.execute('SELECT collection_id FROM character_shared_cards WHERE id=?',(card['id'],)).fetchone()
            if existing and existing[0]!=scope['id']:
                raise store.CharacterError('binding_conflict',409)
            conn.execute("""INSERT INTO character_shared_cards(id,collection_id,body) VALUES (?,?,?)
                        ON CONFLICT(id) DO UPDATE SET body=excluded.body""",(card['id'],scope['id'],store.dump(body)))
        conn.execute('UPDATE character_collections SET revision=revision+1 WHERE id=?',(scope['id'],))
    else:
        if conn.execute('SELECT 1 FROM character_runs WHERE book_id=? AND locked=1',(scope['id'],)).fetchone():
            raise store.CharacterError('locked',409)
        # Check the final graph, including local records the importer kept.
        merged={**current,**{c['id']:c for c in chosen}}
        for card in merged.values():
            parent=card['parent']; seen={card['id']}
            while parent:
                if parent not in merged or parent in seen:
                    raise store.CharacterError('merge',409)
                seen.add(parent);parent=merged[parent]['parent']
        for card in chosen:
            other=conn.execute('SELECT book_id FROM character_cards WHERE id=?',(card['id'],)).fetchone()
            if other and other[0]!=scope['id']:
                raise store.CharacterError('binding_conflict',409)
            body={k:card[k] for k in ('name','aliases','facts','evidence')}
            for field in ('scopedForms','nameScoped'):
                if card.get(field):
                    body[field]=card[field]
            conn.execute("""INSERT INTO character_cards(id,book_id,body) VALUES (?,?,?)
                        ON CONFLICT(id) DO UPDATE SET body=excluded.body""",(card['id'],scope['id'],store.dump(body)))
        for card in chosen:
            conn.execute('UPDATE character_cards SET parent=? WHERE id=?',(card['parent'],card['id']))
        conn.execute('UPDATE character_books SET revision=revision+1 WHERE id=?',(scope['id'],))
    return {'count':len(chosen)}
