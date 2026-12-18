"""Explicit character edits and additive publication from approved book records only."""
from collections import defaultdict
import uuid

import logging
import character_drafts as drafts
import character_store as store
import shared_glossary
from terminology import GlossaryTerm, TerminologyManager


def term_for(name, value, old):
    target = store.clean(value, 300, True)
    term = GlossaryTerm(name, target, old.mode, old.note) if old else GlossaryTerm(name, target)
    try:
        if TerminologyManager.from_text(shared_glossary.to_text([term])).terms != [term]:
            raise ValueError
    except ValueError:
        raise store.CharacterError('invalid')
    return term


def workspace(conn, book):
    context = (book['fingerprint'], book['source_lang'], book['target_lang'])
    row = conn.execute("""SELECT glossary,revision FROM workspace_glossaries
                          WHERE document_fingerprint=? AND source_lang=? AND target_lang=?""", context).fetchone()
    return (context, *(row or ('', None)))


def term_edits(payload, body):
    edits=payload.get('termEdits',{})
    if not isinstance(edits,dict) or not isinstance(payload.get('confirmedTerms',{}),dict):
        raise store.CharacterError('invalid')
    if 'translation' in payload:
        edits={**edits,body['name']:payload['translation']}
    if set(edits)-{body['name'],*body['aliases']} or len({n.casefold() for n in edits})!=len(edits):
        raise store.CharacterError('invalid')
    return edits


def edit_local_term(conn, book, payload):
    if 'translation' not in payload and not payload.get('termEdits'):
        return
    context, raw, revision = workspace(conn, book)
    if revision != payload.get('termRevision'):
        raise store.CharacterError('stale', 409)
    body=payload['card']
    edits=term_edits(payload,dict(name=body['name'].strip(),aliases=body.get('aliases',[])))
    lines = raw.splitlines(keepends=True)
    found = defaultdict(list)
    try:
        for i, line in enumerate(lines):
            for term in TerminologyManager.from_text(line).terms:
                found[term.source.casefold()].append((i,term))
    except ValueError:
        raise store.CharacterError('invalid')
    additions=[]
    for name,value in edits.items():
        matches=found[name.casefold()]
        if len(matches)>1:
            raise store.CharacterError('invalid')
        index,old=matches[0] if matches else (None,None)
        if (old and old.target!=value and (payload.get('previousName')!=name or 'termEdits' in payload)
                and payload.get('confirmedTerms',{}).get(name)!=old.target):
            raise store.CharacterError('stale',409)
        text=shared_glossary.to_text([term_for(old.source if old else name,value,old)])
        if old:
            lines[index]=text+lines[index][len(lines[index].rstrip('\r\n')):]
        else:
            additions.append(text)
    text=''.join(lines)
    if additions:
        text+='\n' if text and not text.endswith(('\n','\r')) else ''
        text+='\n'.join(additions)
    conn.execute("""INSERT INTO workspace_glossaries(document_fingerprint,source_lang,target_lang,glossary,updated_at)
                    VALUES(?,?,?,?,CURRENT_TIMESTAMP) ON CONFLICT(document_fingerprint,source_lang,target_lang)
                    DO UPDATE SET glossary=excluded.glossary,updated_at=CURRENT_TIMESTAMP,revision=revision+1""",
                 (*context, text))


