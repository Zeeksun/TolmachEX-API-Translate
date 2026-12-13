"""Explicit character edits and additive publication from approved book records only."""
from collections import defaultdict
import uuid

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


def edit_local_term(conn, book, payload):
    if 'translation' not in payload:
        return
    context, raw, revision = workspace(conn, book)
    if revision != payload.get('termRevision'):
        raise store.CharacterError('stale', 409)
    name = payload['card']['name'].strip()
    lines = raw.splitlines(keepends=True)
    found = []
    try:
        for i, line in enumerate(lines):
            for term in TerminologyManager.from_text(line).terms:
                if term.source.casefold() == name.casefold():
                    found.append((i, term))
    except ValueError:
        raise store.CharacterError('invalid')
    if len(found) > 1:
        raise store.CharacterError('invalid')
    index, old = found[0] if found else (None, None)
    if old and payload.get('previousName') != name and old.target != payload['translation']:
        raise store.CharacterError('stale', 409)
    text = shared_glossary.to_text([term_for(name, payload['translation'], old)])
    if old:
        lines[index] = text + lines[index][len(lines[index].rstrip('\r\n')):]
        text = ''.join(lines)
    elif raw:
        text = raw + '\n' + text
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
        conn.execute('DELETE FROM character_overlays WHERE shared=? AND collection=?', (item, cid))
        conn.execute('DELETE FROM character_shared_cards WHERE id=? AND collection_id=?', (item, cid))
    elif action in ('save', 'create'):
        body = store.validate(payload.get('card'), [''])
        if body['evidence'] or body.get('scopedForms'):
            raise store.CharacterError('invalid')
        for field, fact in body['facts'].items():
            fact.pop('from')
            fact.pop('to')
            prior = old and old['facts'].get(field)
            if prior and prior['value'] == fact['value']:
                body['facts'][field] = prior
        name = body['name']
        if 'translation' in payload:
            if shared_glossary.revision(conn, scope) != payload.get('termRevision'):
                raise store.CharacterError('stale', 409)
            term = next((t for t in shared_glossary.load(conn, scope) if t.source.casefold() == name.casefold()), None)
            if term and (not old or old['name'] != name) and term.target != payload['translation']:
                raise store.CharacterError('stale', 409)
            shared_glossary.store(conn, scope, [term_for(name, payload['translation'], term)])
        if action == 'create':
            item = uuid.uuid4().hex
            conn.execute('INSERT INTO character_shared_cards VALUES (?,?,?,NULL,NULL)', (item,cid,store.dump(body)))
        else:
            conn.execute('UPDATE character_shared_cards SET body=? WHERE id=?', (store.dump(body),item))
    else:
        raise store.CharacterError('invalid')
    conn.execute('UPDATE character_collections SET revision=revision+1 WHERE id=?', (cid,))
    return item


