"""Windows layer: find the Roblox window, capture it, send input, global hotkeys.

The macro only looks at pixels and presses keys, the same as a person would. It never
reads or writes game memory. Keys are only sent while Roblox is the active window.
"""
import ctypes
import os
import threading
import time
from ctypes import wintypes as w

import numpy as np

u32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
try:
    u32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except (AttributeError, OSError):
    u32.SetProcessDPIAware()
u32.GetForegroundWindow.restype = w.HWND
u32.OpenClipboard.argtypes = [w.HWND]

SCAN = {
    "forward": 0x11, "left": 0x1E, "back": 0x1F, "right": 0x20, "jump": 0x39, "use": 0x12,
    "cam_left": 0x33, "cam_right": 0x34, "cam_up": 0x149, "cam_down": 0x151, "zoom_in": 0x17, "zoom_out": 0x18,
    "esc": 0x01, "reset": 0x13, "enter": 0x1C, "leave": 0x26, "shiftlock": 0x2A,
    "backspace": 0x0E, **{str(n): n + 1 for n in range(1, 10)}, "0": 0x0B,
}
WATCH = dict(forward=0x57, left=0x41, back=0x53, right=0x44, jump=0x20, use=0x45, cam_left=0xBC, cam_right=0xBE)
VK = {**{f"F{n}": 0x6F + n for n in range(1, 13)}, **{c: ord(c) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"},
      "Insert": 0x2D, "Delete": 0x2E, "Home": 0x24, "End": 0x23, "PageUp": 0x21, "PageDown": 0x22, "Pause": 0x13}


def keep_time(on):
    """While the macro runs its keys have to come at the right moment. Windows slows programs behind the game down to save power,
    and other programs may take the processor, so ask for a little more than normal."""
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    me = ctypes.c_void_p(k32.GetCurrentProcess())
    k32.SetPriorityClass(me, 0x8000 if on else 0x20)  # above normal, normal
    try:
        state = (w.ULONG * 3)(1, 5 if on else 0, 0)  # version; which of full speed and exact timers we decide; both "do not save"
        k32.SetProcessInformation(me, 4, ctypes.byref(state), ctypes.sizeof(state))
    except AttributeError:
        pass  # Windows 7


class NotReady(RuntimeError):
    """Roblox is missing, minimised or cannot be brought to the front."""


class _KI(ctypes.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD), ("time", w.DWORD), ("extra", ctypes.c_size_t)]


class _MI(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("data", w.DWORD), ("flags", w.DWORD), ("time", w.DWORD),
                ("extra", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", _KI), ("mi", _MI)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("u", _U)]


def _send(inp):
    if u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)) != 1:
        raise NotReady("Windows blocked the key press. If Roblox runs as administrator, run the macro as administrator too.")


def precise_sleep(seconds, stop=None):
    """Accurate to well under a millisecond. Wakes early if stop() is true."""
    end = time.perf_counter() + seconds
    while True:
        left = end - time.perf_counter()
        if left <= 0:
            return
        if stop and stop():
            return
        time.sleep(min(left - 0.002, 0.02) if left > 0.004 else 0)


