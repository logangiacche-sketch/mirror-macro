"""A see-through window to draw on, straight from Windows. It needs no other library, so it is also there in the EXE.

Everything has to be called from the thread that made the window. Anything that goes wrong raises OSError.
"""
import ctypes
from ctypes import POINTER, byref, wintypes as W

# own copies of the libraries: what is told about the arguments here must not change them for other files
u32, g32, k32 = (ctypes.WinDLL(n, use_last_error=True) for n in ("user32", "gdi32", "kernel32"))
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class _Class(ctypes.Structure):  # WNDCLASSW
    _fields_ = [("style", W.UINT), ("proc", WNDPROC), ("a", ctypes.c_int), ("b", ctypes.c_int), ("instance", W.HINSTANCE), ("icon", W.HANDLE),
                ("cursor", W.HANDLE), ("brush", W.HANDLE), ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]


class _Brush(ctypes.Structure):  # LOGBRUSH
    _fields_ = [("style", W.UINT), ("color", W.COLORREF), ("hatch", ctypes.c_size_t)]


def _tell(lib, name, result, *args):
    f = getattr(lib, name)
    f.restype, f.argtypes = result, args


I, H = ctypes.c_int, W.HANDLE
for _f in ((u32, "DefWindowProcW", LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM), (u32, "RegisterClassW", W.ATOM, POINTER(_Class)),
           (u32, "UnregisterClassW", W.BOOL, W.LPCWSTR, W.HINSTANCE),
           (u32, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, I, I, I, I, W.HWND, H, W.HINSTANCE, W.LPVOID),
           (u32, "DestroyWindow", W.BOOL, W.HWND), (u32, "ShowWindow", W.BOOL, W.HWND, I), (u32, "SetWindowPos", W.BOOL, W.HWND, W.HWND, I, I, I, I, W.UINT),
           (u32, "SetLayeredWindowAttributes", W.BOOL, W.HWND, W.COLORREF, W.BYTE, W.DWORD), (u32, "SetWindowDisplayAffinity", W.BOOL, W.HWND, W.DWORD),
           (u32, "GetDC", W.HDC, W.HWND), (u32, "ReleaseDC", I, W.HWND, W.HDC), (u32, "FillRect", I, W.HDC, POINTER(W.RECT), H),
           (u32, "PeekMessageW", W.BOOL, POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT), (u32, "DispatchMessageW", LRESULT, POINTER(W.MSG)),
           (u32, "MsgWaitForMultipleObjects", W.DWORD, W.DWORD, W.LPVOID, W.BOOL, W.DWORD, W.DWORD),
           (k32, "GetModuleHandleW", W.HMODULE, W.LPCWSTR), (g32, "CreateCompatibleDC", W.HDC, W.HDC), (g32, "DeleteDC", W.BOOL, W.HDC),
           (g32, "CreateCompatibleBitmap", H, W.HDC, I, I), (g32, "SelectObject", H, W.HDC, H), (g32, "DeleteObject", W.BOOL, H), (g32, "GetStockObject", H, I),
           (g32, "CreateSolidBrush", H, W.COLORREF), (g32, "CreatePen", H, I, I, W.COLORREF),
           (g32, "ExtCreatePen", H, W.DWORD, W.DWORD, POINTER(_Brush), W.DWORD, POINTER(W.DWORD)),
           (g32, "CreateFontW", H, *[I] * 5, *[W.DWORD] * 8, W.LPCWSTR), (g32, "GetDeviceCaps", I, W.HDC, I), (g32, "SetBkMode", I, W.HDC, I),
           (g32, "SetTextColor", W.COLORREF, W.HDC, W.COLORREF), (g32, "TextOutW", W.BOOL, W.HDC, I, I, W.LPCWSTR, I),
           (g32, "GetTextExtentPoint32W", W.BOOL, W.HDC, W.LPCWSTR, I, POINTER(W.SIZE)), (g32, "Rectangle", W.BOOL, W.HDC, I, I, I, I),
           (g32, "Ellipse", W.BOOL, W.HDC, I, I, I, I), (g32, "MoveToEx", W.BOOL, W.HDC, I, I, W.LPVOID), (g32, "LineTo", W.BOOL, W.HDC, I, I),
           (g32, "BitBlt", W.BOOL, W.HDC, I, I, I, I, W.HDC, I, I, W.DWORD)):
    _tell(*_f)

