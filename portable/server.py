"""Loopback transport and persistence for the Portable shell."""

import hmac
import re
import secrets
import sqlite3
import tempfile
import threading
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from flask import Blueprint, abort, g, jsonify, request, send_file
from werkzeug.serving import WSGIRequestHandler, make_server

from components import Components, EVALUATION_GROUPS, GROUPS, InstallationError
from localization import LANGUAGES
from paths import read_json, write_json
from settings_schema import normalized_workflow, validate_changes
from settings_store import SettingsError, SettingsStore
from updates import UpdateError


PREFERENCE_KEYS = {
    'translationContextWindow', 'characterTimeout',
    'theme', 'interfaceLanguage', 'activeTranslationId', 'workspaceSourceLanguage', 'workspaceTargetLanguage',
    'workspaceGenre', 'refinementMode', 'translationModel', 'entityModel', 'judgeModel',
    'refinementModel', 'verifierModel', 'glossaryModel', 'generalInstructModel', 'translationBackend',
    'glossaryBackend', 'glossaryApiIndependentMigrationV1', 'frontierProvider', 'useCharacterCards',
    'frontierBaseUrl', 'frontierApiFormat', 'frontierApiReasoningEffort', 'characterExtractor', 'characterReviewer',
}
PREFERENCE_PATTERN = re.compile(
    r'(?:translation|glossary)Api(?:BaseUrl|Format|Model|ReasoningEffort)'
    r'|(?:frontierModel|sharedGlossary|sharedGlossaryMarks):[A-Za-z0-9:_-]{1,160}'
)


def allowed_preference(key, value):
    if key not in PREFERENCE_KEYS and not PREFERENCE_PATTERN.fullmatch(key):
        return False
    if value is not None and (not isinstance(value, str) or len(value) > 400_000):
        return False
    if key in ('characterExtractor', 'characterReviewer'):
        return value is None or value == 'api' or bool(re.fullmatch(r'ollama:[a-zA-Z0-9._:/-]{1,180}', value))
    if key == 'useCharacterCards':
        return value in (None, 'true', 'false')
    if key == 'interfaceLanguage':
        return value is None or value in LANGUAGES
    if value and key.lower().endswith('baseurl'):
        from urllib.parse import urlsplit

        try:
            url = urlsplit(value)
            return (url.scheme in ('https', 'http') and bool(url.hostname)
                    and not (url.username or url.password or url.query or url.fragment))
        except ValueError:
            return False
    return True


