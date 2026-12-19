"""Frontier glossary-verification credentials, without glossary web search or automatic HTTP retries."""
import json
import character_catalog as cast
import re
import time
import requests
from flask import jsonify, request
import character_store as store
import character_verification as verify
import character_prepare as prep
from frontier_glossary import VerificationClient, verification_effort, effort_rejected, PROVIDERS, _api_key, _model_id, FrontierGlossaryError
import frontier_review
from translation_api import build_translation_api_config, call_model_api, TranslationAPIError

def schema_object(fields):
    return dict(type='object',additionalProperties=False,required=list(fields),properties=fields)


STRING={'type':'string'}
PROOF={'type':'array','items':STRING}
ATTRIBUTION=dict(proof=PROOF,reason=STRING,support={'type':'string','enum':list(verify.protocol.SUPPORT)})
DECISION=schema_object(dict(id=STRING,action={'type':'string','enum':list(verify.OPS)},name=STRING,target=STRING,value=STRING,**ATTRIBUTION))
GRAMMAR=schema_object(dict(row=STRING,field={'type':'string','enum':['pronouns','number','agreement']},value=STRING,
                           scope={'type':'string','enum':['passage','chapter','book']},**ATTRIBUTION))
LINK=schema_object(dict(source=STRING,target=STRING,**ATTRIBUTION))
SCHEMA=schema_object(dict(decisions={'type':'array','items':DECISION},links={'type':'array','items':LINK},grammar={'type':'array','items':GRAMMAR}))


def profile(body):
    mode=body.get('mode','normal')
    if mode not in ('normal','unresolved','expanded') or (mode!='normal' and body.get('only') is not None):
        raise store.CharacterError('invalid')
    provider=body.get('provider')
    if provider=='ollama':
        model=store.clean(body.get('model') or '',180,True)
        if model.lower().endswith(':cloud') or 'translategemma' in model.lower():
            raise store.CharacterError('provider')
        return dict(provider=provider, model=model, format='ollama',endpoint_hash='',mode=mode)
    if provider not in PROVIDERS:
        raise store.CharacterError('provider')
    try:
        model=_model_id(provider,store.clean(body.get('model') or '',180))
    except FrontierGlossaryError:
        raise store.CharacterError('provider') from None
    fmt=body.get('apiFormat','responses') if provider=='custom' else 'responses' if provider=='openai' else provider
    try:
        effort=verification_effort(provider,model,body.get('reasoningEffort','auto'))
    except FrontierGlossaryError:
        raise store.CharacterError('reasoning_unsupported') from None
    return dict(provider=provider,model=model,format=fmt,effort=effort,mode=mode,
                endpoint_hash=store.digest(body.get('baseUrl')) if provider=='custom' else '')


