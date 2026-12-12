"""Explicit background character preparation in the character editor."""
import requests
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
            text,_=call_model_api(config,prompt,single_attempt=True)
            return text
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
            reply=session.post('http://localhost:11434/api/generate',json={'model':model,'prompt':prompt,
                       'format':LOCAL_FORMAT,'stream':False,'think':False,'options':{'temperature':0,'num_ctx':8192}},
                       timeout=(5,300),allow_redirects=False)
            reply.raise_for_status()
            data=reply.json()
            if data.get('done_reason')=='length':
                raise preparation.LocalOutputLimit('length')
            if data.get('done') is not True:
                raise ValueError('incomplete')
            return data['response']
    return {'provider':backend,'model':model},local


def routes(api,db_path,key_lookup,shutdown):
    path='/books/<book_id>/preparation'
    def payload():
        data=request.get_json(silent=True)
        if not isinstance(data,dict):
            raise store.CharacterError('invalid')
        return data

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
            return jsonify(book=book, collection=cid, cards=local+inherited, pending=pending, locked=bool(locked),
                           state=preparation.effective_state(db_path(), book, job))

    @api.get(path)
    def preparation_status(book_id):
        page=request.args.get('page',0,type=int)
        with store.connection(db_path()) as conn:
            conn.execute('BEGIN')
            return jsonify(preparation.view(db_path(),conn,book_id,request.args.get('shared'),page))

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
    for book, in conn.execute("SELECT DISTINCT book FROM character_preparations WHERE state IN ('running','pausing')"):
        guard=preparation.lock(path,book)
        try:
            guard.claim()
        except ProgressError:
            return True
        else:
            guard.release()
    return False
