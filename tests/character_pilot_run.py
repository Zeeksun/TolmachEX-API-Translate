"""Run one arm of the manual-card pilot. No remote providers or automatic extraction."""
import argparse
from contextlib import closing, ExitStack
import hashlib
import io
import json
import os
import re
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

from character_pilot_review import V2_SHA256, check, checksum, entries, frozen_file, project_card, project_term, read, write
from character_pilot_wire import audit_request, audit_external_request


BASELINE_SOURCE = '8a0c3c7344963cbfe262aa0ce21d31f2a429d66636c2d5f1b896e96fd1b02035'


def source_digest(checkout):
    src = checkout / 'src'
    files = sorted([*src.glob('*.py'), *(src / 'prompts').rglob('*.md')],
                   key=lambda p: p.relative_to(checkout).as_posix().casefold())
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(checkout).as_posix().encode() + b'\0')
        digest.update(path.read_bytes().replace(b'\r\n', b'\n') + b'\0')
    return digest.hexdigest()


def prepare_books(archive, directory):
    from epub_io import build_epub_from_chapters, extract_epub_book
    bundle,_=entries(archive)
    directory.mkdir(exist_ok=False,parents=True)
    records={}
    for bid,b in bundle['books'].items():
        chapters=[bundle['scenes'][s]['text'] for s in b['scenes']]
        path=directory/(bid+'.epub')
        path.write_bytes(build_epub_from_chapters(chapters,bid,'TolmachEX pilot'))
        check(extract_epub_book(str(path))[0]==chapters,'EPUB changes chapter text '+bid)
        records[bid]={'sha256':checksum(path.read_bytes()),'chapters':[checksum(t.encode()) for t in chapters]}
    write(directory/'manifest.json',{'archive':bundle['archive'],'books':records})


def checkpoint(path, result):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as pending:
        temporary = Path(pending.name)
        try:
            pending.write(json.dumps(result, ensure_ascii=False).encode())
            pending.flush()
            os.fsync(pending.fileno())
        except BaseException:
            pending.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def restore_checkpoint(path, expected, scenes_by_book):
    saved = read(path)
    check(all(saved.get(k) == v for k,v in expected.items() if k not in ('books','scenes')),
          'Model, code, options or approved input changed since the checkpoint')
    check(saved['books'].keys() <= scenes_by_book.keys(), 'Unknown checkpoint book')
    scenes = {sid for bid in saved['books'] for sid in scenes_by_book[bid]}
    check(set(saved['scenes']) == scenes, 'Incomplete committed book')
    return saved


