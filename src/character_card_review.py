"""Review one complete actor at a time, keeping source coordinates outside the model."""
from collections import Counter, defaultdict
import json
import re
import uuid

import character_catalog as cast
import character_store as store
from character_drafts import key
import character_identity as identity
from character_catalog import visible, generic

ERROR = store.CharacterError


def index_lines(chapters, items):
    """Retrieve original passages once per chapter, including independent short-name hits."""
    needed = defaultdict(set)
    for p in items.values():
        for a in p['evidence'] + [v['anchor'] for v in p['facts'] + p['forms']]:
            needed[a['chapter']].add(a['offset'])
    result = {}
    for ch,positions in needed.items():
        lines = list(cast.sentences(chapters[ch-1],ch))
        for i,a in enumerate(lines):
            if a['offset'] in positions:
                result[ch,a['offset']] = lines[max(0,i-1):i+4]
    return result


def examples(person, contexts, chapters):
    anchors = []
    for a in [*person['evidence'],*(s['anchor'] for s in person['forms']+person['facts'])]:
        if a not in anchors:
            anchors.append(a)
    results = list(anchors)
    for a in anchors:
        near = contexts.get((a['chapter'],a['offset']),[])
        for other in near:
            if other not in results and len(results)<18:
                results.append(other)
    # Include a real occurrence of a potential abbreviation outside the full name.
    for form in cast.variants(person['name']):
        if any(visible(form, re.sub(re.escape(person['name']),'',a['quote'],flags=re.I)) for a in results):
            continue
        for a in anchors[:2]:
            pos = a['offset']
            start = max(0,pos-800)
            text = chapters[a['chapter']-1][start:pos+len(a['quote'])+1100]
            match = next((t for t in cast.sentences(text,a['chapter'],start)
                          if visible(form,re.sub(re.escape(person['name']),'',t['quote'],flags=re.I))),None)
            if match and match not in results:
                results.append(match)
                break
    return sorted(results,key=lambda a:(a['chapter'],a['offset']))


def book_parts(part, person, contexts):
    """Bound each request, including a single large actor. Keep a common identity anchor."""
    first=part['base'][0]
    anchors={}
    for a in [*part['base'],*(v['anchor'] for v in part['forms']+part['facts'])]:
        anchors[store.digest(a)]=a
    # Redundant occurrences live in character_units. Keep first, last, changed forms,
    # distinct witnesses and every disputed endpoint in the model's view.
    required=[first,*person['checks'],part['base'][-1],
              *(f['anchor'] for f in part['facts']+part['forms'])]
    for q in part.get('pendingFacts',[]):
        a={k:q[k] for k in ('chapter','offset','quote')}
        anchors[store.digest(a)]=a
        required.append(a)
    keep={store.digest(a) for a in required}
    selected=[a for k,a in anchors.items() if k in keep]
    def segment(items,near=True):
        base=[a for a in items if a in part['base']]
        passages=list(items)
        if near:
            for a in items:
                for v in contexts.get((a['chapter'],a['offset']),[]):
                    if v not in passages and len(passages)<max(18,len(items)+6):
                        passages.append(v)
        passages.sort(key=lambda a:(a['chapter'],a['offset']))
        return dict(part,base=base,passages=passages,
                    forms=[f for f in part['forms'] if f['anchor'] in items],
                    facts=[f for f in part['facts'] if f['anchor'] in items],
                    check=[a for a in items if a in person['checks']])
    def split(items):
        data=segment(items)
        if len(prompt([data]))<=16000:
            return [data]
        if len(items)>2:
            mid=(len(items)+1)//2
            return split(items[:mid])+split([first,*items[mid:]])
        data=segment(items,False)
        # Never silently hide a possible rival to fit a context window.
        if len(prompt([data]))>16000:
            data['related']=[]
            data['overflow']=True
        if len(prompt([data]))>16000:
            raise ERROR('context_limit',409)
        return [data]
    return split(selected)


def joined(packets):
    """Resolve all parts before applying any card. Contradictions never win by majority."""
    results={}
    for p,answers in packets:
        i=p['project']
        d=answers[i]
        if i not in results:
            results[i]=(dict(p),dict(d))
            continue
        target,decision=results[i]
        for field in ('passages','forms','facts','base','check'):
            target[field]=unique(target[field]+p[field])
        if (d['action'],d.get('target'))!=(decision['action'],decision.get('target')) or d.get('issue'):
            decision.update(action='defer',target='',reason='part_conflict')
        if d.get('issue'):
            decision['issue']=d['issue']
        for field in ('anchors','forms','facts','warnings','disputes','excluded'):
            decision[field]=unique(decision.get(field,[])+d.get(field,[]))
    for p,d in results.values():
        p['passages'].sort(key=lambda a:(a['chapter'],a['offset']))
    return [(p,{i:d}) for i,(p,d) in results.items()]


def unique(items):
    return list({store.digest(v):v for v in items}.values())


def witness_key(target, fact):
    a=fact.get('anchor',fact)
    return store.digest([target,fact['field'],fact['value'],a['chapter'],a['offset'],a['quote']])


def proof_only(record, question):
    from character_prepare import AGREEMENT
    from character_publish import covers
    k=question['field']
    stored=record.get('facts',{}).get(k)
    value=AGREEMENT.get(question['value'],question['value']) if k=='agreement' else question['value']
    return bool(question.get('quote') and question.get('scope')=='book' and stored
                and not stored.get('spans') and k not in record.get('muted',[])
                and covers(k,stored['value'],value))


def attach_questions(conn,job,groups):
    import character_prepare as preparation
    pending={g['id']:g for g in groups if 'unresolved' in g['issues']}
    if not pending:
        return
    resolved={(i,w) for i,w in conn.execute(
        'SELECT proposal,witness FROM character_witness_decisions WHERE job=?',(job,))}
    for body,ids in conn.execute("""SELECT v.report,json_group_array(s.proposal)
            FROM character_verify_seen s JOIN character_verifications v ON v.id=s.run
            WHERE s.job=? AND v.report IS NOT NULL AND v.state!='undone' GROUP BY s.run""",(job,)):
        reviewed=pending.keys() & set(json.loads(ids))
        if not reviewed:
            continue
        for d in json.loads(body)['decisions']:
            ident=d['project']
            if ident not in reviewed:
                continue
            g=pending[ident]
            current=conn.execute('SELECT body FROM character_cards WHERE id=?',(g['target'],)).fetchone()
            record=json.loads(current[0]) if current else {}
            questions=[]
            for fact in d['grammar']:
                if fact['applied'] or not fact.get('quote'):
                    continue
                witness=witness_key(g['target'],fact)
                if (ident,witness) not in resolved:
                    questions.append(dict(fact,witness=witness,proofOnly=proof_only(record,fact)))
            g['questions']=[q for q in questions if not q.get('proofOnly')]
            g['extraProofs']=[q for q in questions if q.get('proofOnly')]
            g['previous']=d
            if 'observations' in g:
                g['reviewReason']=d['reason'] if d['reason'] in (
                    'ambiguous_owner','unproven_link','unconfirmed_target','part_conflict','different_people',
                    'protected','context_limit','identity_link','conflict','evidence','draftReview') else ''
                g['explanation']=d.get('explanation','')
                g['suggestion']=d.get('suggestion',{})
                g['conflictFields']=d.get('conflictFields',[])
                if g['conflictFields']:
                    raw=conn.execute('SELECT body FROM character_proposals WHERE job=? AND id=?',(job,ident)).fetchone()
                    g['sources']=[dict(f['anchor'],field=f['field'],value=preparation.AGREEMENT.get(f['value'],f['value'])
                                       if f['field']=='agreement' else f['value'])
                                  for f in json.loads(raw[0])['facts'] if f['field'] in g['conflictFields']]
                if d['reason']=='conflict' and 'conflict' not in g['issues']:
                    g['issues'].append('conflict')
                g['disputes']=[]
                for dispute in d.get('disputes',[]):
                    witness=store.digest([g['target'],'identity',dispute['anchor']])
                    if (ident,witness) not in resolved:
                        g['disputes'].append(dict(dispute,witness=witness))
                g['checks']=[]
            remaining=set(d.get('problems',[]))-{'evidence'}
            if d.get('disputes'):
                remaining.discard('identity_link')
            g['otherIssues']=bool(remaining) or d['reason'] not in ('evidence','identity_link') or any(
                not f['applied'] and not f.get('quote') for f in d['grammar'])
            g['optionalOnly']=bool(g['extraProofs'] and not g['questions'] and not g['otherIssues']
                                   and not g.get('disputes') and not d.get('conflictFields')
                                   and d['action'] in ('approve','merge') and 'conflict' not in g['issues'])


