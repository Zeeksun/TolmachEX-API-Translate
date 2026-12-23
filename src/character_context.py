"""Freeze a book's reviewed character context and select only grounded scene participants."""
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing, contextmanager
from glossary_progress import GlossaryProgress, ProgressError

from character_store import attach_overlays, CharacterError, book_row, collection, digest, dump, load_cards, register, shared_cards

RULE_VERSION = 11
OVERRIDE_PRIORITY = 7
SHORT_HEADER = ('Use these genders for verbs and actions, including dialogue tags. '
                'Distinguish speaker, addressee and subject. Preserve who is addressed. Never reveal identities.\n')

SCHEMA = (
    """CREATE TABLE character_runs(translation_id INTEGER PRIMARY KEY,book_id TEXT NOT NULL,
       collection_id TEXT,locked INTEGER NOT NULL DEFAULT 1,snapshot TEXT NOT NULL)""",
    "CREATE INDEX character_run_books ON character_runs(book_id,locked)",
    "CREATE INDEX character_run_collections ON character_runs(collection_id,locked)",
    """CREATE TABLE character_run_terms(translation_id INTEGER NOT NULL,source_key TEXT NOT NULL,
       PRIMARY KEY(translation_id,source_key))""",
    """CREATE TABLE character_chunk_context(translation_id INTEGER NOT NULL,chunk_index INTEGER NOT NULL,
       context TEXT NOT NULL,PRIMARY KEY(translation_id,chunk_index))""",
    """CREATE TRIGGER character_run_done AFTER UPDATE OF status ON translations
       WHEN NEW.status IN ('completed','error','cancelled') BEGIN
       UPDATE character_runs SET locked=0 WHERE translation_id=NEW.id; END""",
    """CREATE TRIGGER character_run_deleted AFTER DELETE ON translations BEGIN
       DELETE FROM character_chunk_context WHERE translation_id=OLD.id;
       DELETE FROM character_run_terms WHERE translation_id=OLD.id;
       DELETE FROM character_runs WHERE translation_id=OLD.id; END""",
    """CREATE TRIGGER character_protect_collection_delete BEFORE DELETE ON shared_glossaries
       WHEN EXISTS(SELECT 1 FROM character_runs r JOIN character_collections c ON c.id=r.collection_id
       WHERE r.locked=1 AND c.archived=0 AND c.name=OLD.name AND c.source_lang=OLD.source_lang AND c.target_lang=OLD.target_lang)
       BEGIN SELECT RAISE(ABORT,'character_locked'); END""",
    """CREATE TRIGGER character_protect_collection_rename BEFORE UPDATE OF name ON shared_glossaries
       WHEN EXISTS(SELECT 1 FROM character_runs r JOIN character_collections c ON c.id=r.collection_id
       WHERE r.locked=1 AND c.archived=0 AND c.name=OLD.name AND c.source_lang=OLD.source_lang AND c.target_lang=OLD.target_lang)
       BEGIN SELECT RAISE(ABORT,'character_locked'); END""",
)


def add_schema(conn):
    for sql in SCHEMA:
        conn.execute(sql)
    for operation, row, changed in (
        ('INSERT','NEW','NOT EXISTS(SELECT 1 FROM shared_glossary_terms t WHERE t.name=NEW.name AND t.source_lang=NEW.source_lang AND t.target_lang=NEW.target_lang AND t.source_key=NEW.source_key)'),
        ('DELETE','OLD','1'),
        ('UPDATE','OLD','(NEW.source_term<>OLD.source_term OR NEW.target_term<>OLD.target_term OR NEW.enforcement_mode<>OLD.enforcement_mode OR NEW.note<>OLD.note)'),
    ):
        conn.execute(f"""CREATE TRIGGER character_term_{operation} BEFORE {operation} ON shared_glossary_terms
            WHEN {changed} AND EXISTS(SELECT 1 FROM character_run_terms k JOIN character_runs r USING(translation_id)
            JOIN character_collections c ON c.id=r.collection_id WHERE r.locked=1 AND c.archived=0 AND
            c.name={row}.name AND c.source_lang={row}.source_lang AND c.target_lang={row}.target_lang AND k.source_key={row}.source_key)
            BEGIN SELECT RAISE(ABORT,'character_locked'); END""")


def selection(conn, fingerprint, source, target, shared):
    coll = collection(conn, shared)
    row = conn.execute('SELECT id,revision FROM character_books WHERE fingerprint=? AND source_lang=? AND target_lang=?',
                       (fingerprint,source,target)).fetchone()
    return digest([fingerprint,source,target,list(row) if row else None,coll])


