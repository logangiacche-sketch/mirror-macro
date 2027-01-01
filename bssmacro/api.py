"""Everything the interface can ask for. One entry point: Api.call(name, args)."""
import base64
import copy
import json
import math
import re
import time
import webbrowser

import cv2
import numpy as np

from . import config
from . import data as D
from . import blender, patterns, planters, simulator, tad
from .bot import TOKEN, Bot
from .engine import Engine
from .overlay import Overlay
from .status import WEBHOOK, Stats, report_image
from .updater import Updater
from .win import VK, Hotkeys, NotReady, Roblox

SECRET = (("status", "webhook"), ("status", "bot_token"), ("status", "bot_users"), ("reconnect", "private_server"), ("tad", "code"))


class Calls:
    """Every do_ method can be asked for by its name."""

    def call(self, name, args=None):
        """Never raises: the interface gets {ok, value} or {ok, error}."""
        fn = getattr(self, "do_" + name, None) if isinstance(name, str) and re.fullmatch(r"[a-z_]+", name) else None
        if fn is None:
            return dict(ok=False, error="Unknown request.")
        try:
            return dict(ok=True, value=fn(*(args or [])))
        except (ValueError, NotReady, KeyError) as e:
            return dict(ok=False, error=str(e).strip("'\""))
        except Exception as e:
            return dict(ok=False, error=f"Something went wrong: {type(e).__name__}: {e}")


