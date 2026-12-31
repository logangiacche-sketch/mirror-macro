"""Make dist/Mirror Macro.exe from this folder and an earlier Mirror Macro.exe, whose installer and Python are used again.

    python tools/rebuild_exe.py "path/to/an earlier Mirror Macro.exe"

For when tools/build_exe.py is not at hand. The program files come from this folder, everything under python/ from the old file.
"""
import hashlib
import io
import re
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHARED = "bssmacro", "ui"  # and these two files:
FILES = "README.md", "LICENSE.md"
WHEN = 2026, 1, 1, 0, 0, 0  # always the same, so the same files give the same EXE


def find(exe):
    """Where the packed files and the version stand in the EXE: (start, length, start of the version)."""
    at = exe.find(b"PK\3\4")
    size = struct.unpack_from("<I", exe, at - 4)[0]
    if at < 0 or not zipfile.is_zipfile(io.BytesIO(exe[at:at + size])):
        raise SystemExit("This is not a Mirror Macro.exe.")
    m = re.compile(rb"\0*\x10\0\0\0([0-9a-f]{16})").match(exe, at + size)
    if not m:
        raise SystemExit("The version was not found in this EXE.")
    return at, size, m.start(1)


def ours():
    """{name in the EXE: contents} of what belongs to Mirror itself. Settings are never in it."""
    out = {n: (ROOT / n).read_bytes() for n in FILES}
    for top in SHARED:
        for p in sorted((ROOT / top).rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                out[p.relative_to(ROOT).as_posix()] = p.read_bytes()
    return out


def pack(old, size):
    """The new packed files, made exactly as long as the old ones, so nothing else in the EXE has to move."""
    files = ours()
    with zipfile.ZipFile(io.BytesIO(old)) as z:
        files.update({n: z.read(n) for n in z.namelist() if n.startswith("python/") and not n.endswith("/")})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for n, data in files.items():
            i = zipfile.ZipInfo(n, WHEN)
            i.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(i, data, compresslevel=9)
    data = buf.getvalue()
    room = size - len(data)
    if room < 0:
        raise SystemExit(f"The new files are {-room:,} bytes too large for this EXE.")
    end = data.rfind(b"PK\5\6")
    start = struct.unpack_from("<I", data, end + 16)[0]  # the list of contents. The space goes in front of it, where nobody looks
    tail = bytearray(data[end:])
    struct.pack_into("<I", tail, 16, start + room)
    return data[:start] + bytes(room) + data[start:end] + bytes(tail), room


def main(source):
    exe = bytearray(Path(source).read_bytes())
    at, size, version = find(exe)
    new, room = pack(bytes(exe[at:at + size]), size)
    exe[at:at + size] = new
    exe[version:version + 16] = hashlib.sha256(new).hexdigest()[:16].encode()  # another version, so opening it updates Mirror
    out = ROOT / "dist" / "Mirror Macro.exe"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(exe)
    print(f"{out}\n{len(exe):,} bytes, version {exe[version:version + 16].decode()}, {room:,} bytes to spare")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