def book_has_references(cards, chapters):
    """Preflight for the selected source. Exact scene selection still uses the frozen snapshot."""
    forms=set()
    for card in cards:
        if card.get('bindingConflict'):
            continue
        # Local scoped forms and mention anchors were validated against this book at save time.
        if card.get('scopedForms') or any(q['field']=='mention' for q in card['evidence']):
            return True
        forms.update(card['aliases'])
        if not card.get('nameScoped'):
            forms.add(card['name'])
    if not forms:
        return False
    pattern=re.compile(r'(?<!\w)(?:'+'|'.join(map(re.escape,forms))+r')(?!\w)',re.I)
    lower={f.casefold() for f in forms if f.islower()}
    return any(not m[0].isalpha() or not m[0].islower() or m[0].casefold() in lower
               for chapter in chapters for m in pattern.finditer(chapter))


def with_canon(conn, book, cid, local):
    # Work on fresh records only. Never reinterpret an existing frozen snapshot.
    inherited = shared_cards(conn,cid)
    attach_overlays(conn,book,cid,local,inherited)
    # Keep both sources until the scene is known. A chapter exception must not
    # suppress the series value in the rest of the book. Frozen hints use real IDs.
    from character_store import restricted
    count=len(json.loads(book_row(conn,book)['chapters'])) if inherited else 0
    by_id={c['id']:c for c in local}
    extra=[]
    for shared in inherited:
        owner=by_id.get(shared['parent'])
        if owner and shared['originCard']==owner['id'] and not owner.get('nameScoped'):
            owner['aliases']=list(dict.fromkeys(a for a in [*owner['aliases'],shared['name'],*shared['aliases']]
                                                if a!=owner['name']))
            # Keep the original single-card snapshot when no exception or disagreement exists.
            overlap=owner['facts'].keys() & shared['facts'].keys()
            if all(not restricted(owner['facts'][k],count) and
                   not owner['facts'][k].get('override') and
                   owner['facts'][k]['value']==shared['facts'][k]['value'] for k in overlap):
                for k,v in shared['facts'].items():
                    owner['facts'][k]=dict(v,seriesId=shared['id'],alsoLocal=k in overlap)
                continue
        extra.append(shared)
    return local+extra


def priority(card, fact, count):
    from character_store import restricted
    narrow = restricted(fact,count)
    specificity = 2 if fact.get('spans') else int(narrow)
    if fact.get('override'):
        return OVERRIDE_PRIORITY + specificity
    if card.get('inherited') or fact.get('seriesId'):
        # A local limit describes where a fact holds, not permission to replace canon.
        return 6
    if narrow:
        return 3 + specificity
    if fact.get('author')=='user':
        return 2
    return 1


def hidden_pronouns(agreement, pronouns):
    from character_prepare import AGREEMENT
    from character_catalog import family
    genders={family(word) for v in pronouns for word in re.findall(r'\w+',v)} & {0,1}
    if not genders:
        return False
    return (len(genders)>1 or bool(agreement & {'neutral',AGREEMENT['neutral']}) or
            any(i not in genders and agreement & {k,AGREEMENT[k]}
                for i,k in enumerate(('masculine','feminine'))))


def effective(card, count):
    """Preview the normal winner and any local exception outside a given scene."""
    local=card['facts']
    common=card.get('common',{}).get('facts',{})
    result={}
    for k in sorted((local.keys() | common.keys()) - set(card.get('muted',()))):
        choices=[]
        if k in local:
            choices.append((card,local[k]))
        if k in common:
            choices.append(({'inherited':True},common[k]))
        source,f=max(choices,key=lambda pair:priority(*pair,count))
        origin='shared' if source.get('inherited') else 'override' if f.get('override') else 'local'
        result[k]=dict(value=f['value'],origin=origin,start=f.get('from'),end=f.get('to'),
                       passage=bool(f.get('spans')),scope=f.get('scope'))
        if origin=='override' and k in common:
            from character_store import restricted
            if restricted(f,count):
                result[k]['outside']=common[k]['value']
    agreement=result.get('agreement',{})
    if 'pronouns' in result and hidden_pronouns({agreement.get('value')},{result['pronouns']['value']}):
        del result['pronouns']
    return result


