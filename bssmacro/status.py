"""Session statistics, Discord webhook updates and report charts."""
import http.client
import io
import json
import queue
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import deque
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

WEBHOOK = re.compile(r"https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d{5,25}/[\w-]{20,120}")
PICS = Path(__file__).resolve().parent.parent / "ui" / "img"
COLORS = dict(info=0x74DFC3, good=0x4CC38A, warn=0xF08C3A, bad=0xE5534B)


def human(n):
    n = float(n)
    for unit in ("", "K", "M", "B", "T", "Qd", "Qn", "Sx"):
        if abs(n) < 1000:
            return f"{n:.0f}" if unit == "" else f"{n:.2f}{unit}"
        n /= 1000
    return f"{n:.2f}Sp"


def picture(name):
    """PNG bytes of one of the game pictures the interface uses, such as "Blue Flower" or "potTacky"."""
    p = PICS / (re.sub(r"[^a-z0-9]", "", (name or "").lower()) + ".webp")
    if not name or not p.exists():
        return None
    out = io.BytesIO()
    Image.open(p).convert("RGBA").save(out, "PNG")
    return out.getvalue()


def clock(s):
    s = int(s)
    return f"{s // 3600}h {s % 3600 // 60:02d}m" if s >= 3600 else f"{s // 60}m {s % 60:02d}s"


