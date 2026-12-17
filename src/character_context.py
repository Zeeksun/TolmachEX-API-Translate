"""Freeze a book's reviewed character context and select only grounded scene participants."""
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing, contextmanager
from glossary_progress import GlossaryProgress, ProgressError

from character_store import attach_overlays, CharacterError, book_row, collection, digest, dump, load_cards, register, shared_cards

RULE_VERSION = 8
OVERRIDE_PRIORITY = 7
REFERENCE_HEADER = 'Character references for agreement. Preserve the visible designation and the speaker’s wording. Do not reveal identities.\n'
SHORT_HEADER = 'Use these genders for verbs even for ambiguous names. Never reveal identities.\n'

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


def extend_draft_locks(conn):
    conn.execute('DROP TRIGGER character_run_done')
    conn.execute(next(sql for sql in SCHEMA if 'CREATE TRIGGER character_run_done ' in sql))
    conn.execute("""UPDATE character_runs SET locked=1 WHERE translation_id IN
                    (SELECT id FROM translations WHERE status='stage1_completed')""")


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


def with_canon(conn, book, cid, local, rules=RULE_VERSION):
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
                   (rules<8 or not owner['facts'][k].get('override')) and
                   owner['facts'][k]['value']==shared['facts'][k]['value'] for k in overlap):
                for k,v in shared['facts'].items():
                    if rules>=8:
                        # Keep a compact linked entry without losing the source
                        # or confusing identical values with local exceptions.
                        owner['facts'][k]=dict(v,seriesId=shared['id'],alsoLocal=k in overlap,
                                               **{'from':1,'to':count})
                    else:
                        owner['facts'].setdefault(k,dict(v,**{'from':1,'to':count}))
                continue
        extra.append(shared)
    return local+extra


def priority(card, fact, count, rules):
    from character_store import restricted
    narrow = restricted(fact,count)
    specificity = 2 if fact.get('spans') else int(narrow)
    if fact.get('override'):
        return OVERRIDE_PRIORITY + specificity
    if rules>=7 and (card.get('inherited') or fact.get('seriesId')):
        # A local limit describes where a fact holds, not permission to replace canon.
        return 6
    if narrow:
        return 3 + specificity
    if card.get('inherited') or fact.get('author')=='user':
        # A legacy manual disagreement has no explicit winner. Abstain.
        return 2
    return 1


def hidden_pronouns(agreement, pronouns):
    from character_prepare import AGREEMENT
    from character_catalog import family
    return bool(agreement & {'neutral',AGREEMENT['neutral']} and
                any(family(word) in (0,1) for v in pronouns for word in re.findall(r'\w+',v)))


def effective(card, count):
    """Preview the normal winner and any local exception outside a given scene."""
    local=card['facts']
    common=card.get('common',{}).get('facts',{})
    result={}
    for k in sorted(local.keys() | common.keys()):
        choices=[]
        if k in local:
            choices.append((card,local[k]))
        if k in common:
            choices.append(({'inherited':True},common[k]))
        source,f=max(choices,key=lambda pair:priority(*pair,count,RULE_VERSION))
        origin='shared' if source.get('inherited') else 'override' if f.get('override') else 'local'
        result[k]=dict(value=f['value'],origin=origin,start=f.get('from'),end=f.get('to'),
                       passage=bool(f.get('spans')),scope=f.get('scope'))
        if origin=='override' and k in common:
            from character_store import restricted
            if restricted(f,count):
                result[k]['outside']=common[k]['value']
    agreement=result.get('agreement',{})
    if (agreement.get('origin')=='override' and 'pronouns' in result and
            hidden_pronouns({agreement['value']},{result['pronouns']['value']})):
        from character_store import restricted
        if restricted(local['agreement'],count):
            result['pronouns']['outsideOnly']=True
        else:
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
    if any(RETIRED.intersection(card['facts']) for card in snapshot['cards']):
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