def freeze(conn, job, fingerprint, source, target, title, chapters, shared, terms):
    coll = collection(conn, shared)
    book_id = register(conn, fingerprint, source, target, title, chapters)
    book = book_row(conn, book_id)
    local = load_cards(conn, book_id)
    cards = with_canon(conn,book_id,coll['id'],local) if coll else local
    if not cards:
        raise CharacterError('none', 409)
    forms = {s.casefold() for c in cards for s in [c['name'], *c['aliases'], *(s['form'] for s in c.get('scopedForms',[]))]}
    canon = {t.source.casefold(): {'source': t.source, 'target': t.target, 'mode': t.mode, 'note':t.note}
             for t in terms if t.source.casefold() in forms}
    snapshot = {'rules':RULE_VERSION,'book':book_id,'revision':book['revision'],'collection':coll,'cards':cards,
                'canonical':canon,'textHash':book['text_hash']}
    conn.execute('INSERT INTO character_runs(translation_id,book_id,collection_id,snapshot) VALUES (?,?,?,?)',
                 (job, book_id, coll['id'] if coll else None, dump(snapshot)))
    conn.executemany('INSERT INTO character_run_terms VALUES (?,?)', ((job,k) for k in sorted(forms)))
    return snapshot


def has_run(conn, job):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='character_runs'").fetchone()
                and conn.execute('SELECT 1 FROM character_runs WHERE translation_id=?', (job,)).fetchone())


def acquire_worker(path, job):
    guard = GlossaryProgress(path, 'character-job-' + str(job), '', 0)
    try:
        guard.claim()
    except ProgressError:
        raise CharacterError('locked',409) from None
    return guard


@contextmanager
def worker_guard(path, job):
    guard = acquire_worker(path, job)
    try:
        yield
    finally:
        guard.release()


def worker_busy(conn, path, job):
    if not has_run(conn, job):
        return False
    try:
        with worker_guard(path, job):
            return False
    except CharacterError:
        return True


def claim_translation_worker(path, job):
    with closing(sqlite3.connect(path)) as conn:
        if not has_run(conn, job):
            return None
        guard = acquire_worker(path, job)
        try:
            with conn:
                conn.execute('BEGIN IMMEDIATE')
                row = conn.execute('SELECT status FROM translations WHERE id=?', (job,)).fetchone()
                if not row or row[0] == 'cancelled':
                    raise CharacterError('cancelled', 409)
                compatible(json.loads(conn.execute('SELECT snapshot FROM character_runs WHERE translation_id=?', (job,)).fetchone()[0]))
                conn.execute('UPDATE character_runs SET locked=1 WHERE translation_id=?', (job,))
        except BaseException:
            guard.release()
            raise
        return guard


def compatible(snapshot):
    from character_store import RETIRED
    if snapshot['rules']!=RULE_VERSION or any(RETIRED.intersection(card['facts']) for card in snapshot['cards']):
        raise CharacterError('legacy_snapshot', 409)
    return snapshot


def resume_snapshot(conn, job):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='character_runs'").fetchone():
        return None
    row = conn.execute('SELECT snapshot FROM character_runs WHERE translation_id=?',(job,)).fetchone()
    if not row:
        return None
    snapshot = compatible(json.loads(row[0]))
    updated = conn.execute("""UPDATE translations SET status='in_progress' WHERE id=?
                              AND status IN ('interrupted','error','in_progress','pending')""", (job,))
    if not updated.rowcount:
        raise CharacterError('locked', 409)
    conn.execute('UPDATE character_runs SET locked=1 WHERE translation_id=?', (job,))
    return snapshot


def render_block(cards, refs):
    from character_prepare import AGREEMENT
    concise={v:k for k,v in AGREEMENT.items() if k in ('masculine','feminine')}
    rows = []
    for ref in refs:
        row = {'mention':ref['forms'][0]}
        if 'occurrence' in ref:
            row['only occurrence in current text (1-based)'] = ref['occurrence']
        for card_id, field in ref['facts']:
            row[field] = cards[card_id]['facts'][field]['value']
            if ref.get('compact') and field=='agreement':
                row[field]=concise.get(row[field],row[field])
        rows.append(dump(row))
    return SHORT_HEADER + '\n'.join(rows) if rows else ''


