"""Book-local observations for cast-v2. No model calls or card writes here."""
from collections import defaultdict
import json
import re

import character_catalog as cast
from character_drafts import key
import character_store as store


# A job title describes an occurrence. It cannot reserve the spelling for a whole book.
_ROLE = re.compile(
    r"(?:(?:the|a|an|first|second|third|watch|relief|senior|junior|duty|acting|young|old|new|"
    r"bridge|stand-in|chief|coms?|communications|tactical|navigation|science|ops|flight|security|"
    r"medical|engineering|executive|commanding|petty|weapons|lieutenant|staff|marine|project)\s+)*"
    r"(?:officer|helmsman|helmswoman|operator|pilot|engineer|technician|specialist|commander|"
    r"sergeant|captain|lieutenant|ensign|admiral|colonel|doctor|director|manager|skipper|sailor|"
    r"guard|soldier|agent|driver|assistant|orderly|nurse|xo|co|boss|ma['’]am|sir|sarge|author|editor)", re.I)
_DIFFERENT = re.compile(r'\b(?:another|the other|a different|a second|unrelated)\s+(?:\w+\s+)?$', re.I)
_ALIAS = re.compile(r"\b(?:also known as|aka|alias|(?:was|is|also) called|"
                    r"(?:was|is) nicknamed|(?:real name|callsign|call sign|code name) (?:was|is)|"
                    r"went by|worked as|really was|as real as)\s+['“‘\"]?\Z",re.I)


def role(value):
    return cast.generic(value) or bool(_ROLE.fullmatch(key(value).strip('.')))


def collective(value):
    return key(value).removeprefix('the ') in {'crew','marines','troops','soldiers','officers','staff','guards'}


def book_form(card, form):
    """A cited occurrence of an approved personal name is not a restriction."""
    if role(form) or card.get('nameScoped') or (collective(form) and not collective(card['name'])):
        return False
    places = [s for s in card.get('scopedForms', ()) if key(s['form']) == key(form)]
    if not places:
        return True
    # A verifier can label a personal surname both a surname and an
    # address. Such a sample cannot narrow an independently approved name.
    return (not any(s['scope']=='chapter' or s['kind']=='speaker' for s in places)
            and (named_form(card['name'],form) or
                 form in card['aliases'] and all(s['kind'] in ('alias','callsign') for s in places)))


def competing_title(form, text):
    """Separate a family reference or explicit namesake from a personal alias."""
    pattern = (r'(?<!\w)(?:(?:mr|mrs|ms|miss)\.?\s+(?:and|&)\s+(?:mr|mrs|ms|miss)\.?\s+'
               r'|(?:another|the other|a different|a second)\s+)'+re.escape(form)+r'(?!\w)')
    if re.search(pattern,text,re.I):
        return True
    honorifics={m[1].lower().rstrip('.') for m in re.finditer(
        r'\b(Mrs?\.?|Ms\.?|Miss)\s+'+re.escape(form)+r'(?!\w)',text,re.I)}
    return 'mr' in honorifics and len(honorifics)>1


def book_candidate(p, owner, other_ids, text):
    name=p['name']
    if (other_ids or p.get('question') or p.get('checks') or owner.get('nameScoped')
            or owner.get('bindingConflict') or collective(name)
            or role(name) or not terms(name) or key(name)==key(owner['name'])
            or any(role(w) for w in name.split())
            or not (named_form(owner['name'],name) or bridge(owner['name'],name,p['evidence']))):
        return 0
    if competing_title(name,text):
        return 0
    return len(re.findall(r'(?<!\w)'+re.escape(name)+r'(?!\w)',text))


def terms(name):
    """Search hints, never identity proof. Join obvious damaged initial letters only for retrieval."""
    name = re.sub(r'\b([A-Z])\s+([a-z]{2,})\b',r'\1\2',name)
    return {key(w.strip('“”"‘’')) for w in name.split()
            if len(w.strip('“”"‘’'))>1 and not role(w.strip('“”"‘’'))}


