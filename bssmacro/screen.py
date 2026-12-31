"""Pictures of the screen straight from the graphics card (Windows desktop duplication). About ten times faster than the usual way.

Only plain ctypes. Anything that goes wrong raises OSError, and the caller uses the usual way instead.
"""
import ctypes
import time
import uuid
from ctypes import POINTER, byref, c_void_p, wintypes as W

import cv2
import numpy as np

LOST, WAIT = 0x887A0026, 0x887A0027


class _Guid(ctypes.Structure):
    _fields_ = [("b", ctypes.c_ubyte * 16)]


def _iid(s):
    return _Guid((ctypes.c_ubyte * 16)(*uuid.UUID(s).bytes_le))


class _Out(ctypes.Structure):  # DXGI_OUTPUT_DESC
    _fields_ = [("name", ctypes.c_wchar * 32), ("rect", W.RECT), ("attached", W.BOOL), ("turned", ctypes.c_int), ("monitor", c_void_p)]


class _Info(ctypes.Structure):  # DXGI_OUTDUPL_FRAME_INFO
    _fields_ = [("shown", ctypes.c_longlong), ("mouse", ctypes.c_longlong), ("count", W.UINT), ("merged", W.BOOL), ("protected", W.BOOL),
                ("px", ctypes.c_long), ("py", ctypes.c_long), ("pv", W.BOOL), ("meta", W.UINT), ("shape", W.UINT)]


class _Tex(ctypes.Structure):  # D3D11_TEXTURE2D_DESC
    _fields_ = [(n, W.UINT) for n in ("w", "h", "mips", "array", "format", "samples", "quality", "usage", "bind", "cpu", "misc")]


class _Map(ctypes.Structure):
    _fields_ = [("data", c_void_p), ("row", W.UINT), ("depth", W.UINT)]


def _call(obj, index, types=(), *args, ok=(0,)):
    """Call method number `index` of a COM object."""
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    r = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, *types)(table[index])(obj, *args) & 0xFFFFFFFF
    if r not in ok:
        raise OSError(f"screen {index}: {r:08x}")
    return r


def _void(obj, index, types=(), *args):
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    ctypes.WINFUNCTYPE(None, c_void_p, *types)(table[index])(obj, *args)


def _drop(*objs):
    for o in objs:
        if o:
            _void(o, 2)


class Duplicate:
    """One monitor. Not for several threads at once."""

    def __init__(self, x, y):
        self.dev = self.ctx = self.dup = self.tex = None
        self.kept_at = -9.0
        dxgi = adapter = out = out1 = None
        try:
            dev, ctx = c_void_p(), c_void_p()
            r = ctypes.WinDLL("d3d11").D3D11CreateDevice(None, 1, None, 0, None, 0, 7, byref(dev), None, byref(ctx)) & 0xFFFFFFFF
            if r:
                raise OSError(f"device {r:08x}")
            self.dev, self.ctx = dev, ctx
            dxgi, adapter = c_void_p(), c_void_p()
            _call(dev, 0, (c_void_p, c_void_p), byref(_iid("54ec77fa-1377-44e6-8c32-88fd5f44c84c")), byref(dxgi))
            _call(dxgi, 7, (c_void_p,), byref(adapter))
            for i in range(8):
                out = c_void_p()
                _call(adapter, 7, (W.UINT, c_void_p), i, byref(out))  # fails after the last one
                d = _Out()
                _call(out, 7, (c_void_p,), byref(d))
                if d.attached and d.rect.left <= x < d.rect.right and d.rect.top <= y < d.rect.bottom:
                    break
                _drop(out)
                out = None
            if out is None or d.turned > 1:
                raise OSError("no such monitor")
            self.left, self.top, self.right, self.bottom = d.rect.left, d.rect.top, d.rect.right, d.rect.bottom
            out1, dup = c_void_p(), c_void_p()
            _call(out, 0, (c_void_p, c_void_p), byref(_iid("00cddea8-939b-4b83-a340-a685226666cc")), byref(out1))
            _call(out1, 22, (c_void_p, c_void_p), dev, byref(dup))
            self.dup = dup
        except BaseException:
            self.close()
            raise
        finally:
            _drop(out1, out, adapter, dxgi)

    def grab(self, x, y, w, h, age=0.0):
        """The newest picture of a part of the monitor, BGR. age: one that was fetched this many seconds ago will do."""
        x, y = x - self.left, y - self.top
        if x < 0 or y < 0 or x + w > self.right - self.left or y + h > self.bottom - self.top:
            raise OSError("not on this monitor")
        end = time.perf_counter() + 0.25
        while not (self.tex and time.perf_counter() - self.kept_at < age):
            info, res = _Info(), c_void_p()
            r = _call(self.dup, 8, (W.UINT, c_void_p, c_void_p), 0 if self.tex else 50, byref(info), byref(res), ok=(0, WAIT))
            if r == WAIT:
                if self.tex:
                    break  # nothing on the screen changed since the last one
            else:
                try:
                    if info.shown or self.tex:
                        self._keep(res)
                finally:
                    _drop(res)
                    _call(self.dup, 14, ok=(0, LOST))
                if self.tex:
                    break
            if time.perf_counter() > end:
                raise OSError("no picture")
        m = _Map()
        _call(self.ctx, 14, (c_void_p, W.UINT, W.UINT, W.UINT, c_void_p), self.tex, 0, 1, 0, byref(m))
        try:
            rows = np.ctypeslib.as_array(ctypes.cast(m.data, POINTER(ctypes.c_ubyte)), (self.high, m.row))
            return cv2.cvtColor(rows[y:y + h, x * 4:(x + w) * 4].reshape(h, w, 4), cv2.COLOR_BGRA2BGR)
        finally:
            _void(self.ctx, 15, (c_void_p, W.UINT), self.tex, 0)

    def _keep(self, res):
        """Copy the picture to where the processor can read it."""
        t = c_void_p()
        _call(res, 0, (c_void_p, c_void_p), byref(_iid("6f15aaf2-d208-4e89-9ab4-489535d34f9c")), byref(t))
        try:
            if not self.tex:
                d = _Tex()
                _void(t, 10, (c_void_p,), byref(d))
                if d.format != 87:  # not plain 8-bit colours, such as HDR
                    raise OSError("colour format")
                d.mips = d.array = d.samples = 1
                d.quality = d.bind = d.misc = 0
                d.usage, d.cpu = 3, 0x20000
                tex = c_void_p()
                _call(self.dev, 5, (c_void_p, c_void_p, c_void_p), byref(d), None, byref(tex))
                self.tex, self.high = tex, d.h
            _void(self.ctx, 47, (c_void_p, c_void_p), self.tex, t)
            self.kept_at = time.perf_counter()
        finally:
            _drop(t)

    def close(self):
        _drop(self.tex, self.dup, self.ctx, self.dev)
        self.tex = self.dup = self.ctx = self.dev = None