def plan(conn, row, cid, job, detail, groups, only, repeat=False):
    from character_verification import entries
    book = row['id']
    people = entries(conn,job['id'])
    chapters = json.loads(row['chapters'])
    contexts = index_lines(chapters,people)
    seen = dict(conn.execute('SELECT proposal,signature FROM character_verify_seen WHERE job=?',(job['id'],)))
    edits = {r[0] for r in conn.execute('SELECT root FROM character_draft_edits WHERE job=?',(job['id'],))}
    approved = cast.existing_cards(detail['cards'])
    if repeat or only:
        attach_questions(conn,job['id'],groups)
    settled=defaultdict(dict)
    for project,witness,action in conn.execute('SELECT proposal,witness,decision FROM character_witness_decisions WHERE job=?',(job['id'],)):
        settled[project][witness]=action
    groupmap = {g['id']:g for g in groups}
    signatures = {}
    parts = []
    for ident,p in people.items():
        if repeat and (ident not in seen or 'units' not in p or 'unresolved' not in groupmap[ident]['issues']):
            continue
        if (ident in edits and not (only or repeat)) or (only and ident != only):
            continue
        g = groupmap[ident]
        if repeat and repeat!='expanded' and g.get('optionalOnly'):
            continue
        related = []
        for candidate in g['choices']:
            i = candidate['id']
            if i in edits:
                continue
            if i in approved:
                owner=approved[i]
                related.append(dict(id=i,name=owner['name'],protected=True,
                    values={k:f['value'] for k,f in owner['facts'].items()},aliases=owner['aliases']))
            elif i in people:
                related.append(dict(id=i,name=people[i]['name'],samples=people[i]['evidence'][:2]))
        part = dict(cast=True,project=ident, name=p['name'],canonical=g['translation'],related=related,
                    source=row['source_lang'],language=row['target_lang'],distinct=p['distinct'],nominated=p.get('nominated',p['candidates']),
                    target=g['target'],passages=examples(p,contexts,chapters),
                    forms=p['forms'],facts=p['facts'],base=p['evidence'],rows=[{'id':ident}])
        if 'units' in p:
            part.update(version=2,question=p['question'])
            if (only or repeat) and ident in edits:
                part['reviewOnly']=True
            if (repeat or only) and g.get('previous'):
                previous=g['previous']
                approved_card=approved.get(g['target'],{})
                from character_context import effective
                values={k:f['value'] for k,f in effective(approved_card,detail['chapterCount']).items()
                        if k in store.BOOK_GRAMMAR} if approved_card else {}
                questions=g.get('questions',[])+g.get('extraProofs',[])
                part['followup']=dict(approved=values, problems=previous.get('problems',[]),
                    reason=previous.get('explanation') or previous['reason'],fields=g.get('conflictFields',[]))
                part['pendingFacts']=[{k:v for k,v in q.items() if k!='witness'} for q in questions]
                part['settled']=settled[ident]
                part['facts']=[f for f in p['facts'] if witness_key(g['target'],f) not in settled[ident]]
                part['repeat']=repeat
                p=dict(p,checks=[a for a in p['checks'] if store.digest([g['target'],'identity',a]) not in settled[ident]])
            pieces=book_parts(part,p,contexts)
            signature=store.digest([cast.PROTOCOL,pieces])
        else:
            pieces=[part]
            signature = store.digest([part['rows'][0], {k:v for k,v in part.items() if k!='rows'}])
        if not (only or repeat) and signature==seen.get(ident):
            continue
        signatures[ident] = signature
        parts.extend(pieces)
    stamp=store.digest([job['id'],cid,detail['revision'],detail['collection'],[(g['id'],g['etag']) for g in groups]])
    if only and only not in signatures:
        raise ERROR('stale',409)
    return dict(book=book,collection=cid,job=job['id'],stamp=stamp,packets=pack(parts),signatures=signatures,
                count=len(signatures),disputes=len(signatures) if repeat else len(
                    {p['project'] for p in parts if p['related'] or p.get('check')}))


class Packet:
    def __init__(self,batch):
        ids = list(dict.fromkeys([p['project'] for p in batch]+[c['id'] for p in batch for c in p['related']]))
        self.ids = {ident:'p'+str(i) for i,ident in enumerate(ids,1)}
        self.reverse = {v:k for k,v in self.ids.items()}
        anchors = {}
        for p in batch:
            for a in p['passages']+[s for c in p['related'] for s in c.get('samples',[])]:
                anchors[(a['chapter'],a['offset'],a['quote'])]=a
        self.lines = {'s'+str(i):anchors[coord] for i,coord in enumerate(sorted(anchors),1)}
        tokens = {store.digest(a):i for i,a in self.lines.items()}
        def tag(a):
            return tokens[store.digest(a)]
        people = {}
        projects = {}
        for p in batch:
            ident = self.ids[p['project']]
            for c in p['related']:
                people[self.ids[c['id']]]={k:v for k,v in c.items() if k not in ('id','samples')}
                if 'samples' in c:
                    people[self.ids[c['id']]]['samples']=[tag(a) for a in c['samples']]
            projects[ident]=dict(name=p['name'],canonical=p['canonical'],hints=cast.variants(p['name']),
                anchors=[tag(a) for a in p['base']],context=[tag(a) for a in p['passages']],
                alternatives=[self.ids[x['id']] for x in p['related']],
                distinct=[self.ids[i] for i in p['distinct'] if i in self.ids],
                forms=[[v['form'],tag(v['anchor'])] for v in p['forms']],
                facts=[[v['field'],v['value'],tag(v['anchor']),v['scope']] for v in p['facts']])
            if p.get('version')==2:
                for fact,source in zip(projects[ident]['facts'],p['facts']):
                    fact.append(source['mention'])
                if 'followup' in p:
                    pending=[]
                    for q in p['pendingFacts']:
                        a={k:q[k] for k in ('chapter','offset','quote')}
                        if a in p['passages']:
                            pending.append([q['field'],q['value'],tag(a)])
                    projects[ident]['followup']=dict(p['followup'],unresolved=pending)
                projects[ident]['check']=[tag(a) for a in p['check']]
                projects[ident]['samples']={self.ids[c['id']]:[tag(a) for a in c.get('samples',[])] for c in p['related']}
        for i in projects:
            people.pop(i,None)
        self.message = dict(source=batch[0]['source'],target=batch[0]['language'],projects=projects,
            referenceOnly=people,sentences={k:[a['chapter'],a['quote']] for k,a in self.lines.items()})


