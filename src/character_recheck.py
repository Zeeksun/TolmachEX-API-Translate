"""Explicit checks against corrected cards. Opening a check never writes translated text."""
from dataclasses import asdict
import json
import re

import character_context as context
import character_store as store
import shared_glossary
from terminology import GlossaryTerm, TerminologyManager


def add_schema(conn):
    conn.execute("""CREATE TABLE character_rechecks(
        translation_id INTEGER NOT NULL, stamp TEXT NOT NULL, snapshot TEXT NOT NULL,
        PRIMARY KEY(translation_id,stamp))""")
    conn.execute("""CREATE TABLE character_suggestions(
        translation_id INTEGER NOT NULL, stamp TEXT NOT NULL, chunk_index INTEGER NOT NULL,
        token TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(translation_id,stamp,chunk_index))""")
    conn.execute("""CREATE TRIGGER character_delete_checks AFTER DELETE ON translations BEGIN
        DELETE FROM character_suggestions WHERE translation_id=OLD.id;
        DELETE FROM character_rechecks WHERE translation_id=OLD.id; END""")


def completed(conn, job):
    row = conn.execute('SELECT * FROM translations WHERE id=?',(job,)).fetchone()
    if (not row or row['status'] != 'completed' or not row['final_chunks'] or not context.has_run(conn, job)
            or conn.execute('SELECT locked FROM character_runs WHERE translation_id=?',(job,)).fetchone()[0]):
        raise store.CharacterError('locked',409)
    encoded=conn.execute('SELECT snapshot FROM character_runs WHERE translation_id=?',(job,)).fetchone()[0]
    context.compatible(json.loads(encoded))
    return row


def prepare(conn, job):
    conn.execute('BEGIN')
    row = completed(conn,job)
    frozen = json.loads(conn.execute('SELECT snapshot FROM character_runs WHERE translation_id=?',(job,)).fetchone()[0])
    book = store.book_row(conn, frozen['book'])
    chapters = json.loads(book['chapters'])
    cards, changed, archived = context.card_changes(conn, frozen)
    if archived:
        raise store.CharacterError('shared_missing',409)
    terms = [GlossaryTerm(*r) for r in conn.execute(
        'SELECT source_term,target_term,enforcement_mode,note FROM translation_terms WHERE translation_id=? ORDER BY id',(job,))]
    glossary = {t.source.casefold():t for t in terms}
    coll = None
    if frozen['collection']:
        item = conn.execute('SELECT * FROM character_collections WHERE id=?',(frozen['collection']['id'],)).fetchone()
        coll = {'id':item['id'],'revision':item['revision']}
        glossary.update((t.source.casefold(),t) for t in shared_glossary.load(conn,(item['name'],item['source_lang'],item['target_lang'])))
    terms = TerminologyManager(list(glossary.values()))
    forms = {s.casefold() for c in cards for s in [c['name'],*c['aliases'],*(item['form'] for item in c.get('scopedForms',[]))]}
    canon = {k:asdict(term) for k,term in glossary.items() if k in forms}
    current = {**frozen,'rules':context.RULE_VERSION,'revision':book['revision'],'collection':coll,'cards':cards,'canonical':canon}
    chunks = json.loads(row['original_chunks'])
    mapping = json.loads(row['chunk_chapter_map']) if row['chunk_chapter_map'] else [0]*len(chunks)
    changed_forms = {form for c in [*frozen['cards'], *cards] if c['id'] in changed for form in [c['name'],*c['aliases'],*(item['form'] for item in c.get('scopedForms',[]))]}
    pattern = (re.compile(r'(?<!\w)(?:'+'|'.join(re.escape(f) for f in sorted(changed_forms,key=len,reverse=True))+r')(?!\w)',re.I)
               if changed_forms else None)
    old_refs = {i:json.loads(refs) for i,refs in conn.execute(
        'SELECT chunk_index,context FROM character_chunk_context WHERE translation_id=?',(job,))}
    before = context.frozen_hints(conn,job)
    conn.commit()
    # Selection may scan every chunk of a long book. Do that over the captured
    # inputs without preventing another project's checkpoint from committing.
    scenes = context.Scenes(current,chapters,chunks,mapping)
    affected = {}
    for i,source in enumerate(chunks):
        terminology = terms.prompt_context(source)
        hint,new_refs = scenes.select(i,source)
        refs = old_refs.get(i,[])
        if any(r.get('compact') for r in refs):
            hint=context.render_block(scenes.cards,[dict(r,compact=True) for r in new_refs])
        used = any(r['character'] in changed or any(cid in changed for cid,_ in r['facts']) for r in refs)
        matched = sorted({m.group() for m in pattern.finditer(source)}) if pattern else []
        if before.get(i,'') != hint or used or matched:
            affected[str(i)] = {'terms':terminology,'hint':hint,'oldHint':before.get(i,''),'forms':matched,'previouslyUsed':used}
    packet = {'snapshot':current,'affected':affected}
    stamp = store.digest(packet)
    conn.execute('BEGIN IMMEDIATE')
    completed(conn,job)
    conn.execute('INSERT OR IGNORE INTO character_rechecks VALUES (?,?,?)',(job,stamp,store.dump(packet)))
    return {'stamp':stamp,'count':len(changed),'chunks':[
        {'index':int(i),'forms':data['forms'],'previouslyUsed':data['previouslyUsed']} for i,data in affected.items()]}


