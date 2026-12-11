"""Create blinded review packets and evaluate adjudicated, independently supplied verdicts."""
import argparse
from collections import Counter
import csv
from html import escape
import json
from pathlib import Path
import secrets

from character_pilot_review import V2_SHA256, check, checksum, frozen_file, read, write
from character_pilot_run import BASELINE_SOURCE


VERDICTS={'correct','acceptable_alternative','wrong','unscorable'}
QUALITIES=('meaning','style','premature_revelation','canonical_violation','false_merge','invented_trait')
def table(path,columns,rows):
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=columns);writer.writeheader();writer.writerows(rows)


def scene_diagnostics(book_id, book, gold, identities, baseline, cards):
    """Align references only after translation, keeping ambiguous names unresolved."""
    names = {}
    for card_id, name in cards['card_names'].items():
        names.setdefault(name.casefold(),set()).add(card_id)
    ordered = [next(iter(scene)) for scene in book['scenes']]
    sent = {sid:set() for sid in ordered}
    for usage in cards['character_usage']:
        for row in usage['facts']:
            sent[usage['scene']].add(row['character'])
            sent[usage['scene']].update(card_id for card_id,_ in row['facts'])
    report = {}
    for chapter,sid in enumerate(ordered):
        expected = sorted({cid for g in gold if g['book']==book_id and g['scene']==sid
                           for cid in g['referents'] if cid!='external_unknown'})
        present, missing, unresolved = [], [], []
        for cid in expected:
            matches = names.get(identities[cid]['name'].casefold(),set())
            if len(matches) != 1:
                unresolved.append(cid)
            elif matches & sent[sid]:
                present.append(cid)
            else:
                missing.append(cid)
        costs = {}
        for arm,run in [('baseline',baseline),('cards',cards)]:
            calls=[c for c,index in zip(run['calls'],run['map'],strict=True) if index==chapter]
            costs[arm]={k:sum(c[k] for c in calls) for k in ('input_tokens','output_tokens')}
        report[sid]={'expected_from_scored_points':expected,'included':present,'without_hint':missing,
                     'unresolved_identity':unresolved,'model_tokens':costs}
    return report


def generation_settings(run, payload):
    if run.get('api_format') == 'responses':
        check(set(payload) == {'model','input','max_output_tokens','reasoning'}
              and isinstance(payload['input'], str) and payload['input'].strip()
              and payload['model'] == run['model'] and payload['reasoning'] == {'effort':run['reasoning_effort']},
              'Inconsistent external request')
        return {k:v for k,v in payload.items() if k != 'input'}
    return {k:v for k,v in payload.items() if k != 'prompt'}


