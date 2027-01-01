"""The app as a Discord message: the same pages, tabs and controls as ui/pages.js, one row for each setting.

A page is built from rows. Every button says where it stands and which row it belongs to, so a press builds that page again, finds the
row and does what it is for. Nothing else can be reached, and old panels keep working after Mirror was closed.
"""
import time

from . import blender, patterns, planters
from . import data as D
from .status import clock, human, report_image, signed
from .win import VK

GREEN, RED, BLUE, GREY = 3, 4, 1, 2
CARDS = 1 << 15  # the kind of message that is made of rows
ONLY_YOU = 64
MOST, TEXT = 40, 3900  # parts and letters Discord allows in one message
COLORS = dict(on=0x74DFC3, wait=0xFAA61A, off=0x747F8D, bad=0xED4245)

PAGES = dict(
    gather=("Gather", dict(fields="Fields", boosts="Boosts", settings="Settings", defaults="Field defaults", ai="AI Gather")),
    collect=("Collect", dict(dispensers="Dispensers", bugs="Bug runs", bosses="Bosses", boosts="Boosters", memory="Memory", beesmas="Beesmas", machines="Machines", misc="Misc")),
    planters=("Planters", dict(slots="Planters", bonus="Bonus items", settings="Settings")),
    quests=("Quests", dict(polar="Polar Bear", bucko="Bucko Bee", riley="Riley Bee")),
    tools=("Tools", dict(blender="Blender", dupes="Duped tokens", tad="Tad sync")),
    reports=("Reports", dict(overview="Overview", discord="Discord", details="Details")),
    settings=("Settings", dict(general="General", keys="Hotkeys", reconnect="Reconnect", look="Look", profiles="Profiles", order="Order", advanced="Advanced")),
    editor=("AI Editor", dict(tokens="Tokens", tuning="Tuning", simulator="Simulator")))
RETURNS = [("glide", "Glide"), ("walk", "Walk"), ("reset", "Reset")]
TRIGGERS = [("gather_start", "When I start gathering"), ("gather_minute", "At a minute I pick"), ("interval", "Over and over"), ("backpack", "When my bag fills up"),
            ("boosted", "In a boosted field"), ("at_hive", "At the hive"), ("attacking", "In a fight"), ("quest", "Only for goo quests")]
FACES = ["Ahead", "Half right", "Right", "Back right", "Behind", "Back left", "Left", "Half left"]
TILTS = [(-2, "Low"), (-1, "A bit low"), (0, "Normal"), (1, "A bit high"), (2, "High"), (3, "From above")]
JOBS = dict(planters="Planters", polar="Polar Bear", bucko="Bucko Bee", riley="Riley Bee", corrupt="Duped tokens", boosters="Boosters", beesmas="Beesmas", machines="Dispensers",
            memory="Memory Match", bosses="Bosses", bugs="Bug runs", blender="Blender", gather="Gathering")
STOCKS = dict(Paper="paper_stock", Ticket="ticket_stock", Festive="festive_stock", Sticker="sticker_stock")
GROUP = dict(any="any field", red="red fields", blue="blue fields", white="white fields")
KINDS = dict(kill="Kill", feed="Feed", booster="Use booster:", ant="Ant", rage="Collect rage", petals="Bloom petals:", goo="Goo in", color="Gather", any="Gather in", collect="Gather")


class Window(dict):
    """A window that asks for something first."""


class Note(str):
    """A few words that only you see."""


class File:
    def __init__(self, name, data, text=""):
        self.name, self.data, self.text = name, data, text


class Loc:
    """Where in the panel you are. n: which part of a long page. sub: what is picked on it."""

    def __init__(self, page="reports", tab="overview", n=0, sub=""):
        self.page = page if page in PAGES else "reports"
        tabs = PAGES[self.page][1]
        self.tab, self.n, self.sub = tab if tab in tabs else next(iter(tabs)), n, sub

    @classmethod
    def read(cls, text):
        page, tab, n, sub = text.split(".", 3)
        return cls(page, tab, int(n), sub)

    def __str__(self):
        return f"{self.page}.{self.tab}.{self.n}.{self.sub}"

    def pick(self, options, default=None):
        """What sub stands for: a place in a list."""
        return options[int(self.sub)] if self.sub.isdigit() and int(self.sub) < len(options) else default if default is not None else options[0]


def count(part):
    """How many parts Discord sees in this one."""
    return 1 + sum(count(p) for p in part.get("components", ())) + ("accessory" in part)


def letters(part):
    return len(part.get("content", "")) + sum(letters(p) for p in part.get("components", ()))


def cut(text, n):
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def plain(name):
    """A name you typed, so that it can not turn into a layout or a mention."""
    return "".join("\\" + c if c in "*_~`|>#[]()-" else c for c in str(name)).replace("@", "@\u200b")


def words(text):
    return dict(type=10, content=text or "\u200b")


def button(label, cid, style=GREY, off=False):
    return dict(type=2, label=cut(str(label), 80), custom_id=cid, style=style, disabled=bool(off))


def bar(part, width=12):
    full = round(max(0, min(1, part)) * width)
    return "▰" * full + "▱" * (width - full)


def pot(k):
    return D.PLANTERS[k]["name"].removeprefix("The ").removesuffix(" Planter")


