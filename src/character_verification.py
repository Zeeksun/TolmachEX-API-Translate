"""Book-local second pass. Persist source decisions before changing any approved card."""
from collections import defaultdict
import json
import re
import threading
import time
import uuid

import character_review_packet as protocol
import character_card_review as review
import character_catalog as cast
import character_semantics as semantics
import character_drafts as drafts
import character_prepare as prep
import character_store as store
from glossary_progress import ProgressError

OPS = protocol.OPS
FINISHED = ('completed','completed_with_issues','undone')
ERROR = store.CharacterError


def add_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS character_verifications(
        id TEXT PRIMARY KEY, book TEXT NOT NULL, collection TEXT NOT NULL, extraction TEXT NOT NULL,
        signature TEXT NOT NULL, profile TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
        started INTEGER NOT NULL, stopped INTEGER, report TEXT, undo TEXT, post_stamp TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS character_verify_generation(book TEXT PRIMARY KEY,epoch INTEGER NOT NULL)""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS character_verify_translation_started AFTER INSERT ON character_runs BEGIN
                    INSERT INTO character_verify_generation VALUES(NEW.book_id,1)
                    ON CONFLICT(book) DO UPDATE SET epoch=epoch+1; END""")
    conn.execute("""CREATE TABLE IF NOT EXISTS character_verify_receipts(
        run TEXT NOT NULL, seq INTEGER NOT NULL, attempt INTEGER NOT NULL, raw TEXT NOT NULL, usage TEXT NOT NULL,
        issues TEXT NOT NULL DEFAULT '{}', PRIMARY KEY(run,seq,attempt),
        FOREIGN KEY(run,seq) REFERENCES character_verify_packets(run,seq))""")
    conn.execute('CREATE INDEX IF NOT EXISTS character_verify_book ON character_verifications(book,collection)')
    conn.execute("""CREATE TABLE IF NOT EXISTS character_verify_packets(
        run TEXT NOT NULL REFERENCES character_verifications(id), seq INTEGER NOT NULL, payload TEXT NOT NULL,
        state TEXT NOT NULL, answer TEXT, usage TEXT, PRIMARY KEY(run,seq))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS character_verify_marks(
        book TEXT NOT NULL, card TEXT NOT NULL, body_hash TEXT NOT NULL, run TEXT NOT NULL,
        PRIMARY KEY(book,card))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS character_verify_seen(
        job TEXT NOT NULL, proposal TEXT NOT NULL, signature TEXT NOT NULL, run TEXT NOT NULL,
        PRIMARY KEY(job,proposal))""")


def latest(conn, book, collection):
    return conn.execute('SELECT * FROM character_verifications WHERE book=? AND collection=? ORDER BY rowid DESC LIMIT 1',
                        (book,collection)).fetchone()


def progress(conn,path,run):
    if not run:
        return None
    packets=list(conn.execute('SELECT state,usage FROM character_verify_packets WHERE run=?',(run['id'],)))
    checked=conn.execute("""SELECT count(*) FROM (SELECT json_extract(part.value,'$.project')
        FROM character_verify_packets p, json_each(p.payload) part WHERE p.run=?
        GROUP BY json_extract(part.value,'$.project') HAVING min(p.state IN ('accepted','partial'))=1)""",(run['id'],)).fetchone()[0]
    usage=[json.loads(r[1]) for r in packets if r[1]]
    state=prep.effective_state(path,run['book'],run)
    profile=json.loads(run['profile'])
    return dict(job=run['id'],state=state,stage='waiting' if any(r[0]=='sent' for r in packets) else 'consolidating',
                done=sum(r[0] in ('accepted','partial') for r in packets),total=len(packets),checked=checked,
                model=profile['model'],provider=profile['provider'],effort=profile.get('effort'),mode=profile.get('mode'),elapsed=max(0,(run['stopped'] or int(time.time()))-run['started']),
                reason=prep.stop_reason(run,state),uncertain=state=='interrupted' and any(r[0]=='sent' for r in packets),
                input=sum(u['input_tokens'] for u in usage if type(u.get('input_tokens')) is int) if any(type(u.get('input_tokens')) is int for u in usage) else None,
                output=sum(u['output_tokens'] for u in usage if type(u.get('output_tokens')) is int) if any(type(u.get('output_tokens')) is int for u in usage) else None)


def source_data(conn,book,shared):
    row,cid,job=prep.find(conn,book,shared)
    if not job or job['state']!='completed':
        raise ERROR('stale',409)
    detail,groups=drafts.review(conn,book,shared,job['id'])
    if any(lock['local'] for lock in detail['locks']):
        raise ERROR('locked',409)
    return row,cid,job,detail,groups


def entries(conn,job):
    return {i:json.loads(body) for i,body in conn.execute(
        "SELECT id,body FROM character_proposals WHERE job=? AND state='pending' ORDER BY seq,rowid",(job,))}


def index_people(detail,groups):
    people={}
    forms=defaultdict(set)
    for card in detail['cards']:
        if not card.get('parent') and not card.get('bindingConflict'):
            people[card['id']]=dict(name=card['name'],card=card,canonical=card['translations'].get(card['name'],''),
                                    shared=bool(card.get('inherited')))
    for group in groups:
        people.setdefault(group['id'],dict(name=group['name'],card=group['card'],canonical=group['translation'],shared=False))
    for ident,p in people.items():
        name=p['name']
        for f in [name,*name.split(),*p['card']['aliases'],*(s['form'] for s in p['card'].get('scopedForms',[]))]:
            forms[drafts.key(f)].add(ident)
    return people,forms


def plan(conn,book,shared,only=None,repeat=False):
    row,cid,job,detail,groups=source_data(conn,book,shared)
    if json.loads(job['profile']).get('protocol') in cast.PROTOCOLS:
        return review.plan(conn,row,cid,job,detail,groups,only,repeat)
    if repeat:
        raise ERROR('invalid')
    chapters=json.loads(row['chapters'])
    raw=entries(conn,job['id'])
    workspace=conn.execute('SELECT glossary FROM workspace_glossaries WHERE document_fingerprint=? AND source_lang=? AND target_lang=?',
                           (row['fingerprint'],row['source_lang'],row['target_lang'])).fetchone()
    try:
        glossary=store.TerminologyManager.from_text(workspace[0] if workspace else '').terms
    except ValueError:
        glossary=[]
    if shared:
        glossary=[*glossary,*store.shared_glossary.load(conn,(shared,row['source_lang'],row['target_lang']))]
    canon={drafts.key(t.source):dict(source=t.source,target=t.target,mode=t.mode) for t in glossary}
    people,index=index_people(detail,groups)
    seen=dict(conn.execute('SELECT proposal,signature FROM character_verify_seen WHERE job=?',(job['id'],)))
    edits=set(r[0] for r in conn.execute('SELECT root FROM character_draft_edits WHERE job=?',(job['id'],)))
    distinct={uid:json.loads(body).get('distinctFrom') for uid,body in conn.execute('SELECT id,body FROM character_units WHERE job=?',(job['id'],))}
    packets=[]; group_count=0; disputes=0; signatures={}
    # Index extracted proof and one sentence on either side once for the complete book.
    passages=defaultdict(list)
    for fact in raw.values():
        pos=fact['offset']; ch=fact['chapter']; text=chapters[ch-1]
        begin=max(0,pos-140); stop=min(len(text),pos+len(fact['quote'])+140)
        for word in set(re.findall(r"[^\W_]+",text[begin:stop].casefold())):
            passages[word].append((ch,begin,stop))
    approved={c['id']:c for c in detail['cards'] if not c.get('parent') and not c.get('bindingConflict')}
    for group in groups:
        root=group['id']
        if only and root!=only or root in edits:
            continue
        identifiers={c['id'] for c in group['choices']}
        spellings=[group['name'],*group['name'].split(),*group['card']['aliases'],*(s['form'] for s in group['card'].get('scopedForms',[]))]
        for form in spellings:
            identifiers.update(index[drafts.key(form)])
        # Context can reveal a different full name or callsign even across extraction packets.
        quotes=' '.join(e['quote'] for e in group['card']['evidence']).casefold()
        for spelling,owners in index.items():
            if len(spelling)>2 and prep.surface_in(spelling,quotes):
                identifiers.update(owners)
        related=[]
        for ident in sorted(identifiers-{root}):
            if ident not in people:
                continue
            p=people[ident]; card=p['card']
            proofs=card['evidence']
            located=[]
            for e in [*proofs[:1],*proofs[-1:],*proofs]:
                a={k:e[k] for k in ('chapter','offset','quote')}
                if a not in located:located.append(a)
                if len(located)==3:break
            related.append(dict(id=ident,name=p['name'],aliases=card['aliases'][:12],canonical=p['canonical'],
                                shared=p['shared'],facts={k:v['value'] for k,v in card['facts'].items()},
                                evidence=located))
        # Oversized candidate neighbourhoods cannot be safely resolved by truncating to the first match.
        crowded=len(related)>12
        if crowded:
            related=[]
        manifest=dict(project=root,name=group['name'],canonical=group['translation'],target=group['target'],
                      contextual=group['contextual'],issues=group['issues'],related=related,crowded=crowded,
                      language=detail['targetLanguage'],terminology=[canon[k] for k in sorted({drafts.key(f) for f in spellings}) if k in canon][:32])
        manifest['distinct']=sorted({distinct[uid] for rid in group['rows'] if (uid:=raw[rid].get('unit')) and distinct.get(uid)})
        base=approved.get(group['target'])
        if base:
            manifest['approved']=dict(name=base['name'],aliases=base['aliases'][:20],shared=bool(base.get('inherited')),
                                      facts={k:{a:v for a,v in f.items() if a in ('value','from','to','author')} for k,f in base['facts'].items()},
                                      canonical=base['translations'].get(base['name'],''),evidence=base['evidence'][:3])
        bridges=[]
        words=re.findall(r"[^\W_]+",group['name'].casefold())
        windows=min((passages[w] for w in words),key=len,default=[])
        for ch,begin,stop in dict.fromkeys(windows):
            excerpt=chapters[ch-1][begin:stop]
            if any(identity_proof(group['name'],p['name'],excerpt) for p in related):
                bridges.append(dict(chapter=ch,offset=begin,quote=excerpt))
                if len(bridges)>=4:
                    break
        manifest['bridges']=bridges
        rows=[]
        for ident in group['rows']:
            fact=raw[ident]; ch=fact['chapter']; pos=fact['offset']
            item={k:fact[k] for k in ('name','mention','field','value','basis','chapter','offset','quote')}
            item.update(id=ident,scope=fact.get('scope','passage'),
                        contextStart=max(0,pos-360),context=chapters[ch-1][max(0,pos-360):pos+len(fact['quote'])+360])
            signature=store.digest([item,manifest])
            if not only and signature==seen.get(ident):
                continue
            signatures[ident]=signature
            if rows and (len(rows)>=16 or len(store.dump(rows))+len(store.dump(item))>11500):
                packets.append(dict(**manifest,rows=rows));rows=[]
            rows.append(item)
        if rows:
            packets.append(dict(**manifest,rows=rows))
            group_count+=1
            disputes+=bool(group['issues'])
    if only and not any(g['id']==only for g in groups):
        raise ERROR('stale',409)
    stamp=store.digest([job['id'],cid,detail['revision'],detail['collection'],[(g['id'],g['etag']) for g in groups],
                        sorted((k,p['canonical']) for k,p in people.items())])
    batches=protocol.group_packets(packets)
    return dict(book=book,collection=cid,job=job['id'],stamp=stamp,packets=batches,
                signatures=signatures,count=group_count,disputes=disputes)


def identity_proof(first,second,proof):
    """Only explicit equivalence licenses an automatic identity edge; co-occurrence is insufficient."""
    if drafts.key(first)==drafts.key(second):
        return False
    for a,b in ((first,second),(second,first)):
        relation=r'(?:,\s*(?:also\s+)?(?:known as|called|nicknamed|alias)|\s+(?:was|is)\s+(?:also\s+)?(?:known as|called|nicknamed)|\s+(?:signed as|used the callsign|used the alias|introduced (?:herself|himself|themselves) as)|\s*,\s*alias)\s*'
        if re.search(r'(?<!\w)'+re.escape(a)+relation+r'["“«]?'+re.escape(b)+r'(?!\w)',proof,re.I):
            return True
        if re.search(r'(?<!\w)'+re.escape(a)+r'\s*\(\s*'+re.escape(b)+r'\s*\)',proof,re.I):
            return True
        # A predicative office describes a contextual designation, not another person of that rank.
        if drafts.context_only(b,'en') and re.search(r'(?<!\w)'+re.escape(a)+r'\s+(?:was|is)\s+(?:the\s+|a\s+)?'+re.escape(b)+r'(?!\w)',proof,re.I):
            return True
        # A rank plus a complete name supplies the office/short designation in one noun phrase.
        if len(a.split())>1 and len(b.split())>1 and a.split()[-1].casefold()==b.split()[-1].casefold():
            if drafts.context_only(a.split()[0],'en') and prep.surface_in(a.split()[0]+' '+b,proof):
                return True
    return False


def state_stamp(conn,book,job):
    revision=store.book_row(conn,book)['revision']
    def values(sql,args):
        return [list(r) for r in conn.execute(sql,args)]
    return store.digest([revision,values('SELECT epoch FROM character_verify_generation WHERE book=?',(book,)),values('SELECT translation_id FROM character_runs WHERE book_id=? ORDER BY 1',(book,)),
                         values('SELECT id,state,card,body FROM character_proposals WHERE job=? ORDER BY id',(job,)),
                         values('SELECT root,signature,body FROM character_draft_edits WHERE job=? ORDER BY root',(job,)),
                         values('SELECT collection_id,id,body FROM character_shared_cards WHERE origin_book=? ORDER BY id',(book,))])


def apply_answers(conn,book,shared,run,packets,original):
    row,cid,job,detail,groups=source_data(conn,book,shared)
    chapters=json.loads(row['chapters'])
    report=dict(projects=len({p['project'] for p,_ in packets}),created=0,merged=0,corrected=0,rejected=0,
                approved=0,unresolved=0,decisions=[])
    journal=dict(cards={},rows={},marks={},seen={},overlays=[])
    if packets and packets[0][0].get('cast'):
        confirmed,held=review.apply(conn,book,cid,job,detail,packets,original,chapters,run,journal,report)
        return finalize(conn,book,shared,run,job,report,journal,confirmed,held,original)
    people,_=index_people(detail,groups)
    existing={c['id']:c for c in detail['cards'] if not c.get('parent') and not c.get('bindingConflict')}
    groupmap={g['id']:g for g in groups}
    incoming=entries(conn,job['id'])
    def remember(table, sql, ident, args):
        if ident not in journal[table]:
            old=conn.execute(sql,args).fetchone()
            journal[table][ident]=list(old) if old else None
    # Establish terminal destinations from the complete answer graph before applying either side of an edge.
    distinct_targets={p['project']:set(p.get('distinct',[])) for p,_ in packets}
    links=defaultdict(dict)
    for project,answers in packets:
        for d in answers.values():
            if d.get('link'):
                links[project['project']][d['target']]=d['link']
    for project,answers in packets:
        candidates=links[project['project']]
        for ident,d in list(answers.items()):
            if not candidates or d['action'] in ('defer','reject','split'):continue
            if len(candidates)!=1 or d['target'] and d['target'] not in candidates:
                answers[ident]=protocol.deferred(d,'identity_link')
            elif not d.get('link'):
                d['target'],d['link']=next(iter(candidates.items()))
    destinations=defaultdict(set)
    for p,answers in packets:
        for d in answers.values():
            if d['action'] not in ('defer','reject'):
                destinations[p['project']].add(d['target'] or p['project'])
    # Complementary abbreviated designations may both point to the same full-name anchor.
    # A different full personal name remains a competing identity even if the model nominates it too.
    companions=defaultdict(set)
    for src,targets in destinations.items():
        if len(targets)!=1 or src not in groupmap:continue
        dst=next(iter(targets))
        if dst==src or dst not in people or src in existing:continue
        words={w for w in drafts.key(groupmap[src]['name']).split() if not drafts.context_only(w,detail['sourceLanguage'])}
        if words and words<=set(drafts.key(people[dst]['name']).split()):
            companions[dst].add(src)
    competing=defaultdict(set)
    for packet,answers in packets:
        for r in packet['rows']:
            d=answers[r['id']]
            if d['action'] not in ('defer','reject') and r['field'] in store.FIELDS:
                destination=d['target'] or packet['target'] or packet['project']
                person=d['name'] if d['action']=='split' else ''
                competing[destination,person,r['field']].add(d['value'])
    for packet,answers in packets:
        for d in answers.values():
            if d['action'] not in ('defer','reject'):
                for extra in d.get('grammar',[]):
                    competing[d['target'] or packet['target'] or packet['project'],d['name'] if d['action']=='split' else '',extra['field']].add(extra['value'])
    confirmed=set(); merged=set(); corrected=set(); rejected=set(); held=set()
    assigned={}; splits={}
    # Resolve row-local approvals first; an edge may only attach to a real, validated terminal.
    # A model's intention to create an identity elsewhere in the batch is insufficient.
    ordered=sorted(((packet,r,answers[r['id']]) for packet,answers in packets for r in packet['rows']),
                   key=lambda item: bool(item[2]['target']) or item[2]['action'] in ('merge','supplement'))
    for packet,r,d in ordered:
        root=packet['project']; group=groupmap[root]
        choices={p['id'] for p in packet['related']}
        ident=r['id']; op=d['action']; proof=d['proof']; reason=d['reason']
        fact=incoming[ident]; name=d['name'].strip(); dest=d['target']; field=fact['field']
        old_value=fact['value']; value=d['value']; quote=fact['quote']
        target=dest or group['target'] or root
        anchored=bool(proof.strip() and proof in r['context'] and proof in chapters[r['chapter']-1] and
                      (proof in quote or quote in proof))
        link_anchor=None
        if op in ('merge','supplement') and proof and dest in people:
            anchors=[r,*packet['bridges']]
            anchors.extend(e for c in packet['related'] if c['id']==dest and not c['shared'] for e in c['evidence'])
            matches={(e['chapter'],e['offset']+pos)
                     for e in anchors if 1<=e['chapter']<=len(chapters) and e['quote'].count(proof)==1
                     and chapters[e['chapter']-1].startswith(e['quote'],e['offset'])
                     for pos in [e['quote'].find(proof)] if pos>=0 and
                     (not d.get('evidence_id') or protocol.eid(e)==d['evidence_id'] or
                      protocol.eid(dict(chapter=e['chapter'],offset=e['offset']+pos,quote=proof))==d['evidence_id'])}
            if len(matches)==1:
                ch,pos=matches.pop()
                link_anchor=dict(chapter=ch,offset=pos,quote=proof,field='source')
                anchored=True
        anchors=semantics.source_anchors(d,chapters)
        actor=people[dest]['name'] if dest in people else name
        semantic=semantics.attributable(d,anchors,actor,fact['mention'])
        local_proof=any(a['chapter']==r['chapter'] and a['offset']<r['offset']+len(quote)
                        and r['offset']<a['offset']+len(a['quote']) for a in anchors)
        if semantic and local_proof:
            anchored=True
        relation=d.get('link') or d
        identity_anchors=semantics.source_anchors(relation,chapters)
        same_cast={i for i in companions[dest] if drafts.key(people[i]['name'])!=drafts.key(packet['name'])}
        edge=dest in people and semantics.contextual_link(relation,identity_anchors,packet['name'],actor,people,{root,dest}|same_cast)
        if edge and local_proof and any(semantics.contains(fact['mention'],a['quote']) for a in anchors):
            semantic=bool(d.get('support') and d['support']!='uncertain' and d['reason'].strip())
            anchored=True
        if op not in ('reject','defer'):
            conflict=len(competing[target,name if op=='split' else '',field])>1
            safe=d.get('support')!='uncertain' and not conflict and anchored and not packet['crowded'] and bool(name) and len(name)<=180
            attested_form=field in ('mention','surname','alias','callsign','title','role') and dest in people and link_anchor and identity_proof(fact['mention'],people[dest]['name'],proof)
            safe=safe and (fact['basis']=='direct' or attested_form or semantic and local_proof or op=='correct' or op=='split' and name==fact['mention']) and not fact.get('original')
            if root in existing and dest and dest!=root:
                # Reviewing an extracted project must never reassign an already approved identity.
                safe=False
            if op in ('merge','supplement') or dest and dest!=root:
                safe=safe and dest not in packet.get('distinct',[]) and root not in distinct_targets.get(dest,set())
                safe=safe and dest in choices and destinations[root]=={dest} and not destinations.get(dest,set())-{dest}
                safe=safe and (dest in existing or dest in confirmed)
                safe=safe and dest in people and (edge or any(identity_proof(fact['name'],actor,a['quote']) for a in identity_anchors) or identity_proof(fact['name'],actor,proof))
                safe=safe and not any(pid!=dest and p['name']==people[dest]['name'] for pid,p in people.items())
                name=people[dest]['name'] if dest in people else name
            elif op=='split':
                safe=safe and not dest and name!=group['name'] and prep.surface_in(name,quote) and name in (fact['name'],fact['mention'])
                safe=safe and not any(p['name']==name for other,p in people.items() if other!=root)
                target=splits.setdefault((root,name),uuid.uuid4().hex)
            else:
                # A fully named anchor can stand alone while a weaker designation remains in dispute.
                full_anchor=len(name.split())>1 and not drafts.context_only(name.split()[0],detail['sourceLanguage']) and all(
                    drafts.key(c['name'])!=drafts.key(name) for c in group['choices'] if c['id']!=root)
                safe=safe and name==group['name'] and not group['contextual'] and (
                    not group['choices'] or bool(group['target']) or full_anchor)
                safe=safe and (prep.surface_in(name,quote) or bool(group['links']) or semantic and local_proof)
            safe=safe and not drafts.context_only(name,detail['sourceLanguage'])
            if field in ('mention','title','role','address','alias') and drafts.context_only(fact['mention'],detail['sourceLanguage']):
                safe=safe and len(re.findall(r'(?<!\w)'+re.escape(fact['mention'])+r'(?!\w)',quote,re.I))==1
            if field in ('alias','callsign') and r['scope']=='book':
                other_owners={i for i,c in existing.items() if drafts.key(fact['mention']) in
                              {drafts.key(f) for f in (c['name'],*c['aliases'])}}
                safe=safe and not other_owners-{target}
            if field in ('alias','callsign','surname','role','title') and fact['mention']!=name:
                safe=safe and (semantic and local_proof or identity_proof(name,fact['mention'],proof) or
                    any(link['current']['quote']==quote and link['previous']['quote'] in proof for link in group['links']))
            if field=='mention' and op not in ('split','merge','supplement') and fact['mention']!=name:
                safe=safe and (semantic and local_proof or identity_proof(name,fact['mention'],proof))
            supported_grammar=semantic and local_proof and semantics.grammar_supported(field,value,d,anchors,actor,detail['sourceLanguage'])
            if value!=old_value and supported_grammar:
                safe=safe and op=='correct'
            elif value!=old_value:
                safe=safe and op=='correct' and field in store.GRAMMAR
                try:
                    validated=prep.anchored(dict(name=fact['name'],mention=fact['mention'],field=field,value=value,
                        basis='direct',quote=quote,offset=0),quote,r['chapter'],r['offset'],detail['sourceLanguage'])
                    safe=safe and validated['basis']=='direct'
                except (ValueError,TypeError):
                    safe=False
            # A co-occurring gender marker about another person cannot justify an automatic decision.
            if (field=='identity' or field=='agreement' and not supported_grammar) and value in ('female','male','man','woman','masculine','feminine','nonbinary'):
                marker={'man':'man|male|boy','masculine':'man|male|boy','woman':'woman|female|girl',
                        'feminine':'woman|female|girl','nonbinary':'nonbinary|non-binary'}.get(value,re.escape(value))
                safe=safe and bool(re.search(re.escape(fact['name'])+r'\s*(?:,|\bis\b|\bwas\b)\s*(?:an?\s+)?(?:'+marker+r')\b',quote,re.I))
            if field=='pronouns' and not supported_grammar and detail['sourceLanguage']=='en':
                # Require attribution to the person: an object pronoun after the name may describe someone else.
                forms=r'\s*/\s*'.join(re.escape(f.strip()) for f in value.split('/'))
                subject=re.escape(fact['name'])
                stated=re.search(subject+r"\s*(?:\(\s*|[,;:]\s*pronouns?\s*[:=]?\s*|(?:['’]s)?\s+(?:uses|used|pronouns (?:are|were))\s+)"+forms+r'\b',quote,re.I)
                safe=safe and bool(stated)
            if not safe:
                reason='conflict' if conflict else ('foreign_target' if dest and dest not in choices
                       else 'identity_link' if op in ('merge','supplement') else 'evidence')
                op='defer'
        if op=='reject' and (not anchored or d.get('support')=='uncertain' or fact.get('original')):
            op='defer';reason='evidence'
        card_id=None
        additions=[]
        if op not in ('reject','defer'):
            base=existing.get(target)
            if base and base.get('inherited'):
                overlay=conn.execute('SELECT local FROM character_overlays WHERE book=? AND collection=? AND shared=?',
                                     (book,cid,target)).fetchone()
                local=overlay[0] if overlay else assigned.get(target) or uuid.uuid4().hex
            else:
                local=assigned.get(target,target)
            previous=conn.execute('SELECT body FROM character_cards WHERE book_id=? AND id=?',(book,local)).fetchone()
            body=json.loads(previous[0]) if previous else dict(name=base['name'] if base else name,aliases=[],facts={},evidence=[])
            anchor=dict(chapter=r['chapter'],offset=r['offset'],quote=quote)
            if field in store.FIELDS:
                newval=prep.AGREEMENT.get(value,value) if field=='agreement' else value
                newfact=dict(value=newval)
                if field not in store.BOOK_GRAMMAR:
                    newfact.update({'from':r['chapter'],'to':r['chapter']})
                    if r['scope']!='chapter':
                        newfact['spans']=[anchor]
                old=body['facts'].get(field) or (base or {}).get('facts',{}).get(field)
                if old and (old['value']!=newval or old.get('spans') and anchor not in old['spans']
                            or not old.get('from',1)<=r['chapter']<=old.get('to',len(chapters))):
                    op='defer';reason='conflict'
                elif not old:
                    body['facts'][field]=newfact
            if op!='defer':
                evidence={**anchor,'field':field if field in store.FIELDS else ('mention' if quote==fact['mention'] else 'source')}
                for source in (evidence,link_anchor,*({**a,'field':'source'} for a in [*anchors,*identity_anchors])):
                    if source and source not in body['evidence']:
                        body['evidence'].append(source)
                form=fact['mention']
                if form!=body['name'] and prep.surface_in(form,quote):
                    kind=field if field in drafts.KINDS and field!='name' else 'alias'
                    if kind in ('alias','callsign') and field in ('alias','callsign') and r['scope']=='book' and not drafts.context_only(form,detail['sourceLanguage']):
                        if form not in body['aliases']:
                            body['aliases'].append(form)
                    else:
                        scoped=dict(**anchor,form=form,kind=kind,scope='passage')
                        if quote.count(form)==1:
                            scoped.update(offset=r['offset']+quote.index(form),quote=form)
                        if scoped not in body.setdefault('scopedForms',[]):
                            body['scopedForms'].append(scoped)
                for extra in d.get('grammar',[]):
                    k,v=extra['field'],extra['value']
                    refs=semantics.source_anchors(extra,chapters)
                    actual=prep.AGREEMENT.get(v,v) if k=='agreement' else v
                    old=body['facts'].get(k) or (base or {}).get('facts',{}).get(k)
                    ok=semantics.grammar_supported(k,v,extra,refs,name,detail['sourceLanguage'])
                    ok=ok and len(competing[target,name if op=='split' else '',k])==1 and (not old or old['value']==actual)
                    additions.append(dict(field=k,value=v,applied=bool(ok),reason=extra['reason'] if ok else 'evidence',
                                          evidence=[protocol.eid(a) for a in refs]))
                    if not ok or old:continue
                    body['facts'][k]={'value':actual,'scope':'book'}
                    for a in refs:
                        source={**a,'field':k}
                        if source not in body['evidence']:body['evidence'].append(source)
                try:
                    record=store.validate(body,chapters)
                except store.CharacterError as exc:
                    if exc.code not in ('invalid','range','evidence'):
                        raise
                    op='defer'; reason='evidence'
            if op!='defer':
                remember('cards','SELECT body FROM character_cards WHERE book_id=? AND id=?',local,(book,local))
                # Preserve authorship of existing facts; only newly verified facts receive AI provenance.
                for k,f in record['facts'].items():
                    f['author']=(body['facts'][k].get('author') or 'verification')
                conn.execute("""INSERT INTO character_cards VALUES (?,?,NULL,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body
                                WHERE character_cards.book_id=excluded.book_id""",(local,book,store.dump(record)))
                if base and base.get('inherited') and not overlay:
                    conn.execute('INSERT INTO character_overlays VALUES(?,?,?,?)',(book,cid,target,local))
                    journal['overlays'].append([book,cid,target,local])
                remember('marks','SELECT * FROM character_verify_marks WHERE book=? AND card=?',local,(book,local))
                if not journal['cards'][local] or journal['marks'][local]:
                    conn.execute('INSERT OR REPLACE INTO character_verify_marks VALUES(?,?,?,?)',(book,local,store.digest(record),run))
                assigned[target]=local; card_id=local;confirmed.add(local)
                if dest and dest!=root:
                    merged.add(root)
                if op in ('correct','split'):
                    corrected.add(root)
        if op=='defer':
            held.add(root)
        else:
            remember('rows','SELECT state,card FROM character_proposals WHERE job=? AND id=?',ident,(job['id'],ident))
            conn.execute('UPDATE character_proposals SET state=?,card=? WHERE id=?',('rejected' if op=='reject' else 'accepted',card_id,ident))
            if op=='reject':
                rejected.add(root)
        remember('seen','SELECT * FROM character_verify_seen WHERE job=? AND proposal=?',ident,(job['id'],ident))
        conn.execute('INSERT OR REPLACE INTO character_verify_seen VALUES(?,?,?,?)',(job['id'],ident,original[ident],run))
        report['decisions'].append(dict(project=root,name=group['name'],row=ident,field=field,action=op,target=card_id,
                                        reason=reason,grammar=additions if card_id else [],chapter=r['chapter'],offset=r['offset'],evidence=d.get('evidence_id') or protocol.eid(r),technical=d.get('issue'),proof=proof if anchored else '',before=old_value,after=value if op!='defer' else old_value))
    report.update(created=sum(value is None for value in journal['cards'].values()),merged=len(merged),corrected=len(corrected),
                  rejected=len(rejected),approved=len(confirmed),unresolved=len(held))
    return finalize(conn,book,shared,run,job,report,journal,confirmed,held,original)


def finalize(conn,book,shared,run,job,report,journal,confirmed,held,original):
    profile=json.loads(conn.execute('SELECT profile FROM character_verifications WHERE id=?',(run,)).fetchone()[0])
    report['mode']=profile.get('mode','normal')
    report['profile']={k:profile[k] for k in ('provider','model','format','effort') if k in profile}
    report['withGrammar']=sum(bool(set(json.loads(conn.execute('SELECT body FROM character_cards WHERE book_id=? AND id=?',
                        (book,ident)).fetchone()[0])['facts']) & {'agreement','pronouns','number'}) for ident in confirmed)
    report['identityOnly']=len(confirmed)-report['withGrammar']
    totals=[json.loads(r[0]) for r in conn.execute('SELECT usage FROM character_verify_packets WHERE run=? AND usage IS NOT NULL',(run,))]
    for key in ('input','output','reasoning'):
        values=[u[key+'_tokens'] for u in totals if type(u.get(key+'_tokens')) is int]
        report[key]=sum(values) if values else None
    if journal['cards']:
        conn.execute('UPDATE character_books SET revision=revision+1 WHERE id=?',(book,))
    # The pass itself may have created the local target of an outstanding row.
    # Record that final input so an unchanged unresolved question is retried only on explicit request.
    current_signatures={}
    if held or report.get('optional'):
        current=plan(conn,book,shared)
        current_signatures=current['signatures']
        conn.executemany('UPDATE character_verify_seen SET signature=? WHERE job=? AND proposal=? AND run=?',
                         [(signature,job['id'],ident,run) for ident,signature in current['signatures'].items()])
    technical={d['row'] for d in report['decisions'] if d['technical']}
    # Keep defective rows out of bulk manual approval, but make them eligible for the next preview.
    conn.executemany('UPDATE character_verify_seen SET signature=? WHERE job=? AND proposal=? AND run=?',
                     [('retry:'+current_signatures.get(i,original[i]),job['id'],i,run) for i in technical])
    if conn.execute('PRAGMA foreign_key_check(character_cards)').fetchone():
        raise ERROR('storage',500)
    problems=defaultdict(int)
    for (diagnostic,) in conn.execute("""SELECT a.issues FROM character_verify_receipts a WHERE a.run=? AND
                                      a.attempt=(SELECT max(b.attempt) FROM character_verify_receipts b WHERE b.run=a.run AND b.seq=a.seq)""",(run,)):
        for code,count in json.loads(diagnostic).items():
            problems[code]+=count
    for code in {d['technical'] for d in report['decisions'] if d['technical']}:
        problems.setdefault(code,sum(d['technical']==code for d in report['decisions']))
    report['issues']=dict(problems)
    if report.get('protocol')==cast.PROTOCOL:
        report['filteredLinks']=report['issues'].pop('identity_link',0)
        report['technicalCount']=sum(n for code,n in problems.items() if code!='identity_link')
    report['rows']={op:sum(d['action']==op for d in report['decisions']) for op in OPS if any(d['action']==op for d in report['decisions'])}
    extra_held=any(not f['applied'] and not f.get('proofOnly') for d in report['decisions'] for f in d['grammar'])
    actionable={k:v for k,v in problems.items() if k!='identity_link' or report.get('protocol')!=cast.PROTOCOL}
    state='completed_with_issues' if held or actionable or extra_held else 'completed'
    reason=next(iter(actionable),'') or ('review_pending' if held or extra_held else '')
    for decision in report['decisions']:
        if decision['action'] in ('reject','defer'):
            prep.LOG.info('Character verification decision run=%s project=%s row=%s evidence=%s action=%s reason=%s',
                          run,decision['project'],decision['row'],decision['evidence'],decision['action'],
                          decision['technical'] or (decision['reason'] if decision['reason'] in ('evidence','conflict','identity_link','unproven_link','ambiguous_owner','unconfirmed_target','part_conflict','protected','different_people') else 'model'))
    prep.LOG.info('Character verification result run=%s approved=%s merged=%s rejected=%s deferred=%s partial=%s unresolved=%s applied_rows=%d decisions=%s',
                  run,report['approved'],report['merged'],report['rejected'],report['rows'].get('defer',0),
                  report.get('partial',0), report['unresolved'],len(journal['rows']),store.dump(report['rows']))
    conn.execute("UPDATE character_verifications SET state=?,reason=?,stopped=?,report=?,undo=?,post_stamp=? WHERE id=?",
                 (state,reason,int(time.time()),store.dump(report),store.dump(journal),state_stamp(conn,book,job['id']),run))


def undo(conn,book,shared,ident):
    conn.execute('BEGIN IMMEDIATE')
    _,cid,job,_,_=source_data(conn,book,shared)
    run=conn.execute('SELECT * FROM character_verifications WHERE id=? AND book=? AND collection=?',(ident,book,cid)).fetchone()
    if (not run or run['state'] not in FINISHED[:2] or latest(conn,book,cid)['id']!=ident
            or run['post_stamp']!=state_stamp(conn,book,job['id'])):
        raise ERROR('stale',409)
    journal=json.loads(run['undo'])
    for link in journal['overlays']:
        conn.execute('DELETE FROM character_overlays WHERE book=? AND collection=? AND shared=? AND local=?',link)
    for i,old in journal['cards'].items():
        if old is None:
            conn.execute('DELETE FROM character_cards WHERE book_id=? AND id=?',(book,i))
        else:
            conn.execute('UPDATE character_cards SET body=? WHERE book_id=? AND id=?',(old[0],book,i))
    for i,old in journal['rows'].items():
        conn.execute('UPDATE character_proposals SET state=?,card=? WHERE id=?',(*old,i))
    for key,table,column,owner in [('marks','character_verify_marks','book',book),('seen','character_verify_seen','job',job['id'])]:
        for i,old in journal[key].items():
            conn.execute(f"DELETE FROM {table} WHERE {column}=? AND {'card' if key=='marks' else 'proposal'}=?",(owner,i))
            if old:
                conn.execute(f'INSERT INTO {table} VALUES(?,?,?,?)',old)
    conn.execute('UPDATE character_books SET revision=revision+1 WHERE id=?',(book,))
    conn.execute("UPDATE character_verifications SET state='undone' WHERE id=?",(ident,))



def raw_answers(conn,run,seq,packet,batch):
    raw=conn.execute('SELECT raw,issues FROM character_verify_receipts WHERE run=? AND seq=? ORDER BY attempt DESC LIMIT 1',
                     (run,seq)).fetchone()
    if raw:
        terminal={k:n for k,n in json.loads(raw['issues']).items() if k in ('truncated','incomplete','empty','http_json','refusal','filtered')}
        if terminal:
            return {},terminal
    text=raw[0] if raw else packet['answer'] if packet['state']=='received' else None
    if text is not None:
        try:
            return protocol.decode(text,batch)
        except protocol.PacketError as error:
            return {},{str(error):1}
    if packet['state'] in ('accepted','partial') and packet['answer']:
        cached=json.loads(packet['answer'])
        # Beta.5 retained the model's normalized decisions but no longer had their wire envelope.
        # Apply today's evidence/identity checks before reusing them. New partials retain their specific errors.
        if not batch[0].get('cast') and all('evidence_id' not in d and 'issue' not in d for d in cached.values()):
            return protocol.decode(store.dump({'decisions':list(cached.values())}),batch)
        return cached,{}
    return {},{}


def repeat_mode(profile):
    return 'expanded' if profile.get('mode')=='expanded' else profile.get('mode')=='unresolved'


def inputs(conn,book,shared,only,profile):
    planned=plan(conn,book,shared,only,repeat_mode(profile))
    old=latest(conn,book,planned['collection'])
    packets=[]
    if old and old['profile']==store.dump(profile) and old['state']!='undone':
        packets=list(conn.execute('SELECT * FROM character_verify_packets WHERE run=? ORDER BY seq',(old['id'],)))
    saved=[json.loads(p['payload']) for p in packets]
    reusable={}
    def cache_key(row,part):
        # Split reviews share a project ID. The exact fragment (including its
        # evidence and alternatives) is the smallest reusable unit in cast-v2.
        if part.get('version')==2:
            return store.digest(part)
        return row['id']
    reviewed=dict(conn.execute('SELECT proposal,signature FROM character_verify_seen WHERE run=?',(old['id'],))) if old else {}
    local_packets={}
    def collect(packet,batch,source_run,seen):
        answers,issues=raw_answers(conn,source_run['id'],packet['seq'],packet,batch)
        for part in batch:
            manifest={k:v for k,v in part.items() if k!='rows'}
            for row in part['rows']:
                ident=row['id'];d=answers.get(ident)
                current=planned['signatures'].get(ident)
                recovered=seen.get(ident)=='retry:'+str(current)
                matches=(part.get('version')==2 or current==store.digest([row,manifest]))
                if (d and not d.get('issue') and current and
                        (recovered or source_run['state'] not in FINISHED and matches)):
                    reusable.setdefault(cache_key(row,part),d)
        return answers,issues
    for p,batch in zip(packets,saved):
        local_packets[p['seq']]=collect(p,batch,old,reviewed)
    # A targeted review can become the newest run before a whole-book pass resumes.
    # Older unfinished checkpoints remain reusable under exactly the same per-row input signature.
    if old and old['state']!='undone' and planned['signatures']:
        older=conn.execute('''SELECT * FROM character_verifications v WHERE book=? AND collection=? AND extraction=?
                              AND profile=? AND rowid < (SELECT rowid FROM character_verifications WHERE id=?)
                              AND rowid > coalesce((SELECT max(rowid) FROM character_verifications WHERE book=v.book
                              AND collection=v.collection AND state='undone'),0)
                              AND state IN ('interrupted','paused','running','pausing') ORDER BY rowid DESC''',
                           (book,planned['collection'],planned['job'],store.dump(profile),old['id']))
        for prior in older:
            for pkt in conn.execute('SELECT * FROM character_verify_packets WHERE run=?',(prior['id'],)):
                parts=json.loads(pkt['payload'])
                if any(r['id'] in planned['signatures'] and cache_key(r,p) not in reusable for p in parts for r in p['rows']):
                    collect(pkt,parts,prior,{})
    # Resume precisely the same set of requests and the same verification profile.
    same=bool(old and old['state'] not in FINISHED and packets and
              old['signature']==store.digest([planned['stamp'],saved,profile]) and
              {r['id'] for b in saved for p in b for r in p['rows']}==set(planned['signatures']))
    if same:
        planned['packets']=saved
    elif reusable:
        # A reviewed row may move to another batch after an edit elsewhere in the book.
        # Carry decisions only when that row and its entire identity neighbourhood match.
        ready=[]; needed=[]
        for batch in planned['packets']:
            for part in batch:
                for dest,cached in ((ready,True),(needed,False)):
                    rows=[r for r in part['rows'] if (cache_key(r,part) in reusable)==cached]
                    if rows:
                        dest.append({**part,'rows':rows})
        planned['packets']=protocol.group_packets(ready)+protocol.group_packets(needed)
    available={}
    for seq,batch in enumerate(planned['packets']):
        if same:
            decisions,issues=local_packets[seq]
            if decisions:
                available[seq]=(decisions,issues)
        else:
            ids={r['id']:cache_key(r,p) for p in batch for r in p['rows']}
            if all(k in reusable for k in ids.values()):
                available[seq]=({i:reusable[k] for i,k in ids.items()},{})
    # Changing provider, effort, or the most recent run does not settle an outstanding POST.
    def ids_in(batch):
        return {r['id'] for part in batch for r in part['rows']}
    wanted={seq:ids_in(batch) for seq,batch in enumerate(planned['packets']) if seq not in available}
    uncertain={}
    for rid,seq,payload in conn.execute("""SELECT p.run,p.seq,p.payload FROM character_verify_packets p
            JOIN character_verifications v ON p.run=v.id WHERE v.book=? AND v.collection=?
            AND v.extraction=? AND p.state IN ('unknown','sent')""",(book,planned['collection'],planned['job'])):
        group=ids_in(json.loads(payload))
        if any(group & ids for ids in wanted.values()):
            uncertain[rid,seq]=group
    runs={rid for rid,_ in uncertain}
    retry=next(iter(runs)) if len(runs)==1 else store.digest(sorted(uncertain)) if runs else None
    blocked={i for i,ids in wanted.items() if any(ids & group for group in uncertain.values())}
    # Continue an incomplete pass with new settings without repurchasing its answered projects.
    completed=set()
    if (old and old['state']!='undone' and old['extraction']==planned['job'] and
            bool(repeat_mode(json.loads(old['profile'])))==bool(repeat_mode(profile))):
        prior=list(conn.execute("SELECT state,payload FROM character_verify_packets WHERE run=?",(old['id'],)))
        if any(state in ('pending','sent','needs_retry','unknown','skipped') for state,_ in prior):
            for state,encoded in prior:
                if state in ('accepted','partial','received','skipped'):
                    completed.update(ids_in(json.loads(encoded)))
    planned.update(blocked=blocked,uncertain=uncertain,
                   answered={i for i,ids in wanted.items() if ids & completed}-blocked)
    signature=store.digest([planned['stamp'],planned['packets'],profile])
    token=store.digest([signature,sorted(available),old['id'] if old else '',sorted(uncertain),sorted(planned['answered'])])
    return planned,old,same,available,signature,token,retry


def start(path,book,shared,body,profile,generate,shutdown):
    local=body.get('localOnly') is True
    guard=prep.PreparationLocks(path,book)
    try:
        guard.claim()
    except ProgressError:
        raise ERROR('busy',409) from None
    try:
        with store.connection(path) as conn:
            conn.execute('BEGIN IMMEDIATE')
            planned,old,same,available,signature,token,retry=inputs(conn,book,shared,body.get('only'),profile)
            if planned['collection']!=body.get('collection') or token!=body.get('stamp') or not planned['packets']:
                raise ERROR('stale',409)
            safe=body.get('continueOnly') is True
            if not local and not safe and retry and body.get('retry')!=retry:
                raise ERROR('retry_decision',409)
            planned['skip']=(planned['blocked']|planned['answered']) if safe else set()
            if safe and not local and len(planned['skip'])+len(available)>=len(planned['packets']):
                raise ERROR('nothing_saved',409)
            if local and not available:
                raise ERROR('nothing_saved',409)
            if same:
                run=old['id']
                conn.execute("UPDATE character_verifications SET state='running',reason='',stopped=NULL WHERE id=?",(run,))
            else:
                run=uuid.uuid4().hex
                conn.execute("""INSERT INTO character_verifications(id,book,collection,extraction,signature,profile,state,started)
                             VALUES(?,?,?,?,?,?,'running',?)""",(run,book,planned['collection'],planned['job'],signature,store.dump(profile),int(time.time())))
                conn.executemany("INSERT INTO character_verify_packets VALUES(?,?,?,'pending',NULL,NULL)",
                                 [(run,i,store.dump(p)) for i,p in enumerate(planned['packets'])])
            for seq,(answers,issues) in available.items():
                state='partial' if issues or any(d.get('issue') for d in answers.values()) else 'accepted'
                conn.execute('UPDATE character_verify_packets SET state=?,answer=? WHERE run=? AND seq=?',
                             (state,store.dump(answers),run,seq))
                if issues:
                    conn.execute('UPDATE character_verify_receipts SET issues=? WHERE run=? AND seq=? AND attempt=(SELECT max(attempt) FROM character_verify_receipts WHERE run=? AND seq=?)',(store.dump(issues),run,seq,run,seq))
        threading.Thread(name='tolmachex-character-verification',target=work,
                         args=(path,book,shared,run,planned,body.get('only'),None if local else generate,guard,shutdown),
                         daemon=True).start()
    except BaseException:
        guard.release()
        raise
    return run


def paused(conn,run,shutdown):
    if (shutdown and shutdown.is_set()) or conn.execute('SELECT state FROM character_verifications WHERE id=?',(run,)).fetchone()[0]=='pausing':
        conn.execute("UPDATE character_verifications SET state='paused',stopped=? WHERE id=?",(int(time.time()),run))
        return True
    return False


def work(path,book,shared,run,planned,only,generate,guard,shutdown):
    stage='storage';seq=-1
    try:
        with store.connection(path) as conn:
            profile=json.loads(conn.execute('SELECT profile FROM character_verifications WHERE id=?',(run,)).fetchone()[0])
        prep.LOG.info('Character verification start run=%s book=%s provider=%s model=%s format=%s packets=%d local=%s',
                      run,book,profile['provider'],profile['model'],profile['format'],len(planned['packets']),generate is None)
        for seq,batch in enumerate(planned['packets']):
            with store.connection(path) as conn:
                conn.execute('BEGIN IMMEDIATE')
                if paused(conn,run,shutdown):
                    return
                pkt=conn.execute('SELECT * FROM character_verify_packets WHERE run=? AND seq=?',(run,seq)).fetchone()
                if pkt['state'] in ('accepted','partial'):
                    continue
                if generate is None or seq in planned.get('skip',()):
                    state=('unknown' if pkt['state'] in ('sent','unknown') else
                           'skipped' if seq in planned.get('answered',()) else 'needs_retry')
                    conn.execute('UPDATE character_verify_packets SET state=? WHERE run=? AND seq=?',(state,run,seq))
                    continue
                sending={r['id'] for part in batch for r in part['rows']}
                for (rid,prior),group in planned.get('uncertain',{}).items():
                    if group<=sending:
                        conn.execute("UPDATE character_verify_packets SET state='acknowledged' WHERE run=? AND seq=? AND state IN ('unknown','sent')",(rid,prior))
                conn.execute("UPDATE character_verify_packets SET state='sent' WHERE run=? AND seq=?",(run,seq))
            stage='transport'
            token=prep.PACKET.set(f'run={run} packet={seq+1}')
            started=time.monotonic()
            try:
                transport_issue=None
                try:
                    message = review.prompt(batch) if batch[0].get('cast') else protocol.INSTRUCTIONS+'\n'+store.dump(protocol.message(batch))
                    raw,usage=generate(message)
                except Exception as exc:
                    transport_issue=prep.failure_reason(exc)
                    if transport_issue not in ('truncated','incomplete','empty','http_json','refusal','filtered'):
                        raise
                    raw,usage=getattr(exc,'partial_text','') or '',getattr(exc,'usage',{}) or {}
            finally:
                prep.PACKET.reset(token)
            elapsed=round((time.monotonic()-started)*1000)
            stage='storage'
            with store.connection(path) as conn:
                conn.execute('BEGIN IMMEDIATE')
                attempt=conn.execute('SELECT coalesce(max(attempt),0)+1 FROM character_verify_receipts WHERE run=? AND seq=?',(run,seq)).fetchone()[0]
                conn.execute('INSERT INTO character_verify_receipts(run,seq,attempt,raw,usage,issues) VALUES(?,?,?,?,?,?)',
                             (run,seq,attempt,raw,store.dump(usage),store.dump({transport_issue:1} if transport_issue else {})))
                # The receipt is durable before parsing. It contains only assistant output and numeric usage.
                old_usage=json.loads(pkt['usage'] or '{}')
                total={k:old_usage.get(k,0)+v for k,v in usage.items() if type(v) is int}
                total={**old_usage,**total}
                conn.execute("UPDATE character_verify_packets SET state='received',usage=? WHERE run=? AND seq=?",(store.dump(total),run,seq))
            stage='decode'
            try:
                if transport_issue:
                    raise protocol.PacketError(transport_issue)
                answers,issues=protocol.decode(raw,batch)
                state='partial' if issues else 'accepted'
            except protocol.PacketError as exc:
                answers,issues,state={}, {str(exc):1}, 'needs_retry'
            stage='storage'
            with store.connection(path) as conn:
                conn.execute('UPDATE character_verify_receipts SET issues=? WHERE run=? AND seq=? AND attempt=?',
                             (store.dump(issues),run,seq,attempt))
                conn.execute('UPDATE character_verify_packets SET state=?,answer=? WHERE run=? AND seq=?',
                             (state,store.dump(answers) if answers else None,run,seq))
            prep.LOG.info('Character verification checkpoint run=%s packet=%d state=%s elapsed_ms=%d rows=%d issues=%s input=%s output=%s reasoning=%s',
                          run,seq+1,state,elapsed,len(answers),store.dump(issues),usage.get('input_tokens'),usage.get('output_tokens'),usage.get('reasoning_tokens'))
        stage='apply'
        with store.connection(path) as conn:
            conn.execute('BEGIN IMMEDIATE')
            if paused(conn,run,shutdown):
                return
            if plan(conn,book,shared,only,repeat_mode(profile))['stamp']!=planned['stamp']:
                raise ERROR('stale',409)
            parts=[]
            for pkt in conn.execute('SELECT * FROM character_verify_packets WHERE run=? ORDER BY seq',(run,)):
                answers=json.loads(pkt['answer']) if pkt['state'] in ('accepted','partial') else {}
                last=conn.execute('SELECT issues FROM character_verify_receipts WHERE run=? AND seq=? ORDER BY attempt DESC LIMIT 1',(run,pkt['seq'])).fetchone()
                missing=next(iter(json.loads(last[0])),'no_response') if last else 'no_response'
                for p in json.loads(pkt['payload']):
                    parts.append((p,{r['id']:answers.get(r['id']) or protocol.deferred(r,missing) for r in p['rows']}))
            apply_answers(conn,book,shared,run,parts,planned['signatures'])
    except Exception as exc:
        reason=prep.failure_reason(exc)
        prep.LOG.warning('Character verification stopped run=%s packet=%s stage=%s reason=%s',run,seq+1,stage,reason)
        with store.connection(path) as conn:
            if stage=='transport' and not prep.unknown_outcome(reason):
                conn.execute("UPDATE character_verify_packets SET state='invalid' WHERE run=? AND state='sent'",(run,))
            conn.execute("UPDATE character_verifications SET state='interrupted',stopped=?,reason=? WHERE id=?",(int(time.time()),reason,run))
    finally:
        guard.release()