def render_block(cards, rules, refs):
    rows = []
    for ref in refs:
        row = {'mention':ref['forms'][0]}
        for card_id, field in ref['facts']:
            row[field] = cards[card_id]['facts'][field]['value']
        rows.append(dump(row))
    return (SHORT_HEADER if rules>=8 else REFERENCE_HEADER) + '\n'.join(rows) if rows else ''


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
        block = render_block(cards, snapshot['rules'], json.loads(encoded))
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
            current = with_canon(conn,frozen['book'],cid,current,frozen['rules'])
    old = {c['id']:c for c in frozen['cards']}
    new = {c['id']:c for c in current}
    return current, {i for i in old.keys() | new.keys() if old.get(i) != new.get(i)}, archived


class Scenes:
    def __init__(self, snapshot, chapters, chunks, chapter_map):
        compatible(snapshot)
        if snapshot['rules'] not in (1, 2, 3, 4, 5, 6, 7, RULE_VERSION) or digest(chapters) != snapshot['textHash']:
            raise CharacterError('source_changed',409)
        self.snapshot = snapshot
        self.chapter_count = len(chapters)
        self.cards = {c['id']:c for c in snapshot['cards']}
        self.owners = defaultdict(set)
        self.lowercase_forms = set()
        self.groups = defaultdict(list)
        self.bounded = defaultdict(set)
        self.modern = snapshot['rules'] >= 8
        for card in self.cards.values():
            root = card
            while root.get('parent'):
                root = self.cards[root['parent']]
            self.groups[root['id']].append(card)
            global_forms = list(card['aliases'])
            if not card.get('nameScoped'):
                global_forms.append(card['name'])
            if self.modern:
                from character_identity import book_form
                global_forms=[f for f in global_forms if book_form(card,f) and not root.get('nameScoped')]
                for entry in card.get('scopedForms',[]):
                    self.bounded[entry['form'].casefold()].add(root['id'])
            elif self.snapshot['rules']>=6:
                from character_drafts import context_only
                bounded={f['form'].casefold() for f in card.get('scopedForms',[])}
                global_forms=[f for f in global_forms if f.casefold() not in bounded and not context_only(f,'en')]
            for form in global_forms:
                self.owners[form.casefold()].add(root['id'])
                if form.islower():
                    self.lowercase_forms.add(form.casefold())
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

    def select(self, index, text, previous, terminology, context_window=8192, *, trace=None):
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
        if self.snapshot['rules']>=4:
            # Merge owners at a specific source occurrence before eliminating overlaps.
            # A bare surname cannot claim part of someone else's full name.
            claims=defaultdict(set)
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
            if scoped_names:
                for pos,size,form,owners in hits:
                    claims[pos,size,form].update(owners)
                hits=[(*span,owners) for span,owners in claims.items()]
        if self.modern:
            from character_identity import collective, role
        if self.modern and trace is not None:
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
            if self.modern:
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
            if (self.snapshot['rules'] >= 3 and form.isalpha() and form.islower()
                    and form.casefold() not in self.lowercase_forms and
                    (form.casefold() not in scoped_names or self.modern and form.casefold() in self.owners)):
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
                if self.snapshot['rules']>=4 and not re.fullmatch(r"[\w’' -]{1,60}",q['quote']):
                    continue
                if len(q['quote']) <= 80:
                    anchored[(q['offset'],q['quote'])].add(root)
        for (_,visible), ids in anchored.items():
            if len(ids) == 1:
                root = next(iter(ids))
                if not matches[root]:
                    matches[root].append(visible)
        # One byte per token is conservative for an unknown tokenizer. Reserve
        # space for the existing instructions, text and generated translation.
        free = context_window - 600 - len((text+previous+terminology).encode()) - max(512, 2*len(text.encode()))
        if trace is not None:
            trace.update(free=free,chapter=chapter)
        if free < 80:
            for root in matches:
                skipped(root,'budget')
            return '', []
        header = SHORT_HEADER if self.modern else REFERENCE_HEADER
        # Start near 192 tokens; allow dense scenes more room. Use bytes as an
        # upper-bound estimate for the hard remaining-window constraint.
        budget = min(free, max(384, len(header.encode()) + len(matches)*100))
        used = len(header.encode())
        dialogue = any(mark in text for mark in ('"', '“', '«', '—'))
        candidates = []
        for root, forms in matches.items():
            if self.modern:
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
            for card in self.groups[root]:
                for field, fact in card['facts'].items():
                    if field=='address' and self.snapshot['rules']>=5 and not re.search(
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
                        if self.snapshot['rules']>=6:
                            rank = priority(card,fact,self.chapter_count,self.snapshot['rules'])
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
            if self.snapshot['rules']>=7 and ranks['agreement']>=OVERRIDE_PRIORITY and values['pronouns']:
                # An explicit neutral exception must not leak gender via the pronoun hint.
                if hidden_pronouns(values['agreement'],values['pronouns']):
                    values.pop('pronouns')
                    skipped(root,'neutral','pronouns')
            if not any(c['facts'] for c in self.groups[root]):
                skipped(root,'noGrammar')
            if not dialogue and 'address' in values:
                skipped(root,'address','address')
            candidates.append((root, forms, values, sources, {}))

        # Give all grounded speakers their agreement information before
        # spending the remaining space on forms of address.
        fields = ['agreement', 'pronouns', 'number']
        if dialogue:
            fields.append('address')
        if self.modern:
            def tier(c):
                return 2 if collective(self.cards[c[0]]['name']) else int(role(c[1][0]))
            batches=[[c for c in candidates if tier(c)==level] for level in range(3)]
        else:
            batches=[candidates]
        for batch,field in ((batch,field) for batch in batches for field in fields):
            limit = budget
            if self.snapshot['rules'] >= 2 and field in ('agreement', 'pronouns', 'number'):
                limit = free
            for root, forms, values, _, row in batch:
                if len(values[field]) != 1:
                    if values[field]:
                        skipped(root,'conflict',field)
                    continue
                proposed = {**row, 'mention':forms[0], field:next(iter(values[field]))}
                cost = len(dump(proposed).encode()) - (len(dump(row).encode()) if row else -1)
                if used + cost <= limit:
                    row.update(proposed)
                    used += cost
                else:
                    skipped(root,'budget',field,forms[0])
        rows, evidence = [], []
        for root, forms, _, sources, row in candidates:
            if row:
                rows.append(dump(row))
                recorded = [forms[0]] if self.snapshot['rules'] >= 3 else list(dict.fromkeys(forms))
                evidence.append({'character':root, 'forms':recorded,
                                 'facts':[source for k in row for source in sources.get(k,[])]})

        if self.snapshot['rules'] >= 3:
            # Show only independent, visible spellings. Never expand a mention to
            # a hidden name or send an alias list that reveals a shared identity.
            limit = min(free, used + budget)
            for root, forms, _, sources, row in candidates:
                grammar = {k:row[k] for k in ('agreement','pronouns','number') if k in row}
                if not grammar:
                    continue
                seen = {forms[0].casefold()}
                for form in forms[1:]:
                    key = form.casefold()
                    if self.modern and (role(form) or (
                            key.endswith(' '+forms[0].casefold()) and role(form[:-len(forms[0])].strip()))):
                        skipped(root,'secondary',form=form)
                        continue
                    if key in seen or self.snapshot['canonical'].get(key,{}).get('note'):
                        continue
                    seen.add(key)
                    if re.search(r'(?<!\w)'+re.escape(key)+r'(?!\w)',forms[0].casefold()):
                        continue
                    line = dump({'mention':form, **grammar})
                    cost = len(line.encode()) + 1
                    if used + cost <= limit:
                        used += cost
                        rows.append(line)
                        evidence.append({'character':root,'forms':[form],
                                         'facts':[source for k in grammar for source in sources[k]]})
                    else:
                        skipped(root,'budget',form=form)
        if trace is not None:
            trace['used']=used if rows else 0
        return (header+'\n'.join(rows) if rows else ''), evidence