def packet(frozen,baseline,candidate,dest):
    a,b=read(baseline),read(candidate)
    check(a['arm']=='baseline' and b['arm']=='cards' and a['rehearsal'] is False and b['rehearsal'] is False,'Real translations of both arms required')
    manifest=read(frozen/'manifest.json')
    for k in ('protocol','seed','runner_sha256','frozen_sha256','model','model_digest','input_hash','corpus','glossaries_sha256'):
        check(a[k]==b[k], 'Incomparable arms: '+k)
    for field in ('provider','api_format','reasoning_effort','model_digest_kind'):
        check(a.get(field)==b.get(field),'Different external settings: '+field)
    check(a['input_hash']==manifest['approvals_sha256'] and a['corpus']['archive']==manifest['archive'],'Incompatible approval')
    check(a['protocol'] == 3 and a['frozen_sha256'] == checksum((frozen/'manifest.json').read_bytes()) and a['source_sha256'] == BASELINE_SOURCE and b['source_sha256'] != BASELINE_SOURCE,
          'Missing versioned pipeline provenance')
    books=frozen_file(frozen, manifest, 'runtime/books.json')
    gold=frozen_file(frozen, manifest, 'private/gold.json')
    people=frozen_file(frozen, manifest, 'private/identities.json')
    scene_ids={sid for book in books.values() for scene in book['scenes'] for sid in scene}
    check(set(a['scenes'])==set(b['scenes'])==scene_ids and len(scene_ids)==40,'Missing translations')
    check(set(a['books'])==set(b['books'])==set(books),'Book mismatch')
    late=[]
    if manifest['archive']==V2_SHA256:
        late=frozen_file(frozen,manifest,'private/late.json')
        check(len(set(late))==len(late)==11 and set(late)<={g['id'] for g in gold},'Late-disclosure sample')
        check(a.get('wire_sha256') and a['wire_sha256']==b.get('wire_sha256'),'Different K-1 checks')
    for bid in books:
        if late:
            for run in (a,b):
                captured=run['books'][bid]['calls']
                audits=run['books'][bid]['wire_audit']
                check([next(iter(s)) for s in books[bid]['scenes']]==[r['scene'] for r in audits]
                      and len(audits)==len(captured) and all(
                          r['request_sha256']==checksum(json.dumps(c['payload'],allow_nan=False).encode())
                          for r,c in zip(audits,captured)), 'Missing or altered K-1 capture')
        for k in ('map','source_chunks','canon_sha256'):
            check(a['books'][bid][k]==b['books'][bid][k],bid+' '+k)
        pa=a['books'][bid]['calls'];pb=b['books'][bid]['calls'];check(len(pa)==len(pb),'Call count mismatch')
        for x,y in zip(pa,pb):
            check(generation_settings(a,x['payload']) == generation_settings(b,y['payload']),'Model settings differ')
    diagnostics = {}
    for bid in books:
        diagnostics[bid] = {
            'tokens': {r['arm']: {
                k:sum(call[k] for call in r['books'][bid]['calls']) for k in ('input_tokens','output_tokens')
            } for r in (a,b)},
            'seconds':{r['arm']:r['books'][bid]['seconds'] for r in (a,b)},
            'usage':b['books'][bid]['character_usage'], 'character_names':b['books'][bid]['card_names'],
            'scenes':scene_diagnostics(bid,books[bid],gold,people,a['books'][bid],b['books'][bid])
        }
    dest.mkdir(parents=True,exist_ok=False)
    private=dest/'private';private.mkdir()
    key={}; decision_rows=[]; scene_rows=[]
    parts=['<!doctype html><meta charset=utf-8><title>Независимая оценка</title><style>body{max-width:980px;margin:2em auto;padding:0 16px;font:16px/1.5 system-ui}article{border-top:1px solid #ccc;padding:12px 0}p{white-space:pre-wrap}dt{font-weight:bold}</style><h1>Независимая редакторская оценка</h1>',
           '<p>Читайте последовательно четыре сцены каждой книги. Для A и B заполните verdicts.csv по каждой точке и scenes.csv по всей сцене. Метки назначены отдельно по сценам. Работайте независимо. Для неоцениваемой точки укажите причину. Естественная перефразировка допустима. В P02 и P08 особенно проверьте преждевременное раскрытие скрытого имени.</p>']
    rng=secrets.SystemRandom()
    for bid,book in books.items():
        labels=['A','A','B','B'];rng.shuffle(labels)
        parts.append('<h2>'+escape(bid)+'</h2>')
        parts.append('<details><summary>Утверждённый Общий глоссарий и обозначения референтов</summary><ul>')
        for term in book['terms']:
            ids=[ident for ident,person in people.items() if person['book']==bid
                 and person['name'].casefold()==term['source'].casefold()]
            parts.append('<li>'+escape(' · '.join([term['source'],term['target'],term['mode'],*ids]))+'</li>')
        parts.append('</ul></details>')
        for scene,label in zip(book['scenes'],labels):
            sid,source=next(iter(scene.items()));key[sid]=label
            parts.extend(['<article><h3>'+escape(sid)+'</h3>','<p lang=en>'+escape(source)+'</p>'])
            for variant in 'AB':
                translation=(a if variant==label else b)['scenes'][sid]
                parts.append('<h4>'+variant+'</h4><p>'+escape(translation)+'</p>')
                scene_rows.append(dict(scene=sid,variant=variant,**dict.fromkeys(QUALITIES,''),reason=''))
            parts.append('<dl>')
            for g in (g for g in gold if g['scene']==sid):
                start,end=g['start'],g['end']
                check(source[start:end]==g['source_span'],'Mismatched editorial reference '+g['id'])
                excerpt=(escape(source[max(0,start-50):start])+'<mark>'+escape(source[start:end])+'</mark>'
                         +escape(source[end:end+50]))
                parts.append('<dt>'+escape(g['id']+' · '+g['kind'])+'</dt><dd lang=en>'+excerpt+'</dd><dd>'+
                             escape(', '.join(g['referents'])+' · '+g['expected_agreement']+' · '+g['rubric_ru'])+'</dd>')
                for variant in 'AB':
                    decision_rows.append({'decision':g['id'],'variant':variant,'verdict':'','translation_quote':'','reason':'','error_group':''})
            parts.append('</dl></article>')
    write(private/'key.json',{'baseline_labels':key,'gold':gold,'late_disclosure_ids':late,'approval':a['input_hash'],
                              'diagnostics':diagnostics,'inputs_sha256':[checksum(p.read_bytes()) for p in (baseline,candidate)]})
    for n in (1,2):
        editor=dest/('editor-'+str(n));editor.mkdir()
        (editor/'Сцены.html').write_text('\n'.join(parts),encoding='utf-8')
        table(editor/'verdicts.csv',decision_rows[0].keys(),decision_rows)
        table(editor/'scenes.csv',scene_rows[0].keys(),scene_rows)
        (editor/'Инструкция.txt').write_text(
            'Запишите своё имя или уникальный псевдоним в reviewer.txt. В verdicts.csv допустимы correct, acceptable_alternative, wrong, unscorable. '
            'correct — верно, acceptable_alternative — допустимый литературный вариант, wrong — ошибка, unscorable — невозможно оценить. '
            'В каждой точке подсвечено именно оцениваемое вхождение оригинала. В начале книги можно раскрыть весь утверждённый канон. '
            'Для wrong и unscorable поясните решение. Для wrong укажите цитату перевода и код error_group. Одинаковая ошибка в одной сцене и варианте получает один код для предотвращения двойного счёта. '
            'В scenes.csv для каждого показателя поставьте ok или issue и объясните проблему. meaning — смысл, style — стиль, premature_revelation — раннее раскрытие, canonical_violation — нарушение канона, false_merge — ложное слияние, invented_trait — выдуманная характеристика. '
            'Если перевод отсутствует или оборван, отметьте проблему смысла. Работайте независимо. Верните обе CSV и reviewer.txt организатору.',encoding='utf-8')
        (editor/'reviewer.txt').write_text('',encoding='utf-8')


