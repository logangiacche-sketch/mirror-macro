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

from . import blender
from . import data as D
from .status import clock, human

REST = "https://discord.com/api/v10"
GATEWAY = "wss://gateway.discord.gg/?v=10&encoding=json"
TOKEN = re.compile(r"[\w-]{20,40}\.[\w-]{5,10}\.[\w-]{25,80}")
AGENT = "DiscordBot (local, 1.0)"
GREEN, RED, BLUE, GREY = 3, 4, 1, 2
FRESH = 15  # seconds between changes of the numbers on the panel
KEEP = 14 * 60  # seconds after a press that Discord lets us change it
COLORS = dict(on=0x3BA55D, wait=0xFAA61A, off=0x747F8D, bad=0xED4245)

PAGES = dict(main="Overview", jobs="Jobs", fields="Fields", collect="Collect", fight="Bugs and bosses", blender="Blender", settings="Settings")
JOBS = {"gather.enabled": "Gathering", "planters.enabled": "Planters", "blender.enabled": "Blender", "corrupt.enabled": "Duped tokens",
        "quests.polar.enabled": "Polar Bear", "quests.bucko.enabled": "Bucko Bee", "quests.riley.enabled": "Riley Bee",
        "machines.printer.enabled": "Sticker Printer", "machines.stack.enabled": "Sticker Stack", "machines.condenser.enabled": "Nectar Condenser"}
SWITCHES = {"general.red_cannon": "Red cannon", "general.glider": "Glider", "ai.dupes": "Duped tokens in AI", "reconnect.enabled": "Rejoin", "reconnect.recover": "Recover by itself"}
BLEND = {"blender.enabled": "Blender", "blender.tickets": "Use tickets", "blender.buy_jelly": "Buy Royal Jelly", "blender.gather": "Gather for it"}
NUMBERS = {"general.move_speed": "Movement speed", "general.hive_bees": "Bees in your hive", "general.pad_retries": "Retries for a missed pad",
           "general.max_task_retries": "Tries for a job", "corrupt.minutes": "Minutes in a corrupted field", "blender.ticket_max": "Most tickets for the blender",
           "gather.balloon_max_minutes": "Empty the balloon after (min)", "reconnect.hive_misses": "Rejoin after missing the hive (times)", "reconnect.stall": "Rejoin after no honey (min, 0 = off)"}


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

    def __init__(self, code):
        super().__init__(f"Discord refused that (error {code}).")
        self.code = code


def rest(method, path, body=None, token="", image=None):
    """One request to Discord. image: a JPEG to go with it."""
    data, head = None, {"User-Agent": AGENT}
    if token:
        head["Authorization"] = "Bot " + token
    if image:
        b = uuid.uuid4().hex
        data = (f'--{b}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n{json.dumps(body)}\r\n'
                f'--{b}\r\nContent-Disposition: form-data; name="files[0]"; filename="game.jpg"\r\nContent-Type: image/jpeg\r\n\r\n').encode() + image + f"\r\n--{b}--\r\n".encode()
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
            raise Refused(e.code) from None


# the panel -------------------------------------------------------------------------
def button(label, do, style=GREY, off=False):
    return dict(type=2, label=label[:80], custom_id=do, style=style, disabled=off)


def option(label, value, on=False, about=""):
    return dict(label=str(label)[:100], value=str(value)[:100], default=bool(on), **({"description": about[:100]} if about else {}))


def choose(do, place, options, many=False):
    """A list to pick from. many: any number of them, also none."""
    return dict(type=3, custom_id=do, placeholder=place[:150], options=options[:25], min_values=0 if many else 1, max_values=len(options[:25]) if many else 1)


def rows(*parts):
    """Rows for the panel. Discord allows 5, with 5 buttons or one list each."""
    out = []
    for p in parts:
        if isinstance(p, dict):
            out.append([p])
        else:
            out += [p[i:i + 5] for i in range(0, len(p), 5)]
    return [dict(type=1, components=r) for r in out if r][:5]