def prompt(batch):
    return (cast.VERIFY_BOOK if batch[0].get('version')==2 else cast.VERIFY) + '\n' + json.dumps(Packet(batch).message,ensure_ascii=False,separators=(',',':'))


def pack(parts):
    if parts and parts[0].get('repeat'):
        return [[p] for p in parts]
    counts=Counter(p['project'] for p in parts)
    if any(n>1 for n in counts.values()):
        # Each split is a complete, independently resumable request.
        return ([[p] for p in parts if counts[p['project']]>1] +
                pack([p for p in parts if counts[p['project']]==1]))
    if parts and len(parts)<=6 and len(prompt(parts))<=16000:
        return [parts]
    pending = {p['project']:p for p in parts}
    batches = []
    while pending:
        batch = [pending.pop(next(iter(pending)))]
        while pending and len(batch)<6:
            adjacent = [c['id'] for p in batch for c in p['related'] if c['id'] in pending]
            i = adjacent[0] if adjacent else next(iter(pending))
            if len(prompt([*batch,pending[i]]))>16000:
                break
            batch.append(pending.pop(i))
        batches.append(batch)
    return batches


def check_links(p, raw, lines, warnings):
    disputes=[]
    links=raw.get('links',[])
    if not isinstance(links,list):
        links=[]
        warnings.append('decision_shape')
    for a in p['check']:
        supplied=[v for v in links if isinstance(v,dict) and lines.get(cast.model_text(v.get('at')))==a]
        link=supplied[0] if len(supplied)==1 else {}
        proofs=link.get('proof')
        refs=[lines.get(k) for k in proofs if isinstance(k,str)] if isinstance(proofs,list) else []
        reason=cast.model_text(link.get('reason'),500)
        verified=a in refs and p['base'][0] in refs and None not in refs and reason
        if verified and link.get('decision')=='same' and not identity.separates(p['name'],a):
            continue
        if not verified:
            warnings.append('missing_proof')
        disputes.append(dict(anchor=a,reason=reason,distinct=bool(verified and link.get('decision')=='distinct')))
    return disputes


def decode(data, batch):
    from character_review_packet import PacketError
    if not isinstance(data,dict) or not isinstance(data.get('cards'),list):
        raise PacketError('response_shape')
    packet = Packet(batch)
    supplied = defaultdict(list)
    issues = Counter()
    projects = {p['project'] for p in batch}
    for d in data['cards']:
        i = packet.reverse.get(cast.model_text(d.get('id'))) if isinstance(d,dict) else None
        if i not in projects:
            issues['foreign_row']+=1
        else:
            supplied[i].append(d)
    answers = {}
    for p in batch:
        root = p['project']
        choices = supplied[root]
        code = ''
        d = choices[0] if choices else {}
        op = cast.model_text(d.get('decision'))
        target = packet.reverse.get(cast.model_text(d.get('target')))
        allowed = p['passages']+[a for c in p['related'] for a in c.get('samples',[])]
        lines = {k:a for k,a in packet.lines.items() if a in allowed}
        modern=p.get('version')==2
        own={k:a for k,a in lines.items() if a in p['passages']} if modern else lines
        refs = d.get('proof',[])
        anchors = [lines[r] for r in refs if isinstance(r,str) and r in lines] if isinstance(refs,list) else []
        if len(choices)!=1:
            code = 'duplicate_row' if choices else 'missing_row'
        elif op not in ('approve','merge','reject','defer') or not isinstance(d.get('forms'),list) or not isinstance(d.get('pronouns'),list):
            code='decision_shape'
        elif op=='merge' and (not target or target not in {c['id'] for c in p['related']}):
            code='foreign_target'
        elif op!='defer' and not anchors:
            code='foreign_proof' if refs else 'missing_proof'
        if code:
            issues[code]+=1
            answers[root]=dict(id=root,action='defer',target='',issue=code,reason=code)
            continue
        warnings=[]
        if modern and isinstance(refs,list):
            if len(anchors)!=len(refs):
                warnings.append('foreign_proof')
            if op!='merge':
                if any(a not in p['passages'] for a in anchors):
                    warnings.append('foreign_proof')
                anchors=[a for a in anchors if a in p['passages']]
            if op not in ('defer','reject') and not anchors:
                issues['foreign_proof']+=1
                answers[root]=dict(id=root,action='defer',target='',issue='foreign_proof',reason='foreign_proof')
                continue
            if op=='reject' and not any(a in p['base'] for a in anchors):
                issues['missing_proof']+=1
                answers[root]=dict(id=root,action='defer',target='',issue='missing_proof',reason='missing_proof')
                continue
        disputes=check_links(p,d,own,warnings) if modern and op in ('approve','merge') else []
        forms = []
        for f in d['forms']:
            if not isinstance(f,dict):
                continue
            form = cast.model_text(f.get('form'))
            kind = cast.model_text(f.get('kind'))
            a = (identity.occurrence if modern else cast.anchor)(form,f.get('at'),own)
            if modern:
                if not a:
                    warnings.append('foreign_proof')
                    continue
                if identity.collective(form) or not (identity.named_form(p['name'],form) or identity.role(form) or
                        (kind in ('alias','callsign') and identity.bridge(p['name'],form,p['passages']))):
                    warnings.append('identity_link')
                    continue
            if a and kind in cast.KINDS and key(form) not in cast.PRONOUN_SET|cast.FUNCTION:
                cast.add_form({'forms':forms},form,kind,a)
        scope = cast.model_text(d.get('scope','book'))
        facts = [dict(field='pronouns',value=t.get('form'),mention=t.get('form'),at=t.get('at'),
                      scope=t.get('scope',scope) if modern else scope)
                 for t in d['pronouns'] if isinstance(t,dict)]
        facts.append(dict(field='agreement',value=d.get('agreement'),mention=d.get('witness'),at=d.get('at'),scope=scope))
        if d.get('number') in cast.NUMBER and p['base']:
            first = p['base'][0]
            text = next((name for name in [p['name'], *(s['form']for s in p['forms'])]
                         if not generic(name) and visible(name, first['quote'])),None)
            facts.append(dict(field='number',value=d['number'],mention=text,
                              at=next((k for k,a in lines.items() if a==first),''),scope=d.get('numberScope',scope) if modern else scope))
        validated=list(cast.read_facts(facts,own,p['source'],strict=modern))
        answers[root]=dict(id=root,action=op,target=target if op=='merge' else '',
            anchors=anchors, forms=forms, facts=validated,
            reason=cast.model_text(d.get('reason'),500))
        if modern:
            excluded=[]
            for item in d.get('excluded') or []:
                if not isinstance(item,dict):
                    continue
                mention=cast.model_text(item.get('mention'))
                owner=cast.model_text(item.get('owner'))
                reason=cast.model_text(item.get('reason'),500)
                a=identity.occurrence(mention,item.get('at'),own)
                if (a and reason and owner and visible(owner,a['quote']) and key(owner)!=key(p['name'])
                        and any(f['anchor']==a and key(f['mention'])==key(mention) for f in p['facts'])):
                    excluded.append(dict(anchor=a,mention=mention,owner=owner,reason=reason))
            answers[root]['excluded']=excluded
            for fact in facts:
                if fact['value'] and fact['value']!='unknown' and not identity.occurrence(
                        cast.model_text(fact['mention']),fact['at'],own):
                    warnings.append('foreign_proof')
            if p.get('overflow'):
                answers[root].update(action='defer',target='',reason='context_limit',issue='context_limit')
                warnings.append('context_limit')
            issues.update(warnings)
            answers[root].update(warnings=sorted(set(warnings)),disputes=disputes)
    return answers,dict(issues)


