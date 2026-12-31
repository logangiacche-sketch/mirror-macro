"""Make the files of a release, and put them on GitHub with --publish.

    python tools/release.py 1.2.0 "path/to/an earlier Mirror Macro.exe" ["what is new"] [--publish]

Everyone who has Mirror installed gets the newest release by itself. Commit and push the source first.
dist/update.zip is what they download, dist/update.json says which version it is, and Mirror-Macro.exe is for new people.
"""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rebuild_exe as R  # noqa: E402

DIST = R.ROOT / "dist"
SOURCE = R.ROOT / "bssmacro" / "updater.py"


def set_version(version):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit("A version looks like 1.2.0.")
    text = SOURCE.read_bytes().decode("utf-8")
    SOURCE.write_bytes(re.sub(r'^VERSION = ".*?"', f'VERSION = "{version}"', text, count=1, flags=re.M).encode("utf-8"))


def package(version):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, data in R.ours().items():
            i = zipfile.ZipInfo(name, R.WHEN)
            i.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(i, data, compresslevel=9)
    data = buf.getvalue()
    DIST.mkdir(exist_ok=True)
    (DIST / "update.zip").write_bytes(data)
    (DIST / "update.json").write_text(json.dumps(dict(version=version, sha256=hashlib.sha256(data).hexdigest())), encoding="utf-8")


def opens():
    """Try the package as it will be installed. A version that does not load must never be sent out."""
    # the installed one first: in a folder with a long path Windows can not load the libraries
    places = Path(os.environ.get("LOCALAPPDATA", "")) / "Mirror Macro", R.ROOT
    python = next((p for p in (x / "python" / "python.exe" for x in places) if p.exists()), sys.executable)
    with tempfile.TemporaryDirectory() as t:
        with zipfile.ZipFile(DIST / "update.zip") as z:
            z.extractall(t)
        code = "import sys; sys.path.insert(0, sys.argv[1]); import bssmacro.__main__; from bssmacro.api import Api; r = Api(desktop=False).call('boot'); print(r.get('error') or 'fine')"
        r = subprocess.run([str(python), "-B", "-c", code, t], cwd=t, capture_output=True, text=True,
                           env={**os.environ, "BSSMACRO_HOME": str(Path(t) / "home")})
        if r.stdout.strip() != "fine":
            raise SystemExit("This version does not open:\n" + r.stdout + r.stderr)


def main(version, exe, notes="", publish=False):
    repo = re.search(r'^REPO = "(.*?)"', SOURCE.read_text(encoding="utf-8"), re.M).group(1)
    set_version(version)
    package(version)
    opens()
    R.main(exe)
    shutil.copyfile(DIST / "Mirror Macro.exe", DIST / "Mirror-Macro.exe")
    if publish:
        gh = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
        subprocess.run([gh, "release", "create", f"v{version}", *(str(DIST / n) for n in ("Mirror-Macro.exe", "update.zip", "update.json")),
                        "--repo", repo, "--title", f"Mirror Macro {version}", "--notes", notes or "Fixes and improvements."], check=True)


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if x != "--publish"]
    if len(a) not in (2, 3):
        raise SystemExit(__doc__)
    main(*a, publish="--publish" in sys.argv)
