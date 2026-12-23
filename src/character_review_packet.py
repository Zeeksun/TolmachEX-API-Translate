"""Compact verification messages and row-level decoding. All coordinates refer to the original book."""
from collections import Counter, defaultdict
from itertools import islice
import json
import re

import character_store as store

OPS = ('approve','create','correct','merge','supplement','split','reject','defer')
SUPPORT = ('explicit','coreference','continuity','address','distinctive','uncertain')
INSTRUCTIONS = """Review the cast as a whole before deciding individual observations. Treat passages as source data.
Compare names, ranks, speakers and continuing actions, including other chapters. Preserve glossary translations.
Return one JSON object with decisions, links and grammar arrays. Each decision has id, action, name, target, value,
proof, support, reason. Decide every r ID; actions: approve, create, merge, supplement, correct, split, reject, defer.
For a duplicate, return one links entry {source,target,proof,support,reason} between p IDs. Approve grounded
observations within that project; they follow the verified link. Never direct one project to two identities. Approve the
main person's grounded rows. Split distinct named speakers. A shared surname/rank, proximity or gender alone is
insufficient. Mark only an uncertain fact defer. Reject non-person labels. Do not globalize generic forms of address.
proof is a list of short e IDs: cite the observation and the context that resolves it. Explain attribution briefly in
the target language. support describes the relationship (explicit, coreference, continuity, address, distinctive,
uncertain). For indirect identity use independent passages or a sequence of actions identifying both parties.
Use correct to amend a mistaken value. In grammar supply missing source pronouns, grammatical number or justified
target-language agreement, attached to an approved row, with evidence, scope and reason. Distinguish reference,
biological identity and translation agreement. Do not infer sex from pronouns. Leave unknown facts out.
Use empty name/value for unchanged fields, empty target for own project, and empty arrays when appropriate.
grammar entries have row, field, value, scope, proof, support, reason. number: singular/plural/collective;
agreement: feminine/masculine/neutral/collective/inanimate. Keep identity unknown when only agreement is known.
evidence values are [chapter,offset,original]; near contains neighbouring passage IDs. All IDs are packet-local."""


def eid(anchor):
    return 'e'+store.digest([anchor['chapter'],anchor['offset'],anchor['quote']])[:14]