class Stats:
    KEYS = ("tokens", "dupes", "kills", "quests", "collected", "planters", "disconnects", "converts", "errors", "petals", "missed", "blended")

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.started = time.time()
            self.count = dict.fromkeys(self.KEYS, 0)
            self.names = {}
            self.parts = {}  # "kills" -> {"Ladybug": 3}, and the same for quests, planters and the rest
            self.items, self.items_at = {}, 0.0  # item -> (had at the start, has now), and when that was read
            self.honey = []  # (time, total)
            self.rates = []  # (time, honey per second, pollen per second)
            self.bag = deque(maxlen=3600)
            self.time = {}  # task -> seconds
            self.log = deque(maxlen=400)
            self.hour = dict(self.count)
            self.hour_at = self.started

    def add(self, key, n=1, name=None):
        with self.lock:
            if key in self.count:
                self.count[key] += n
            if name:
                into = self.names if key in ("tokens", "dupes") else self.parts.setdefault(key, {})
                into[name] = into.get(name, 0) + n

    def found(self, items, now):
        """What the inventory holds: {item: (at the start, now)}."""
        with self.lock:
            self.items, self.items_at = dict(items), now

    def changes(self):
        """[(item, how many more or fewer than at the start, how many now)], what you gained first."""
        with self.lock:
            return sorted(((k, b - a, b) for k, (a, b) in self.items.items() if a != b), key=lambda c: (c[1] < 0, -abs(c[1]), c[0]))

    def spend(self, task, seconds):
        with self.lock:
            self.time[task] = self.time.get(task, 0) + seconds

    def honey_sample(self, total, now=None):
        """Reject readings that cannot be right: a drop, or an impossible jump."""
        now = now or time.time()
        with self.lock:
            if self.honey:
                t, last = self.honey[-1]
                if total < last or (last > 1000 and total > last * 3 and now - t < 900):
                    # a genuine change repeats: accept after three agreeing reads (spending honey lowers it)
                    self._odd = getattr(self, "_odd", 0) + 1
                    if self._odd < 3:
                        return False
                    if total < last:  # honey was spent: shift history so gains stay correct
                        d = last - total
                        self.honey = [(a, b - d) for a, b in self.honey]
            self._odd = 0
            self.honey.append((now, total))
            if len(self.honey) > 3000:
                self.honey = self.honey[::2]
            return True

    def rate_sample(self, honey, pollen, now=None):
        if honey is None and pollen is None:
            return
        with self.lock:
            last = self.rates[-1] if self.rates else (0, 0, 0)
            self.rates.append((now or time.time(), last[1] if honey is None else honey, last[2] if pollen is None else pollen))
            if len(self.rates) > 3000:
                self.rates = self.rates[::2]

    def per_second(self, since=0):
        """Average (honey, pollen) per second. since is a time, or 0 for the whole session."""
        with self.lock:
            r = [x for x in self.rates if x[0] >= since]
        return tuple(sum(x[i] for x in r) / len(r) for i in (1, 2)) if r else (0, 0)

    def earned(self, since=0):
        with self.lock:
            pts = [p for p in self.honey if p[0] >= since]
            return pts[-1][1] - pts[0][1] if len(pts) > 1 else 0

    def per_hour(self):
        with self.lock:
            if len(self.honey) < 2:
                return 0
            span = self.honey[-1][0] - self.honey[0][0]
            return (self.honey[-1][1] - self.honey[0][1]) / span * 3600 if span > 60 else 0

    def write(self, level, title, detail=""):
        with self.lock:
            self.log.append(dict(t=time.time(), level=level, title=title, detail=detail))

    def public(self):
        ph, earned, ps, items = self.per_hour(), self.earned(), self.per_second(time.time() - 90), self.changes()
        with self.lock:
            step = max(1, len(self.honey) // 160)
            return dict(started=self.started, count=dict(self.count), names=dict(self.names), parts={k: dict(v) for k, v in self.parts.items()}, earned=earned, per_hour=ph, items=items, items_at=self.items_at,
                        honey_s=ps[0], pollen_s=ps[1], rates=[[round(t), a, b] for t, a, b in self.rates[::max(1, len(self.rates) // 160)]],
                        honey=self.honey[-1][1] if self.honey else None,
                        series=[[round(t), h] for t, h in self.honey[::step]], time=dict(self.time),
                        log=list(self.log)[-120:])


def _font(size, bold=False):
    for f in (("seguisb.ttf", "segoeuib.ttf") if bold else ("segoeui.ttf",)):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


BG, CARD, LINE, INK, DIM = (20, 21, 25), (30, 32, 38), (48, 51, 59), (243, 244, 246), (160, 166, 176)
MINT, GOLD, ROSE, SKY, PLUM = (116, 223, 195), (245, 190, 72), (240, 130, 170), (110, 160, 245), (180, 140, 240)


class Canvas:
    """A picture for Discord, drawn at twice its size and then shrunk, so every edge is smooth."""
    S = 2

    def __init__(self, w, h):
        self.size = (w, h)
        self.im = Image.new("RGB", (w * self.S, h * self.S), BG)
        self.d = ImageDraw.Draw(self.im)

    def wide(self, t, size, bold=False):
        return self.d.textlength(str(t), font=_font(size * self.S, bold)) / self.S

    def text(self, x, y, t, size, fill=INK, bold=False, anchor="la", room=None):
        t = str(t)
        while room and len(t) > 2 and self.wide(t, size, bold) > room:
            t = t[:-2].rstrip() + "…"
        self.d.text((x * self.S, y * self.S), t, font=_font(size * self.S, bold), fill=fill, anchor=anchor)

    def box(self, x0, y0, x1, y1, fill=CARD, r=16):
        self.d.rounded_rectangle(tuple(v * self.S for v in (x0, y0, x1, y1)), r * self.S, fill=fill)

    def pic(self, name, x, y, size):
        f = PICS / (re.sub(r"[^a-z0-9]", "", name.lower()) + ".webp")
        if f.exists():
            a = Image.open(f).convert("RGBA").resize((size * self.S, size * self.S), Image.LANCZOS)
            self.im.paste(a, (int(x * self.S), int(y * self.S)), a)

    def photo(self, im, x0, y0, x1, y1):
        """A picture (BGR array) that fills this box."""
        W, H = int((x1 - x0) * self.S), int((y1 - y0) * self.S)
        a = Image.fromarray(im[:, :, ::-1])
        k = max(W / a.width, H / a.height)
        a = a.resize((max(W, round(a.width * k)), max(H, round(a.height * k))), Image.LANCZOS)
        a = a.crop(((a.width - W) // 2, (a.height - H) // 2, (a.width - W) // 2 + W, (a.height - H) // 2 + H))
        m = Image.new("L", (W, H), 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, W, H), 16 * self.S, fill=255)
        self.im.paste(a, (int(x0 * self.S), int(y0 * self.S)), m)

    def graph(self, x0, y0, x1, y1, series, name):
        """series: [(label, colour, [(t, v)])] on one scale."""
        S = self.S
        self.box(x0, y0, x1, y1)
        self.text(x0 + 22, y0 + 16, name, 18, bold=True)
        x = x1 - 22
        for label, c, _ in reversed(series if len(series) > 1 else []):
            self.text(x, y0 + 18, label, 15, DIM, anchor="ra")
            x -= self.wide(label, 15) + 16
            self.d.ellipse(((x - 4) * S, (y0 + 24) * S, (x + 6) * S, (y0 + 34) * S), fill=c)
            x -= 22
        a0, b0, a1, b1 = x0 + 92, y0 + 58, x1 - 28, y1 - 40
        every = [q for _, _, l in series for q in l]
        top = max((v for _, v in every), default=0)
        if top <= 0 or len(series[0][2]) < 2:
            return self.text((x0 + x1) / 2, (y0 + y1) / 2 + 10, "Fills in after a few minutes", 17, DIM, anchor="mm")
        t0, span = min(t for t, _ in every), max(1, max(t for t, _ in every) - min(t for t, _ in every))
        for i in range(4):
            y = b1 - (b1 - b0) * i / 3
            self.d.line((a0 * S, y * S, a1 * S, y * S), fill=LINE, width=S)
            self.text(a0 - 12, y, human(top * i / 3), 14, DIM, anchor="rm")
        for i in range(5):
            self.text(a0 + (a1 - a0) * i / 4, b1 + 11, clock(span * i / 4), 14, DIM, anchor="ma")
        for _, c, l in series:
            q = [((a0 + (a1 - a0) * (t - t0) / span) * S, (b1 - (b1 - b0) * v / top) * S) for t, v in l]
            shade = Image.new("RGBA", self.im.size, (0, 0, 0, 0))
            ImageDraw.Draw(shade).polygon(q + [(q[-1][0], b1 * S), (q[0][0], b1 * S)], fill=(*c, 34))
            self.im = Image.alpha_composite(self.im.convert("RGBA"), shade).convert("RGB")
            self.d = ImageDraw.Draw(self.im)
            self.d.line(q, fill=c, width=3 * S, joint="curve")

    def tiles(self, y, items, h=92):
        """Big numbers side by side: [(name, value, colour)]."""
        w = (self.size[0] - 72 - 12 * (len(items) - 1)) / len(items)
        for i, (k, v, col) in enumerate(items):
            x = 36 + i * (w + 12)
            self.box(x, y, x + w, y + h)
            self.text(x + 20, y + 12, k, 15, DIM)
            self.text(x + 20, y + 36, v, 32, col, True, room=w - 36)

    def png(self):
        out = io.BytesIO()
        self.im.resize(self.size, Image.LANCZOS).save(out, "PNG", optimize=True)
        return out.getvalue()


def rate_image(stats, title, since, shot=None, tiles=()):
    """PNG bytes for while it gathers: honey and pollen per second as a graph, over a picture of the game."""
    with stats.lock:
        rates = [x for x in stats.rates if x[0] >= since]
    c = Canvas(1000, 760 if shot is not None else 470)
    c.pic("logo", 36, 26, 44)
    c.text(94, 30, title, 26, bold=True)
    c.tiles(88, [(k, v, [GOLD, MINT, INK, INK][min(i, 3)]) for i, (k, v) in enumerate(tiles)])
    c.graph(36, 192, 964, 440, [("Honey", GOLD, [(t, a) for t, a, _ in rates]), ("Pollen", MINT, [(t, b) for t, _, b in rates])], "Per second")
    if shot is not None:
        c.photo(shot, 36, 452, 964, 734)
    return c.png()


def signed(n):
    return f"{n:+,}".replace("-", "\u2212")


def report_image(stats, since=0, title="Session report", queue=()):
    """PNG bytes with everything: honey, activity, bug runs, bosses, planters, quests, what was collected, the tokens, what your
    inventory gained and lost, and the blender. queue: [(item, made, how many you want)]"""
    p = stats.public()
    with stats.lock:
        pts, rates = [x for x in stats.honey if x[0] >= since], [x for x in stats.rates if x[0] >= since]
    c = Canvas(1200, 1602)
    c.pic("logo", 36, 28, 60)
    c.text(112, 30, title, 30, bold=True)
    c.text(112, 68, "Mirror Macro, running for " + clock(time.time() - (since or p["started"])), 17, DIM)
    span = pts[-1][0] - pts[0][0] if len(pts) > 1 else 0
    earned = pts[-1][1] - pts[0][1] if len(pts) > 1 else 0
    hs, ps = stats.per_second(since)
    n, parts = p["count"], p["parts"]
    c.tiles(112, [("Honey made", human(earned), GOLD), ("Honey per hour", human(earned / span * 3600 if span > 60 else 0), GOLD), ("Honey per second", human(hs), GOLD),
                  ("Pollen per second", human(ps), MINT)])
    c.graph(36, 216, 1164, 448, [("Honey", GOLD, [(t, h - pts[0][1]) for t, h in pts])], "Honey made")
    c.graph(36, 460, 1164, 672, [("Honey", GOLD, [(t, a) for t, a, _ in rates]), ("Pollen", MINT, [(t, b) for t, _, b in rates])], "Per second")

    def part(x, y, w, h, name, rows, none, total=None, bars=False):
        """One card: name, a total, and up to as many rows as fit."""
        c.box(x, y, x + w, y + h)
        c.text(x + 20, y + 14, name, 18, bold=True)
        if total:
            c.text(x + w - 20, y + 14, total, 18, MINT, True, "ra")
        fit = int((h - 56) // 26)
        if len(rows) > fit:
            rows = rows[:fit - 1] + [("and more", f"+{len(rows) - fit + 1}", 0)]
        for i, (k, v, share) in enumerate(rows):
            yy = y + 48 + i * 26
            if bars:
                c.box(x + 190, yy + 6, x + w - 110, yy + 14, LINE, 4)
                c.box(x + 190, yy + 6, x + 190 + max(8, (w - 300) * share), yy + 14, [MINT, GOLD, ROSE, SKY, PLUM][i % 5], 4)
            c.text(x + 20, yy, k, 15, DIM, room=160 if bars else w - 100)
            c.text(x + w - 20, yy, v, 15, INK, anchor="ra")
        if not rows:
            c.text(x + w / 2, y + h / 2 + 12, none, 15, DIM, anchor="mm")
    ranked = lambda d: sorted(d.items(), key=lambda kv: -kv[1])
    lines = lambda key, fmt="{:,}": [(k, fmt.format(v), 0) for k, v in ranked(parts.get(key, {}))]
    total = sum(p["time"].values()) or 1
    part(36, 684, 558, 212, "Activity", [(k, clock(v), v / total) for k, v in ranked(p["time"])], "Shows up while the macro runs", bars=True)
    c.box(606, 684, 1164, 896)
    c.text(626, 698, "Tokens", 18, bold=True)
    c.text(1144, 698, f"{n['tokens']:,}" + (f" and {n['dupes']:,} duped" if n["dupes"] else ""), 18, MINT, True, "ra")
    got = ranked(p["names"])[:14]
    for i, (k, v) in enumerate(got):
        x, y = 626 + i % 7 * 75, 732 + i // 7 * 80
        c.pic("tok" + k, x + 12, y, 46)
        c.text(x + 35, y + 50, f"x{v:,}", 15, DIM, anchor="ma")
    if not got:
        c.text(885, 800, "Tokens the AI collects show up here", 15, DIM, anchor="mm")
    w = 368
    part(36, 908, w, 200, "Bug runs", lines("kills"), "No bugs yet", f"{n['kills']:,}" if n["kills"] else None)
    part(36 + w + 12, 908, w, 200, "Bosses", lines("bosses"), "No bosses yet")
    part(36 + 2 * (w + 12), 908, w, 200, "Quests", lines("quests"), "No quests yet", f"{n['quests']:,}" if n["quests"] else None)
    part(36, 1120, w, 200, "Planters", lines("planters"), "No planters yet", f"{n['planters']:,}" if n["planters"] else None)
    part(36 + w + 12, 1120, w, 200, "Nectar gained", lines("nectar", "{:.0f}%"), "No nectar yet")
    part(36 + 2 * (w + 12), 1120, w, 200, "Collected", lines("collected"), "Nothing yet", f"{n['collected']:,}" if n["collected"] else None)
    c.box(36, 1332, 36 + 2 * w + 12, 1572)
    c.text(56, 1346, "Items", 18, bold=True)
    items = p["items"]
    if items:
        c.text(36 + 2 * w - 8, 1348, "Since the start", 15, DIM, anchor="ra")
    for i, (k, d, _) in enumerate(items[:18]):
        x, y = 56 + i % 3 * 240, 1382 + i // 3 * 30
        c.pic(k, x, y - 2, 24)
        c.text(x + 32, y, k, 15, DIM, room=122)
        c.text(x + 222, y, signed(d), 15, MINT if d > 0 else ROSE, True, "ra")
    if not items:
        c.text(36 + w, 1462, "Nothing gained or used yet" if p["items_at"] else "Counted while it makes honey", 15, DIM, anchor="mm")
    part(36 + 2 * (w + 12), 1332, w, 240, "Blender", [(k, v, 0) for k, v in blended(p, queue)], "Nothing blended yet", f"{n['blended']:,} made" if n["blended"] else None)
    return c.png()


def blended(p, queue):
    """[(item, text)]: how far each thing in the queue is, then the parts that were made for them."""
    out = [(k, f"{made:,} of {want:,}") for k, made, want in queue]
    names = {k for k, _, _ in queue}
    return out + [(k, f"{v:,} made") for k, v in sorted(p["parts"].get("blended", {}).items(), key=lambda kv: -kv[1]) if k not in names]


class Webhook(threading.Thread):
    """Sends embeds in the background so the macro never waits for the network. On whenever there is a link."""
    FEED_EVERY = 1.0  # seconds between pictures of the live feed, unless Discord asks for more

    def __init__(self, cfg):
        super().__init__(daemon=True, name="webhook")
        self.cfg, self.q, self.error = cfg, queue.Queue(maxsize=40), ""
        self.feed, self.sent = None, 0  # (link, message id, sent when it was posted)
        self.nudge = threading.Event()  # another message went out, so the feed has to move below it
        self.line, self.wait = None, self.FEED_EVERY

    def begin(self):
        if not self.ident:
            self.start()

    def send(self, title, detail="", level="info", image=None, fields=(), thumb=None, footer=""):
        link = self.cfg()["status"]["webhook"]
        if not link:
            return False
        try:
            self.q.put_nowait((link, title, detail, level, image, list(fields), thumb, footer))
            return True
        except queue.Full:
            return False

    @staticmethod
    def build(title, detail, level, image, fields, thumb=None, footer="", replace=None):
        """One message with the Mirror logo, a game picture in the corner and a large image.
        replace: for the live feed, whether this changes a message that is there already."""
        embed = dict(title=title[:250], description=detail[:3900], color=COLORS.get(level, COLORS["info"]), author=dict(name="Mirror Macro"),
                     timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     fields=[dict(name=k, value=str(v)[:1000], inline=True) for k, v in fields][:25])
        if footer:
            embed["footer"] = dict(text=footer[:2000])
        files = []
        for key, name, data in (("logo", "logo.png", None if replace is not None else picture("logo")), ("thumb", "thumb.png", picture(thumb)), ("image", None, image)):
            if not data:
                continue
            name = name or ("image.png" if data[:4] == b"\x89PNG" else "image.jpg")
            files.append((name, data))
            url = "attachment://" + name
            if key == "logo":
                embed["author"]["icon_url"] = url
            else:
                embed["thumbnail" if key == "thumb" else "image"] = dict(url=url)
        body = dict(username="Mirror Macro", embeds=[embed], allowed_mentions=dict(parse=[]))
        if replace:  # editing: these files take the place of the old ones
            body["attachments"] = [dict(id=i, filename=n) for i, (n, _) in enumerate(files)]
        if not files:
            return json.dumps(body).encode(), "application/json"
        b = uuid.uuid4().hex
        data = f'--{b}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n{json.dumps(body)}\r\n'.encode()
        for i, (name, raw) in enumerate(files):
            data += (f'--{b}\r\nContent-Disposition: form-data; name="files[{i}]"; filename="{name}"\r\n'
                     f'Content-Type: image/{name[-3:].replace("jpg", "jpeg")}\r\n\r\n').encode() + raw + b"\r\n"
        return data + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"

    def deliver(self, url, *parts):
        self._ask(url, "POST", self.build(*parts))
        self.sent += 1
        self.nudge.set()

    @staticmethod
    def _ask(url, method, body=None, query="", tail="", tries=4):
        """One request to a webhook link. Returns what Discord answered."""
        if not WEBHOOK.fullmatch(url):
            raise ValueError("That is not a Discord webhook link. It should start with https://discord.com/api/webhooks/")
        data, kind = body or (None, None)
        req = urllib.request.Request(url + tail + query, data, {"User-Agent": "DiscordBot (local, 1.0)", **({"Content-Type": kind} if kind else {})}, method=method)
        for attempt in range(tries):
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    raw = r.read()
                return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < tries - 1:
                    time.sleep(min(30, float(e.headers.get("Retry-After") or 2)))
                    continue
                if tail and e.code == 404:
                    raise KeyError("message") from None
                if e.code in (401, 404):
                    raise ValueError("Discord does not recognise this webhook. It may have been deleted.") from None
                raise ValueError(f"Discord refused the message (error {e.code}).") from None
            except urllib.error.URLError:
                if attempt == tries - 1:
                    raise ValueError("Could not reach Discord. Check your internet connection.") from None
                time.sleep(2 ** attempt)

    def quick(self, url, method, body=None, query="", tail=""):
        """Like _ask, over a line that stays open: a picture arrives in about half the time. It also learns how fast Discord lets us go."""
        if not WEBHOOK.fullmatch(url):
            raise ValueError("That is not a Discord webhook link.")
        host, path = url[8:].split("/", 1)
        data, kind = body or (None, None)
        head = {"User-Agent": "DiscordBot (local, 1.0)", **({"Content-Type": kind} if kind else {})}
        try:
            for fresh in (False, True):  # an idle line may have been closed by the other side
                if fresh or not self.line or self.line.host != host:
                    self.line = http.client.HTTPSConnection(host, timeout=12)
                try:
                    self.line.request(method, "/" + path + tail + query, data, head)
                    r = self.line.getresponse()
                    raw = r.read()
                    break
                except (http.client.HTTPException, OSError):
                    self.line.close()
                    if fresh:
                        raise
        except (http.client.HTTPException, OSError):
            self.line = None
            return self._ask(url, method, body, query, tail, 2)  # perhaps this network only works through a proxy
        num = lambda k: float(r.headers.get(k) or 0)
        if r.status == 429:
            self.wait = min(30, num("Retry-After") or 2)
            return None
        left, reset = num("X-RateLimit-Remaining"), num("X-RateLimit-Reset-After")
        self.wait = max(self.FEED_EVERY, min(10, reset / (left + 1))) if r.headers.get("X-RateLimit-Remaining") else self.FEED_EVERY
        if tail and r.status == 404:
            raise KeyError("message")
        if r.status >= 400:
            raise ValueError("Discord does not recognise this webhook. It may have been deleted." if r.status in (401, 404) else f"Discord refused the message (error {r.status}).")
        return json.loads(raw) if raw else {}

    def frame(self, image, title, detail, footer):
        """Show the next picture of the live feed. When anything else was posted, it moves below that at once, so it is always the last message."""
        url = self.cfg()["status"]["webhook"]
        parts, old = ("Live feed: " + title, detail, "info", image, [], None, footer), None
        self.nudge.clear()
        if self.feed and (self.feed[0] != url or self.sent != self.feed[2]):
            old, self.feed = self.feed, None
        if self.feed:
            try:
                return self.quick(url, "PATCH", self.build(*parts, replace=True), tail=f"/messages/{self.feed[1]}")
            except KeyError:
                self.feed = None  # somebody deleted it
        sent = self.sent
        new = self.quick(url, "POST", self.build(*parts, replace=False), "?wait=true")
        if new:
            self.feed = (url, new["id"], sent)
        if old and new:  # only now, so there is never a gap
            self._remove(old)
        elif old:
            self.feed = old

    def _remove(self, feed):
        try:
            self._ask(feed[0], "DELETE", tail=f"/messages/{feed[1]}", tries=2)
        except (KeyError, ValueError):
            pass

    def end_feed(self):
        """Take the live feed's message away."""
        feed, self.feed = self.feed, None
        if feed:
            self._remove(feed)

    def run(self):
        while True:
            item = self.q.get()
            try:
                self.deliver(*item)
                self.error = ""
            except Exception as e:  # never include the link itself, it is a secret
                self.error = str(e).replace(item[0], "the webhook")
            self.q.task_done()