def run(args, cleanup, exchange=None):
    # Set cwd and all runtime roots before importing Flask or TolmachEX.
    from urllib.parse import urlparse
    directory=args.destination.resolve()
    books_dir=args.books.resolve(); frozen=args.frozen.resolve() if args.frozen else None
    code=args.checkout.resolve(); sys.path.insert(0,str(code/'src'))
    source = source_digest(code)
    check((source == BASELINE_SOURCE) == (args.arm == 'baseline'), 'Wrong checkout for the selected arm')
    manifest=read(books_dir/'manifest.json')
    check(not args.audit_corpus or args.rehearse,'Draft projection is for offline inspection only')
    audit_enabled=manifest['archive']==V2_SHA256
    fixture = args.external_fixture
    if exchange is not None:
        check(not args.rehearse and fixture == 'responses' and args.model == 'gpt-6-luna'
              and audit_enabled and not args.resume and not args.replay and not args.audit_corpus,
              'Invalid single-run external settings')
    elif fixture:
        check(args.rehearse and audit_enabled and not args.audit_corpus and not args.resume,
              'External preflight requires a fresh offline run of approved v2')
        check(args.replay, 'Recorded translations are required for representative previous paragraphs')
        replay = read(args.replay)
        check(replay['arm'] == args.arm and not replay['rehearsal'] and replay['corpus'] == manifest
              and replay['source_sha256'] == source and len(replay['scenes']) == 40, 'Unexpected replay')
    if not args.rehearse or fixture:
        check(frozen is not None,'Approved input manifest required')
        frozen_manifest=read(frozen/'manifest.json')
        check(frozen_manifest['archive']==manifest['archive'],'Corpus mismatch')
        if fixture and exchange is None:
            check(replay['frozen_sha256'] == checksum((frozen/'manifest.json').read_bytes()), 'Approval mismatch')
        inputs=frozen_file(frozen, frozen_manifest, 'runtime/books.json')
        manual=frozen_file(frozen, frozen_manifest, 'runtime/manual-cards.json') if args.arm=='cards' else {}
    elif args.audit_corpus:
        check(frozen is None,'Draft inspection must not consume human approvals')
        audit_bundle,_=entries(args.audit_corpus)
        check(audit_bundle['archive']==manifest['archive']==V2_SHA256,'Wrong K-1 corpus')
        inputs={};manual={}
        for bid,book in audit_bundle['books'].items():
            texts=[audit_bundle['scenes'][sid]['text'] for sid in book['scenes']]
            rows=[r for r in audit_bundle['rows'] if r['book']==bid]
            inputs[bid]={'genre':book['genre'],'scenes':[{s:t} for s,t in zip(book['scenes'],texts,strict=True)],
                         'terms':[project_term(r['proposal']) for r in rows if r['kind']=='term']}
            manual[bid]=[project_card(r['proposal'],texts) for r in rows if r['kind']=='card'] if args.arm=='cards' else []
    else:
        check(manifest['archive'] != V2_SHA256,'Pass --audit-corpus for a v2 rehearsal')
        check(frozen is None,'A rehearsal must not consume approved inputs')
        inputs={bid:{'genre':'fiction','terms':[]} for bid in manifest['books']}
        manual={bid:[{'name':'Fixture person','facts':{},'aliases':[],'evidence':[]}] for bid in inputs}
    if args.resume:
        check(directory.is_dir(), 'Missing previous run directory')
    else:
        directory.mkdir(exist_ok=False, parents=True)
    from glossary_progress import GlossaryProgress
    guard = GlossaryProgress(directory/'pilot.db', 'pilot', '', 0)
    guard.claim()
    cleanup.callback(guard.release)
    check(not (directory/'result.json').exists(), 'This arm already completed')
    attempt = Path(tempfile.mkdtemp(dir=directory, prefix='attempt-'))
    os.chdir(attempt)
    for var,folder in [('TOLMACH_PORTABLE_DATA','data'),('TOLMACH_LOG_DIR','logs'),('TOLMACH_PORTABLE_CONFIG','config')]:
        p=attempt/folder;p.mkdir();os.environ[var]=str(p)
    import requests
    import translator
    from epub_io import extract_epub_book
    client=translator.app.test_client(); original_request=requests.Session.request; actual_send=requests.Session.send
    calls=[];audit_log=[];previous='';wire_failure=[]
    def prepare_request(session,method,url,**kwargs):
        session.trust_env=False;kwargs['allow_redirects']=False
        if urlparse(url).path=='/api/generate':
            kwargs['json']['options']['seed']=args.seed
        return original_request(session,method,url,**kwargs)
    def transport(session,request,**kwargs):
        nonlocal previous
        url=request.url;u=urlparse(url)
        if fixture:
            path = '/v1/responses' if fixture == 'responses' else '/v1/chat/completions'
            check(url == 'https://fixture.invalid'+path and request.method == 'POST'
                  and not kwargs.get('proxies'), 'Unexpected external preflight transport')
            n = len(calls)
            sid = scenes[n]
            data = json.loads(request.body)
            audit_log.append(audit_external_request(request.body, protocol=fixture, model=args.model, scene=sid,
                             source=chapters[n], previous=previous, genre=book['genre'], terms=book['terms'],
                             cards=manual.get(bid, [])))
            usage = {'input_tokens':None, 'output_tokens':None}
            if exchange is None:
                previous = replay['scenes'][sid]
            else:
                exchange.send((sid, request.body))
                previous, usage = exchange.recv()
                check(isinstance(previous, str) and previous.strip(), 'Run halted by the secure transport')
            body = ({'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':previous}]}]}
                    if fixture == 'responses' else {'choices':[{'message':{'content':previous},'finish_reason':'stop'}]})
            if exchange is not None:
                body['usage'] = usage
                for term in book['terms']:
                    if term['mode'] == 'exact':
                        previous = re.sub(r'(?<!\w)'+re.escape(term['source'])+r'(?!\w)', lambda _:term['target'],
                                          previous, flags=re.I)
            calls.append({'payload':data,'http':200,**usage})
            response = requests.Response()
            response.status_code = 200
            response._content = json.dumps(body).encode()
            response._content_consumed = True
            return response
        check((u.scheme,u.hostname,u.port)==('http','localhost',11434) and u.path in ('/api/tags','/api/generate','/api/show'),'Unexpected service '+url)
        check(not u.query and not u.fragment and not kwargs.get('proxies'),'Unexpected transport parameters')
        check(request.method==('GET' if u.path=='/api/tags' else 'POST'),'Unexpected transport method')
        if u.path=='/api/generate':
            payload=json.loads(request.body)
            if audit_enabled:
                try:
                    n=len(calls)
                    audit_log.append(audit_request(request.body,model=args.model,seed=args.seed,scene=scenes[n],
                                     source=chapters[n],previous=previous,genre=book['genre'],terms=book['terms'],
                                     cards=manual.get(bid,[]) if args.arm=='cards' else []))
                except (ValueError,TypeError,KeyError,IndexError) as exc:
                    wire_failure.append(str(exc))
                    raise
        elif u.path=='/api/show':
            check(json.loads(request.body)=={'model':args.model},'Unexpected model lookup fields')
        else:
            check(not request.body,'Unexpected model list payload')
        before=time.monotonic()
        if args.rehearse:
            result=requests.Response();result.status_code=200
            body=({'models':[{'name':args.model,'digest':'fixture'}]} if u.path=='/api/tags' else
                  {'response':'Техническая проверка маршрута.','done':True,'prompt_eval_count':0,'eval_count':0})
            result._content=json.dumps(body).encode();result._content_consumed=True
        else:
            result=actual_send(session,request,**kwargs)
        if u.path=='/api/generate':
            body=result.json() if result.ok else {}
            if not args.rehearse:
                check(body.get('done') is True and body.get('done_reason') != 'length'
                      and body.get('response','').strip() and all(type(body.get(k)) is int and body[k] > 0
                      for k in ('prompt_eval_count','eval_count')), 'Incomplete Ollama reply or missing token counts')
            if audit_enabled and result.ok:
                previous=translator.BookTranslator._ollama_response_text(body) or ''
                for t in book['terms']:
                    if t['mode']=='exact':
                        previous=re.sub(r'(?<!\w)'+re.escape(t['source'])+r'(?!\w)',lambda _:t['target'],previous,flags=re.I)
            calls.append({'payload':payload,'http':result.status_code,'seconds':round(time.monotonic()-before,3),
                          'input_tokens':body.get('prompt_eval_count'),'output_tokens':body.get('eval_count')})
        return result
    requests.Session.request=prepare_request
    requests.Session.send=transport
    if fixture:
        model = {'name':args.model, 'digest':('external-model-id:' + args.model if exchange is not None else 'offline-external-'+fixture)}
    else:
        tags=requests.get('http://localhost:11434/api/tags',timeout=10).json()['models']
        model=next((m for m in tags if m['name']==args.model),None)
    check(model and model.get('digest') and not args.model.endswith(':cloud'),'Choose an installed local model')
    if not args.rehearse and not fixture:
        info=requests.post('http://localhost:11434/api/show',json={'model':args.model},timeout=30)
        info.raise_for_status()
        check(not info.json().get('remote_model') and not info.json().get('remote_host'),'Cloud models excluded')
    glossary_payloads={k:v['terms'] for k,v in inputs.items()}
    result={'protocol':3,'seed':args.seed,'source_sha256':source,'runner_sha256':checksum(Path(__file__).read_bytes()),'wire_sha256':checksum(Path(__file__).with_name('character_pilot_wire.py').read_bytes()) if audit_enabled else None,
            'frozen_sha256':None if args.rehearse else checksum((frozen/'manifest.json').read_bytes()),'rehearsal':args.rehearse,'arm':args.arm,'model':args.model,'model_digest':model['digest'],
            'corpus':manifest,'glossaries_sha256':checksum(json.dumps(glossary_payloads,sort_keys=True).encode()),
            'input_hash':None if args.rehearse else frozen_manifest['approvals_sha256'],'scenes':{},'books':{}}
    if fixture:
        result.update(seed=None, provider='BasisWeb' if exchange is not None else 'fixture',
                      api_format=fixture, reasoning_effort='low', model_digest_kind='requested-id' if exchange is not None else 'fixture')
    scenes_by_book = {
        bid: (['S'+str(4*(int(bid[1:])-1)+i).zfill(2) for i in range(1,5)] if args.rehearse
              else [next(iter(scene)) for scene in book['scenes']]) for bid,book in inputs.items()}
    partial = directory / 'partial.json'
    if args.resume and partial.is_file():
        result = restore_checkpoint(partial, result, scenes_by_book)
    else:
        checkpoint(partial, result)
    def ok(response):
        check(response.status_code==200,'Application response '+str(response.status_code)+' '+str(response.json)[:250])
        return response.json
    for bid,book in inputs.items():
        path=books_dir/(bid+'.epub');raw=path.read_bytes()
        check(checksum(raw)==manifest['books'][bid]['sha256'],'Changed EPUB')
        chapters=extract_epub_book(str(path))[0]
        check([checksum(t.encode()) for t in chapters]==manifest['books'][bid]['chapters'],'Changed chapters')
        if bid in result['books']:
            continue
        if not args.rehearse or audit_enabled:
            check([next(iter(s.values())) for s in book['scenes']]==chapters,'Mismatch with approved text')
        scenes = scenes_by_book[bid]
        scope='Pilot '+bid
        pair={'sourceLanguage':'en','targetLanguage':'ru'}
        # A fresh memoization store per mini-book and arm.
        translator.cache=translator.TranslationCache(str(attempt/(bid+'-cache.db')))
        created=ok(client.post('/api/glossary-manager/create',json={**pair,'name':scope}))
        if book['terms']:
            ok(client.post('/api/glossary-manager/save',json={**pair,'name':scope,'revision':created['revision'],'entries':book['terms']}))
        def form():
            return {**pair,'file':(io.BytesIO(raw),bid+'.epub'),'model':args.model,'genre':book['genre'],'glossary':'','sharedGlossary':scope}
        canon=ok(client.post('/shared-terminology-preview',data=form()))
        fields=form();fields['sharedTerminologyReview']=canon['review']
        if fixture:
            fields.update(translationBackend='openai_compatible', translationApiBaseUrl='https://fixture.invalid/v1',
                          translationApiKey='offline-sentinel', translationApiModel=args.model,
                          translationApiFormat=fixture, translationApiReasoningEffort='low')
        card_names = {}
        if args.arm=='cards':
            book_id=ok(client.post('/api/characters/books',data=form()))['id']
            rev=0
            for card in manual[bid]:
                data=ok(client.post('/api/characters/books/'+book_id+'/create',json={'revision':rev,'card':card}))
                card_names[data['id']] = card['name']
                rev=data['revision']
                preview='/api/characters/books/'+book_id+'/sync/'
                proposed=ok(client.post(preview+'preview',query_string={'shared':scope},json={'id':data['id']}))
                ok(client.post(preview+'apply',query_string={'shared':scope},json={'id':data['id'],'confirmation':proposed['confirmation']}))
            token=ok(client.get('/api/characters/selection',query_string={**pair,'fingerprint':checksum(raw),'shared':scope}))
            fields.update(useCharacters='true',characterSelection=token['token'])
        calls.clear();audit_log.clear();previous='';before=time.monotonic()
        response=client.post('/translate',data=fields)
        check(response.status_code==200,'Translation start failed')
        stream=[json.loads(line[6:]) for line in response.get_data(as_text=True).splitlines() if line.startswith('data: ')]
        check(not wire_failure,'K-1: '+str(wire_failure))
        check(stream and stream[-1].get('status')=='stage1_completed' and not any(e.get('warning') or e.get('error') for e in stream),'Incomplete or fallback translation '+bid)
        job=stream[0]['translation_id']
        with closing(sqlite3.connect(translator.DB_PATH)) as conn:
            chunks,drafts,mapping=map(json.loads,conn.execute('SELECT original_chunks,draft_chunks,chunk_chapter_map FROM translations WHERE id=?',(job,)).fetchone())
            check(len(chunks)==len(drafts)==len(mapping)==len(calls),'Incomplete translation or unexpected cache hit')
            check(all(0<=idx<len(scenes) for idx in mapping) and set(mapping)==set(range(len(scenes))),'Lost scene')
            for n,s in enumerate(scenes):
                result['scenes'][s]='\n\n'.join(t for t,idx in zip(drafts,mapping) if idx==n)
            result['books'][bid]={'source_chunks':chunks,'map':mapping,'canon_sha256':checksum(canon['glossary'].encode()),
                                  'calls':list(calls),'seconds':round(time.monotonic()-before,3)}
            if audit_enabled:
                check(chunks==chapters and mapping==list(range(len(chapters))) and len(audit_log)==len(chapters),'Unexpected pilot chunk boundaries')
                result['books'][bid]['wire_audit']=list(audit_log)
            if args.arm == 'cards':
                refs = conn.execute('SELECT chunk_index, context FROM character_chunk_context WHERE translation_id=? ORDER BY chunk_index', (job,)).fetchall()
                check([i for i, _ in refs] == list(range(len(chunks))), 'Incomplete character usage log')
                result['books'][bid]['character_usage'] = [
                    {'scene':scenes[mapping[i]], 'facts':json.loads(context)} for i, context in refs]
                result['books'][bid]['card_names'] = card_names
        # Stage 3 measures the primary translation. Complete both jobs identically with skip.
        end=list(translator.BookTranslator(model_name=args.model).translate_stage2(job,'en','ru',mode='skip'))
        with closing(sqlite3.connect(translator.DB_PATH)) as conn:
            status,final=conn.execute('SELECT status,final_chunks FROM translations WHERE id=?',(job,)).fetchone()
        check(end and status=='completed' and json.loads(final)==drafts,'Skip changed the primary draft')
        checkpoint(partial, result)
    check(len(result['scenes'])==40,'Incomplete arm')
    checkpoint(directory/'result.json',result)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='operation',required=True)
    prep=sub.add_parser('books');prep.add_argument('archive',type=Path);prep.add_argument('destination',type=Path)
    arm=sub.add_parser('run');arm.add_argument('checkout',type=Path);arm.add_argument('books',type=Path)
    arm.add_argument('arm',choices=('baseline','cards'));arm.add_argument('destination',type=Path)
    arm.add_argument('--frozen',type=Path);arm.add_argument('--rehearse',action='store_true');arm.add_argument('--model',required=True)
    arm.add_argument('--audit-corpus',type=Path,help='Inspect draft v2 inputs on a mocked transport only')
    arm.add_argument('--external-fixture', choices=('chat_completions','responses'), help='Inspect external bodies entirely offline')
    arm.add_argument('--replay', type=Path, help='Completed local arm used only to simulate returned translations')
    arm.add_argument('--seed',type=int,default=1739)
    arm.add_argument('--resume',action='store_true',help='Resume from the last completed mini-book')
    args=parser.parse_args()
    if args.operation=='books':
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'));prepare_books(args.archive,args.destination)
    else:
        with ExitStack() as cleanup:
            run(args, cleanup)
