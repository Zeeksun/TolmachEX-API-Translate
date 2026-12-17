"""Explicit background character preparation in the character editor."""
import json
import re
import character_catalog as cast
import time
import requests
import character_drafts as drafts
from flask import jsonify, request
from glossary_progress import ProgressError
from translation_api import build_translation_api_config, call_model_api, TranslationAPIError
import character_prepare as preparation
import character_store as store
import character_publish


# Constrain local generation to the same fields validated before committing a packet.
ROW_FIELDS={'name':{'type':'string'}, 'mention':{'type':'string'}, 'field':{'type':'string','enum':['mention','alias',*store.GRAMMAR]},
            'value':{'type':'string'}, 'basis':{'type':'string','enum':['direct','inferred']}, 'quote':{'type':'string'},
            'offset':{'type':['integer','null']}}
LOCAL_FORMAT={'type':'object','required':['entries'],'additionalProperties':False,
              'properties':{'entries':{'type':'array','items':{'type':'object','additionalProperties':False,
                             'required':list(ROW_FIELDS),'properties':ROW_FIELDS}}}}


def object_schema(fields):
    return {'type':'object','required':list(fields),'additionalProperties':False,'properties':fields}


FACT_FIELDS={k:v for k,v in ROW_FIELDS.items() if k!='name'}
FACT_FIELDS.update(field={'type':'string','enum':['mention','alias','surname','callsign','title','role',*store.FIELDS]},
                   scope={'type':'string','enum':['passage','chapter','book']})
ENTITY_FORMAT=object_schema({'entities':{'type':'array','items':object_schema({
    'name':{'type':'string'},'kind':{'type':'string','enum':list(drafts.KINDS)},
    'relation':{'type':'string','enum':['new','same','uncertain','distinct']},'reference':{'type':'string'},
    'bridge':{'anyOf':[{'type':'null'},object_schema({k:{'type':'string'} for k in ('previous','current','clue','reason')})]},
    'facts':{'type':'array','items':object_schema(FACT_FIELDS)}})}})
ADVICE_FORMAT=object_schema({'target':{'type':'string'},'reason':{'type':'string'},
                            'quotes':{'type':'array','items':{'type':'string'}}})


def response_format(prompt):
    if prompt.startswith('Build the cast'):
        return 'character_cast',cast.EXTRACTION
    if prompt.startswith('Review these proposed book identities'):
        return 'character_review',cast.REVIEW_BOOK
    if prompt.startswith('Review these proposed'):
        return 'character_review',cast.REVIEW
    if prompt.startswith('Review disputed identity'):
        return 'character_advice', ADVICE_FORMAT
    if prompt.startswith('Extract character designations'):
        return 'character_entries', LOCAL_FORMAT
    return 'character_entities', ENTITY_FORMAT