def frozen_hints(conn, job, index=None):
    if not has_run(conn, job):
        return {}
    snapshot = json.loads(conn.execute('SELECT snapshot FROM character_runs WHERE translation_id=?', (job,)).fetchone()[0])
    compatible(snapshot)
    cards = {card['id']:card for card in snapshot['cards']}
    sql = 'SELECT chunk_index, context FROM character_chunk_context WHERE translation_id=?'
    args = (job,) if index is None else (job, index)
    result = {}
    for number, encoded in conn.execute(sql if index is None else sql+' AND chunk_index=?', args):
        block = render_block(cards, json.loads(encoded))
        if block:
            result[number] = block
    return result


def changes_since_draft(conn, job):
    if not has_run(conn, job):
        return None
    data = conn.execute('SELECT snapshot FROM character_runs WHERE translation_id=?', (job,)).fetchone()
    frozen = json.loads(data[0])
    _, changed, archived = card_changes(conn, frozen)
    return {'changed':len(changed),'archived':archived}


def card_changes(conn, frozen):
    current = load_cards(conn, frozen['book'])
    archived = False
    if frozen['collection']:
        cid = frozen['collection']['id']
        coll = conn.execute('SELECT archived FROM character_collections WHERE id=?', (cid,)).fetchone()
        archived = not coll or bool(coll[0])
        if not archived:
            current = with_canon(conn,frozen['book'],cid,current)
    old = {c['id']:c for c in frozen['cards']}
    new = {c['id']:c for c in current}
    return current, {i for i in old.keys() | new.keys() if old.get(i) != new.get(i)}, archived