def edit_shared(conn, scope, action, payload):
    conn.execute('BEGIN IMMEDIATE')
    coll = store.collection(conn, scope)
    if not isinstance(payload, dict) or payload.get('collection') != coll:
        raise store.CharacterError('stale', 409)
    cid = coll['id']
    store.guard_collection(conn, cid)
    cards = store.shared_cards(conn, cid)
    item = payload.get('id')
    old = next((c for c in cards if c['id'] == item), None)
    if action != 'create' and not old:
        raise store.CharacterError('missing', 404)
    if action == 'delete':
        # Invalidate open book views too. No term, local body or frozen run is deleted.
        conn.execute("""UPDATE character_books SET revision=revision+1 WHERE id IN (
            SELECT book FROM character_overlays WHERE shared=? AND collection=?
            UNION SELECT origin_book FROM character_shared_cards WHERE id=?
            UNION SELECT book_id FROM character_cards c JOIN character_distinct d ON c.id=d.local WHERE d.shared=?
        )""",(item,cid,item,item))
        conn.execute('DELETE FROM character_overlays WHERE shared=? AND collection=?', (item, cid))
        conn.execute('DELETE FROM character_shared_cards WHERE id=? AND collection_id=?', (item, cid))
    elif action in ('save', 'create'):
        body = store.validate(payload.get('card'), [''])
        if body['evidence'] or body.get('scopedForms') or body.get('muted') or incompatible(body['facts']):
            raise store.CharacterError('invalid')
        for field, fact in body['facts'].items():
            if store.restricted(fact,1) or fact.get('override'):
                raise store.CharacterError('invalid')
            fact.pop('scope',None)
            fact.pop('from',None)
            fact.pop('to',None)
            prior = old and old['facts'].get(field)
            if prior and prior['value'] == fact['value']:
                body['facts'][field] = prior
        edits=term_edits(payload,body)
        if edits:
            if shared_glossary.revision(conn, scope) != payload.get('termRevision'):
                raise store.CharacterError('stale',409)
            terms={t.source.casefold():t for t in shared_glossary.load(conn,scope)}
            changed=[]
            for name,value in edits.items():
                term=terms.get(name.casefold())
                if term and term.target==value:
                    continue
                if term and payload.get('confirmedTerms',{}).get(name)!=term.target:
                    raise store.CharacterError('term_confirmation',409)
                changed.append(term_for(term.source if term else name,value,term))
            if changed:
                shared_glossary.store(conn,scope,changed)
        if action == 'create':
            item = uuid.uuid4().hex
            conn.execute('INSERT INTO character_shared_cards VALUES (?,?,?,NULL,NULL)', (item,cid,store.dump(body)))
        else:
            conn.execute('UPDATE character_shared_cards SET body=? WHERE id=?', (store.dump(body),item))
    else:
        raise store.CharacterError('invalid')
    conn.execute('UPDATE character_collections SET revision=revision+1 WHERE id=?', (cid,))
    return item


def equivalent(field, a, b):
    if field=='agreement':
        from character_prepare import AGREEMENT
        return AGREEMENT.get(a,a)==AGREEMENT.get(b,b)
    if field=='pronouns':
        return forms(a)==forms(b)
    if field=='number':
        return drafts.key(a)==drafts.key(b)
    return a.strip()==b.strip()


def forms(value):
    import re
    return set(filter(None,re.split(r'[/,\s]+',value.casefold())))


def pronoun_union(left,right):
    from character_catalog import PRONOUNS
    both=forms(left)|forms(right)
    for family in PRONOUNS:
        if both and both.issubset(family):
            return '/'.join(w for w in family if w in both)


def covers(field, current, proposed):
    return equivalent(field,current,proposed) or (
        field=='pronouns' and forms(proposed)<=forms(current))


def incompatible(facts):
    # Compare grammatical hints only. Pronouns never establish a person's identity.
    from character_catalog import family
    from character_prepare import AGREEMENT
    values={k:f['value'] for k,f in facts.items()}
    agreement=values.get('agreement')
    gender=next((i for i,k in enumerate(('masculine','feminine'))
                 if agreement in (k,AGREEMENT[k])),None)
    families={family(w) for w in forms(values.get('pronouns',''))} & {0,1}
    conflict=set()
    if len(families)>1:
        conflict.add('pronouns')
    if families and gender is not None and gender not in families:
        conflict.update(('agreement','pronouns'))
    if values.get('number')=='plural':
        if gender is not None:
            conflict.update(('agreement','number'))
        if families:
            conflict.update(('pronouns','number'))
    return conflict


def same_range(a,b,count):
    if not store.restricted(a,count) and not store.restricted(b,count):
        return True
    return all(a.get(k)==b.get(k) for k in ('from','to','scope','spans'))