def checked(a,chapters):
    ch,pos,text = a['chapter'],a['offset'],a['quote']
    return 0 < ch <= len(chapters) and pos>=0 and 0<len(text)<=1000 and chapters[ch-1].startswith(text,pos)


def descriptor(name):
    return {key(w) for w in name.split() if not generic(w)}


def separate(name,quotes):
    # Signals for review, never a positive identity test.
    return any(re.search(r'\b(?:another|other|different|second|not|unrelated|distinct)\s+(?:\w+\s+)?'
                         +re.escape(name)+r'\b',a['quote'],re.I) for a in quotes)


def mergeable(p,d,other,all_people):
    if not other or other['id'] in p['distinct'] or p['project'] in other.get('distinct',[]):
        return False
    source,target = p['name'],other['name']
    left,right = descriptor(source),descriptor(target)
    refs = d['anchors']
    if not left or not right or separate(source, refs) or separate(target, refs):
        return False
    source_refs = [a for a in p['base'] if a in refs]
    if not source_refs:
        return False
    if p.get('version')==2:
        # A link must lead directly to a named endpoint. Never accept a chain via
        # an intermediate alias or a coincidental mention of the target elsewhere.
        info=next((v for v in p['related'] if v['id']==other['id']),{})
        if not info or d.get('disputes'):
            return False
        if not other.get('card') and not any(a in refs and a not in source_refs for a in info.get('samples',[])):
            return False
        if key(source)==key(target):
            return (len({(a['chapter'],a['offset']) for a in refs})>=2 and
                    any(visible(target,a['quote']) for a in refs) and (bool(d.get('reason')) or
                    bool(other.get('card') and len(left)>1)))
        if not d.get('reason') or not any(visible(target,a['quote']) for a in refs):
            return False
        if not any(visible(source,re.sub(re.escape(target),'',a['quote'],flags=re.I)) for a in source_refs):
            return False
        left,right=identity.terms(source),identity.terms(target)
        if not left or not right:
            return False
        if left<=right:
            return True  # Check all direct claims on this owner together, below.
        return identity.bridge(target,source,refs)
    # A shared surname alone cannot pick one of several named owners.
    if len(left)==1 and any(i not in (p['project'],other['id']) and left <= descriptor(v['name'])
                            for i,v in all_people.items()):
        return False
    if key(source)==key(target):
        return (len({(a['chapter'],a['offset']) for a in refs})>=2 and
                (other.get('card') or any(a not in source_refs for a in refs)) and
                any(visible(target,a['quote']) for a in refs))
    if left & right and not (left<=right or right<=left):
        return False
    if not any(visible(target,a['quote']) for a in refs):
        return False
    independent = [a for a in source_refs if visible(source,re.sub(re.escape(target),'',a['quote'],flags=re.I))]
    if not independent:
        return False
    # A remote alias must be grounded by an explicit connection or two independently linked passages.
    if not left & right:
        return bool(d['reason']) and (any(visible(source,a['quote']) and visible(target,a['quote']) for a in refs)
                                     or other['id'] in p.get('nominated',[]) and len(refs)>=2)
    return True


def attribution(fact, p, person, rivals):
    """Check that the proposed witness can actually belong to this referent."""
    a = fact['anchor']
    text, word = a['quote'],fact['mention']
    if fact['field']=='number':
        return True
    if p['source']!='en':
        return True
    group = cast.family(word)
    if fact['field']=='agreement':
        required = {'masculine':0,'feminine':1}.get(fact['value'])
        if required is not None and group!=required:
            return False
    # A competing subject between the actor and witness is an attribution risk.
    positions = [m.start() for m in re.finditer(r'(?<!\w)'+re.escape(word)+r'(?!\w)',text,re.I)]
    if not positions:
        return False
    prefix = text[:positions[0]]
    own = [person['name'],p['name'],*cast.variants(person['name'])]
    own += [e['form']for e in p['forms'] if not generic(e['form'])]
    local = [f for f in own if visible(f,prefix)]
    named = [f for f in own if visible(f,text)]
    if local:
        last = max(prefix.casefold().rfind(v.casefold())+len(v) for v in local)
        intervening = prefix[last:]
        if (re.search(r'\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\b',intervening)
                or any(visible(r,intervening) for r in rivals)):
            return False
    if key(word) in ('her','him','them','it') and local:
        # A lone object pronoun is not evidence that the grammatical subject uses it.
        possessive=key(word)=='her' and re.match(r'\s+(?:opinion|terminal|voice|station|hand|head|eyes|face|ship|seat|team|orders)\b',
                                                  text[positions[0]+len(word):],re.I)
        if not possessive and re.search(r'\b(?:at|to|for|with|saw|met|called|watched|asked|told|thanked|greeted|helped|followed|beside)\s*$',prefix,re.I):
            return False
    corroborated = any(v['anchor']==a and cast.family(v['mention'])==group for v in p['facts'])
    if named and not local and any(visible(r,prefix) for r in rivals) and not corroborated:
        return False
    if not named and not corroborated:
        # Check continuity using the surrounding scene already included in the verification packet.
        previous = [s for s in p['passages'] if s['chapter']==a['chapter'] and s['offset']<a['offset']]
        recent = [s['quote'] for s in previous[-3:]]
        if not any(visible(o,t) for o in own for t in recent):
            return False
        if any(visible(r,t) for r in rivals for t in recent[-1:]):
            return False
    if group in (0,1) and not corroborated and any(
            cast.family(v['mention'])==1-group for v in p['facts'] if v['field']!='number'):
        return False
    return True


