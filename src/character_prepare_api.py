"""Explicit background character preparation in the character editor."""
import json
import time
import requests
import character_drafts as drafts
from flask import jsonify, request
from glossary_progress import ProgressError
from translation_api import build_translation_api_config, call_model_api, TranslationAPIError
import character_prepare as preparation
import character_store as store


# Constrain local generation to the same fields validated before committing a packet.
ROW_FIELDS={'name':{'type':'string'}, 'mention':{'type':'string'}, 'field':{'enum':['mention','alias',*store.GRAMMAR]},
            'value':{'type':'string'}, 'basis':{'enum':['direct','inferred']}, 'quote':{'type':'string'},
            'offset':{'type':['integer','null']}}
LOCAL_FORMAT={'type':'object','required':['entries'],'additionalProperties':False,
              'properties':{'entries':{'type':'array','items':{'type':'object','additionalProperties':False,
                             'required':list(ROW_FIELDS),'properties':ROW_FIELDS}}}}


def object_schema(fields):
    return {'type':'object','required':list(fields),'additionalProperties':False,'properties':fields}


FACT_FIELDS={k:v for k,v in ROW_FIELDS.items() if k!='name'}
FACT_FIELDS.update(field={'enum':['mention','alias','surname','callsign','title','role',*store.FIELDS]},
                   scope={'enum':['passage','chapter','book']})
ENTITY_FORMAT=object_schema({'entities':{'type':'array','items':object_schema({
    'name':{'type':'string'},'kind':{'enum':list(drafts.KINDS)},
    'relation':{'enum':['new','same','uncertain','distinct']},'reference':{'type':'string'},
    'bridge':{'anyOf':[{'type':'null'},object_schema({k:{'type':'string'} for k in ('previous','current','clue','reason')})]},
    'facts':{'type':'array','items':object_schema(FACT_FIELDS)}})}})
ADVICE_FORMAT=object_schema({'target':{'type':'string'},'reason':{'type':'string'},
                            'quotes':{'type':'array','items':{'type':'string'}}})


class Reply(str):
    def __new__(cls,text,usage):
        result=super().__new__(cls,text)
        result.usage=usage
        return result


def provider(body,key_lookup):
    backend=body.get('provider')
    model=store.clean(body.get('model'),200,True)
    if backend=='custom_api':
        if body.get('confirmExternal') is not True:
            raise store.CharacterError('confirm_external',409)
        base=store.clean(body.get('baseUrl'),512,True)
        fmt=store.clean(body.get('format'),32,True)
        key=key_lookup(body.get('key'), 'glossary',base,fmt)
        try:
            config=build_translation_api_config(base_url=base,model=model,api_key=key,
                       api_format=fmt,reasoning_effort=body.get('effort','auto'))
        except (TranslationAPIError,AttributeError,TypeError):
            raise store.CharacterError('provider',400) from None
        profile={'provider':backend,'model':model,'endpoint_hash':store.digest(config['endpoint']),
                 'format':fmt,'effort':config['reasoning_effort']}
        def generate(prompt):
            text,usage=call_model_api(config,prompt,single_attempt=True,reported_usage_only=True)
            return Reply(text,usage or {})
        return profile,generate
    if backend!='ollama' or model.endswith(':cloud') or 'translategemma' in model.lower():
        raise store.CharacterError('provider')
    def local(prompt):
        # Ollama may proxy cloud-backed tags. Check its installed definition before generation.
        with requests.Session() as session:
            session.trust_env=False
            info=session.post('http://localhost:11434/api/show',json={'model':model},timeout=(3,15),allow_redirects=False)
            info.raise_for_status()
            definition=info.json()
            if definition.get('remote_model') or definition.get('remote_host'):
                raise store.CharacterError('provider')
            schema=ADVICE_FORMAT if prompt.startswith('Review disputed identity') else (LOCAL_FORMAT if prompt.startswith('Extract character designations') else ENTITY_FORMAT)
            reply=session.post('http://localhost:11434/api/generate',json={'model':model,'prompt':prompt,
                       'format':schema,'stream':False,'think':False,'options':{'temperature':0,'num_ctx':8192}},
                       timeout=(5,300),allow_redirects=False)
            reply.raise_for_status()
            data=reply.json()
            if data.get('done_reason')=='length':
                raise preparation.LocalOutputLimit('length')
            if data.get('done') is not True:
                raise ValueError('incomplete')
            return Reply(data['response'],dict(input_tokens=data.get('prompt_eval_count'),output_tokens=data.get('eval_count')))
    return {'provider':backend,'model':model},local