def link(conn,book,shared,data):
    """Correct a link without rewriting the publication's historical origin."""
    conn.execute('BEGIN IMMEDIATE')
    detail=store.details(conn,book,shared)
    if not shared or data.get('collection')!=detail['collection'] or data.get('revision')!=detail['revision']:
        raise store.CharacterError('stale',409)
    if any(lock['local'] for lock in detail['locks']):
        raise store.CharacterError('locked',409)
    cid=detail['collection']['id']
    local,target=data.get('id'),data.get('target')
    action=data.get('action')
    card=next((c for c in detail['cards'] if c['id']==local and not c.get('inherited')),None)
    common=store.shared_cards(conn,cid)
    if (not card or card.get('parent') or action not in ('link','distinct','unlink')
            or not any(c['id']==target for c in common)):
        raise store.CharacterError('invalid')
    links=store.links_for(conn,book,cid,common)
    old=links.get(local)
    if card.get('bindingConflict') or (action=='unlink' and old!=target):
        raise store.CharacterError('binding_conflict',409)
    local_ids={c['id'] for c in detail['cards'] if not c.get('inherited')}
    if action=='link' and any(v==target and k!=local and k in local_ids for k,v in links.items()):
        raise store.CharacterError('binding_conflict',409)
    if old and (action=='link' or old==target):
        conn.execute('DELETE FROM character_overlays WHERE local=? AND book=?',(local,book))
        conn.execute('INSERT OR IGNORE INTO character_distinct VALUES(?,?)',(local,old))
    if action=='link':
        conn.execute('DELETE FROM character_distinct WHERE local=? AND shared=?',(local,target))
        conn.execute('INSERT INTO character_overlays VALUES(?,?,?,?)',(book,cid,target,local))
    else:
        conn.execute('INSERT OR IGNORE INTO character_distinct VALUES(?,?)',(local,target))
    conn.execute('UPDATE character_books SET revision=revision+1 WHERE id=?',(book,))
    return {'revision':detail['revision']+1}