class Reply(str):
    def __new__(cls,text,usage,schema=None):
        result=super().__new__(cls,text)
        result.usage=usage
        result.expected_keys=set(schema['required']) if schema is not None else None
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
        if not key:
            preparation.LOG.warning("Characters preparation rejected before dispatch: glossary credential unavailable")
            raise store.CharacterError('auth',400)
        try:
            config=build_translation_api_config(base_url=base,model=model,api_key=key,
                       api_format=fmt,reasoning_effort=body.get('effort','auto'))
        except (TranslationAPIError,AttributeError,TypeError):
            preparation.LOG.warning("Characters preparation rejected before dispatch: invalid glossary provider configuration")
            raise store.CharacterError('provider',400) from None
        profile={'provider':backend,'model':model,'endpoint_hash':store.digest(config['endpoint']),
                 'format':fmt,'effort':config['reasoning_effort']}
        def generate(prompt):
            name,schema=response_format(prompt)
            started=time.monotonic()
            def diagnostic(event, **details):
                # Transport metadata is allowlisted. Never log the body, endpoint, headers or provider messages.
                safe={k:details[k] for k in ('attempt','mode','api_format','selected_reasoning','sent_reasoning',
                      'http','request_id','input_tokens','output_tokens','reasoning_tokens','finish_reason') if k in details}
                preparation.LOG.info("Characters API %s %s schema=%s elapsed_ms=%d %s", preparation.PACKET.get(),
                                     event,name,(time.monotonic()-started)*1000,json.dumps(safe))
            text,usage=call_model_api(config,prompt,schema=schema,schema_name=name,diagnostic=diagnostic,
                                      single_attempt=True,reported_usage_only=True)
            text=re.sub(r'(?i)bearer\s+[A-Za-z0-9._~+/=-]+','[redacted]',text.replace(key,'[redacted]'))
            return Reply(text,usage or {},schema)
        return dict(profile,protocol=cast.PROTOCOL),generate
    if backend!='ollama' or model.lower().endswith(':cloud') or 'translategemma' in model.lower():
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
            name,schema=response_format(prompt)
            started=time.monotonic()
            preparation.LOG.info("Characters Ollama %s dispatch schema=%s", preparation.PACKET.get(),name)
            reply=session.post('http://localhost:11434/api/generate',json={'model':model,'prompt':prompt,
                       'format':schema,'stream':False,'think':False,'options':{'temperature':0,'num_ctx':12288 if schema in (cast.EXTRACTION,cast.REVIEW,cast.REVIEW_BOOK) else 8192}},
                       timeout=(5,300),allow_redirects=False)
            preparation.LOG.info("Characters Ollama %s http=%d elapsed_ms=%d",preparation.PACKET.get(),
                                 reply.status_code,(time.monotonic()-started)*1000)
            reply.raise_for_status()
            data=reply.json()
            usage=dict(input_tokens=data.get('prompt_eval_count'),output_tokens=data.get('eval_count'))
            if data.get('done_reason')=='length':
                error=preparation.LocalOutputLimit('length')
                error.usage=usage
                raise error
            if data.get('done') is not True:
                raise store.CharacterError('incomplete')
            preparation.LOG.info("Characters Ollama %s input=%s output=%s",preparation.PACKET.get(),
                data.get('prompt_eval_count') if type(data.get('prompt_eval_count')) is int else None,
                data.get('eval_count') if type(data.get('eval_count')) is int else None)
            return Reply(data['response'],usage,schema)
    return {'provider':backend,'model':model,'protocol':cast.PROTOCOL},local


def attach_questions(conn,job,groups):
    pending={g['id']:g for g in groups if 'unresolved' in g['issues']}
    if not pending:
        return
    resolved={(i,w) for i,w in conn.execute(
        'SELECT proposal,witness FROM character_witness_decisions WHERE job=?',(job,))}
    for body,ids in conn.execute("""SELECT v.report,json_group_array(s.proposal)
            FROM character_verify_seen s JOIN character_verifications v ON v.id=s.run
            WHERE s.job=? AND v.report IS NOT NULL AND v.state!='undone' GROUP BY s.run""",(job,)):
        reviewed=pending.keys() & set(json.loads(ids))
        if not reviewed:
            continue
        for d in json.loads(body)['decisions']:
            ident=d['project']
            if ident not in reviewed:
                continue
            g=pending[ident]
            questions=[]
            for fact in d['grammar']:
                if fact['applied'] or not fact.get('quote'):
                    continue
                witness=store.digest([g['target'],fact])
                if (ident,witness) not in resolved:
                    questions.append(dict(fact,witness=witness))
            g['questions']=questions
            if 'observations' in g:
                g['reviewReason']=d['reason'] if d['reason'] in (
                    'ambiguous_owner','unproven_link','unconfirmed_target','part_conflict','different_people',
                    'protected','context_limit','identity_link','conflict','evidence','draftReview') else ''
                g['explanation']=d.get('explanation','')
                g['suggestion']=d.get('suggestion',{})
                g['conflictFields']=d.get('conflictFields',[])
                if g['conflictFields']:
                    raw=conn.execute('SELECT body FROM character_proposals WHERE job=? AND id=?',(job,ident)).fetchone()
                    g['sources']=[dict(f['anchor'],field=f['field'],value=preparation.AGREEMENT.get(f['value'],f['value'])
                                       if f['field']=='agreement' else f['value'])
                                  for f in json.loads(raw[0])['facts'] if f['field'] in g['conflictFields']]
                if d['reason']=='conflict' and 'conflict' not in g['issues']:
                    g['issues'].append('conflict')
                g['disputes']=[]
                for dispute in d.get('disputes',[]):
                    witness=store.digest([g['target'],'identity',dispute['anchor']])
                    if (ident,witness) not in resolved:
                        g['disputes'].append(dict(dispute,witness=witness))
                g['checks']=[]
            remaining=set(d.get('problems',[]))-{'evidence'}
            if d.get('disputes'):
                remaining.discard('identity_link')
            g['otherIssues']=bool(remaining) or d['reason'] not in ('evidence','identity_link') or any(
                not f['applied'] and not f.get('quote') for f in d['grammar'])


