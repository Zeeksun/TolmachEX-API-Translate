"""Independent allowlist for the two stage-3 Ollama request formats (before send)."""
import hashlib
import json
import re

from character_pilot_review import AGREEMENT, check

HEADER = 'Character references for agreement. Preserve the visible designation and the speaker’s wording. Do not reveal identities.'
STYLE = ('- Preserve formatting (paragraphs, line breaks)\n'
         '- Adapt idioms and cultural references for target audience\n'
         '- Maintain tone and emotional coloring of original')
MODE = {'exact': 'use this target form exactly',
        'inflectable': 'use this lexical choice; grammatical inflection is allowed',
        'preferred': 'prefer this translation when it fits the context'}
HIDDEN = {'S05': ('Mara', 'Venn', 'Мара', 'Венн'), 'S06': ('Mara', 'Venn', 'Мара', 'Венн'),
          'S29': ('Lysa', 'Thorn', 'Лиса', 'Торн'), 'S30': ('Lysa', 'Thorn', 'Лиса', 'Торн')}


def _envelope(gemma, source, genre, previous):
    if gemma:
        prefix = ('You are a professional English (en) to Russian (ru) translator. Your goal is to accurately convey '
                  'the meaning and nuances of the original English text while adhering to Russian grammar, vocabulary, '
                  'and cultural sensitivities.\nProduce only the Russian translation, without any additional explanations '
                  'or commentary.\n\nCONTEXT:\n- Document type: '+genre+'\n'+STYLE)
        if previous:
            prefix+='\n\nPrevious translated paragraph (context only — do not repeat it in your answer):\n'+previous
        return prefix, '\n\nPlease translate the following English text into Russian:\n\n\n'+source
    prefix='You are a professional translator. Translate from English to Russian.\n\nCONTEXT:\n- Document type: '+genre+'\n'+STYLE+'\n'
    if previous:
        prefix+='\n\nPrevious translated paragraph:\n'+previous
    return prefix+'\n','\n\nTEXT TO TRANSLATE:\n'+source+'\n\nReturn ONLY the translation without comments.'


def audit_request(body, *, model, seed, scene, source, previous, genre, terms, cards):
    """Compare every field of the serialized request, including the complete prompt."""
    p=json.loads(body)
    gemma='translategemma' in model.lower()
    options={'temperature':0.3 if gemma else 0.6,'num_ctx':8192,'seed':seed}
    if gemma:
        options.update(top_k=64,top_p=0.95,stop=['<end_of_turn>'])
    check({k:v for k,v in p.items() if k!='prompt'}==
          {'model':model,'options':options,'stream':False,'think':'low' if 'gpt-oss' in model.lower() else False},
          'Unexpected model parameters at '+scene)
    return _audit_prompt(body, p['prompt'], gemma, scene, source, previous, genre, terms, cards)


def audit_external_request(body, *, protocol, model, scene, source, previous, genre, terms, cards):
    """Check all serialized external request fields, including the mandatory Low setting."""
    data = json.loads(body)
    if protocol == 'responses':
        prompt = data.pop('input')
        expected = {'model':model, 'max_output_tokens':8192, 'reasoning':{'effort':'low'}}
    elif protocol == 'chat_completions':
        messages = data.pop('messages')
        check(len(messages) == 1 and set(messages[0]) == {'role','content'} and messages[0]['role'] == 'user',
              'Unexpected external messages at '+scene)
        prompt = messages[0]['content']
        expected = {'model':model, 'max_completion_tokens':8192, 'reasoning_effort':'low'}
    else:
        raise ValueError('Unknown external protocol')
    check(data == expected, 'Unexpected external parameters at '+scene)
    return _audit_prompt(body, prompt, False, scene, source, previous, genre, terms, cards)


def _audit_prompt(body, prompt, gemma, scene, source, previous, genre, terms, cards):
    prefix,suffix=_envelope(gemma,source,genre,previous)
    check(prompt.startswith(prefix) and prompt.endswith(suffix),'Unexpected source, history or instructions at '+scene)
    middle=prompt[len(prefix):len(prompt)-len(suffix)]
    for name in HIDDEN.get(scene,()):
        check(not re.search(r'(?<!\w)'+re.escape(name)+r'(?!\w)',prompt,re.I),'Premature name at '+scene)
    expected=[]
    for term in terms:
        if term['source'].casefold() in source.casefold():
            check(not term.get('note'),'Pilot terms cannot carry notes')
            expected.append('- "{}" => "{}" ({})'.format(term['source'],term['target'],MODE[term['mode']]))
    context=''
    if expected:
        # Order is immaterial to eligibility. The complete block must otherwise match exactly.
        canonical='VERIFIED TERMINOLOGY FOR THIS PASS:\n'+'\n'.join(sorted(expected,key=middle.find))
        context='\n\n'+canonical+'\nThese constraints apply regardless of the source and target languages.'
    hints=[]
    if HEADER in middle:
        owners={}
        for i,card in enumerate(cards):
            for form in (card['name'],*card['aliases']):
                owners.setdefault(form.casefold(),set()).add(i)
        seen=set()
        for line in middle.split(HEADER+'\n',1)[-1].splitlines():
            row=json.loads(line)
            check(set(row)=={'mention','agreement'},'Unexpected character fields at '+scene)
            mention=row['mention']
            check(mention and re.search(r'(?<!\w)'+re.escape(mention)+r'(?!\w)',source) and
                  len(owners.get(mention.casefold(),set()))==1,'Unproven mention at '+scene)
            i,=owners[mention.casefold()]
            surface=mention.casefold()
            spellings=(cards[i]['name'],*cards[i]['aliases'])
            check(not (mention.isalpha() and mention.islower()) or
                  any(f.islower() and f.casefold()==surface for f in spellings),'Ungrounded lowercase mention at '+scene)
            check(surface not in seen and row['agreement'] in AGREEMENT.values() and
                  row['agreement']==cards[i]['facts']['agreement']['value'],'Invalid agreement at '+scene)
            seen.add(surface)
            hints.append(row)
        check(hints,'Empty character block')
        serialized='\n'.join(json.dumps(row,ensure_ascii=False,sort_keys=True,separators=(',',':')) for row in hints)
        context+=('\n\n' if context else '')+HEADER+'\n'+serialized
    if gemma:
        context='\n\n'+context.strip() if context else ''
    check(context==middle,'Unrecognized material in model request at '+scene)
    return {'scene':scene,'request_sha256':hashlib.sha256(body).hexdigest(),
            'terms':len(expected),'mentions':[r['mention'] for r in hints]}