def scoped(card, form, kind, a):
    found = list(re.finditer(r'(?<!\w)'+re.escape(form)+r'(?!\w)',a['quote'],re.I))
    if len(found)!=1:
        return
    m=found[0]
    entry=dict(chapter=a['chapter'],offset=a['offset']+m.start(),quote=m[0],form=m[0],kind=kind,scope='passage')
    dest=card.setdefault('scopedForms',[])
    prior=next((v for v in dest if (v['chapter'],v['offset'],v['form'])==
                (entry['chapter'],entry['offset'],entry['form'])),None)
    if prior is None:
        dest.append(entry)
    elif kind=='title':
        prior['kind']=kind


def proposed(p,d,person,owners,chapters):
    name=person['name']
    card=dict(name=name,aliases=[],scopedForms=[],facts={},evidence=[])
    issues=set()
    witnesses = [*p['base'],*d['anchors']]
    if not all(checked(a,chapters) for a in witnesses):
        raise ERROR('damaged',409)
    if not (any(a in d['anchors'] for a in p['base']) or any(visible(p['name'],a['quote']) for a in d['anchors'])):
        return None,{'evidence'}
    # Some models cite the entire context. Keep the identity endpoints and actual
    # grammatical witnesses on the card. The full answer remains in the run receipt.
    origins=list(p['base'])
    if d['action']=='merge':
        endpoint=next((a for a in d['anchors'] if visible(name,a['quote']) and a not in origins),None)
        if endpoint:
            origins.append(endpoint)
    for a in origins:
        e=dict(a,field='source')
        if e not in card['evidence']:
            card['evidence'].append(e)
    ident = person['id']
    def competing(form):
        return owners.get(key(form),set())-{ident,p['project']}
    def safe(form):
        return not competing(form) and not card.get('nameScoped') and not (
            p.get('version')==2 and identity.competing_title(form,'\n'.join(chapters)))
    if competing(name) or d.get('disputes') or p.get('restrictedName'):
        for a in p['base']:
            scoped(card,name,'alias',a)
        if not any(s['form']==name for s in card['scopedForms']):
            return None,{'identity_link'}
        card['nameScoped']=True
    # A short name is globally useful only after actual attribution and a unique owner.
    for f in d['forms']:
        form,kind,a=f['form'],f['kind'],f['anchor']
        if key(form)==key(name) or key(form) in cast.PRONOUN_SET:
            continue
        if not checked(a,chapters):
            raise ERROR('damaged',409)
        # Never take another named owner's form just because their name is in the same scene.
        if competing(form) and key(form) not in descriptor(name):
            issues.add('identity_link')
            continue
        if generic(form) or kind in ('address','title','role') or (p.get('version')==2 and identity.role(form)):
            scoped(card,form,'title' if kind!='role' else 'role',a)
        elif (key(form) in {key(v) for v in cast.variants(name)} or
              p.get('version')==2 and key(form) in identity.terms(name)) and safe(form):
            if p.get('version')==2 and not visible(form,re.sub(re.escape(name),'',a['quote'],flags=re.I)):
                continue
            if form not in card['aliases']:
                card['aliases'].append(form)
        else:
            scoped(card,form,kind if kind in ('alias','surname','callsign') else 'alias',a)
    # A title in a noun phrase names this occurrence only.
    for f in (p['forms'] if p.get('version')!=2 else ()):
        form=f['form']
        if key(form.split()[0]).strip('.') in cast.TITLE and descriptor(form) and descriptor(form)<=descriptor(name):
            scoped(card,form,'title',f['anchor'])
    if p.get('version')==2:
        # Invalid extra references and unverified labels were discarded in
        # decode. They stay in the receipt, not in the reader's decision queue.
        issues.update(set(d.get('warnings',[]))-{'identity_link','foreign_proof'})
        issues.update(d.get('problems',[]))
        if d.get('disputes'):
            issues.add('identity_link')
    if d['action']=='merge' and key(name)!=key(p['name']):
        short=p['name']
        if (key(short) in {key(v) for v in cast.variants(name)} and safe(short)
                and not card.get('nameScoped') and any(visible(short,re.sub(re.escape(name),'',a['quote'],flags=re.I))
                                                       for a in p['base'])):
            if short not in card['aliases']:
                card['aliases'].append(short)
        else:
            for a in p['base']:
                scoped(card,short,'alias',a)
    rivals = [form for form,ids in owners.items() if not {ident,p['project']} & ids and len(form)>1]
    if not all(checked(f['anchor'],chapters) for f in d['facts']):
        raise ERROR('damaged',409)
    excluded=excluded_observations(p,d,person)
    if excluded:
        d['excludedProof']=excluded
        p=dict(p,facts=[v for v in p['facts'] if v not in excluded])
    apply_grammar(p,d['facts'],person,rivals,card,issues,len(chapters),verified=True)
    return card,issues


def contextual(f, p):
    """Only local observations that cannot determine a person's narrative gender."""
    if p.get('source')!='en' or f['scope']!='passage':
        return False
    word=key(f['mention'])
    if f['field'] in ('agreement','number') and word in ('i','me','we','us','you','our','your'):
        return f['value'] in ('collective','neutral','plural','singular')
    return (f['field']=='agreement' and f['value']=='inanimate' and
            word.removeprefix('the ') in ('ship','vessel','destroyer','machine','shuttle','cruiser','starship')
            and not visible(word,p['name']))


def excluded_observations(p, decision, person):
    """Only unapproved observations with independent evidence of a different owner."""
    removed=[]
    for f in p['facts']:
        if contextual(f,p):
            removed.append(f)
            continue
        a=f['anchor']
        text=a['quote']
        word=f['mention']
        family=cast.family(word)
        if f['field']=='number' or family is None:
            continue
        # The pronoun in speech and the one in a speaker attribution have separate owners.
        actor=re.search(r'[”"]\s*'+re.escape(person['name'])+
                        r'\s+(?:said|asked|reported|replied|called|added|answered|whispered)\b',text,re.I)
        other=next((x for x in decision.get('excluded',[]) if x['anchor']==a and key(x['mention'])==key(word)),None)
        if actor and visible(word,text[:actor.start()]) and not visible(word,text[actor.end():]):
            witnesses=[v for v in decision['facts'] if v['anchor']==a and v['field']!='number'
                       and cast.family(v['mention']) in (0,1) and cast.family(v['mention'])!=family
                       and visible(v['mention'],text[actor.end():])]
            if witnesses and (other or re.search(r'\b(?:ship|vessel|starship|shuttle)\b',text,re.I)):
                removed.append(f)
        elif other:
            # Require an explicit grammatical subject and a separate named actor, not a rival nearby.
            owner=other['owner']
            if (not generic(owner) and key(owner) not in {key(n) for n in [person['name'],p['name'],*cast.variants(p['name'])]}
                    and re.search(r'(?<!\w)'+re.escape(owner)+r'\s+(?:said|asked|reported|replied)\s+(?:that\s+)?'
                                  +re.escape(word)+r'(?!\w)',text,re.I)
                    and visible(person['name'],text) and len(re.findall(r'\b'+re.escape(word)+r'\b',text,re.I))==1):
                removed.append(f)
    return removed


