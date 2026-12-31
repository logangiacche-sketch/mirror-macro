"""python -m bssmacro            open the app
python -m bssmacro --dev PORT  serve the interface on 127.0.0.1 for development"""
import json
import os
import sys
import time
import traceback
from pathlib import Path

from .updater import Updater

UI = Path(__file__).resolve().parent.parent / "ui"
ICON = Path(__file__).resolve().parent / "assets" / "mirror.ico"


class Bridge:
    """The only object the page can reach."""

    def __init__(self, api):
        self._api = api

    def call(self, name, args=None):
        return self._api.call(name, args)


def dress_window(name="Mirror Macro"):
    """Give our window the Mirror logo, in its corner and on the taskbar."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    u.LoadImageW.restype = u.SendMessageW.restype = ctypes.c_void_p
    u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_void_p]
    found, me = [], ctypes.windll.kernel32.GetCurrentProcessId()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        pid, title = wintypes.DWORD(), ctypes.create_unicode_buffer(64)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        u.GetWindowTextW(hwnd, title, 64)
        if pid.value == me and title.value == name:
            found.append(hwnd)
        return True
    u.EnumWindows(each, 0)
    for hwnd in found:
        for which, size in ((0, 16), (1, 32)):  # small and large
            scale = u.GetDpiForWindow(hwnd) / 96
            icon = u.LoadImageW(None, str(ICON), 1, round(size * scale), round(size * scale), 0x10)
            if icon:
                u.SendMessageW(hwnd, 0x80, which, icon)


WIDEST, TALLEST = 1000, 1100  # beyond this there is only empty space to show


WIDE, TALL = 900, 740  # how it opens
NARROWEST, LOWEST = 800, 640  # every page still fits in this


def fits(w, h):
    """This size, or less when the screen has no room for it. Counted in the units the window is made in, which grow with the display scale."""
    import ctypes
    from ctypes import wintypes
    area = wintypes.RECT()
    ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)  # the screen without the taskbar
    k = ctypes.windll.user32.GetDpiForSystem() / 96
    return min(w, int((area.right - area.left) / k)), min(h, int((area.bottom - area.top) / k))


def limit_window(win):
    """The window can be dragged no bigger than its contents."""
    try:
        import clr
        clr.AddReference("System.Drawing")
        from System import Action
        from System.Drawing import Size
        form = win.native

        def apply():
            k = form.DeviceDpi / 96
            form.MaximumSize, form.MaximizeBox = Size(round(WIDEST * k), round(TALLEST * k)), False
        form.Invoke(Action(apply)) if form.InvokeRequired else apply()
    except Exception:
        pass  # the page itself has the same limit


def updates():
    """The updater, before the settings are read."""
    return Updater(os.environ.get("BSSMACRO_HOME") or UI.parent / "userdata")


def app():
    import ctypes
    # one copy at a time: two macros pressing keys at once would fight
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype, k.CloseHandle.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    for tries in range(50 if "--again" in sys.argv else 1):  # after an update the one before may still be closing
        ctypes.set_last_error(0)
        lock = k.CreateMutexW(None, False, "MirrorMacroSingleInstance")
        taken = ctypes.get_last_error() == 183
        if not taken:
            break
        k.CloseHandle(lock)
        time.sleep(0.2)
    if taken:
        ctypes.windll.user32.MessageBoxW(None, "Mirror Macro is already open.", "Mirror Macro", 0x40)
        return
    if updates().apply():
        return updates().again()
    import webview

    from .api import Api
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MirrorMacro.App")  # its own taskbar button, not Python's
    api = Api()
    a = api._store.data["appearance"]
    opens = fits(WIDE, TALL)
    win = webview.create_window("Mirror Macro", str(UI / "index.html"), js_api=Bridge(api), width=opens[0], height=opens[1],
                                min_size=(min(NARROWEST, opens[0]), min(LOWEST, opens[1])), background_color="#17181c", on_top=a["on_top"])
    api._window = win
    win.events.shown += lambda: dress_window()
    win.events.shown += lambda: limit_window(win)
    win.events.shown += api._engine.opened
    win.events.shown += lambda: (api._updates.fine(), api._updates.watch())
    win.events.closing += lambda: api.close()
    webview.start()
    if api._updates.restart:
        api._updates.again()


def dev(port):
    os.environ.setdefault("BSSMACRO_HOME", str(UI.parent / "userdata-dev"))  # never touch real settings
    from .api import Api
    serve(Api(desktop=False), port)


def serve(api, port):
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    class H(SimpleHTTPRequestHandler):
        def __init__(self, *a):
            super().__init__(*a, directory=str(UI))

        def log_message(self, *a):
            pass

        def do_POST(self):
            # same-origin JSON only, so other web pages cannot drive the macro
            ok = self.headers.get("Origin") in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")
            if not ok or self.headers.get("Content-Type") != "application/json":
                return self.send_error(403)
            q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            out = json.dumps(api.call(q["name"], q.get("args"))).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(out)

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()
    print(f"http://127.0.0.1:{port}/?dev", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


if __name__ == "__main__":
    if "--dev" in sys.argv:
        dev(int(sys.argv[sys.argv.index("--dev") + 1]))
    else:
        try:
            app()
        except Exception:
            text = traceback.format_exc()
            if updates().undo():  # it is the update that does not open
                updates().again()
                sys.exit()
            (UI.parent / "error.log").write_text(text, encoding="utf-8")
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, "The macro could not open. Details were saved to error.log.\n\n" + text[-600:],
                                             "Mirror Macro", 0x10)
