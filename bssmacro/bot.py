"""The Discord bot: a panel with buttons that controls the macro from a phone.

A webhook can only post, so this is a bot of your own. Discord tells it about every press over a connection that Mirror opens
itself, so nothing has to be opened in a router. It reads no messages. Only the owner of the bot, and the people you name, can use it.
"""
import base64
import hashlib
import json
import os
import queue
import random
import re
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from .panel import CARDS, ONLY_YOU, File, Loc, Panel, Window, read_window

REST = "https://discord.com/api/v10"
GATEWAY = "wss://gateway.discord.gg/?v=10&encoding=json"
TOKEN = re.compile(r"[\w-]{20,40}\.[\w-]{5,10}\.[\w-]{25,80}")
AGENT = "DiscordBot (local, 1.0)"
FRESH = 15  # seconds between changes of the numbers on the panel
KEEP = 14 * 60  # seconds after a press that its answer can be changed. After that it is changed as any other message of the bot


class Closed(Exception):
    """The connection is gone. code: what Discord said about it."""

    def __init__(self, code=0):
        super().__init__(f"closed ({code})")
        self.code = code


class Socket:
    """As much of a WebSocket as Discord needs."""

    def __init__(self, url, timeout=75):
        u = urllib.parse.urlsplit(url)
        safe = u.scheme == "wss"
        raw = socket.create_connection((u.hostname, u.port or (443 if safe else 80)), 15)
        try:
            self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname) if safe else raw
            key = base64.b64encode(os.urandom(16)).decode()
            self.sock.sendall((f"GET {u.path or '/'}{'?' + u.query if u.query else ''} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
            self.file = self.sock.makefile("rb")
            status, head = self.file.readline(4096), {}
            while (line := self.file.readline(4096)).strip():
                k, _, v = line.decode("latin-1").partition(":")
                head[k.strip().lower()] = v.strip()
            want = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            if b" 101" not in status or head.get("sec-websocket-accept") != want:
                raise OSError("Discord did not open the connection")
            self.sock.settimeout(timeout)  # Discord answers a sign of life every 41 seconds, so a dead line is noticed
        except BaseException:
            raw.close()
            raise
        self.lock = threading.Lock()

    def _send(self, op, data):
        n, mask = len(data), os.urandom(4)
        size = bytes([0x80 | n]) if n < 126 else b"\xfe" + struct.pack(">H", n) if n < 65536 else b"\xff" + struct.pack(">Q", n)
        body = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        with self.lock:
            self.sock.sendall(bytes([0x80 | op]) + size + mask + body)

    def send(self, what):
        self._send(1, json.dumps(what).encode())

    def _read(self, n):
        data = self.file.read(n)
        if len(data) < n:
            raise Closed()
        return data

    def recv(self):
        """The next message."""
        whole = b""
        while True:
            a, b = self._read(2)
            n = b & 127
            n = struct.unpack(">H", self._read(2))[0] if n == 126 else struct.unpack(">Q", self._read(8))[0] if n == 127 else n
            if n > 32 << 20:
                raise Closed()
            op, data = a & 15, self._read(n)
            if op == 8:
                raise Closed(struct.unpack(">H", data[:2])[0] if len(data) > 1 else 0)
            if op == 9:
                self._send(10, data)
            elif op in (0, 1, 2):
                whole += data
                if a & 128:
                    return json.loads(whole)

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class Refused(Exception):
    """Discord said no. code: the HTTP status."""

    def __init__(self, code, why=""):
        super().__init__(f"Discord refused that (error {code}).{' ' + why if why else ''}")
        self.code = code


def rest(method, path, body=None, token="", file=None):
    """One request to Discord. file: (name, bytes) to go with it."""
    data, head = None, {"User-Agent": AGENT}
    if token:
        head["Authorization"] = "Bot " + token
    if file:
        b = uuid.uuid4().hex
        data = (f'--{b}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n{json.dumps(body)}\r\n'
                f'--{b}\r\nContent-Disposition: form-data; name="files[0]"; filename="{file[0]}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode() + file[1] + f"\r\n--{b}--\r\n".encode()
        head["Content-Type"] = f"multipart/form-data; boundary={b}"
    elif body is not None:
        data, head["Content-Type"] = json.dumps(body).encode(), "application/json"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(REST + path, data, head, method=method), timeout=15) as r:
                raw = r.read()
            return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                time.sleep(min(10, float(e.headers.get("Retry-After") or 2)))
                continue
            raise Refused(e.code, e.read(300).decode("utf-8", "replace") if e.code == 400 else "") from None


# the connection -----------------------------------------------------------------------
class Bot:
    def __init__(self, api, rest=rest, socket=Socket, gateway=GATEWAY):
        self.api, self.rest, self.socket, self.gateway = api, rest, socket, gateway
        self.panel = Panel(api)
        self.token, self.run_id, self.line = "", 0, None
        self.app, self.owners, self.name = "", set(), ""
        self.online, self.error = False, ""
        self.q, self.shown = queue.Queue(maxsize=50), None  # presses to work on; the overview that still counts along
        self.worker = None

    def apply(self):
        """Connect, change over or disconnect after a setting changed."""
        c = self.api._store.data["status"]
        token = c["bot_token"] if c["bot"] and TOKEN.fullmatch(c["bot_token"]) else ""
        if token == self.token:
            return
        self.run_id += 1
        self.token, self.app, self.owners, self.name, self.online, self.error, self.shown = token, "", set(), "", False, "", None
        line, self.line = self.line, None
        if line:
            line.close()
        if token:
            threading.Thread(target=self._stay, args=(self.run_id, token), daemon=True, name="bot").start()
            if not self.worker:
                self.worker = threading.Thread(target=self._work, daemon=True, name="bot worker")
                self.worker.start()

    def public(self):
        return dict(on=bool(self.token), online=self.online, error=self.error, name=self.name, invite=self.invite())

    def invite(self):
        return f"https://discord.com/oauth2/authorize?client_id={self.app}&scope=bot+applications.commands&permissions=0" if self.app else ""

    def allowed(self, user):
        return user in self.owners or user in re.findall(r"\d{15,21}", self.api._store.data["status"]["bot_users"])

    def _stay(self, run, token):
        """Connected for as long as this token is the one in the settings."""
        wait = 2
        while run == self.run_id:
            t0 = time.time()
            try:
                if not self.app:
                    self._introduce(run, token)
                self._talk(run, token)
            except Refused as e:
                self.error = "Discord does not know this token. Copy it again from the Bot page." if e.code in (401, 403) else str(e)
                if e.code in (401, 403):
                    self.online = False
                    return
            except Closed as e:
                self.error = "The connection was closed. Trying again."
                if e.code == 4004:
                    self.online, self.error = False, "Discord does not know this token. Copy it again from the Bot page."
                    return
            except (OSError, ValueError, KeyError):
                self.error = "No connection to Discord. Trying again."
            if run != self.run_id:
                return
            self.online = False
            wait = 2 if time.time() - t0 > 120 else min(300, wait * 2)  # Discord allows 1,000 connections a day
            time.sleep(wait * random.uniform(0.8, 1.2))

    def _introduce(self, run, token):
        """Who the bot and its owner are, and the /mirror command."""
        a = self.rest("GET", "/oauth2/applications/@me", token=token)
        team = (a.get("team") or {}).get("members") or []
        owners = {m["user"]["id"] for m in team if m.get("membership_state") == 2} if team else {a["owner"]["id"]}
        self.rest("PUT", f"/applications/{a['id']}/commands", [dict(name="mirror", type=1, description="Control your macro with buttons")], token)
        if run == self.run_id:
            self.owners, self.name, self.app = owners, a.get("name", ""), a["id"]

    def _talk(self, run, token):
        line = self.socket(self.gateway)
        gone = threading.Event()
        seq = [None]
        try:
            if run != self.run_id:
                return
            self.line = line
            every = line.recv()["d"]["heartbeat_interval"] / 1000
            line.send(dict(op=2, d=dict(token=token, intents=0, properties=dict(os="windows", browser="mirror", device="mirror"))))  # intents 0: it sees no messages at all

            def beat():
                pause = every * random.random()
                while not gone.wait(pause):
                    try:
                        line.send(dict(op=1, d=seq[0]))
                    except OSError:
                        return
                    pause = every
            threading.Thread(target=beat, daemon=True).start()
            while run == self.run_id:
                m = line.recv()
                if m.get("s") is not None:
                    seq[0] = m["s"]
                if m["op"] == 1:
                    line.send(dict(op=1, d=seq[0]))
                elif m["op"] in (7, 9):  # it wants us to connect again
                    return
                elif m["op"] == 0 and m["t"] == "READY":
                    self.online, self.error = True, ""
                elif m["op"] == 0 and m["t"] == "INTERACTION_CREATE":
                    try:
                        self.q.put_nowait((time.time(), m["d"]))
                    except queue.Full:
                        pass
        finally:
            gone.set()
            line.close()

    def _work(self):
        while True:
            try:
                at, i = self.q.get(timeout=FRESH)
            except queue.Empty:
                self._refresh()
                continue
            try:
                if time.time() - at < 3:  # Discord gives up on a press after 3 seconds
                    self.handle(i)
            except Exception as e:  # never the token or a link
                self.api._engine.stats.write("warn", "The Discord bot could not do that", str(e) if isinstance(e, Refused) else type(e).__name__)

    def _answer(self, i, kind, data=None):
        self.rest("POST", f"/interactions/{i['id']}/{i['token']}/callback", dict(type=kind, **({"data": data} if data is not None else {})))

    def _tell(self, i, out):
        """Something only you see, after the press itself was answered: a few words or a file."""
        path = f"/webhooks/{i['application_id']}/{i['token']}"
        body = dict(content=(out.text if isinstance(out, File) else out)[:1900], flags=ONLY_YOU, allowed_mentions=dict(parse=[]))
        if isinstance(out, File):
            self.rest("POST", path, dict(body, attachments=[dict(id=0, filename=out.name)]), file=(out.name, out.data))
        else:
            self.rest("POST", path, body)

    def handle(self, i):
        """One press, command or window."""
        user = ((i.get("member") or {}).get("user") or i.get("user") or {}).get("id", "")
        only_you = lambda text: self._answer(i, 4, dict(content=text[:1900], flags=ONLY_YOU, allowed_mentions=dict(parse=[])))
        if not self.allowed(user):
            return only_you("Only the owner of this macro can use it.")
        d, loc, out, later = i.get("data") or {}, Loc(), None, False
        try:
            if i["type"] in (3, 5):
                where, _, key = d["custom_id"].partition("|")
                if not key:
                    return only_you("This panel is from an older version. Type /mirror for a new one.")
                loc = Loc.read(where)
                if key == "=picture":
                    return self._picture(i)
                values = read_window(d["components"]) if i["type"] == 5 else d.get("values") or []
                if self.panel.slow(loc, key):
                    self._answer(i, 6)  # Discord waits no longer than 3 seconds
                    later = True
                out = self.panel.act(loc, key, values, user in self.owners)
                if isinstance(out, Window):
                    return self._answer(i, 9, dict(out))
            elif i["type"] != 2:
                return
            view = self.panel.view(loc)
        except Exception as e:
            text = str(e).strip("'\"") if isinstance(e, ValueError) else "That did not work. Type /mirror for a new panel."
            return self._tell(i, text) if later else only_you(text)
        old = i["type"] != 2 and not ((i.get("message") or {}).get("flags") or 0) & CARDS  # such a message can not become a panel of rows
        here = f"/webhooks/{i['application_id']}/{i['token']}/messages/@original"
        if later:
            self.rest("PATCH", here, view)
        else:
            try:
                self._answer(i, 4 if i["type"] == 2 or old else 7, view)
            except Refused as e:
                if e.code == 400:
                    only_you("Discord did not accept this page. What it said is on Reports, Overview in Mirror. Your change was kept.")
                raise
        m = i.get("message") or {}
        mine = f"/channels/{m['channel_id']}/messages/{m['id']}" if m.get("channel_id") and m.get("id") and not old else ""
        self.shown = dict(here=here, mine=mine, at=time.time(), loc=str(loc), view=view, items=self.api._engine.stats.items_at)
        if out:
            self._tell(i, out if isinstance(out, File) else str(out))
        if not mine:
            try:  # where it stands, to keep it going after the answer itself can not be changed any more
                m = self.rest("GET", here) or {}
                if m.get("channel_id") and m.get("id"):
                    self.shown["mine"] = f"/channels/{m['channel_id']}/messages/{m['id']}"
            except (Refused, OSError, ValueError):
                pass

    def _picture(self, i):
        self._answer(i, 5, dict(flags=ONLY_YOU))  # only you see it
        shot, path = self.api._engine.snapshot(), f"/webhooks/{i['application_id']}/{i['token']}/messages/@original"
        if shot:
            self.rest("PATCH", path, dict(content="", attachments=[dict(id=0, filename="game.jpg")]), file=("game.jpg", shot))
        else:
            self.rest("PATCH", path, dict(content="Roblox is closed or minimised."))

    def _refresh(self):
        """Keep the last panel going: the overview all the time, and any other page when your items were counted, so that a list
        you have open does not close."""
        s = self.shown
        if not s or not self.token:
            return
        loc, counted = Loc.read(s["loc"]), self.api._engine.stats.items_at
        if (loc.page, loc.tab) != ("reports", "overview") and counted == s["items"]:
            return
        young = time.time() - s["at"] < KEEP
        if not young and not s["mine"]:
            self.shown = None
            return
        try:
            view = self.panel.view(loc)
            if view != s["view"]:
                self.rest("PATCH", s["here"] if young else s["mine"], view, **({} if young else {"token": self.token}))
                s.update(view=view, items=counted)
        except Refused:
            self.shown = None  # it was deleted, or the bot may not see that channel
        except (OSError, ValueError):
            pass