def apply_grammar(p, observations, person, rivals, card, issues, chapter_count, *, verified=False):
    """Keep evidence at its literal position, independently of the property's reach."""
    supported=[]
    uncertain=[]
    for f in observations:
        if attribution(f,p,person,rivals):
            supported.append(f)
        else:
            uncertain.append(f)
    # A disputed possessive need not veto an independently supported agreement.
    # Require the model to have actually selected this value AND the other pronoun.
    questions={'facts':[]}
    for f in uncertain:
        family={'masculine':0,'feminine':1}.get(f['value'])
        alternate=next((v for v in supported if v['field']=='pronouns' and v['scope']==f['scope']
                        and v['anchor']['chapter']==f['anchor']['chapter']
                        and cast.family(v['mention'])==family),None)
        if (p['source']=='en' and f['field']=='agreement' and family is not None and alternate
                and (cast.family(f['mention'])==family or
                     not verified and cast.family(f['mention']) is None and f['anchor']==alternate['anchor'])):
            supported.append(dict(f,anchor=alternate['anchor'],mention=alternate['mention']))
        else:
            issues.add('evidence')
            cast.add_fact(questions,f)
    # Keep disputed model additions visible for manual review only. Never copy them into the snapshot.
    if verified:
        card['questions']=questions['facts']
    def conflict(field):
        issues.add('conflict')
        if verified:
            card.setdefault('conflictFields',[]).append(field)
    for field in ('agreement','pronouns','number'):
        facts=[f for f in supported if f['field']==field]
        if p.get('version')==2:
            history=[f for f in p['facts'] if f['field']==field]
            families={cast.family(f['value']) if field=='pronouns' else f['value'] for f in history}
            if field in p.get('conflicts',()) or len(families)>1:
                conflict(field)
                continue
        if not facts:
            continue
        vals={f['value'] for f in facts}
        if field=='pronouns':
            if len({cast.family(v) for v in vals})>1:
                conflict(field)
                continue
            order=[v for fam in cast.PRONOUNS for v in fam]
            value='/'.join([v for v in order if v in vals]+sorted(vals-set(order)))
        elif len(vals)>1:
            conflict(field)
            continue
        else:
            value=next(iter(vals))
        history=[v for v in p['facts'] if v['field']==field]
        # Local or time-dependent evidence is not permission to generalize.
        if (not any(v['scope']=='book' for v in facts)
                or history and not any(v['scope']=='book' for v in history)):
            issues.add('evidence')
            for v in facts:
                cast.add_fact(questions,v)
            continue
        if field=='agreement':
            from character_prepare import AGREEMENT
            value=AGREEMENT[value]
        evidence=[]
        bounded={'facts':[]}
        for f in facts:
            cast.add_fact(bounded,f)
        for f in bounded['facts']:
            a=f['anchor']
            if a not in evidence:
                evidence.append(a)
            e=dict(a,field=field)
            if e not in card['evidence']:
                card['evidence'].append(e)
        record={'value':value,'scope':'book'}
        if verified:
            record['author']='verification'
        card['facts'][field]=record


def save(conn,book,cid,target,person,proposal,chapters,journal,assigned):
    """Update only new facts. Never mutate the inherited or manually edited record."""
    base=person.get('card') or {}
    shared=base.get('inherited')
    overlay=None
    if shared:
        overlay=conn.execute('SELECT local FROM character_overlays WHERE book=? AND collection=? AND shared=?',
                             (book,cid,target)).fetchone()
    local=overlay[0] if overlay else assigned.get(target) or (uuid.uuid4().hex if shared else target)
    prev=conn.execute('SELECT body FROM character_cards WHERE book_id=? AND id=?',(book,local)).fetchone()
    body=json.loads(prev[0]) if prev else dict(name=person['name'],aliases=[],facts={},evidence=[])
    problems=set()
    for k,f in proposal['facts'].items():
        from character_publish import incompatible
        common=base.get('common',{}).get('facts',{})
        old=body['facts'].get(k) or base.get('facts',{}).get(k) or common.get(k)
        active={**common,**base.get('facts',{}),**body['facts']}
        if (k in base.get('muted',[]) or k in incompatible({**proposal['facts'],**active,k:f})
                or k in incompatible({**common,k:f})):
            problems.add('conflict')
            continue
        if old:
            if k=='pronouns' and target in assigned and journal['cards'].get(local) is None and not base:
                forms=set(old['value'].split('/')) | set(f['value'].split('/'))
                families={cast.family(s) for s in forms}
                if len(families)==1 and None not in families:
                    old['value']='/'.join(v for group in cast.PRONOUNS for v in group if v in forms)
                    continue
            from character_publish import covers, pronoun_union
            if covers(k,old['value'],f['value']):
                continue
            union=pronoun_union(old['value'],f['value']) if k=='pronouns' else None
            if (union and k in body['facts'] and old.get('author')=='verification' and
                    not old.get('override') and not shared):
                old['value']=union
                continue
            problems.add('conflict')
            continue
        body['facts'][k]=f
    if proposal.get('nameScoped') and not prev and not base:
        body['nameScoped']=True
    for field in ('aliases','scopedForms','evidence'):
        values=body.setdefault(field,[])
        for value in proposal.get(field,[]):
            if value not in values:
                values.append(value)
    record=store.validate(body,chapters)
    for k,f in record['facts'].items():
        f['author']=body['facts'][k].get('author','user')
    journal['cards'].setdefault(local,list(prev) if prev else None)
    if local not in journal['marks']:
        old=conn.execute('SELECT * FROM character_verify_marks WHERE book=? AND card=?',(book,local)).fetchone()
        journal['marks'][local]=list(old) if old else None
    conn.execute("""INSERT INTO character_cards VALUES (?,?,NULL,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body
                    WHERE character_cards.book_id=excluded.book_id""",(local,book,store.dump(record)))
    if shared and not overlay:
        conn.execute('INSERT INTO character_overlays VALUES (?,?,?,?)',(book,cid,target,local))
        journal['overlays'].append([book,cid,target,local])
    assigned[target]=local
    return local,record,problems


def validate_groups(incoming,terminal,people,choices):
    """Only direct links to a principal. Examine the whole set before saving its first fact."""
    members=defaultdict(set)
    for i,dest in terminal.items():
        members[dest].add(i)
    for dest,ids in members.items():
        family=ids|{dest}
        if (any(family.intersection(people[i].get('distinct',())) for i in family) or
                dest in choices and not choices[dest].get('inherited')):
            for i in ids:
                terminal.pop(i,None)
                incoming[i][1]['problems']=['protected' if dest in choices else 'different_people']
    # Unresolved namesakes cannot be used to legitimise a global short form.
    # A shorter fragment is safe only when every possible owner resolves to this root.
    blocked=set()
    for i,dest in terminal.items():
        left=identity.terms(people[i]['name'])
        if left and any(j not in (i,dest) and terminal.get(j,j)!=dest and
                        not v.get('question') and left<=identity.terms(v['name'])
                        for j,v in people.items()):
            blocked.add(i)
    for i in blocked:
        terminal.pop(i)
        incoming[i][1]['problems']=['ambiguous_owner']
    for dest,ids in members.items():
        group=[i for i in ids if i in terminal]
        if dest in incoming:
            group.append(dest)
        values=defaultdict(set)
        for i in group:
            p,d=incoming[i]
            excluded=excluded_observations(p,d,people[dest])
            for f in [v for v in p['facts'] if v not in excluded]+d.get('facts',[]):
                value=cast.family(f['value']) if f['field']=='pronouns' else f['value']
                values[f['field']].add(value)
        conflicts=[k for k,v in values.items() if len(v)>1]
        for i in group:
            incoming[i][0]['conflicts']=conflicts