class Page:
    """Collects the rows of one tab."""

    def __init__(self, panel, loc):
        self.p, self.loc, self.rows, self.does = panel, loc, [], {}

    def id(self, key):
        return f"{self.loc}|{key}"

    def on(self, key, fn, owner=False, slow=False):
        self.does[key] = fn, owner, slow

    def text(self, text):
        self.rows.append([words(cut(text, 1500))])

    def head(self, text):
        self.text(f"### {text}")

    def line(self, name, hint, part):
        """One setting: its name, a few words, and the control at the right."""
        self.rows.append([dict(type=9, components=[words(f"**{cut(name, 100)}**" + (f"\n-# {cut(hint, 220)}" if hint else ""))], accessory=part)])

    def do(self, key, label, fn, name, hint="", style=GREY, off=False, **k):
        """A button that does something."""
        self.on(key, lambda v: fn(), **k)
        self.line(name, hint, button(label, self.id(key), style, off))

    def toggle(self, path, name, hint="", then=None, get=None, put=None):
        now = (get or (lambda: self.p.at(path)))()

        def flip(_):
            (put or (lambda v: self.p.set(path, v)))(not now)
            if then:
                then(not now)
        self.on(path, flip)
        self.line(name, hint, button("On" if now else "Off", self.id(path), GREEN if now else GREY))

    def ask(self, key, name, hint, shown, title, fields, fn, style=GREY, **k):
        """A button that opens a window. fields: (key, label, what is in it, options or None)."""
        self.on(key, lambda v: self.window(key, title, fields), **k)
        self.on(key + "!", fn, **k)
        self.line(name, hint, button(shown, self.id(key), style))

    def window(self, key, title, fields):
        parts = []
        for k, label, now, *more in fields:
            opts = more[0] if more else None
            box = dict(type=3, custom_id=k, options=[dict(label=cut(t, 100), value=str(v), default=str(v) == str(now)) for v, t in opts][:25]) if opts else \
                dict(type=4, custom_id=k, style=1, value=str(now)[:200], min_length=0, max_length=500, required=False)
            if opts is None and now == "":
                box.pop("value")
            parts.append(dict(type=18, label=cut(label, 45), component=box))
        return Window(custom_id=self.id(key + "!"), title=cut(title, 45), components=parts)

    def number(self, path, name, unit="", hint=""):
        now = self.p.at(path)
        self.ask(path, name, hint, f"{now:g} {unit}".strip(), name, [("v", cut(f"{name}{f' ({unit})' if unit else ''}", 45), f"{now:g}")], lambda v: self.p.number(path, v["v"]))

    def count(self, key, name, hint, now, fn, label="Number"):
        """A number that is not a setting."""
        self.ask(key, name, hint, f"{now:,}", name, [("v", label, now)], lambda v: fn(self.p.whole(v["v"])))

    def secret(self, path, name, hint):
        """Something nobody should read in a channel: it can be put in, and is never shown."""
        self.ask(path, name, hint, "Change" if self.p.at(path) else "Add", name, [("v", f"{name}, empty removes it", "")], lambda v: self.p.set(path, v["v"]) and None, owner=True)

    def menu(self, key, place, options, fn, many=False):
        """A list to pick from: (value, name, chosen, a few words). Discord takes 25 in one list, so longer ones become two."""
        for i in range(0, len(options), 25):
            some, k = options[i:i + 25], f"{key}#{i // 25}" if len(options) > 25 else key
            self.on(k, (lambda v, some=some: fn(v, [str(o[0]) for o in some])) if many else lambda v: fn(v[0]))
            self.rows.append([dict(type=1, components=[dict(
                type=3, custom_id=self.id(k), placeholder=cut(place + (", more" if i else ""), 150), min_values=0 if many else 1, max_values=len(some) if many else 1,
                **({"required": False} if many else {}),
                options=[dict(label=cut(str(t), 100), value=str(v), default=bool(on), **({"description": cut(str(about), 100)} if about else {})) for v, t, on, about in some])])])

    def choose(self, path, name, options, hint="", now=None, put=None):
        """One of a few."""
        now = self.p.at(path) if now is None else now
        kinds = {str(v): v for v, _ in options}
        self.rows.append([words(f"**{name}**" + (f"\n-# {hint}" if hint else ""))])
        self.menu(path, name, [(v, t, v == now, "") for v, t in options], lambda v: (put or (lambda x: self.p.set(path, x)))(kinds[v]))
        self.join(1 + (len(options) - 1) // 25)

    def chips(self, key, name, options, put, hint=""):
        """Any number of them. options: (value, name, on). put(value, on) for each one that changed."""
        was = {str(v): (v, on) for v, _, on in options}

        def apply(picked, shown):
            for v in shown:
                if was[v][1] != (v in picked):
                    put(was[v][0], v in picked)
        self.rows.append([words(f"**{name}**" + (f"\n-# {hint}" if hint else ""))])
        self.menu(key, name, [(v, t, on, "") for v, t, on in options], apply, True)
        self.join(1 + (len(options) - 1) // 25)

    def join(self, n):
        """The last rows belong to the text above them, so a long page is not split between them."""
        tail = self.rows[-n:]
        del self.rows[-n:]
        self.rows[-1] += [p for r in tail for p in r]

    def sub(self, place, options, now):
        """Pick what the rest of this tab is about. options: (sub, name, about)."""
        def go(v):
            self.loc.sub, self.loc.n = v, 0
        self.menu("sub", place, [(v, t, str(v) == str(now), about) for v, t, about in options], go)

    def order(self, key, place, names, put):
        """A list whose order matters. Pick one, then type its new place."""
        keys = list(names)

        def move(v, which):
            l = [k for k in keys if k != which]
            l.insert(max(1, min(len(keys), self.p.whole(v["v"]))) - 1, which)
            put(l)
        self.text("\n".join(f"{i}. {names[k]}" for i, k in enumerate(keys, 1)))
        for i, k in enumerate(keys):
            self.on(f"{key}~{i}!", lambda v, k=k: move(v, k))
        self.menu(key, place, [(i, f"{i + 1}. {names[k]}", False, "") for i, k in enumerate(keys)],
                  lambda v: self.window(f"{key}~{v}", f"Move {names[keys[int(v)]]}", [("v", f"New place, 1 to {len(keys)}", int(v) + 1)]))


class Panel:
    def __init__(self, api):
        self.api = api

    # settings go through the same door as in the app, so the same checks apply
    @property
    def cfg(self):
        return self.api._store.data

    @property
    def engine(self):
        return self.api._engine

    def ask(self, name, *args):
        r = self.api.call(name, list(args))
        if not r["ok"]:
            raise ValueError(r["error"])
        return r["value"]

    def set(self, path, value):
        v = self.ask("set", path, value)
        self.api.changed()
        return v

    def then(self, name, *args):
        """Ask for something that changes more than one setting."""
        v = self.ask(name, *args)
        self.api.changed()
        return v

    def at(self, path):
        v = self.cfg
        for k in path.split("."):
            v = v[int(k)] if isinstance(v, list) else v[k]
        return v

    @staticmethod
    def whole(text):
        return int(Panel.value(text))

    @staticmethod
    def value(text):
        text = str(text).strip().replace(" ", "")
        text = text.replace(",", ".") if text.count(",") == 1 and "." not in text and len(text.split(",")[1]) != 3 else text.replace(",", "")
        try:
            v = float(text)
        except ValueError:
            raise ValueError("Type a number.") from None
        if v != v or abs(v) > 1e9:
            raise ValueError("Type a number.")
        return v

    def number(self, path, text):
        v = self.value(text)
        got = self.set(path, v)
        if abs(got - v) > 0.5:
            return Note(f"{v:g} is outside what is allowed, so it is set to {got:g}.")

    def test(self, kind, name=""):
        self.ask("test", kind, name)
        return Note("Started. Press Picture to watch.")

    # the message ----------------------------------------------------------------------
    def page(self, loc):
        b = Page(self, loc)
        getattr(self, f"_{loc.page}_{loc.tab}")(b)
        return b

    def view(self, loc):
        """The whole message."""
        b, top = self.page(loc), self.top(loc)
        fixed = sum(count(p) for p in top) + 4  # the card itself, two lines and the items
        room, pages, used, size = MOST - fixed - 4, [[]], 0, 0
        for r in b.rows:
            c, t = sum(count(p) for p in r), sum(letters(p) for p in r)
            if pages[-1] and (used + c > room or size + t > 2000):
                pages.append([])
                used = size = 0
            pages[-1].append(r)
            used, size = used + c, size + t
        loc.n = max(0, min(loc.n, len(pages) - 1))
        top = self.top(loc)
        b = self.page(loc)  # again, because the buttons say which part they are on
        start = sum(len(p) for p in pages[:loc.n])
        rows = [p for r in b.rows[start:start + len(pages[loc.n])] for p in r]
        if len(pages) > 1:
            rows.append(dict(type=1, components=[button("◀ Back", f"{loc}|=back", GREY, loc.n == 0), button(f"{loc.n + 1} of {len(pages)}", f"{loc}|=here", GREY, True), button("More ▶", f"{loc}|=more", BLUE, loc.n == len(pages) - 1)]))
        parts = [*top, dict(type=14), *rows, dict(type=14)]
        parts.append(words(self.items(min(2200 if (loc.page, loc.tab) == ("reports", "overview") else 700, TEXT - sum(letters(p) for p in parts)))))
        s = self.engine.status()
        return dict(flags=CARDS, allowed_mentions=dict(parse=[]), components=[dict(type=17, accent_color=COLORS["wait" if s["paused"] else "on" if s["running"] else "bad" if s["error"] else "off"], components=parts)])

    def top(self, loc):
        """What the side of the app shows: how it is going, Start, and the pages."""
        e = self.engine
        s, p = e.status(), e.stats.public()
        if s["running"]:
            head, more = "Paused" if s["paused"] else s["task"] or "Starting", s["detail"]
            more = (more + "\n" if more else "") + f"-# {human(p['earned'])} honey, {human(p['per_hour'])} an hour, bag {s['bag']:.0f}%, started <t:{p['started']:.0f}:R>"
        else:
            head, more = ("Stopped", s["error"]) if s["error"] else ("Ready", "") if self.api._game.hwnd() else ("Roblox is closed", "-# Start opens it, unless rejoining is turned off.")
        at, run = str(loc), s["running"]
        name, tabs = PAGES[loc.page]
        pick = lambda key, place, opts, now: dict(type=1, components=[dict(type=3, custom_id=f"{at}|={key}", placeholder=place, options=[dict(label=t, value=k, default=k == now) for k, t in opts])])
        return [words(f"## Mirror\n**{cut(head, 120)}**" + (f"\n{cut(more, 400)}" if more else "")),
                dict(type=1, components=[button("Start", f"{at}|=start", GREEN, run), button("Resume" if s["paused"] else "Pause", f"{at}|=pause", BLUE, not run), button("Stop", f"{at}|=stop", RED, not run),
                                         button("Refresh", f"{at}|=here2"), button("Picture", f"{at}|=picture")]),
                pick("page", "Page", [(k, v[0]) for k, v in PAGES.items()], loc.page), pick("tab", "Tab", tabs.items(), loc.tab)]

    def items(self, room):
        """What is in your inventory, what you gained or used first."""
        st = self.engine.stats
        with st.lock:
            seen, when = dict(st.items), st.items_at
        have = {**self.api._store.state.get("items", {}), **{k: b for k, (a, b) in seen.items()}}
        diff = {k: b - a for k, (a, b) in seen.items() if a != b}
        if not self.cfg["status"]["items"]:
            head = "### Items\n-# Counting is off. Turn on Track my items on Reports, Overview."
        elif not have:
            return "### Items\n-# Counted the first time your bees make honey after you press Start."
        else:
            head = "### Items\n-# " + (f"Counted <t:{when:.0f}:R>. In brackets: since Start" if when else "From the last time they were counted")
        names = sorted((k for k in have if have[k] or k in diff), key=lambda k: (k not in diff, -abs(diff.get(k, 0)), -have[k], k))
        out, left = head + "\n", len(names)
        for i, k in enumerate(names):
            one = f"**{k}** {have[k]:,} ({signed(diff[k])})" if k in diff else f"{k} {have[k]:,}"
            end = "\n" if k in diff and (i + 1 == len(names) or names[i + 1] not in diff) else "  •  "
            if len(out) + len(one) > room - 24:
                return out.rstrip(" •\n") + f"\n-# and {left} more" + ("" if room > 1500 else ", on Reports, Overview")
            out, left = out + one + end, left - 1
        return out.rstrip(" •\n")

    def act(self, loc, key, values, owner):
        """Do what was pressed. loc is moved to where the panel goes next. Returns a Note, a Window, a File or None."""
        if key.startswith("="):
            what = key[1:]
            if what == "page":
                loc.page, loc.tab, loc.n, loc.sub = values[0], next(iter(PAGES[values[0]][1])), 0, ""
            elif what == "tab" and values[0] in PAGES[loc.page][1]:
                loc.tab, loc.n, loc.sub = values[0], 0, ""
            elif what in ("back", "more"):
                loc.n = max(0, loc.n + (1 if what == "more" else -1))
            elif what in ("start", "pause", "stop"):
                self.ask(what, *([True] if what == "start" else []))  # start: opens the game too when it is closed
                time.sleep(0.4)  # so the panel already shows it
            return None
        fn, mine, _ = self.find(loc, key)
        if mine and not owner:
            raise ValueError("Only the owner of the bot can change this.")
        out = fn(values)
        return out if isinstance(out, (Window, File, Note)) else None

    def find(self, loc, key):
        does = self.page(loc).does
        if key not in does:
            raise ValueError("This changed in the meantime. Press Refresh.")
        return does[key]

    def slow(self, loc, key):
        """Whether it takes longer than Discord waits."""
        return not key.startswith("=") and self.find(loc, key)[2]

    # GATHER ---------------------------------------------------------------------------
    def left(self, key, seconds):
        t = self.api._store.state["timers"].get(key, 0) + seconds - time.time()
        return f"ready in {clock(t)}" if t > 0 else "ready"

    def mode_name(self, s):
        return D.PRESETS[s["mode"]]["name"] if s["mode"] in D.PRESETS else "AI Gather" if s["mode"] == "ai" else s["pattern"]

    def editor(self, b, base, slot):
        """Every choice for one field. base: where its settings live."""
        s = self.at(base)
        ways = [*((k, v["name"]) for k, v in D.PRESETS.items() if slot or v["field"] in (None, s["field"])), ("ai", "AI Gather"), *((k, k) for k in patterns.PATTERNS)]

        def how(v):
            own = D.PRESETS.get(v, {}).get("field")
            to = dict(self.at("gather.field_defaults")[own], minutes=s["minutes"], enabled=s["enabled"]) if own and own != s["field"] else dict(s)
            self.set(base, dict(to, mode="pattern", pattern=v) if v in patterns.PATTERNS else dict(to, mode=v))
        b.choose("how", "Pattern", ways, now=s["pattern"] if s["mode"] == "pattern" else s["mode"], put=how)
        b.number(f"{base}.minutes", "Minutes")
        b.choose(f"{base}.return_method", "Go home by", RETURNS[1:] if s["field"] == "Pine Tree" else RETURNS)
        b.number(f"{base}.backpack", "Leave when bag is", "%")
        if s["mode"] in D.PRESETS:
            return b.text(f"🔒 **{D.PRESETS[s['mode']]['name']}**\n{D.PRESETS[s['mode']]['about']}\n-# Place, camera and tokens are set for you.")

        def stand(v):
            self.set(f"{base}.location", v)
            if v != "Center" and self.at(f"{base}.distance") < 5:
                self.set(f"{base}.distance", 7)
        b.choose(f"{base}.location", "Stand", [(v, "Middle" if v == "Center" else v) for v in D.LOCATIONS], put=stand)
        yaw = 0 if s["camera_dir"] == "none" else (-s["camera_turns"] if s["camera_dir"] == "left" else s["camera_turns"]) % 8
        b.choose("yaw", "Camera looks", list(enumerate(FACES)), now=yaw, put=lambda v: self.set(base, dict(s, camera_dir="right" if v else "none", camera_turns=v or 1)))
        b.choose(f"{base}.camera_pitch", "Camera height", TILTS, now=max(-2, min(3, s["camera_pitch"])))
        if s["mode"] == "ai" and self.cfg["ai"]["idle_pattern"] == "Stationary":
            b.text("-# AI Gather goes back to the sprinkler when nothing is in sight, so there is no path to size.")
        else:
            deep, wide = (v * 8 for v in D.FIELDS[s["field"]]["half"])
            deep, wide = (wide, deep) if s["camera_dir"] != "none" and s["camera_turns"] % 4 == 2 else (deep, wide)
            b.number(f"{base}.length", "Length", "studs", f"{s['field']} is {deep:.0f} studs long from here")
            b.number(f"{base}.width", "Width", "studs", f"{s['field']} is {wide:.0f} studs wide from here")
            b.number(f"{base}.reps", "Amount", "", "How many times the pattern is packed into that size")
        b.toggle(f"{base}.drift", "Stay lined up", "Walks back to where you started every few loops")
        if s["drift"]:
            b.choose(f"{base}.drift_method", "Line up using", [("sprinkler", "Supreme Saturator"), ("corner", "Field corner")])
            b.number(f"{base}.drift_every", "Line up every", "loops")
        b.number(f"{base}.zoom", "Camera zoom")
        if s["mode"] != "ai":
            b.toggle(f"{base}.shift_lock", "Shift lock", "Your character faces the way the camera does")

    def _gather_fields(self, b):
        slots = self.cfg["gather"]["slots"]
        put = lambda l: self.set("gather.slots", l)
        if not self.cfg["gather"]["enabled"]:
            b.text("⚠️ Gathering is off. Turn it on in the Settings tab.")
        b.text("\n".join(f"{'🟢' if s['enabled'] else '⚫'} {i}. **{s['field']}**: {self.mode_name(s)}, {s['minutes']:g} min" for i, s in enumerate(slots, 1)) or "No fields yet.")
        if len(slots) < 10:
            def add(f):
                b.loc.sub, b.loc.n = str(len(self.then("slot_add", f)) - 1), 0
            b.menu("add", "+ Add a field", [(f, f, False, v["nectar"]) for f, v in D.FIELDS.items()], add)
        if not slots:
            return
        i = int(b.loc.sub) if b.loc.sub.isdigit() and int(b.loc.sub) < len(slots) else 0
        s, base = slots[i], f"gather.slots.{i}"
        if len(slots) > 1:
            b.sub("Field to change", [(j, f"{j + 1}. {x['field']}", "") for j, x in enumerate(slots)], i)
        b.toggle(f"{base}.enabled", f"{i + 1}. {s['field']}", "Gather here")

        def field(v):
            own = D.PRESETS.get(s["mode"], {}).get("field")
            self.set(base, dict(self.at("gather.field_defaults")[v], mode="ai" if own else s["mode"], minutes=s["minutes"], enabled=s["enabled"]))
        b.choose("field", "Field", [(f, f) for f in D.FIELDS], now=s["field"], put=field)
        self.editor(b, base, True)
        b.do("try", "Try it", lambda: self.test("field", s["field"]), f"Try {s['field']}", "Walks there and stops")
        b.do("reset", "Reset", lambda: self.then("slot_reset", i) and None, "Back to defaults")
        b.do("default", "Save", lambda: self.then("slot_save_default", i) and None, "Save as default", f"{s['field']} always starts like this")
        if len(slots) > 1:
            def move(v):
                to = max(1, min(len(slots), self.whole(v["v"]))) - 1
                l = [x for j, x in enumerate(self.at("gather.slots")) if j != i]
                l.insert(to, s)
                put(l)
                b.loc.sub = str(to)

            def drop():
                put([x for j, x in enumerate(slots) if j != i])
                b.loc.sub, b.loc.n = "", 0
            b.ask("move", "Place in the list", "Gathers from top to bottom", i + 1, "Place in the list", [("v", f"New place, 1 to {len(slots)}", i + 1)], move)
            b.do("drop", "Remove", drop, f"Remove {s['field']}", style=RED)

    def _gather_boosts(self, b):
        B = self.cfg["boost"]["slots"]
        i = int(b.loc.sub) if b.loc.sub.isdigit() and int(b.loc.sub) < len(B) else 0
        s, base = B[i], f"boost.slots.{i}"
        b.sub("Slot", [(j, f"Slot {j + 1}: {x['item'] if x['enabled'] else 'empty'}", "") for j, x in enumerate(B)], i)
        b.toggle(f"{base}.enabled", f"Slot {i + 1}", "Match this to your hotbar in the game")
        if not s["enabled"]:
            return
        b.choose(f"{base}.item", "What is in it", [(k, k) for k in D.public()["hotbar"]])
        if s["item"] == "Sprinkler":
            return b.text("-# Placed in every field you gather in.")
        b.choose(f"{base}.trigger", "Use it", TRIGGERS)
        if s["trigger"] == "gather_minute":
            b.number(f"{base}.minute", "Minute", "", f"Up to {max([1] + [x['minutes'] for x in self.cfg['gather']['slots'] if x['enabled']]):g}")
        elif s["trigger"] == "backpack":
            b.number(f"{base}.backpack", "Bag above", "%")
        if s["trigger"] not in ("gather_start", "gather_minute"):
            b.number(f"{base}.every", "Wait between uses", "sec")
        b.choose(f"{base}.field", "Only in", [("Any", "Any field"), *((f, f) for f in D.FIELDS)])

    def _gather_settings(self, b):
        g = self.cfg["gather"]
        b.toggle("gather.enabled", "Gathering")
        b.toggle("gather.use_dipper", "Use dipper", "Keeps clicking to use your tool")
        b.choose("gather.sprinkler", "Sprinkler", [(k, k) for k in D.SPRINKLERS])
        if g["sprinkler"] in ("Silver Soakers", "Golden Gushers", "Diamond Drenchers"):
            b.number("gather.sprinkler_spacing", "Sprinkler spacing", "tiles")
        b.number("gather.full_bag_timeout", "Stay after bag is full", "sec")
        b.number("gather.inactive_honey_timeout", "Leave if no pollen for", "sec")
        b.head("Converting")
        b.toggle("gather.balloon", "Convert balloon")
        if g["balloon"]:
            b.choose("gather.balloon_mode", "When", [("smart", "Smart"), ("after_gather", "After each field"), ("always", "Every time")])
            b.number("gather.balloon_min_minutes", "At least every", "min")
            b.number("gather.balloon_max_minutes", "At most every", "min")
            b.number("gather.balloon_wait", "Wait after the balloon is gone", "sec")
            if g["balloon_mode"] == "smart":
                b.number("gather.balloon_min_backpack", "Bag above", "%")
                b.number("gather.balloon_max_backpack", "Bag below", "%")

    def _gather_defaults(self, b):
        f = b.loc.pick(list(D.FIELDS))
        b.sub("Field", [(i, k, "") for i, k in enumerate(D.FIELDS)], list(D.FIELDS).index(f))
        b.text(f"**{f}**\n-# Used when you add this field")
        self.editor(b, f"gather.field_defaults.{f}", False)
        b.do("reset", "Reset", lambda: self.then("field_default_reset", f) and None, "Back to original")

    def _gather_ai(self, b):
        a, slots = self.cfg["ai"], self.cfg["gather"]["slots"]
        b.toggle("everywhere", "AI Gather", "In every field. Sees tokens and walks to them", get=lambda: bool(slots) and all(s["mode"] != "pattern" for s in slots),
                 put=lambda on: self.set("gather.slots", [dict(s, mode="pattern" if not on else "ai" if s["mode"] == "pattern" else s["mode"]) for s in slots]))
        self.hive(b)
        b.choose("ai.mode", "Go for", [("honey", "Honey"), ("loot", "Loot")], "Ability tokens, duped tokens and blooms" if a["mode"] == "honey" else "Only the tokens you pick, no boosts")
        if a["mode"] == "loot":
            self.ranked(b, "ai.loot", "Tokens to go for", {k: D.public()["tokens"][k]["name"] for k in D.public()["loot_tokens"]})
        b.toggle("ai.dupes", "Duped tokens")
        b.toggle("ai.scan", "Camera sweep", "One quick look all the way round")
        b.choose("ai.idle_pattern", "With nothing in sight", [("Stationary", "Go back to the sprinkler"), *((k, f"Walk {k}") for k in patterns.PATTERNS if k != "Stationary")])
        b.toggle("ai.overlay", "Show what it sees", "Boxes drawn over the game")
        b.number("capture.fps", "Checks a second", "", "How often it looks at the screen")

    def hive(self, b):
        b.choose("ai.hive", "My hive is", [(k, v["name"]) for k, v in D.HIVES.items()], "Only decides which tokens go first")

    def ranked(self, b, path, name, names):
        """Picked ones in an order, such as the tokens of loot mode."""
        on = self.at(path)
        b.chips(path + "+", name, [(k, names[k], k in on) for k in names], lambda k, v: self.set(path, [*self.at(path), k] if v else [x for x in self.at(path) if x != k]))
        if len(on) > 1:
            b.order(path, "Change the order", {k: names[k] for k in on}, lambda l: self.set(path, l))

    # COLLECT --------------------------------------------------------------------------
    def things(self, b, keys):
        """Switches for things to collect, and what you can do with each."""
        on = self.cfg["collect"]["items"]
        for k in keys:
            v = D.COLLECT[k]
            b.toggle(f"collect.items.{k}.enabled", v["name"], f"{v['gives']}. Every {clock(v['cooldown'])}, {self.left(k, v['cooldown'])}. Needs {v['need']}")
            if v.get("tokens") and on[k]["enabled"]:
                b.toggle(f"collect.items.{k}.gather_tokens", "Gather the tokens", v["name"])
        names = [(k, D.COLLECT[k]["name"], False, "") for k in keys]
        b.menu("try", "Try one now", names, lambda k: self.test("collect", k))
        b.menu("used", "I just used one", names, lambda k: self.ask("timer", k, False))

    def group(self, name):
        return [k for k, v in D.COLLECT.items() if v["group"] == name]

    def _collect_dispensers(self, b):
        self.things(b, ["blueberry", "strawberry", "coconut", "ant_pass", "robo_pass", "glue", "wealth_clock"])

    def _collect_misc(self, b):
        self.things(b, ["honeystorm"])

    def _collect_beesmas(self, b):
        b.text("-# These machines are only in the game during Beesmas.")
        g = self.cfg["general"]
        no = [] if g["glider"] and g["red_cannon"] else [v["name"] for k, v in D.COLLECT.items() if v.get("cannon_only") and self.cfg["collect"]["items"][k]["enabled"]]
        if no:
            b.text(f"⚠️ {' and '.join(no)} can only be reached by gliding, so {'they are' if len(no) > 1 else 'it is'} skipped.")
        self.things(b, self.group("beesmas"))

    def _collect_boosts(self, b):
        self.things(b, self.group("booster"))
        b.toggle("collect.gather_boosted", "Gather in the boosted field", "Goes to the field a booster picked")
        if self.cfg["collect"]["gather_boosted"]:
            on = self.cfg["collect"]["boosted_fields"]
            b.chips("collect.boosted_fields", "Fields to gather in when boosted", [(f, f, on[f]) for f, v in D.FIELDS.items() if v["booster"]], lambda f, v: self.set(f"collect.boosted_fields.{f}", v))
        b.number("collect.booster_gap", "Wait between boosters", "min", "A field boost lasts 15 minutes")

    def _collect_bugs(self, b):
        B, names = self.cfg["bugs"], list(D.MOBS)
        now = b.loc.sub if b.loc.sub.isdigit() and int(b.loc.sub) < len(names) else ""
        on = lambda n: sum(B["mobs"][n]["fields"].values())
        b.sub("Bug", [("all", "Settings", ""), *((i, n, f"{on(n)} of {len(B['mobs'][n]['fields'])} fields on") for i, n in enumerate(names))], now or "all")
        if now:
            n = names[int(now)]
            m, base = D.MOBS[n], f"bugs.mobs.{n}"
            F, back = self.at(base)["fields"], m["respawn"] * (1 - self.cfg["general"]["monster_respawn"] / 100)
            for f in F:
                b.toggle(f"{base}.fields.{f}", f"{n} in {f}", self.left(f"mob:{n}:{f}", max(self.at(base)["minutes"] * 60, back)))
            if len(F) > 1:
                full = all(F.values())
                b.do("every", "Turn all off" if full else "Kill all", lambda: self.set(f"{base}.fields", {f: not full for f in F}) and None, "All fields")
            b.toggle(f"{base}.loot", "Pick up loot")
            return b.number(f"{base}.minutes", "Time between kills", "min", f"Level {m['level']}, back after {clock(back)}")
        b.toggle("bugs.gather_interrupt", "Gather interrupt", "Leaves the field as soon as a bug is back")
        b.number("general.monster_respawn", "Monster respawn", "%", "How much faster monsters come back for you")
        b.number("general.bee_wait", "Wait for bees after a reset", "sec")
        b.toggle("bugs.ai_loot", "AI loot collection", "Walks to what the bug dropped. Off sweeps the whole field")
        if B["ai_loot"]:
            T = D.public()["tokens"]
            b.chips("bugs.loot", "Loot to look for", [(k, T[k]["name"], v) for k, v in B["loot"].items()], lambda k, v: self.set(f"bugs.loot.{k}", v))

    def _collect_bosses(self, b):
        P, names = D.public(), list(D.BOSSES)
        n = b.loc.pick(names)
        b.sub("Boss", [(i, k, "On" if self.cfg["bosses"][k]["enabled"] else "Off") for i, k in enumerate(names)], names.index(n))
        x, a, base = P["bosses"][n], self.cfg["bosses"][n], f"bosses.{n}"
        real = 3600 if x["hourly"] else x["respawn"] * (1 - self.cfg["general"]["monster_respawn"] / 100)
        b.toggle(f"{base}.enabled", n, f"{x['place']}, level {x['level']}. " + ("Comes at every full hour" if x["hourly"] else f"Back after {clock(real)}, {self.left(f'boss:{n}', real)}"))
        b.do("kill", "Kill now", lambda: self.test("boss", n), "Kill it now", "Tries up to 5 times and stops when it is down", RED)
        if a["enabled"]:
            if x["fight"] == "line":
                self.ranked(b, f"{base}.tokens", "Tokens during the fight", {k: P["ranks"][k]["name"] for k in P["boss_tokens"]})
            if x["drops"] is not False:
                b.toggle(f"{base}.loot", "Pick up loot")
                if a["loot"]:
                    b.number(f"{base}.loot_seconds", "Collect loot for", "sec")
            if n in P["amulets"]:
                b.choose(f"{base}.amulet", "If it leaves an amulet", [("keep", "Keep mine"), ("take", "Take the new one"), ("wait", "Wait for me")])
                if a["amulet"] == "wait":
                    b.number(f"{base}.amulet_minutes", "Wait up to", "min", "Then it keeps yours")
            b.number(f"{base}.minutes", "Fight for up to", "min")

    def _collect_memory(self, b):
        games, L = self.group("memory"), self.cfg["collect"]["memory"]["loot"]
        now = b.loc.sub if b.loc.sub.isdigit() and int(b.loc.sub) < len(games) else ""
        b.sub("Game", [("all", "Settings", ""), *((i, D.COLLECT[k]["name"], "On" if self.cfg["collect"]["items"][k]["enabled"] else "Off") for i, k in enumerate(games))], now or "all")
        if not now:
            b.text("-# For every Memory Match.")
            for to, name, hint in (("first", "Priority loot", "Matched first"), ("off", "Disabled loot", "Left alone, unless nothing else is left")):
                b.chips("loot" + to, name, [(i, i, L[i] == to) for i in D.MEMORY_ITEMS], lambda i, v, to=to: self.set(f"collect.memory.loot.{i}", to if v else "normal"), hint)
            return
        k = games[int(now)]
        self.things(b, [k])
        b.chips("game", "Loot", [(i, i + (" (off in Settings)" if L[i] == "off" else ""), self.cfg["collect"]["memory"]["games"][k][i]) for i in D.MEMORY[k]], lambda i, v: self.set(f"collect.memory.games.{k}.{i}", v))

    def _collect_machines(self, b):
        M = self.cfg["machines"]
        b.toggle("machines.printer.enabled", "Sticker Printer", "One sticker for an egg, every hour. Needs 25 bees")
        if M["printer"]["enabled"]:
            b.choose("machines.printer.egg", "Egg to spend", [(k, k) for k in D.public()["eggs"]])
            b.number("machines.printer.left", "Eggs it may spend", "", "Counts down, and stops at 0")
        b.toggle("machines.stack.enabled", "Sticker Stack", "Boosts your stack with 25 tickets")
        if M["stack"]["enabled"]:
            b.number("machines.stack.tickets", "Tickets it may spend", "", "Counts down by 25, and stops at 0")
            b.number("machines.stack.every", "Time between boosts", "min")
        b.toggle("machines.condenser.enabled", "Nectar Condenser", "Turns 12 hours of a nectar into a vial of 4 hours. Needs 35 bees")
        if M["condenser"]["enabled"]:
            b.chips("nectars", "Nectars", [(n, n, v) for n, v in M["condenser"]["nectars"].items()], lambda n, v: self.set(f"machines.condenser.nectars.{n}", v))
            b.number("machines.condenser.keep", "Always keep", "hours", "Of each nectar, after making the vial")
        b.menu("try", "Try one now", [("printer", "Sticker Printer", False, ""), ("stack", "Sticker Stack", False, ""), ("condenser", "Nectar Condenser", False, "")], lambda k: self.test("machine", k))

    # PLANTERS -------------------------------------------------------------------------
    def pots(self, b):
        P = self.cfg["planters"]
        b.chips("planters.owned", "Planters I have", [(k, pot(k), v) for k, v in P["owned"].items()], lambda k, v: self.set(f"planters.owned.{k}", v))
        for k, path in STOCKS.items():
            if P["owned"][k]:
                b.number(f"planters.{path}", f"{pot(k)} planters left")

    def nectars(self, b):
        b.head("How much nectar I want")
        for n in D.NECTARS:
            b.toggle(f"planters.nectars.{n}.enabled", n)
            if self.at(f"planters.nectars.{n}.enabled"):
                b.number(f"planters.nectars.{n}.target", f"{n} target", "%")

    def leave(self, b):
        b.chips("planters.protected", "Fields to leave alone", [(f, f, v) for f, v in self.cfg["planters"]["protected"].items()], lambda f, v: self.set(f"planters.protected.{f}", v), "Mirror never picks up or plants there")

    def planter_mode(self, b):
        b.choose("planters.auto", "Who picks what to plant", [(True, "Automatic: Mirror picks"), (False, "Manual: you pick")])

    def planter_setup(self, b):
        """Until the first setup is done. Returns whether that is so."""
        P = self.cfg["planters"]
        if P["setup_done"]:
            return False
        b.text("**Set up your planters first**")
        self.planter_mode(b)
        if P["auto"]:
            self.pots(b)
            self.nectars(b)
        self.leave(b)

        def finish():
            self.set("planters.enabled", True)
            self.set("planters.setup_done", True)
            b.loc.n = 0
        b.do("finish", "Finish", finish, "All set?", "Turns planters on", GREEN)
        return True

    def _planters_slots(self, b):
        if self.planter_setup(b):
            return
        P, st, now = self.cfg["planters"], self.api._store.state, time.time()
        b.toggle("planters.enabled", "Planters")
        self.planter_mode(b)
        t = self.ask("timeline")
        rows = [r for r in t["rows"] if "kept" not in r]
        say = lambda x: f"{pot(x['planter'])} in {x['field']}"
        when = lambda x: ("left for you" if x["held"] else f"done <t:{x['end']:.0f}:R>" if x["end"] > now else "ready") if x["kind"] == "growing" else f"<t:{x['start']:.0f}:t> to <t:{x['end']:.0f}:t>"
        b.text("### Schedule\n" + "\n".join(f"**Slot {i}**\n" + ("\n".join(f"{'🌱' if x['kind'] == 'growing' else '▫️'} {say(x)}, {when(x)}" for x in r["blocks"][:4]) + (f"\n-# and {len(r['blocks']) - 4} more" if len(r["blocks"]) > 4 else "") or "-# Nothing planned")
                                             + "".join(f"\n⚠️ {say(x)} is skipped. {x['why']}." for x in r["left"]) for i, r in enumerate(rows, 1)))
        grows = [(f"g{i}", say(p), "Growing") for i, p in enumerate(st["planters"])]
        mine = [] if P["auto"] else [(x["id"], say(x), f"Slot {i}") for i, l in enumerate(P["slots"], 1) for x in l]
        both = [*grows, *mine]
        if not P["auto"]:
            b.ask("plant", "Add a planter", "Each one is planted once", "Add", "Add a planter", [
                ("planter", "Planter", "", [(k, pot(k)) for k in D.PLANTERS]), ("field", "Field", "", [(f, f) for f in D.FIELDS if not P["protected"][f]]),
                ("slot", "Slot", 1, [(i, f"Slot {i}") for i in (1, 2, 3)]), ("hours", "Hours to grow, 0 is fully grown", "0")], self.plant, BLUE)
        if both:
            b.sub("Change a planter", both, b.loc.sub)
            self.one_planter(b, b.loc.sub)
        level = {n: self.level(n) for n in D.NECTARS}
        b.text("### Nectar right now\n" + "\n".join(f"{bar(v / 100)} {n} {v:.0f}%" + (f" of {P['nectars'][n]['target']:g}%" if P["auto"] and P["nectars"][n]["enabled"] else "") for n, v in level.items()))
        kept = [f for f, on in P["protected"].items() if on]
        if kept:
            b.text(f"-# Left alone: {', '.join(kept)}.")
        if not P["auto"]:
            b.ask("empty", "Clear the schedule", "What is growing now stays", "Clear", "Clear the schedule?", [("v", "Type yes to clear it", "")], lambda v: self.yes(v) and self.set("planters.slots", [[], [], []]) and None, RED)
        b.ask("forget", "Forget what is growing", "Nothing in the game is touched", "Start over", "Start over?", [("v", "Type yes to forget all planters", "")], lambda v: self.yes(v) and self.then("planters_clear"), RED)

    @staticmethod
    def yes(v):
        if v["v"].strip().lower() != "yes":
            raise ValueError("Nothing was changed.")
        return True

    def level(self, n):
        return planters.level(self.api._store.state, n, time.time())

    def plant(self, v):
        if not v.get("planter") or not v.get("field"):
            raise ValueError("Pick a planter and a field.")
        to = int(v.get("slot") or 1) - 1
        self.then("plan", "add", to, len(self.cfg["planters"]["slots"][to]), [dict(planter=v["planter"], field=v["field"], hours=self.value(v.get("hours") or "0"))])

    def one_planter(self, b, which):
        P, st = self.cfg["planters"], self.api._store.state["planters"]

        def done(*a):
            self.then(*a)
            b.loc.sub, b.loc.n = "", 0
        if which[:1] == "g" and which[1:].isdigit() and int(which[1:]) < len(st):
            i = int(which[1:])
            x = st[i]
            name = f"{pot(x['planter'])} in {x['field']}"
            b.do("now", "Harvest now", lambda: self.then("planter_due", i), name, "Next up", BLUE)
            if not P["auto"]:
                b.ask("grown", "How long it grows", name, f"{(x['due'] - x['planted']) / 3600:.3g} hours", "How long it grows", [("v", "Hours since it was planted", f"{(x['due'] - x['planted']) / 3600:.3g}")],
                      lambda v: self.then("planter_hours", i, self.value(v["v"])))
            return b.do("gone", "Forget", lambda: done("planter_clear", i), "Forget this planter", "When you picked it up yourself", RED)
        slot, x = next(((i, x) for i, l in enumerate(P["slots"]) for x in l if x["id"] == which), (0, None))
        if not x or P["auto"]:
            return
        name = f"{pot(x['planter'])} in {x['field']}"
        b.ask("hours", name, "How long it grows. 0 is fully grown", f"{x['hours']:g} hours" if x["hours"] else "Fully", "How long it grows", [("v", "Hours, 0 is fully grown", f"{x['hours']:g}")], lambda v: self.then("plan", "hours", which, self.value(v["v"])) and None)
        b.choose("slot", "Goes in", [(i, f"Slot {i + 1}") for i in range(3)], now=slot, put=lambda to: self.then("plan", "move", which, to, "") and None)
        if x["missing"]:
            b.do("again", "Try again", lambda: self.then("plan", "again", which) and None, "It was not in your inventory")
        b.do("remove", "Remove", lambda: done("plan", "remove", which), "Take it off the schedule", style=RED)

    def _planters_bonus(self, b):
        if self.planter_setup(b):
            return
        I, W, P, now = D.BONUS_ITEMS, D.BONUS_WAYS, self.cfg["planters"], time.time()
        keys, (at, _, way) = list(I), b.loc.sub.partition("-")
        on = lambda k: P["bonus"][k]["on"]
        item = keys[int(at)] if at.isdigit() and int(at) < len(keys) else next((i for i in keys if any(map(on, I[i]["ways"]))), "swirled_wax")
        ways = list(I[item]["ways"])
        b.toggle("planters.loot_schedule", "Grow bonus items", "Uses one of the three slots for what you tick below")
        b.sub("Bonus item", [(i, I[k]["name"], f"{sum(map(on, I[k]['ways']))} chosen" if any(map(on, I[k]["ways"])) else "") for i, k in enumerate(keys)], keys.index(item))
        st = self.api._store.state["bonus"]
        step = lambda w, i: GROUP[w["any"][i]] if w["any"][i] else " or ".join(w["steps"][i][:3]) + (f" and {len(w['steps'][i]) - 3} more" if len(w["steps"][i]) > 3 else "")
        name = lambda k: f"{pot(W[k]['planter'])}: {', then '.join(step(W[k], i) for i in range(len(W[k]['steps'])))}"

        def rest(k):
            r, d = st.get(k), P["bonus"][k]["days"]
            wait = (r["paid"] + d * 86400 - now) if r and r["paid"] else 0
            return "once" if d >= 3000 else f"ready in {clock(wait)}" if wait > 0 else f"{r['step']} of {len(W[k]['steps'])} done" if r and r["step"] else f"every {d:.3g} days" if d else "no wait"
        b.text(f"### {I[item]['name']}\n" + "\n".join(f"{'🟢' if on(k) else '⚫'} {name(k)}\n-# Gives {W[k]['gives']}, {rest(k)}" for k in ways))

        def flip(i, v):
            k = ways[i]
            if v and not P["owned"][W[k]["planter"]]:
                self.set(f"planters.owned.{W[k]['planter']}", True)
            self.set("planters.bonus", {**self.at("planters.bonus"), k: dict(self.at("planters.bonus")[k], on=v)})
            if v:
                self.set("planters.loot_schedule", True)
        b.chips("ways", "Grow these", [(i, name(k), on(k)) for i, k in enumerate(ways)], flip, "Certain to give it when fully grown")

        def go(v):
            b.loc.sub = f"{keys.index(item)}-{v}"
        b.menu("way", "Settings of one", [(i, name(k), str(i) == way, "") for i, k in enumerate(ways)], go)
        if way.isdigit() and int(way) < len(ways):
            k = ways[int(way)]
            put = lambda **v: self.set("planters.bonus", {**self.at("planters.bonus"), k: dict(self.at("planters.bonus")[k], **v)}) and None
            b.text(f"**{cut(name(k), 300)}**")
            if W[k]["days"] < 3000:
                b.ask("days", "Wait before growing it again", "0 grows it again and again", f"{P['bonus'][k]['days']:g} days", "Wait before growing it again", [("v", "Days", f"{P['bonus'][k]['days']:g}")], lambda v: put(days=self.value(v["v"])))
            b.toggle("first", "Grow this one first", get=lambda: P["bonus"][k]["first"], put=lambda v: put(first=v))
            b.do("got", "I just got it", lambda: self.then("bonus_mark", k, True), "The cooldown starts now")
            b.do("free", "It can pay again", lambda: self.then("bonus_mark", k, False), "Forget the cooldown")

    def _planters_settings(self, b):
        if self.planter_setup(b):
            return
        P = self.cfg["planters"]
        if P["auto"]:
            self.pots(b)
            self.nectars(b)
            b.chips("planters.fields", "Fields it may use", [(f, f, v) for f, v in P["fields"].items()], lambda f, v: self.set(f"planters.fields.{f}", v))
        b.head("Harvesting")
        b.choose("planters.harvest", "Harvest when", [("full", "Fully grown"), ("interval", "After a set time")])
        if P["harvest"] == "interval":
            b.number("planters.harvest_hours", "Harvest after", "hours")
        b.toggle("planters.loot", "Pick up what they drop")
        b.choose("planters.smoking", "If a planter smokes", [("harvest", "Harvest it"), ("hold", "Leave it for me"), ("stop", "Stop the macro")])
        if P["smoking"] != "harvest":
            b.chips("planters.smoking_planters", "Only for these", [(k, pot(k), v) for k, v in P["smoking_planters"].items()], lambda k, v: self.set(f"planters.smoking_planters.{k}", v))
        b.head("Growing")
        if P["auto"]:
            b.number("planters.max_planters", "Planters at once")
        b.toggle("planters.gather_in_field", "Gather next to my planters", "Makes them grow faster and gives more nectar")
        b.choose("planters.glitter_slot", "Use glitter after planting", [(0, "No"), *((n, f"From hotbar slot {n}") for n in range(1, 8))])
        if P["auto"]:
            b.toggle("planters.avoid_degraded", "Let used fields rest", "Prefers fields that have rested")
        self.leave(b)

    # QUESTS ---------------------------------------------------------------------------
    def priority(self, b, key):
        l = self.cfg["priorities"]

        def put(n):
            rest = [k for k in l if k != key]
            rest.insert(n, key)
            self.set("priorities", rest)
        b.choose("priority", "Priority", [(n, f"{n + 1}" + (", first" if n == 0 else ", last" if n == len(l) - 1 else "")) for n in range(len(l))], "The lower number goes first when several jobs are ready", now=l.index(key), put=put)

    def quest(self, b, k):
        Q, base = D.public()["quests"][k], f"quests.{k}"
        b.toggle(f"{base}.enabled", f"{Q['name']} quests", Q["need"])
        now = self.engine.status()["quests"].get(k)
        done = self.engine.stats.public()["parts"].get("quests", {}).get(Q["name"], 0)
        goal = lambda a, x: f"any {x} field" if a == "goo" and x not in D.FIELDS else x
        b.text(f"**{now['name'] if now else 'Current quest'}**, {done} done\n" + ("\n".join(f"{'✅' if r[2] else '▫️'} {KINDS.get(r[0], '')} {goal(r[0], r[1])}" for r in now["rows"]) if now and now.get("rows") else "-# Read when the macro runs"))
        b.toggle(f"{base}.gather_interrupt", "Gather interrupt", "Leaves the field you are in for this quest")
        self.priority(b, k)
        if k != "polar":
            b.toggle(f"{base}.gumdrops", "Use gumdrops", "For goo quests, from your hotbar")
            b.toggle(f"{base}.buy_ant_pass", "Buy ant pass", "For 10 tickets, when you have none")
            if k == "riley":
                b.toggle(f"{base}.ant_challenge", "Ant Challenge for rage tokens")
            b.toggle(f"{base}.feed", f"Feed {'blueberries' if k == 'bucko' else 'strawberries'}", "Uses the ones in your inventory")
        b.chips(f"{base}.skip", "Skip these quests", [(q, q, v) for q, v in self.at(f"{base}.skip").items()], lambda q, v: self.set(f"{base}.skip", {**self.at(f"{base}.skip"), q: v}))

    def _quests_polar(self, b):
        self.quest(b, "polar")

    def _quests_bucko(self, b):
        self.quest(b, "bucko")

    def _quests_riley(self, b):
        self.quest(b, "riley")

    # TOOLS ----------------------------------------------------------------------------
    def _tools_blender(self, b):
        c, now = self.cfg["blender"], time.time()
        v = blender.view(self.api._store.state, c, now)
        q, edit = v["queue"], lambda *a: self.then("blend", *a) and None
        b.toggle("blender.enabled", "Blender queue", "Collects what is missing, crafts the parts first, and refills the blender")
        b.text("\n".join(f"{i}. **{x['name']}** {x['made']:,} of {x['amount']:,}, {x['batch']} at a time\n{bar(x['made'] / x['amount'])}" for i, x in enumerate(q[:12], 1)) + (f"\n-# and {len(q) - 12} more" if len(q) > 12 else "") if q else "-# Nothing queued yet.")
        if v["making"]:
            m = v["making"]
            b.text(f"**Blending {m['n']} {m['name']}**, " + (f"done <t:{m['until']:.0f}:R>" if m["until"] > now else "done. Picked up on the next visit"))
        for k in blender.RECIPES:
            b.on(f"make~{k}!", lambda x, k=k: edit("add", k, self.whole(x["amount"]), self.whole(x["batch"])))
        b.menu("make", "+ Add to the queue", [(k, blender.NAMES[k], False, "") for k in blender.RECIPES], lambda k: b.window(f"make~{k}", blender.NAMES[k], [("amount", "How many", 50), ("batch", "At a time", 5)]))
        if q:
            b.sub("Change one in the queue", [(i, f"{i + 1}. {x['name']}", f"{x['made']:,} of {x['amount']:,}") for i, x in enumerate(q)], b.loc.sub)
            if b.loc.sub.isdigit() and int(b.loc.sub) < len(q):
                i = int(b.loc.sub)
                x = q[i]
                b.count("amount", f"Amount of {x['name']}", "", x["amount"], lambda n: edit("change", i, "amount", n))
                b.count("batch", f"{x['name']} at a time", "", x["batch"], lambda n: edit("change", i, "batch", n))

                def move(n):
                    to = max(1, min(len(q), n)) - 1
                    edit("move", i, to)
                    b.loc.sub = str(to)

                def drop():
                    edit("remove", i)
                    b.loc.sub = ""
                b.count("place", "Place in the queue", "The top one goes first", i + 1, move)
                b.do("drop", "Remove", drop, f"Remove {x['name']}", style=RED)
        over, items = self.cfg["blender"]["override"], self.cfg["collect"]["items"]
        is_on = lambda k: any(any(m["fields"].values()) for m in self.cfg["bugs"]["mobs"].values()) if k == "bugs" else any(x["enabled"] for x in self.cfg["bosses"].values()) if k == "bosses" else items[k]["enabled"]

        def task(k, on):
            if on and not is_on(k):
                if k in ("bugs", "bosses"):
                    raise ValueError(f"Pick the {k} you want in Collect first.")
                self.set(f"collect.items.{k}.enabled", True)
            self.set("blender.override", [*self.at("blender.override"), k] if on else [x for x in self.at("blender.override") if x != k])
        b.chips("blender.override", "Override tasks", [(k, n, k in over and is_on(k)) for k, n in [*((k, x["name"]) for k, x in D.COLLECT.items()), ("bugs", "Bug runs"), ("bosses", "Bosses")]], task, "These may interrupt the queue when they are ready")
        if v["rows"]:
            b.text("### Supplies for the whole queue\n" + (f"⚠️ {v['note']}\n" if v["note"] else "") + "\n".join(f"{'🔴' if r['lack'] else '🟢'} **{r['name']}** needs {r['need']:,}, you have {r['have']:,}" + (f"\n-# {r['lack']:,} missing. {r['how']}" if r["lack"] else "") for r in v["rows"][:14])
                   + f"\n-# {v['crafts']:,} crafts: {clock(v['seconds'])} of blending")
            for r in v["rows"]:
                b.on(f"stock~{r['key']}!", lambda x, r=r: edit("stock", r["key"], self.whole(x["v"])))
            have = {r["key"]: r for r in v["rows"]}
            b.menu("stock", "Correct what you have", [(r["key"], r["name"], False, f"You have {r['have']:,}") for r in v["rows"]], lambda k: b.window(f"stock~{k}", have[k]["name"], [("v", "How many you have", have[k]["have"])]))
            b.do("recount", "Count again", lambda: edit("recount"), "Count my supplies", "On the next visit to the hive")
        b.head("Tickets")
        b.toggle("blender.tickets", "Speed up with tickets", "Finishes each craft at once")
        if c["tickets"]:
            b.choose("blender.ticket_for", "Use them on", [("all", "Everything"), ("ten", "Only Gumdrops and Moon Charms")])
            b.number("blender.ticket_max", "Spend at most", "tickets")
            b.do("tickets", "Start over", lambda: edit("tickets"), f"{v['tickets']:,} of {c['ticket_max']:,} spent", f"What is left costs about {v['ticket_cost']:,}" if v["ticket_cost"] else "Nothing left to speed up", off=not v["tickets"])
        b.head("Royal Jelly")
        b.toggle("blender.buy_jelly", "Buy Royal Jelly with honey", "Only what the next batch is missing")
        if c["buy_jelly"]:
            b.number("blender.jelly_honey", "Spend at most", "million honey")
            b.do("spent", "Start over", lambda: edit("spent"), f"{human(v['spent'])} of {human(c['jelly_honey'] * 1e6)} spent", f"What is missing costs up to {human(v['jelly_cost'])}" if v["jelly_cost"] else "None missing", off=not v["spent"])
            b.text("**The way to the shop**\n-# " + ("Mirror knows it." if v["way"] else "Show it once on the computer, or nothing is bought."))
        b.head("Collecting")
        b.toggle("blender.gather", "Collect missing supplies", "Dispensers, and AI Gather in the field that drops them")
        if c["gather"]:
            b.number("blender.minutes", "Minutes in a field", "min", "Then it counts again")
        b.do("try", "Try the route", lambda: self.test("blender"), "Go to the blender", "Opens it once. Nothing is put in or taken out")

    def _tools_dupes(self, b):
        c, n, now = self.cfg["corrupt"], self.api._store.state["dupes"], self.engine.status()["corrupt"]
        b.toggle("corrupt.enabled", "Duped ability tokens", "For the Glitched Drive quest. Reads the chat and goes there at once")
        b.text(f"**{n:,} of {c['goal']:,} tokens**\n{bar(n / c['goal'], 18)}" + (f"\n{now['field']} is corrupted" if now and now["until"] > time.time() else ""))
        b.count("dupes", "Correct the count", "Copy it from your quest log", n, lambda v: self.ask("dupes", v))
        if c["enabled"]:
            b.menu("there", "Missed the message? Go to a field", [(f, f, False, "") for f in D.FIELDS], lambda f: self.ask("corrupt_now", f) or Note(f"Going to {f}."))
        b.toggle("corrupt.interrupt", "Gather interrupt", "Goes before everything else" if c["interrupt"] else "Waits for its turn")
        if not c["interrupt"]:
            self.priority(b, "corrupt")
        b.number("corrupt.stay", "Stay in the field for", "min", "Counted from when it gets there")
        b.number("corrupt.goal", "Goal")
        b.toggle("corrupt.notify", "Tell me when it finds one")
        b.toggle("corrupt.open_chat", "Open the chat by itself", "Only clicks the chat button, never types")
        b.chips("corrupt.fields", "Go to these fields", [(f, f, v) for f, v in c["fields"].items()], lambda f, v: self.set(f"corrupt.fields.{f}", v))

    def _tools_tad(self, b):
        T, t = self.cfg["tad"], self.engine.tad.public()
        b.toggle("tad.enabled", "Tad sync", "Your alt gathers in the same field as your main, on another computer")
        if not T["enabled"]:
            return
        alt, o = T["role"] == "alt", t["other"]
        b.text("Not connected: this computer has no code yet." if not t["on"] else t["error"] if t["error"] else "⚠️ Both computers have the same role. Change one of them." if t["clash"]
               else f"Connected. The {o['role']} is {'not macroing' if o['state'] == 'off' else 'in ' + o['field'] if o['role'] == 'main' and o['field'] else 'macroing'}." if o else "Connected. Waiting for the other computer." if t["linked"] else "Connecting…")
        b.choose("tad.role", "This computer is", [("main", "The main"), ("alt", "The Tad alt")])
        b.secret("tad.code", "Code", "Both computers need the same one. It is never shown here")
        if not alt:
            b.do("code", "New code", lambda: Note(f"Type this on the other computer. Only you can see it here: **{self.then('tad_code')}**"), "Make a code", owner=True)
        else:
            b.choose("tad.alone", "While the main is away", [("own", "Gather in my own fields"), ("wait", "Wait at the hive")])
            b.toggle("tad.follow_start", "Start and stop with the main")

    # REPORTS --------------------------------------------------------------------------
    def _reports_overview(self, b):
        e = self.engine
        p = e.stats.public()
        n, run = p["count"], e.running
        b.text(f"**Honey made** {human(p['earned'])}  •  **Per second** {human(p['honey_s'])}  •  **Pollen per second** {human(p['pollen_s'])}\n"
               f"**Time** {clock(time.time() - p['started']) if run else '–'}  •  **Tokens** {n['tokens']:,}  •  **Bugs** {n['kills']:,}  •  **Quests** {n['quests']:,}  •  **Problems** {n['errors']:,}")
        b.do("report", "Show", lambda: File("report.png", report_image(e.stats, 0, "Report", e.blending.goals())), "Report with the honey graph", "A picture only you see", BLUE, slow=True)
        b.do("rejoin", "Rejoin", e.rejoin, "Rejoin Roblox", "Closes it, joins again and claims a hive", off=not run)
        b.toggle("status.items", "Track my items", "Looks in your inventory while your bees make honey, about every 20 minutes")
        q = blender.view(self.api._store.state, self.cfg["blender"], time.time())["queue"]
        if q:
            b.text("### Blender\n" + "\n".join(f"{bar(x['made'] / x['amount'])} {x['name']} {x['made']:,} of {x['amount']:,}" for x in q[:6]))
        b.text("### What happened\n" + ("\n".join(f"<t:{l['t']:.0f}:t> **{plain(cut(l['title'], 80))}**" + (f" {plain(cut(l['detail'], 90))}" if l["detail"] else "") for l in reversed(p["log"][-6:])) or "-# Nothing yet. Press Start."))

    def _reports_discord(self, b):
        w, bot = self.cfg["status"], self.api._bot
        b.secret("status.webhook", "Webhook link", "Channel settings, Integrations, Webhooks. It is never shown here")
        if w["webhook"]:
            b.toggle("status.live_feed", "Live feed", "Everything on your screen can be seen in that channel")
            b.do("test", "Send a test", lambda: self.ask("test_webhook") or Note("Sent. Look in the channel of your webhook."), "Check it works", "Sends an example report", slow=True)
        if self.engine.hook.error:
            b.text(f"⚠️ {self.engine.hook.error}")
        b.ask("status.bot_users", "Who else may use this bot", "Discord user IDs, with commas", "Change" if w["bot_users"] else "Nobody else", "Who else may use this bot", [("v", "Discord user IDs", w["bot_users"])], lambda v: self.set("status.bot_users", v["v"]) and None, owner=True)
        b.text(f"-# {plain(bot.name or 'This bot')} is online. Its token can only be changed on the computer.")

    def _reports_details(self, b):
        p = self.engine.stats.public()
        T, part = D.public()["tokens"], p["parts"]

        def block(title, rows, fmt=lambda v: f"{v:,}"):
            l = sorted(rows.items(), key=lambda kv: -kv[1])[:12]
            b.text(f"### {title}\n" + ("\n".join(f"{bar(v / (l[0][1] or 1), 8)} {k} {fmt(v)}" for k, v in l) or "-# Nothing yet"))
        b.text(f"### Honey\nMade this session **{human(p['earned'])}**\nPer hour **{human(p['per_hour'])}**\nPer second **{human(p['honey_s'])}**\nPollen per second **{human(p['pollen_s'])}**" + (f"\nHoney you have **{human(p['honey'])}**" if p["honey"] else ""))
        block("Activity", p["time"], clock)
        for title, k in (("Bug runs", "kills"), ("Bosses", "bosses"), ("Planters", "planters"), ("Quests", "quests"), ("Blended", "blended"), ("Collected", "collected")):
            block(title, part.get(k, {}))
        if part.get("nectar"):
            block("Nectar", part["nectar"], lambda v: f"{v:.0f}%")
        block("Tokens", {T.get(k, {}).get("name", k): v for k, v in p["names"].items()})

    # SETTINGS -------------------------------------------------------------------------
    def _settings_general(self, b):
        b.number("general.move_speed", "Movement speed", "", "In-game settings, no haste")
        b.number("general.hive_bees", "Bees in my hive")
        b.toggle("general.glider", "I have a glider")
        b.toggle("general.red_cannon", "I can use the red cannon")
        b.toggle("general.eco", "ECO mode", "For slow computers")
        b.number("general.reset_delay", "Wait between reset keys", "ms", "Raise it if resets fail")
        b.text(f"**My hive**: slot {self.cfg['general']['hive_slot']}\n-# Found, or claimed, by itself when you press Start")
        b.toggle("general.auto_update", "Update by itself", "Downloads new versions while Mirror is open")
        u = self.api._updates.public()
        if u["ready"]:
            b.do("restart", "Restart now", lambda: self.ask("update_now"), f"Version {u['version']}", f"{u['ready']} is ready", BLUE, self.engine.running, owner=True)
        else:
            def look():
                v = self.ask("update_check")
                return Note(f"{v} is ready." if v else "This is the newest version.")
            b.do("check", "Check now", look, f"Version {u['version']}", "" if u["can"] else "Only the installed Mirror updates itself", off=not u["can"], slow=True)

    def _settings_keys(self, b):
        names = dict(start="Start", pause="Pause and resume", stop="Stop", overlay="Show or hide overlay")
        known = {k.lower(): k for k in VK}
        for k, name in names.items():
            def put(v, k=k):
                key = known.get(v["v"].strip().lower())
                if not key:
                    raise ValueError("Type a key from F1 to F12, a letter, a number, or Insert, Delete, Home, End, PageUp, PageDown or Pause.")
                self.set(f"hotkeys.{k}", key)
            b.ask(f"hotkeys.{k}", name, "On the computer", self.at(f"hotkeys.{k}") or "None", name, [("v", "Key, such as F1", self.at(f"hotkeys.{k}"))], put)

    def _settings_reconnect(self, b):
        R = self.cfg["reconnect"]
        b.toggle("reconnect.enabled", "Rejoin if I disconnect")
        if not R["enabled"]:
            return
        b.secret("reconnect.private_server", "Private server link", ("There is one. It is never shown here" if R["private_server"] else "Empty joins a public server"))
        b.toggle("reconnect.public_fallback", "Try public after 5 fails")
        b.number("reconnect.max_attempts", "Wait 5 minutes after", "tries", "Then it tries again, until it is back")
        b.number("reconnect.hive_misses", "Rejoin when the hive is not found", "times", "In a row. Then it claims a free hive")
        b.toggle("reconnect.recover", "Recover by itself", "Goes on after errors, and rejoins when everything fails")
        if R["recover"]:
            b.number("reconnect.stall", "Rejoin after no honey for", "min", "0 turns it off")
        b.number("reconnect.delay", "Wait before joining", "sec")
        b.toggle("reconnect.daily", "Rejoin every day", "Clears up slow servers")
        if R["daily"]:
            def at(v):
                try:
                    self.set("reconnect.daily_time", time.strftime("%H:%M", time.strptime(v["v"].strip(), "%H:%M")))
                except ValueError:
                    raise ValueError("Type a time such as 04:00.") from None
            b.ask("daily", "Rejoin at", "", R["daily_time"], "Rejoin at", [("v", "Time, such as 04:00", R["daily_time"])], at)

    def _settings_look(self, b):
        b.text("-# How the window on your computer looks.")
        b.choose("appearance.theme", "Theme", [("dark", "Dark"), ("light", "Light"), ("system", "System")])
        b.choose("appearance.accent", "Colour", [("mint", "Mint"), ("gold", "Gold"), ("sky", "Sky"), ("rose", "Rose")])
        b.toggle("appearance.on_top", "Keep window on top")
        b.toggle("appearance.motion", "Animations")

    def _settings_profiles(self, b):
        names, now = self.api._store.profiles()[:50], self.api._store.profile
        b.text(f"**In use**: {plain(now)}\n-# A profile keeps everything: every field, AI, boosts, collecting, planters, quests and the rest.")
        others = [n for n in names if n != now]
        if others:
            b.menu("use", "Switch to", [(i, n, False, "") for i, n in enumerate(others)], lambda i: self.then("profile", "use", others[int(i)]) and None)
            for i, n in enumerate(others):
                b.on(f"delete~{i}!", lambda v, n=n: self.yes(v) and self.then("profile", "delete", n) and None, owner=True)
            b.menu("delete", "Delete", [(i, n, False, "") for i, n in enumerate(others)], lambda i: b.window(f"delete~{i}", f"Delete {others[int(i)]}?", [("v", "Type yes. This cannot be undone", "")]))
        b.ask("new", "New profile", "Starts as a copy of this one", "Create", "New profile", [("v", "Name", "My profile")], lambda v: self.then("profile", "create", v["v"]) and None, BLUE)
        b.do("copy", "Get the file", lambda: File("mirror-settings.json", self.ask("export").encode(), "Your settings, without your private links. Only you see this."), "Copy my settings", "Leaves out your private links")
        b.text("-# A file with settings can only be loaded on the computer.")

    def _settings_order(self, b):
        if self.cfg["blender"]["enabled"]:
            b.text("-# The blender queue is on, so it goes before everything in this list.")
        b.order("priorities", "Move a job", {k: JOBS[k] for k in self.cfg["priorities"]}, lambda l: self.set("priorities", l) and None)

    def _settings_advanced(self, b):
        g, C = self.cfg["general"], self.cfg["capture"]
        b.head("Travel")
        b.toggle("general.walls", "Notice walls on the way")
        b.choose("general.move_method", "Travel by", [("cannon", "Cannon"), ("walk", "Walking")], "" if g["red_cannon"] and g["glider"] else "Always walks without a cannon and glider")
        b.number("general.key_delay", "Extra key delay", "ms", "Raise it if camera turns get missed on a slow computer")
        b.do("reset", "Try it", lambda: self.test("reset"), "Reset check", "Resets and faces away from your hive")
        b.head("When something fails")
        b.number("general.max_task_retries", "Tries per job", "", "Then skipped for 10 minutes")
        b.number("general.pad_retries", "Retries when it misses a pad")
        b.toggle("capture.frame_check", "Notice a frozen game")
        if C["frame_check"]:
            b.number("capture.freeze_seconds", "Frozen after", "sec")
            b.toggle("capture.black_check", "Notice a black screen")
        b.toggle("capture.activate_window", "Bring Roblox to the front")

    # AI EDITOR ------------------------------------------------------------------------
    def _editor_tokens(self, b):
        self.hive(b)
        h, R = self.cfg["ai"]["hive"], D.public()["ranks"]
        path = f"ai.hives.{h}.tokens"
        T = self.at(path)
        rows = sorted(R, key=lambda k: -T[R[k]["tokens"][0]]["priority"])
        store = lambda l: self.set(path, {t: dict(enabled=T[t]["enabled"], priority=round(10 - 9.5 * i / (len(l) - 1), 2)) for i, k in enumerate(l) for t in R[k]["tokens"]}) and None
        on = lambda k: any(T[t]["enabled"] for t in R[k]["tokens"])
        b.text("-# The best one goes first, unless a lower one is much closer.")
        b.order("rank", "Move a token", {k: R[k]["name"] + ("" if on(k) else " (off)") for k in rows}, store)
        b.chips("tokens", "Tokens to collect", [(k, R[k]["name"], on(k)) for k in rows], lambda k, v: self.set(path, {**self.at(path), **{t: dict(self.at(path)[t], enabled=v) for t in R[k]["tokens"]}}))
        b.do("reset", "Reset", lambda: self.then("hive_reset", h, "tokens") and None, "Back to the best order", f"For a {D.HIVES[h]['name'].lower()} hive")

    def _editor_tuning(self, b):
        a = self.cfg["ai"]
        b.toggle("ai.scan", "Sweep the camera round", "About a second, all the way round")
        if a["scan"]:
            b.number("ai.scan_every", "Every", "sec")
            b.number("ai.scan_idle", "Or if nothing seen for", "sec")
            b.choose("ai.scan_return", "Afterwards", [(True, "Back to where it looked"), (False, "Look at the most tokens")])
        b.head("Moving")
        b.number("ai.distance_weight", "Near or valuable", "", "0 walks further for a better token, 100 takes what is close")
        b.number("ai.stay", "Stay near the sprinkler", "tiles", "20 is off. One tile is 4 studs")
        b.number("ai.leash", "Use of the field", "%")
        if a["dupes"]:
            b.number("ai.dupe_priority", "Duped tokens", "", "0 is last, 10 is first")
        if a["mode"] == "honey":
            b.choose("ai.bloom_colours", "Collect petals of", [("mine", "Blooms that help my hive"), ("all", "Every bloom")])
        b.head("Seeing")
        b.number("ai.confidence", "How sure it must be", "%", "Raise it if it walks to things that are not tokens")
        if a["dupes"]:
            b.number("ai.dupe_height", "Height of duped tokens", "tiles")
        b.number("capture.fps", "Checks a second")
        if a["overlay"]:
            b.toggle("ai.overlay_labels", "Overlay names")
            b.toggle("ai.overlay_path", "Overlay path")
        b.choose("ai.detector", "Model", [("builtin", "Mirror"), ("onnx", "Another file")])
        if a["detector"] == "onnx":
            b.text("-# The file itself is picked on the computer.")
            b.number("ai.onnx_size", "Input size", "px")
        b.do("reset", "Reset tuning", lambda: self.then("tuning_reset") and None, "Back to the tested settings")

    def _editor_simulator(self, b):
        """The game itself can only be watched on the computer, but how well it went fits here."""
        ways = [("ai", "AI Gather"), *((k, v["name"]) for k, v in D.PRESETS.items())]
        how, _, f = b.loc.sub.partition("-")
        how = how if how in dict(ways) else "ai"
        field = D.PRESETS[how]["field"] if how != "ai" and D.PRESETS[how]["field"] else list(D.FIELDS)[int(f)] if f.isdigit() and int(f) < len(D.FIELDS) else "Clover"

        def go(h, i):
            b.loc.sub = f"{h}-{i}"
        at = list(D.FIELDS).index(field)
        b.text("-# Plays a pretend field for a minute, 4 times, with the same brain as in the game. To watch it, open the AI Editor on the computer.")
        b.choose("how", "Play", ways, now=how, put=lambda h: go(h, at))
        if how == "ai" or not D.PRESETS[how]["field"]:
            b.choose("field", "Field", [(f, f) for f in D.FIELDS], now=field, put=lambda v: go(how, list(D.FIELDS).index(v)))

        def play():
            r = self.ask("simulate", field, int(time.time()) % 1000000, how)
            mine, tested = r["average"]["yours"], r["average"]["tested"]
            return Note(f"**{dict(ways)[how]} in {field}**, average of {r['games']} games of a minute\n" + "\n".join(f"{k.replace('_', ' ').capitalize()}: **{v:,.0f}**" + (f", Mirror's own settings {tested[k]:,.0f}" if how == "ai" else "") for k, v in mine.items() if isinstance(v, (int, float))))
        b.do("play", "Play", play, f"{dict(ways)[how]} in {field}", "Takes a few seconds", BLUE, slow=True)


def read_window(parts):
    """{key: what was filled in} of a window."""
    out = {}
    for p in parts:
        for c in [p["component"]] if "component" in p else p.get("components", []):
            out[c["custom_id"]] = c["value"] if "value" in c else (c.get("values") or [""])[0]
    return out