class Api(Calls):
    def __init__(self, store=None, game=None, desktop=True):
        self._store = store or config.Store()
        self._game = game or Roblox()
        self._engine = Engine(self._store, self._game)
        self._updates = Updater(self._store.home, lambda: self._store.data["general"]["auto_update"])
        self._frame, self._window, self._hot_failed, self._keys = None, None, [], None
        self._overlay = Overlay(self._game, self._engine.live, self._engine.cfg, self._engine.status)
        self._bot, self._rev = Bot(self), 0  # _rev: goes up when something else than the window changes a setting
        if desktop:
            self._overlay.start()
            self._keys = Hotkeys(self._hotkey)
            self._keys.start()
            self._bind_keys()
            self._engine.tad.apply()
            self._bot.apply()

    # plumbing ----------------------------------------------------------
    def _bind_keys(self):
        if self._keys:
            self._hot_failed = self._keys.update(self._store.data["hotkeys"])

    def changed(self):
        """A setting was changed from Discord, so the window has to read them again."""
        self._rev += 1

    def _hotkey(self, name):
        try:
            if name == "start":
                self._engine.start()
            elif name == "pause":
                self._engine.pause()
            elif name == "stop":
                self._engine.stop(wait=False)
            elif name == "overlay":
                self._overlay.on = not self._overlay.on
        except Exception as e:
            self._engine.error = str(e)

    # reading ------------------------------------------------------------
    def do_boot(self):
        return dict(data=D.public(), config=self._store.get(), limits=config.LIMITS, keys=list(VK),
                    patterns={k: v[1] for k, v in patterns.PATTERNS.items()}, profile=self._store.profile,
                    profiles=self._store.profiles(), ocr=self._engine.ocr.error, hotkey_failed=self._hot_failed)

    def do_status(self):
        e = self._engine
        now = time.time()
        st = self._store.state
        try:
            r = self._game.rect()
        except Exception:
            r = None
        return dict(**e.status(), now=now, stats=e.stats.public(), roblox=bool(r), size=r[2:] if r else None,
                    timers=dict(st["timers"]), dupes=st["dupes"], webhook_error=e.hook.error, bot=self._bot.public(), rev=self._rev, model_error=e.det.error,
                    overlay=self._overlay.on, update=self._updates.public(), overlay_error=self._overlay.error, hotkey_failed=self._hot_failed,
                    tad=e.tad.public(), blend=blender.view(st, self._store.data["blender"], now), bonus=planters.bonus_status(self._store.data, st, now), nectar={k: planters.level(st, k, now) for k in D.NECTARS},
                    planters=[dict(p, name=D.PLANTERS[p["planter"]]["name"]) for p in st["planters"]])

    def do_pattern(self, slot):
        """The strokes in tiles plus how long one pass takes."""
        s = patterns.build(slot.get("pattern"), slot.get("length", 40), slot.get("width", 40), slot.get("reps", 1),
                           slot.get("invert_lr"), slot.get("invert_fb"))
        tiles = sum(t for t, _ in patterns.to_keys(s))
        return dict(strokes=s, tiles=tiles, seconds=tiles * 4 / self._store.data["general"]["move_speed"])

    def do_timeline(self):
        now = time.time()
        return dict(now=now, rows=planters.timeline(self._store.data, self._store.state, now), slots=self._store.data["planters"]["slots"])

    def do_plan(self, action, *args):
        """Change your own planter plan by one planter. The macro takes out what it plants, so the page never sends whole slots."""
        with self._store.lock:
            slots = self._store.get()["planters"]["slots"]
            if action == "add":  # slot, place, [{planter, field, hours}]
                to, at, new = args
                if len(slots[to]) + len(new) > 12:
                    raise ValueError("This slot is full.")
                slots[to][at:at] = [dict(b, id="") for b in new]
            else:
                b = next((b for s in slots for b in s if b["id"] == args[0]), None)
                if b is None:
                    raise ValueError("This one was just planted.")
                if action == "hours":
                    b["hours"] = args[1]
                elif action == "again":  # it was not in the inventory, and now it is
                    b["missing"] = False
                elif action == "remove":
                    slots = planters.without(slots, args[0])
                elif action == "move":  # to a slot, before the one with that id or at the end
                    slots = planters.without(slots, args[0])
                    to, before = slots[args[1]], args[2]
                    if len(to) >= 12:
                        raise ValueError("This slot is full.")
                    to.insert(next((i for i, x in enumerate(to) if x["id"] == before), len(to)), b)
                else:
                    raise ValueError("Unknown change.")
            return self._store.set("planters.slots", slots)

    # settings -------------------------------------------------------------
    def do_set(self, path, value):
        if path == "status.webhook" and value and not WEBHOOK.fullmatch(str(value).strip()):
            raise ValueError("That is not a Discord webhook link. It should start with https://discord.com/api/webhooks/")
        if path == "status.bot_token" and value and not TOKEN.fullmatch(str(value).strip()):
            raise ValueError("That is not a bot token. It has three parts with dots between them. Copy it from the Bot page of your application.")
        if path.startswith("hotkeys."):
            if value and value not in VK:
                raise ValueError("Pick a key from F1 to F12, a letter, a number or a navigation key.")
            if value and value in [v for k, v in self._store.data["hotkeys"].items() if "hotkeys." + k != path]:
                raise ValueError(f"{value} is already used by another hotkey.")
        if path == "tad.code":
            if value and not tad.clean(value):
                raise ValueError("A code has 12 letters and numbers, such as ABCD-2345-WXYZ.")
            value = tad.clean(value)
        v = self._store.set(path, value.strip() if isinstance(value, str) else value)
        if path.startswith("tad."):
            self._engine.tad.apply()
        if path.startswith("status.bot"):
            self._bot.apply()
        if path.startswith("hotkeys."):
            self._bind_keys()
            if path.split(".")[1] in self._hot_failed:
                raise ValueError(f"Another program is already using {value}. Pick a different key.")
        if path == "appearance.on_top" and self._window:
            self._window.on_top = v
        return v

    def do_tad_code(self):
        """A new code for Tad sync, to type in on the other computer."""
        return self.do_set("tad.code", tad.new_code())

    def do_slot_add(self, field):
        if len(self._store.data["gather"]["slots"]) >= 10:
            raise ValueError("You can have up to 10 fields.")
        if field not in D.FIELDS:
            raise ValueError("Unknown field.")
        slots = self._store.get()["gather"]["slots"] + [copy.deepcopy(self._store.data["gather"]["field_defaults"][field])]
        return self._store.set("gather.slots", slots)

    def do_slot_reset(self, index):
        """Put a slot back to its field's defaults."""
        slots = self._store.get()["gather"]["slots"]
        keep = slots[index]
        slots[index] = dict(copy.deepcopy(self._store.data["gather"]["field_defaults"][keep["field"]]), enabled=keep["enabled"])
        return self._store.set("gather.slots", slots)

    def do_slot_save_default(self, index):
        s = self._store.get()["gather"]["slots"][index]
        self._store.set(f"gather.field_defaults.{s['field']}", dict(s, enabled=True))
        return self._store.get()["gather"]["field_defaults"]

    def do_field_default_reset(self, field):
        self._store.set(f"gather.field_defaults.{field}", config.field_defaults(field))
        return self._store.get()["gather"]["field_defaults"]

    def do_profile(self, action, name):
        if self._engine.running and action != "delete":
            raise ValueError("Stop the macro before switching profiles.")
        if action == "delete":
            self._store.delete_profile(name)
        else:
            old = self._store.get()["status"]
            self._store.use_profile(name, create=action == "create")
            if old["bot_token"] and not self._store.data["status"]["bot_token"]:  # the bot belongs to the computer: it must not go away by switching
                for k in ("bot_token", "bot_users", "bot"):
                    self._store.set(f"status.{k}", old[k])
            self._bind_keys()
            self._engine.tad.apply()
            self._bot.apply()
        return self.do_boot()

    def do_export(self):
        """Settings as text, without the webhook, the bot or private server link."""
        c = self._store.get()
        for a, b in SECRET:
            c[a][b] = ""
        return json.dumps(c, indent=2)

    def do_import(self, text):
        try:
            v = json.loads(text)
        except ValueError:
            raise ValueError("That file is not valid JSON.") from None
        for a, b in SECRET:  # keep your own private links
            if isinstance(v, dict) and isinstance(v.get(a), dict) and not v[a].get(b):
                v[a][b] = self._store.data[a][b]
        self._store.import_data(v)
        self._bind_keys()
        self._bot.apply()
        return self.do_boot()

    def do_timer(self, key, ready):
        """Mark a cooldown as ready now, or as just used."""
        keys = [key] if not key.endswith("*") else [k for k in list(self._store.state["timers"]) if k.startswith(key[:-1])]
        for k in keys:
            self._store.mark(k, 0 if ready else time.time())

    def do_dupes(self, n):
        self._store.state["dupes"] = max(0, min(100000, int(n)))
        self._store.save_state()

    def do_blend(self, action, *args):
        """Change the blender queue or what you have for it."""
        blender.edit(self._store.state, action, *args)
        self._store.save_state()
        return blender.view(self._store.state, self._store.data["blender"], time.time())

    def do_corrupt_now(self, field):
        if field and field not in D.FIELDS:
            raise ValueError("Unknown field.")
        mins = self._store.data["corrupt"]["minutes"]
        self._engine.corrupt = dict(field=field, at=time.time(), until=time.time() + mins * 60, asked=True) if field else None

    def do_planter_clear(self, index):
        self._store.state["planters"].pop(index)
        self._store.save_state()

    def do_planter_hours(self, index, hours):
        """Harvest a growing planter after this many hours, counted from when it was planted."""
        p = self._store.state["planters"][index]
        p.update(due=min(p["ready"], p["planted"] + max(0.25, float(hours)) * 3600), held=False)
        self._store.save_state()

    def do_bonus_mark(self, way, got):
        """You collected this bonus yourself just now, or it can pay again."""
        if way not in D.BONUS_WAYS:
            raise ValueError("That bonus is not known.")
        if got:
            self._store.state["bonus"][way] = dict(step=0, paid=time.time())
        else:
            self._store.state["bonus"].pop(way, None)
        self._store.save_state()

    def do_planters_clear(self):
        """Forget tracked planters and nectar estimates, so planning starts fresh."""
        self._store.state.update(planters=[], nectar={}, degrade={})
        self._store.save_state()

    def do_planter_due(self, index):
        self._store.state["planters"][index].update(due=time.time(), held=False)
        self._store.save_state()

    def do_update_check(self):
        """Look for a newer version now. Returns its number, or None."""
        if not self._updates.can():
            raise ValueError("Only the installed Mirror updates itself.")
        new = self._updates.check()
        if self._updates.error:
            raise ValueError(f"Could not look for updates. {self._updates.error}")
        return new

    def do_update_now(self):
        """Close, and open again with the new version."""
        if self._engine.running:
            raise ValueError("Stop the macro first.")
        if self._updates.ready and self._window:
            self._updates.restart = True
            self._window.destroy()

    # running ----------------------------------------------------------------
    def do_start(self, join=False):
        self._engine.start(join=join is True)

    def do_pause(self):
        self._engine.pause()

    def do_stop(self):
        self._engine.stop(wait=False)

    def do_test(self, kind, name=""):
        if self._engine.running:
            raise ValueError("Stop the macro before running a test.")
        if kind not in ("field", "collect", "overlay", "reset", "jelly_way", "machine", "blender", "boss") or kind == "machine" and name not in ("printer", "stack", "condenser") or kind == "boss" and name not in D.BOSSES:
            raise ValueError("Unknown test.")
        self._engine.start(only=self._engine.test(kind, name))

    def do_test_webhook(self):
        s = self._store.data["status"]
        if not s["webhook"]:
            raise ValueError("Paste your webhook link first.")
        self._engine.hook.deliver(s["webhook"], "Webhook connected", "Updates from your macro will appear here.", "good", self.sample_report(),
                                  [("Honey per second", "159.86K"), ("Pollen per second", "93.00K"), ("These numbers", "Are only an example")], "logo", "Mirror Macro")

    def do_bot_page(self, which):
        """Open the page of Discord for making the bot, or for adding it to a server."""
        link = self._bot.invite() if which == "invite" else "https://discord.com/developers/applications"
        if not link:
            raise ValueError("The bot has to be online first.")
        webbrowser.open(link)

    @staticmethod
    def sample_report():
        """A report with made-up numbers, so the test message shows what one looks like."""
        st, now = Stats(), time.time()
        st.started = now - 7200
        for i in range(120):
            t = now - 7200 + i * 60
            st.honey.append((t, 7e11 + i * 9e6 + 2e6 * i * math.sin(i / 9) ** 2))
            st.rates.append((t, 150e3 + 60e3 * math.sin(i / 7), 95e3 + 40e3 * math.cos(i / 5)))
        for k, v in dict(token_link=41, honey=230, focus=66, haste=58, blue_boost=52, melody=37, treat=29, present=12, snowflake=9, ticket=6).items():
            st.add("tokens", v, k)
        st.count.update(dupes=18)
        for part, rows in dict(kills={"Ladybug": 6, "Rhino Beetle": 5, "Spider": 2, "Scorpion": 2}, bosses={"Tunnel Bear": 1}, quests={"Polar Bear": 2, "Riley Bee": 1},
                               planters={"Tacky in Sunflower": 1, "Petal in Dandelion": 1}, nectar={"Satisfying": 31, "Comforting": 24}, collected={"Blueberry Dispenser": 1, "Wealth Clock": 2}).items():
            for k, v in rows.items():
                st.add(part, v, k)
        st.time = {"Gathering Pine Tree": 4300, "Converting": 1400, "Bug runs": 700, "Collecting": 500, "Planters": 300}
        return report_image(st, 0, "Example report")

    def do_open_wiki(self, page):
        if not re.fullmatch(r"[\w' ().-]{1,60}", page):
            raise ValueError("Unknown page.")
        webbrowser.open("https://bee-swarm-simulator.fandom.com/wiki/" + page.replace(" ", "_"))

    # AI Editor ------------------------------------------------------------------
    def do_hive_reset(self, hive, part="tokens"):
        """Put the token order of a hive back to what it was. Returns that hive's settings."""
        if hive not in D.HIVES:
            raise ValueError("Unknown hive.")
        return self._store.set(f"ai.hives.{hive}", config.hive_defaults(hive))

    TUNING = [*config.MOVING, "scan", "scan_every", "scan_idle", "scan_return", "bloom_colours", "confidence", "dupe_height"]

    def do_tuning_reset(self):
        """Everything on the Tuning page back to the tested settings. Returns the AI settings."""
        plain = config.defaults()["ai"]
        return self._store.set("ai", {**self._store.get()["ai"], **{k: plain[k] for k in self.TUNING}})

    def do_simulate(self, field, seed, how="ai"):
        """A minute in the pretend field with your settings, and the average over some games next to Mirror's own settings.
        how: AI Gather, or one of the presets, which play the same for everybody."""
        preset = how if how in D.PRESETS else None
        if field not in D.FIELDS:
            raise ValueError("Unknown field.")
        mine, seed = self._store.get(), int(seed)
        tested, plain = copy.deepcopy(mine), config.defaults()["ai"]
        tested["ai"].update({k: plain[k] for k in ("hives", *self.TUNING)})
        games = [seed + i for i in range(4)]
        runs = {who: [simulator.run(lambda c=c: c, 60, field, s, preset) for s in games] for who, c in (("yours", mine), *([] if preset else [("tested", tested)]))}
        mean = lambda l: {k: sum(r["score"][k] for r in l) / len(l) for k in l[0]["score"]}
        average = {k: mean(v) for k, v in runs.items()}
        return dict(yours=runs["yours"][0], average={"tested": average["yours"], **average}, games=len(games))

    def close(self):
        """Let go of every key, and end the live feed."""
        self._engine.stop()
        self._engine.hook.end_feed()

    # AI Editor ----------------------------------------------------------------
    def _show(self, dets=True):
        f = self._frame
        out = []
        if dets:
            t0 = time.perf_counter()
            found = self._engine.det.detect(f)
            ms = (time.perf_counter() - t0) * 1000
            for i, d in enumerate(found, 1):
                d.id = i
            self._engine.ai.policy.rank(found, (f.shape[1], f.shape[0]))
            out = [d.public() for d in found]
        k = min(1, 1280 / f.shape[1])
        jpg = cv2.imencode(".jpg", cv2.resize(f, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 85])[1]
        return dict(image="data:image/jpeg;base64," + base64.b64encode(jpg).decode(), width=f.shape[1], height=f.shape[0],
                    dets=out, ms=round(ms) if dets else 0, error=self._engine.det.error)

    def do_studio_capture(self):
        self._frame = self._game.grab()
        return self._show()

    def do_studio_image(self, data_url):
        """Use a screenshot file instead of the live game."""
        try:
            raw = base64.b64decode(data_url.split(",", 1)[1])
            im = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        except Exception:
            im = None
        if im is None or im.shape[0] < 200 or im.shape[1] < 200:
            raise ValueError("That image could not be read. Use a PNG or JPG screenshot of the game.")
        self._frame = im
        return self._show()

    def do_studio_refresh(self):
        if self._frame is None:
            raise ValueError("Capture the game first.")
        return self._show()

    def do_studio_teach(self, label, box):
        if self._frame is None:
            raise ValueError("Capture the game first.")
        h, w = self._frame.shape[:2]
        x0, y0, x1, y1 = (int(round(v)) for v in box)
        x0, x1, y0, y1 = max(0, min(x0, x1)), min(w, max(x0, x1)), max(0, min(y0, y1)), min(h, max(y0, y1))
        self._engine.det.memory.add(label, self._frame[y0:y1, x0:x1])
        return dict(self._show(), samples=self.do_studio_samples())

    def do_studio_samples(self):
        return self._engine.det.memory.counts()

    def do_studio_forget(self, label):
        self._engine.det.memory.forget(label)
        return self.do_studio_samples()