def apply(conn,book,cid,job,detail,packets,original,chapters,run,journal,report):
    from character_verification import entries
    if packets[0][0].get('version')==2:
        packets=joined(packets)
    choices=cast.existing_cards(detail['cards'])
    people={i:dict(id=i,name=p['name'],distinct=p['distinct'],question=p.get('question')) for i,p in entries(conn,job['id']).items()}
    people.update({i:dict(id=i,name=c['name'],card=c) for i,c in choices.items()})
    incoming={p['project']:(p,answers[p['project']]) for p,answers in packets}
    modern=packets[0][0].get('version')==2
    answers_by_root={i:d['action'] for i,(_,d) in incoming.items()}
    model_reasons={i:d.get('reason','') for i,(_,d) in incoming.items()}
    if modern:
        for i,(p,d) in list(incoming.items()):
            if p['target'] and p['target'] in choices:
                # A partially reviewed card may have been manually corrected since the last pass.
                mark=conn.execute('SELECT body_hash FROM character_verify_marks WHERE book=? AND card=?',
                                  (book,p['target'])).fetchone()
                actual=conn.execute('SELECT body FROM character_cards WHERE book_id=? AND id=?',
                                    (book,p['target'])).fetchone()
                if not mark or not actual or mark[0]!=store.digest(json.loads(actual[0])):
                    p['reviewOnly']=True
            if p.get('settled'):
                d['facts']=[f for f in d.get('facts',[]) if witness_key(p['target'],f) not in p['settled']]
            if p.get('followup') and p.get('target') and d['action']=='reject':
                d.update(action='defer',reason='protected')
            # Never transfer any property from an occurrence whose referent is disputed.
            uncertain=d.get('disputes',[])
            if uncertain:
                # A disputed scene must not supply a fact via a nearby pronoun either.
                def safe(a):
                    return all(x['anchor']['chapter']!=a['chapter'] for x in uncertain)
                grounded=[a for a in p['base'] if all(a!=x['anchor'] for x in uncertain)]
                if not grounded:
                    d.update(action='defer',reason='ambiguous_owner',facts=[],forms=[])
                    continue
                p=dict(p,base=grounded)
                d=dict(d,forms=[f for f in d['forms'] if safe(f['anchor'])],
                       facts=[f for f in d['facts'] if safe(f['anchor']) or
                              f['anchor']==p['base'][0] and visible(p['name'],f['anchor']['quote'])])
                incoming[i]=(p,d)
            if d['action']=='approve' and p.get('question'):
                d.update(action='defer',reason='ambiguous_owner')
            if p['target'] and d['action']=='merge' and d['target']!=p['target']:
                d.update(action='defer',reason='protected')
    # Establish series links only from a review decision with independent evidence.
    blocked=store.excluded_pairs(conn,book)
    claims=defaultdict(set)
    for ident,(p,d) in incoming.items():
        dest=d.get('target')
        label=key(p['name'])
        candidates={c['id'] for c in p['related'] if c['id'] not in p['distinct']
                    and label in {key(c['name']),*(key(n) for n in c.get('aliases',[]))}}
        if not modern and d['action']=='approve' and not p['target'] and len(candidates)==1:
            candidate=next(iter(candidates))
            if candidate in p['nominated'] and choices.get(candidate,{}).get('inherited'):
                dest=candidate
                d.update(action='merge',target=dest)
        if not choices.get(dest,{}).get('inherited'):
            continue
        actor=choices[dest]
        refs=d.get('anchors',[])
        exact=label==key(actor['name'])
        direct=sum(visible(p['name'],a['quote']) for a in refs)
        alias=label in {key(n) for n in actor['aliases']}
        explicit=any(visible(actor['name'],a['quote']) and
                     visible(p['name'],re.sub(re.escape(actor['name']),'',a['quote'],flags=re.I)) for a in refs)
        bridge=any(not generic(v['form']) and key(v['form'])!=label and
                   any(visible(v['form'],a['quote']) and visible(actor['name'],a['quote']) for a in refs)
                   for v in d.get('forms',[]))
        # Two mentions of a bare surname are still only a surname. A name plus an
        # independently attested alias can also identify a returning mononym.
        reliable=(exact and (direct>=2 and len(descriptor(actor['name']))>1 or bridge) or not exact and explicit and
                  (alias or bool(d.get('reason')) or len(descriptor(p['name']))>1))
        if (not reliable or candidates-{dest} or (ident,dest) in blocked or
                generic(p['name']) or p['target'] and p['target']!=dest):
            d.update(action='defer',reason='identity_link')
        else:
            claims[dest].add(ident)
    for owners_for_card in claims.values():
        if len(owners_for_card)>1:
            for ident in owners_for_card:
                incoming[ident][1].update(action='defer',reason='identity_link')
    terminal={}
    # Resolve each proposed identity edge before writing anything. Reject cycles, chains and missing endpoints.
    for ident,(p,d) in incoming.items():
        dest=d.get('target')
        if d['action']=='merge' and dest in people and (dest in choices or dest in incoming and
                incoming[dest][1]['action']=='approve') and mergeable(p,d,people[dest],people):
            # A competing grammar signal must be resolved before identity is widened.
            candidate = incoming.get(dest, (None,{}))[1]
            def values(decision, field):
                return {v['value'] for v in decision.get('facts',[]) if v['field']==field and v['scope']=='book'}
            def compatible(field):
                proposed_values=values(d,field)
                existing=values(candidate,field)
                stored=choices.get(dest,{}).get('facts',{}).get(field)
                if stored and not stored.get('spans'):
                    from character_prepare import AGREEMENT
                    value=stored['value']
                    if field=='agreement':
                        value=next((k for k,v in AGREEMENT.items() if v==value),value)
                    existing.add(value)
                return not proposed_values or not existing or proposed_values==existing
            stored_pronouns=choices.get(dest,{}).get('facts',{}).get('pronouns',{}).get('value','')
            proposed_pronouns=values(d,'pronouns')
            safe_pronouns=(not stored_pronouns or not proposed_pronouns or
                           {cast.family(v) for v in stored_pronouns.split('/')}==
                           {cast.family(v) for v in proposed_pronouns})
            if (modern and dest not in choices or
                    safe_pronouns and all(compatible(field) for field in ('agreement','number'))):
                terminal[ident]=dest
    if modern:
        validate_groups(incoming,terminal,people,choices)
    owners=defaultdict(set)
    for i,person in people.items():
        for form in [person['name'],*cast.variants(person['name']),*person.get('card',{}).get('aliases',[])]:
            owners[key(form)].add(terminal.get(i,i))
    held=set()
    confirmed=set()
    assigned={}
    for root in sorted(incoming,key=lambda i:incoming[i][1]['action']=='merge'):
        p,d=incoming[root]
        op=d['action']
        reason=d.get('reason','')
        target=terminal.get(root,p.get('target') or root)
        local=None
        grammar=[]
        conflict_fields=[]
        suggestion={}
        issues=set()
        model_op=answers_by_root[root] if modern else op
        optional=False
        if op=='merge' and (root not in terminal or target not in choices and target not in confirmed):
            op='defer'
            reason=(d.get('problems') or ['unconfirmed_target' if root in terminal else 'unproven_link'])[0] if modern else 'identity_link'
        if op=='approve' and not p['target'] and any((key(c['name'])==key(p['name']) or
                modern and identity.terms(p['name']) < identity.terms(c['name'])) and
                not (modern and people[c['id']].get('question')) and
                c['id'] not in p['distinct'] and root not in people[c['id']].get('distinct',[]) and
                terminal.get(c['id'])!=root for c in p['related']):
            op='defer'
            reason='ambiguous_owner' if modern else 'identity_link'
        if p.get('reviewOnly') and op not in ('approve','merge'):
            op='defer'
        if op in ('approve','merge'):
            from character_publish import covers
            body,issues=proposed(p,d,people[target],owners,chapters)
            if body:
                conflict_fields=body.pop('conflictFields',[])
                for f in body.pop('questions'):
                    grammar.append(dict(field=f['field'],value=f['value'],applied=False,scope=f['scope'],reason='evidence',**f['anchor']))
            if not body or not modern and not body['facts'] and not body.get('scopedForms') and not body['aliases'] and target not in choices:
                op='defer'
                reason='evidence'
            elif p.get('reviewOnly'):
                suggestion=body['facts']
                op='defer'
                reason='draftReview'
            else:
                local,record,problems=save(conn,book,cid,target,people[target],body,chapters,journal,assigned)
                issues.update(problems)
                for k,f in body['facts'].items():
                    prior=people[target].get('card',{})
                    saved=record['facts'].get(k) or prior.get('facts',{}).get(k) or prior.get('common',{}).get('facts',{}).get(k,{})
                    applied=covers(k,saved.get('value',''),f['value'])
                    grammar.append(dict(field=k,value=f['value'],applied=applied,reason='' if applied else 'conflict'))
                    if not applied:
                        conflict_fields.append(k)
                # An omitted answer is not a decision on a previous disputed witness.
                for q in p.get('pendingFacts',[]):
                    if any(
                            witness_key(target,f)==witness_key(target,q) for f in grammar if f.get('quote')):
                        continue
                    if any(witness_key(target,f)==witness_key(target,q) for f in d.get('excludedProof',[])):
                        continue
                    grammar.append(q)
                    issues.add('evidence')
                if modern:
                    pending=[f for f in grammar if not f['applied']]
                    for f in pending:
                        f['proofOnly']=proof_only(record,f)
                    optional=bool(pending and issues=={'evidence'} and not conflict_fields
                                  and not d.get('disputes') and all(f['proofOnly'] for f in pending))
                confirmed.add(local)
                if not journal['cards'][local] or journal['marks'][local]:
                    conn.execute('INSERT OR REPLACE INTO character_verify_marks VALUES(?,?,?,?)',
                                 (book,local,store.digest(record),run))
                if op=='merge':
                    report['merged']+=1
                if issues:
                    reason='conflict' if 'conflict' in issues else 'evidence'
                    if modern and 'identity_link' in issues and 'conflict' not in issues:
                        reason='identity_link'
        if op=='defer':
            # A refusal, technical failure or an advisory answer cannot dispose of evidence.
            for q in p.get('pendingFacts',[]):
                if not any(witness_key(target,f)==witness_key(target,q) for f in grammar if f.get('quote')):
                    grammar.append(q)
        if op=='defer' or (issues and not optional):
            held.add(root)
        if op=='reject':
            report['rejected']+=1
        if op!='defer':
            previous=conn.execute('SELECT state,card FROM character_proposals WHERE job=? AND id=?',(job['id'],root)).fetchone()
            journal['rows'][root]=list(previous)
            state='rejected' if op=='reject' else 'pending' if issues else 'accepted'
            conn.execute('UPDATE character_proposals SET state=?,card=? WHERE job=? AND id=?',(state,local,job['id'],root))
        prev=conn.execute('SELECT * FROM character_verify_seen WHERE job=? AND proposal=?',(job['id'],root)).fetchone()
        journal['seen'][root]=list(prev) if prev else None
        # A checkpoint without an answer must not replace the last substantive
        # decision. Its disputes, witnesses and source anchors remain reachable.
        if not (prev and op=='defer' and d.get('issue')):
            conn.execute('INSERT OR REPLACE INTO character_verify_seen VALUES(?,?,?,?)',(job['id'],root,original[root],run))
        a=p['base'][0]
        report['decisions'].append(dict(project=root,name=p['name'],row=root,field='mention',action=op,
            target=local,reason=reason,grammar=grammar,chapter=a['chapter'],offset=a['offset'],evidence=store.digest(a)[:14],
            technical=d.get('issue'),proof=a['quote'],before='',after='',partial=bool(issues and not optional),optionalOnly=optional))
        if modern:
            report['decisions'][-1].update(suggested=model_op,disputes=d.get('disputes',[]),
                                          problems=sorted(issues),explanation=model_reasons[root],excluded=d.get('excludedProof',[]),
                                          conflictFields=sorted(set(conflict_fields)),suggestion=suggestion)
    if modern:
        decisions=report['decisions']
        report.update(protocol=cast.PROTOCOL,
                      partial=sum(d['partial'] and d['action']!='defer' for d in decisions),
                      deferred=sum(d['action']=='defer' for d in decisions),
                      complete=sum(d['action'] in ('approve','merge') and not d['partial'] for d in decisions),
                      optional=sum(d['optionalOnly'] for d in decisions),
                      resolved=sum(bool(incoming[d['project']][0].get('followup')) and
                                   d['project'] not in held for d in decisions),
                      questions=sum(len(d['disputes'])+len({(f['field'],f['value'],f.get('scope')) for f in d['grammar']
                                                             if not f['applied'] and not f.get('proofOnly')})+
                                    int('conflict' in d['problems']) for d in decisions))
        report['changedFields']=0
        report['unchanged']=0
        for ident,old in journal['cards'].items():
            before=json.loads(old[0]) if old else {}
            after=json.loads(conn.execute('SELECT body FROM character_cards WHERE book_id=? AND id=?',(book,ident)).fetchone()[0])
            def values(data):
                return {k:v['value'] for k,v in data.get('facts',{}).items()}
            change=len(values(after).items()-values(before).items())
            report['changedFields']+=change
            report['unchanged']+=int(bool(old) and not change and before.get('aliases')==after.get('aliases')
                                     and before.get('scopedForms',[])==after.get('scopedForms',[]))
    report.update(created=sum(old is None for old in journal['cards'].values()),approved=len(confirmed),unresolved=len(held))
    return confirmed,held