def witness_effect(question, previous, count):
    """Use exactly the same consequences for the preview and the transaction."""
    field=question['field']
    value=question['value']
    if field=='agreement':
        value=preparation.AGREEMENT.get(value,value)
    if not previous:
        return 'new',value
    actual=previous['value']
    if character_publish.covers(field,actual,value):
        return 'proof',actual
    union=character_publish.pronoun_union(actual,value) if field=='pronouns' else None
    if not union:
        return 'conflict',actual
    if question.get('scope')=='book' and not previous.get('override') and not store.restricted(previous,count):
        return 'extend',union
    return 'proof',actual


def decide_witness(conn,book,shared,data):
    conn.execute('BEGIN IMMEDIATE')
    row,cid,job=preparation.find(conn,book,shared)
    if not job or job['id']!=data.get('job') or job['state']!='completed':
        raise store.CharacterError('stale',409)
    detail,groups=drafts.review(conn,book,shared,job['id'])
    if detail['collection']!=data.get('collection') or detail['revision']!=data.get('revision'):
        raise store.CharacterError('stale',409)
    if any(lock['local'] for lock in detail['locks']):
        raise store.CharacterError('locked',409)
    attach_questions(conn,job['id'],groups)
    group=next((g for g in groups if g['id']==data.get('proposal') and g['etag']==data.get('etag')),None)
    if not group:
        raise store.CharacterError('stale',409)
    question=next((q for q in group.get('questions',[])+group.get('disputes',[])
                   if q['witness']==data.get('witness')),None)
    card=next((c for c in detail['cards'] if c['id']==group['target'] and not c.get('inherited')),None)
    if not question or not card:
        raise store.CharacterError('stale',409)
    decision=data.get('decision')
    if decision not in ('accept','reject'):
        raise store.CharacterError('invalid')
    if decision=='accept' and 'anchor' in question:
        from character_card_review import scoped
        import character_identity as identity
        a=question['anchor']
        if not card.get('nameScoped') or not cast.visible(card['name'],a['quote']):
            raise store.CharacterError('unresolved',409)
        if identity.separates(card['name'],a):
            raise store.CharacterError('different_people',409)
        scoped(card,card['name'],'alias',a)
        if not any(v['chapter']==a['chapter'] and v['form']==card['name'] and
                   a['offset']<=v['offset']<a['offset']+len(a['quote']) for v in card['scopedForms']):
            raise store.CharacterError('unresolved',409)
        proof=dict(a,field='source')
        if proof not in card['evidence']:
            card['evidence'].append(proof)
    elif decision=='accept':
        field=question['field']
        anchor={k:question[k] for k in ('chapter','offset','quote')}
        previous=card['facts'].get(field)
        effect,value=witness_effect(question,previous,detail['chapterCount'])
        if effect=='conflict':
            raise store.CharacterError('different_'+field,409)
        if effect=='extend':
            previous.update(value=value,author='user')
        elif effect=='new':
            card['facts'][field]={'value':value,'scope':'passage','spans':[anchor],
                                  'from':anchor['chapter'],'to':anchor['chapter']}
        evidence=dict(anchor,field=field)
        if evidence not in card['evidence']:
            card['evidence'].append(evidence)
    if decision=='accept':
        body=store.validate(card,json.loads(row['chapters']))
        for k,f in body['facts'].items():
            f['author']=card['facts'][k].get('author','user')
        conn.execute('UPDATE character_cards SET body=? WHERE id=?',(store.dump(body),card['id']))
        conn.execute('DELETE FROM character_verify_marks WHERE card=?',(card['id'],))
    conn.execute('INSERT INTO character_witness_decisions VALUES(?,?,?,?)',
                 (job['id'],group['id'],question['witness'],decision))
    if len(group['questions'])+len(group.get('disputes',[]))==1 and not group['otherIssues']:
        conn.execute("UPDATE character_proposals SET state='accepted' WHERE id=? AND job=?",
                     (group['id'],job['id']))
    conn.execute('UPDATE character_books SET revision=revision+1 WHERE id=?',(book,))
    return {'ok':True}