def separates(name, a):
    return any(_DIFFERENT.search(a['quote'][:m.start()]) for m in
               re.finditer(r'(?<!\w)'+re.escape(name)+r'(?!\w)', a['quote'], re.I))


def named_form(name, form):
    words = terms(form)
    return bool(words and words <= terms(name)) and not role(form)


def bridge(name, form, anchors):
    # Require the alias construction between the two designations. "Ed called
    # Jackson" and a third person's alias elsewhere in the sentence prove nothing.
    for a in anchors:
        text=a['quote']
        for left,right in ((name,form),(form,name)):
            for match in re.finditer(r'(?<!\w)'+re.escape(left)+r'(?!\w)',text,re.I):
                suffix=text[match.end():]
                dest=re.search(r'(?<!\w)'+re.escape(right)+r'(?!\w)',suffix,re.I)
                if not dest:
                    continue
                gap=suffix[:dest.start()]
                link=_ALIAS.search(gap)
                if link and not re.search(r"\b(?:not|never|[A-Z][a-z]+)\b|[.!?]",gap[:link.start()]):
                    return True
    return False


def occurrence(form, ref, lines):
    a=lines.get(cast.model_text(ref))
    return a if form and a and cast.visible(form,a['quote']) else None


def front_matter(a, passage, following):
    text=a['quote'].strip()
    if len(passage)<2400:
        if passage.strip()==text and re.match(r'(?i)^(?:table of )?contents\b',following.strip()):
            return True
        if re.search(r'(?im)^(?:afterword|acknowledg[e]?ments|©\s*\d{4}|digital edition)\b',passage):
            return True
        if len(passage)<600 and passage.lstrip().startswith(('“','"')) and re.match(r'^[-—]\s',text):
            return True
    if re.match(r'^(?:edited by|cover (?:art|design) by|also by|copyright\b|isbn\b)',text,re.I):
        return True
    return (len(passage)<2400 and bool(re.search(
        r'(?im)^(?:also by |copyright\b|isbn\b|all rights reserved|edited by |contents\s*$)',passage)))


