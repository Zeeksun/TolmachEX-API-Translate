"""Windows entry point for the portable TolmachEX distribution."""

import ctypes
import json
import logging
import os
import shutil
import sys
import threading
import traceback
from pathlib import Path
from urllib.parse import urlsplit

from localization import language, translate
from paths import configure, import_legacy, instance_lock, read_json, write_json


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = HERE / 'src' if (HERE / 'src').is_dir() else HERE.parent / 'src'
sys.path.insert(0, str(SOURCE))
from app_version import APP_VERSION  # noqa: E402

APP_ICON = HERE / 'src' / 'static' / 'assets' / 'tolmachex.ico'
if not APP_ICON.is_file():
    APP_ICON = ROOT / 'src' / 'static' / 'assets' / 'tolmachex.ico'
APP_USER_MODEL_ID = 'Zeeksun.TolmachEX'
LANG_IDS = {'en': 0x0409, 'ru': 0x0419, 'es': 0x0C0A, 'fr': 0x040C, 'zh-CN': 0x0804, 'ar': 0x0401}


def caption(root):
    return f"TolmachEX · {translate(root, 'brand.descriptor')} · V{APP_VERSION}"


def message(root, key, flags=0x40, **values):
    code = language(root)
    alignment = 0x180000 if code == 'ar' else 0
    return ctypes.windll.user32.MessageBoxExW(
        None, translate(root, key, **values), caption(root), flags | 0x10000 | alignment, LANG_IDS[code],
    )


def error_log(root):
    from logging.handlers import RotatingFileHandler

    handler = RotatingFileHandler(root / 'logs' / 'desktop.log', encoding='utf-8',
                                  maxBytes=1_000_000, backupCount=2)
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.WARNING)


def require_webview_runtime(webview):
    loader = (Path(webview.__file__).parent / 'lib' / 'runtimes' / 'win-x64'
              / 'native' / 'WebView2Loader.dll')
    version = ctypes.c_wchar_p()
    get_version = ctypes.WinDLL(str(loader)).GetAvailableCoreWebView2BrowserVersionString
    get_version.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_wchar_p)]
    get_version.restype = ctypes.c_long
    try:
        if get_version(None, ctypes.byref(version)) != 0 or not version.value:
            raise RuntimeError('desktop.webview_required')
    finally:
        if version:
            free = ctypes.windll.ole32.CoTaskMemFree
            free.argtypes = [ctypes.c_void_p]
            free.restype = None
            free(version)


