"""Stage 1 context planning. No model calls, token counts are estimates."""
from dataclasses import dataclass
import re

import requests


# Exact public IDs only, from https://developers.openai.com/api/docs/models/
# A proxy can expose an identical ID with a different model or smaller limit.
OPENAI = dict.fromkeys(('gpt-6-luna','gpt-5.6','gpt-5.6-sol'),1050000)
for _window, _date, _names in (
    (128000,'2024-07-18','gpt-4o-mini'),
    (128000,'2024-11-20','gpt-4o'),
    (1047576,'2025-04-14','gpt-4.1 gpt-4.1-mini gpt-4.1-nano'),
    (200000,'2025-04-16','o3 o4-mini'),
    (400000,'2025-08-07','gpt-5 gpt-5-mini gpt-5-nano'),
    (400000,'2025-11-13','gpt-5.1'),
    (400000,'2025-12-11','gpt-5.2'),
    (1050000,'2026-03-05','gpt-5.4'),
    (400000,'2026-03-17','gpt-5.4-mini gpt-5.4-nano'),
    (1050000,'2026-04-23','gpt-5.5'),
):
    for _model in _names.split():
        OPENAI[_model] = OPENAI[_model+'-'+_date] = _window


@dataclass(frozen=True)
class Window:
    tokens: int
    origin: str


def override(value):
    if value in (None, '', 'auto'):
        return None
    if not re.fullmatch(r'[0-9]{4,7}',str(value)) or not 1024 <= int(value) <= 2000000:
        raise ValueError('Context window must be between 1024 and 2000000 tokens.')
    return int(value)


def _local(model):
    # /api/ps reports the loaded runner. /show reports Modelfile defaults and
    # a training ceiling, which must never be used as the requested allocation.
    root = 'http://localhost:11434/api/'
    try:
        response = requests.get(root+'ps',timeout=(1,2),allow_redirects=False)
        if response.status_code == 200:
            for item in response.json().get('models',[]):
                if (item.get('name') or item.get('model','')).removesuffix(':latest') == model.removesuffix(':latest'):
                    limit = item.get('context_length')
                    if type(limit) is int and limit>0:
                        return Window(limit,'ollama.ps')
    except (requests.RequestException,ValueError,TypeError,AttributeError):
        pass
    try:
        response = requests.post(root+'show',json={'model':model},timeout=(1,3),allow_redirects=False)
        if response.status_code == 200:
            data = response.json()
            config = re.search(r'(?m)^\s*num_ctx\s+(\d+)\s*$',data.get('parameters',''))
            info = data.get('model_info',{})
            ceiling = info.get(str(info.get('general.architecture'))+'.context_length')
            size = int(config[1]) if config and int(config[1]) else 4096
            if type(ceiling) is int and ceiling>0:
                size = min(size,ceiling)
            return Window(size,'ollama.model' if config else 'ollama.default')
    except (requests.RequestException,ValueError,TypeError,AttributeError):
        pass
    return Window(4096,'ollama.default')


def resolve(model, api=None, manual=None):
    requested = override(manual)
    if api is None:
        return Window(requested,'manual') if requested else _local(model)
    known = (OPENAI.get(model) if api.get('base_url','').lower().rstrip('/') == 'https://api.openai.com/v1'
             else None)
    if requested:
        return Window(min(requested,known or requested),'manual')
    # An operating assumption for unknown endpoints, not a provider guarantee.
    return Window(known,'openai') if known else Window(8192,'estimated')


def split(text):
    """Prefer paragraphs. Never split inside a sentence or synthesize punctuation."""
    for rule in (r'\n\s*\n',r'(?<=[.!?…])[\u201d»"]?\s+(?=[A-ZА-ЯЁ“«—"])'):
        cuts=[m.end() for m in re.finditer(rule,text) if text[:m.start()].strip() and text[m.end():].strip()
              and not re.search(r'\b(?:Mr|Mrs|Ms|Dr|Lt|Capt|Col|Gen|Prof|St|[A-Z])\.$',text[:m.start()])]
        if cuts:
            pos=min(cuts,key=lambda v:abs(len(text)-2*v))
            return text[:pos].strip(),text[pos:].strip()
    return None


class Insufficient(ValueError):
    pass


def estimate(text):
    """Approximation for the trace. The fit guard separately uses UTF-8 bytes."""
    return sum((len(word)+2)//3 if word.isascii() else (len(word.encode())+2)//3
               for word in re.findall(r'\s+|\w+|[^\w\s]',text))


def fit(window, text, previous, terms, hints, prompt, trace, compact=None):
    # Reserve translation space proportional to the source, plus message framing.
    # A byte per token is intentionally conservative for byte-based tokenizers.
    reserve=max(256,2*len(text.encode()))
    limit=window.tokens-reserve-96
    def measure(prev,block):
        return prompt(text,prev,'\n\n'.join(filter(None,(terms,block))))
    block=hints
    body=measure(previous,block)
    if len(body.encode())>limit and compact:
        shorter=compact()
        if len(shorter.encode())<len(block.encode()):
            block=shorter
            body=measure(previous,block)
    kept=previous
    if len(body.encode())>limit:
        # Keep the longest suffix starting at a natural boundary. Never discard
        # the whole prior scene just to fit a larger chunk.
        cuts = [m.end() for m in re.finditer(r'\n\s*\n|(?<=[.!?…»])\s+',previous) if m.end()<len(previous)]
        left,right=0,len(cuts)
        while left<right:
            mid=(left+right)//2
            if len(measure(previous[cuts[mid]:],block).encode())<=limit:
                right=mid
            else:
                left=mid+1
        if left==len(cuts):
            raise Insufficient(f'Insufficient context ({window.tokens} tokens). Increase the translation context window in Settings. No request sent.')
        kept=previous[cuts[left]:]
        # Three variable parts compete for space: this scene and its relevant
        # rules, the preceding prose, and the answer. Protect a share for
        # continuity when splitting can help. This is a floor, never a cap.
        share=max(0,window.tokens-96-len(prompt('','','').encode()))//3
        if len(kept.encode())<min(share,len(previous.encode())) and split(text):
            raise Insufficient('Split the scene to preserve the preceding translation.')
        body=measure(kept,block)
    used=len(block.encode())
    trace.update(window=window.tokens,windowSource=window.origin,estimatedInput=estimate(body),
                 inputBytes=len(body.encode()),outputReserve=reserve,previousRemoved=len(previous)-len(kept),
                 used=used,free=limit-len(body.encode())+used)
    return kept,block