class BookCatalog:
    """One stable root per working identity, never one slot per observation."""
    def __init__(self, conn, job, cards):
        self.job=job
        self.cards=cast.existing_cards(cards)
        self.items={}
        self.index=defaultdict(set)
        self.exact=defaultdict(list)
        self.recent=[]
        self.unresolved={}
        self.seqs={}
        for i,p in self.cards.items():
            for n in [p['name'],*p['aliases']]:
                self.register(i,n)
        for seq,body in conn.execute(
                'SELECT seq,body FROM character_units WHERE job=? ORDER BY rowid',(job,)):
            self.record(json.loads(body),seq)

    def register(self,i,name):
        if not role(name):
            for word in {key(name),*terms(name)}:
                self.index[word].add(i)

    def prepare(self, chapters, ch, left, right, seeds, glossary, source, target):
        text = chapters[ch-1][left:right]
        self.text=chapters[ch-1]
        self.following=chapters[ch] if ch<len(chapters) else ''
        self.lines={'s'+str(i):a for i,a in enumerate(cast.sentences(text,ch,left),1)}
        previous=chapters[ch-1][max(0,left-540):left] if left else chapters[ch-2][-540:] if ch>1 else ''
        words=set(re.findall(r"[\w'’-]+",text.casefold()))
        words.update(re.sub(r"['’]s$",'',w) for w in list(words))
        candidates=set(self.recent)
        for w in words:
            candidates.update(self.index.get(w,()))
        def rank(i):
            p=self.items.get(i) or self.cards[i]
            return (-int(cast.visible(p['name'],text)), -len(terms(p['name']) & words),
                    -int(i in self.recent), key(p['name']), i)
        self.refs={}
        known={}
        size=0
        for i in sorted(candidates,key=rank):
            p=self.items.get(i) or self.cards[i]
            if p.get('question'):
                continue
            forms=p.get('aliases',[]) if i in self.cards else [
                v['form'] for v in p['forms'] if named_form(p['name'],v['form'])]
            info=dict(name=p['name'],hints=cast.variants(p['name']),forms=list(dict.fromkeys(forms))[:6])
            if i in self.items:
                info['known']=sorted({f['value'] for f in p['facts']})[:10]
                if len(self.exact[key(p['name'])])>1:
                    info['sample']=p['evidence'][0]['quote'][:120]
            cost=len(store.dump(info))+10
            if known and size+cost>2400:
                continue
            token='p'+str(len(known)+1)
            known[token]=info
            self.refs[token]=i
            size+=cost
        data=dict(source=source,target=target,previous=previous,known=known,
                  names=[s for s in seeds if cast.visible(s,text)][:24],
                  glossary=dict([(t.source,t.target) for t in glossary if cast.visible(t.source,text)][:24]),
                  sentences={k:a['quote'] for k,a in self.lines.items()})
        return cast.EXTRACT + """
Only narrative named actors. Ignore publication credits, advertisements, bylines, groups like crew or Marines and generic ranks.
A colleague, addressee, ship or object mentioned nearby is NOT a form of that actor.
Repeat the same ID across a scene. Cite each form at its actual sentence.
""" + json.dumps(data,ensure_ascii=False,separators=(',',':'))

    def consume(self, raw, lang, seq):
        from character_review_packet import unique_object
        data=json.loads(raw,object_pairs_hook=unique_object)
        entries=data.get('people') if isinstance(data,dict) else None
        if not isinstance(entries,list) or len(entries)>150:
            raise ValueError('invalid cast')
        units={}
        bad=[]
        for ix,ent in enumerate(entries):
            if not isinstance(ent,dict) or not all(isinstance(ent.get(k),list) for k in ('facts','forms')):
                bad.append((ix,'invalid structure'))
                continue
            name=cast.model_text(ent.get('name'))
            relation=cast.model_text(ent.get('relation'))
            if relation not in ('same','new','distinct','uncertain'):
                bad.append((ix,'invalid relation'))
                continue
            ref=self.refs.get(cast.model_text(ent.get('reference')))
            owner=self.items.get(ref) or self.cards.get(ref)
            uid=store.digest([self.job,seq,ix])[:32]
            if not name or key(name) in cast.PRONOUN_SET|cast.FUNCTION:
                continue
            forms=[]
            for f in ent['forms']:
                if not isinstance(f,dict):
                    continue
                value=cast.model_text(f.get('form'))
                a=occurrence(value,f.get('at'),self.lines)
                kind=cast.model_text(f.get('kind'))
                if a and kind in cast.KINDS and key(value) not in cast.PRONOUN_SET|cast.FUNCTION:
                    forms.append(dict(form=value,kind=kind,anchor=a))
            if not cast.valid_name(name) or role(name) or collective(name):
                if forms:
                    units[uid]=dict(id=uid,root=None,name=name,relation=relation,reference=ref,
                                    forms=forms,facts=list(cast.read_facts(ent['facts'],self.lines,lang,strict=True)))
                continue
            words=name.split()
            if len(words)>1 and key(words[0]).rstrip('.') in cast.TITLE and not role(' '.join(words[1:])):
                a=next((a for a in self.lines.values() if cast.visible(name,a['quote'])),None)
                if a:
                    forms.append(dict(form=name,kind='title',anchor=a))
                    name=' '.join(words[1:])
            label=key(name)
            same_owner=owner and label==key(owner['name'])
            direct=next((f['anchor'] for f in forms if key(f['form'])==label),None)
            if not direct:
                direct=next((a for a in self.lines.values() if cast.visible(name,a['quote'])),None)
            facts=list(cast.read_facts(ent['facts'],self.lines,lang,strict=True))
            compatible=[f for f in forms if named_form(name,f['form'])]
            evidence=direct or (compatible[0]['anchor'] if compatible and same_owner else None)
            if not evidence:
                # A pronoun alone can continue an unambiguous scene, never establish an actor.
                if (same_owner and relation=='same' and ref in self.items and not forms and facts
                        and len(self.exact[label])==1 and ref in self.recent):
                    evidence=None
                elif same_owner and forms:
                    # Keep aliases and unassigned role occurrences, not another owner's facts.
                    units[uid]=dict(id=uid,root=None,name=name,relation=relation,reference=ref,
                                    forms=forms,facts=facts)
                    continue
                else:
                    bad.append((ix,'unanchored name'))
                    continue
            if evidence and front_matter(evidence,self.text,self.following):
                continue
            matches=self.exact.get(label,[])
            separate=bool(evidence and separates(name,evidence))
            distinct=ref if separate and same_owner else None
            if separate and not distinct and len(matches)==1:
                distinct=matches[0]
            root=None
            question=False
            if not evidence:
                root=ref
            elif separate:
                root=uid
            elif (matches and (relation=='distinct' or
                  relation=='uncertain' and self.seqs[matches[0]]==seq)) or len(matches)>1:
                # A model's unsupported negative assertion is a question, not a permanent ban.
                question=True
            elif matches:
                root=matches[0]
            if question:
                root=self.unresolved.get(label,uid)
            root=root or uid
            # Preserve the model's actual reference even if its proposed link is unusable.
            unit=dict(id=uid,root=root,name=name,relation=relation,reference=ref,distinct=distinct,
                      question=question,evidence=evidence,forms=forms,facts=facts,
                      nominated=ref if owner and (same_owner or terms(name)&terms(owner['name'])) else None)
            self.record(unit,seq)
            units[uid]=unit
        return units,bad

    def record(self,u,seq):
        i=u['root']
        if not i:
            return
        name=u['name']
        if i not in self.items:
            self.seqs[i]=seq
            self.items[i]=dict(name=name,forms=[],facts=[],evidence=[],distinct=[],candidates=[],
                               question=u['question'],units=[],relation=u['relation'],checks=[],nominated=[])
            if u['question']:
                self.unresolved[key(name)]=i
            else:
                self.exact[key(name)].append(i)
                self.register(i,name)
        p=self.items[i]
        p['units'].append(u['id'])
        if u['distinct'] and u['distinct'] not in p['distinct']:
            p['distinct'].append(u['distinct'])
        if u['nominated'] and u['nominated']!=i and u['nominated'] not in p['candidates']:
            p['candidates'].append(u['nominated'])
            p['nominated'].append(u['nominated'])
        if u['evidence'] and u['evidence'] not in p['evidence']:
            if p['evidence'] and (u['reference']!=i or u['relation']!='same' or
                                  separates(name,u['evidence'])):
                p['checks'].append(u['evidence'])
            p['evidence'].append(u['evidence'])
        for f in u['forms']:
            form=f['form']
            if named_form(name,form) or role(form):
                cast.add_form(p,form,f['kind'],f['anchor'])
            elif bridge(name,form,[f['anchor'],*p['evidence']]):
                cast.add_form(p,form,'alias',f['anchor'])
                self.register(i,form)
        for f in u['facts']:
            if f['scope']=='passage':
                if f not in p['facts']:
                    p['facts'].append(f)
            else:
                cast.add_fact(p,f)
        self.recent=[j for j in self.recent if j!=i][-3:]+[i]

    def consolidate(self,conn):
        # A late full name can now be found by earlier short-name projects. A match
        # only introduces a candidate, never imports its grammar or approves a link.
        for i,p in self.items.items():
            candidates=set(p['candidates'])
            for word in terms(p['name'])|{key(p['name'])}:
                candidates.update(self.index.get(word,()))
            for form in p['forms']:
                if form['kind'] in ('alias','callsign') and not role(form['form']):
                    candidates.update(self.index.get(key(form['form']),()))
            p['candidates']=sorted(candidates-{i})
            conn.execute("""INSERT INTO character_proposals(id,job,seq,body,state,card)
                VALUES(?,?,?,?,'pending',NULL) ON CONFLICT(id) DO NOTHING""",
                (i,self.job,self.seqs[i],store.dump(p)))