def install_webview_hooks(winforms, service, state_file):
    import webbrowser
    from System import Action

    if not winforms.is_chromium or winforms.renderer != 'edgechromium':
        raise RuntimeError('desktop.webview_required')

    class TolmachWebView(winforms.Chromium.EdgeChrome):
        settings_dirty = False
        settings_close_approved = False

        # PyWebView 6.1 dispatches request_sent asynchronously. Attach the
        # in-memory credential synchronously before WebView2 sends the request.
        def on_web_resource_request(self, sender, args):
            if same_origin(str(args.Request.Uri)):
                args.Request.Headers.SetHeader('X-Tolmach-Session', service.token)

        def on_navigation_start(self, sender, args):
            uri = str(args.Uri)
            if not same_origin(uri) and uri != 'about:blank':
                args.Cancel = True
                if args.IsUserInitiated and urlsplit(uri).scheme in ('https', 'http'):
                    webbrowser.open(uri)
            elif self.settings_dirty:
                current = urlsplit(str(sender.Source))
                target = urlsplit(uri)
                if current.path == '/settings.html' and (not target.fragment or
                                                         current._replace(fragment='') != target._replace(fragment='')):
                    args.Cancel = True
                    sender.CoreWebView2.ExecuteScriptAsync(f'window.tolmachNavigateSettings?.({json.dumps(uri)})')

        def on_script_notify(self, sender, args):
            signal = str(args.get_WebMessageAsJson())
            if signal in ('"preparation-disconnected"', '"preparation-reconnected"'):
                source = str(args.Source)
                if same_origin(source) and urlsplit(source).path in ('/', '/index.html'):
                    # The normal HTTP channel may be blocked. Log only the fixed event.
                    logging.getLogger('translation_logger').info('Workspace polling: %s', signal)
                return
            if signal not in ('"settings-dirty"', '"settings-clean"', '"settings-close"'):
                return super().on_script_notify(sender, args)
            source = str(args.Source)
            if not same_origin(source) or urlsplit(source).path != '/settings.html':
                return
            if signal == '"settings-close"':
                self.settings_close_approved = True
                self.form.BeginInvoke(Action(self.form.Close))
            else:
                self.settings_dirty = signal == '"settings-dirty"'

        def confirm_settings_close(self):
            if self.settings_close_approved:
                self.settings_close_approved = False
                return True
            if self.settings_dirty:
                self.webview.CoreWebView2.ExecuteScriptAsync('window.tolmachCloseSettings?.()')
                return False
            return True

        def on_new_window_request(self, sender, args):
            args.Handled = True
            uri = str(args.Uri)
            if same_origin(uri):
                self.load_url(uri)
            elif args.IsUserInitiated and urlsplit(uri).scheme in ('https', 'http'):
                webbrowser.open(uri)

        def on_webview_ready(self, sender, args):
            if not args.IsSuccess:
                logging.error('WebView2 initialization: %s', args.InitializationException)
                if not (service.updates and service.updates.validating):
                    message(service.root, 'desktop.webview_open_failed', 0x10)
                self.form.BeginInvoke(Action(self.form.Close))
                return
            super().on_webview_ready(sender, args)
            sender.CoreWebView2.Settings.IsPasswordAutosaveEnabled = False
            sender.CoreWebView2.Settings.IsGeneralAutofillEnabled = False
            sender.CoreWebView2.DocumentTitleChanged += self.on_document_title_changed

        def on_document_title_changed(self, sender, args):
            if same_origin(str(sender.Source)) and sender.DocumentTitle:
                self.form.Text = sender.DocumentTitle

        def on_download_starting(self, sender, args):
            # Keep the native Save As dialog. Its initial folder belongs to the
            # portable copy, and a user may explicitly choose another folder.
            forms = winforms.WinForms
            dialog = forms.SaveFileDialog()
            try:
                folder = service.root / 'data' / 'exports'
                folder.mkdir(exist_ok=True)
                dialog.InitialDirectory = str(folder)
                dialog.RestoreDirectory = True
                dialog.FileName = os.path.basename(args.ResultFilePath)
                dialog.Title = translate(service.root, 'desktop.save_as')
                dialog.OverwritePrompt = True
                if dialog.ShowDialog(self.form) == forms.DialogResult.OK:
                    args.ResultFilePath = dialog.FileName
                else:
                    args.Cancel = True
            finally:
                dialog.Dispose()

        def save_bounds(self):
            form = self.form
            bounds = (form.Bounds if form.WindowState == winforms.WinForms.FormWindowState.Normal
                      else form.RestoreBounds)
            write_json(state_file, dict(x=bounds.X, y=bounds.Y,
                                        width=bounds.Width, height=bounds.Height))

    def same_origin(uri):
        location = urlsplit(uri)
        return location.scheme == 'http' and location.netloc == service.host

    winforms.Chromium.EdgeChrome = TolmachWebView

    if APP_ICON.is_file():
        base_form = winforms.BrowserView.BrowserForm

        class TolmachBrowserForm(base_form):
            def __init__(self, window, cache_dir):
                super().__init__(window, cache_dir)
                self.Icon = winforms.Icon(str(APP_ICON))

        winforms.BrowserView.BrowserForm = TolmachBrowserForm
    else:
        logging.warning('TolmachEX application icon is missing: %s', APP_ICON)


def set_app_user_model_id():
    try:
        set_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        set_id.argtypes = [ctypes.c_wchar_p]
        set_id.restype = ctypes.c_long
        result = set_id(APP_USER_MODEL_ID)
        if result:
            logging.warning('Could not set Windows AppUserModelID: HRESULT 0x%08X', result)
    except Exception:
        logging.warning('Could not set Windows AppUserModelID', exc_info=True)