class QuietHandler(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


class DesktopServer:
    def __init__(self, backend, root, updates=None):
        self.backend = backend
        self.app = backend.app
        self.root = root
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.stop_requested = False
        self.update_restart = threading.Event()
        self.updates = updates
        self.active_requests = 0
        self.preferences_file = root / 'config' / 'preferences.json'
        self.preferences = read_json(self.preferences_file, {})
        if not isinstance(self.preferences, dict):
            self.preferences = {}
        self.settings_store = SettingsStore(root / 'config')
        self.components = Components(root, self.busy, trial=bool(updates and updates.trial))
        self.app.before_request_funcs.setdefault(None, []).insert(0, self.before_request)
        self.app.after_request(self.after_request)
        self.app.teardown_request(self.teardown_request)
        api = Blueprint('portable', __name__, url_prefix='/api/portable')
        api.add_url_rule('/preferences', view_func=self.prefs, methods=['GET', 'POST'])
        api.add_url_rule('/settings', view_func=self.settings, methods=['GET', 'POST'])
        api.add_url_rule('/document', view_func=self.document, methods=['GET', 'PUT', 'DELETE'])
        api.add_url_rule('/components', view_func=self.component_list)
        api.add_url_rule('/components/<group>/<action>', view_func=self.component_action, methods=['POST'])
        if updates:
            api.add_url_rule('/update', view_func=self.update_status)
            api.add_url_rule('/update/<action>', view_func=self.update_action, methods=['POST'])
        self.app.register_blueprint(api)
        self.http = make_server('127.0.0.1', 0, self.app, threaded=True,
                                request_handler=QuietHandler)
        self.host = f'127.0.0.1:{self.http.server_port}'
        self.origin = 'http://' + self.host
        self.thread = threading.Thread(target=self.http.serve_forever, name='tolmach-http', daemon=True)

    def before_request(self):
        signature = request.headers.get('X-Tolmach-Session', '')
        if (request.host != self.host or request.remote_addr != '127.0.0.1'
                or not hmac.compare_digest(signature.encode('utf-8'), self.token.encode('ascii'))
                or request.headers.get('Origin', self.origin) != self.origin
                or request.headers.get('Sec-Fetch-Site') == 'cross-site'):
            abort(403)
        mutating = request.method not in ('GET', 'HEAD', 'OPTIONS')
        update_control = request.endpoint == 'portable.update_action'
        group = None
        if request.endpoint == 'prepare' and request.form.get('glossaryBackend', 'ollama') == 'ollama':
            group = 'local-glossary'
        if request.endpoint == 'evaluate':
            group = EVALUATION_GROUPS.get(request.view_args['test_name'])
        with self.lock:
            if mutating and (self.stop_requested or
                             (self.updates and self.updates.validating and not update_control)):
                abort(503)
            if group and not self.components.ready(group):
                entry = self.components.describe(group)
                return jsonify({'error': 'This feature requires ' + entry['name'] + '.', 'component': entry}), 428
            if mutating and not update_control and request.endpoint != 'portable.component_action':
                self.active_requests += 1
                g.portable_request = True
        g.portable_api_key = self.api_key

    def after_request(self, response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "frame-src 'self' blob:; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'"
        )
        return response

    def teardown_request(self, error):
        if g.pop('portable_request', False):
            with self.lock:
                self.active_requests -= 1

    def busy(self):
        with self.lock, self.backend.RUN_PAUSE_LOCK:
            return bool(self.active_requests or self.backend.RUN_PAUSE_EVENTS or
                        any(t.name in ('tolmachex-character-preparation','tolmachex-character-verification') for t in threading.enumerate()))

    def begin_shutdown(self):
        with self.lock, self.backend.RUN_PAUSE_LOCK:
            self.stop_requested = True
            self.backend.SHUTDOWN_REQUESTED.set()
            for event in self.backend.RUN_PAUSE_EVENTS.values():
                event.set()
            for event in getattr(self.backend, 'PREPARE_CANCEL', {}).values():
                event.set()  # Wake the paid glossary worker during retry backoff.
        self.components.cancel()

    def close(self):
        self.begin_shutdown()
        self.http.shutdown()
        self.thread.join()
        self.http.server_close()
        if self.components.worker:
            self.components.worker.join()
        if self.updates:
            self.updates.shutdown()

    def update_status(self):
        return jsonify(self.updates.status(consume_result=True))

    def update_action(self, action):
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            abort(400)
        try:
            with self.lock:
                if self.stop_requested:
                    abort(503)
                if action == 'boot':
                    if self.updates.validating:
                        self.confirm_update_boot()
                elif self.updates.validating:
                    raise UpdateError('unavailable')
                elif action == 'download' and payload.get('confirmed') is True:
                    self.updates.start(payload.get('version'))
                elif action == 'cancel':
                    self.updates.cancel()
                elif action == 'install' and payload.get('confirmed') is True:
                    if self.busy() or self.components.installing or self.character_update_blocked():
                        raise UpdateError('busy')
                    self.updates.handoff()
                    self.begin_shutdown()
                    self.update_restart.set()
                else:
                    abort(400)
        except UpdateError as exc:
            return jsonify({'error': str(exc)}), 409
        return jsonify(self.updates.status())

    def character_update_blocked(self):
        path = getattr(self.backend, 'DB_PATH', None)
        if path is None:
            return False
        try:
            with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro', uri=True)) as db:
                exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='character_runs'").fetchone()
                if exists and db.execute('SELECT 1 FROM character_runs WHERE locked=1 LIMIT 1').fetchone():
                    return True
                from character_prepare_api import update_blocked
                return update_blocked(path, db)
        except sqlite3.Error:
            raise UpdateError('busy') from None

    def confirm_update_boot(self):
        for path, query in (
            (self.backend.DB_PATH, 'SELECT id, status FROM translations LIMIT 1'),
            (self.backend.CACHE_DB_PATH, 'SELECT * FROM translation_cache LIMIT 1'),
        ):
            with closing(sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True)) as db:
                db.execute(query).fetchone()
                if path == self.backend.DB_PATH and db.execute("SELECT 1 FROM sqlite_master WHERE name='character_schema'").fetchone():
                    from character_store import VERSION
                    if db.execute('SELECT version FROM character_schema').fetchone() != (VERSION,):
                        raise UpdateError('unavailable')
                    db.execute('SELECT snapshot FROM character_runs LIMIT 1').fetchone()
                    db.execute('SELECT snapshot FROM character_rechecks LIMIT 1').fetchone()
                    db.execute('SELECT token FROM character_suggestions LIMIT 1').fetchone()
                    db.execute('SELECT rules,source_hash FROM character_preparations LIMIT 1').fetchone()
                    db.execute('SELECT signature,state FROM character_packets LIMIT 1').fetchone()
                    db.execute('SELECT state,body FROM character_proposals LIMIT 1').fetchone()
                    db.execute('SELECT state,report,post_stamp FROM character_verifications LIMIT 1').fetchone()
                    db.execute('SELECT state,answer FROM character_verify_packets LIMIT 1').fetchone()
                    db.execute('SELECT local,shared FROM character_distinct LIMIT 1').fetchone()
                    db.execute('SELECT job,proposal,witness,decision FROM character_witness_decisions LIMIT 1').fetchone()
        write_json(self.updates.folder / 'boot-ok', {})

    def prefs(self):
        with self.lock:
            if request.method == 'POST':
                payload = request.get_json()
                if not isinstance(payload, dict) or len(payload) > 1500:
                    abort(400)
                accepted = {key: value for key, value in payload.items() if allowed_preference(key, value)}
                if self.settings_store.preferences.keys() & accepted.keys():
                    self.settings_store.apply(accepted, {}, {})
                else:
                    changes = self.preferences | accepted
                    changes = {key: value for key, value in changes.items() if value is not None}
                    write_json(self.preferences_file, changes)
                    self.preferences = changes
            return jsonify(self.effective_preferences())

    def effective_preferences(self):
        merged = normalized_workflow(self.preferences) | self.settings_store.preferences
        return {key: value for key, value in merged.items() if value is not None}

    def api_key(self, role, base_url, api_format):
        with self.lock:
            return self.settings_store.key_for(role, base_url, api_format)

    def settings(self):
        with self.lock:
            if request.method == 'POST':
                payload = request.get_json(silent=True)
                if not isinstance(payload, dict):
                    abort(400)
                changes, keys = payload.get('preferences'), payload.get('keys')
                if (not isinstance(changes, dict) or len(changes) > 1500
                        or not isinstance(keys, dict) or len(keys) > 10):
                    abort(400)
                raw = self.preferences | self.settings_store.preferences
                preferences = self.effective_preferences()
                if (invalid := validate_changes(changes, preferences)) is not None:
                    return jsonify(error='invalid_setting', field=invalid), 400
                migration = {key: value for key, value in preferences.items() if raw.get(key) != value}
                try:
                    self.settings_store.apply(migration | changes, keys, preferences | changes)
                except SettingsError as error:
                    return jsonify(error=str(error), field=error.field), 400
                except (OSError, sqlite3.Error):
                    return jsonify(error='storage_failed'), 500
            return jsonify(preferences=self.effective_preferences(), keys=self.settings_store.metadata(),
                           storageFailed=self.settings_store.read_failed)

    def document(self):
        # A single workspace book survives an arbitrary change of loopback port.
        folder = self.root / 'data' / 'workspace'
        with self.lock:
            index = folder / 'selection.json'
            previous = read_json(index, {})
            old_path = folder / previous.get('id', 'missing')
            if request.method == 'DELETE':
                index.unlink(missing_ok=True)
                old_path.unlink(missing_ok=True)
                return '', 204
            if request.method == 'GET':
                if not old_path.is_file():
                    return '', 404
                response = send_file(old_path, mimetype='application/octet-stream')
                response.headers['X-Document-Name'] = quote(previous['name'], safe='')
                return response
            file = request.files.get('file')
            if not file or not file.filename:
                abort(400)
            folder.mkdir(exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as pending:
                path = Path(pending.name)
            try:
                file.save(path)
                write_json(index, {'id': path.name, 'name': file.filename})
            except BaseException:
                path.unlink(missing_ok=True)
                raise
            old_path.unlink(missing_ok=True)
        return '', 204

    def component_list(self):
        return jsonify(self.components.status())

    def component_action(self, group, action):
        if group not in GROUPS or action not in ('install', 'cancel', 'remove'):
            abort(404)
        try:
            with self.lock:
                if self.stop_requested:
                    abort(503)
                if action == 'install':
                    payload = request.get_json(silent=True) or {}
                    token = payload.get('hfToken') if isinstance(payload, dict) and group == 'comet' else None
                    if token is not None and (not isinstance(token, str) or len(token) > 1024):
                        abort(400)
                    self.components.start(group, token)
                elif action == 'cancel':
                    self.components.cancel(group)
                elif request.get_json(silent=True) == {'confirmed': True}:
                    self.components.remove(group)
                else:
                    abort(400)
        except (InstallationError, OSError) as exc:
            return jsonify({'error': str(exc)}), 409
        return jsonify(self.components.describe(group))
