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
from updates import UpdateError


PREFERENCE_KEYS = {
    'theme', 'interfaceLanguage', 'activeTranslationId', 'workspaceSourceLanguage', 'workspaceTargetLanguage',
    'workspaceGenre', 'refinementMode', 'translationModel', 'entityModel', 'judgeModel',
    'refinementModel', 'verifierModel', 'glossaryModel', 'generalInstructModel', 'translationBackend',
    'glossaryBackend', 'glossaryApiIndependentMigrationV1', 'frontierProvider',
    'frontierBaseUrl', 'frontierApiFormat',
}
PREFERENCE_PATTERN = re.compile(
    r'(?:translation|glossary)Api(?:BaseUrl|Format|Model|ReasoningEffort)'
    r'|(?:frontierModel|sharedGlossary|sharedGlossaryMarks):[A-Za-z0-9:_-]{1,160}'
)
SESSION_KEY = re.compile(r'(?:translationApiKey|glossaryApiKey|frontierApiKey:[A-Za-z0-9_-]+)')


def allowed_preference(key, value):
    if key not in PREFERENCE_KEYS and not PREFERENCE_PATTERN.fullmatch(key):
        return False
    if value is not None and (not isinstance(value, str) or len(value) > 400_000):
        return False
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
        self.session = {}
        self.components = Components(root, self.busy, trial=bool(updates and updates.trial))
        self.app.before_request_funcs.setdefault(None, []).insert(0, self.before_request)
        self.app.after_request(self.after_request)
        self.app.teardown_request(self.teardown_request)
        api = Blueprint('portable', __name__, url_prefix='/api/portable')
        api.add_url_rule('/preferences', view_func=self.prefs, methods=['GET', 'POST'])
        api.add_url_rule('/session', view_func=self.session_value, methods=['POST'])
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
            return bool(self.active_requests or self.backend.RUN_PAUSE_EVENTS)

    def begin_shutdown(self):
        with self.lock, self.backend.RUN_PAUSE_LOCK:
            self.stop_requested = True
            self.backend.SHUTDOWN_REQUESTED.set()
            for event in self.backend.RUN_PAUSE_EVENTS.values():
                event.set()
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
                    if self.busy() or self.components.installing:
                        raise UpdateError('busy')
                    self.updates.handoff()
                    self.begin_shutdown()
                    self.update_restart.set()
                else:
                    abort(400)
        except UpdateError as exc:
            return jsonify({'error': str(exc)}), 409
        return jsonify(self.updates.status())

    def confirm_update_boot(self):
        for path, query in (
            (self.backend.DB_PATH, 'SELECT id, status FROM translations LIMIT 1'),
            (self.backend.CACHE_DB_PATH, 'SELECT * FROM translation_cache LIMIT 1'),
        ):
            with closing(sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True)) as db:
                db.execute(query).fetchone()
        write_json(self.updates.folder / 'boot-ok', {})

    def prefs(self):
        with self.lock:
            if request.method == 'POST':
                payload = request.get_json()
                if not isinstance(payload, dict) or len(payload) > 1500:
                    abort(400)
                changes = self.preferences.copy()
                for key, value in payload.items():
                    if not allowed_preference(key, value):
                        continue
                    if value is None:
                        changes.pop(key, None)
                    else:
                        changes[key] = value
                write_json(self.preferences_file, changes)
                self.preferences = changes
            return jsonify(self.preferences)

    def session_value(self):
        payload = request.get_json()
        key = payload.get('key')
        if not isinstance(key, str) or not SESSION_KEY.fullmatch(key):
            abort(400)
        with self.lock:
            if 'value' in payload:
                value = payload['value']
                if value is None:
                    self.session.pop(key, None)
                elif isinstance(value, str) and len(value) <= 4096:
                    self.session[key] = value
                else:
                    abort(400)
            return jsonify(self.session.get(key))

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