def run_window(root):
    import translator
    import webview
    from webview.guilib import initialize

    from server import DesktopServer
    from updates import Updates

    webview.settings['ALLOW_DOWNLOADS'] = True
    webview.settings['ALLOW_FILE_URLS'] = False
    require_webview_runtime(webview)
    winforms = initialize('edgechromium')
    updates = Updates.for_installation(root, Path(__file__).resolve(), trial='--update-trial' in sys.argv)
    service = DesktopServer(translator, root, updates)
    state_file = root / 'config' / 'window.json'
    install_webview_hooks(winforms, service, state_file)
    saved = read_json(state_file, {})
    options = dict(width=1280, height=850)
    if isinstance(saved, dict) and all(type(saved.get(key)) is int for key in ('x', 'y', 'width', 'height')):
        for screen in winforms.WinForms.Screen.AllScreens:
            area = screen.WorkingArea
            if area.Left <= saved['x'] <= area.Right - 100 and area.Top <= saved['y'] <= area.Bottom - 60:
                options = dict(x=saved['x'], y=saved['y'],
                               width=max(760, min(saved['width'], area.Width)),
                               height=max(520, min(saved['height'], area.Height)))
                break
    window = webview.create_window(caption(root), service.origin, min_size=(760, 520), **options)
    allow_close = threading.Event()
    exit_now = threading.Event()
    waiting = False
    log = logging.getLogger('translation_logger')

    def drain():
        while service.busy() or service.components.installing:
            if exit_now.wait(0.15):
                return
        log.info('Desktop shutdown: active tasks finished')
        allow_close.set()
        window.destroy()

    def closing():
        nonlocal waiting
        if waiting and not allow_close.is_set():
            # Second close only. Yes/No, warning icon, default No.
            if message(root, 'desktop.exit_without_waiting', 0x134) != 6:
                return False
            log.warning('Desktop shutdown: user chose to leave before tasks finished')
            exit_now.set()
            return True
        if not allow_close.is_set() and not window.native.browser.confirm_settings_close():
            return False
        if not allow_close.is_set() and (service.busy() or service.components.installing):
            if message(root, 'desktop.close_active_task', 0x24) != 6:
                return False
            log.info('Desktop shutdown: waiting for active tasks')
            service.begin_shutdown()
            waiting = True
            window.native.Text = translate(root, 'desktop.finishing_tasks')
            threading.Thread(target=drain, daemon=True).start()
            return False
        service.begin_shutdown()
        try:
            window.native.browser.save_bounds()
        except Exception:
            logging.exception('Could not save window bounds')
        return True

    window.events.closing += closing
    if updates:
        def restart_when_requested():
            service.update_restart.wait()
            allow_close.set()
            window.destroy()

        threading.Thread(target=restart_when_requested, daemon=True).start()
        updates.check()
    service.thread.start()
    try:
        webview.start(gui='edgechromium', private_mode=True,
                      storage_path=os.environ['WEBVIEW2_USER_DATA_FOLDER'])
    finally:
        # begin_shutdown already stopped new work. After explicit confirmation
        # let the process release daemon workers without blocking on local HTTP.
        if not exit_now.is_set():
            service.close()


def main():
    root = ROOT
    try:
        set_app_user_model_id()
        with instance_lock(root):
            scratch = configure(root)
            error_log(root)
            if len(sys.argv) == 3 and sys.argv[1] == '--import-legacy':
                import_legacy(Path(sys.argv[2]), root)
                message(root, 'desktop.legacy_imported')
            else:
                run_window(root)
            try:
                shutil.rmtree(scratch)
            except OSError:
                # WebView2 may release the profile just after the window closes.
                pass
    except Exception as exc:
        try:
            (root / 'logs').mkdir(exist_ok=True)
            with (root / 'logs' / 'desktop.log').open('a', encoding='utf-8') as log:
                traceback.print_exc(file=log)
        except OSError:
            pass
        if '--update-trial' in sys.argv and (root / 'temp' / 'update' / 'apply').is_file():
            return
        details = 'desktop.folder_not_writable' if isinstance(exc, PermissionError) else str(exc)
        if details.startswith('desktop.'):
            details = translate(root, details)
        message(root, 'desktop.start_failed', 0x10, details=details)


if __name__ == '__main__':
    main()