def routes(api,db_path,key_lookup,shutdown):
    import character_verification as verification
    import character_verify_api
    character_verify_api.routes(api,db_path,key_lookup,shutdown)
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
            local = conn.execute('''SELECT count(*) FROM character_cards WHERE book_id=? AND parent IS NULL
                                    AND id NOT IN (SELECT id FROM character_archived_cards)''', (book,)).fetchone()[0]
            # Count a linked pair once, including overlays from subsequent books.
            series=conn.execute('SELECT count(*) FROM character_shared_cards WHERE collection_id=?',(cid,)).fetchone()[0]
            inherited=series
            if book and cid:
                origins=conn.execute("""SELECT id,origin_book AS originBook,origin_card AS originCard
                    FROM character_shared_cards WHERE collection_id=? AND origin_book=?""",(cid,book))
                links=store.links_for(conn,book,cid,origins)
                local_ids={r[0] for r in conn.execute("""SELECT id FROM character_cards WHERE book_id=?
                    AND id NOT IN (SELECT id FROM character_archived_cards)""",(book,))}
                inherited-=len({v for k,v in links.items() if v and k in local_ids})
            job = conn.execute('SELECT id,state,reason,profile FROM character_preparations WHERE book=? AND collection=?',
                               (book, cid)).fetchone()
            pending = conn.execute("SELECT count(*) FROM character_proposals WHERE job=? AND state='pending'",
                                   (job['id'],)).fetchone()[0] if job else 0
            locked = conn.execute('SELECT 1 FROM character_runs WHERE book_id=? AND locked=1', (book,)).fetchone()
            state=preparation.effective_state(db_path(), book, job)
            progress={}
            if job:
                stats=conn.execute('SELECT * FROM character_activity WHERE job=?',(job['id'],)).fetchone()
                done,total=conn.execute("SELECT count(CASE state WHEN 'accepted' THEN 1 END),count(*) FROM character_packets WHERE job=?",(job['id'],)).fetchone()
                progress=dict(done=done,total=total,job=job['id'],model=json.loads(job['profile'])['model'],
                              reason=preparation.stop_reason(job,state),
                              uncertain=bool(state=='interrupted' and preparation.unknown_outcome(preparation.stop_reason(job,state))
                              and json.loads(job['profile'])['provider']=='custom_api'
                              and conn.execute("SELECT 1 FROM character_packets WHERE job=? AND state='sent'",(job['id'],)).fetchone()))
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
            return jsonify(book=book,collection=cid,cards=local+inherited,pending=pending,locked=bool(locked),
                           terms=terms,series=series,state=state,progress=progress,busy=busy,
                           verification=verification.progress(conn,db_path(),verification.latest(conn,book,cid)))

    @api.get(path)
    def preparation_status(book_id):
        page=request.args.get('page',0,type=int)
        with store.connection(db_path()) as conn:
            conn.execute('BEGIN')
            return jsonify(preparation.view(db_path(),conn,book_id,request.args.get('shared'),page))

    @api.post(path+'/link')
    def link(book_id):
        with store.connection(db_path()) as conn:
            return jsonify(character_publish.link(conn,book_id,request.args.get('shared'),payload()))

    @api.post(path+'/witness')
    def witness(book_id):
        with store.connection(db_path()) as conn:
            return jsonify(decide_witness(conn,book_id,request.args.get('shared'),payload()))

    def publication(conn,detail,shared,groups,**options):
        # Unapproved projects without a card are skipped in both the preview and the receipt.
        known={c['id'] for c in detail['cards']}
        detail['pendingDigest']=store.digest([(g['id'],g['etag']) for g in groups])
        report=character_publish.project(conn,detail,shared,**options)
        if report is not None and options.get('only') is None:
            report['skipped']+=sum((g['target'] or g['id']) not in known for g in groups)
        return report

    @api.post(path+'/publish')
    def publish_cards(book_id):
        shared = request.args.get('shared')
        data = request.get_json(silent=True)
        if not shared or not isinstance(data, dict):
            raise store.CharacterError('invalid')
        with store.connection(db_path()) as conn:
            conn.execute('BEGIN IMMEDIATE')
            _, cid, job = preparation.find(conn,book_id,shared)
            groups = []
            if job and job['state']=='completed':
                detail, groups = drafts.review(conn,book_id,shared,job['id'])
            else:
                detail = store.details(conn,book_id,shared)
            if (data.get('collection')!=detail['collection'] or data.get('revision')!=detail['revision']
                    or 'id' in data and not isinstance(data['id'],str)):
                raise store.CharacterError('stale',409)
            result = publication(conn,detail,shared,groups,apply=True,only=data.get('id'),
                                               notes=data.get('publishNotes') is True and 'id' in data,stamp=data.get('stamp'))
            return jsonify(result)

    @api.get(path+'/cards')
    def review_cards(book_id):
        shared=request.args.get('shared')
        with store.connection(db_path()) as conn:
            conn.execute('BEGIN')
            _,cid,job=preparation.find(conn,book_id,shared)
            if job and job['state']=='completed':
                detail,groups=drafts.review(conn,book_id,shared,job['id'])
                if groups and json.loads(job['profile']).get('protocol') in cast.PROTOCOLS:
                    attach_questions(conn,job['id'],groups)
                for group in groups:
                    group.pop('rows',None)
                    advice=conn.execute('SELECT body FROM character_advice WHERE job=? AND signature=?',(job['id'],group['adviceKey'])).fetchone()
                    group['advice']=json.loads(advice[0]) if advice and advice[0] else None
                    group['uncertainRequest']=bool(advice and not advice[0])
            else:
                detail=store.details(conn,book_id,shared)
                groups=[]
            marks={i:stored==store.digest(json.loads(body)) for i,stored,body in conn.execute(
                'SELECT m.card,m.body_hash,c.body FROM character_verify_marks m JOIN character_cards c ON c.id=m.card WHERE m.book=?',(book_id,))}
            partial={g['target'] or g['id'] for g in groups}
            for card in detail['cards']:
                if card['id'] in marks:
                    card['verified']=marks[card['id']]
                card['partial']=card['id'] in partial
            reports=[dict(id=i,state=state,report=json.loads(report)) for i,state,report in conn.execute(
                "SELECT id,state,json_remove(report,'$.decisions') FROM character_verifications WHERE book=? AND collection=? AND report IS NOT NULL ORDER BY rowid DESC",(book_id,cid))]
            comparison=publication(conn,detail,shared,groups)
            cards=detail['cards']
            from character_context import effective
            for card in cards:
                card['effective']=effective(card,detail['chapterCount'])
            for group in groups:
                prior=next((c for c in cards if c['id']==group['target']),None)
                if prior and 'observations' in group:
                    group['current']=prior['effective']
                    for question in group.get('questions',[]):
                        question['effect'],question['result']=witness_effect(
                            question,prior['facts'].get(question['field']),detail['chapterCount'])
                    group['issues']=[k for k in group['issues'] if k not in ('inferred','unresolved','evidence')] or ['pending']
                    draft=group['card']
                    draft['facts']={k:f for k,f in draft['facts'].items() if k not in prior['facts']
                        or not character_publish.covers(k,prior['facts'][k]['value'],f['value'])}
                    if not draft.get('nameScoped'):
                        draft['scopedForms']=[v for v in draft.get('scopedForms',[]) if v not in prior.get('scopedForms',[])]
                    # Don't copy the entire extraction history on resolving a single field.
                    draft['evidence']=[v for v in draft['evidence'] if v['field'] in draft['facts']
                                       and v not in prior.get('evidence',[])]
            return jsonify(locks=detail['locks'],comparison=comparison,publishStamp=detail.get('publishStamp'),
                           termRevision=detail.get('termRevision'),collection=cid,collectionRevision=(detail['collection'] or {}).get('revision'),
                           job=job['id'] if job else None,groups=groups,reports=reports,
                           cards=cards,revision=detail['revision'],chapters=detail['chapterCount'])

    @api.post(path+'/cards')
    def decide_cards(book_id):
        with store.connection(db_path()) as conn:
            return jsonify(accepted=drafts.decide(conn,book_id,request.args.get('shared'),payload()))

    @api.post(path+'/start')
    def preparation_start(book_id):
        body=payload()
        profile,generate=provider(body,key_lookup)
        job=preparation.schedule(db_path(),book_id,request.args.get('shared'),body.get('collection'),
                                 profile,generate,body.get('retry'),shutdown,smaller_retry=body.get('smallerRetry') is True)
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
        preparation.LOG.info("Characters pause requested job=%s book=%s",job['id'],book_id)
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
