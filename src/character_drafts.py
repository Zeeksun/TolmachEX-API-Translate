"""Evidence-backed extraction identities and book-local review projections."""
from collections import defaultdict
import json
import re

import character_store as store

KINDS = ('name', 'surname', 'alias', 'callsign', 'title', 'role', 'speaker')
WEAK = {'surname', 'title', 'role', 'speaker'}


def add_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS character_units(
        id TEXT PRIMARY KEY, job TEXT NOT NULL, seq INTEGER NOT NULL, body TEXT NOT NULL,
        FOREIGN KEY(job,seq) REFERENCES character_packets(job,seq))""")
    conn.execute('CREATE INDEX IF NOT EXISTS character_units_job ON character_units(job,seq)')
    conn.execute("""CREATE TABLE IF NOT EXISTS character_activity(
        job TEXT PRIMARY KEY REFERENCES character_preparations(id), stage TEXT NOT NULL,
        started INTEGER NOT NULL, stopped INTEGER, input_tokens INTEGER, output_tokens INTEGER,
        elapsed INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS character_draft_edits(
        job TEXT NOT NULL REFERENCES character_preparations(id), root TEXT NOT NULL,
        signature TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(job,root))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS character_advice(
        job TEXT NOT NULL REFERENCES character_preparations(id), signature TEXT NOT NULL,
        body TEXT, PRIMARY KEY(job,signature))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS character_draft_views(
        job TEXT PRIMARY KEY REFERENCES character_preparations(id), stamp TEXT NOT NULL, groups_json TEXT NOT NULL)""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS character_draft_reviewed AFTER UPDATE ON character_proposals
        BEGIN DELETE FROM character_draft_views WHERE job=NEW.job; END""")
    conn.execute("""CREATE TABLE IF NOT EXISTS character_overlays(
        book TEXT NOT NULL, collection TEXT NOT NULL, shared TEXT NOT NULL, local TEXT NOT NULL,
        PRIMARY KEY(book,collection,shared), UNIQUE(local))""")


# Closed-class pronouns and bare offices can anchor observations, never a new identity.
CONTEXT_WORDS = set("""i me my mine myself you your yours yourself he him his himself she her hers herself it its itself
we us our ours they them their theirs themselves someone somebody everyone nobody man woman child stranger guard
captain commander admiral officer doctor professor chief sir madam pilot lieutenant president general
он она оно они его её ее их я мы вы ты капитан адмирал офицер il elle ils elles lui on
er sie es él ella ellos ellas هو هي هم""".split())


def context_only(name, language):
    words = key(name).split()
    if words and words[0] in ('a','an','the'):
        words = words[1:]
    return len(words) == 1 and words[0] in CONTEXT_WORDS


def key(value):
    return ' '.join(value.casefold().split())


def catalog(conn, job, cards):
    result = {c['id']: {'id': c['id'], 'name': c['name'], 'forms': list(c['aliases']), 'kind': 'name',
                        'proof':next((q for q in c['evidence'] if c['name'] in q['quote'] and len(q['quote'])<=350),None)}
              for c in cards if not c.get('parent') and not c.get('bindingConflict')}
    for ident, body in conn.execute('SELECT id,body FROM character_units WHERE job=? ORDER BY rowid', (job,)):
        item = json.loads(body)
        root = item.get('target') or ident
        if root not in result:
            result[root] = dict(id=root, name=item['name'], forms=[], distinctive=[], kind=item['kind'])
        if item.get('proof'):
            result[root]['proof']=item['proof']
        result[root].setdefault('distinctive',[]).extend(item.get('distinctive',[]))
        forms = result[root]['forms']
        for form in [item['name'], *item['forms']]:
            if form != result[root]['name'] and form not in forms:
                forms.append(form)
    return result


def candidates(index, passage):
    from character_prepare import surface_in
    text = passage.casefold()
    ranked = []
    words_in_passage=re.findall(r'\w+',text)
    phrases=set(zip(words_in_passage,words_in_passage[1:],words_in_passage[2:]))
    for item in index.values():
        hits = [f for f in [item['name'], *item['forms']] if surface_in(f.casefold(), text)]
        words = item['name'].split()
        if hits or (len(words) > 1 and any(surface_in(w.casefold(), text) for w in words if len(w) > 1)):
            ranked.append((max(map(len,hits),default=2),item))
        elif item.get('proof'):
            words=re.findall(r'\w+',item['proof']['quote'].casefold())
            if any(part in phrases for part in zip(words,words[1:],words[2:])):
                ranked.append((1,item))
    ranked.sort(key=lambda pair: -pair[0])
    seen={item['id'] for _,item in ranked}
    # Adjacent speakers can continue under a completely different designation.
    ranked.extend((0,item) for item in list(index.values())[-3:] if item['id'] not in seen and item.get('proof'))
    # Bound cumulative prompt size as well as the number of people.
    result = []
    remaining = 2400
    for _, item in ranked:
        value = {**item, 'forms': item['forms'][:6], 'distinctive':item.get('distinctive',[])[:6]}
        remaining -= len(store.dump(value))
        if remaining < 0:
            break
        result.append(value)
    return result


def decode_entity(entity, idx, job, seq, known, text, chapter, start, lang, rejected):
    from character_prepare import anchored, surface_in
    if not isinstance(entity, dict) or set(entity)-{'bridge'} != {'name','kind','relation','reference','facts'}:
        raise ValueError('invalid entity')
    name = store.clean(entity['name'], 180, True)
    kind, relation, ref = entity['kind'], entity['relation'], entity['reference']
    catalog_name=relation in ('same','uncertain') and any(c['id']==ref and key(c['name'])==key(name) for c in known)
    if (kind not in KINDS or relation not in ('new','same','uncertain','distinct')
            or not isinstance(ref, str) or not (surface_in(name,text) or catalog_name)
            or not isinstance(entity['facts'], list) or not 1 <= len(entity['facts']) <= 100):
        raise ValueError('invalid identity')
    # A bare office without a named referent stays in individual review even when
    # a model mistakenly labels the office as a proper name.
    if context_only(name,lang):
        kind='role'
    ident = store.digest([job,seq,idx,name])[:32]
    facts, forms = [], []
    for n, fact in enumerate(entity['facts']):
        try:
            if not isinstance(fact, dict) or set(fact) != {'mention','field','value','basis','quote','offset','scope'}:
                raise ValueError('invalid fields')
            span = fact['scope']
            if span not in ('passage','chapter','book'):
                raise ValueError('invalid scope')
            row = anchored({k:v for k,v in fact.items() if k != 'scope'} | {'name':name},
                           text,chapter,start,lang,catalog_name=catalog_name)
            row.update(unit=ident, scope=span)
            if row['field'] in ('role','title','speaker','address') or context_only(row['mention'],lang) and row['field'] not in store.GRAMMAR:
                row['scope']='passage'
            if row['field'] in ('alias','surname','callsign','title','role') and row['basis']=='direct':
                forms.append(row['mention'])
            facts.append(row)
        except (ValueError,TypeError) as exc:
            reason=str(exc) if isinstance(exc,ValueError) and type(exc) is ValueError else 'invalid fields'
            rejected.append({'entry':f'{idx}.{n}', 'reason':reason})
    if not facts:
        raise ValueError('no anchored evidence')
    # A model reference is necessary but insufficient. A shared surname or rank
    # never establishes identity. Require a distinctive, attested bridge.
    direct = {key(name)} if kind not in WEAK else set()
    direct.update(key(r['mention']) for r in facts if r['field'] in ('alias','callsign') and r['basis']=='direct')
    matches = []
    for item in known:
        names = {key(f) for f in [item['name'], *item['forms']]}
        if key(name) in names or direct & names or key(name) in key(item['name']).split() or item['id']==ref:
            matches.append(item)
    strong = [item['id'] for item in matches if item['kind'] not in WEAK and
              (key(item['name']) in direct or direct.intersection(key(f) for f in item.get('distinctive',[])))]
    target = ref if relation=='same' and surface_in(name,text) and strong==[ref] else None
    bridge=entity.get('bridge')
    verified=None
    if relation=='same' and isinstance(bridge,dict) and set(bridge)=={'previous','current','clue','reason'}:
        prior=next((k for k in known if k['id']==ref and k.get('proof')),None)
        current=next((r for r in facts if r['quote']==bridge['current'] and r['basis']=='direct'),None)
        clue=bridge['clue']
        reason=bridge['reason']
        if (prior and current and isinstance(clue,str) and 3<=len(clue.strip())<=120 and isinstance(reason,str)
                and 0<len(reason.strip())<=300 and bridge['previous']==prior['proof']['quote']):
            forms={key(f) for k in known for f in [k['name'],*k['forms']]} | {key(name)}
            words=set(key(clue).split())
            # Accept a model's change of designation only with a specific corroborating clue in
            # two different grounded passages. A title, pronoun or sole shared name is insufficient.
            generic={'the','a','an','i','they','she','he','it','said','asked','was','is','her','his','their','sir','captain','commander','admiral','officer','first','second','young','old'}
            if (len(words)>=2 and words-generic and key(clue) not in forms and not any(words<=set(f.split()) for f in forms)
                    and surface_in(clue,bridge['previous']) and surface_in(clue,current['quote'])
                    and sum(bool(k.get('proof') and surface_in(clue,k['proof']['quote'])) for k in known)==1
                    and prior['kind'] not in WEAK and prior['proof']['quote']!=current['quote']
                    and not any(k['id']!=ref and key(k['name'])==key(name) for k in matches)):
                target=ref
                verified=dict(previous=prior['proof'],clue=clue,current={k:current[k] for k in ('chapter','offset','quote')},reason=reason)
    proof=next(({k:r[k] for k in ('chapter','offset','quote')} for r in facts
                if r['basis']=='direct' and len(r['quote'])<=350 and surface_in(name,r['quote'])),None)
    disputed = not target and (relation in ('same','uncertain') or kind in WEAK or (matches and relation!='distinct'))
    unit = dict(name=name, kind=kind, distinctFrom=ref if relation=='distinct' and any(c['id']==ref for c in known) else '', forms=list(dict.fromkeys(forms)), target=target,
                distinctive=sorted({r['mention'] for r in facts if r['field'] in ('alias','callsign') and r['basis']=='direct' and r['scope']=='book'}),
                proof=proof,bridge=verified,disputed=bool(disputed), candidates=[item['id'] for item in matches])
    return ident,unit,facts


def review(conn, book, shared, job, *, save=False):
    detail=store.details(conn,book,shared)
    local=conn.execute('SELECT revision FROM workspace_glossaries WHERE document_fingerprint=? AND source_lang=? AND target_lang=?',
                       (detail['fingerprint'],detail['sourceLanguage'],detail['targetLanguage'])).fetchone()
    canon=store.shared_glossary.revision(conn,(shared,detail['sourceLanguage'],detail['targetLanguage'])) if shared else None
    # Rebuild projected fields after a change to the evidence rules. Keep manual edits.
    stamp=store.digest(['grammar-v4',detail['revision'],detail['collection'],local[0] if local else None,canon])
    cached=conn.execute('SELECT groups_json FROM character_draft_views WHERE job=? AND stamp=?',(job,stamp)).fetchone()
    if cached:
        groups=json.loads(cached[0])
    else:
        groups=project(conn,book,shared,job,detail)
        if save:
            conn.execute('INSERT OR REPLACE INTO character_draft_views VALUES(?,?,?)',(job,stamp,store.dump(groups)))
    edits={r[0]:(r[1],r[2]) for r in conn.execute('SELECT root,signature,body FROM character_draft_edits WHERE job=?',(job,))}
    reviewed=dict(conn.execute("""SELECT s.proposal,s.run FROM character_verify_seen s
        JOIN character_proposals p ON p.job=s.job AND p.id=s.proposal WHERE s.job=? AND p.state='pending'""",(job,)))
    for group in groups:
        outstanding=[(ident,reviewed[ident]) for ident in group['rows'] if ident in reviewed]
        if outstanding:
            group['issues']=sorted(set(group['issues'])|{'unresolved'})
            group['etag']=store.digest([group['etag'],outstanding])
        group['sourceRevision']=store.digest([group['card'],group['differences'],group['choices'],group['translation']])
        if group['id'] in edits:
            original,body=edits[group['id']]
            if original!=group['sourceRevision']:
                group['issues']=sorted(set(group['issues'])|{'conflict'})
            group['card']=json.loads(body)
            group['name']=group['card']['name']
            group['etag']=store.digest([group['etag'],body,original])
    return detail,groups


def project(conn, book, shared, job, detail):
    from character_prepare import AGREEMENT
    cid = (detail['collection'] or {}).get('id','')
    cards = {c['id']:c for c in detail['cards']}
    import character_catalog as cast
    profile = conn.execute('SELECT profile FROM character_preparations WHERE id=?',(job,)).fetchone()
    if profile and json.loads(profile[0]).get('protocol') in cast.PROTOCOLS:
        return canonical(conn,book,shared,job,detail,cid,cast.project(conn,job,detail))
    units = {r[0]:json.loads(r[1]) for r in conn.execute('SELECT id,body FROM character_units WHERE job=?',(job,))}
    # Resolve against the final roster too. A second full namesake may first
    # appear after a packet provisionally linked an exact name to the first.
    overlay_ids={c['parent']:c['id'] for c in cards.values() if c.get('inherited') and c.get('parent')}
    named=defaultdict(set)
    for ident,c in [*cards.items(),*units.items()]:
        if c.get('kind','name')=='name':
            owner=c.get('target') or ident
            named[key(c['name'])].add(overlay_ids.get(owner,owner))
    for u in units.values():
        if u.get('target') and not u.get('bridge') and len(named[key(u['name'])])>1:
            u['candidates']=sorted(set(u['candidates']) | named[key(u['name'])])
            u.update(disputed=True,target=None)
    # A distant chapter may introduce another owner of a formerly distinctive clue.
    # Recheck semantic edges against the entire book before making a card approvable.
    for uid,u in units.items():
        link=u.get('bridge')
        if not link:
            continue
        clue=link['clue']
        others={other.get('target') or ident for ident,other in units.items()
                if other.get('proof') and clue in other['proof']['quote']} - {uid,u.get('target')}
        if others:
            u['candidates']=sorted({*u['candidates'],u['target'],*others})
            u.update(disputed=True,target=None)
    pending = defaultdict(list)
    legacy_names=defaultdict(set)
    for ident,seq,body in conn.execute("SELECT id,seq,body FROM character_proposals WHERE job=? AND state='pending' ORDER BY seq,rowid",(job,)):
        row = json.loads(body)
        uid = row.get('unit') or store.digest([job,seq,row['name']])[:32]
        if uid not in units:
            # Old packets contain no semantic cross-packet identity edges.
            names = [c['id'] for c in cards.values() if key(c['name'])==key(row['name'])]
            units[uid] = dict(name=row['name'],kind='name',target=None,disputed=bool(names) or len(row['name'].split())<2,candidates=names,forms=[])
            legacy_names[key(row['name'])].add(uid)
        pending[units[uid]['target'] or uid].append((ident,row,uid))
    # Revisit early ambiguous mentions with identities learned later in the book.
    # A surname hit nominates a candidate for review; it cannot merge the records.
    by_form=defaultdict(set)
    shared_ids={c['parent']:c['id'] for c in cards.values() if c.get('inherited') and c.get('parent')}
    for ident,person in [*cards.items(),*units.items()]:
        root=person.get('target') or shared_ids.get(ident,ident)
        if person.get('kind') in WEAK:
            continue
        for form in [person['name'],*person.get('forms',person.get('aliases',[])),*person['name'].split()]:
            by_form[key(form)].add(root)
    for uid,u in units.items():
        others=by_form[key(u['name'])]-{u.get('target') or uid}
        if u['disputed'] or len(legacy_names[key(u['name'])])>1 or others and not u.get('target'):
            u['disputed']=True
            u['candidates']=sorted(set(u['candidates']) | others)
    result = []
    accepted_by_unit=defaultdict(set)
    for uid,card in conn.execute("""SELECT json_extract(body,'$.unit'),card FROM character_proposals
        WHERE job=? AND state='accepted' AND card IS NOT NULL""",(job,)):
        accepted_by_unit[uid].add(card)
    previously_accepted={uid:next(iter(ids)) for uid,ids in accepted_by_unit.items() if len(ids)==1}
    for root,rows in pending.items():
        unit = units.get(root,units[rows[0][2]])
        resolved={card for _,_,uid in rows for card in accepted_by_unit[uid]}
        existing=(cards.get(root) or cards.get(previously_accepted.get(root)) or
                  (cards.get(next(iter(resolved))) if len(resolved)==1 else None)) if len(resolved)<=1 else None
        names=[units[uid]['name'] for _,_,uid in rows if units[uid]['kind']=='name']
        name = existing['name'] if existing else max([unit['name'],*names],key=lambda n:(len(n.split()),len(n)))
        facts, aliases, evidence, scoped = {}, [], [], []
        issues = []
        differences=[]
        unstable = any(units[uid]['disputed'] for _,_,uid in rows) or (root not in units and root not in cards)
        targets = {i for _,_,uid in rows for i in units[uid]['candidates']}
        if len(resolved)>1:
            targets.update(resolved);unstable=True
        choices = [{'id':i,'name':cards[i]['name'] if i in cards else units[i]['name']}
                   for i in sorted(targets) if i in cards or i in units]
        contextual = unit['kind'] in ('role','title','speaker') or context_only(name,detail['sourceLanguage'])
        if contextual and not existing:
            unstable = True
        if unstable:
            issues.append('ambiguous')
        for ident,row,uid in rows:
            field,value,ch = row['field'],row['value'],row['chapter']
            anchor = {k:row[k] for k in ('chapter','offset','quote')}
            anchor['field'] = field if field in store.FIELDS else 'source'
            if anchor not in evidence:
                evidence.append(anchor)
            if units[uid]['kind'] in WEAK and row['mention']==units[uid]['name']:
                occurrence=dict(form=row['mention'],kind=units[uid]['kind'],chapter=ch,offset=row['offset'],
                                quote=row['quote'],scope='passage')
                if occurrence not in scoped:
                    scoped.append(occurrence)
            if row['basis']!='direct':
                issues.append('inferred')
                differences.append({'field':field,'value':value,'chapter':ch,'quote':row['quote']})
                continue
            if field in ('alias','surname','title','role','callsign'):
                form = row['mention']
                # Persist the precise chapter/offset separately from book-wide spellings.
                if row.get('scope')=='book' and field in ('alias','callsign'):
                    if form!=name and form not in aliases:
                        aliases.append(form)
                else:
                    scoped.append(dict(form=form, kind=field, chapter=ch, offset=row['offset'],quote=row['quote'],
                                       scope='chapter' if row.get('scope')=='chapter' else 'passage'))
            if field in store.FIELDS:
                value = AGREEMENT[value] if field=='agreement' else value
                whole = field in store.BOOK_GRAMMAR
                fact = dict(value=value, **{'from':1 if whole else ch,'to':detail['chapterCount'] if whole else ch})
                old = (existing or {}).get('facts',{}).get(field) or facts.get(field)
                if old and old['value']!=value:
                    issues.append('conflict')
                    differences.append({'field':field,'value':value,'previous':old['value'],'chapter':ch,'quote':row['quote']})
                else:
                    if not whole and row.get('scope')=='passage':
                        fact['spans']=[dict(chapter=ch,offset=row['offset'],quote=row['quote'])]
                    previous=facts.get(field)
                    if previous and previous['value']==value:
                        if previous.get('spans') and fact.get('spans'):
                            fact['spans']=previous['spans']+fact['spans']
                        if not whole and not previous.get('spans') and previous!=fact:
                            # Disjoint chapter evidence cannot justify all intervening chapters.
                            if previous['to']+1<fact['from'] or fact['to']+1<previous['from']:
                                issues.append('conflict')
                                continue
                        fact['from']=min(previous['from'],fact['from'])
                        fact['to']=max(previous['to'],fact['to'])
                    facts[field]=fact
        body=dict(name=name,aliases=aliases,scopedForms=scoped,facts=facts,evidence=evidence)
        if not existing and unit['kind'] in WEAK and any(s['form']==name for s in scoped):
            body['nameScoped']=True
        links=[units[uid]['bridge'] for uid in dict.fromkeys(uid for _,_,uid in rows) if units[uid].get('bridge')]
        for link in links:
            for anchor in (link['previous'],link['current']):
                item={**anchor,'field':'source'}
                if item not in evidence:
                    evidence.append(item)
        ids=[r[0] for r in rows]
        etag=store.digest([cid,detail['revision'],detail['collection'],rows,body,existing,choices])
        result.append(dict(id=root,name=name,card=body,contextual=contextual and not existing,issues=sorted(set(issues)),choices=choices,
                           etag=etag,rows=ids,differences=differences,links=links,target=existing and existing['id'],
                           translation=(existing or {}).get('translations',{}).get(name,'')))
    return canonical(conn,book,shared,job,detail,cid,result)


def canonical(conn,book,shared,job,detail,cid,result):
    # Resolve canonical spellings for new cards too.
    if result:
        bookrow=store.book_row(conn,book)
        draft=conn.execute('SELECT glossary FROM workspace_glossaries WHERE document_fingerprint=? AND source_lang=? AND target_lang=?',
                           (bookrow['fingerprint'],bookrow['source_lang'],bookrow['target_lang'])).fetchone()
        try:
            terms=store.TerminologyManager.from_text(draft[0] if draft else '').terms
        except ValueError:
            terms=[]
        choices={key(t.source):t.target for t in terms}
        if shared:
            terms=store.shared_glossary.load(conn,(shared,bookrow['source_lang'],bookrow['target_lang']))
            choices.update((key(t.source),t.target) for t in terms)
        for group in result:
            group['translation']=choices.get(key(group['name']),'')
            group['adviceKey']=store.digest([job,group['id'],group['card']['evidence'],group['choices'],detail['collection']])
            group['etag']=store.digest([group['etag'],group['translation']])
    return result


def decide(conn, book, shared, request):
    from character_prepare import find
    from character_publish import covers, pronoun_union, same_range
    conn.execute('BEGIN IMMEDIATE')
    _,cid,job=find(conn,book,shared)
    if not job or job['state']!='completed' or cid!=request.get('collection') or job['id']!=request.get('job'):
        raise store.CharacterError('stale',409)
    detail,groups=review(conn,book,shared,job['id'])
    if any(lock['local'] for lock in detail['locks']):
        raise store.CharacterError('locked',409)
    tokens=request.get('items')
    action=request.get('action')
    if action not in ('accept','reject','edit') or not isinstance(tokens,dict) or not tokens:
        raise store.CharacterError('invalid')
    selected=[d for d in groups if d['id'] in tokens and tokens[d['id']]==d['etag']]
    if len(selected)!=len(tokens):
        raise store.CharacterError('stale',409)
    if action=='edit':
        if len(selected)!=1:
            raise store.CharacterError('invalid')
        group=selected[0]
        card=store.validate(request.get('card'),json.loads(store.book_row(conn,book)['chapters']))
        conn.execute('INSERT OR REPLACE INTO character_draft_edits VALUES(?,?,?,?)',
                     (job['id'],group['id'],group['sourceRevision'],store.dump(card)))
        return []
    approved=[]
    for group in selected:
        target=group['target']
        if group['issues'] and action=='accept':
            if len(selected)!=1 or request.get('resolve') is not True:
                raise store.CharacterError('protected',409)
            target=request.get('target') or target
            choices={group['target'],*(c['id'] for c in group['choices'])}
            if group['contextual'] and not group['choices']:
                choices.update(c['id'] for c in detail['cards'] if not c.get('parent') and not c.get('bindingConflict'))
            if target and target not in choices:
                raise store.CharacterError('invalid')
        if action=='accept':
            if group['contextual'] and not target:
                raise store.CharacterError('unresolved',409)
            proposed=request.get('card',group['card']) if len(selected)==1 else group['card']
            proposed=store.validate(proposed,json.loads(store.book_row(conn,book)['chapters']))
            base=next((c for c in detail['cards'] if c['id']==target),None)
            if target and base is None:
                # A candidate may itself be an unreviewed draft. Only attach
                # after its identity has explicitly been approved.
                saved=conn.execute("SELECT card FROM character_proposals WHERE job=? AND state='accepted' AND json_extract(body,'$.unit')=? LIMIT 1",(job['id'],target)).fetchone()
                if not saved:
                    raise store.CharacterError('stale',409)
                target=saved[0]
                base=next((c for c in store.load_cards(conn,book) if c['id']==target),None)
                if not base:
                    raise store.CharacterError('stale',409)
            shared_target=target if base and base.get('inherited') else None
            # Scope is decided on the server from the current candidates and
            # book text. A new series link gets a book-local overlay only.
            link=next((c for c in group['choices'] if c['id']==target),None)
            if base and link and 'bookMentions' in link and group['name']==proposed['name']:
                form=group['name']
                if link['bookMentions'] and request.get('nameScope','book')=='book':
                    if form not in proposed['aliases']:
                        proposed['aliases'].append(form)
                else:
                    from character_card_review import scoped as remember_occurrence
                    proposed['aliases']=[v for v in proposed['aliases'] if key(v)!=key(form)]
                    for anchor in proposed['evidence']:
                        if anchor['field']=='source':
                            remember_occurrence(proposed,form,'alias',anchor)
            if shared_target:
                link=conn.execute('SELECT local FROM character_overlays WHERE book=? AND collection=? AND shared=?',(book,cid,target)).fetchone()
                target=link[0] if link else None
                local=next((c for c in detail['cards'] if c['id']==target),None)
            else:
                local=base
            if shared_target and base:
                proposed['name']=base['name']
                proposed.pop('nameScoped',None)
            for k,v in list(proposed['facts'].items()):
                old=(base or {}).get('facts',{}).get(k)
                inherited=(base or {}).get('common',{}).get('facts',{}).get(k)
                if (k in store.BOOK_GRAMMAR and not old and inherited
                        and not covers(k,inherited['value'],v['value'])):
                    v['override']=True
                if not old:
                    continue
                if covers(k,old['value'],v['value']):
                    # Preserve the approved range, author and all established forms.
                    proposed['facts'].pop(k)
                    continue
                union=pronoun_union(old['value'],v['value']) if k=='pronouns' else None
                if not (union and local and not shared_target and same_range(old,v,detail['chapterCount'])
                        and not old.get('override')):
                    raise store.CharacterError('different_'+k,409)
                local['facts'][k]=dict(old,value=union)
            if local:
                proposed['name']=local['name']
                proposed['nameScoped']=local.get('nameScoped',False)
                proposed['muted']=local.get('muted',[])
                for field in ('aliases','scopedForms','evidence'):
                    values=list(local.get(field,[]))
                    values.extend(v for v in proposed.get(field,[]) if v not in values)
                    proposed[field]=values
                proposed['facts']={**proposed['facts'],**local['facts']}
            rev=store.book_row(conn,book)['revision']
            target=store.change(conn,book,'save' if target else 'create',{'id':target,'revision':rev,'card':proposed},
                                new_id=group['id'] if not target and len(group['id'])==32 and not base else None)
            if (request.get('separate') is True and not base and 'observations' in group):
                others={c['id'] for c in group['choices']}
                conn.executemany('INSERT OR IGNORE INTO character_distinct VALUES(?,?)',
                                 [(target,c['id']) for c in detail['cards']
                                  if c.get('inherited') and c['id'] in others])
            if shared_target:
                conn.execute('INSERT OR IGNORE INTO character_overlays VALUES(?,?,?,?)',(book,cid,shared_target,target))
            approved.append(target)
        conn.executemany('UPDATE character_proposals SET state=?,card=? WHERE id=?',
                         [('accepted' if action=='accept' else 'rejected',target,ident) for ident in group['rows']])
    return approved