class Panel:
    """What the panel shows, and what a press does. Everything goes through the same door as the app itself, so the same checks apply."""

    def __init__(self, api):
        self.api = api

    @property
    def cfg(self):
        return self.api._store.data

    def ask(self, name, *args):
        r = self.api.call(name, list(args))
        if not r["ok"]:
            raise ValueError(r["error"])
        return r["value"]

    def set(self, path, value):
        self.ask("set", path, value)
        self.api.changed()

    def at(self, path):
        v = self.cfg
        for k in path.split("."):
            v = v[k]
        return v

    def switch(self, names, page):
        return [button(name + (": on" if self.at(p) else ": off"), f"flip:{page}:{p}", GREEN if self.at(p) else GREY) for p, name in names.items()]

    def view(self, page="main", arg=""):
        """The whole message for one page."""
        page = page if page in PAGES else "main"
        text, parts, fields = getattr(self, "_" + page)(arg)
        s = self.api._engine.status()
        color = COLORS["wait" if s["paused"] else "on" if s["running"] else "bad" if s["error"] else "off"]
        embed = dict(title="Mirror Macro" if page == "main" else PAGES[page], description=text[:3900], color=color, fields=[dict(name=k, value=str(v)[:1000], inline=True) for k, v in fields])
        nav = choose("go", "Go to", [option(name, k, k == page) for k, name in PAGES.items()])
        return dict(content="", embeds=[embed], components=rows(nav, *parts), allowed_mentions=dict(parse=[]))

    def _main(self, arg):
        e = self.api._engine
        s, p = e.status(), e.stats.public()
        if s["running"]:
            text = f"**{'Paused' if s['paused'] else s['task'] or 'Starting'}**\n{s['detail']}"
        else:
            text = f"**Stopped**\n{s['error']}" if s["error"] else "**Ready**" if self.api._game.hwnd() else "**Roblox is closed**\nStart opens it, unless rejoining is turned off."
        n = p["count"]
        fields = [("Honey made", human(e.stats.earned())), ("Honey per hour", human(p["per_hour"])), ("Backpack", f"{s['bag']:.0f}%"), ("Running for", clock(e.now() - e.stats.started)),
                  ("Quests", n["quests"]), ("Problems", n["errors"])] if s["running"] else []
        run, pause = s["running"], s["paused"]
        return text, [[button("Start", "start", GREEN, run), button("Resume" if pause else "Pause", "pause", BLUE, not run), button("Stop", "stop", RED, not run)],
                      [button("Refresh", "go:main"), button("Picture", "picture"), button("Rejoin Roblox", "rejoin", GREY, not run)]], fields

    def _jobs(self, arg):
        return "Green jobs are on. Press one to switch it.", [self.switch(JOBS, "jobs")], []

    def _fields(self, arg):
        slots = self.cfg["gather"]["slots"]
        if not slots:
            return "No fields yet.", [[button("Add a field", "slot:add:0", BLUE)]], []
        i = min(int(arg) if arg.isdigit() else 0, len(slots) - 1)
        s = slots[i]
        ways = [("pattern", "Pattern"), ("ai", "AI Gather"), *((k, v["name"]) for k, v in D.PRESETS.items() if v["field"] in (None, s["field"]))]
        lines = [f"{'🟢' if x['enabled'] else '⚫'} {'**' if j == i else ''}{j + 1}. {x['field']}{'**' if j == i else ''}: {x['minutes']:g} min, {dict(ways, **{k: v['name'] for k, v in D.PRESETS.items()}).get(x['mode'], x['mode'])}" for j, x in enumerate(slots)]
        return "\n".join(lines), [
            choose("slot:pick", "Field to change", [option(f"{j + 1}. {x['field']}", j, j == i) for j, x in enumerate(slots)]),
            choose(f"slot:field:{i}", "Gather in", [option(f, f, f == s["field"]) for f in D.FIELDS]),
            choose(f"slot:mode:{i}", "How", [option(name, k, k == s["mode"]) for k, name in ways]),
            [button("On" if s["enabled"] else "Off", f"slot:flip:{i}", GREEN if s["enabled"] else GREY), button("-5 min", f"slot:less:{i}"), button("+5 min", f"slot:more:{i}"),
             button("Add a field", f"slot:add:{i}", BLUE, len(slots) >= 10), button("Remove", f"slot:drop:{i}", RED, len(slots) < 2)]], []

    def _collect(self, arg):
        on, keys = self.cfg["collect"]["items"], list(D.COLLECT)
        parts = [choose(f"collect:{i}", "What to collect", [option(D.COLLECT[k]["name"], k, on[k]["enabled"]) for k in keys[i:i + 25]], True) for i in range(0, len(keys), 25)]
        return "Everything that is ticked gets collected. Open the list, tick or untick, and close it.\n\n" + (", ".join(D.COLLECT[k]["name"] for k in keys if on[k]["enabled"]) or "Nothing is on."), parts, []

    def _fight(self, arg):
        mobs, bosses = self.cfg["bugs"]["mobs"], self.cfg["bosses"]
        on = lambda m: any(mobs[m]["fields"].values())
        text = f"**Bug runs:** {', '.join(m for m in D.MOBS if on(m)) or 'none'}\n**Bosses:** {', '.join(b for b in D.BOSSES if bosses[b]['enabled']) or 'none'}\n\nKill now works while the macro is stopped."
        return text, [choose("mobs", "Bug runs", [option(m, m, on(m)) for m in D.MOBS], True), choose("bosses", "Bosses", [option(b, b, bosses[b]["enabled"]) for b in D.BOSSES], True),
                      choose("kill", "Kill a boss now", [option(b, b) for b in D.BOSSES])], []

    def _blender(self, arg):
        v = blender.view(self.api._store.state, self.cfg["blender"], time.time())
        q = v["queue"]
        text = "\n".join(f"{i + 1}. {x['name']}: {x['made']:,} of {x['amount']:,}, {x['batch']} at a time" for i, x in enumerate(q)) or "The queue is empty."
        if v["short"]:
            text += "\n\n**Still needed:** " + ", ".join(f"{x['n']:,} {x['name']}" for x in v["short"])
        return text, [choose("blend:add", "Add to the queue", [option(blender.NAMES[k], k) for k in blender.RECIPES]),
                      q and choose("blend:drop", "Take out of the queue", [option(f"{i + 1}. {x['name']}", i) for i, x in enumerate(q)]) or [], self.switch(BLEND, "blender")], []

    def _settings(self, arg):
        return "\n".join(f"{name}: **{self.at(p):g}**" for p, name in NUMBERS.items()), [choose("number", "Change a number", [option(name, p, about=f"Now {self.at(p):g}") for p, name in NUMBERS.items()]), self.switch(SWITCHES, "settings")], []

    def press(self, do, values):
        """Do what was pressed. Returns (page, its argument), or a dict: a window that asks for something first."""
        what, *a = do.split(":")
        if what == "go":
            return (a or values or ["main"])[0], ""
        if what in ("start", "pause", "stop"):
            self.ask(what, *([True] if what == "start" else []))  # start: opens the game too when it is closed
            time.sleep(0.4)  # so the panel already shows it
            return "main", ""
        if what == "rejoin":
            self.api._engine.rejoin()
            return "main", ""
        if what == "flip" and a[1] in {**JOBS, **SWITCHES, **BLEND}:
            self.set(a[1], not self.at(a[1]))
            return a[0], ""
        if what == "slot":
            return "fields", self.slot(a[0], a[1] if len(a) > 1 else "", values)
        if what == "collect":
            at = int(a[0])
            for k in list(D.COLLECT)[at:at + 25]:
                if self.cfg["collect"]["items"][k]["enabled"] != (k in values):
                    self.set(f"collect.items.{k}.enabled", k in values)
            return "collect", ""
        if what == "mobs":
            for m in D.MOBS:
                f = self.cfg["bugs"]["mobs"][m]["fields"]
                if any(f.values()) != (m in values):
                    self.set(f"bugs.mobs.{m}.fields", {k: m in values for k in f})
            return "fight", ""
        if what == "bosses":
            for b in D.BOSSES:
                if self.cfg["bosses"][b]["enabled"] != (b in values):
                    self.set(f"bosses.{b}.enabled", b in values)
            return "fight", ""
        if what == "kill":
            self.ask("test", "boss", values[0])
            time.sleep(0.4)
            return "main", ""
        if what == "blend" and a[0] == "drop":
            self.ask("blend", "remove", int(values[0]))
            self.api.changed()
            return "blender", ""
        if what == "blend" and a[0] == "add" and values[0] in blender.RECIPES:
            return self.window(f"blendnew:{values[0]}", blender.NAMES[values[0]], [("amount", "How many", "1"), ("batch", "How many at a time", "1")])
        if what == "number" and values[0] in NUMBERS:
            return self.window(f"setnum:{values[0]}", "Change a number", [("value", NUMBERS[values[0]], f"{self.at(values[0]):g}")])
        raise ValueError("This button is from an older version. Type /mirror for a new panel.")

    def slot(self, what, arg, values):
        if what == "pick":
            return values[0]
        i, slots = int(arg), self.api._store.get()["gather"]["slots"]
        if what == "add":
            self.ask("slot_add", next((f for f in D.FIELDS if f not in [s["field"] for s in slots]), "Sunflower"))
            self.api.changed()
            return str(len(slots))
        if i >= len(slots):
            raise ValueError("That field is not in the list any more.")
        if what == "field":
            slots[i] = dict(self.api._store.get()["gather"]["field_defaults"][values[0]], enabled=slots[i]["enabled"], minutes=slots[i]["minutes"])
        elif what == "mode":
            slots[i]["mode"] = values[0]
        elif what == "flip":
            slots[i]["enabled"] = not slots[i]["enabled"]
        elif what in ("less", "more"):
            slots[i]["minutes"] = max(1, slots[i]["minutes"] + (5 if what == "more" else -5))
        elif what == "drop" and len(slots) > 1:
            slots.pop(i)
        self.set("gather.slots", slots)
        return str(i)

    @staticmethod
    def window(do, title, asks):
        return dict(custom_id=do, title=title[:45], components=[dict(type=1, components=[dict(type=4, custom_id=k, label=label[:45], style=1, value=now, min_length=1, max_length=8)]) for k, label, now in asks])

    def filled(self, do, values):
        """A window was filled in."""
        what, arg = do.split(":", 1)
        try:
            v = {k: float(x.replace(",", ".").strip()) for k, x in values.items()}
            if any(x != x or abs(x) > 1e9 for x in v.values()):
                raise ValueError
        except ValueError:
            raise ValueError("Type a number.") from None
        if what == "setnum" and arg in NUMBERS:
            self.set(arg, v["value"])
            return "settings", ""
        if what == "blendnew" and arg in blender.RECIPES:
            self.ask("blend", "add", arg, int(v["amount"]), int(v["batch"]))
            self.api.changed()
            return "blender", ""
        raise ValueError("This window is from an older version. Type /mirror for a new panel.")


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
                self.api._engine.stats.write("warn", "The Discord bot could not do that", type(e).__name__)

    def _answer(self, i, kind, data=None):
        self.rest("POST", f"/interactions/{i['id']}/{i['token']}/callback", dict(type=kind, **({"data": data} if data is not None else {})))

    def handle(self, i):
        """One press, command or window."""
        user = ((i.get("member") or {}).get("user") or i.get("user") or {}).get("id", "")
        only_you = lambda text: self._answer(i, 4, dict(content=text[:1900], flags=64, allowed_mentions=dict(parse=[])))
        if not self.allowed(user):
            return only_you("Only the owner of this macro can use it.")
        d = i.get("data") or {}
        try:
            if i["type"] == 2:
                where = "main", ""
            elif i["type"] == 3 and d["custom_id"] == "picture":
                return self._picture(i)
            elif i["type"] == 3:
                where = self.panel.press(d["custom_id"], d.get("values") or [])
            elif i["type"] == 5:
                where = self.panel.filled(d["custom_id"], {c["custom_id"]: c["value"] for r in d["components"] for c in r["components"]})
            else:
                return
            if isinstance(where, dict):
                return self._answer(i, 9, where)
            view = self.panel.view(*where)
        except (ValueError, KeyError, IndexError) as e:
            return only_you(str(e).strip("'\"") if isinstance(e, ValueError) else "That did not work. Type /mirror for a new panel.")
        self._answer(i, 4 if i["type"] == 2 else 7, view)
        self.shown = (i["application_id"], i["token"], time.time(), view) if where[0] == "main" else None

    def _picture(self, i):
        self._answer(i, 5, dict(flags=64))  # only you see it
        shot, path = self.api._engine.snapshot(), f"/webhooks/{i['application_id']}/{i['token']}/messages/@original"
        if shot:
            self.rest("PATCH", path, dict(content="", attachments=[dict(id=0, filename="game.jpg")]), image=shot)
        else:
            self.rest("PATCH", path, dict(content="Roblox is closed or minimised."))

    def _refresh(self):
        """Keep the numbers on the overview going for a while."""
        if not self.shown:
            return
        app, token, at, old = self.shown
        if time.time() - at > KEEP:
            self.shown = None
            return
        try:
            view = self.panel.view()
            if view != old:
                self.rest("PATCH", f"/webhooks/{app}/{token}/messages/@original", view)
                self.shown = app, token, at, view
        except (Refused, OSError, ValueError):
            self.shown = None