class Roblox:
    """The live game window. Tests swap this for a fake with the same methods."""

    def __init__(self, activate=True):
        self.activate_ok = activate
        self.held = set()
        self.mouse_held = False
        self.lock = threading.RLock()
        self._local = threading.local()
        self._fast, self._fast_at, self._fast_lock = None, 0.0, threading.Lock()
        self._known, self._known_at = None, -9.0  # the game window, and when it was last looked for

    # window -------------------------------------------------------------
    def hwnd(self):
        """The game window. Going through all windows takes a while, so one that is still there is looked up again only every two seconds."""
        now, h = time.monotonic(), self._known
        if h and now - self._known_at < 2 and u32.IsWindow(h) and u32.IsWindowVisible(h):
            return h
        self._known, self._known_at = self._search(), now
        return self._known

    def _search(self):
        found = []

        @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        def visit(h, _):
            if u32.IsWindowVisible(h):
                buf = ctypes.create_unicode_buffer(64)
                u32.GetWindowTextW(h, buf, 64)
                if buf.value == "Roblox" and self._exe(h) == "robloxplayerbeta.exe":
                    found.append(h)
            return True
        u32.EnumWindows(visit, 0)
        return found[0] if found else None

    @staticmethod
    def _pid(h):
        pid = w.DWORD()
        u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        return pid.value

    def _exe(self, h):
        proc = k32.OpenProcess(0x1000, False, self._pid(h))
        if not proc:
            return ""
        buf, size = ctypes.create_unicode_buffer(512), w.DWORD(512)
        k32.QueryFullProcessImageNameW(proc, 0, buf, ctypes.byref(size))
        k32.CloseHandle(proc)
        return os.path.basename(buf.value).lower()

    def rect(self):
        """Client area as (x, y, width, height) in screen pixels, or None."""
        h = self.hwnd()
        if not h or u32.IsIconic(h):
            return None
        r, p = w.RECT(), w.POINT(0, 0)
        u32.GetClientRect(h, ctypes.byref(r))
        u32.ClientToScreen(h, ctypes.byref(p))
        return (p.x, p.y, r.right, r.bottom) if r.right > 0 and r.bottom > 0 else None

    def focused(self):
        h = self.hwnd()
        return bool(h) and u32.GetForegroundWindow() == h

    @staticmethod
    def idle():
        """Seconds since the mouse or a key was last used, by you or by the macro."""
        class Last(ctypes.Structure):
            _fields_ = [("size", ctypes.c_uint), ("at", ctypes.c_uint)]
        last = Last(8, 0)
        u32.GetLastInputInfo(ctypes.byref(last))
        return ((ctypes.windll.kernel32.GetTickCount() - last.at) & 0xFFFFFFFF) / 1000

    def activate(self):
        h = self.hwnd()
        if not h:
            raise NotReady("Roblox is not open.")
        if u32.GetForegroundWindow() == h:
            return
        if not self.activate_ok:
            raise NotReady("Roblox is not the active window.")
        if u32.IsIconic(h):
            u32.ShowWindow(h, 9)
        for _ in range(10):
            u32.SetForegroundWindow(h)
            time.sleep(0.05)
            if u32.GetForegroundWindow() == h:
                return
            # Windows only lets the last-input process take focus: a bare Alt tap satisfies that
            u32.keybd_event(0x12, 0, 0, 0)
            u32.keybd_event(0x12, 0, 2, 0)
        raise NotReady("Could not bring Roblox to the front. Click the Roblox window once.")

    def close(self):
        h = self.hwnd()
        if not h:
            return
        pid = self._pid(h)
        u32.PostMessageW(h, 0x10, 0, 0)
        for _ in range(50):
            time.sleep(0.1)
            if not self.hwnd():
                return
        proc = k32.OpenProcess(0x0001, False, pid)  # only the game window we were driving
        if proc:
            k32.TerminateProcess(proc, 0)
            k32.CloseHandle(proc)

    # capture ------------------------------------------------------------
    def grab(self, x=0, y=0, width=None, height=None):
        """BGR pixels of a client-area region (whole window by default)."""
        r = self.rect()
        if not r:
            raise NotReady("Roblox is closed or minimised.")
        width, height = width or r[2], height or r[3]
        x, y = max(0, int(x)), max(0, int(y))
        width, height = min(int(width), r[2] - x), min(int(height), r[3] - y)
        if width <= 0 or height <= 0:
            raise NotReady("The Roblox window is too small.")
        small = width * height < 0.25 * r[2] * r[3]  # parts of the top bar and the like: several of them can share one picture
        fast = self._quick(r[0] + x, r[1] + y, width, height, 0.012 if small else 0.0)
        if fast is not None:
            return fast
        import mss
        if not hasattr(self._local, "sct"):
            self._local.sct = mss.mss()
        box = dict(left=r[0] + x, top=r[1] + y, width=width, height=height)
        try:
            shot = self._local.sct.grab(box)
        except Exception:  # display change: rebuild once
            self._local.sct = mss.mss()
            shot = self._local.sct.grab(box)
        return np.frombuffer(shot.raw, np.uint8).reshape(shot.height, shot.width, 4)[:, :, :3].copy()

    def _quick(self, x, y, w, h, age=0.0):
        """The same straight from the graphics card, in a tenth of the time. None when that does not work right now."""
        with self._fast_lock:
            if not self._fast and time.monotonic() < self._fast_at:
                return None
            try:
                if not self._fast:
                    from .screen import Duplicate
                    self._fast = Duplicate(x + w // 2, y + h // 2)
                return self._fast.grab(x, y, w, h, age)
            except (OSError, AttributeError):  # moved to another monitor, a full-screen switch, or not supported here
                if self._fast:
                    self._fast.close()
                self._fast, self._fast_at = None, time.monotonic() + 5
                return None

    # input --------------------------------------------------------------
    def _key(self, name, up):
        sc = SCAN[name]
        flags = 0x8 | (0x2 if up else 0) | (0x1 if sc & 0x100 else 0)
        _send(_INPUT(1, _U(ki=_KI(0, sc & 0xFF, flags, 0, 0))))

    def down(self, name):
        with self.lock:
            if not self.focused():
                self.activate()
            self._key(name, False)
            self.held.add(name)

    def up(self, name):
        with self.lock:
            self._key(name, True)
            self.held.discard(name)

    def pressed(self, name):
        """Is somebody holding this key down in the game right now?"""
        return self.focused() and bool(u32.GetAsyncKeyState(WATCH[name]) & 0x8000)

    def press(self, name, times=1, hold=0.05, gap=0.05):
        for _ in range(times):
            self.down(name)
            time.sleep(hold)
            self.up(name)
            time.sleep(gap)

    def move(self, x, y):
        r = self.rect()
        if not r:
            raise NotReady("Roblox is closed or minimised.")
        u32.SetCursorPos(int(r[0] + x), int(r[1] + y))
        _send(_INPUT(0, _U(mi=_MI(1, 0, 0, 0x1, 0, 0))))  # a 1px nudge so Roblox notices
        _send(_INPUT(0, _U(mi=_MI(-1, 0, 0, 0x1, 0, 0))))

    def mouse(self, down):
        with self.lock:
            if down and not self.focused():
                self.activate()
            _send(_INPUT(0, _U(mi=_MI(0, 0, 0, 0x2 if down else 0x4, 0, 0))))
            self.mouse_held = down

    def click(self, x, y, hold=0.06):
        self.activate()
        self.move(x, y)
        time.sleep(0.08)
        self.mouse(True)
        time.sleep(hold)
        self.mouse(False)

    def drag(self, x1, y1, x2, y2):
        self.activate()
        self.move(x1, y1)
        time.sleep(0.1)
        self.mouse(True)
        time.sleep(0.15)
        for i in range(1, 11):
            self.move(x1 + (x2 - x1) * i / 10, y1 + (y2 - y1) * i / 10)
            time.sleep(0.03)
        self.mouse(False)

    def wheel(self, clicks):
        self.activate()
        for _ in range(abs(clicks)):
            _send(_INPUT(0, _U(mi=_MI(0, 0, (120 if clicks > 0 else -120) & 0xFFFFFFFF, 0x800, 0, 0))))
            time.sleep(0.03)

    def release_all(self):
        with self.lock:
            for name in list(self.held):
                try:
                    self._key(name, True)
                except NotReady:
                    pass
            self.held.clear()
            if self.mouse_held:
                try:
                    self.mouse(False)
                except NotReady:
                    pass


class Hotkeys(threading.Thread):
    """Global hotkeys. update({"start": "F1"}) can be called at any time."""

    def __init__(self, on_key):
        super().__init__(daemon=True, name="hotkeys")
        self.on_key, self.wanted, self.failed = on_key, {}, []
        self.tid, self.ready, self.applied = None, threading.Event(), threading.Event()

    def update(self, mapping):
        self.wanted = dict(mapping)
        self.ready.wait(3)
        self.applied.clear()
        u32.PostThreadMessageW(self.tid, 0x0400, 0, 0)
        self.applied.wait(2)
        return list(self.failed)

    def run(self):
        msg = w.MSG()
        u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # creates the message queue
        self.tid = k32.GetCurrentThreadId()
        self.ready.set()
        ids = {}
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0400:
                for i in ids:
                    u32.UnregisterHotKey(None, i)
                ids, self.failed = {}, []
                for i, (name, key) in enumerate(self.wanted.items(), 1):
                    if key in VK and u32.RegisterHotKey(None, i, 0x4000, VK[key]):
                        ids[i] = name
                    elif key:
                        self.failed.append(name)
                self.applied.set()
            elif msg.message == 0x0312 and msg.wParam in ids:
                self.on_key(ids[msg.wParam])