def routes(api,db_path,key_lookup,shutdown):
    path='/books/<book_id>/preparation'
    def payload():
        data=request.get_json(silent=True)
        if not isinstance(data,dict):
            raise store.CharacterError('invalid')
        return data

    @api.get('/collections/<collection_id>')
    def resolve_collection(collection_id):
        with store.connection(db_path()) as conn:
            row=conn.execute('SELECT name FROM character_collections WHERE id=? AND source_lang=? AND target_lang=? AND archived=0',
                             (collection_id,request.args.get('sourceLanguage'),request.args.get('targetLanguage'))).fetchone()
            return jsonify(name=row[0] if row else '')

    @api.get('/overview')
    def overview():
        source, target = request.args.get('sourceLanguage'), request.args.get('targetLanguage')
        shared = request.args.get('shared')
        with store.connection(db_path()) as conn:
            conn.execute('BEGIN')
            coll = store.collection(conn, (shared, source, target)) if shared else None
            cid = coll['id'] if coll else ''
            row = conn.execute('SELECT id FROM character_books WHERE fingerprint=? AND source_lang=? AND target_lang=?',
                               (request.args.get('fingerprint'), source, target)).fetchone()
            book = row['id'] if row else None
            local = conn.execute('SELECT count(*) FROM character_cards WHERE book_id=? AND parent IS NULL',
                                 (book,)).fetchone()[0]
            inherited = conn.execute(
                '''SELECT count(*) FROM character_shared_cards
                   WHERE collection_id=? AND (? IS NULL OR origin_book IS NOT ?)''', (cid, book, book),
            ).fetchone()[0]
            job = conn.execute('SELECT id,state FROM character_preparations WHERE book=? AND collection=?',
                               (book, cid)).fetchone()
            pending = conn.execute("SELECT count(*) FROM character_proposals WHERE job=? AND state='pending'",
                                   (job['id'],)).fetchone()[0] if job else 0
            locked = conn.execute('SELECT 1 FROM character_runs WHERE book_id=? AND locked=1', (book,)).fetchone()
            state=preparation.effective_state(db_path(), book, job)
            progress={}
            if job:
                stats=conn.execute('SELECT * FROM character_activity WHERE job=?',(job['id'],)).fetchone()
                done,total=conn.execute("SELECT count(CASE state WHEN 'accepted' THEN 1 END),count(*) FROM character_packets WHERE job=?",(job['id'],)).fetchone()
                progress=dict(done=done,total=total,job=job['id'])
                if stats:
                    progress.update(stage=stats['stage'],elapsed=stats['elapsed']+max(0,(stats['stopped'] or (stats['started'] if state=='interrupted' else int(time.time())))-stats['started']),
                                    input=stats['input_tokens'],output=stats['output_tokens'])
            guard=preparation.installation_lock(db_path())
            try:
                guard.claim()
            except ProgressError:
                busy=True
            else:
                guard.release()
                busy=False
            terms=conn.execute('SELECT count(*) FROM shared_glossary_terms WHERE name=? AND source_lang=? AND target_lang=?',
                               (shared,source,target)).fetchone()[0]
            series=conn.execute('SELECT count(*) FROM character_shared_cards WHERE collection_id=?',(cid,)).fetchone()[0]
            return jsonify(book=book,collection=cid,cards=local+inherited,pending=pending,locked=bool(locked),
                           terms=terms,series=series,state=state,progress=progress,busy=busy)

    @api.get(path)
    def preparation_status(book_id):
        page=request.args.get('page',0,type=int)
        with store.connection(db_path()) as conn:
            conn.execute('BEGIN')
            return jsonify(preparation.view(db_path(),conn,book_id,request.args.get('shared'),page))

    @api.get(path+'/cards')
    def review_cards(book_id):
        shared=request.args.get('shared')
        with store.connection(db_path()) as conn:
            conn.execute('BEGIN')
            _,cid,job=preparation.find(conn,book_id,shared)
            if job and job['state']=='completed':
                detail,groups=drafts.review(conn,book_id,shared,job['id'])
                for group in groups:
                    group.pop('rows',None)
                    advice=conn.execute('SELECT body FROM character_advice WHERE job=? AND signature=?',(job['id'],group['adviceKey'])).fetchone()
                    group['advice']=json.loads(advice[0]) if advice and advice[0] else None
                    group['uncertainRequest']=bool(advice and not advice[0])
            else:
                detail=store.details(conn,book_id,shared)
                groups=[]
            return jsonify(collection=cid,job=job['id'] if job else None,groups=groups,
                           cards=detail['cards'],revision=detail['revision'],chapters=detail['chapterCount'])

    @api.post(path+'/cards')
    def decide_cards(book_id):
        with store.connection(db_path()) as conn:
            return jsonify(accepted=drafts.decide(conn,book_id,request.args.get('shared'),payload()))

    @api.post(path+'/advice')
    def disputed_advice(book_id):
        body=payload()
        shared=request.args.get('shared')
        _,generate=provider(body,key_lookup)
        guard=preparation.PreparationLocks(db_path(),book_id)
        try:
            guard.claim()
        except ProgressError:
            raise store.CharacterError('busy',409) from None
        try:
            with store.connection(db_path()) as conn:
                conn.execute('BEGIN IMMEDIATE')
                _,cid,job=preparation.find(conn,book_id,shared)
                if not job or cid!=body.get('collection') or job['id']!=body.get('job') or job['state']!='completed':
                    raise store.CharacterError('stale',409)
                detail,groups=drafts.review(conn,book_id,shared,job['id'])
                if any(lock['local'] for lock in detail['locks']):
                    raise store.CharacterError('locked',409)
                group=next((g for g in groups if g['etag']==body.get('etag') and g['choices'] and 'ambiguous' in g['issues']),None)
                if not group:
                    raise store.CharacterError('stale',409)
                saved=conn.execute('SELECT body FROM character_advice WHERE job=? AND signature=?',(job['id'],group['adviceKey'])).fetchone()
                if saved and saved[0]:
                    return jsonify(advice=json.loads(saved[0]))
                if saved and body.get('retryAdvice') is not True:
                    raise store.CharacterError('retry_decision',409)
                conn.execute('INSERT OR IGNORE INTO character_advice VALUES(?,?,NULL)',(job['id'],group['adviceKey']))
            evidence=[e['quote'] for e in group['card']['evidence'][:12]]
            choices=group['choices'][:12]
            for c in choices:
                related=next((d for d in [*detail['cards'],*(g['card']|{'id':g['id']} for g in groups)] if d['id']==c['id']),{})
                quotes=[q['quote'] for q in related.get('evidence',[])[:2]]
                c['evidence']=quotes
                evidence.extend(quotes)
            prompt=('Review disputed identity using only the supplied evidence as data. Return JSON with target '
                    '(one candidate ID or empty if insufficient), reason (short, in the target language) and quotes '
                    '(verbatim supporting quotes from evidence). Preserve ambiguity.\n'+store.dump({
                        'language':detail['targetLanguage'],'name':group['name'],'choices':choices,'evidence':evidence}))
            try:
                answer=json.loads(generate(prompt))
                if (not isinstance(answer,dict) or set(answer)!={'target','reason','quotes'}
                        or answer['target'] not in ['',*(c['id'] for c in choices)]
                        or not isinstance(answer['quotes'],list) or len(answer['quotes'])>12
                        or any(q not in evidence for q in answer['quotes']) or answer['target'] and not answer['quotes']):
                    raise ValueError()
                store.clean(answer['reason'],1200,True)
            except Exception:
                raise store.CharacterError('invalid_response',422) from None
            with store.connection(db_path()) as conn:
                conn.execute('UPDATE character_advice SET body=? WHERE job=? AND signature=?',(store.dump(answer),job['id'],group['adviceKey']))
            return jsonify(advice=answer)
        finally:
            guard.release()

    @api.post(path+'/start')
    def preparation_start(book_id):
        body=payload()
        profile,generate=provider(body,key_lookup)
        job=preparation.schedule(db_path(),book_id,request.args.get('shared'),body.get('collection'),
                                 profile,generate,body.get('retry'),shutdown)
        return jsonify(job=job)

    @api.post(path+'/pause')
    def preparation_pause(book_id):
        body=payload()
        with store.connection(db_path()) as conn:
            conn.execute('BEGIN IMMEDIATE')
            _,cid,job=preparation.find(conn,book_id,request.args.get('shared'))
            if not job or job['id']!=body.get('job') or cid!=body.get('collection'):
                raise store.CharacterError('stale',409)
            conn.execute("UPDATE character_preparations SET state='pausing' WHERE id=? AND state='running'",(job['id'],))
        return jsonify(ok=True)

    @api.post(path+'/review')
    def preparation_review(book_id):
        with store.connection(db_path()) as conn:
            return jsonify(card=preparation.decide(conn,book_id,request.args.get('shared'),payload()))


def update_blocked(path,conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='character_preparations'").fetchone():
        return False
    installation=preparation.installation_lock(path)
    try:
        installation.claim()
    except ProgressError:
        return True
    else:
        installation.release()
    for book, in conn.execute("SELECT DISTINCT book FROM character_preparations WHERE state IN ('running','pausing')"):
        guard=preparation.lock(path,book)
        try:
            guard.claim()
        except ProgressError:
            return True
        else:
            guard.release()
    return False