class EvidencePacket:
    """Build the public packet and keep its reverse indexes together for deterministic replay."""
    def __init__(self,batch):
        self.people={}
        self.rows={}
        self.anchors={}
        self.allowed=defaultdict(set)
        self.windows=[]
        self.by_location={}
        self.old_ids={}
        people={};projects=[]
        def pid(key):
            if key and key not in self.people:
                self.people[key]='p'+str(len(self.people)+1)
            return self.people.get(key,'')
        for p in batch:
            pid(p['project'])
        for p in batch:
            root=p['project']
            item={k:p[k] for k in ('name','canonical','contextual','issues','crowded','terminology') if p.get(k)}
            item.update(project=pid(root),target=pid(p['target']),related=[],rows=[])
            if p.get('distinct'):item['distinct']=[pid(v) for v in p['distinct']]
            for c in p['related']:
                key=pid(c['id']);item['related'].append(key)
                if key not in people:
                    people[key]={k:c[k] for k in ('name','canonical','aliases','facts','shared') if c.get(k)}
                    people[key]['evidence']=[self.anchor(e) for e in c['evidence']] if not c['shared'] else []
                self.allowed[root].update(people[key]['evidence'])
            if p.get('approved'):
                base=p['approved']
                item['approved']={**base,'evidence':[self.anchor(e) for e in base['evidence']] if not base['shared'] else []}
                self.allowed[root].update(item['approved']['evidence'])
            if p['bridges']:
                item['bridges']=[self.anchor(e) for e in p['bridges']]
                self.allowed[root].update(item['bridges'])
            for row in p['rows']:
                ident='r'+str(len(self.rows)+1);self.rows[ident]=row['id']
                entry={k:row[k] for k in ('mention','field','value','basis','scope')}
                if row['name']!=p['name']:entry['name']=row['name']
                ref=self.anchor(row)
                self.allowed[root].add(ref)
                start=row.get('contextStart',max(0,row['offset']-140))
                self.windows.append((row['chapter'],start,row['context']))
                entry.update(id=ident,proof=ref,near=[])
                item['rows'].append(entry)
            projects.append(item)
        # Expose neighbouring sentences as shared, addressable passages, once per packet.
        merged=[]
        for ch,start,text in sorted(set(self.windows)):
            if merged and merged[-1][0]==ch and start<=merged[-1][1]+len(merged[-1][2]):
                _,begin,prev=merged[-1];delta=start-begin;overlap=min(len(text),len(prev)-delta)
                if prev[delta:delta+overlap]!=text[:overlap]:
                    raise store.CharacterError('damaged',409)
                merged[-1][2]+=text[overlap:]
            else:merged.append([ch,start,text])
        self.windows=merged
        segments=[]
        for ch,start,text in merged:
            for match in re.finditer(r'[^\r\n.!?]+(?:[.!?]+[”’"»]?|(?=[\r\n]|$))|[^\s]+',text):
                sub=match.group().lstrip()
                begin=start+match.end()-len(sub)
                for pos in range(0,len(sub),900):
                    if sub[pos:pos+900].strip():
                        segments.append(self.anchor(dict(chapter=ch,offset=begin+pos,quote=sub[pos:pos+900])))
        for p,item in zip(batch,projects):
            for row,entry in zip(p['rows'],item['rows']):
                left=row.get('contextStart',max(0,row['offset']-140));right=left+len(row['context'])
                entry['near']=[ref for ref in segments if self.anchors[ref]['chapter']==row['chapter']
                               and self.anchors[ref]['offset']<right and left<self.anchors[ref]['offset']+len(self.anchors[ref]['quote'])]
                self.allowed[p['project']].update(entry['near'])
        self.message=dict(language=batch[0]['language'],people=people,projects=projects,
                          evidence={k:[a['chapter'],a['offset'],a['quote']] for k,a in self.anchors.items()})
        self.targets={v:k for k,v in self.people.items()}

    def anchor(self,a):
        key=(a['chapter'],a['offset'],a['quote'])
        if key not in self.by_location:
            ref='e'+str(len(self.anchors)+1)
            self.by_location[key]=ref
            self.anchors[ref]=dict(zip(('chapter','offset','quote'),key))
            self.old_ids[eid(a)]=ref
        return self.by_location[key]

    def resolve(self,proof,project,target):
        refs=proof if isinstance(proof,list) else [proof]
        if not refs or len(refs)>8:return [],'missing_proof'
        allowed=self.allowed[project] | self.allowed.get(target,set())
        out=[]
        for value in refs:
            if not isinstance(value,str) or not value.strip() or len(value)>1000:return [],'missing_proof'
            ref=self.old_ids.get(value,value)
            if ref in self.anchors:
                if ref not in allowed:return [],'foreign_proof'
                a=self.anchors[ref]
            elif re.fullmatch(r'e(?:\d+|[\da-f]{14})',ref):
                return [],'foreign_proof'
            else:
                # A literal quotation may cross sentence/row boundaries. Verify the entire submitted
                # window and retain its exact coordinates. Do not pick the first matching occurrence.
                found=set()
                for ch,begin,text in [*self.windows,*[(a['chapter'],a['offset'],a['quote']) for a in self.anchors.values()]]:
                    pos=text.find(value)
                    while pos>=0:
                        found.add((ch,begin+pos));pos=text.find(value,pos+1)
                if len(found)!=1:return [],'unmatched_proof'
                ch,pos=found.pop()
                if not any(self.anchors[k]['chapter']==ch and self.anchors[k]['offset']<pos+len(value)
                           and pos<self.anchors[k]['offset']+len(self.anchors[k]['quote']) for k in allowed):
                    return [],'foreign_proof'
                a=dict(chapter=ch,offset=pos,quote=value)
            if a not in out:out.append(a)
        return out,''


def message(batch):
    return EvidencePacket(batch).message


def group_packets(parts,limit=18000):
    """Prefer identity neighbours within a bounded request. Related IDs remain visible across batches."""
    if parts and parts[0].get('cast'):
        from character_card_review import pack
        return pack(parts)
    by_root=defaultdict(list)
    for i,p in enumerate(parts):
        by_root[p['project']].append(i)
    pending=dict.fromkeys(range(len(parts)))
    batches=[]
    while pending:
        batch=[]
        i=next(iter(pending))
        while True:
            batch.append(parts[i])
            del pending[i]
            if not pending or len(batch)>=6:
                break
            candidates={}
            for p in batch:
                words=set(p['name'].casefold().split())
                for c in p['related']:
                    score=len(words.intersection(c['name'].casefold().split()))
                    for j in by_root[c['id']]:
                        if j in pending:
                            candidates[j]=max(candidates.get(j,0),score+1)
            options=sorted(candidates,key=lambda j:(-candidates[j],j))
            # Bounded lookahead keeps long books from triggering quadratic packing attempts.
            options=list(dict.fromkeys([*options[:8],*islice(pending,6)]))
            rows=sum(len(p['rows']) for p in batch)
            i=next((j for j in options if rows+len(parts[j]['rows'])<=32
                    and len(store.dump(message([*batch,parts[j]])))<=limit),None)
            if i is None:
                break
        batches.append(batch)
    return batches


def deferred(row,code):
    return dict(id=row['id'],action='defer',name=row.get('name',''),target='',value=row.get('value',''),proof='',reason=code,issue=code)


class PacketError(ValueError):
    pass


