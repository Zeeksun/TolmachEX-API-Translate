"""Windows entry point for the portable TolmachEX distribution."""

import ctypes
import logging
import os
import shutil
import sys
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import urlsplit

from paths import configure, import_legacy, instance_lock, read_json, write_json


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
APP_ICON = HERE / 'src' / 'static' / 'assets' / 'tolmachex.ico'
if not APP_ICON.is_file():
    APP_ICON = ROOT / 'src' / 'static' / 'assets' / 'tolmachex.ico'
APP_USER_MODEL_ID = 'Zeeksun.TolmachEX'
TITLE = 'TOLMACHEX · BOOK TRANSLATOR · V1.0.1'


def message(text, flags=0x40):
    return ctypes.windll.user32.MessageBoxW(None, text, TITLE, flags | 0x10000)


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
            raise RuntimeError('Требуется Microsoft Edge WebView2 Runtime. '
                               'Ссылка на установку есть в PORTABLE.md.')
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
        raise RuntimeError('Требуется Microsoft Edge WebView2 Runtime. Установите его с сайта Microsoft.')

    class TolmachWebView(winforms.Chromium.EdgeChrome):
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
                message('Не удалось открыть окно WebView2. Проверьте WebView2 Runtime и logs\\desktop.log.', 0x10)
                self.form.BeginInvoke(Action(self.form.Close))
                return
            super().on_webview_ready(sender, args)
            sender.CoreWebView2.Settings.IsPasswordAutosaveEnabled = False
            sender.CoreWebView2.Settings.IsGeneralAutofillEnabled = False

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
    sys.path.insert(0, str(HERE / 'src'))
    import translator
    import webview
    from webview.guilib import initialize

    from server import DesktopServer

    webview.settings['ALLOW_DOWNLOADS'] = True
    webview.settings['ALLOW_FILE_URLS'] = False
    require_webview_runtime(webview)
    winforms = initialize('edgechromium')
    service = DesktopServer(translator, root)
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
    window = webview.create_window(TITLE, service.origin, min_size=(760, 520), **options)
    allow_close = threading.Event()
    waiting = False

    def drain():
        while service.busy() or service.components.installing:
            time.sleep(0.15)
        allow_close.set()
        window.destroy()

    def closing():
        nonlocal waiting
        if waiting and not allow_close.is_set():
            return False
        if not allow_close.is_set() and (service.busy() or service.components.installing):
            if message('Сейчас выполняется задача. Завершить её на ближайшей безопасной точке '
                       'и закрыть TolmachEX? Сохранённые части перевода можно будет продолжить.',
                       0x24) != 6:
                return False
            service.begin_shutdown()
            waiting = True
            window.native.Text = 'TolmachEX — завершение задач…'
            threading.Thread(target=drain, daemon=True).start()
            return False
        service.begin_shutdown()
        try:
            window.native.browser.save_bounds()
        except Exception:
            logging.exception('Could not save window bounds')
        return True

    window.events.closing += closing
    service.thread.start()
    try:
        webview.start(gui='edgechromium', private_mode=True,
                      storage_path=os.environ['WEBVIEW2_USER_DATA_FOLDER'])
    finally:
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
                message('Данные скопированы. Запустите TolmachEX.exe.')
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
        text = ('Папка приложения недоступна для записи. Выберите другую папку.'
                if isinstance(exc, PermissionError) else str(exc))
        message('Не удалось запустить TolmachEX.\n\n' + text + '\n\nЖурнал — logs\\desktop.log.', 0x10)


if __name__ == '__main__':
    main()