class Scenes:
    def __init__(self, snapshot, chapters, chunks, chapter_map):
        compatible(snapshot)
        if digest(chapters) != snapshot['textHash']:
            raise CharacterError('source_changed',409)
        self.snapshot = snapshot
        self.chapter_count = len(chapters)
        self.cards = {c['id']:c for c in snapshot['cards']}
        self.owners = defaultdict(set)
        self.lowercase_forms = set()
        self.groups = defaultdict(list)
        self.bounded = defaultdict(set)
        from character_identity import book_form, competing_title, terms
        personal=defaultdict(set)
        for card in self.cards.values():
            root = card
            while root.get('parent'):
                root = self.cards[root['parent']]
            self.groups[root['id']].append(card)
            global_forms = list(card['aliases'])
            if not card.get('nameScoped'):
                global_forms.append(card['name'])
            for word in terms(card['name']):
                personal[word].add(root['id'])
            global_forms=[f for f in global_forms if book_form(card,f) and not root.get('nameScoped')]
            for entry in card.get('scopedForms',[]):
                self.bounded[entry['form'].casefold()].add(root['id'])
            for form in global_forms:
                self.owners[form.casefold()].add(root['id'])
                if form.islower():
                    self.lowercase_forms.add(form.casefold())
        # A second full name may be known even if its owner has no short alias.
        book_text='\n'.join(chapters)
        for form,owners in list(self.owners.items()):
            if personal[form]-owners or competing_title(form,book_text):
                self.bounded[form].update(owners)
                del self.owners[form]
        self.forms = [(re.compile(r'(?<!\w)'+re.escape(f)+r'(?!\w)',re.I),ids)
                      for f,ids in self.owners.items()]
        self.positions = []
        cursor = defaultdict(int)
        for chunk, chapter in zip(chunks, chapter_map):
            part = chunk.strip()
            pos = chapters[chapter].find(part,cursor[chapter]) if part else -1
            if pos < 0 and part.endswith('.'):
                part = part[:-1]
                pos = chapters[chapter].find(part,cursor[chapter]) if part else -1
            self.positions.append((chapter + 1,pos,pos+len(part)))
            if pos >= 0:
                cursor[chapter] = pos+len(part)

    def split_position(self, index, original, parts):
        chapter,start,_=self.positions[index]
        spans=[]
        cursor=0
        for part in parts:
            at=original.find(part,cursor)
            offset=start+at if start>=0 and at>=0 else -1
            spans.append((chapter,offset,offset+len(part)))
            cursor=at+len(part)
        self.positions[index:index+1]=spans

    def select(self, index, text, previous="", terminology="", *, trace=None):
        chapter, start, end = self.positions[index]
        def skipped(root, reason, field='', form=''):
            if trace is not None:
                entry=[root,reason,field,form]
                if entry not in trace.setdefault('omitted',[]):
                    trace['omitted'].append(entry)
        # Longer forms own their span, so "Alex Carter" doesn't also activate
        # an unrelated character whose visible name happens to be "Carter".
        hits = [(m.start(), -len(m.group()), m.group(), ids) for regex,ids in self.forms for m in regex.finditer(text)]
        scoped_names=set()
        # Merge owners at a specific source occurrence before eliminating overlaps.
        # A bare surname cannot claim part of someone else's full name.
        claims=defaultdict(set)
        callsigns=set()
        for root,group in self.groups.items():
            for card in group:
                for item in card.get('scopedForms',[]):
                    if item['chapter']!=chapter:
                        continue
                    form=item['form']
                    scoped_names.add(form.casefold())
                    pattern=r'(?<!\w)'+re.escape(form)+r'(?!\w)'
                    for m in re.finditer(pattern,text,re.I):
                        span=(m.start(),-len(m.group()),m.group())
                        owners=claims[span]
                        if item['scope']=='chapter' or (start>=0 and item['offset']<=start+m.start()
                                and start+m.end()<=item['offset']+len(item['quote'])):
                            owners.add(root)
                            if item['kind']=='callsign' and item['scope']=='passage':
                                callsigns.add(span)
        if scoped_names:
            for pos,size,form,owners in hits:
                claims[pos,size,form].update(owners)
            hits=[(*span,owners) for span,owners in claims.items()]
        from character_identity import role
        if trace is not None:
            folded=text.casefold()
            for form,roots in self.bounded.items():
                # An unrelated "sir" elsewhere in the book is not a candidate.
                if form in folded and form not in scoped_names and form not in self.owners and not role(form) and re.search(
                        r'(?<!\w)'+re.escape(form)+r'(?!\w)',text,re.I):
                    for root in roots:
                        skipped(root,'scope',form=form)
        matches = defaultdict(list)
        scoped_owners=defaultdict(set)
        consumed = 0
        for offset,neg_size,form,ids in sorted(hits,key=lambda h:(h[0],h[1])):
            if offset < consumed:
                for owner in ids:
                    skipped(owner,'longer',form=form)
                continue
            if not ids:
                for owner in self.bounded[form.casefold()]:
                    skipped(owner,'scope',form=form)
                # An ungrounded title must not hide an independently
                # approved surname of the same, unique owner.
                prefix,_,last=form.rpartition(' ')
                if (prefix and role(prefix) and len(self.bounded[form.casefold()])==1
                        and self.owners.get(last.casefold())==self.bounded[form.casefold()]):
                    continue
            elif form.casefold() in self.owners:
                # A second scoped owner prevents global surname matching.
                ids=ids | self.bounded.get(form.casefold(),set())
            consumed = offset-neg_size
            if (form.isalpha() and form.islower()
                    and form.casefold() not in self.lowercase_forms and
                    (form.casefold() not in scoped_names or form.casefold() in self.owners)):
                for owner in ids:
                    skipped(owner,'case',form=form)
                continue
            if form.casefold() in scoped_names:
                scoped_owners[form.casefold()].update(ids or {None})
            if len(ids)==1:
                matches[next(iter(ids))].append(form)
            elif ids:
                for owner in ids:
                    skipped(owner,'ambiguous',form=form)
        ambiguous={f for f,owners in scoped_owners.items() if len(owners)>1}
        # A transferred callsign can also designate the label itself. Restrict
        # the hint to the single proven occurrence, counting the current chunk
        # only. Never choose between competing people or expose the quotation.
        positions={}
        for key in list(ambiguous):
            owners=scoped_owners[key]
            if None not in owners or len(owners)!=2 or key in self.owners:
                continue
            spans=sorted(span for span in claims if span[2].casefold()==key)
            bound=[span for span in spans if claims[span]]
            if len(bound)==1 and bound[0] in callsigns and len(claims[bound[0]])==1:
                positions[key]=spans.index(bound[0])+1
                ambiguous.remove(key)
        if ambiguous:
            for root,forms in matches.items():
                for f in forms:
                    if f.casefold() in ambiguous:
                        skipped(root,'ambiguous',form=f)
            matches=defaultdict(list,{r:[f for f in forms if f.casefold() not in ambiguous] for r,forms in matches.items()})
        anchored = defaultdict(set)
        for root, group in self.groups.items():
            anchors = [q for c in group for q in c['evidence'] if q['field']=='mention' and q['chapter']==chapter
                       and start>=0 and start<=q['offset'] and q['offset']+len(q['quote'])<=end]
            for q in anchors:
                if not re.fullmatch(r"[\w’' -]{1,60}",q['quote']):
                    continue
                if len(q['quote']) <= 80:
                    anchored[(q['offset'],q['quote'])].add(root)
        for (_,visible), ids in anchored.items():
            if len(ids) == 1 and visible.casefold() not in ambiguous and visible.casefold() not in positions:
                root = next(iter(ids))
                if not matches[root]:
                    matches[root].append(visible)
        # Selection is independent of the connection. The renderer measures
        # the complete prompt and may split a scene before any dispatch.
        if trace is not None:
            trace['chapter']=chapter
        dialogue = any(mark in text for mark in ('"', '“', '«', '—'))
        candidates = []
        for root, forms in matches.items():
            forms = list(dict.fromkeys(forms))
            for f in forms:
                if self.snapshot['canonical'].get(f.casefold(),{}).get('note'):
                    skipped(root,'note',form=f)
            forms=[f for f in forms if not self.snapshot['canonical'].get(f.casefold(),{}).get('note')]
            forms.sort(key=role)
            if not forms or self.snapshot['canonical'].get(forms[0].casefold(),{}).get('note'):
                continue
            values = defaultdict(set)
            sources = defaultdict(list)
            ranks = defaultdict(int)
            muted={k for c in self.groups[root] for k in c.get('muted',())}
            for card in self.groups[root]:
                for field, fact in card['facts'].items():
                    if field in muted:
                        skipped(root,'muted',field)
                        continue
                    if field=='address' and not re.search(
                            r'(?<!\w)'+re.escape(fact['value'])+r'(?!\w)',text,re.I):
                        skipped(root,'address',field)
                        continue
                    if field=='identity':
                        skipped(root,'private',field)
                        continue
                    spans=fact.get('spans')
                    if spans and not any(q['chapter']==chapter and start>=0 and start<=q['offset'] and q['offset']+len(q['quote'])<=end for q in spans):
                        skipped(root,'scope',field)
                        continue
                    if fact.get('from',chapter) <= chapter <= fact.get('to',chapter):
                        rank = priority(card,fact,self.chapter_count)
                        if rank < ranks[field]:
                            skipped(root,'priority',field)
                            continue
                        if rank > ranks[field]:
                            if ranks[field]:
                                skipped(root,'priority',field)
                            values[field].clear()
                            sources[field].clear()
                            ranks[field]=rank
                        values[field].add(fact['value'])
                        sources[field].append((card['id'],field))
                    else:
                        skipped(root,'scope',field)
            if values['pronouns']:
                # An explicit neutral exception must not leak gender via the pronoun hint.
                if hidden_pronouns(values['agreement'],values['pronouns']):
                    values.pop('pronouns')
                    skipped(root,'neutral','pronouns')
            if not any(c['facts'] for c in self.groups[root]):
                skipped(root,'noGrammar')
            if not dialogue and 'address' in values:
                skipped(root,'address','address')
            candidates.append((root, forms, values, sources, {}))

        fields = ['agreement','pronouns','number']
        if dialogue:
            fields.append('address')
        for root, forms, values, _, row in candidates:
            for field in fields:
                if len(values[field])==1:
                    row['mention']=forms[0]
                    row[field]=next(iter(values[field]))
                elif values[field]:
                    skipped(root,'conflict',field)
        evidence = []
        for root, forms, _, sources, row in candidates:
            if row:
                recorded = [forms[0]]
                evidence.append({'character':root, 'forms':recorded,
                                 'facts':[source for k in row for source in sources.get(k,[])]})

        # Show only independent, visible spellings. Never expand a mention to
        # a hidden name or send an alias list that reveals a shared identity.
        for root, forms, _, sources, row in candidates:
            grammar = {k:row[k] for k in ('agreement','pronouns','number') if k in row}
            if not grammar:
                continue
            seen = {forms[0].casefold()}
            for form in forms[1:]:
                key = form.casefold()
                if (role(form) or (
                        key.endswith(' '+forms[0].casefold()) and role(form[:-len(forms[0])].strip()))):
                    skipped(root,'secondary',form=form)
                    continue
                if key in seen or self.snapshot['canonical'].get(key,{}).get('note'):
                    continue
                seen.add(key)
                if re.search(r'(?<!\w)'+re.escape(key)+r'(?!\w)',forms[0].casefold()):
                    continue
                evidence.append({'character':root,'forms':[form],
                                 'facts':[source for k in grammar for source in sources[k]]})
        for ref in evidence:
            key=ref['forms'][0].casefold()
            if key in positions:
                ref['occurrence']=positions[key]
        block=render_block(self.cards,evidence)
        if trace is not None:
            trace['used']=len(block.encode())
        return block, evidence
