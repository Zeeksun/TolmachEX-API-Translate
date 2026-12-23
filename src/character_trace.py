"""Local receipts for stage 1. Never store messages, keys, responses or quotations."""
from collections import Counter
import json
import sqlite3

from character_store import digest, dump, CharacterError
from character_context import render_block, has_run


def add_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS character_attempts(
        id INTEGER PRIMARY KEY, translation_id INTEGER NOT NULL, chunk_index INTEGER NOT NULL,
        state TEXT NOT NULL, details TEXT NOT NULL)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS character_attempt_job
        ON character_attempts(translation_id,chunk_index)""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS character_attempt_delete AFTER DELETE ON character_runs
        BEGIN DELETE FROM character_attempts WHERE translation_id=OLD.translation_id; END""")


class Receipt:
    """Commit dispatch before transport. An orphaned attempt has an unknown outcome."""
    def __init__(self, path, job, index, stamp, hints='', refs=None, trace=None):
        self.path, self.job, self.index = path, job, index
        self.hints = hints
        self.details = dict(trace or {}, snapshot=stamp, selected=digest(hints), refs=refs or [])
        self.attempt = None

    def record(self, conn, state, **extra):
        cur = conn.execute('INSERT INTO character_attempts(translation_id,chunk_index,state,details) VALUES (?,?,?,?)',
                           (self.job, self.index, state, dump({**self.details, **extra})))
        self.attempt = cur.lastrowid

    def dispatch(self, content):
        # Check the final client payload, not the intermediate selector output.
        included = not self.hints or self.hints in content
        with sqlite3.connect(self.path) as conn:
            self.record(conn, 'unknown' if included else 'mismatch',
                        block=digest(self.hints) if included else None)
        if not included:
            raise CharacterError('damaged',409)

    def finish(self, state, *, http=None, reason=None):
        if self.attempt is not None:
            with sqlite3.connect(self.path) as conn:
                conn.execute("""UPDATE character_attempts SET state=?,
                                details=json_set(details,'$.http',?,'$.reason',?)
                                WHERE id=? AND state='unknown' AND translation_id=? AND chunk_index=?""",
                             (state,http if type(http) is int else None,reason,self.attempt,self.job,self.index))

    def api_event(self, event, http=None, **_):
        if event == 'accepted':
            self.finish('response',http=http)
        elif event in ('network_error','network_timeout'):
            self.finish('unknown',reason='timeout' if event=='network_timeout' else 'network')
        elif event != 'dispatch':
            self.finish('error',http=http,reason=event)


def summary(conn, job):
    states = Counter()
    reasons = Counter()
    failures = Counter()
    seen = set()
    for i, state, details in conn.execute("""SELECT chunk_index,state,details FROM character_attempts
                                             WHERE translation_id=? ORDER BY id DESC""",(job,)):
        states[state]+=1
        record=json.loads(details)
        if record.get('reason'):
            failures[record['reason']]+=1
        if i not in seen:
            reasons.update(row[1] for row in record.get('omitted',[]))
            seen.add(i)
    total, used = conn.execute("""SELECT count(*),sum(context!='[]') FROM character_chunk_context
                                  WHERE translation_id=?""",(job,)).fetchone()
    return dict(processed=total, withHints=used or 0, withoutHints=total-(used or 0),
                attempts=dict(states), failures=dict(failures), omitted=dict(reasons))


def inspect(conn, job):
    if not has_run(conn,job):
        raise CharacterError('missing',404)
    snap = json.loads(conn.execute('SELECT snapshot FROM character_runs WHERE translation_id=?',(job,)).fetchone()[0])
    cards = {c['id']:c for c in snap['cards']}
    original, mapping = conn.execute('SELECT original_chunks,chunk_chapter_map FROM translations WHERE id=?',(job,)).fetchone()
    chapters=json.loads(mapping or '[]')
    items = [dict(index=i,chapter=chapters[i]+1 if i<len(chapters) else None,
                  state='pending' if s.strip() else 'empty',attempts=[],included=[],omitted=[])
             for i,s in enumerate(json.loads(original or '[]'))]
    for i,body in conn.execute('SELECT chunk_index,context FROM character_chunk_context WHERE translation_id=?',(job,)):
        refs=json.loads(body)
        if items[i]['state']!='empty':
            items[i].update(state='reconstructed',refs=refs,block=render_block(cards,refs))
    stamp=digest(snap)
    for i,state,body in conn.execute('''SELECT chunk_index,state,details FROM character_attempts
                                       WHERE translation_id=? ORDER BY id''',(job,)):
        detail=json.loads(body)
        item=items[i]
        # A failed or interrupted dispatch can precede the first saved chunk.
        block=render_block(cards,detail['refs'])
        matching=detail['snapshot']==stamp and detail['selected']==digest(block)
        verified=matching and detail.get('block')==detail['selected']
        item['attempts'].append(dict(state=state,matched=verified,http=detail.get('http'),reason=detail.get('reason')))
        item.update(state=state,omitted=detail.get('omitted',[]),free=detail.get('free'),used=detail.get('used'),
                    refs=detail['refs'],block=block,matched=matching,verified=verified)
        item.update({k:detail[k] for k in ('window','windowSource','estimatedInput','inputBytes',
                                         'outputReserve','previousRemoved') if k in detail})
    for item in items:
        for ref in item.pop('refs',[]):
            facts=[]
            for cid,k in ref['facts']:
                card=cards[cid]
                f=card['facts'][k]
                origin='shared' if card.get('inherited') or f.get('seriesId') else 'override' if f.get('override') else 'local'
                facts.append(dict(field=k,value=f['value'],origin=origin,start=f.get('from'),end=f.get('to'),
                                  passage=bool(f.get('spans')),scope=f.get('scope'),author=f.get('author'),
                                  seriesId=f.get('seriesId',cid if card.get('inherited') else None)))
            item['included'].append(dict(id=ref['character'],form=ref['forms'][0],facts=facts,
                                         occurrence=ref.get('occurrence')))
    return dict(rules=snap['rules'],stamp=stamp[:12],chunks=items,
                names={k:c['name'] for k,c in cards.items() if not c.get('parent')},
                summary=summary(conn,job))