def project(conn, detail, shared, *, apply=False, only=None, notes=False):
    """Use the same comparison for status badges, single publication and a batch."""
    book = detail['id']
    local = [c for c in detail['cards'] if not c.get('inherited')]
    _, raw, detail['termRevision'] = workspace(conn, store.book_row(conn, book))
    try:
        terms = {t.source.casefold(): t.target for t in TerminologyManager.from_text(raw).terms}
    except ValueError:
        terms = {}
    for c in local:
        c['localTranslation'] = terms.get(c['name'].casefold(), '')
    if not shared:
        if apply:
            raise store.CharacterError('shared_missing',409)
        return
    scope = (shared, detail['sourceLanguage'], detail['targetLanguage'])
    coll = detail['collection']
    cid = coll['id']
    detail['sharedRevision'] = shared_glossary.revision(conn, scope)
    if apply:
        store.guard_collection(conn,cid)
        if any(lock['local'] for lock in detail['locks']):
            raise store.CharacterError('locked',409)
    canon = {t.source.casefold(): t.target for t in shared_glossary.load(conn,scope)}
    existing = {c['id']:c for c in store.shared_cards(conn,cid)}
    links = {c['originCard']:c['id'] for c in existing.values() if c['originBook']==book}
    for owner, collection, target in conn.execute('SELECT local,collection,shared FROM character_overlays WHERE book=?',(book,)):
        links[owner] = target if collection == cid else None
    taken = {v:k for k,v in links.items()}
    names = defaultdict(set)
    for c in existing.values():
        for form in [c['name'], *c['aliases']]:
            names[drafts.key(form)].add(c['id'])
    owners = defaultdict(set)
    for c in local:
        if not c['parent']:
            owners[drafts.key(c['name'])].add(c['id'])
    parents = {c['parent'] for c in local}
    result = dict(added=0, updated=0, unchanged=0, skipped=0, conflicts=[])
    if only is not None and not any(c['id']==only for c in local):
        raise store.CharacterError('stale',409)
    for card in local:
        item, name = card['id'], card['name']
        if only is not None and item != only:
            continue
        if card['parent'] or card.get('nameScoped') or drafts.context_only(name,scope[1]):
            card['excluded'] = True
            result['skipped'] += 1
            continue
        key = drafts.key(name)
        matches = names[key]
        target = links.get(item)
        if item not in links and len(matches)==1:
            target = next(iter(matches))
        current = existing.get(target)
        issues = []
        if card.get('bindingConflict') or (item in links and not current):
            issues.append('binding_conflict')
        if item in parents:
            issues.append('merge')
        if item not in links and (len(owners[key])>1 or len(matches)>1 or (target and target in taken and taken[target]!=item)):
            issues.append('name')
        if current:
            card['sharedId'] = target
            card['linked'] = item in links
            if drafts.key(current['name']) != key and key not in {drafts.key(a) for a in current['aliases']}:
                issues.append('name')
        aliases = list(current['aliases']) if current else []
        known = {drafts.key(v) for v in [name,*aliases]}
        scoped = {drafts.key(f['form']) for f in card.get('scopedForms', [])}
        for alias in card['aliases']:
            a = drafts.key(alias)
            if a in known or a in scoped or drafts.context_only(alias,scope[1]):
                continue
            if names[a] - {target} or owners[a] - {item}:
                issues.append('aliases')
            aliases.append(alias)
            known.add(a)
        if len(aliases)>100:
            issues.append('aliases')
        facts = dict(current['facts']) if current else {}
        for k,f in card['facts'].items():
            if (k not in store.GRAMMAR and not notes or f.get('spans')
                    or f['from']!=1 or f['to']!=detail['chapterCount']):
                continue
            if k in facts:
                if drafts.key(facts[k]['value'])!=drafts.key(f['value']):
                    issues.append(k)
            else:
                facts[k] = {p:f[p] for p in ('value','author','protected')}
        translation = card['localTranslation']
        previous = canon.get(name.casefold())
        if translation and previous and previous!=translation:
            issues.append('translation')
        if translation and not previous:
            try:
                term_for(name,translation,None)
            except store.CharacterError:
                issues.append('translation')
        if issues:
            card['conflicts'] = list(dict.fromkeys(issues))
            result['conflicts'].append(dict(id=item,name=name,fields=card['conflicts'],sharedId=target))
            continue
        link = current and item not in links
        if current and not link and aliases==current['aliases'] and facts==current['facts'] and not (translation and not previous):
            result['unchanged'] += 1
            continue
        result['updated' if current else 'added'] += 1
        card['additions'] = True
        if not apply:
            continue
        body = dict(name=current['name'] if current else name, aliases=aliases, facts=facts, evidence=[])
        if current:
            conn.execute('UPDATE character_shared_cards SET body=? WHERE id=?',(store.dump(body),target))
            if link:
                conn.execute('INSERT INTO character_overlays VALUES (?,?,?,?)',(book,cid,target,item))
        else:
            target = uuid.uuid4().hex
            conn.execute('INSERT INTO character_shared_cards VALUES (?,?,?,?,?)',(target,cid,store.dump(body),book,item))
        taken[target] = item
        existing[target] = body
        for form in [name,*aliases]:
            names[drafts.key(form)].add(target)
        if translation and not previous:
            shared_glossary.store(conn,scope,[GlossaryTerm(name,translation)])
            canon[name.casefold()] = translation
    if apply and (result['added'] or result['updated']):
        conn.execute('UPDATE character_collections SET revision=revision+1 WHERE id=?',(cid,))
    return result
