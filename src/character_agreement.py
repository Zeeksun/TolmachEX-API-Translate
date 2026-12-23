"""Optional local signals for Russian narrative attribution. Never edit the text."""
from collections import defaultdict
import json
import re

# Restrict the grammar to distinctive singular predicates, with a direct named
# subject. Inverted word order is much harder outside a reporting clause.
_SPEECH = r'(?:сказал|спросил|ответил|произнёс|произнес|проговорил|заметил|воскликнул|вскрикнул|крикнул|закричал|шепнул|прошептал|добавил|сообщил|доложил|отозвал(?:ся|ась)|пробормотал|приказал|возразил|повторил|уточнил|подтвердил|продолжил|пояснил|потребовал|предупредил|заявил)а?'
_DIRECT = r'(?:'+_SPEECH+r'|(?:кивнул|вздохнул|встал|согласил(?:ся|ась)|улыбнул(?:ся|ась)|усмехнул(?:ся|ась)|обернул(?:ся|ась)|повернул(?:ся|ась)|пробежал(?:ся|ась)|оглянул(?:ся|ась)|нахмурил(?:ся|ась)|остановил(?:ся|ась)|подош[её]л|подошла|посмотрел|покачал)а?)'
_RANK = r'(?:(?:младший |старший )?(?:лейтенант|капитан|майор|сержант|полковник|генерал|командир|адмирал|доктор|профессор|мистер|мисс|миссис|агент|коммандер)\s+)?'
_START = r'(?:^|[.!?…]\s+|[—–]\s+|[»”"]\s*)'
_ADV = r'(?:(?:тихо|громко|резко|сухо|спокойно|отрывисто|коротко|быстро|медленно|вдруг|снова|тут же)\s+)?'


def inspect(text, rules):
    if not rules:
        return []
    names='(?:'+'|'.join(re.escape(n) for n in sorted(rules,key=len,reverse=True))+')'
    subject=_RANK+'(?P<name>'+names+r')(?![\w-])'
    patterns=(_START+_ADV+'(?P<verb>'+_SPEECH+r')\s+'+subject+r'(?!\s+(?:и|или|вместе|(?-i:[А-ЯЁ][а-яё]+))\b)',
              _START+subject+r'\s+'+_ADV+'(?P<verb>'+_DIRECT+r')\b')
    result=[]
    for pattern in patterns:
        for m in re.finditer(pattern,text,re.I|re.M):
            name=m['name'].casefold()
            feminine=m['verb'].casefold().endswith(('а','ась'))
            if feminine!=rules[name]:
                result.append(dict(test='agreement',label=m[0].strip(),expected='feminine' if rules[name] else 'masculine',
                                   offset=m.start('verb')))
    return sorted(result,key=lambda item:item['offset'])


def rules_for(snapshot, refs):
    from character_prepare import AGREEMENT
    from character_identity import role, collective
    cards={c['id']:c for c in snapshot['cards']}
    known={v.casefold():k=='feminine' for k,label in [('masculine','мужской'),('feminine','женский')]
           for v in (AGREEMENT[k],k,label,label+' род')}
    mapped=defaultdict(set)
    for ref in refs:
        form=ref['forms'][0]
        term=snapshot['canonical'].get(form.casefold(),{})
        name=term.get('target','').strip()
        if not re.fullmatch(r'[А-ЯЁ][а-яё]+(?:[ -][А-ЯЁ][а-яё]+)*',name):
            continue
        fields={k:cards[i]['facts'][k]['value'] for i,k in ref['facts']}
        value=known.get(fields.get('agreement','').strip().casefold())
        if fields.get('number','singular')!='singular' or role(form) or collective(form) or term.get('note'):
            value=None
        mapped[name.casefold()].add((ref['character'],value))
    return {k:next(iter(v))[1] for k,v in mapped.items() if len(v)==1 and next(iter(v))[1] is not None}


def for_run(conn, job):
    row=conn.execute('SELECT snapshot FROM character_runs WHERE translation_id=?',(job,)).fetchone()
    if not row:
        return {}
    snapshot=json.loads(row[0])
    return {i:rules_for(snapshot,json.loads(raw)) for i,raw in conn.execute(
        'SELECT chunk_index,context FROM character_chunk_context WHERE translation_id=?',(job,))}