def project(conn, detail, shared, *, apply=False, only=None, notes=False, stamp=None, independent=False, cards_only=False, selection=None):
    """Plan all rows against one immutable index. Commit exactly that plan."""
    from character_catalog import variants
    from character_identity import book_form, collective
    book=detail['id']
    local=[c for c in detail['cards'] if not c.get('inherited')]
    _,raw,detail['termRevision']=workspace(conn,store.book_row(conn,book))
    try:
        terms={t.source.casefold():t.target for t in TerminologyManager.from_text(raw).terms}
    except ValueError:
        if apply:
            raise store.CharacterError('invalid')
        terms={}
    for c in local:
        if collective(c['name']):
            c['collective']=True
        c['localTranslations']={n:terms[n.casefold()] for n in [c['name'],*c['aliases']] if n.casefold() in terms}
        c['localTranslation']=terms.get(c['name'].casefold(),'')
    if not shared:
        if apply:
            raise store.CharacterError('shared_missing',409)
        return
    scope=(shared,detail['sourceLanguage'],detail['targetLanguage'])
    coll=detail['collection']
    cid=coll['id']
    detail['sharedRevision']=shared_glossary.revision(conn,scope)
    token=store.digest([book,detail['revision'],coll,detail['termRevision'],detail['sharedRevision'],
                        detail.get('pendingDigest')])
    detail['publishStamp']=token
    if stamp is not None and stamp!=token:
        raise store.CharacterError('stale',409)
    if apply:
        store.guard_collection(conn,cid)
        if any(lock['local'] for lock in detail['locks']):
            raise store.CharacterError('locked',409)
    canon={t.source.casefold():t.target for t in shared_glossary.load(conn,scope)}
    existing={c['id']:c for c in store.shared_cards(conn,cid)}
    links=store.links_for(conn,book,cid,existing.values())
    distinct=store.excluded_pairs(conn,book)
    owners,names,short=defaultdict(set),defaultdict(set),defaultdict(set)
    for target,c in existing.items():
        for form in [c['name'],*c['aliases']]:
            names[drafts.key(form)].add(target)
        for word in variants(c['name']):
            short[drafts.key(word)].add(target)
    parents={c['parent'] for c in local}
    for c in local:
        if not c.get('parent'):
            for n in [c['name'],*c['aliases']]:
                owners[drafts.key(n)].add(c['id'])
    if only is not None and not any(c['id']==only for c in local):
        raise store.CharacterError('stale',409)
    if selection is not None and (not stamp or not isinstance(selection,dict)
            or any(not isinstance(fields,dict) or any(k not in store.BOOK_GRAMMAR or op not in ('skip','replace')
                    for k,op in fields.items()) for fields in selection.values())):
        raise store.CharacterError('invalid')
    selected={(i,k) for i,fields in (selection or {}).items() for k in fields}
    result=dict(added=0,updated=0,unchanged=0,skipped=0,conflicts=[],fields=[])
    changes=[]
    for card in local:
        item,name=card['id'],card['name']
        if only is not None and item!=only:
            continue
        key=drafts.key(name)
        target=links.get(item)
        current=existing.get(target)
        diffs=card['diffs']=[]
        issues=[]
        def diff(field,kind,a='',b='',form=''):
            diffs.append(dict(field=field,kind=kind,local=a,shared=b,form=form))
            if kind=='conflict':
                issues.append(field)
        if current:
            card.update(sharedId=target,linked=True)
            card['common']=dict(name=current['name'],aliases=current['aliases'],facts=current['facts'])
        if card.get('bindingConflict') or (item in links and not current):
            diff('binding_conflict','conflict')
        if card['parent'] or card.get('nameScoped') or drafts.context_only(name,scope[1]):
            card['excluded']=True
            result['skipped']+=1
            continue
        if card.get('collective') and not current and not only:
            result['skipped']+=1
            diff('name','local',name)
            continue
        if item in parents:
            diff('merge','conflict')
        if not current:
            possible=names[key]|short[key]
            for word in variants(name):
                possible=possible|names[drafts.key(word)]
            for a in card['aliases']:
                if not drafts.context_only(a,scope[1]):
                    possible=possible|names[drafts.key(a)]
            matches=sorted(i for i in possible if (item,i) not in distinct)
            if matches:
                card['candidates']=[dict(id=i,name=existing[i]['name']) for i in matches]
            if not independent and (matches or len(owners[key])>1):
                diff('name','conflict',name,' / '.join(existing[i]['name'] for i in matches))
            else:
                diff('name','new',name)
        elif drafts.key(current['name'])!=key:
            kind='shared' if key in {drafts.key(a) for a in current['aliases']} else 'conflict'
            diff('name',kind,name,current['name'])
        aliases=list(current['aliases']) if current else []
        local_names={drafts.key(a) for a in [name,*card['aliases']]}
        known={drafts.key(v) for v in [current['name'] if current else name,*aliases]}
        publishable=[name]
        for alias in card['aliases']:
            a=drafts.key(alias)
            if not book_form(card,alias) or collective(alias):
                diff('aliases','local',alias)
                continue
            publishable.append(alias)
            if a in known:
                continue
            if (names[a]|short[a])-{target} or owners[a]-{item} or len(aliases)>=100:
                diff('aliases','conflict',alias)
                continue
            aliases.append(alias)
            known.add(a)
            diff('aliases','add',alias)
        for alias in current['aliases'] if current else []:
            if drafts.key(alias) not in local_names:
                diff('aliases','shared','',alias)
        facts=dict(current['facts']) if current else {}
        requested=(selection or {}).get(item,{})
        blocked=bool(issues) or any(c['parent']==item for c in local)
        transfers={}
        for k,f in card['facts'].items():
            value=f['value']
            prior=facts.get(k,{}).get('value','')
            if k in store.BOOK_GRAMMAR:
                if prior and covers(k,prior,value):
                    if not equivalent(k,prior,value):
                        diff(k,'shared',value,prior)
                    continue
                if blocked or k in card.get('muted',()):
                    diff(k,'local',value,prior)
                    diffs[-1]['reason']='identity' if blocked else 'muted'
                    continue
                action=requested.get(k)
                if action:
                    selected.discard((item,k))
                if prior and action!='replace':
                    diff(k,'conflict',value,prior)
                    diffs[-1]['canReplace']=True
                    continue
                if not prior and action=='replace':
                    raise store.CharacterError('stale',409)
                if action=='skip':
                    diff(k,'local',value)
                    diffs[-1]['reason']='skip'
                    continue
                facts[k]={v:f[v] for v in ('value','author','protected')}
                if prior:
                    facts[k]['author']='user'
                transfers[k]='replace' if prior else 'add'
                diff(k,'add',value,prior)
                diffs[-1]['selectable']=not prior
                continue
            if f.get('override') or store.restricted(f,detail['chapterCount']) or (
                    k in ('identity','address') and (not notes or f.get('author')!='user')):
                if not prior or not equivalent(k,value,prior) or f.get('override') or store.restricted(f,detail['chapterCount']):
                    diff(k,'local',value,prior)
                continue
            if prior:
                if equivalent(k,value,prior):
                    continue
                diff(k,'conflict',value,prior)
            else:
                facts[k]={v:f[v] for v in ('value','author','protected')}
                diff(k,'add',value)
        for k,f in (current['facts'] if current else {}).items():
            if k not in card['facts']:
                diff(k,'shared','',f['value'])
        while bad:=incompatible(facts) & transfers.keys():
            for field in sorted(bad):
                if transfers[field]=='replace':
                    raise store.CharacterError('grammar_conflict',409)
                facts.pop(field)
                transfers.pop(field)
                issues.append(field)
                next(d for d in diffs if d['field']==field).update(kind='conflict',reason='grammar')
        new_terms=[]
        if current:
            publishable+= [a for a in [current['name'],*current['aliases']] if drafts.key(a) not in local_names]
        for form in (() if cards_only else dict.fromkeys(publishable)):
            value=terms.get(form.casefold(),'')
            previous=canon.get(form.casefold(),'')
            if value==previous:
                continue
            if not value:
                diff('translation','shared','',previous,form)
            elif previous or drafts.key(form) not in local_names:
                diff('translation','conflict' if previous else 'local',value,previous,form)
            else:
                try:
                    new_terms.append(term_for(form,value,None))
                    diff('translation','add',value,'',form)
                except store.CharacterError:
                    diff('translation','conflict',value,'',form)
        if issues:
            card['conflicts']=list(dict.fromkeys(issues))
            result['conflicts'].append(dict(id=item,name=name,fields=card['conflicts'],sharedId=target,diffs=diffs))
            # A disputed spelling cannot veto the grammar of a proven identity.
            if blocked or not current and any(k not in store.BOOK_GRAMMAR for k in issues):
                if not current:
                    for k in transfers:
                        next(d for d in diffs if d['field']==k).update(kind='local',reason='identity',selectable=False)
                continue
            if current and not transfers and not any(d['kind']=='add' for d in diffs):
                continue
        if current and not any(d['kind']=='add' for d in diffs):
            result['unchanged']+=1
            continue
        result['updated' if current else 'added']+=1
        card['additions']=True
        body=dict(name=current['name'] if current else name,aliases=aliases,facts=facts,evidence=[])
        if only:
            detail['proposed']=body
        changes.append((item,target,body,new_terms))
    if selected:
        raise store.CharacterError('stale',409)
    changed={i for i,*_ in changes}
    for card in local:
        if only is not None and card['id']!=only:
            continue
        for d in card.get('diffs',[]):
            if d['field'] not in store.BOOK_GRAMMAR or not d['local']:
                continue
            status=d.get('reason') or ('replace' if d['kind']=='add' and d['shared'] else d['kind'])
            if card['id'] not in changed and status in ('replace','add'):
                status='identity'
            result['fields'].append(dict(id=card['id'],field=d['field'],status=status))
    if apply and changes:
        for item,target,body,new_terms in changes:
            if target:
                conn.execute('UPDATE character_shared_cards SET body=? WHERE id=? AND collection_id=?',
                             (store.dump(body),target,cid))
            else:
                target=uuid.uuid4().hex
                # A corrected origin must remain historically identifiable and unique.
                old=conn.execute('SELECT 1 FROM character_shared_cards WHERE collection_id=? AND origin_book=? AND origin_card=?',
                                 (cid,book,item)).fetchone()
                conn.execute('INSERT INTO character_shared_cards VALUES (?,?,?,?,?)',
                             (target,cid,store.dump(body),None if old else book,None if old else item))
                if old:
                    conn.execute('INSERT INTO character_overlays VALUES(?,?,?,?)',(book,cid,target,item))
            if new_terms:
                shared_glossary.store(conn,scope,new_terms)
        conn.execute('UPDATE character_collections SET revision=revision+1 WHERE id=?',(cid,))
    if apply:
        for record in result['fields']:
            logging.getLogger('translation_logger').info('Character publication card=%s field=%s result=%s',
                record['id'],record['field'],record['status'])
    return result
