"""Book-scoped manual character records. All positions are in extracted chapter text."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import uuid

import shared_glossary
from terminology import TerminologyManager


VERSION = 9
GRAMMAR = ('identity', 'pronouns', 'agreement', 'number')
FIELDS = (*GRAMMAR, 'address')
RETIRED = {'character', 'voice'}
SCHEMA = (
    "CREATE TABLE character_schema(version INTEGER NOT NULL)",
    """CREATE TABLE character_books(
        id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, source_lang TEXT NOT NULL, target_lang TEXT NOT NULL,
        title TEXT NOT NULL, chapters TEXT NOT NULL, text_hash TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
        UNIQUE(fingerprint, source_lang, target_lang))""",
    """CREATE TABLE character_cards(
        id TEXT PRIMARY KEY, book_id TEXT NOT NULL REFERENCES character_books(id),
        parent TEXT REFERENCES character_cards(id), body TEXT NOT NULL)""",
    "CREATE INDEX character_cards_book ON character_cards(book_id)",
    """CREATE TABLE character_collections(id TEXT PRIMARY KEY, name TEXT NOT NULL, source_lang TEXT NOT NULL,
        target_lang TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0,revision INTEGER NOT NULL DEFAULT 0)""",
    "CREATE UNIQUE INDEX character_collection_scope ON character_collections(name,source_lang,target_lang) WHERE archived=0",
    """INSERT INTO character_collections(id,name,source_lang,target_lang)
       SELECT lower(hex(randomblob(16))),name,source_lang,target_lang FROM shared_glossaries""",
    """CREATE TRIGGER character_collection_created AFTER INSERT ON shared_glossaries BEGIN
       INSERT INTO character_collections(id,name,source_lang,target_lang)
       VALUES(lower(hex(randomblob(16))),NEW.name,NEW.source_lang,NEW.target_lang); END""",
    """CREATE TRIGGER character_collection_renamed AFTER UPDATE OF name ON shared_glossaries BEGIN
       UPDATE character_collections SET name=NEW.name WHERE name=OLD.name AND source_lang=OLD.source_lang
       AND target_lang=OLD.target_lang AND archived=0; END""",
    """CREATE TRIGGER character_collection_archived AFTER DELETE ON shared_glossaries BEGIN
       UPDATE character_collections SET archived=1 WHERE name=OLD.name AND source_lang=OLD.source_lang
       AND target_lang=OLD.target_lang AND archived=0; END""",
    """CREATE TABLE character_shared_cards(id TEXT PRIMARY KEY,collection_id TEXT NOT NULL REFERENCES character_collections(id),
       body TEXT NOT NULL,origin_book TEXT,origin_card TEXT,UNIQUE(collection_id,origin_book,origin_card))""",
)


class CharacterError(ValueError):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


def digest(value):
    return hashlib.sha256(dump(value).encode()).hexdigest()


def exists(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='character_schema'").fetchone() is not None


def without_descriptions(card):
    clean_card = dict(card)
    if isinstance(card.get('facts'), dict):
        clean_card['facts'] = {k:v for k,v in card['facts'].items() if k not in RETIRED}
    if isinstance(card.get('evidence'), list):
        clean_card['evidence'] = [e for e in card['evidence'] if not isinstance(e, dict) or e.get('field') not in RETIRED]
    return clean_card


def retire_descriptions(conn):
    for table in ('character_cards', 'character_shared_cards', 'character_draft_edits'):
        for rowid, body in conn.execute(f'SELECT rowid,body FROM {table}'):
            original = json.loads(body)
            revised = without_descriptions(original)
            if original != revised:
                conn.execute(f'UPDATE {table} SET body=? WHERE rowid=?', (dump(revised), rowid))
    conn.execute("DELETE FROM character_proposals WHERE json_extract(body,'$.field') IN ('character','voice')")
    conn.execute("""UPDATE character_proposals SET body=json_remove(body,'$.original')
                    WHERE json_extract(body,'$.original.field') IN ('character','voice')""")
    conn.execute('DELETE FROM character_draft_views')


def migrate(conn, path):
    from character_context import add_schema, extend_draft_locks
    from character_recheck import add_schema as add_recheck_schema
    from character_prepare import add_schema as add_preparation_schema
    def current():
        return conn.execute('SELECT version FROM character_schema').fetchone()[0] if exists(conn) else 0
    if current() == VERSION:
        return
    conn.execute('BEGIN IMMEDIATE')
    try:
        previous = current()
        if previous not in (0,1,2,3,4,5,6,7,8,VERSION):
            raise CharacterError('schema',503)
        if previous < VERSION:
            # The write reservation serializes migrations. A separate reader backs
            # up the last committed database without trying to upgrade its lock.
            backup = Path(str(path) + ('.before-characters-v1' if not previous else f'.before-characters-v{VERSION}'))
            if backup.exists():
                # Keep the original recovery point, including when a reader still has it open on Windows.
                backup = backup.with_name(backup.name + '.' + uuid.uuid4().hex)
            with tempfile.NamedTemporaryFile(dir=backup.parent, delete=False) as handle:
                pending = Path(handle.name)
            try:
                with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(pending)) as target:
                    source.backup(target)
                    if target.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                        raise CharacterError('backup', 503)
                os.replace(pending, backup)
            finally:
                pending.unlink(missing_ok=True)
            if not previous:
                for sql in SCHEMA:
                    conn.execute(sql)
                conn.execute('INSERT INTO character_schema VALUES (?)', (VERSION,))
            if previous < 2:
                add_schema(conn)
            elif previous == 2:
                extend_draft_locks(conn)
            if previous < 4:
                add_recheck_schema(conn)
            add_preparation_schema(conn)
            from character_verification import add_schema as add_verification_schema
            add_verification_schema(conn)
            conn.execute('CREATE TABLE IF NOT EXISTS character_archived_cards(id TEXT PRIMARY KEY)')
            if 0 < previous <= 8:
                # Keep the original data. Exclude only unchanged, automatically created cards
                # with no publication, manual links, or active translation depending on them.
                for ident,body,expected in conn.execute('''
                        SELECT c.id,c.body,m.body_hash FROM character_cards c
                        JOIN character_verify_marks m ON m.card=c.id AND m.book=c.book_id
                        JOIN character_verifications v ON v.id=m.run
                        WHERE c.parent IS NULL AND v.state IN ('completed','completed_with_issues')
                        AND NOT EXISTS(SELECT 1 FROM character_shared_cards WHERE origin_card=c.id)
                        AND NOT EXISTS(SELECT 1 FROM character_cards WHERE parent=c.id)
                        AND NOT EXISTS(SELECT 1 FROM character_overlays WHERE local=c.id)
                        AND NOT EXISTS(SELECT 1 FROM character_runs WHERE book_id=c.book_id AND locked=1)'''):
                    if digest(json.loads(body))==expected:
                        conn.execute('INSERT OR IGNORE INTO character_archived_cards VALUES(?)',(ident,))
                # Quarantine experimental jobs without deleting evidence or touching published/manual cards.
                for table in ('character_preparations','character_verifications'):
                    conn.execute(f"UPDATE {table} SET collection='archived:' || id WHERE collection NOT LIKE 'archived:%'")
            if 0 < previous < 7:
                retire_descriptions(conn)
            conn.execute('UPDATE character_schema SET version=?',(VERSION,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


@contextmanager
def connection(path):
    with closing(sqlite3.connect(path, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        migrate(conn, path)
        with conn:
            yield conn


def book_row(conn, book_id):
    row = conn.execute('SELECT * FROM character_books WHERE id=?', (book_id,)).fetchone()
    if row is None:
        raise CharacterError('missing', 404)
    return row


def register(conn, fingerprint, source, target, title, chapters):
    encoded = dump(chapters)
    text_hash = digest(chapters)
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    conn.execute("""INSERT INTO character_books(id,fingerprint,source_lang,target_lang,title,chapters,text_hash)
                 VALUES (?,?,?,?,?,?,?) ON CONFLICT(fingerprint,source_lang,target_lang) DO NOTHING""",
                 (uuid.uuid4().hex, fingerprint, source, target, title, encoded, text_hash))
    row = conn.execute('SELECT id,text_hash FROM character_books WHERE fingerprint=? AND source_lang=? AND target_lang=?',
                       (fingerprint, source, target)).fetchone()
    if row['text_hash'] != text_hash:
        raise CharacterError('source_changed', 409)
    return row['id']


def clean(value, size, required=False):
    if not isinstance(value, str) or len(value) > size or (required and not value.strip()):
        raise CharacterError('invalid')
    return value.strip()


def validate(body, chapters):
    if not isinstance(body, dict):
        raise CharacterError('invalid')
    name = clean(body.get('name'), 180, True)
    aliases = body.get('aliases', [])
    if not isinstance(aliases, list) or len(aliases) > 100:
        raise CharacterError('invalid')
    aliases = list(dict.fromkeys(clean(a, 180, True) for a in aliases))
    facts = {}
    raw_facts = body.get('facts', {})
    if not isinstance(raw_facts, dict):
        raise CharacterError('invalid')
    for key, fact in raw_facts.items():
        if key not in FIELDS or not isinstance(fact, dict):
            raise CharacterError('invalid')
        value = clean(fact.get('value'), 300, True)
        start, end = fact.get('from', 1), fact.get('to', len(chapters))
        if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(chapters):
            raise CharacterError('range')
        facts[key] = {'value': value, 'from': start, 'to': end, 'author': 'user', 'protected': True}
        if 'spans' in fact:
            spans=fact['spans']
            if not isinstance(spans,list) or not spans or len(spans)>10000:
                raise CharacterError('evidence')
            for span in spans:
                if not isinstance(span,dict):
                    raise CharacterError('evidence')
                ch,pos,quote=span.get('chapter'),span.get('offset'),span.get('quote')
                if (type(ch)!=int or not start<=ch<=end or type(pos)!=int or pos<0 or not isinstance(quote,str)
                        or not quote or len(quote)>1000 or not chapters[ch-1].startswith(quote,pos)):
                    raise CharacterError('evidence')
            facts[key]['spans']=[{k:v[k] for k in ('chapter','offset','quote')} for v in spans]
    evidence = body.get('evidence', [])
    if not isinstance(evidence, list) or len(evidence) > 10000:
        raise CharacterError('invalid')
    anchored = []
    for item in evidence:
        if not isinstance(item, dict):
            raise CharacterError('evidence')
        chapter, offset, quote = item.get('chapter'), item.get('offset'), item.get('quote')
        field = item.get('field', 'mention')
        if (field not in (*FIELDS, 'mention','source') or type(chapter) is not int or not 1 <= chapter <= len(chapters)
                or type(offset) is not int or offset < 0 or not isinstance(quote, str)
                or not quote.strip() or len(quote) > 1000 or not chapters[chapter-1].startswith(quote, offset)):
            raise CharacterError('evidence')
        anchored.append({'chapter': chapter, 'offset': offset, 'quote': quote, 'field': field})
    record = {'name': name, 'aliases': aliases, 'facts': facts, 'evidence': anchored}
    scoped = body.get('scopedForms', [])
    if not isinstance(scoped,list) or len(scoped)>5000:
        raise CharacterError('invalid')
    for item in scoped:
        if not isinstance(item,dict) or item.get('kind') not in ('alias','surname','title','role','callsign','speaker'):
            raise CharacterError('invalid')
        form = clean(item.get('form'),180,True)
        ch,pos,quote = item.get('chapter'),item.get('offset'),item.get('quote')
        if (type(ch)!=int or not 1<=ch<=len(chapters) or type(pos)!=int or pos<0 or not isinstance(quote,str)
                or form not in quote or not chapters[ch-1].startswith(quote,pos) or item.get('scope') not in ('chapter','passage')):
            raise CharacterError('evidence')
        record.setdefault('scopedForms',[]).append(dict(form=form,chapter=ch,offset=pos,quote=quote,kind=item['kind'],scope=item['scope']))
    if body.get('nameScoped') is True:
        if not any(s['form']==name for s in record.get('scopedForms',[])):
            raise CharacterError('evidence')
        record['nameScoped']=True
    return record


def load_cards(conn, book_id):
    sql='SELECT id,parent,body FROM character_cards WHERE book_id=?'
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='character_archived_cards'").fetchone():
        sql+=' AND id NOT IN (SELECT id FROM character_archived_cards)'
    return [dict(id=row['id'], parent=row['parent'], **json.loads(row['body']))
            for row in conn.execute(sql+' ORDER BY rowid', (book_id,))]


def attach_overlays(conn, book, collection_id, local, inherited):
    if not collection_id or not conn.execute("SELECT 1 FROM sqlite_master WHERE name='character_overlays'").fetchone():
        return
    roots={c['id']:c for c in local}
    links=dict(conn.execute('SELECT shared,local FROM character_overlays WHERE book=? AND collection=?',(book,collection_id)))
    for card in inherited:
        owner=links.get(card['id'])
        if owner in roots:
            card['parent']=owner


def annotate_glossary_forms(cards, choices):
    """Expose the actual glossary entries available for the visible short forms."""
    for card in cards:
        forms = [card['name'], *card['aliases']]
        known = {form: choices[form.casefold()] for form in forms if form.casefold() in choices}
        card['translations'] = known
        words = {word for form in known for word in form.casefold().split() if len(form.split()) > 1}
        card['missingShortForms'] = [form for form in forms if form not in known and form.casefold() in words]


def details(conn, book_id, shared_name=None):
    row = book_row(conn, book_id)
    cards = load_cards(conn, book_id)
    draft = conn.execute('SELECT glossary FROM workspace_glossaries WHERE document_fingerprint=? AND source_lang=? AND target_lang=?',
                         (row['fingerprint'], row['source_lang'], row['target_lang'])).fetchone()
    try:
        terms = TerminologyManager.from_text(draft[0] if draft else '').terms
    except ValueError:
        terms = []
    choices = {t.source.casefold(): t.target for t in terms}
    coll = None
    if shared_name:
        scope = shared_glossary.scope(shared_name, row['source_lang'], row['target_lang'])
        coll = collection(conn, scope)
        bindings = {r[0] for r in conn.execute(
            'SELECT origin_card FROM character_shared_cards WHERE origin_book=? AND collection_id<>?',
            (book_id,coll['id']))}
        inherited = shared_cards(conn, coll['id'])
        attach_overlays(conn,book_id,coll['id'],cards,inherited)
        linked = {c['originCard'] for c in inherited if c['originBook'] == book_id}
        for card in cards:
            if card['id'] in bindings and card['id'] not in linked:
                card['bindingConflict'] = True
        local_ids = {c['id'] for c in cards}
        cards.extend(c for c in inherited if c['originBook'] != book_id or c['originCard'] not in local_ids)
        choices.update((t.source.casefold(), t.target) for t in shared_glossary.load(conn, scope))
    annotate_glossary_forms(cards, choices)
    locks = [dict(r) for r in conn.execute(
        """SELECT r.translation_id AS id,t.filename,t.status,(r.book_id=?) AS local FROM character_runs r JOIN translations t ON t.id=r.translation_id
           WHERE r.locked=1 AND (r.book_id=? OR r.collection_id=?)""",(book_id,book_id,coll['id'] if coll else None))]
    return {'id': book_id, 'locks':locks, 'collection': coll, 'title': row['title'], 'revision': row['revision'], 'cards': cards,
            'chapterCount': len(json.loads(row['chapters'])), 'sourceLanguage': row['source_lang'],
            'targetLanguage': row['target_lang'], 'fingerprint': row['fingerprint']}


def change(conn, book_id, action, payload, *, new_id=None):
    if not isinstance(payload, dict):
        raise CharacterError('invalid')
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    book = book_row(conn, book_id)
    if conn.execute('SELECT 1 FROM character_runs WHERE book_id=? AND locked=1',(book_id,)).fetchone():
        raise CharacterError('locked',409)
    if type(payload.get('revision')) is not int or payload['revision'] != book['revision']:
        raise CharacterError('stale', 409)
    cards = {c['id']: c for c in load_cards(conn, book_id)}
    item = payload.get('id')
    if action != 'create' and (not isinstance(item, str) or item not in cards):
        raise CharacterError('missing', 404)
    if action in ('save','delete'):
        conn.execute('DELETE FROM character_verify_marks WHERE book=? AND card=?',(book_id,item))
    if action in ('create', 'save'):
        validated = validate(payload.get('card'), json.loads(book['chapters']))
        if action == 'save':
            for key, fact in validated['facts'].items():
                prior = cards[item]['facts'].get(key)
                if prior and dict(prior, author='user') == fact:
                    fact['author'] = prior['author']
        record = dump(validated)
        if action == 'create':
            item = new_id or uuid.uuid4().hex
            conn.execute('INSERT INTO character_cards VALUES (?,?,NULL,?)', (item, book_id, record))
        else:
            conn.execute('UPDATE character_cards SET body=? WHERE id=?', (record, item))
    elif action == 'delete':
        if any(c['parent']==item for c in cards.values()):
            raise CharacterError('merge',409)
        conn.execute('DELETE FROM character_overlays WHERE local=?',(item,))
        conn.execute('DELETE FROM character_cards WHERE id=? AND book_id=?',(item,book_id))
    elif action == 'merge':
        parent = payload.get('parent')
        if not isinstance(parent, str) or parent not in cards or item == parent or cards[item]['parent'] or cards[parent]['parent']:
            raise CharacterError('merge')
        # Preserve evidence ownership. A split can detach an entire original group.
        conn.execute('UPDATE character_cards SET parent=? WHERE id=?', (parent, item))
    elif action == 'split' and cards[item]['parent']:
        conn.execute('UPDATE character_cards SET parent=NULL WHERE id=?', (item,))
    else:
        raise CharacterError('invalid')
    conn.execute('UPDATE character_books SET revision=revision+1 WHERE id=?', (book_id,))
    return item


def collection(conn, scope):
    if not scope:
        return None
    row = conn.execute("""SELECT id,revision FROM character_collections
                          WHERE name=? AND source_lang=? AND target_lang=? AND archived=0""", scope).fetchone()
    if row is None:
        raise CharacterError('shared_missing', 409)
    return {'id': row[0], 'revision': row[1]}


def shared_cards(conn, cid):
    cards = []
    for row in conn.execute('SELECT id,body,origin_book,origin_card FROM character_shared_cards WHERE collection_id=? ORDER BY id', (cid,)):
        cards.append(dict(json.loads(row[1]), id=row[0], parent=None, inherited=True, originBook=row[2], originCard=row[3]))
    return cards


def copy_collection(conn, source, destination, include):
    if not exists(conn) or not include:
        return
    old, new = collection(conn, source), collection(conn, destination)
    conn.execute("""INSERT INTO character_shared_cards(id,collection_id,body,origin_book,origin_card)
                    SELECT lower(hex(randomblob(16))), ?,body,origin_book,origin_card
                    FROM character_shared_cards WHERE collection_id=?""", (new['id'], old['id']))


def sync(conn, book_id, target, payload, apply):
    if not isinstance(payload, dict) or not isinstance(payload.get('id'), str):
        raise CharacterError('invalid')
    conn.execute('BEGIN IMMEDIATE' if apply else 'BEGIN')
    book = book_row(conn, book_id)
    scope = shared_glossary.scope(target, book['source_lang'], book['target_lang'])
    coll = collection(conn, scope)
    cards = {c['id']: c for c in load_cards(conn, book_id)}
    card = cards.get(payload['id'])
    if card is None or card['parent'] or card.get('nameScoped') or any(c['parent'] == card['id'] for c in cards.values()):
        raise CharacterError('sync_single', 409)
    other = conn.execute("""SELECT c.name FROM character_shared_cards s JOIN character_collections c ON c.id=s.collection_id
                            WHERE s.origin_book=? AND s.origin_card=? AND s.collection_id<>?""",
                         (book_id, card['id'], coll['id'])).fetchone()
    existing = shared_cards(conn, coll['id'])
    current = next((c for c in existing if (c['originBook'], c['originCard']) == (book_id, card['id'])), None)
    overlay=conn.execute('SELECT collection,shared FROM character_overlays WHERE book=? AND local=?',(book_id,card['id'])).fetchone()
    if overlay:
        if overlay[0]!=coll['id']:
            raise CharacterError('binding_conflict',409)
        current=next((c for c in existing if c['id']==overlay[1]),None)
        if current is None:
            raise CharacterError('stale',409)
    # An explicit collection copy can contain the same provenance. Publishing
    # updates only the selected, independently identified copy after preview.
    if other and current is None:
        raise CharacterError('binding_conflict', 409)
    homonyms = [c['id'] for c in existing if c['name'].casefold() == card['name'].casefold() and current is None]
    # Only book-wide grammatical facts travel between books. Quotes stay anchored to the source book.
    facts = {k: {'value': f['value'], 'author': 'user', 'protected': True}
             for k, f in card['facts'].items() if k in GRAMMAR and not f.get('spans') and f['from'] == 1 and f['to'] == len(json.loads(book['chapters']))}
    if current:
        facts.update((k,f) for k,f in current['facts'].items() if k == 'address')
    if payload.get('publishNotes') is True:
        chapters = len(json.loads(book['chapters']))
        facts.update((k,{'value':f['value'],'author':'user','protected':True})
                     for k,f in card['facts'].items() if k == 'address' and not f.get('spans') and f['from']==1 and f['to']==chapters)
    from character_drafts import context_only
    if context_only(card['name'],book['source_lang']):
        raise CharacterError('sync_single',409)
    body = {'name': card['name'], 'aliases': [a for a in card['aliases'] if not context_only(a,book['source_lang'])],
            'facts': facts, 'evidence': []}
    if overlay:
        body['facts']={**current['facts'],**body['facts']}
        body['aliases']=list(dict.fromkeys([*current['aliases'],*body['aliases']]))
        body['name']=current['name']
    token = digest([book_id, book['revision'], coll, card['id'], body])
    if apply:
        if payload.get('confirmation') != token:
            raise CharacterError('stale', 409)
        if conn.execute('SELECT 1 FROM character_runs WHERE book_id=? AND locked=1',(book_id,)).fetchone():
            raise CharacterError('locked',409)
        guard_collection(conn, coll['id'])
        key = current['id'] if current else uuid.uuid4().hex
        conn.execute("""INSERT INTO character_shared_cards VALUES (?,?,?,?,?)
                        ON CONFLICT(id) DO UPDATE SET body=excluded.body""", (key, coll['id'], dump(body), book_id, card['id']))
        conn.execute('UPDATE character_collections SET revision=revision+1 WHERE id=?', (coll['id'],))
    return {'collection': coll['id'], 'name': scope[0], 'previous': current, 'proposed': body, 'homonyms': homonyms, 'confirmation': token}


def guard_collection(conn, cid):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='character_runs'").fetchone() and conn.execute(
        'SELECT 1 FROM character_runs WHERE collection_id=? AND locked=1', (cid,)).fetchone():
        raise CharacterError('locked', 409)