def provider(body,key_lookup):
    p=profile(body)
    choice=str(body.get('timeoutSeconds','auto'))
    if choice not in ('auto','300','600','900'):
        raise store.CharacterError('invalid')
    timeout=(600 if p.get('effort')=='max' else 300) if choice=='auto' else int(choice)
    if p['provider']=='ollama':
        from character_prepare_api import provider as prepare_provider
        _,local=prepare_provider(p,None)
        def local_review(prompt):
            result=local(prompt)
            return str(result),result.usage
        return p,local_review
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
                                                model=p['model'],api_key=key,api_format=p['format'],reasoning_effort=p['effort'])
        except (TranslationAPIError,AttributeError,TypeError):
            raise store.CharacterError('provider') from None
        def generate(prompt):
            started=time.monotonic()
            extra={}
            def diagnostic(event,**metadata):
                if type(metadata.get('reasoning_tokens')) is int:
                    extra['reasoning_tokens']=metadata['reasoning_tokens']
                info={k:metadata[k] for k in ('http','request_id','input_tokens','output_tokens','reasoning_tokens','finish_reason','sent_reasoning','selected_reasoning') if metadata.get(k) is not None}
                prep.LOG.info('Character verification API %s provider=%s model=%s format=%s stage=%s elapsed_ms=%d %s',
                              prep.PACKET.get(),role,p['model'],p['format'],event,(time.monotonic()-started)*1000,store.dump(info))
            try:
                schema=(cast.REVIEW_BOOK if prompt.startswith('Review these proposed book identities') else
                        cast.REVIEW if prompt.startswith('Review these proposed') else SCHEMA)
                text,usage=call_model_api(config,prompt,schema=schema,schema_name='character_verification',
                                          diagnostic=diagnostic,single_attempt=True,reported_usage_only=True,capture_incomplete=True,
                                          read_timeout=timeout)
            except TranslationAPIError as exc:
                exc.usage={**(getattr(exc,'usage',{}) or {}),**extra}
                raise
            return text,{**(usage or {}),**extra}
    else:
        def generate(prompt):
            usage={}
            class SingleRequest:
                def post(self,url,**kwargs):
                    try:
                        response=requests.post(url,**{**kwargs,'allow_redirects':False,'timeout':(15,timeout)})
                    except requests.RequestException as exc:
                        raise store.CharacterError(prep.failure_reason(exc),502) from None
                    request_id=response.headers.get('request-id') or response.headers.get('x-request-id') or ''
                    safe_id=request_id if re.fullmatch(r'[\w.:-]{1,128}',request_id) and key not in request_id else ''
                    prep.LOG.info('Character verification API %s provider=%s model=%s selected_reasoning=%s http=%d request_id=%s',
                                  prep.PACKET.get(),role,p['model'],p['effort'],response.status_code,safe_id)
                    if not 200<=response.status_code<300:
                        unsupported=p['effort']!='auto' and effort_rejected(response)
                        response.close()
                        if unsupported:
                            raise store.CharacterError('reasoning_unsupported',400)
                        if response.status_code>=500 or response.status_code==408:
                            raise store.CharacterError('temporary',502)
                        raise store.CharacterError('auth' if response.status_code in (401,403) else 'api_error',502)
                    data=response.json()
                    tokens=data.get('usage') or data.get('usageMetadata') or {}
                    usage.update(input_tokens=tokens.get('input_tokens',tokens.get('promptTokenCount')),
                                 output_tokens=tokens.get('output_tokens',tokens.get('candidatesTokenCount')))
                    return response
            fn=frontier_review._anthropic if role=='anthropic' else frontier_review._google
            client=VerificationClient(SingleRequest(),role,p['model'],p['effort'],'characters')
            return fn(prompt,key,p['model'],client),usage
    def redact(text):
        return re.sub(r'(?i)bearer\s+[A-Za-z0-9._~+/=-]+','[redacted]',text.replace(key,'[redacted]'))
    def assistant_text(prompt):
        try:
            text,usage=generate(prompt)
        except TranslationAPIError as exc:
            if getattr(exc,'partial_text',None):
                exc.partial_text=redact(exc.partial_text)
            raise
        return redact(text),usage
    return p,assistant_text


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
            shared=request.args.get('shared')
            plan,old,same,available,_,stamp,retry=verify.inputs(conn,book_id,shared,data.get('only'),p)
            saved=len(available)
            local_stamp=stamp
            local_current=True
            local_saved=saved
            saved_profile=[]
            if (old and bool(verify.repeat_mode(json.loads(old['profile'])))==bool(verify.repeat_mode(p))
                    and old['profile']!=store.dump(p) and old['state']!='undone'):
                _,_,_,prior,_,prior_stamp,_=verify.inputs(conn,book_id,shared,data.get('only'),json.loads(old['profile']))
                if len(prior)>saved:
                    local_saved,local_stamp,local_current=len(prior),prior_stamp,False
                    source=json.loads(old['profile'])
                    saved_profile=[source.get(k) for k in ('provider','model','effort')]
            reason=old['reason'] if old else ''
            if reason=='invalid_response' and not saved==len(plan['packets']):
                reason='legacy_invalid'
            return jsonify(stamp=stamp,collection=plan['collection'],count=plan['count'],disputes=plan['disputes'],
                           uncertainCount=len(plan['blocked']),answeredCount=len(plan['answered']),
                           remaining=len(plan['packets'])-saved-len(plan['blocked'])-len(plan['answered']),
                           requests=len(plan['packets'])-saved,saved=local_saved,savedProfile=saved_profile,localStamp=local_stamp,localCurrent=local_current,reason=reason,
                           provider=p['provider'],model=p['model'],effort=p.get('effort'),mode=p['mode'],retry=retry)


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
        if data.get('localOnly') is True:
            with store.connection(db_path()) as conn:
                _,cid,_=prep.find(conn,book_id,request.args.get('shared'))
                old=verify.latest(conn,book_id,cid)
                if old is None:
                    raise store.CharacterError('nothing_saved',409)
                p=profile(data) if data.get('localCurrent') is True else json.loads(old['profile'])
                if bool(verify.repeat_mode(p))!=bool(verify.repeat_mode(data)):
                    raise store.CharacterError('stale',409)
            generate=None
        else:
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
