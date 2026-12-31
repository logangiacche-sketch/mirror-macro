"""Tad sync: two computers with the same code tell each other what they are doing, so that an alt gathers next to the main.

The messages go through ntfy.sh, a free relay that needs no account. The address there and the key both come from the code, and
everything is encrypted and signed before it leaves, so the relay sees neither the code nor what is said.
Never sent: names, links, or anything else about the player."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.request

from . import data as D

RELAY = "https://ntfy.sh/"
LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # without those that look alike
BEAT = 900  # seconds between messages when nothing changes: the relay allows 250 a day
GONE = 2100  # seconds after which the other computer counts as gone
SPACE = 6  # seconds between two messages at least
STATES = ("on", "off")


def new_code():
    c = "".join(secrets.choice(LETTERS) for _ in range(12))
    return "-".join(c[i:i + 4] for i in (0, 4, 8))


def clean(code):
    """The code the way both computers must have it, or "" when it is not one."""
    c = "".join(x for x in str(code).upper() if x.isalnum())
    return "-".join(c[i:i + 4] for i in (0, 4, 8)) if len(c) == 12 and set(c) <= set(LETTERS) else ""


class Seal:
    """Encrypts and signs with keys made from the code."""

    def __init__(self, code):
        raw = hashlib.scrypt(code.encode(), salt=b"mirror macro tad sync 1", n=2 ** 14, r=8, p=1, dklen=80)
        self.topic, self.key, self.sign = "mt" + raw[:16].hex(), raw[16:48], raw[48:]

    def _mix(self, nonce, data):
        out = bytearray()
        for i in range(0, len(data), 32):
            pad = hmac.new(self.key, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest()
            out += bytes(a ^ b for a, b in zip(data[i:i + 32], pad))
        return bytes(out)

    def close(self, what):
        nonce = os.urandom(16)
        body = nonce + self._mix(nonce, json.dumps(what, separators=(",", ":")).encode())
        return base64.urlsafe_b64encode(body + hmac.new(self.sign, body, hashlib.sha256).digest()[:16]).decode()

    def open(self, text):
        """What was said, or None when it was not made with this code."""
        try:
            raw = base64.urlsafe_b64decode(text)
            body, tag = raw[:-16], raw[-16:]
            if len(raw) < 34 or not hmac.compare_digest(tag, hmac.new(self.sign, body, hashlib.sha256).digest()[:16]):
                return None
            out = json.loads(self._mix(body[:16], body[16:]))
            return out if isinstance(out, dict) else None
        except (ValueError, TypeError):
            return None


def checked(m):
    """Only what is expected, so that nothing odd gets further than here. None when it makes no sense."""
    if m.get("role") not in ("main", "alt") or not isinstance(m.get("t"), (int, float)) or m.get("state") not in STATES:
        return None
    field = m.get("field")
    return dict(role=m["role"], id=str(m.get("id", ""))[:16], t=float(m["t"]), state=m["state"],
                field=field if field in D.FIELDS else None)


class Post:
    """The relay itself. Tests put something else in its place."""

    def send(self, topic, text):
        req = urllib.request.Request(RELAY + topic, text.encode(), {"User-Agent": "tad", "Content-Type": "text/plain"}, method="POST")
        with urllib.request.urlopen(req, timeout=15) as r:
            r.read()

    def listen(self, topic, since, alive):
        """Yields (id, text) as it comes in, on one connection that stays open."""
        with urllib.request.urlopen(urllib.request.Request(f"{RELAY}{topic}/json?since={since}", headers={"User-Agent": "tad"}), timeout=90) as r:
            for line in r:  # the relay says something every 45 seconds, so a dead line is noticed
                if not alive():
                    return
                m = json.loads(line)
                yield (m["id"], m["message"]) if m.get("event") == "message" and "message" in m else (None, None)


class Tad:
    """store: the settings. on_start, on_stop: called when the main starts or stops and this alt follows it."""

    def __init__(self, store, post=None, on_start=lambda: None, on_stop=lambda: None, now=time.time):
        self.store, self.post, self.on_start, self.on_stop, self.now = store, post or Post(), on_start, on_stop, now
        self.me = secrets.token_hex(4)
        self.lock, self.wake = threading.Lock(), threading.Event()
        self.mine = dict(state="off", field=None)
        self.other, self.seal, self.code, self.error, self.linked = None, None, None, "", False
        self.sent, self.sent_at, self.turn = None, -1e9, 0
        self.run_id = 0

    @property
    def cfg(self):
        return self.store.data["tad"]

    def apply(self):
        """Connect, change over or disconnect after a setting changed."""
        c = self.cfg
        code = clean(c["code"]) if c["enabled"] else ""
        if code == (self.code or ""):
            self.wake.set()  # the role may have changed
            return
        self.run_id += 1
        self.code, self.other, self.sent, self.linked, self.error = code, None, None, False, ""
        self.wake.set()
        if code:
            self.seal = Seal(code)
            for job in (self._listen, self._talk):
                threading.Thread(target=job, args=(self.run_id, self.seal), daemon=True).start()

    # what is said ------------------------------------------------------------------
    def tell(self, state, field=None):
        """Whether this computer is macroing, and the field it gathers in. While it does something else that stays the last one."""
        new = dict(state=state, field=field)
        if new != self.mine:
            self.mine = new
            self.wake.set()

    def _talk(self, run, seal):
        wait = SPACE
        while run == self.run_id:
            self.wake.wait(5)
            self.wake.clear()
            what = dict(self.mine, role=self.cfg["role"])
            key = dict(what, field=None) if what["role"] == "alt" else what  # only the main has to say every field
            if run != self.run_id or key == self.sent and self.now() - self.sent_at < BEAT:
                continue
            try:
                self.post.send(seal.topic, seal.close(dict(what, id=self.me, t=self.now())))
                self.sent, self.sent_at, self.error, wait = key, self.now(), "", SPACE
            except (OSError, ValueError) as e:
                self.error = "The relay is busy. Trying again soon." if getattr(e, "code", 0) == 429 else "No connection to the relay. Trying again."
                wait = min(300, wait * 2)
            time.sleep(wait if self.error else SPACE)

    def _listen(self, run, seal):
        since, wait = "1h", 2
        while run == self.run_id:
            try:
                for i, text in self.post.listen(seal.topic, since, lambda: run == self.run_id):
                    self.linked, wait = True, 2
                    if i:
                        since = i
                        self.hear(seal.open(text))
            except (OSError, ValueError, KeyError):
                pass
            self.linked = False
            if run == self.run_id:
                time.sleep(wait)
                wait = min(120, wait * 2)

    def hear(self, m):
        m = m and checked(m)
        if not m or m["id"] == self.me or self.other and m["t"] < self.other["t"] or self.now() - m["t"] > GONE or m["t"] - self.now() > 3600:
            return
        was, self.other = self.other, m
        c = self.cfg
        if c["role"] == "alt" and m["role"] == "main" and c["follow_start"] and self.now() - m["t"] < 120:
            on, before = m["state"] != "off", was and was["state"] != "off"
            if on and not before:
                self.on_start()
            elif before and not on:
                self.on_stop()

    # what the engine asks ------------------------------------------------------------
    def main(self):
        """What the main is doing, when this is its alt and it was heard from lately. Otherwise None."""
        c, o = self.cfg, self.other
        if not c["enabled"] or c["role"] != "alt" or not o or o["role"] != "main" or self.now() - o["t"] > GONE or o["state"] == "off":
            return None
        return o

    def field(self):
        """The field to be in now to be with the main, or None to go on as usual."""
        m = self.main()
        return m and m["field"]

    def public(self):
        c, o = self.cfg, self.other
        here = bool(o and self.now() - o["t"] < GONE)
        return dict(on=bool(self.code), linked=self.linked, error=self.error, clash=here and o["role"] == c["role"],
                    other=dict(role=o["role"], state=o["state"], field=o["field"], ago=max(0, round(self.now() - o["t"]))) if here else None)
