"""Frontier glossary-verification credentials, without glossary web search or automatic HTTP retries."""
import json
import requests
from flask import jsonify, request
import character_store as store
import character_verification as verify
import character_prepare as prep
from frontier_glossary import PROVIDERS, _api_key, _model_id, FrontierGlossaryError
import frontier_review
from translation_api import build_translation_api_config, call_model_api, TranslationAPIError

FIELDS=('id','action','name','target','value','proof','reason')
SCHEMA={'type':'object','additionalProperties':False,'required':['decisions'],'properties':{
    'decisions':{'type':'array','items':{'type':'object','additionalProperties':False,'required':list(FIELDS),
        'properties':{k:({'type':'string','enum':list(verify.OPS)} if k=='action' else {'type':'string'}) for k in FIELDS}}}}}


def profile(body):
    provider=body.get('provider')
    if provider not in PROVIDERS:
        raise store.CharacterError('provider')
    try:
        model=_model_id(provider,store.clean(body.get('model') or '',180))
    except FrontierGlossaryError:
        raise store.CharacterError('provider') from None
    fmt=body.get('apiFormat','responses') if provider=='custom' else 'responses' if provider=='openai' else provider
    return dict(provider=provider,model=model,format=fmt,
                endpoint_hash=store.digest(body.get('baseUrl')) if provider=='custom' else '')


def provider(body,key_lookup):
    p=profile(body)
    if body.get('confirmExternal') is not True:
        raise store.CharacterError('confirm_external',409)
    role=p['provider']
    key=key_lookup(store.clean(body.get('apiKey') or '',4096),'frontier:'+role,body.get('baseUrl'),body.get('apiFormat','responses'))
    # Environment keys have no endpoint binding. Only use that legacy fallback for a fixed provider URL.
    if not key and role!='custom':
        try:
            key=_api_key(role,'')
        except FrontierGlossaryError:
            raise store.CharacterError('auth') from None
    if not key:
        raise store.CharacterError('auth')
    if role in ('openai','custom'):
        try:
            config=build_translation_api_config(base_url='https://api.openai.com/v1' if role=='openai' else body.get('baseUrl'),
                                                model=p['model'],api_key=key,api_format=p['format'])
        except (TranslationAPIError,AttributeError,TypeError):
            raise store.CharacterError('provider') from None
        def generate(prompt):
            text,usage=call_model_api(config,prompt,schema=SCHEMA,schema_name='character_verification',
                                      single_attempt=True,reported_usage_only=True)
            return text,usage or {}
    else:
        def generate(prompt):
            usage={}
            class SingleRequest:
                def post(self,url,**kwargs):
                    try:
                        response=requests.post(url,**kwargs)
                    except requests.RequestException as exc:
                        raise store.CharacterError(prep.failure_reason(exc),502) from None
                    if not 200<=response.status_code<300:
                        response.close()
                        raise store.CharacterError('auth' if response.status_code in (401,403) else 'api_error',502)
                    data=response.json()
                    tokens=data.get('usage') or data.get('usageMetadata') or {}
                    usage.update(input_tokens=tokens.get('input_tokens',tokens.get('promptTokenCount')),
                                 output_tokens=tokens.get('output_tokens',tokens.get('candidatesTokenCount')))
                    return response
            fn=frontier_review._anthropic if role=='anthropic' else frontier_review._google
            return fn(prompt,key,p['model'],SingleRequest()),usage
    return p,generate


def routes(api,db_path,key_lookup,shutdown):
    base='/books/<book_id>/preparation/verification'
    def payload():
        data=request.get_json(silent=True)
        if not isinstance(data,dict):
            raise store.CharacterError('invalid')
        return data

    @api.post(base+'/preview')
    def verification_preview(book_id):
        data=payload()
        p=profile(data)
        with store.connection(db_path()) as conn:
            conn.execute('BEGIN')
            plan=verify.plan(conn,book_id,request.args.get('shared'),data.get('only'))
            old=verify.latest(conn,book_id,plan['collection'])
            sig=store.digest([plan['stamp'],plan['packets'],p])
            done=0
            if old and old['signature']==sig and old['state'] not in ('undone','completed'):
                done=conn.execute("SELECT COUNT(*) FROM character_verify_packets WHERE run=? AND state IN ('received','accepted')",(old['id'],)).fetchone()[0]
            prev=verify.progress(conn,db_path(),old)
            return jsonify(stamp=sig,collection=plan['collection'],count=plan['count'],disputes=plan['disputes'],
                           requests=len(plan['packets'])-done,provider=p['provider'],model=p['model'],
                           retry=old['id'] if prev and prev['uncertain'] else None)

    @api.get(base+'/<run>/report')
    def verification_report(book_id,run):
        with store.connection(db_path()) as conn:
            _,cid,_=prep.find(conn,book_id,request.args.get('shared'))
            row=conn.execute('SELECT report FROM character_verifications WHERE book=? AND collection=? AND id=?',
                             (book_id,cid,run)).fetchone()
            if not row or not row[0]:
                raise store.CharacterError('missing',404)
            return jsonify(json.loads(row[0]))

    @api.post(base+'/start')
    def verification_start(book_id):
        data=payload()
        p,generate=provider(data,key_lookup)
        return jsonify(job=verify.start(db_path(),book_id,request.args.get('shared'),data,p,generate,shutdown))

    @api.post(base+'/pause')
    def verification_pause(book_id):
        data=payload()
        with store.connection(db_path()) as conn:
            _,cid,_=prep.find(conn,book_id,request.args.get('shared'))
            run=verify.latest(conn,book_id,cid)
            if not run or run['id']!=data.get('job') or cid!=data.get('collection'):
                raise store.CharacterError('stale',409)
            conn.execute("UPDATE character_verifications SET state='pausing' WHERE id=? AND state='running'",(run['id'],))
        return jsonify(ok=True)

    @api.post(base+'/undo')
    def verification_undo(book_id):
        with store.connection(db_path()) as conn:
            verify.undo(conn,book_id,request.args.get('shared'),payload().get('job'))
        return jsonify(ok=True)
