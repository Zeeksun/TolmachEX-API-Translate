"""HTTP interface for the optional, book-scoped character editor."""
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile

from flask import Blueprint, jsonify, request
from languages import LANG_NAMES
import character_store as store
import character_context
import character_publish
import character_exchange
import character_prepare_api
import shared_glossary


def register(app, db_path, upload_dir, read_book, upload_error, key_lookup, shutdown):
    api = Blueprint('characters', __name__, url_prefix='/api/characters')

    @api.errorhandler(store.CharacterError)
    def invalid(exc):
        return jsonify(error_code=exc.code), exc.status

    @api.errorhandler(sqlite3.Error)
    @api.errorhandler(OSError)
    def unavailable(exc):
        app.logger.warning('Character storage error: %s', type(exc).__name__)
        return jsonify(error_code='storage'), 503

    @api.get('/books')
    def books():
        with store.connection(db_path()) as conn:
            rows = conn.execute('SELECT id,title,source_lang,target_lang,fingerprint FROM character_books ORDER BY title,id')
            return jsonify(books=[dict(r) for r in rows], languages=LANG_NAMES)

    @api.post('/books')
    def open_book():
        file = request.files.get('file')
        source = request.form.get('sourceLanguage')
        target = request.form.get('targetLanguage')
        if not file or source not in LANG_NAMES or target not in LANG_NAMES:
            raise store.CharacterError('invalid')
        with tempfile.TemporaryDirectory(dir=upload_dir()) as folder:
            try:
                text, chapters, title, _, _, path = read_book(file, source, upload_folder=folder)
            except upload_error:
                raise store.CharacterError('source') from None
            with open(path, 'rb') as uploaded:
                fingerprint = hashlib.file_digest(uploaded, 'sha256').hexdigest() if hasattr(hashlib, 'file_digest') else None
                if fingerprint is None:
                    hasher = hashlib.sha256()
                    for block in iter(lambda: uploaded.read(1024 * 1024), b''):
                        hasher.update(block)
                    fingerprint = hasher.hexdigest()
            with store.connection(db_path()) as conn:
                book_id = store.register(conn, fingerprint, source, target, title or Path(file.filename).name, chapters or [text])
        return jsonify(id=book_id)

    @api.get('/books/<book_id>')
    def get_book(book_id):
        with store.connection(db_path()) as conn:
            conn.execute('BEGIN')
            shared = request.args.get('shared')
            detail = store.details(conn, book_id, shared)
            character_publish.project(conn, detail, shared)
            return jsonify(detail)

    @api.get('/books/<book_id>/chapter/<int:number>')
    def chapter(book_id, number):
        with store.connection(db_path()) as conn:
            chapters = json.loads(store.book_row(conn, book_id)['chapters'])
            if not 1 <= number <= len(chapters):
                raise store.CharacterError('range')
            return jsonify(text=chapters[number - 1])

    @api.post('/books/<book_id>/<action>')
    def change(book_id, action):
        with store.connection(db_path()) as conn:
            payload = request.get_json(silent=True)
            item = store.change(conn, book_id, action, payload)
            if action in ('create','save'):
                character_publish.edit_local_term(conn, store.book_row(conn,book_id), payload)
            return jsonify(id=item, revision=store.book_row(conn, book_id)['revision'])

    @api.post('/books/<book_id>/sync/<operation>')
    def synchronize(book_id, operation):
        if operation not in ('preview', 'apply'):
            raise store.CharacterError('invalid')
        with store.connection(db_path()) as conn:
            return jsonify(store.sync(conn, book_id, request.args.get('shared'), request.get_json(silent=True), operation == 'apply'))

    @api.post('/runs/<int:job>/release')
    def release(job):
        with character_context.worker_guard(db_path(), job), store.connection(db_path()) as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT status FROM translations WHERE id=?',(job,)).fetchone()
            if row is None or row[0] != 'interrupted':
                raise store.CharacterError('locked',409)
            if not conn.execute('SELECT 1 FROM character_runs WHERE translation_id=? AND locked=1',(job,)).fetchone():
                raise store.CharacterError('invalid',409)
            conn.execute("UPDATE translations SET status='cancelled' WHERE id=?",(job,))
        return jsonify(released=True)

    @api.get('/selection')
    def selection():
        with store.connection(db_path()) as conn:
            conn.execute('BEGIN')
            source,target = request.args.get('sourceLanguage'),request.args.get('targetLanguage')
            name = request.args.get('shared')
            token = character_context.selection(conn,request.args.get('fingerprint'),source,target,(name,source,target) if name else None)
            owner=conn.execute('SELECT id,chapters FROM character_books WHERE fingerprint=? AND source_lang=? AND target_lang=?',
                               (request.args.get('fingerprint'),source,target)).fetchone()
            if owner:
                cards=store.details(conn,owner['id'],name)['cards']
                available=character_context.book_has_references(cards,json.loads(owner['chapters']))
            else:
                coll=store.collection(conn,(name,source,target)) if name else None
                available=bool(coll and conn.execute('SELECT 1 FROM character_shared_cards WHERE collection_id=? LIMIT 1',
                                                     (coll['id'],)).fetchone())
            return jsonify(token=token,available=available,needsBook=bool(available and not owner))

    @api.get('/exchange/export')
    def export_cards():
        with store.connection(db_path()) as conn:
            return jsonify(character_exchange.export(conn,request.args))

    @api.post('/exchange/<operation>')
    def import_cards(operation):
        if operation not in ('preview','apply'):
            raise store.CharacterError('invalid')
        with store.connection(db_path()) as conn:
            return jsonify(character_exchange.imported(conn,request.args,request.get_json(silent=True),operation=='apply'))

    @api.get('/shared')
    def shared():
        with store.connection(db_path()) as conn:
            conn.execute('BEGIN')
            scope = (request.args.get('name'), request.args.get('sourceLanguage'), request.args.get('targetLanguage'))
            coll = store.collection(conn, scope)
            cards = store.shared_cards(conn, coll['id'])
            store.annotate_glossary_forms(cards, {t.source.casefold(): t.target for t in shared_glossary.load(conn, scope)})
            return jsonify(collection=coll, cards=cards, sharedRevision=shared_glossary.revision(conn,scope))

    @api.post('/shared/<action>')
    def edit_shared(action):
        with store.connection(db_path()) as conn:
            scope = (request.args.get('name'), request.args.get('sourceLanguage'), request.args.get('targetLanguage'))
            return jsonify(id=character_publish.edit_shared(conn,scope,action,request.get_json(silent=True)))

    character_prepare_api.routes(api,db_path,key_lookup,shutdown)
    app.register_blueprint(api)
