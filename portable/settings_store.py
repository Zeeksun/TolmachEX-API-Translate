"""Atomic workflow preferences and DPAPI-protected credentials for Portable."""

import ctypes
import sqlite3
from contextlib import closing
from ctypes import wintypes

from settings_schema import KEY_ROLES, configured_binding, credential_binding, valid_key
from translation_api import TranslationAPIError


class SettingsError(ValueError):
    def __init__(self, code, field=None):
        super().__init__(code)
        self.field = field


class DataBlob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(data, role, binding, *, encrypt):
    """Use the current Windows user, with the credential identity as entropy."""
    def blob(value):
        return DataBlob(len(value), (ctypes.c_ubyte * len(value)).from_buffer_copy(value))

    pointer = ctypes.POINTER(DataBlob)
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    operation = crypt.CryptProtectData if encrypt else crypt.CryptUnprotectData
    operation.argtypes = [pointer, wintypes.LPCWSTR if encrypt else ctypes.c_void_p,
                          pointer, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, pointer]
    operation.restype = wintypes.BOOL
    free = ctypes.WinDLL('kernel32').LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    source = blob(data)
    entropy = blob(f'TolmachEX API credential v1\0{role}\0{binding}'.encode('utf-8'))
    result = DataBlob()
    if not operation(ctypes.byref(source), None, ctypes.byref(entropy), None, None,
                     0x1, ctypes.byref(result)):  # CRYPTPROTECT_UI_FORBIDDEN
        raise OSError('Windows DPAPI could not process the credential')
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        if not encrypt:
            ctypes.memset(result.data, 0, result.size)
        free(result.data)


class SettingsStore:
    def __init__(self, folder):
        self.path = folder / 'workflow-settings.sqlite3'
        self.preferences = {}
        self.saved = {}
        self.session = {}
        self.unreadable = set()
        self.read_failed = False
        try:
            if self.path.stat().st_size == 0:
                # SQLite may leave an empty file if the first write rolls back.
                return
            with closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)) as db:
                self.preferences = dict(db.execute('SELECT name, value FROM preferences'))
                self.saved = {role: (binding, blob) for role, binding, blob in
                              db.execute('SELECT role, binding, encrypted FROM credentials')}
        except FileNotFoundError:
            return
        except (OSError, sqlite3.Error):
            self.read_failed = True
            return
        for role, (binding, encrypted) in self.saved.items():
            try:
                key = dpapi(encrypted, role, binding, encrypt=False).decode('utf-8')
                if not valid_key(key):
                    raise ValueError('Invalid decrypted key')
                self.session[role] = (binding, key)
            except (OSError, ValueError, TypeError, AttributeError):
                self.unreadable.add(role)

    def metadata(self):
        return {
            role: {
                'saved': self.saved.get(role, ('',))[0],
                'available': self.session.get(role, ('',))[0],
                'unreadable': role in self.unreadable,
            }
            for role in KEY_ROLES if role in self.saved or role in self.session
        }

    def key_for(self, role, base_url, api_format):
        if role not in KEY_ROLES or role not in self.session:
            return ''
        try:
            binding = credential_binding(role, base_url, api_format)
        except TranslationAPIError:
            return ''
        saved_binding, key = self.session[role]
        return key if binding == saved_binding else ''

    def apply(self, changes, key_changes, preferences):
        if self.read_failed:
            raise SettingsError('storage_failed')
        pending = []
        for role, edit in key_changes.items():
            if role not in KEY_ROLES or not isinstance(edit, dict):
                raise SettingsError('invalid_key')
            action = edit.get('action')
            remember = edit.get('remember')
            if action not in ('keep', 'replace', 'remove') or type(remember) is not bool:
                raise SettingsError('invalid_key', role)
            try:
                binding = configured_binding(role, preferences)
            except TranslationAPIError:
                raise SettingsError('invalid_binding', role) from None
            if binding != edit.get('binding'):
                raise SettingsError('invalid_binding', role)
            key = edit.get('value') if action == 'replace' else ''
            if action == 'replace' and not valid_key(key):
                raise SettingsError('invalid_key', role)
            if action == 'keep':
                active_binding, key = self.session.get(role, ('', ''))
                if active_binding != binding:
                    key = ''
            if action != 'remove' and remember and not key:
                raise SettingsError('missing_key', role)
            pending.append((role, binding, action, remember, key))

        saved = self.saved.copy()
        session = self.session.copy()
        unreadable = self.unreadable.copy()
        for role, binding, action, remember, key in pending:
            if action == 'remove':
                if session.get(role, ('',))[0] == binding:
                    session.pop(role)
            elif key:
                session[role] = (binding, key)
            if action == 'replace' or saved.get(role, ('',))[0] == binding:
                saved.pop(role, None)
                unreadable.discard(role)
            if action != 'remove' and remember:
                try:
                    saved[role] = (binding, dpapi(key.encode('utf-8'), role, binding, encrypt=True))
                except (OSError, AttributeError):
                    raise SettingsError('encryption_failed', role) from None

        if changes or saved != self.saved:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('PRAGMA secure_delete=ON')
                db.execute('BEGIN IMMEDIATE')
                db.execute('CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, value TEXT)')
                db.execute('''CREATE TABLE IF NOT EXISTS credentials (
                    role TEXT PRIMARY KEY, binding TEXT NOT NULL, encrypted BLOB NOT NULL)''')
                db.executemany('INSERT OR REPLACE INTO preferences VALUES (?, ?)', changes.items())
                for role in self.saved.keys() - saved.keys():
                    db.execute('DELETE FROM credentials WHERE role = ?', (role,))
                for role, record in saved.items():
                    if record != self.saved.get(role):
                        db.execute('INSERT OR REPLACE INTO credentials VALUES (?, ?, ?)', (role, *record))
        self.preferences.update(changes)
        self.saved, self.session, self.unreadable = saved, session, unreadable
