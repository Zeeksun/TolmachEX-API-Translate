"""Ground the verifier's literary attribution in the supplied, book-local evidence."""
import re

import character_drafts as drafts
import character_prepare as prep


def source_anchors(decision,chapters):
    anchors=decision.get('anchors',[])
    if not anchors or not all(1<=a['chapter']<=len(chapters) and a['offset']>=0 and 0<len(a['quote'])<=1000
                              and chapters[a['chapter']-1].startswith(a['quote'],a['offset']) for a in anchors):
        return []
    return anchors


def contains(form,text):
    return bool(form and prep.surface_in(form.casefold(),text.casefold()))


def attributable(decision,anchors,name,form):
    return (decision.get('support') not in (None,'','uncertain') and bool(decision['reason'].strip()) and
            any(contains(name,a['quote']) for a in anchors) and any(contains(form,a['quote']) for a in anchors))


def independent(a,b):
    return (a['chapter']!=b['chapter'] or a['offset']+len(a['quote'])<=b['offset']
            or b['offset']+len(b['quote'])<=a['offset'])


def contextual_link(decision,anchors,source,target,people,permitted):
    if (source.casefold()==target.casefold() or decision.get('support') not in ('continuity','distinctive','address')
            or not attributable(decision,anchors,target,source)):
        return False
    # A name inside someone's full name is one occurrence, not two corroborating references.
    full=re.compile(r'(?<!\w)'+re.escape(target)+r'(?!\w)',re.I)
    short=[a for a in anchors if contains(source,full.sub('',a['quote']))]
    named=[a for a in anchors if contains(target,a['quote'])]
    tokens={w for w in drafts.key(source).split() if not drafts.context_only(w,'en')}
    for ident,p in people.items():
        if ident in permitted:continue
        forms=[p['name'],*p['card'].get('aliases',[]),*(f['form'] for f in p['card'].get('scopedForms',[]))]
        if any(contains(source,f) or tokens and tokens.issubset(drafts.key(f).split()) for f in forms):
            return False
    source_words={w for w in drafts.key(source).split() if not drafts.context_only(w,'en')}
    target_words={w for w in drafts.key(target).split() if not drafts.context_only(w,'en')}
    if len(source_words)>1 and len(target_words)>1 and not (source_words<=target_words or target_words<=source_words) and decision['support']!='distinctive':
        return False
    for a in short:
        for b in named:
            if not independent(a,b):
                continue
            if (a['chapter']==b['chapter'] and abs(a['offset']-b['offset'])<=1400 and
                    all(len(re.findall(r'\w+',q['quote']))>=4 for q in (a,b))):
                return True
            if decision['support']=='distinctive':
                # Remote scenes require a corroborating phrase independent of both designations.
                def phrases(q):
                    text=full.sub('',q['quote']).casefold().replace(source.casefold(),'')
                    words=re.findall(r'\w+',text)
                    return {part for part in zip(words,words[1:],words[2:]) if max(map(len,part))>=6}
                if phrases(a)&phrases(b):return True
    return False


def grammar_supported(field,value,decision,anchors,name,language):
    if not anchors or decision.get('support') in ('uncertain','',None) or not decision['reason'].strip():
        return False
    named=[a for a in anchors if contains(name,a['quote'])]
    if not named:return False
    # A true citation from an unrelated chapter does not attribute that chapter's grammar to this person.
    local=[a for a in anchors if any(n['chapter']==a['chapter'] and abs(n['offset']-a['offset'])<=1400 for n in named)]
    text=' '.join(a['quote'] for a in local)
    corroborated=any(independent(a,b) for a in local for b in local)

    if field=='number':
        return value in ('singular','plural','collective')
    if field=='pronouns':
        forms=[v.strip() for v in value.casefold().split('/')]
        if language=='en' and any(v not in {'he','him','his','she','her','hers','they','them','their','theirs','it','its'} for v in forms):
            return False
        if language=='en' and set(forms)<={'him','her','them','it'} and not corroborated:
            # One object pronoun alone can describe the interlocutor. A declaration or another
            # cited narrative passage can resolve it without requiring a fixed sentence pattern.
            if not (decision['support']=='explicit' and re.search(r'\bpronouns?\b|\([^)]*\)',text,re.I)):
                return False
        return all(contains(v,text) for v in forms) and decision['support'] in ('explicit','coreference','continuity')
    if field=='agreement':
        if value not in prep.AGREEMENT:return False
        # Target agreement can be grounded in narrated reference independently of biological identity.
        if language=='en' and value in ('feminine','masculine'):
            markers=('she','her','hers','herself','woman','female','girl') if value=='feminine' else ('he','him','his','himself','man','male','boy')
            witnessed={m for m in markers if contains(m,text)}
            if not witnessed or witnessed<={'her','him'} and not corroborated:return False
        return decision['support'] in ('explicit','coreference','continuity')
    return False