def completed(folder, name, columns):
    with (folder/name).open(encoding='utf-8-sig',newline='') as stream:
        rows=list(csv.DictReader(stream))
    keys=[(r[columns[0]],r['variant']) for r in rows]
    check(len(set(keys))==len(keys),'Duplicate verdict')
    for r in rows:
        if name=='verdicts.csv':
            check(r['verdict'] in VERDICTS,'Incomplete verdict')
            if r['verdict'] in ('wrong','unscorable'):check(r['reason'].strip(),'Missing reason')
            if r['verdict']=='wrong':check(r['error_group'].strip() and r['translation_quote'].strip(),'Missing error identity or quote')
        else:
            check(all(r[k] in ('ok','issue') for k in QUALITIES),'Incomplete scene assessment')
            if any(r[k]=='issue' for k in QUALITIES):check(r['reason'].strip(),'Missing scene assessment reason')
    return dict(zip(keys,rows))


def paired_points(rows, decisions, mapping):
    changes=Counter()
    for g in rows:
        first=mapping[g['scene']]
        other='B' if first=='A' else 'A'
        pair=[decisions['verdicts.csv|'+g['id']+'|'+v]['verdict'] for v in (first,other)]
        if 'unscorable' in pair:
            changes['unscorable']+=1
        else:
            changes[{(True,True):'both_wrong',(True,False):'improved',(False,True):'worsened',
                     (False,False):'both_acceptable'}[tuple(v=='wrong' for v in pair)]]+=1
    base=changes['both_wrong']+changes['improved']; cards=changes['both_wrong']+changes['worsened']
    return {'total':len(rows),'paired':len(rows)-changes['unscorable'],'unscorable':changes['unscorable'],
            'baseline_wrong':base,'cards_wrong':cards,'improved':changes['improved'],'worsened':changes['worsened'],
            'relative_error_reduction':1-cards/base if base else None}


def raw_agreement(first, second):
    n=len(first)
    x=Counter(r['verdict'] for r in first.values());y=Counter(r['verdict'] for r in second.values())
    observed=sum(r['verdict']==second[i]['verdict'] for i,r in first.items())/n
    expected=sum(count*y[k] for k,count in x.items())/(n*n)
    return {'n':n,'percent':100*observed,'cohen_kappa':(observed-expected)/(1-expected) if expected<1 else None}