def inspect_chunk(conn, job, stamp, index):
    conn.execute('BEGIN')
    row = completed(conn,job)
    found = conn.execute('SELECT snapshot FROM character_rechecks WHERE translation_id=? AND stamp=?',(job,stamp)).fetchone()
    if not found:
        raise store.CharacterError('missing',404)
    packet=json.loads(found[0])
    context.compatible(packet['snapshot'])
    item = packet['affected'].get(str(index))
    if item is None:
        raise store.CharacterError('range',400)
    state = conn.execute('SELECT revision FROM chunk_reviews WHERE translation_id=? AND chunk_index=?',(job,index)).fetchone()
    return {'source':json.loads(row['original_chunks'])[index], 'text':json.loads(row['final_chunks'])[index],
            'source_lang':row['source_lang'],'target_lang':row['target_lang'],'revision':state[0] if state else 0, **item}


def save_suggestion(conn,job,stamp,index,base,text,issues,model,ambiguous):
    conn.execute('BEGIN IMMEDIATE')
    row = completed(conn,job)
    rev = conn.execute('SELECT revision FROM chunk_reviews WHERE translation_id=? AND chunk_index=?',(job,index)).fetchone()
    if json.loads(row['final_chunks'])[index] != base['text'] or (rev[0] if rev else 0) != base['revision']:
        raise store.CharacterError('stale',409)
    facts = {name:[json.loads(line) for line in base[key].splitlines()[1:]]
             for name,key in [('old','oldHint'),('new','hint')]}
    suggestion = {'base':base['text'],'revision':base['revision'],'text':text,'issues':issues,'model':model,'facts':facts,'ambiguous':ambiguous}
    token = store.digest(suggestion)
    conn.execute('INSERT OR REPLACE INTO character_suggestions VALUES (?,?,?,?,?)',(job,stamp,index,token,store.dump(suggestion)))
    return {**suggestion,'token':token}


def accepted_text(conn, job, index, proof, text, revision):
    if not isinstance(proof,dict) or not all(isinstance(proof.get(k),str) for k in ('stamp','token')):
        raise store.CharacterError('invalid')
    completed(conn,job)
    row = conn.execute('SELECT body FROM character_suggestions WHERE translation_id=? AND chunk_index=? AND stamp=? AND token=?',
                       (job,index,proof['stamp'],proof['token'])).fetchone()
    if not row:
        raise store.CharacterError('stale',409)
    suggestion = json.loads(row[0])
    if text != suggestion['base'] or revision != suggestion['revision']:
        raise store.CharacterError('stale',409)
    return suggestion['text']
