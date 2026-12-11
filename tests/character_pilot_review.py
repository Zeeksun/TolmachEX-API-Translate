"""Prepare and freeze the original stage-3 corpus after a human review. Standard library only."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import zipfile


AGREEMENT = {
    'F': 'Женское согласование, когда оно выражено в переводе.',
    'M': 'Мужское согласование, когда оно выражено в переводе.',
    'N': 'Устройство. Согласовать с выбранным русским существительным.',
    'PL': 'Коллектив. Согласовать с обозначением в текущей фразе.',
    'U': 'Род не установлен. Допустима естественная нейтральная формулировка.',
}
CATEGORIES = {'G','I','U'}
V2_SHA256 = 'bc0502fc57b34c8b6832db6fd857af640240771448d47c812841c22e1bbc0604'
V1_SHA256 = '6ecbaf931667e48c5a1b90b9cebe7e56bcdf3c304f77821573aec616b4680c68'

# These role words in the supplied drafts identify a participant only in context.
# The pilot has no human-authored mention bindings. Retain them for review.
ROLE_ALIASES = {'controller', 'ship core', 'delegates', 'collective', 'commander',
                'navigator', 'doctor', 'engineer', 'signals officer', 'gunner', "ship's engineer"}


def contextual(alias):
    return alias.casefold().startswith('the ') or alias.casefold() in ROLE_ALIASES


def designation(value):
    return isinstance(value, str) and len(value) <= 100 and re.fullmatch(
        r"[^\W\d_]+(?:[ '\u2019-][^\W\d_]+){0,4}", value, re.UNICODE)


def project_card(proposal, texts):
    name, aliases, rule = (proposal[k] for k in ('name','aliases','agreement'))
    check(rule in AGREEMENT.values(), 'Choose a general agreement rule')
    for form in (name, *aliases):
        check(designation(form) and any(re.search(r'(?<!\w)'+re.escape(form)+r'(?!\w)', t, re.I)
                                        for t in texts), 'Designation missing from original: '+str(form))
    check(not any(contextual(a) for a in aliases), 'Context-dependent role in global aliases')
    return {'name': name, 'aliases': list(aliases), 'facts': {'agreement': {'value': rule}}, 'evidence': []}


def project_term(p):
    check(designation(p['source']) and designation(p['target'])
          and p['mode'] in ('exact','inflectable','preferred'), 'Invalid pilot glossary designation')
    return {**p, 'note':''}
def check(ok, message):
    if not ok:
        raise ValueError(message)


def encode(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True).encode('utf-8')


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(Path(path).read_bytes())


def write(path, value):
    path.write_bytes(encode(value))


def frozen_file(directory, manifest, relative):
    hashes = {name.replace('\\', '/'): value for name, value in manifest['files'].items()}
    path = directory / relative
    check(hashes.get(relative) == checksum(path.read_bytes()), 'Frozen file hash mismatch ' + relative)
    return read(path)


def unique(rows, key):
    result = {r[key]: r for r in rows}
    check(len(result) == len(rows), 'Duplicate '+key)
    return result


def entries(archive):
    archive_hash = checksum(archive.read_bytes())
    revision = {V1_SHA256: 1, V2_SHA256: 2}.get(archive_hash)
    check(revision, 'Unrecognized corpus SHA-256')
    with zipfile.ZipFile(archive) as z:
        def data(name):
            info = z.getinfo(name)
            check(info.file_size < 2_000_000 and z.namelist().count(name)==1,'Unsafe or duplicate member: '+name)
            return z.read(name)
        get = lambda name: json.loads(data(name))
        corpus=get('corpus.json')
        books=unique(corpus['books'],'book_id')
        scenes=unique(corpus['scenes'],'scene_id')
        cards=unique(get('draft_cards.json'),'character_id')
        gold=unique(get('draft_gold.json'),'decision_id')
        terms=get('draft_common_glossary.json')
        check((len(books),len(scenes),len(cards),len(gold),len(terms))==(10,40,28,200,32 if revision==2 else 28),'Unexpected corpus dimensions')
        translations = get('review_translations_ru.json') if revision == 2 else {}
        audit = get('audit_metadata.json') if revision == 2 else {}
        if revision == 2:
            check(set(translations)==set(scenes) and all(isinstance(t,str) and t.strip() for t in translations.values()), 'Incomplete reviewer translations')
            late = audit['late_disclosure_decision_ids']
            check(len(set(late))==len(late)==11 and set(late)<=gold.keys()
                  and audit['status']=='draft_not_human_approved' and audit['old_archive_from_form']==V1_SHA256, 'Audit metadata')
        raw={}
        for bid,b in books.items():
            check(re.fullmatch(r'P\d{2}',bid) and len(b['scenes'])==4,'Book ID or length')
            for n,s in enumerate(b['scenes'],1):
                check(scenes[s]['book_id']==bid and scenes[s]['order']==n,'Scene order '+s)
            name='source_books/'+bid+'.txt'
            raw[name]=data(name)
            plain='\n\n'.join('Chapter '+str(i)+'\n\n'+scenes[s]['text'] for i,s in enumerate(b['scenes'],1))
            check(raw[name].decode().rstrip('\r\n')==plain,'TXT differs from scene source '+bid)

        rows=[]; repeated=[]
        for cid,c in cards.items():
            bid=c['book_id']; primary=c['primary_evidence']; amb=[]
            for e in [primary,*c['evidence_candidates']]:
                s=scenes[e['scene_id']]; q=e['quote']
                check(s['book_id']==bid and q and q in s['text'],'Invalid evidence '+cid)
            for i,e in enumerate(c['evidence_candidates']):
                s=scenes[e['scene_id']]; q=e['quote']
                offsets=[m.start() for m in re.finditer('(?='+re.escape(q)+')',s['text'])]
                if len(offsets)>1:
                    issue={'id':str(i),'scene':e['scene_id'],'quote':q,'offsets':offsets}
                    amb.append(issue);repeated.append({'card':cid,**issue})
            roles = [a for a in c['aliases'] if contextual(a) and a.casefold()!=c['canonical_source'].casefold()] if revision==2 else []
            aliases = [a for a in c['aliases'] if a not in roles and (revision==1 or a.casefold()!=c['canonical_source'].casefold())]
            rows.append({'contextual':roles,'id':cid,'kind':'card','book':bid,'scene':primary['scene_id'],'title':c['canonical_source'],
                'notes':c['scope_notes_ru'],'primary':primary,'candidates':c['evidence_candidates'],'ambiguous':amb,
                'proposal':{'name':c['canonical_source'],'aliases':aliases,'agreement':AGREEMENT[c['agreement']],
                            'primary_scene':primary['scene_id'],'primary_quote':primary['quote'],
                            'primary_offset':scenes[primary['scene_id']]['text'].index(primary['quote']) if scenes[primary['scene_id']]['text'].find(primary['quote'])==scenes[primary['scene_id']]['text'].rfind(primary['quote']) else -1}})
        for t in terms:
            bid=t['book_id'];check(bid in books,'Unknown glossary scope')
            rows.append({'id':bid+'-term-'+t['source'],'book':bid,'kind':'term','title':t['source'],
                         'proposal':{k:t[k] for k in ('source','target','mode')}})
        for did,g in gold.items():
            s=scenes[g['scene_id']]
            check(g['book_id']==s['book_id'] and 0<=g['start']<g['end']<=len(s['text'])
                  and s['text'][g['start']:g['end']]==g['source_span'],'Gold offset '+did)
            check(g['kind'] in CATEGORIES and all(r=='external_unknown' or cards[r]['book_id']==s['book_id'] for r in g['referents']),'Gold referent '+did)
            rows.append({'id':did,'book':s['book_id'],'kind':'gold','scene':s['scene_id'],'title':g['source_span'],
                         'proposal':{k:g[k] for k in ('start','end','source_span','referents','kind','expected_agreement','rubric_ru')}})
        check(len(unique(rows,'id'))==len(cards)+len(terms)+len(gold),'Review IDs')
        check(all(r['human_confirmed'] is False for r in [*cards.values(),*gold.values(),*terms]),'Unexpected approval flag')
        for filename,key,ids in [('human_card_review.csv','character_id',set(cards)),('human_gold_review.csv','decision_id',set(gold))]:
            form=list(csv.DictReader(io.StringIO(data(filename).decode('utf-8-sig'))))
            check(len(form)==len(ids) and {r[key] for r in form}==ids and all(not r['human_status'] and not r['reviewer'] for r in form),'Review form '+filename)
        form=list(csv.DictReader(io.StringIO(data('blind_editor_template.csv').decode('utf-8-sig'))))
        check(len(form)==400 and {(r['decision_id'],r['variant_blind_id']) for r in form}=={(i,v) for i in gold for v in 'AB'}
              and all(not r['verdict'] for r in form),'Blind template')
        for filename in ['README_RU.md','CODEX_PROMPT.md','corpus.json','draft_cards.json','draft_common_glossary.json',
                         'draft_gold.json','human_card_review.csv','human_gold_review.csv','blind_editor_template.csv']:
            raw[filename]=data(filename)
        if revision==2:
            for filename in ('audit_metadata.json','review_translations_ru.json'):
                raw[filename]=data(filename)
    return {'translations':translations,'audit':audit,'rules':list(AGREEMENT.values()),'revision':revision,'version':1,'archive':checksum(archive.read_bytes()),'books':books,'scenes':scenes,'rows':rows,'repeated':repeated},raw


def prepare(archive, dest):
    bundle,raw=entries(archive)
    template=Path(__file__).with_name('fixtures').joinpath('character-review.html').read_text(encoding='utf-8')
    dest.mkdir(parents=True,exist_ok=False)
    for name,content in raw.items():
        path=dest/'original'/name;path.parent.mkdir(exist_ok=True,parents=True);path.write_bytes(content)
    html=template.replace('/*REVIEW_DATA*/null',encode(bundle).decode().replace('<','\\u003c'))
    (dest/'Утверждение.html').write_text(html,encoding='utf-8')
    write(dest/'manifest.json',{'archive_sha256':bundle['archive'],'files':{k:checksum(v) for k,v in raw.items()},
                                'ambiguous':bundle['repeated'],'state':'awaiting_human_review'})


def owner_approval(path, archive_hash, review_hash, count):
    raw=path.read_bytes()
    statement=json.loads(raw)
    expected={'type':'project_owner_corpus_approval','basis':'ai_audits','scope':'all_attached_records',
              'archive_sha256':archive_hash,'review_sha256':review_hash,'record_count':count}
    check(all(statement.get(k)==v for k,v in expected.items()) and
          all(isinstance(statement.get(k),str) and statement[k].strip() for k in ('authority','statement')),
          'Owner decision does not match the reviewed input or scope')
    return raw


def freeze(archive, approval, dest, owner_decision=None):
    b,_=entries(archive); original=approval.read_bytes(); review=json.loads(original); answers=review.get('answers',{})
    review_hash=checksum(original)
    receipt=owner_approval(owner_decision,b['archive'],review_hash,len(answers)) if owner_decision else None
    check(review.get('archive')==b['archive'] and set(answers)=={r['id'] for r in b['rows']},'Incomplete or unrelated review')
    runtime={k:{'genre':v['genre'],'scenes':[{s:b['scenes'][s]['text']} for s in v['scenes']],'cards':[],'terms':[]}
             for k,v in b['books'].items()}
    reference=[]; seen_terms=set(); identities={}
    for r in b['rows']:
        a=answers[r['id']]; p=a['proposal']; bid=r['book']
        if receipt is None:
            check(a.get('approved') is True and isinstance(a.get('reviewer'),str) and a['reviewer'].strip(),'Missing human approval '+r['id'])
        check(set(p)==set(r['proposal']),'Unexpected fields '+r['id'])
        if r['kind']=='card':
            check(isinstance(p['name'],str) and 0<len(p['name'].strip())<=180 and isinstance(p['agreement'],str)
                  and 0<len(p['agreement'].strip())<=300 and isinstance(p['aliases'],list) and len(p['aliases']) <= 100
                  and all(isinstance(s,str) and 0<len(s.strip())<=180 for s in p['aliases']),'Invalid card '+r['id'])
            for e in r['ambiguous']:
                check(a.get('anchors',{}).get(e['id']) in ['omit',*map(str,e['offsets'])],'Resolve repeated quote '+r['id'])
            # Evidence candidates often coincide with scored decisions. They are
            # review material only, never per-occurrence answers for the translator.
            card={'name':p['name'],'aliases':p['aliases'],'facts':{'agreement':{'value':p['agreement']}},'evidence':[]}
            scene=b['scenes'].get(p['primary_scene']); offset=p['primary_offset']; quote=p['primary_quote']
            check(scene and scene['book_id']==bid and type(offset) is int and offset>=0 and isinstance(quote,str)
                  and 0<len(quote)<=1000 and scene['text'].startswith(quote,offset),'Invalid approved evidence '+r['id'])
            card['evidence'].append({'chapter':scene['order'],'offset':offset,'quote':quote,'field':'agreement'})
            if b['revision']==2:
                card=project_card(p,[b['scenes'][sid]['text'] for sid in b['books'][bid]['scenes']])
            runtime[bid]['cards'].append(card)
            identities[r['id']] = {'book':bid, 'name':card['name']}
        elif r['kind']=='term':
            check(all(isinstance(p[k],str) and p[k].strip() for k in ('source','target')) and p['mode'] in ('exact','inflectable','preferred'),'Invalid canonical entry')
            key=(bid,p['source'].casefold());check(key not in seen_terms,'Duplicate canonical form')
            seen_terms.add(key);runtime[bid]['terms'].append(project_term(p) if b['revision']==2 else {**p,'note':''})
        else:
            text=b['scenes'][r['scene']]['text']; i,j=p['start'],p['end']
            allowed_ids={x['id'] for x in b['rows'] if x['kind']=='card' and x['book']==bid}|{'external_unknown'}
            check(type(i) is int and type(j) is int and 0<=i<j<=len(text) and text[i:j]==p['source_span'] and
                  p['kind'] in CATEGORIES and p['expected_agreement'] in {*AGREEMENT,'not_scored'} and
                  isinstance(p['referents'],list) and p['referents'] and set(p['referents'])<=allowed_ids and
                  isinstance(p['rubric_ru'],str) and p['rubric_ru'].strip(),'Invalid evaluation point '+r['id'])
            reference.append({'id':r['id'],'book':bid,'scene':r['scene'],**p})
    check(all(any(t['source'].casefold()==c['name'].casefold() for t in book['terms'])
              for book in runtime.values() for c in book['cards']),'A canonical card form is missing from its approved glossary')
    dest.mkdir(exist_ok=False,parents=True)
    (dest/'runtime').mkdir();(dest/'private').mkdir()
    # The control arm never receives card data. Neither arm receives gold or the A/B key.
    public={bid:{k:v for k,v in book.items() if k!='cards'} for bid,book in runtime.items()}
    write(dest/'runtime'/'books.json',public)
    write(dest/'runtime'/'manual-cards.json',{bid:book['cards'] for bid,book in runtime.items()})
    if b['revision']==2:
        write(dest/'private'/'late.json',b['audit']['late_disclosure_decision_ids'])
    write(dest/'private'/'gold.json',reference)
    write(dest/'private'/'identities.json',identities)
    if receipt is None:
        write(dest/'private'/'approvals.json',review)
    else:
        (dest/'private'/'approvals.json').write_bytes(original)
        (dest/'private'/'owner-decision.json').write_bytes(receipt)
    write(dest/'manifest.json',{'archive':b['archive'],'revision':b['revision'],'approvals_sha256':review_hash,
                                 **({'approval_basis':'project_owner_after_ai_audits'} if receipt is not None else {}),
                                 'files':{str(p.relative_to(dest)):checksum(p.read_bytes()) for p in dest.glob('*/*.json')}})


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='operation',required=True)
    for name in ('prepare','freeze'):
        command=sub.add_parser(name);command.add_argument('archive',type=Path)
        if name=='freeze':
            command.add_argument('approval',type=Path)
            command.add_argument('--owner-decision',type=Path,help='Separate explicit owner authorization bound to this review and archive')
        command.add_argument('destination',type=Path)
    args=parser.parse_args()
    if args.operation=='prepare':prepare(args.archive,args.destination)
    else:freeze(args.archive,args.approval,args.destination,args.owner_decision)