def compare(packet_dir, destination, adjudication=None):
    private=read(packet_dir/'private'/'key.json')
    editors=[packet_dir/'editor-1',packet_dir/'editor-2']
    names=[(e/'reviewer.txt').read_text(encoding='utf-8-sig').strip().casefold() for e in editors]
    check(all(names) and names[0]!=names[1],'Two identified independent editors are required')
    mapping=private['baseline_labels'];gold={g['id']:g for g in private['gold']}
    decisions={};issues=[];agreements={}
    settled=read(adjudication) if adjudication else {}
    for typ,columns,ids in [('verdicts.csv',('decision','verdict','error_group'),gold),('scenes.csv',('scene',*QUALITIES),mapping)]:
        x,y=[completed(e,typ,columns) for e in editors]
        check(set(x)==set(y)=={(i,v) for i in ids for v in 'AB'},'Incomplete or mismatched editor coverage')
        if typ=='verdicts.csv':agreements['raw_verdicts']=raw_agreement(x,y)
        same=0
        for (i,v),first in x.items():
            second=y[(i,v)];index='|'.join((typ,i,v))
            if all(first[k]==second[k] for k in columns[1:]):
                decisions[index]=first;same+=1
            elif index in settled and settled[index].get('choice') in (1,2) and settled[index].get('reason','').strip():
                decisions[index]=(first,second)[settled[index]['choice']-1]
            else:
                issues.append({'id':index,'first':first,'second':second,'choice':None,'reason':''})
        agreements[typ]={'matching':same,'total':len(x)}
    result={'agreements':agreements,'unresolved':issues}
    if issues:
        result['adjudication_template'] = {item['id']:{'choice':None,'reason':''} for item in issues}
        result['instruction'] = 'Сохраните adjudication_template отдельным JSON. Для каждого расхождения выберите 1 или 2 и укажите причину. Повторите compare с --adjudication.'
    if not issues:
        scores={arm:{'wrong_groups':set(),'points':0,'unscorable_pairs':0,'categories':{},'scene_issues':{}} for arm in ('baseline','cards')}
        for i,g in gold.items():
            pair=[decisions['verdicts.csv|'+i+'|'+v] for v in 'AB']
            if any(r['verdict']=='unscorable' for r in pair):
                for s in scores.values():s['unscorable_pairs']+=1
                continue
            for r in pair:
                arm='baseline' if r['variant']==mapping[g['scene']] else 'cards'
                s=scores[arm];s['points']+=1
                category=s['categories'].setdefault(g['kind'],{'wrong':0,'points':0});category['points']+=1
                if r['verdict']=='wrong':
                    s['wrong_groups'].add((g['scene'],r['error_group']));category['wrong']+=1
        for sid,label in mapping.items():
            for v in 'AB':
                s=scores['baseline' if v==label else 'cards'];r=decisions['scenes.csv|'+sid+'|'+v]
                for k in QUALITIES:
                    if r[k]=='issue':s['scene_issues'].setdefault(k,[]).append(sid)
        for s in scores.values():
            groups = s.pop('wrong_groups')
            s['distinct_errors'] = len(groups)
            s['wrong_by_scene'] = {sid:sum(scene == sid for scene,_ in groups) for sid in mapping}
        base=scores['baseline']['distinct_errors']
        result.update(scores=scores,relative_error_reduction=(1-scores['cards']['distinct_errors']/base) if base and scores['cards']['points'] else None)
        result['without_each_scene'] = {}
        for sid in mapping:
            control = base - scores['baseline']['wrong_by_scene'][sid]
            candidate = scores['cards']['distinct_errors'] - scores['cards']['wrong_by_scene'][sid]
            result['without_each_scene'][sid] = 1 - candidate/control if control else None
        if private.get('late_disclosure_ids'):
            rows=list(gold.values())
            summary=paired_points(rows,decisions,mapping)
            result['distinct_error_group_reduction']=result['relative_error_reduction']
            result['relative_error_reduction']=summary['relative_error_reduction']
            result['paired_points']=summary
            result['threshold']=0.25
            effect=summary['relative_error_reduction']
            result['point_threshold_met']=effect>=result['threshold'] if effect is not None else None
            result['late_disclosure']=paired_points([gold[i] for i in private['late_disclosure_ids']],decisions,mapping)
            result['late_disclosure']['decision_ids']=private['late_disclosure_ids']
            result['by_book']={b:paired_points([g for g in rows if g['book']==b],decisions,mapping)
                               for b in sorted({g['book'] for g in rows})}
            clusters={(g['scene'],person) for g in rows for person in g['referents']}
            result['by_character_and_scene']={s+'|'+p:paired_points([g for g in rows if g['scene']==s and p in g['referents']],decisions,mapping)
                                              for s,p in sorted(clusters)}
            result['without_each_scene_grouped']=result['without_each_scene']
            result['without_each_scene']={s:paired_points([g for g in rows if g['scene']!=s],decisions,mapping)['relative_error_reduction']
                                         for s in mapping}
        result['diagnostics'] = private['diagnostics']
        result['release_gate']='Requires editorial interpretation of effect, hard cases, denominators, meaning and style.'
    with destination.open('x',encoding='utf-8') as out:
        json.dump(result,out,ensure_ascii=False,indent=2)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='operation',required=True)
    pack=sub.add_parser('packet')
    for name in ('frozen','baseline','candidate','destination'):pack.add_argument(name,type=Path)
    report=sub.add_parser('compare');report.add_argument('packet_dir',type=Path);report.add_argument('destination',type=Path);report.add_argument('--adjudication',type=Path)
    a=parser.parse_args()
    if a.operation=='packet':packet(a.frozen,a.baseline,a.candidate,a.destination)
    else:compare(a.packet_dir,a.destination,a.adjudication)
