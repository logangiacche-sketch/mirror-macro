"""Keeps Mirror up to date from its releases on GitHub.

While Mirror is open it looks for a newer release, downloads it next to the settings and checks it.
The files are swapped the next time Mirror opens, before anything else is loaded. Settings are never touched.
When the new version can not open, the one before is put back and that release is skipped.
Only used where the EXE installed Mirror. In a developer's folder it does nothing.
"""
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

VERSION = "1.1.0"
REPO = "logangiacche-sketch/mirror-macro"  # owner/name on GitHub. tools/release.py fills it in
ROOT = Path(__file__).resolve().parent.parent
PARTS = "bssmacro", "ui", "README.md", "LICENSE.md"
MOST = 80_000_000  # bytes. A release is about a tenth of this
EVERY = 6 * 3600


def number(v):
    """1.10.0 comes after 1.9.2. None for anything that is not a version."""
    return tuple(map(int, v.split("."))) if isinstance(v, str) and re.fullmatch(r"\d{1,5}(\.\d{1,5}){2}", v) else None


def fetch(name, most, repo=None):
    """A file of the newest release."""
    q = urllib.request.Request(f"https://github.com/{repo or REPO}/releases/latest/download/{name}", headers={"User-Agent": "Mirror-Macro"})
    with urllib.request.urlopen(q, timeout=20) as r:
        data = r.read(most + 1)
    if len(data) > most:
        raise ValueError("The update is larger than it can be.")
    return data


class Updater:
    def __init__(self, home, wanted=lambda: True, root=ROOT, get=fetch, version=VERSION):
        self.root, self.wanted, self.get, self.version = Path(root), wanted, get, version
        self.dir = Path(home) / "update"
        self.ready, self.error, self.checked, self.busy, self.restart = None, "", 0.0, False, False
        self.lock = threading.Lock()

    def can(self):
        return bool(REPO) and (self.root / "version.txt").exists() and not (self.root / "tools").exists()

    def public(self):
        return dict(version=self.version, can=self.can(), ready=self.ready, error=self.error, checked=self.checked, busy=self.busy)

    # looking for one, while Mirror is open ------------------------------------
    def watch(self):
        def run():
            while True:
                if self.wanted():
                    self.check()
                time.sleep(EVERY)
        if self.can():
            threading.Thread(target=run, daemon=True).start()

    def check(self):
        """Look for a newer release and get it ready. Returns its version, or None when this is the newest."""
        with self.lock:
            self.busy, self.error = True, ""
            try:
                info = json.loads(self.get("update.json", 10_000))
                new = number(info.get("version"))
                if not new:
                    raise ValueError("The release has no version.")
                if new <= number(self.version) or info["version"] == self.skipped():
                    return None
                if self.ready != info["version"]:
                    self.stage(info["version"], self.get("update.zip", MOST), info["sha256"])
                    self.ready = info["version"]
                return self.ready
            except Exception as e:  # no internet, GitHub is busy: the next look is soon enough
                self.error = str(e) or type(e).__name__
                return None
            finally:
                self.busy, self.checked = False, time.time()

    def skipped(self):
        try:
            return (self.dir / "skip.txt").read_text(encoding="utf-8")
        except OSError:
            return ""

    def stage(self, version, data, sha):
        """Unpack a release beside the settings. Nothing of Mirror itself changes yet."""
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError("The download is damaged.")
        new = self.dir / "new"
        shutil.rmtree(new, ignore_errors=True)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            if any(n.split("/")[0] not in PARTS or ".." in n.split("/") or "\\" in n or ":" in n for n in names) or sum(i.file_size for i in z.infolist()) > 4 * MOST:
                raise ValueError("The update holds files that do not belong to Mirror.")
            if not {"bssmacro/__main__.py", "bssmacro/updater.py", "ui/index.html"} <= set(names):
                raise ValueError("The update is not complete.")
            z.extractall(new / "files", names)
        (new / "ready.txt").write_text(version, encoding="utf-8")  # last, so half an unpacked one is never used

    # swapping the files, before Mirror opens ------------------------------------
    def apply(self):
        """Put a waiting release in place. True when Mirror has to start again to use it."""
        new, old = self.dir / "new", self.dir / "old"
        try:
            version = (new / "ready.txt").read_text(encoding="utf-8")
        except OSError:
            return False
        if not self.can() or not number(version) or number(version) <= number(self.version):
            shutil.rmtree(new, ignore_errors=True)  # an EXE that is newer was opened in the meantime
            return False
        shutil.rmtree(old, ignore_errors=True)
        try:
            self.swap(new / "files", old)
        except OSError as e:
            self.error = str(e)
            return False
        finally:
            shutil.rmtree(new, ignore_errors=True)
        (old / "to.txt").write_text(version, encoding="utf-8")
        return True

    def swap(self, source, keep):
        """Move what is installed to keep, and source to where it was. All of it or nothing."""
        keep.mkdir(parents=True, exist_ok=True)
        done = []
        try:
            for name in PARTS:
                if (source / name).exists():
                    if (self.root / name).exists():
                        (self.root / name).rename(keep / name)
                    done.append(name)
                    (source / name).rename(self.root / name)
        except OSError:
            for name in reversed(done):
                here = self.root / name
                if here.exists() and (keep / name).exists():
                    here.rename(source / name)
                if (keep / name).exists():
                    (keep / name).rename(here)
            raise

    def fine(self):
        """This version opened, so the one before is not needed any more."""
        shutil.rmtree(self.dir / "old", ignore_errors=True)

    def undo(self):
        """The version that was just put in place does not open: go back. True when there was one to go back to."""
        old = self.dir / "old"
        try:
            version = (old / "to.txt").read_text(encoding="utf-8")
            self.swap(old, self.dir / "bad")
        except OSError:
            return False
        (self.dir / "skip.txt").write_text(version, encoding="utf-8")
        shutil.rmtree(self.dir / "bad", ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)
        return True

    def again(self):
        """Open Mirror once more. The new one waits until this one is gone."""
        subprocess.Popen([sys.executable, "-m", "bssmacro", "--again"], cwd=self.root, close_fds=True)