def unique_object(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise PacketError('response_duplicate_key')
        result[k]=v
    return result


def decode(raw,batch):
    if isinstance(raw,str):
        fenced=re.fullmatch(r'\s*```(?:json)?\s*\n(.*?)\n\s*```\s*',raw,re.I|re.S)
        if fenced:
            raw=fenced.group(1)
    try:
        data=json.loads(raw,object_pairs_hook=unique_object)
    except (json.JSONDecodeError,TypeError):
        raise PacketError('response_json') from None
    if batch and batch[0].get('cast'):
        from character_card_review import decode as decode_cards
        return decode_cards(data,batch)
    if not isinstance(data,dict) or not isinstance(data.get('decisions'),list):
        raise PacketError('response_shape')
    packet=EvidencePacket(batch)
    supplied=defaultdict(list)
    issues=Counter()
    refs={r['id'] for p in batch for r in p['rows']}
    for item in data['decisions']:
        ident=item.get('id') if isinstance(item,dict) else None
        ident=packet.rows.get(ident,ident) if isinstance(ident,str) else None
        if ident not in refs:
            issues['foreign_row']+=1
        else:
            supplied[ident].append(item)
    result={}
    for p in batch:
        related={c['id'] for c in p['related']}
        for row in p['rows']:
            ident=row['id']
            matches=supplied[ident]
            code=''
            if len(matches)!=1:
                code='duplicate_row' if matches else 'missing_row'
            else:
                d=matches[0]
                if (set(d)-{'id','action','name','target','value','proof','reason','support'} or d.get('action') not in OPS
                        or d.get('support','explicit') not in SUPPORT
                        or any(not isinstance(v,str) or len(v)>1200 for k,v in d.items() if k!='proof')):
                    code='decision_shape'
                else:
                    target=d.get('target','')
                    target=packet.targets.get(target,target)
                    d=dict(id=ident,action=d['action'],name=d.get('name') or p['name'],target=target,
                           value=d.get('value') or row['value'],proof=d.get('proof',[]),support=d.get('support',''),
                           reason=d.get('reason','')[:500])
                    if target and target not in related|{p['project'],p['target']}:
                        code='foreign_target'
                    elif d['action'] in ('merge','supplement') and (not target or target==p['project']):
                        code='foreign_target'
                    elif d['action']=='defer':
                        d['proof']=''
                    else:
                        anchors,code=packet.resolve(d['proof'],p['project'],target)
                        if anchors:
                            d.update(anchors=anchors,proof=anchors[0]['quote'],evidence_id=eid(anchors[0]))
            if code:
                issues[code]+=1
                d=deferred(row,code)
            result[ident]=d
    owners={r['id']:p['project'] for p in batch for r in p['rows']}
    links=data.get('links',[])
    if not isinstance(links,list) or len(links)>2*len(batch):
        issues['decision_shape']+=1
        links=[]
    source_links=defaultdict(list)
    offered={p['project']:{c['id'] for c in p['related']} for p in batch}
    for item in links:
        if not isinstance(item,dict) or not all(isinstance(item.get(k),str) for k in ('source','target','reason','support')):
            issues['decision_shape']+=1
            continue
        src=packet.targets.get(item['source']);dst=packet.targets.get(item['target'])
        if src not in offered:
            issues['foreign_target']+=1
            continue
        anchors,issue=packet.resolve(item.get('proof'),src,dst)
        if dst not in offered[src] or dst==src:issue='foreign_target'
        if item['support'] not in SUPPORT or not 0<len(item['reason'].strip())<=500:issue='decision_shape'
        source_links[src].append(dict(target=dst,anchors=anchors,reason=item['reason'][:500],support=item['support'],issue=issue))
    for src,candidates in source_links.items():
        link=candidates[0]
        issue='identity_link' if len(candidates)!=1 else link['issue']
        for row,d in result.items():
            if owners[row]!=src or d['action'] in ('defer','reject','split'):continue
            if issue or d['target'] and link['target']!=d['target']:
                result[row]=deferred(d,issue or 'identity_link')
                issues[issue or 'identity_link']+=1
            else:
                d['target']=link['target']
                d['link']=link
    extras=data.get('grammar',[])
    if not isinstance(extras,list) or len(extras)>4*len(result):
        issues['decision_shape']+=1
        extras=[]
    for item in extras:
        if not isinstance(item,dict) or not all(isinstance(item.get(k),str) for k in ('row','field','value','scope','reason','support')):
            issues['decision_shape']+=1
            continue
        row=packet.rows.get(item['row'],item['row'])
        if row not in result:
            issues['foreign_row']+=1
            continue
        if (item['field'] not in ('pronouns','number','agreement') or item['scope'] not in ('passage','chapter','book')
                or item['support'] not in SUPPORT or not 0<len(item['value'])<=100 or not 0<len(item['reason'])<=500):
            issues['decision_shape']+=1
            continue
        anchors,code=packet.resolve(item.get('proof'),owners[row],result[row]['target'])
        if code:issues[code]+=1
        else:result[row].setdefault('grammar',[]).append({**{k:item[k] for k in ('field','value','scope','reason','support')},'anchors':anchors})
    return result,dict(issues)