KEY = 0x030201  # drawn as fully transparent


def _color(text):
    """#rrggbb the way Windows wants it."""
    n = int(text[1:], 16)
    return n >> 16 | n & 0xFF00 | (n & 0xFF) << 16


def _need(value, what):
    if not value:
        raise OSError(f"{what} failed ({ctypes.get_last_error()})")
    return value


class Canvas:
    """Always on top, never in the way of the mouse, never focused, and hidden from screen capture."""

    def __init__(self, name="MirrorOverlay"):
        self.hwnd = self.dc = self.bitmap = self.first = None
        self.size, self.tools, self.name = (0, 0), {}, f"{name}{id(self)}"
        self.used, self.old, self.fresh = [], [], True  # the areas with something on them: in this picture, and in the one before
        self.instance = k32.GetModuleHandleW(None)
        self.proc = WNDPROC(self._message)  # Windows keeps calling it, so it has to stay alive
        _need(u32.RegisterClassW(byref(_Class(proc=self.proc, instance=self.instance, name=self.name))), "RegisterClass")
        try:
            # layered, click-through, not in the taskbar, on top, never activated
            self.hwnd = _need(u32.CreateWindowExW(0x80000 | 0x20 | 0x80 | 0x8 | 0x8000000, self.name, "", 0x80000000, 0, 0, 1, 1, None, None, self.instance, None), "CreateWindow")
            _need(u32.SetLayeredWindowAttributes(self.hwnd, KEY, 255, 1), "SetLayeredWindowAttributes")
            u32.SetWindowDisplayAffinity(self.hwnd, 0x11)  # keep our own drawing out of the frames we analyse
            screen = u32.GetDC(None)
            self.dc, self.dpi = _need(g32.CreateCompatibleDC(screen), "CreateCompatibleDC"), g32.GetDeviceCaps(screen, 90)
            u32.ReleaseDC(None, screen)
            g32.SetBkMode(self.dc, 1)
        except BaseException:
            self.close()
            raise

    def _message(self, hwnd, message, wparam, lparam):
        if message == 0x84:
            return -1  # the mouse goes to whatever is behind
        return u32.DefWindowProcW(hwnd, message, wparam, lparam)

    def wait(self, ms):
        """Let Windows talk to the window for this long."""
        end, msg = k32.GetTickCount() + ms, W.MSG()
        while True:
            while u32.PeekMessageW(byref(msg), None, 0, 0, 1):
                u32.DispatchMessageW(byref(msg))
            left = end - k32.GetTickCount()
            if left <= 0 or left > ms:  # the second: the clock of Windows started again from zero
                return
            u32.MsgWaitForMultipleObjects(0, None, False, left, 0x4FF)

    def show(self, x, y, w, h):
        """Lay it over this part of the screen, without taking the focus."""
        if self.size != (w, h):
            screen = u32.GetDC(None)
            new = g32.CreateCompatibleBitmap(screen, w, h)
            u32.ReleaseDC(None, screen)
            old = g32.SelectObject(self.dc, _need(new, "CreateCompatibleBitmap"))
            if self.bitmap:
                g32.DeleteObject(self.bitmap)
            else:
                self.first = old
            self.bitmap, self.size = new, (w, h)
            self.used, self.old = [(0, 0, w, h)], []
        _need(u32.SetWindowPos(self.hwnd, -1, x, y, w, h, 0x10 | 0x40), "SetWindowPos")

    def hide(self):
        u32.ShowWindow(self.hwnd, 0)

    # drawing: nothing shows until flip -------------------------------------
    def _tool(self, key, make):
        if key not in self.tools:
            self.tools[key] = _need(make(), key[0])
        return self.tools[key]

    def _brush(self, col):
        return self._tool(("brush", col), lambda: g32.CreateSolidBrush(col))

    def _pen(self, col, width):
        return self._tool(("pen", col, width), lambda: g32.CreatePen(0, width, _color(col)))

    def _font(self, points):
        return self._tool(("font", points), lambda: g32.CreateFontW(-round(points * self.dpi / 72), 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI Semibold"))

    def _use(self, *points, room=0):
        """Remember where something is drawn, as one area around it all. Measured: that is quicker than the whole screen, and
        also than many small areas, since each of them takes a moment to show."""
        xs, ys = points[::2], points[1::2]
        x1, y1, x2, y2 = max(0, min(xs) - room), max(0, min(ys) - room), min(self.size[0], max(xs) + room), min(self.size[1], max(ys) + room)
        if x1 < x2 and y1 < y2:
            if self.fresh or not self.used:
                self.used.append((x1, y1, x2, y2))
            else:
                a = self.used[-1]
                self.used[-1] = min(a[0], x1), min(a[1], y1), max(a[2], x2), max(a[3], y2)
            self.fresh = False

    def apart(self):
        """What is drawn next lies far from the rest, so it gets an area of its own."""
        self.fresh = True

    def clear(self):
        for part in self.used:
            u32.FillRect(self.dc, byref(W.RECT(*part)), self._brush(KEY))
        self.old, self.used, self.fresh = self.used, [], True

    def fill(self, x1, y1, x2, y2, col):
        box = round(x1), round(y1), round(x2), round(y2)
        self._use(*box)
        u32.FillRect(self.dc, byref(W.RECT(*box)), self._brush(_color(col)))

    def outline(self, x1, y1, x2, y2, col, width, oval=False):
        box = round(x1), round(y1), round(x2) + 1, round(y2) + 1
        self._use(*box, room=width)
        g32.SelectObject(self.dc, self._pen(col, width))
        g32.SelectObject(self.dc, g32.GetStockObject(5))  # no filling
        (g32.Ellipse if oval else g32.Rectangle)(self.dc, *box)

    def dashes(self, x1, y1, x2, y2, col, width=3):
        g32.SelectObject(self.dc, self._tool(("dashes", col, width), lambda: g32.ExtCreatePen(
            0x10000 | 0x200 | 7, width, byref(_Brush(0, _color(col), 0)), 2, (W.DWORD * 2)(8, 5))))
        line = round(x1), round(y1), round(x2), round(y2)
        self._use(*line, room=width)
        g32.MoveToEx(self.dc, *line[:2], None)
        g32.LineTo(self.dc, *line[2:])

    def measure(self, text, points):
        """(width, height) of a line of text."""
        g32.SelectObject(self.dc, self._font(points))
        size = W.SIZE()
        g32.GetTextExtentPoint32W(self.dc, text, len(text.encode("utf-16-le")) // 2, byref(size))
        return size.cx, size.cy

    def text(self, x, y, text, col, points):
        """On something that was filled: the edges of the letters are mixed with what is behind them."""
        g32.SelectObject(self.dc, self._font(points))
        g32.SetTextColor(self.dc, _color(col))
        g32.TextOutW(self.dc, round(x), round(y), text, len(text.encode("utf-16-le")) // 2)

    def flip(self):
        """Show what was drawn, all at once, so it never flickers."""
        dc = _need(u32.GetDC(self.hwnd), "GetDC")
        for x1, y1, x2, y2 in {*self.old, *self.used}:
            g32.BitBlt(dc, x1, y1, x2 - x1, y2 - y1, self.dc, x1, y1, 0xCC0020)
        u32.ReleaseDC(self.hwnd, dc)

    def close(self):
        if self.hwnd:
            u32.DestroyWindow(self.hwnd)
        if self.dc:
            if self.first:
                g32.SelectObject(self.dc, self.first)
            g32.DeleteDC(self.dc)
        for t in (self.bitmap, *self.tools.values()):
            if t:
                g32.DeleteObject(t)
        u32.UnregisterClassW(self.name, self.instance)
        self.hwnd = self.dc = self.bitmap = None
        self.tools = {}
