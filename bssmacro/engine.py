"""The macro itself: chooses the next job, does it, recovers when something goes wrong."""
import difflib
import io
import math
import os
import re
import threading
import time
import traceback
from collections import deque

import cv2
import numpy as np

from . import data as D
from . import patterns, planters
from .blender import Blending, named
from .items import Items
from .machines import PLACES, Machines
from .tad import Tad
from .config import field_defaults
from .ai import ASIDE, FOCAL, Detector, Foe, Gatherer, Tracker, line_box, pause, screen, stand, style
from .movement import Halt, Interrupted, Missed, Stopped, Walker, has_walk
from .overlay import Live
from .status import Stats, Webhook, blended, clock, human, rate_image, report_image, signed
from .gamelog import GameLog
from .vision import CARDS, HUD, Ocr, Screen, find, find_word, match, near, quest_cards, same_page
from .win import NotReady, keep_time

FIELD_WORDS = sorted(D.FIELDS, key=len, reverse=True)
# from the middle of the spawn area to each hive slot
SLOT_MOVES = {1: [(4, ["right"]), (20, ["right", "forward"])], 2: [(13, ["forward", "right"]), (6, ["forward"])],
              3: [(20, ["forward"]), (4, ["back"])], 4: [(13, ["left", "forward"]), (6, ["forward"])],
              5: [(4, ["left"]), (20, ["left", "forward"])],
              6: [(12, ["left", "forward"]), (13, ["left"]), (10, ["left", "forward"])]}


MOVED = "The game moved you to another server"  # still in the game: a hive can be claimed right there
NO_HIVE = "Your hive could not be found"  # too often in a row: only a fresh start of the game helps
LONG_JOBS = "gather", "corrupt", "blender", "boss", *D.QUESTS  # these may take as long as they need
JOB_LIMIT = 15 * 60  # seconds for any other job
HIVE_EDGE = 7.5  # tiles to add: half a prompt's reach, plus the gap between slot 1 and the cannon's platform


def field_in(text, allowed=FIELD_WORDS):
    """First field name mentioned in a line of game text, tolerating spacing slips."""
    t = re.sub(r"[^a-z]", "", text.lower())
    for f in sorted(allowed, key=len, reverse=True):
        if f.replace(" ", "").lower() in t:
            return f
    m = re.search(r"([a-z]{4,})field", t)  # "Strawberr Field Boost": one letter that was not read
    names = {f.replace(" ", "").lower(): f for f in allowed}
    for n in sorted(names, key=len, reverse=True) if m else ():
        if len(n) > 5 and any(difflib.SequenceMatcher(None, m[1][-k:], n).ratio() > 0.88 for k in (len(n) - 1, len(n), len(n) + 1)):
            return names[n]
    return None


def quest_named(text, giver="polar"):
    """Match an OCR line against the quests of one giver."""
    t = re.sub(r"(?i)^.*?(bear|bee)\s*[:;.\-]?\s*", "", text).strip().lower()
    names = {k.lower(): k for k in D.QUESTS[giver]["quests"]}
    hit = difflib.get_close_matches(t, names, 1, 0.7)
    return names[hit[0]] if hit else None


KILL_TRIES = 5  # how often Kill now goes to a boss
LONG_TRY = 900  # seconds after which a try at a boss that keeps its health is not counted: it got weaker
SAID = "said"  # what a single job returns when it has already told how it went
BOSSES = ("King Beetle", "Tunnel Bear", "Stump Snail", "Coconut Crab", "Mondo Chick", "Commando Chick", "Vicious Bee", "Windy Bee", "Stick Bug")
QUEST_MINUTES = 15  # one stay in a field for a quest. It leaves as soon as the quest log says the line is full
QUEST_LOOK = 60  # seconds between two looks at the quest log in the field, as long as it cannot tell how fast the line fills


CORRUPTED = re.compile(r"corru[pg]t|gl[il1]tch[il1]n")  # "I've managed to corrupt", "I was able to corrupt", "is glitching out"


def boss_in(text):
    """The boss a line of game text says was defeated."""
    t = re.sub(r"[^a-z]", "", text.lower())
    return next((b for b in BOSSES if "defeat" in t and b.replace(" ", "").lower() in t), None)


class ChatWatch:
    """Finds corruption announcements in chat lines and reports each of them once.

    The same line is read a little differently every time and stays on screen for minutes,
    so a field only counts as new when no line about it was showing for a while."""

    def __init__(self, gap=45):
        self.seen, self.gap = {}, gap

    def new(self, lines, now):
        """[(field, text)] for fields announced since the last look, oldest first."""
        out = []
        for i, line in enumerate(lines):
            if not CORRUPTED.search(line.lower()):
                continue
            f, after = field_in(line), lines[i + 1] if i + 1 < len(lines) else ""
            if not f and not re.search(r"\d|from|\+", after):  # a long message runs on to the next line
                f, line = field_in(after), f"{line} {after}"
            if f:
                if now - self.seen.get(f, -1e9) > self.gap:
                    out.append((f, line))
                self.seen[f] = now
        return out


class Engine:
    def __init__(self, store, game):
        self.store, self.g = store, game
        self.hive_ok = None  # whether our honeycomb can be recognised at all. None: not tried yet
        self.hive_seen = False  # whether the honeycomb was recognised after the last reset
        self.grounded = set()  # machines already warned about in this run: only a glider gets there
        self.cfg = lambda: store.data
        self.ocr = Ocr()
        self.s = Screen(game, self.ocr)
        self.w = Walker(game, self.s, self.cfg, self._check)
        self.w.use_tool = self.use_tool
        self.up_at = -1e9  # when the player last woke up at the hive
        self.deaths = 0  # in a row, in the field it is gathering in
        self.no_hive = 0  # how often in a row the hive was not found
        self.failed, self.oopses, self.fresh_at = 0, [], -1e9  # jobs in a row that failed; when something unexpected went wrong; the last fresh start because of that
        self.deadline = None  # when the current job has taken too long, in running time
        self.honey_was, self.honey_at = None, 0.0  # the honey as it was read last, and when it last changed
        self.lost_at = -1e9  # when the game was last behind another window
        self.missed = {}  # field: how often in a row its way home did not end at the hive
        self.live, self.stats, self.hook = Live(self.camera), Stats(), Webhook(self.cfg)
        self.det = Detector(self.cfg, store.home / "studio" / "samples", store.home / "model" / "token_detector.onnx")
        self.ai = Gatherer(game, self.w, self.det, self.cfg, self.live, self._token, self.ocr)
        self.now = time.time
        self.stop_flag, self.thread, self.watcher = threading.Event(), None, None
        self.task, self.detail, self.error, self.task_at = "", "", "", 0.0
        self.boost, self.corrupt, self.chat = None, None, ChatWatch()
        self.corrupt_next = None  # a field that got corrupted while it was still busy in another one
        self.on_foot = False  # whether the last trip to a pad was a walk instead of the cannon
        self.for_blender = False  # the current job is for the blender queue
        self.may_leave = False  # whether a corrupted field may break off the current job
        self.skip, self.quests = {}, {}  # giver -> {name, rows, at, fresh}
        self.at_hive, self.trouble, self.recovering, self.gave_up = False, "", False, False
        self.gather_index, self.slot_used = 0, {}
        self.on_land = None  # called right where a trip ends, instead of a moment of rest
        self.landed_by = ""  # the last trip to a field: its name and how
        self.slot_read = None  # the hive slot as it was measured last
        self.slow_slot = self.slot_new = False  # measure the hive slot the careful way; it was measured on this trip
        self.place, self.hive_known = None, None  # field we stand in; game window whose hive we checked
        self.log, self.joined, self.alone = GameLog().poll(), 0, False  # servers joined when the hive was last claimed; a single test is running
        self.balloon_at = store.last("balloon")
        self.field_at = 0.0  # when we came to this field
        self.bosses, self.gathering_for = {}, None
        self.gap = self.gap_at = self.backed = 0.0
        self.blending = Blending(self)
        self.quest_tries = {}  # how often it gathered for each line of a quest
        self.quest_read = False  # the job for a quest ended with a look in the log, so there is no need for another
        self.quest_part = {}  # how full each line of a quest was at the last look, 0 to 1
        self.bag_page = []  # the text on the page of the inventory where an item was found
        self.machines = Machines(self)
        self.items = Items(self)
        self.tad = Tad(store, on_start=self.start, on_stop=lambda: threading.Thread(target=self.stop, daemon=True).start())
        self.told_eco, self.sprinkled = False, []
        self.close = 0  # looks in a row at which a boss was about to hit
        self.slow = 1.0  # how much longer than usual this computer needs between the keys of a reset

    def camera(self):
        """What the overlay needs to keep its boxes on the ground while the player walks."""
        w = self.w
        return *w.peek(), w.tilt, w.far, ASIDE if w.locked else 0.0

    # life cycle ------------------------------------------------------------
    @property
    def running(self):
        return bool(self.thread and self.thread.is_alive())

    @property
    def paused(self):
        return self.w.pause.is_set()

    def start(self, only=None, join=False):
        """Start the macro, or a single job when only is a callable. join: open the game first when it is closed."""
        if self.running:
            if self.paused:
                self.pause()
            return
        self.stop_flag.clear()
        self.w.pause.clear()
        self.error, self.trouble, self.skip = "", "", {}
        self.recovering, self.gave_up, self.at_hive, self.quests, self.slow = False, False, False, {}, 1.0
        self.grounded, self.alone = set(), only is not None
        self.no_hive, self.failed, self.oopses, self.fresh_at, self.deadline = 0, 0, [], -1e9, None
        self.honey_was, self.honey_at, self.lost_at, self.missed = None, self.now(), -1e9, {}
        self.g.activate_ok = self.cfg()["capture"]["activate_window"]
        self.stats.reset()
        self.items.reset()
        self.hook.begin()
        self.thread = threading.Thread(target=self._run, args=(only, join), daemon=True, name="engine")
        self.thread.start()

    def pause(self):
        if self.running:
            (self.w.pause.clear if self.paused else self.w.pause.set)()
            self.say("info", "Paused" if self.paused else "Resumed", hook=True)

    def stop(self, wait=True):
        self.stop_flag.set()
        self.w.pause.clear()
        if wait and self.running and threading.current_thread() is not self.thread:
            self.thread.join(5)
        self.g.release_all()

    def status(self):
        return dict(running=self.running, paused=self.paused, task=self.task, detail=self.detail, error=self.error,
                    since=self.task_at, bag=self.s.last_bag, boost=self.boost, corrupt=self.corrupt,
                    quests={k: v for k, v in self.quests.items() if v.get("name")},
                    trouble=self.trouble)

    def tick(self):
        """Seconds of running time: stands still while paused."""
        return time.time() - self.w.paused_for

    def _check(self):
        if self.stop_flag.is_set():
            raise Stopped()
        if self.trouble and not self.recovering:
            raise NotReady(self.trouble)
        if self.deadline and self.tick() > self.deadline:
            self.deadline, self.at_hive = None, False
            raise Missed("It took far too long, so something must have gone wrong")
        if self.may_leave and self.hurry():
            self.may_leave = False
            raise Interrupted(f"{self.corrupt['field']} is corrupted")

    def _token(self, key, n, name):
        self.stats.add(key, n, name)
        if key == "dupes":
            self.store.state["dupes"] = self.store.state.get("dupes", 0) + n

    def footer(self):
        """The line under every Discord message."""
        h, p = self.stats.per_second(time.time() - 90)
        rate = f"Honey {human(h)}/s   Pollen {human(p)}/s   " if h or p else ""
        return rate + (f"Running for {clock(self.now() - self.stats.started)}" if self.running else "")

    def say(self, level, title, detail="", hook=None, shot=False, fields=(), pic=None):
        """Log an event. hook sends it to Discord too, shot adds a picture of the game, pic is the small one beside it."""
        self.stats.write(level, title, detail)
        if hook and self.cfg()["status"]["webhook"]:
            self.hook.send(title, detail, {"error": "bad", "warn": "warn", "good": "good"}.get(level, "info"),
                           self.snapshot() if shot else None, fields, thumb=pic, footer=self.footer())

    def opened(self):
        """Tell Discord that the app was opened."""
        self.hook.begin()
        c = self.cfg()
        on = [s["field"] for s in c["gather"]["slots"] if s["enabled"]] if c["gather"]["enabled"] else []
        self.say("info", "Mirror Macro is open", f"Press {c['hotkeys']['start']} to start." if c["hotkeys"]["start"] else "Ready to start.", hook=True, pic="logo", fields=[
            ("Profile", self.store.profile), ("Roblox", "Open" if self.g.hwnd() else "Closed"), ("Fields", ", ".join(on) or "None")])

    def numbers(self):
        """The live numbers used in Discord updates."""
        h, p = self.stats.per_second(time.time() - 90)
        return [("Honey per second", human(h)), ("Pollen per second", human(p)), ("Honey made", human(self.stats.earned())),
                ("Backpack", f"{self.s.last_bag:.0f}%"), ("Tokens", f"{self.stats.count['tokens']:,}"), ("Running for", clock(self.now() - self.stats.started))]

    def snapshot(self, width=1280):
        try:
            f = self.g.grab()
            k = min(1, width / f.shape[1])
            return cv2.imencode(".jpg", cv2.resize(f, None, fx=k, fy=k), [cv2.IMWRITE_JPEG_QUALITY, 78])[1].tobytes()
        except Exception:
            return None

    def whole_screen(self, width=1280):
        """JPEG of the monitor the game is on."""
        import mss
        x, y, w, h = self.g.rect() or (0, 0, 2, 2)
        with mss.mss() as m:
            on = lambda q: q["left"] <= x + w / 2 < q["left"] + q["width"] and q["top"] <= y + h / 2 < q["top"] + q["height"]
            q = m.grab(next((q for q in m.monitors[1:] if on(q)), m.monitors[1]))
        f = np.frombuffer(q.raw, np.uint8).reshape(q.height, q.width, 4)[:, :, :3]
        k = min(1, width / f.shape[1])
        return cv2.imencode(".jpg", cv2.resize(f, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 65])[1].tobytes()

    def _feed(self):
        """The live feed: one Discord message whose picture keeps changing while the macro runs."""
        try:
            while not self.stop_flag.is_set():
                st, t0 = self.cfg()["status"], time.time()
                if not (st["webhook"] and st["live_feed"]):
                    self.hook.end_feed()
                    self.stop_flag.wait(1)
                    continue
                try:
                    self.hook.frame(self.whole_screen(), "Paused" if self.paused else self.task or "Starting", self.detail, self.footer())
                    self.hook.error = ""
                except Exception as e:
                    self.hook.error = str(e).replace(st["webhook"], "the webhook")
                    self.stop_flag.wait(20)
                if self.hook.nudge.wait(max(0.05, self.hook.wait - (time.time() - t0))):
                    self.stop_flag.wait(0.25)  # something else was posted: move below it right away
        finally:
            self.hook.end_feed()

    def _run(self, only, join=False):
        keep_time(True)
        try:
            self.set_task("Starting", "Finding Roblox")
            join = join and not only and not self.g.hwnd() and self.cfg()["reconnect"]["enabled"]
            if not join:
                self.g.activate()
                self.w.rest(0.3)
            for _ in range(0 if join else 20):  # the label can be hidden for a moment by effects or a menu
                seen = self.s.calibrate()
                if seen:
                    break
                self.w.rest(0.15)
            if not join and not seen:
                self.say("warn", "Top bar not recognised", "Close any open menu and make sure you are inside Bee Swarm Simulator. Trying the usual position for now.")
            self.watcher = threading.Thread(target=self._watch, daemon=True, name="watcher")
            self.watcher.start()
            threading.Thread(target=self._feed, daemon=True, name="feed").start()
            try:
                if join:
                    raise NotReady("Roblox was closed")
                if only != self.preview:
                    self.ensure_hive()
                else:
                    self.joined = self.game()[1]
                self.ready_chat()
            except (NotReady, Halt) as e:
                if only or not self.cfg()["reconnect"]["enabled"]:
                    raise NotReady(str(e))
                self.trouble = self.trouble or str(e)  # the first round joins again
            if only:
                if only() != SAID:
                    self.say("good", "Test finished")
                return
            on = [x["field"] for x in self.cfg()["gather"]["slots"] if x["enabled"]] if self.cfg()["gather"]["enabled"] else []
            self.say("good", "Macro started", "Gathering in " + ", ".join(on) if on else "Not gathering, only collecting", hook=True, shot=True, pic=on and "field" + on[0])
            self.tad.tell("on")
            while True:
                try:
                    self._one()
                except NotReady:
                    if not self.trouble and not self.g.hwnd():
                        self.trouble = "Roblox closed"
                    if self.gave_up or not self.trouble:  # otherwise the next round reconnects
                        raise
                except Stopped:
                    raise
                except Exception as e:
                    self.oops("Choosing the next job", e)
        except Stopped:
            self.say("info", "Macro stopped", hook=True)
        except NotReady as e:
            self.error = str(e)
            self.say("error", "Stopped", self.error, hook=True)
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            traceback.print_exc()
            self.say("error", "The macro hit a problem and stopped", self.error, hook=True, shot=True)
        finally:
            keep_time(False)
            self.stop_flag.set()
            self.tad.tell("off")
            self.g.release_all()
            self.store.save_state()
            if not only and self.now() - self.stats.started > 60:
                self.report("session", "Session report")
            self.task, self.detail = "", ""

    def set_task(self, task, detail=""):
        t = self.now()
        if self.task and self.task_at:
            self.stats.spend(self.task, t - self.task_at)
        self.task, self.detail, self.task_at = task, detail, t

    def back_in_game(self):
        """Join again when the game is gone."""
        if self.trouble or not self.g.hwnd() or self.s.disconnected():
            self.recovering = True
            try:
                self.reconnect(self.trouble or ("Disconnected from the game" if self.g.hwnd() else "Roblox closed"))
            finally:
                self.recovering = False

    def can_recover(self):
        """Whether it may start the game again by itself when something keeps going wrong."""
        r = self.cfg()["reconnect"]
        return r["enabled"] and r["recover"] and not self.alone and not self.recovering

    def fresh_start(self, why):
        """Have the next round close Roblox, join again and claim a hive. Not more than twice an hour: then it is something a new start does not solve."""
        if self.can_recover() and not self.trouble and self.now() - self.fresh_at > 1800:
            self.fresh_at, self.failed = self.now(), 0
            self.trouble = why

    def rejoin(self):
        """You want a fresh start of the game."""
        if not self.running or self.alone:
            raise ValueError("The macro is not running.")
        if not self.cfg()["reconnect"]["enabled"]:
            raise ValueError("Rejoining is turned off in Settings, Reconnect.")
        if not self.recovering:
            self.trouble = "You asked for a fresh start"
            self.w.pause.clear()

    def hive_missed(self):
        """The hive was not found, once more. After a few times in a row the game is started again."""
        self.no_hive += 1
        r = self.cfg()["reconnect"]
        if self.no_hive >= r["hive_misses"] and r["enabled"] and not self.recovering and not self.alone:
            self.no_hive, self.trouble = 0, NO_HIVE  # no job can do anything without it
            raise NotReady(NO_HIVE)

    def oops(self, what, e):
        """Something nobody thought of went wrong in a job. That should not end a whole night: go on with the other jobs."""
        now = self.now()
        self.oopses = [t for t in self.oopses if now - t < 3600] + [now]
        if not self.cfg()["reconnect"]["recover"] or self.alone or len(self.oopses) > 12:
            raise e
        traceback.print_exc()
        self.g.release_all()
        self.stats.add("errors")
        self.at_hive = False
        self.say("error", f"{what} hit a problem", f"{type(e).__name__}: {e}. Carrying on with other jobs", hook=True, shot=True)
        if sum(now - t < 600 for t in self.oopses) >= 3:
            self.fresh_start("Problems kept coming back")
        self.w.rest(2)

    def lost_game(self, e):
        """The game window could not be used. When it is only behind another one, wait until you go on, or until nobody uses the
        computer. Otherwise the next round joins again."""
        self.g.release_all()
        self.at_hive = False
        if not self.trouble and self.g.hwnd():
            # the game is fine, we just lost focus: never restart it for that
            self.w.pause.set()
            alone = self.cfg()["reconnect"]["recover"] and self.g.activate_ok
            self.say("warn", "Paused", f"{e} Press the pause key to carry on." + (" It also goes on by itself when nobody uses the computer for 2 minutes." if alone else ""),
                     hook=self.now() - self.lost_at > 900)
            self.lost_at = self.now()
            while self.paused:
                self._check()
                time.sleep(0.1)
                if alone and self.now() - self.lost_at > 120 and self.g.idle() > 120:
                    self.w.pause.clear()
                    self.say("info", "Going on", "Nobody used the computer for 2 minutes")
            return
        self.trouble = self.trouble or str(e)

    def _one(self):
        """Pick the most important due job and run it, with retries."""
        self.back_in_game()
        job = self.next_job()
        if not job:
            self.set_task("Waiting", self.idle_reason())
            self.w.rest(2)
            return
        key, label, fn = job
        jobs_to_finish = ("planters", "corrupt", "ant_pass")  # things that would be lost or left half done
        tries = self.cfg()["general"]["max_task_retries"]
        for n in range(1, tries + 1):
            try:
                self.set_task(label, f"Attempt {n}" if n > 1 else "")
                self.may_leave = key not in jobs_to_finish and key not in D.QUESTS and key not in D.MEMORY and not self.for_blender
                self.deadline = None if key.split(":")[0] in LONG_JOBS or self.for_blender else self.tick() + JOB_LIMIT
                try:
                    fn()
                finally:
                    self.may_leave, self.deadline = False, None
                self.failed = 0
                return
            except Interrupted as e:
                self.say("info", f"{label} ended early", str(e))
                return
            except (Halt, KeyError) as e:
                self.g.release_all()
                self.stats.add("errors")
                last = n == tries or isinstance(e, Missed)  # that one has been tried often enough
                self.say("error" if last else "warn", f"{label} failed" if last else f"{label}: retrying ({n} of {tries})", str(e),
                         hook=True, shot=True)
                if self.s.disconnected():
                    return
                if last:
                    break
            except NotReady as e:
                self.lost_game(e)
                return
            except Stopped:
                raise
            except Exception as e:
                self.oops(label, e)
                break
        self.skip[key] = self.now() + 600  # leave it alone for a while so other jobs still run
        self.failed += 1
        if self.failed >= 5:
            self.fresh_start("5 jobs in a row failed")

    # deciding ---------------------------------------------------------------
    def ready(self, key, seconds):
        return self.now() - self.store.last(key) >= seconds and self.now() >= self.skip.get(key, 0)

    def jobs(self):
        """All due jobs as {group: [(key, label, function)]}."""
        c, now, out = self.cfg(), self.now(), {k: [] for k in self.cfg()["priorities"]}
        st = self.store.state
        if c["planters"]["enabled"] and now >= self.skip.get("planters", 0):
            due = planters.due(st, now)
            if due:
                p = due[0]
                out["planters"].append(("planters", f"Harvest {D.PLANTERS[p['planter']]['name']}", lambda: self.harvest(p)))
            else:
                pick = planters.choose(c, st, now)
                if pick:
                    out["planters"].append(("planters", f"Plant in {pick['field']}", lambda: self.plant(pick)))
        for giver in D.QUESTS:
            if c["quests"][giver]["enabled"] and now >= self.skip.get(giver, 0):
                step = self.quest_step(giver)
                if step:
                    out[giver].append(step)
        if self.corrupted():
            f = self.corrupt["field"]
            out["corrupt"].append(("corrupt", f"Corrupted field: {f}", lambda: self.farm_corrupt(f)))
        group = dict(booster="boosters", beesmas="beesmas", memory="memory")
        booster_gap = now - max(self.store.last(k) for k in ("blue_booster", "red_booster", "mountain_booster"))
        for k, item in D.COLLECT.items():
            if not c["collect"]["items"][k]["enabled"] or not self.ready(k, item["cooldown"]):
                continue
            if item["group"] == "booster" and booster_gap < c["collect"]["booster_gap"] * 60:
                continue
            if self.no_glider(k):
                continue
            out[group.get(item["group"], "machines")].append((k, item["name"], lambda k=k: self.collect(k)))
        out["machines"] += self.machines.step()
        for name in D.BOSSES:
            if self.boss_due(name):
                out["bosses"].append((f"boss:{name}", name, lambda n=name: self.boss(n)))
        for mob, field in self.due_mobs():
            out["bugs"].append((f"mob:{mob}:{field}", f"{mob} in {field}", lambda m=mob, f=field: self.hunt(m, f)))
        step = self.blending.step()
        if step:
            out["blender"].append(step)
        if c["gather"]["enabled"]:
            slot = self.pick_slot()
            if slot and now >= self.skip.get("gather", 0):
                out["gather"].append(("gather", f"Gather {slot['field']}", lambda: self.gather(slot)))
        return out

    def no_glider(self, key):
        """True for a machine that can only be reached by cannon and glider, when one of them is missing. Says so once per run."""
        g = self.cfg()["general"]
        if not D.COLLECT[key].get("cannon_only") or g["glider"] and g["red_cannon"]:
            return False
        if key not in self.grounded:
            self.grounded.add(key)
            lack = "a glider" if not g["glider"] else "the red cannon"
            self.say("warn", f"{D.COLLECT[key]['name']} skipped", f"It can only be reached by gliding, and you do not have {lack}. You can change that under Settings", hook=True)
        return True

    def override(self):
        """The name of a job that is due and that you let go before the blender queue, or None."""
        c = self.cfg()
        picked = c["blender"]["override"]
        gap = self.now() - max(self.store.last(k) for k in ("blue_booster", "red_booster", "mountain_booster"))
        for k in picked:
            if k == "bugs":
                name = next((m for m, _ in self.due_mobs()), None)
            elif k == "bosses":
                name = next((b for b in D.BOSSES if self.boss_due(b)), None)
            else:
                item = D.COLLECT[k]
                on = c["collect"]["items"][k]["enabled"] and self.ready(k, item["cooldown"]) and not self.no_glider(k)
                name = item["name"] if on and (item["group"] != "booster" or gap >= c["collect"]["booster_gap"] * 60) else None
            if name:
                return name
        return None

    def next_job(self):
        jobs, c = self.jobs(), self.cfg()["corrupt"]
        self.for_blender = bool(jobs["blender"])  # and what goes before it is not broken off either
        if jobs["blender"]:  # while it is on, the queue goes before everything else, except for what you picked
            picked = self.cfg()["blender"]["override"]
            for g in self.cfg()["priorities"]:
                for job in jobs[g]:
                    if {"mob": "bugs", "boss": "bosses"}.get(job[0].split(":")[0], job[0]) in picked:
                        return job
            return jobs["blender"][0]
        if jobs["corrupt"] and c["interrupt"]:  # a corrupted field does not wait for anything
            return jobs["corrupt"][0]
        for g in self.cfg()["priorities"]:
            if jobs.get(g):
                return jobs[g][0]
        return None

    def idle_reason(self):
        c = self.cfg()
        on = c["gather"]["enabled"] and any(s["enabled"] for s in c["gather"]["slots"])
        return "Next job is on cooldown" if on or any(any(m["fields"].values()) for m in c["bugs"]["mobs"].values()) or any(b["enabled"] for b in c["bosses"].values()) or c["planters"]["enabled"] else \
            "Nothing to do yet. Turn on gathering or another job."

    def due_mobs(self):
        b = self.cfg()["bugs"]
        bonus = 1 - self.cfg()["general"]["monster_respawn"] / 100
        for mob, m in b["mobs"].items():
            for f, on in m["fields"].items():
                # never sooner than the real respawn time
                wait = max(m["minutes"] * 60, D.MOBS[mob]["respawn"] * bonus)
                if on and self.ready(f"mob:{mob}:{f}", wait):
                    yield mob, f

    def boss_due(self, name):
        b = D.BOSSES[name]
        if not self.cfg()["bosses"][name]["enabled"]:
            return False
        if b.get("hourly"):  # comes at every full hour and leaves after 15 minutes, for everyone at once
            return self.now() % 3600 < 600 and self.ready(f"boss:{name}", 1800)
        return self.ready(f"boss:{name}", b["respawn"] * (1 - self.cfg()["general"]["monster_respawn"] / 100))

    def pick_slot(self):
        c = self.cfg()
        with_main = self.tad.field()
        if with_main:  # with its own settings for that field
            return next((s for s in c["gather"]["slots"] if s["field"] == with_main), None) or c["gather"]["field_defaults"][with_main]
        if c["tad"]["enabled"] and c["tad"]["role"] == "alt" and c["tad"]["alone"] == "wait":
            return None
        if c["collect"]["gather_boosted"] and self.boost and self.boost["until"] > self.now() \
                and c["collect"]["boosted_fields"].get(self.boost["field"]):
            f = self.boost["field"]
            own = next((s for s in c["gather"]["slots"] if s["field"] == f and s["enabled"]), None)
            return own or c["gather"]["field_defaults"][f]
        if c["planters"]["enabled"] and c["planters"]["gather_in_field"] and self.store.state["planters"]:
            f = self.store.state["planters"][0]["field"]
            return c["gather"]["field_defaults"][f]
        slots = [s for s in c["gather"]["slots"] if s["enabled"]]
        return slots[self.gather_index % len(slots)] if slots else None

    def corrupted(self):
        """Is there a corrupted field to go to?"""
        c, k = self.cfg()["corrupt"], self.corrupt
        return bool(c["enabled"] and k and k["until"] > self.now() >= self.skip.get("corrupt", 0) and (k.get("asked") or self.store.state["dupes"] < c["goal"]))

    def hurry(self):
        """A field is corrupted right now and it is not on its way there yet."""
        return self.corrupted() and self.cfg()["corrupt"]["interrupt"] and self.task != f"Corrupted field: {self.corrupt['field']}"

    def urgent(self):
        """Reason to leave a field early, or None."""
        c, now = self.cfg(), self.now()
        if self.blending.due():
            return "The blender is done"
        if self.hurry():
            return f"{self.corrupt['field']} is corrupted"
        if self.task.startswith("Corrupted field") and c["corrupt"]["interrupt"]:
            return None  # nothing goes before that
        with_main = self.tad.field()
        if with_main and self.task.startswith("Gather ") and with_main != self.place:
            return f"The main went to {with_main}"
        if c["bugs"]["gather_interrupt"]:
            m = next(self.due_mobs(), None)
            if m:
                return f"{m[0]} is ready in {m[1]}"
        for giver, q in c["quests"].items():
            now_for = self.quests.get(giver)
            if q["enabled"] and q["gather_interrupt"] and now_for and not now_for["fresh"] and now >= self.skip.get(giver, 0) and not self.gathering_for:
                step = self.quest_step(giver)
                if step:
                    return f"{D.QUESTS[giver]['name']}: {step[1].split(': ', 1)[-1]}"
        return None

    # hive -------------------------------------------------------------------
    def face_hive(self):
        """Look at the honeycomb, with the camera zoomed out. The game normally turns the camera there itself, but now and then late,
        or not at all. Facing the other way every trip would start in the wrong direction, so this looks again until the view is right
        and stays. When no side looks like a hive the camera stays as the game left it: turning to a guess is worse."""
        def sure():
            if self.s.faces_hive():
                self.w.rest(0.2)
                return self.s.faces_hive()
        for turns in ((4, 2, 4, -2), (1, 2, 2, 2, 1)):  # mostly it looks exactly the other way. The second time also from the corners, in case somebody moved the camera
            t0 = self.tick()
            while self.tick() - t0 < 1.0:
                if sure():
                    self.hive_seen = self.hive_ok = True
                    return
                self.w.rest(0.1)
            for i, n in enumerate(turns):
                self.w.turn(n)
                if not i:  # when the camera was inside the honeycomb, zooming out did nothing there
                    self.w.press("zoom_out", 14)
                self.w.rest(0.35)
                if sure():
                    self.hive_seen = self.hive_ok = True
                    return
            if not self.hive_ok:  # it was never recognised, so there is no use in looking longer
                break
        if self.hive_ok is None:
            self.say("info", "Your honeycomb is hard to see", "Going by the direction the game gives")
            self.hive_ok = False
        self.hive_seen = False

    def check_view(self):
        """Right before leaving the hive: something may have turned the camera since the reset."""
        if self.hive_seen and not self.s.faces_hive():
            self.w.rest(0.3)
            if not self.s.faces_hive():
                self.face_hive()

    def reset(self, tries=6):
        """Respawn at the hive, facing the honeycomb. The red cannon is then to the right."""
        self.g.release_all()
        self.w.fence = None
        self.w.shift_lock(False)
        self.menu(None)
        for attempt in range(tries):
            self._check()
            self.g.activate()
            self.g.move(450, self.s.offset + 100)
            if attempt and self.menu_open():  # the last try got stuck halfway: Escape would only close it now
                self.g.press("esc", 1, 0.1, self.key_gap())
            if self.blending.showing():  # left open when the macro was stopped there. It dims the picture, so the hive cannot be recognised
                self.blending.close()
            if self.dialog(False):  # a question left open swallows the keys
                self.w.rest(0.4)
            t0, away = self.tick(), not self.at_hive_prompt()
            self.respawn(0)
            t0 += max(0.0, self.tick() - t0 - 1.0)  # slow keys do not count as waiting
            self.s.forget_haste()
            while self.tick() - t0 < 9 + attempt:
                self.w.rest(0.2)
                here = self.at_hive_prompt()
                away = away or not here  # the old prompt has to go before a new one counts
                if here and (away and self.tick() - t0 > 3 or self.tick() - t0 > 8):
                    break
            else:
                if self.s.disconnected():
                    raise Halt("Disconnected while resetting")
                self.slow = min(4.0, self.slow * 1.6)  # and it stays that way until the macro is started again
                self.say("info", "The reset did not work", "Trying again with more time between the keys")
                self.hive_missed()
                continue
            self.up_at, self.no_hive = self.tick(), 0
            self.w.rest(0.5)
            self.w.anchor()
            self.w.press("zoom_out", 14)  # always from the same distance
            self.w.rest(0.15)
            self.face_hive()
            self.w.anchor()
            self.w.pace = 1.0
            self.at_hive, self.place = True, None
            return
        raise Halt("Could not find your hive after resetting")

    def ensure_hive(self):
        """Work out which hive is ours, or claim a free one. Once for each time the game is opened."""
        game = self.game()
        if self.hive_known == game:
            return
        self.joined = game[1]
        self.set_task("Finding your hive")
        try:
            self.reset(2)
        except Halt:
            self.say("info", "You have no hive yet", "Looking for a free one")
            if not self.claim_hive():
                raise NotReady("No free hive was found. Join another server or claim one yourself.")
        else:
            if self.slow_slot:
                self.slot_found(self.measure_slot() or self.cfg()["general"]["hive_slot"])
                self.slow_slot = False
            else:  # the first trip starts along the hives anyway, and finds it out on the way
                self.slot_read, self.w.learn_slot = None, self.slot_found
        self.hive_known = game

    def game(self):
        """The window and the server the player is in."""
        return self.g.hwnd(), self.log.poll().joins

    def slot_found(self, slot):
        if slot != self.cfg()["general"]["hive_slot"]:
            self.store.set("general.hive_slot", slot)
        if self.slot_read != slot:
            self.say("good", "Found your hive", f"Slot {slot}")
            self.w.learn_slot = self.slot_found  # measured again on the next trip: only twice the same is sure
        self.slot_read, self.slot_new = slot, True

    def measure_slot(self):
        """Walk right to the cannon's platform, then left until our prompt shows. The distance gives the slot."""
        self.at_hive = False
        self.w.walk(62, ["right"])
        self.w.anchor()
        if not self.w.walk(64, ["left"], self.at_hive_prompt):
            self.reset()
            return None
        slot = max(1, min(6, round((-self.w.x + HIVE_EDGE) / 9.2)))
        if not self.find_hive():
            self.reset()
        return slot

    def at_hive_prompt(self):
        p = self.s.prompt()  # while it is still making honey the pad says "Stop Making Honey"
        return p in ("make_honey", "collect_pollen") or p == "other" and "making" in self.s.prompt_text().lower()

    def return_home(self, field, how):
        """Go back to the hive from a field by walking, gliding or resetting."""
        self.w.fence = None
        self.w.shift_lock(False)
        if how != "reset" and self.missed.get(field, 0) < 2:
            try:
                self.w.look(0, 0)
                self.w.go_to(*self.w.landed)
                self.set_detail("Travelling back to the hive")
                self.w.route("wf", field, "walk" if how == "walk" else "cannon")
                if self.find_hive():
                    self.missed.pop(field, None)
                    self.no_hive = 0
                    return
            except Halt:
                pass
            self.missed[field] = self.missed.get(field, 0) + 1  # a reset takes seconds, a trip that misses most of a minute
            self.say("info", "Missed the hive", "Resetting instead" + (f", from now on in {field}" if self.missed[field] > 1 else ""))
            self.hive_missed()
        self.reset()

    def find_hive(self):
        """From the ramp end, slide left until the hive prompt shows, then settle on it."""
        if not self.at_hive_prompt():
            hit = self.w.walk(76, ["left"], self.at_hive_prompt)  # slot 6, also from the far side of the cannon
            if not hit and not self.w.walk(34, ["right"], self.at_hive_prompt):  # the prompt may come too late to be seen in passing
                return False
            self.at_hive = self.w.settle_on(self.at_hive_prompt, "right" if hit else "left")
            return self.at_hive
        self.w.rest(0.2)
        self.at_hive = self.at_hive_prompt() or self.w.settle_on(self.at_hive_prompt, "right")
        return self.at_hive

    def set_detail(self, text):
        self.detail = text

    def convert(self):
        """Empty the backpack, and the balloon when its rules say so."""
        if self.task.startswith("Corrupted field") and self.corrupted():
            return  # no time for that, and duped tokens need no room in the backpack
        g = self.cfg()["gather"]
        start_bag = self.s.bag()
        since = (self.now() - self.balloon_at) / 60
        mode = g["balloon_mode"]
        balloon = g["balloon"] and (
            mode == "always" or since >= g["balloon_max_minutes"] or (mode == "after_gather" and since >= g["balloon_min_minutes"])
            or (mode == "smart" and since >= g["balloon_min_minutes"]
                and g["balloon_min_backpack"] <= start_bag <= g["balloon_max_backpack"]))
        if start_bag <= 0 and not balloon:
            return
        made = self.s.prompt() == "make_honey"  # whether there was anything to make honey of
        if made:
            self.g.press("use", 1, 0.1)
        t0, idle = self.tick(), self.tick()
        self.set_detail("Converting backpack")
        self.say("info", "Converting", f"Backpack {start_bag:.0f}%" + (" and the balloon" if balloon else ""), hook=True, pic="honey")
        self.close_bee()  # it may hide the prompt
        if balloon or start_bag >= 15 or self.blending.stale():  # long enough to look through the inventory meanwhile
            self.items.begin()
        phase = "bag"
        while self.tick() - t0 < (900 if balloon else 300):
            if not self.items.look():
                self.w.rest(0.5)
            self.hotbar("at_hive", self.tick() - t0)
            if self.s.honey_active(self.cfg()["general"]["hive_bees"]):
                idle = self.tick()
            p = self.s.prompt()
            if p == "make_honey":
                made = True
                self.g.press("use", 1, 0.1)
            if phase == "bag" and self.s.bag() <= 0:
                if not balloon:
                    break
                phase = "balloon"
                self.set_detail("Converting balloon")
            if p in (None, "collect_pollen") and self.tick() - t0 > 3:  # nothing left: the pad stops offering to make honey
                if balloon:
                    phase = "balloon"
                break
            if self.tick() - idle > 45 and self.tick() - t0 > 60:
                self.say("warn", "Converting stalled", "No honey was being made")
                break
        if balloon and phase == "balloon":
            self.set_detail("Waiting for your bees to finish")  # the balloon is gone before they have made its last honey
            t0, wait = self.tick(), g["balloon_wait"] if made else 0  # and it goes on while honey still comes in
            while (gone := self.tick() - t0) < wait or wait and gone < wait + 12 and self.s.honey_active(self.cfg()["general"]["hive_bees"]):
                if not self.items.look():
                    self.w.rest(0.25)
            self.balloon_at = self.now()
            self.store.mark("balloon", self.balloon_at)
        self.items.end()
        self.stats.add("converts")

    def wait_for_bees(self, spare=0):
        """After a reset the bees come out of the hive one by one. The first take 6 seconds, all of them about 15.
        A mob that is reached before them only hurts the player. Time spent making honey counts."""
        left = self.cfg()["general"]["bee_wait"] - spare - (self.tick() - self.up_at)
        if left > 0 and not self.task.startswith("Corrupted field"):
            self.set_detail("Waiting for your bees")
            self.w.rest(left)

    def travel(self, kind, name, method=None, bees=True):
        """Go somewhere. A trip that goes wrong is made again from the hive, since a slow moment can spoil any of them."""
        most = self.cfg()["general"]["pad_retries"]
        for n in range(most + 1):
            try:
                return self.trip(kind, name, method, bees)
            except Halt as x:
                if self.s.disconnected():
                    raise
                if n == most:
                    raise Missed(f"{x}. Tried {n + 1} times" if n else str(x)) from x
                self.say("info", str(x), f"Trying again from the hive ({n + 1} of {most})")
            self.reset()

    def to_pad(self, kind, route, name, right=lambda text: True, method=None, seconds=2.5, arrive=None, other=lambda: None):
        """Go to a pad, and again until its prompt shows, as often as the setting allows. True when it does.
        right(text of the prompt): whether it is the one we want. arrive: done after every trip. other: called when there is no prompt;
        what it returns ends the search as well, for a machine that is there but not ready."""
        most, both = self.cfg()["general"]["pad_retries"], has_walk(kind, route) and method != "cannon" and self.w.uses_cannon(kind, route, None)
        for n in range(most + 1):
            way = ("walk" if (n + (method == "walk")) % 2 else None) if both else method
            self.on_foot = way == "walk"
            try:
                self.trip(kind, route, way, True)
                if arrive:
                    arrive()
                if self.wait_prompt(seconds) and not self.at_hive_prompt():  # after dying it is the hive that asks
                    text = self.s.prompt_text().lower()
                    if "cannon" not in text and right(text):
                        return True
                    why = "Another prompt was there"
                else:
                    got = other()
                    if got:
                        return got
                    why = "Its prompt did not appear"
            except Halt as x:
                why = str(x)
            if self.s.disconnected():
                raise Halt("Disconnected on the way")
            self.at_hive = False
            if n < most:
                self.say("info", f"Missed {name}", f"{why}. Trying again{' on foot' if both and not self.on_foot else ''} ({n + 1} of {most})")
        raise Missed(f"Missed {name} {most + 1} time{'s' if most else ''}. {why}")

    def trip(self, kind, name, method, bees):
        """Every trip starts from the hive so that routes line up."""
        if not self.at_hive:
            self.reset()
        self.convert()
        self.check_view()
        cannon = self.w.uses_cannon(kind, name, method)
        if kind == "gtf" and bees and not cannon:
            self.wait_for_bees(10)  # they come after us, and the walk takes longer than that
        self.w.at_pad = self.wait_for_bees if kind == "gtf" and bees else None  # on the way to the cannon time passes too
        self.at_hive, self.place = False, name if name in D.FIELDS else None
        where = name if name in D.FIELDS else next((v["name"] for v in D.COLLECT.values() if v["route"] == name), None) or D.QUESTS.get(name, {}).get("name") or PLACES.get(name, name)
        self.set_detail(f"Travelling to {where}")
        self.say("info", f"Travelling to {where}", {"walk": "On foot", "cannon": "By cannon"}[self.w.method(method)], hook=True, pic="field" + name if name in D.FIELDS else None)
        self.slot_new = False
        try:
            self.w.route(kind, name, method)
        except Halt:
            if self.slot_new:  # so it may have been measured wrong
                self.hive_known, self.slow_slot = None, True
            raise
        if cannon and self.w.short:  # it got there, but only after walking further: measure the slot again on the next trip
            self.slot_read, self.w.learn_slot = None, self.slot_found
        self.landed_by = f"{name}/{'cannon' if cannon else 'walk'}"
        if kind == "gtf":
            # a boss right in front of the camera hides the whole field, but then its health bar is there
            landed = lambda: self.s.on_field() or any(b[2] > self.s.size()[1] * 0.04 for b in self.s.health_bars())
            if self.on_land:
                self.on_land()  # no standing around in front of a boss
            else:
                self.w.rest(0.3)
            if not landed():
                self.w.rest(0.8)
                if not landed():
                    self.w.rest(0.8)
                    if not landed() and not self.bare_field():
                        raise Halt(f"Did not land in {name}")

    def bare_field(self):
        """Other players may have picked the flowers so bare that only bits of green are left. Anywhere else there is next to
        no such green, so a little of it on most sides will do."""
        seen = 0
        for _ in range(4):
            self.w.press("cam_right", 2)
            self.w.rest(0.3)
            seen += self.s.leaves()[0] > 0.03
        return seen >= 3

    # hotbar -------------------------------------------------------------------
    def hotbar(self, moment, elapsed, limit=None, field=None):
        """Use hotbar items whose trigger matches. moment: gathering, attacking or at_hive."""
        now = self.tick()
        for i, b in enumerate(self.cfg()["boost"]["slots"], 1):
            if not b["enabled"] or b["item"] == "Sprinkler" or b["field"] not in ("Any", field):
                continue
            last, trig = self.slot_used.get(i, 0), b["trigger"]
            fire = False
            if moment == "gathering":
                if trig in ("gather_start", "gather_minute"):
                    at = 0 if trig == "gather_start" else min(b["minute"], limit or 999) * 60
                    fire = elapsed >= at and last < now - elapsed  # once per field visit
                elif trig == "interval":
                    fire = now - last >= b["every"]
                elif trig == "backpack":
                    fire = self.s.last_bag >= b["backpack"] and now - last >= max(10, b["every"])
                elif trig == "boosted":
                    fire = bool(self.boost and self.boost["field"] == field and self.boost["until"] > self.now()) and now - last >= b["every"]
            elif trig == moment:
                fire = now - last >= b["every"]
            if fire:
                self.g.press(str(i))
                self.slot_used[i] = now
                self.stats.write("info", f"Used {b['item']}", f"Hotbar slot {i}")

    def sprinkle(self):
        """Place the sprinkler set around the current spot, then return to it."""
        g = self.cfg()["gather"]
        n = D.SPRINKLERS[g["sprinkler"]]
        key = next((str(i) for i, b in enumerate(self.cfg()["boost"]["slots"], 1) if b["enabled"] and b["item"] == "Sprinkler"), None)
        if not n or not key:
            return
        x0, y0, d = self.w.x, self.w.y, g["sprinkler_spacing"]
        self.sprinkled = []
        sx, sy = -1 if x0 > 0 else 1, -1 if y0 > 0 else 1  # spread towards the middle of the field
        for dx, dy in [(0, 0), (0, sy * d), (sx * d, sy * d), (sx * d, 0)][:n]:
            self.w.go_to(x0 + dx, y0 + dy)
            if n > 1:  # sprinklers stack on air: jumping places them reliably
                self.g.down("jump")
                self.w.rest(0.2)
                self.g.press(key)
                self.g.up("jump")
                self.w.rest(0.9)
            else:
                self.g.press(key)
                self.w.rest(0.3)
            self.sprinkled.append((self.w.x, self.w.y))
        self.w.go_to(x0, y0)

    # gathering ------------------------------------------------------------------
    def spot(self, slot):
        """Offset from the field centre for the chosen side or corner."""
        half = D.FIELDS[slot["field"]]["half"]
        loc, d = slot["location"], slot["distance"] / 10
        x = -1 if "Left" in loc else 1 if "Right" in loc else 0
        y = 1 if "Upper" in loc else -1 if "Lower" in loc else 0
        return x * half[1] * d, y * half[0] * d

    @staticmethod
    def fixed(slot):
        """A slot with a preset: what the preset decides instead of the settings of the field."""
        p = D.PRESETS.get(slot["mode"])
        if not p:
            return slot, None
        field = p["field"] or slot["field"]
        view = field_defaults(field) if p["kind"] == "corner" else dict(camera_dir="none", camera_turns=0)
        return dict(slot, field=field, location="Center", distance=0, camera_dir=view["camera_dir"], camera_turns=view["camera_turns"],
                    camera_pitch=D.PRESET_PITCH.get(slot["mode"], 0), zoom=5, shift_lock=False), p

    def enter(self, slot, at=None, spot=None, here=False):
        """Travel to a field and set up: position, sprinklers, camera. at: the corner to play from. spot: a place to use instead of the chosen one.
        here: it already stands in that field, after a fight."""
        if not here:
            self.travel("gtf", slot["field"])
        self.set_detail("Setting up")
        self.placed = False  # whether it knows exactly where in the field it is
        if here:
            self.placed = self.found_again(slot["field"])
            self.w.go_to(*(stand(D.FIELDS[slot["field"]]["half"], min(at[0], 60), at[1])[1:] if at else spot or self.spot(slot) or (0.0, 0.0)))
        elif at:
            self.to_corner(slot, at)
        else:
            self.settle_at(slot["field"], spot or self.spot(slot))
        self.sprinkle()
        if slot["camera_dir"] != "none":
            self.w.turn(slot["camera_turns"] * (1 if slot["camera_dir"] == "right" else -1))
        if slot["camera_pitch"]:
            self.w.look(self.w.yaw, slot["camera_pitch"])
        self.w.zoom(slot["zoom"])
        self.w.shift_lock(slot["shift_lock"] and slot["mode"] == "pattern")  # AI Gather only uses it in some presets

    def locate(self, field, window):
        """Look round once and correct the position by the edges of the field, which lie on all four sides.
        Returns how many tiles off it was, or None when that could not be told."""
        a, looks = self.ai, []
        first = self.w.yaw - self.w.yaw % 2
        for i in range(4):
            self.w.look((first + 2 * i) % 8, self.w.pitch)
            self.w.rest(0.15)
            looks.append(a.edges.look(self.g.grab(), self.w.yaw, self.w.tilt, self.w.far, 0.0, screen))
        half, mid = D.outline(field)
        dx, dy = a.edges.solve(looks, (self.w.x, self.w.y), half, window, mid, True)
        if dx is None or dy is None:  # further off than that: some trips end against a wall, far from the middle
            dx, dy = a.edges.solve(looks, (self.w.x, self.w.y), half, 20.0, mid, True)
        self.shift(dx or 0.0, dy or 0.0)
        return None if dx is None or dy is None else math.hypot(dx, dy)

    def shift(self, dx, dy):
        """The player turns out to be somewhere else in the field, and so was the spot where the trip ended."""
        self.w.x, self.w.y = self.w.x + dx, self.w.y + dy
        self.w.landed = self.w.landed[0] + dx, self.w.landed[1] + dy

    def landing(self, field):
        """Where in the field the trip just made ends, which is the same spot every time. None when it was never measured."""
        way = self.landed_by if self.landed_by.startswith(field + "/") else ""
        return way, way and (self.store.state.setdefault("landings", {}).get(way) or D.LANDINGS.get(way))

    def settle_at(self, field, at):
        """One straight walk from where the trip ends to a spot in the field. Nothing is checked or corrected on the way.
        Only the very first trip to a field looks round once, to measure where it ends. True when that is known. at: None to stay there."""
        way, spot = self.landing(field)
        if spot:
            self.shift(*spot)
        elif field in D.FLOWERS:
            self.w.zoom(5)
            self.w.level()
            if self.locate(field, 10.0) is not None and way:
                spot = [round(float(self.w.x), 2), round(float(self.w.y), 2)]
                self.store.state["landings"][way] = spot
                self.store.save_state()
            self.w.look(0, 0)
        if at:
            self.w.go_to(*at)
        self.placed = bool(spot)
        return self.placed

    def found_again(self, field):
        """After a fight in a field: look round once for where in it the player got to. The trip here ended where it always does."""
        known, landed = bool(self.landing(field)[1]), self.w.landed
        self.w.zoom(5)
        self.w.level()
        seen = field in D.FLOWERS and self.locate(field, 10.0) is not None
        self.w.landed = landed
        self.w.look(0, 0)
        self.landed_by = ""  # how far off it was says nothing about the trip
        return known or seen

    def improve_landing(self):
        """What the edges of the field showed in the first seconds of gathering makes the next trip a little more exact."""
        way, fix = self.landed_by, self.ai.early
        old = self.store.state.setdefault("landings", {}).get(way) or D.LANDINGS.get(way)
        if old and self.placed and 0.4 < math.hypot(*fix) < 4:
            self.store.state["landings"][way] = [round(float(o + max(-1.0, min(1.0, 0.4 * f))), 2) for o, f in zip(old, fix)]

    def to_corner(self, slot, corner):
        """Walk to the corner a blue hive plays from. Without being sure of the place it stays further from the edges."""
        (away, yaw), half = corner, D.FIELDS[slot["field"]]["half"]
        spot = lambda away: stand(half, away, yaw)[1:]
        if self.settle_at(slot["field"], spot(min(away, 60 if slot["field"] in D.FLOWERS else 50))):
            self.w.go_to(*spot(away))
        elif away > 50:
            self.w.go_to(*spot(50))

    def gather(self, slot, minutes=None, reason=None, stop=lambda: None, dupes=False, petals=None, goo=False, here=False, look=None, need=()):
        """need: tokens this trip is for, which go before everything else. dupes: in a corrupted field. Every ability token is collected, since that is what makes duped ones appear.
        here: it already stands in the field. look: called now and then with nothing held, and says why to leave, or None."""
        c = self.cfg()
        gset, limit = c["gather"], minutes or slot["minutes"]
        self.menu(None)  # an open inventory hides part of the field
        use_ai = slot["mode"] != "pattern" or dupes
        slot, fixed = self.fixed(dict(slot, mode="ai" if dupes else "bloom" if petals and use_ai else slot["mode"]))
        preset, a = slot["mode"] if fixed else None, style(self.cfg, slot["mode"])
        facing, corner, spot = (), None, None
        if fixed and fixed["kind"] == "corner":  # the sprinkler in a corner, looking two ways from there
            turns = {"left": -1, "right": 1}.get(slot["camera_dir"], 0) * slot["camera_turns"]
            facing = stand(D.FIELDS[slot["field"]]["half"], a["away"], turns)[0]
            corner = min(a["away"], a["leash"]), facing[0]
        elif fixed and fixed["kind"] == "line":  # near one end, with the whole field in front of it
            facing, spot = (0,), (0.0, fixed["at"] * D.outline(slot["field"])[0][0])
        self.enter(slot, corner, spot, here)
        half, home = D.FIELDS[slot["field"]]["half"], (self.w.x, self.w.y)
        if self.placed:  # then it can use nearly all of it
            half = [(n / 2 - 1.2) / D.FLOWER for n in D.FLOWERS[slot["field"]]]
        flower = a["tokens"]["bloom"]
        blooms = use_ai and not dupes and not need and (a["blooms"] or a["mode"] == "honey" and flower["enabled"])
        strokes = patterns.build(c["ai"]["idle_pattern"] if use_ai else slot["pattern"], slot["length"], slot["width"],
                                 slot["reps"], slot["invert_lr"], slot["invert_fb"])
        if use_ai:
            self.w.level(slot["camera_pitch"])
        if facing:
            self.w.look(facing[0], self.w.pitch)
            self.w.shift_lock(True)
        self.ai.begin(half, tuple(home), facing, dupes, use_ai and not dupes and not petals, preset, line_box(fixed, slot["field"]), slot["field"])
        self.ai.policy.need = frozenset(need)
        self.fence_off(slot["field"])
        self.ai.own = list(self.sprinkled)
        bar_at = 0.0
        self.corners, self.corner_at = [], self.w.clock()
        self.ai.any_colour, self.ai.only_colour = c["ai"]["bloom_colours"] == "all", petals  # a quest asks for one colour
        if blooms:  # gathering next to a bloom makes it pop
            self.ai.base = {"petal": 20} if a["blooms"] else {"bloom": flower["priority"], "petal": flower["priority"] + 1}
        gum = next((str(i) for i, b in enumerate(c["boost"]["slots"], 1) if b["enabled"] and b["item"] == "Gumdrops"), None) if goo else None
        self.tad.tell("on", slot["field"])
        self.field_at = self.now()
        t0 = honey_at = self.tick()
        full_at, loops, why = None, 0, "Time limit reached"
        self.say("info", f"Gathering {slot['field']}", reason or (fixed["name"] if fixed else "AI Gather" if use_ai else slot["pattern"]), hook=True, pic="field" + slot["field"])
        last_look, ended, tidy, gummed, pictured = [0.0], [False], [self.tick()], [0.0], [self.tick() - 240]
        ground_at = [self.tick()]
        ground, died = deque(maxlen=10), "Died and woke up at the hive"
        odd_at = low_at = woke = None  # when the field was last seen corrupted, since when no field is in view, and whether the hive is

        def over():
            """Called constantly while walking. Cheap checks only, about four times a second."""
            nonlocal honey_at, full_at, why, odd_at, low_at, woke
            now = self.tick()
            if ended[0] or now - last_look[0] < 0.25:
                return ended[0]
            last_look[0] = now
            el = now - t0
            self.detail = f"{clock(el)} of {limit}m · bag {self.s.bag():.0f}%"
            self.hotbar("gathering", el, limit, slot["field"])
            if now - tidy[0] > 10:  # a menu opened by hand would hide tokens
                tidy[0] = now
                self.menu(None)
            if gum and now - gummed[0] > 3:
                gummed[0] = now
                self.g.press(gum)
            if now - pictured[0] > 300:  # the first one a minute in, then every five minutes
                pictured[0] = now
                self.rate_photo(slot["field"], el)
            if gset["use_dipper"] and not self.g.mouse_held:
                self.use_tool()
            if self.s.honey_active(c["general"]["hive_bees"]) or self.s.last_bag >= 99:
                honey_at = now
            full_at = (full_at or now) if self.s.last_bag >= slot["backpack"] else None
            if not dupes and (not ground or now - ground[-1][0] >= 0.5):  # corrupted fields have another colour
                ground.append((now, self.s.green()))
                if ground[-1][1] >= 0.08:
                    self.ai.odd = False
                elif self.s.corrupted(sure=0.5):
                    odd_at, self.ai.odd = now, True
                if odd_at and now - odd_at < 20:  # it is still the same field
                    ground.clear()
            gone = len(ground) == 10 and sorted(g for _, g in ground)[7] < 0.08  # no field in view for 5 seconds
            low_at, woke = (low_at or now, woke or self.at_hive_prompt()) if gone else (None, None)
            gone = gone and (woke or now - low_at > 15)  # the hive proves it. Without it something else may have changed the colours
            why2 = died if gone else (stop() or self.trouble or ("Time limit reached" if el > limit * 60 else None) if dupes else  # a full bag does not matter there
                    "Time limit reached" if el > limit * 60 else
                    "Backpack full" if full_at and now - full_at >= gset["full_bag_timeout"] else
                    "No honey was being collected" if now - honey_at > gset["inactive_honey_timeout"] else
                    self.trouble or stop() or (None if reason else self.urgent()))
            if why2:
                why, ended[0] = why2, True
                return True
            return False
        def astray():
            """During a pattern: over(), or no field underfoot any more."""
            if self.tick() - ground_at[0] > 0.8:
                ground_at[0] = self.tick()
                view = self.ai.edges.look(self.g.grab(), self.w.yaw, self.w.tilt, self.w.far, ASIDE if self.w.locked else 0.0, screen)
                self.ai.lost = self.ai.lost + 1 if self.ai.ground_below(view) is False else 0
            return over() or self.ai.lost >= 2
        self.g.move(450, self.s.offset + 100)
        try:
            while not over():
                if look:
                    said = look()
                    if said:
                        why = said
                        break
                if use_ai:
                    if dupes and self.patrol(half, over):
                        continue
                    if facing and self.w.clock() - bar_at > 0.7:
                        bar_at = self.w.clock()
                        self.ai.pop = self.s.pop_star()
                    if facing and self.ai.swap():
                        continue
                    if not dupes and self.ai.should_scan():
                        self.set_detail("Looking around")
                        self.ai.scan(over)
                        continue
                    if blooms and self.ai.pick_petals(over, self.set_detail):
                        continue
                    if blooms:
                        self.ai.bloom_step()
                    if not self.ai.step():
                        if self.ai.work(over):
                            continue
                        if self.w.clock() - self.ai.last_found < 1:  # it may only be hidden behind a bee
                            self.ai.wait() if not self.ai.aim() else None
                        elif self.ai.aim():
                            pass
                        elif strokes and not dupes and not fixed:
                            self.wander(strokes, over)
                        elif not self.ai.go_home(over):
                            self.ai.wait()
                else:
                    if not strokes:
                        self.w.rest(0.5)
                    self.w.strokes(strokes, astray)
                    if self.ai.lost >= 2:
                        self.ai.rescue()
                        self.steady(home, 16.0)
                        continue
                    loops += 1
                    if self.ai.full and strokes and not over():
                        self.steady(home)
                    if slot["drift"] and strokes and loops % slot["drift_every"] == 0 and not over():
                        self.fix_drift(slot, home)
        finally:
            self.ai.hold([])
            if self.g.mouse_held:
                self.g.mouse(False)
            self.live.show([], None, (1, 1))
        if use_ai and self.ai.glance > 0.16 and not self.cfg()["general"]["eco"] and not self.told_eco:
            self.told_eco = True
            self.say("warn", "This computer is slow at spotting tokens", f"One look takes {self.ai.glance * 1000:.0f} ms. ECO mode in Settings, General makes it about twice as fast.")
        self.deaths = self.deaths + 1 if why == died else 0
        if not reason and self.deaths in (0, 3):  # after dying it goes back to the same field, at most twice
            self.gather_index, self.deaths = self.gather_index + 1, 0
        self.improve_landing()
        self.say("info", f"Left {slot['field']}", why, hook=True, pic="field" + slot["field"], fields=self.numbers()[:4])
        if why == died:
            self.reset()
        else:
            if slot["return_method"] != "reset" and self.missed.get(slot["field"], 0) < 2:
                self.set_detail("Back to the sprinkler")
                self.w.shift_lock(False)
                if use_ai:
                    self.ai.to_post()
                elif c["gather"]["sprinkler"] == "The Supreme Saturator":
                    self.w.go_to(*home)
                    self.fix_drift({**slot, "drift_method": "sprinkler"}, home)
            self.return_home(slot["field"], slot["return_method"])
        self.convert()

    def fence_off(self, field):
        """Let the AI know how big this field is, and keep every step inside it."""
        if field in D.FLOWERS:
            self.ai.full, self.ai.mid = D.outline(field)
        self.ai.guard()

    def steady(self, home, window=5.0):
        """Between two rounds of a pattern: correct the position by the edges of the field, and go back to where the pattern starts."""
        got = []
        for _ in range(2):
            view = self.ai.edges.look(self.g.grab(), self.w.yaw, self.w.tilt, self.w.far, ASIDE if self.w.locked else 0.0, screen)
            got.append(self.ai.edges.solve([view], (self.w.x, self.w.y), self.ai.full, window, self.ai.mid))
            self.w.rest(0.03)
        dx, dy = (0.0 if None in v or abs(v[0] - v[1]) > 0.7 else sum(v) / 2 for v in zip(*got))
        self.shift(dx, dy)
        now = self.w.clock()
        self.ai.sure_at = [now if v is not None else t for v, t in zip(got[-1], self.ai.sure_at)]
        self.ai.guard()
        if math.dist(home, (self.w.x, self.w.y)) > 0.8:
            self.w.go_to(*home)

    def rate_photo(self, field, elapsed):
        """Send honey and pollen per second as a picture, with the game underneath."""
        if not self.cfg()["status"]["webhook"]:
            return
        n = dict(self.numbers())
        try:
            f = self.g.grab()
            k = min(1, 1280 / f.shape[1])
            pic = rate_image(self.stats, f"Gathering {field}", self.now() - 1800, cv2.resize(f, None, fx=k, fy=k, interpolation=cv2.INTER_AREA),
                             [(x, n[x]) for x in ("Honey per second", "Pollen per second", "Backpack")] + [("In the field", clock(elapsed))])
        except NotReady:
            return
        self.hook.send(f"Gathering {field}", f"Honey {n['Honey per second']}/s and pollen {n['Pollen per second']}/s", "info", pic, thumb="field" + field, footer=self.footer())

    CORNERS = {(1, 1): 5, (1, -1): 7, (-1, -1): 1, (-1, 1): 3}  # corner of the field -> the camera turn that looks across all of it

    def patrol(self, half, over):
        """Duped tokens hover anywhere in the field. When none has been in sight for a while, go on to the next corner and look across from there."""
        now = self.w.clock()
        if now - max(self.ai.duped_at, self.corner_at) < 6:
            return False
        left = [c for c in self.CORNERS if c not in self.corners] or list(self.CORNERS)
        if len(left) == 4:
            self.corners = []
        spot = lambda c: (c[0] * half[1] * 0.55, c[1] * half[0] * 0.55)
        c = min(left, key=lambda c: math.dist(spot(c), (self.w.x, self.w.y)) if math.dist(spot(c), (self.w.x, self.w.y)) > 1 else 99)
        self.corners.append(c)
        self.set_detail("Searching the whole field")
        a = self.ai
        a.hold([])
        self.w.look(self.CORNERS[c], self.w.pitch)
        a.track, a.target = Tracker(), None
        (x0, y0), (x, y) = (self.w.x, self.w.y), spot(c)
        parts = max(1, math.ceil(math.hypot(x - x0, y - y0) / 2.5))
        for i in range(1, parts + 1):
            if self.w.go_to(x0 + (x - x0) * i / parts, y0 + (y - y0) * i / parts, over):
                break
            if any(d.duped for d in a.look()[0]):
                break
        self.corner_at = self.w.clock()
        return True

    def wander(self, strokes, over):
        """No tokens in sight: walk a piece of the idle pattern while still looking."""
        if not strokes:
            self.w.rest(0.2)
            return
        i = getattr(self, "_wander", 0) % len(strokes)
        self._wander = i + 1
        dx, dy = strokes[i]
        parts = max(1, math.ceil(math.hypot(dx, dy) / 2.5))
        for _ in range(parts):
            if over() or self.ai.outside():
                self.ai.go_home(over)
                return
            self.w.strokes([(dx / parts, dy / parts)], over)
            if self.ai.look()[0]:
                return

    def fix_drift(self, slot, home):
        """Return to the starting spot using something real rather than dead reckoning."""
        if slot["drift_method"] == "corner":
            # push into the nearest corner, whose edge stops us, then walk back the known distance
            half = D.FIELDS[slot["field"]]["half"]
            sx, sy = 1 if home[0] >= 0 else -1, 1 if home[1] >= 0 else -1
            self.w.go_to(sx * (half[1] + 3), sy * (half[0] + 3))
            self.w.x, self.w.y = sx * half[1], sy * half[0]
            self.w.go_to(*home)
            return
        t0 = self.now()
        misses = 0
        while self.now() - t0 < 6 and misses < 8:
            at = self.find_sprinkler()
            if not at:
                misses += 1
                self.ai.hold([])
                self.w.rest(0.05)
                continue
            w, h = self.s.size()
            from .ai import PLAYER, steer
            keys = steer(at[0] - w * PLAYER[0], at[1] - h * PLAYER[1], h * 0.04)
            self.ai.hold(keys)
            if not keys:
                self.w.x, self.w.y = home
                break
            self.w.dist(0.4)
        self.ai.hold([])

    def find_sprinkler(self):
        """Screen position of the Supreme Saturator nearest the player, or None."""
        f = self.g.grab()
        h, w = f.shape[:2]
        x0, y0, x1, y1 = int(w * 0.15), int(h * 0.15), int(w * 0.85), int(h * 0.9)
        crop = f[y0:y1, x0:x1]
        for key in ("saturator", "saturatorWS"):
            at = find(crop, HUD[key], 40)
            if at:
                return at[0] + x0, at[1] + y0
        return None

    # collecting ------------------------------------------------------------------
    def press_e(self):
        if self.keep_out(self.place):  # E would pick up the planter you asked to keep
            raise Halt(f"The planter in {self.place} is protected")
        t0 = self.tick()
        while self.s.trade():  # someone is standing here: wait for them to move on
            if self.tick() - t0 > 8:
                raise Halt("Another player is in the way")
            self.w.rest(0.5)
        self.g.press("use", 1, 0.1)
        self.w.rest(0.5)

    def keep_out(self, field):
        return bool(self.cfg()["planters"]["protected"].get(field))

    def wait_prompt(self, seconds=2.5):
        t0 = self.now()
        while self.now() - t0 < seconds or self.now() - t0 < 9 and self.s.banner():  # behind a banner there may be one
            if self.s.has_prompt():
                return True
            self.w.rest(0.1)
        return self.s.has_prompt()

    def collect(self, key):
        item = D.COLLECT[key]
        if self.no_glider(key):
            return
        kind = item.get("kind", "gtc")
        on_foot = self.store.state.setdefault("on_foot", {})  # places the cannon flight missed not long ago
        walk = self.now() - on_foot.get(key, -1e9) < 86400 and has_walk(kind, item["route"])
        empty = []

        def arrive():
            if key != "glue":
                return
            y = self.find_item("Gumdrops")  # Gummy Bear's Lair opens when gumdrops are used at its gate
            if y is None:
                self.menu(None)
                empty.append(True)
                return
            w, h = self.s.size()
            self.g.drag(40, y, w // 2, h // 2)
            self.menu(None)
            self.w.rest(2)
            self.w.walk(6, ["forward"])

        def other():  # at the right place, but nothing to press
            wait = self.s.cooldown()
            return "empty" if empty else ("wait", wait) if wait is not None else "died" if self.fell() else None
        self.set_detail(f"Using {item['name']}")
        got = self.to_pad(kind, item["route"], item["name"], lambda text: item["group"] == "memory" or "memory match" not in text,  # that one costs honey
                          "walk" if walk else "cannon" if item.get("cannon_only") else None, arrive=arrive, other=other)
        if got == "empty":
            self.store.mark(key, self.now())
            self.say("warn", "Glue Dispenser skipped", "You have no Gumdrops to open Gummy Bear's Lair")
            self.reset()
            return
        if got == "died":  # the Coconut Dispenser is behind the crab, for one. Going again at once ends the same way
            self.store.mark(key, self.now() - item["cooldown"] + min(1800, item["cooldown"]))
            self.say("warn", f"Died on the way to {item['name']}", "Trying again in 30 min")
            self.reset()
            return
        if self.on_foot and not walk:  # walking works here, so do that for the next day
            on_foot[key] = self.now()
        if got is not True:  # already used, maybe by hand: come back when the game's own timer runs out
            wait = got[1]
            self.store.mark(key, self.now() - item["cooldown"] + min(wait, item["cooldown"]))
            if wait == math.inf:
                self.say("info", f"{item['name']} skipped", f"The game says: {self.s.sign}. Looking again in {clock(item['cooldown'])}")
            else:
                self.say("info", f"{item['name']} is not ready", f"Back in {max(1, round(wait / 60))} min")
            self.reset()
            return
        self.press_e()
        if item["group"] in ("dispenser", "machine", "booster") and self.wait_prompt(0.5):
            self.press_e()  # still offered: the first press was lost
        self.store.mark(key, self.now())
        if "grid" in item:
            self.memory_match(*item["grid"], key)
        elif item["group"] == "booster":
            self.note_boost(item["route"])
        elif item.get("tokens") and self.cfg()["collect"]["items"][key]["gather_tokens"]:
            if key in D.STORMS:
                t0 = self.tick()
                field = self.into_storm(key)
                self.loot(max(8, item["storm"] - (self.tick() - t0)), f"Collecting from {item['name']}", D.FIELDS[field]["half"], field=field, storm=D.STORMS[key][3])
            else:
                self.loot(6, f"Collecting from {item['name']}", (5, 5))
        self.stats.add("collected", 1, item["name"])
        self.say("good", f"Collected {item['name']}", item["gives"], hook=True, pic=key)
        self.reset()

    def into_storm(self, key):
        """From the machine that started a storm to the field next to it, where the tokens fall. Returns that field, fenced off."""
        field, way, spot, _ = D.STORMS[key]
        self.set_detail(f"Going to {field}")
        self.w.play(way, "walk")
        self.w.anchor()
        self.shift(*spot)
        self.w.level(2)  # the second highest view: from lower down the bushes and leaves hide the tokens
        self.ai.begin(D.FIELDS[field]["half"], field=field)
        self.fence_off(field)
        return field

    def fell(self):
        """Whether the game says that the player died just now."""
        return any(re.search(r"you died|must recover|bees must", line, re.I) for line in self.s.chat())

    def note_boost(self, which):
        """Read which field the booster picked from the notification."""
        pool = [f for f, v in D.FIELDS.items() if v["booster"] == which]
        t0 = self.now()
        while self.now() - t0 < 5:
            for line in self.s.chat():
                f = field_in(line, pool)
                if f:
                    self.boost = dict(field=f, until=self.now() + 900)
                    self.say("good", f"{f} is boosted", "For 15 minutes", hook=True, pic="field" + f)
                    return
            self.w.rest(0.4)
        self.say("warn", "Could not read which field was boosted")

    def memory_loot(self, key):
        """(items to match first, items to leave) for one kind of Memory Match."""
        m = self.cfg()["collect"]["memory"]
        pool = D.MEMORY.get(key, [])
        on = lambda i: m["loot"][i] != "off" and m["games"][key][i]
        return {i for i in pool if on(i) and m["loot"][i] == "first"}, {i for i in pool if not on(i)}

    @staticmethod
    def card_name(card, pool):
        """Which item a 50 by 50 card shows, or None when it has no known picture."""
        best = (14.0, None)
        for k, tpl in CARDS.items():
            name = k.split("|")[0]
            if name in pool:
                err = match(card, tpl)[0]
                if err < best[0]:
                    best = (err, name)
        return best[1]

    def memory_match(self, cols, rows, key=None):
        """Play the card game: remember every card, finish known pairs first, the loot you want before the rest."""
        first_, off_ = self.memory_loot(key)
        what = {}
        self.w.rest(1.2)
        w, h = self.s.size()
        cx, cy = w // 2, h // 2
        n = cols * rows
        at = [(cx - 120 - (40 if cols == 5 else 0) + 80 * (i // rows), cy - 120 + 80 * (i % rows)) for i in range(n)]
        face = lambda i: self.g.grab(at[i][0] - 25, at[i][1] - 25, 50, 50).astype(np.int16)
        title = lambda: self.g.grab(cx - 200, cy - 205, 400, 34).astype(np.int16)
        self.g.move(cx, cy - 190)
        self.w.rest(0.3)
        banner, blank = title(), [face(i) for i in range(n)]
        open_ = lambda: np.abs(title() - banner).mean() < 14
        known, gone, order = {}, set(), sorted(range(n), key=lambda i: (i % 2, i))
        same = lambda a, b: np.abs(a - b).mean() < 9

        def rank(i):
            return 0 if what.get(i) in first_ else 2 if what.get(i) in off_ else 1

        def pair(skip_off=True):
            """A known pair: the loot to go for first, and unwanted loot only at the very end."""
            ks = [k for k in known if k not in gone]
            found = [(a, b) for i, a in enumerate(ks) for b in ks[i + 1:] if same(known[a], known[b])]
            found = [p for p in sorted(found, key=lambda p: rank(p[0])) if not (skip_off and rank(p[0]) == 2)]
            return found[0] if found else None

        def flip(i):
            self.g.click(*at[i])
            self.w.rest(0.15)
            self.g.move(cx, cy - 190)
            t0 = self.now()
            while self.now() - t0 < 2.5:
                self.w.rest(0.12)
                a = face(i)
                if np.abs(a - blank[i]).mean() > 12:
                    self.w.rest(0.25)
                    known[i] = face(i)
                    if first_ or off_:
                        what[i] = self.card_name(known[i].astype(np.uint8), D.MEMORY[key])
                    return
        for turn in range(12):
            if not open_():
                break
            self.set_detail(f"Memory Match, turn {turn + 1}")
            fresh = [i for i in order if i not in known and i not in gone]
            both = pair() or (pair(False) if len(fresh) < 2 else None)
            if both and first_ and rank(both[0]) == 1 and len(fresh) >= 2 and turn < 5:
                both = None  # that pair will not run away: look for the loot to go for first
            if both:
                first, second = both
            elif fresh:
                first, second = fresh[0], None
            else:
                break
            flip(first)
            if second is None:
                mate = next((k for k in known if k != first and k not in gone and first in known and same(known[k], known[first])), None)
                if mate is not None and rank(first) == 2 and len(fresh) > 1:
                    mate = None
                rest = [i for i in fresh if i != first]
                second = mate if mate is not None else (rest[0] if rest else None)
            if second is None:
                break
            flip(second)
            if first in known and second in known and same(known[first], known[second]):
                gone |= {first, second}
            self.w.rest(1.1)
        t0 = self.now()
        while open_() and self.now() - t0 < 8:
            self.w.rest(0.4)

    def begin_in(self, field):
        """Start looking around in a field a trip just ended in, counting from its middle."""
        spot = self.landing(field)[1]
        if spot:
            self.shift(*spot)
        self.ai.begin(D.FIELDS[field]["half"], field=field if spot else None)
        if spot:
            self.fence_off(field)

    def loot(self, seconds, label, half=(8, 8), only=True, field=None, storm=None):
        """Collect tokens around here with the AI, using loot priorities. field: the one it stands in, which it must not leave.
        storm: the token that comes first, because the macro just started the storm that drops it."""
        self.set_detail(label)
        fence = self.w.fence
        self.ai.begin(half, field=field if fence else None)
        if fence:
            self.fence_off(field)
        self.ai.policy.storm = storm
        t0, last = self.tick(), self.tick()
        if self.cfg()["gather"]["use_dipper"]:
            self.use_tool()
        sweep = patterns.build("Snake", 26, 36, 2)
        try:
            while self.tick() - t0 < seconds:
                if self.ai.step(loot=only):
                    last = self.tick()
                elif self.tick() - last > 1.2:
                    self.wander(sweep, lambda: self.tick() - t0 > seconds)
        finally:
            self.ai.policy.storm = None
            self.ai.hold([])
            self.g.mouse(False)
            self.live.show([], None, (1, 1))

    # fighting --------------------------------------------------------------------
    def hunt(self, mob, field, home=True, again=True):
        """Kill a mob and pick up what it leaves. home: reset afterwards. True when the player still stands in the field."""
        b = self.cfg()["bugs"]
        self.travel("gtf", field)
        self.begin_in(field)
        self.set_detail(f"Looking for {mob}")
        self.w.press("cam_up", 2)
        t0, seen, last, run, died = self.tick(), False, self.tick(), 0, False
        if self.cfg()["gather"]["use_dipper"]:
            self.use_tool()
        try:
            while self.tick() - t0 < 60:
                if self.at_hive_prompt():  # nothing in a field offers that: it woke up at the hive
                    died = True
                    break
                bars = self.s.health_bars()
                run = run + 1 if bars else 0
                if run >= 2 or bars and seen:  # one look can be fooled by a flash of green
                    seen, last = True, self.tick()
                    self.set_detail(f"Fighting {mob}, {min(x[4] for x in bars)}% health")
                    self.hotbar("attacking", self.tick() - t0, field=field)
                elif self.tick() - last > (2.5 if seen else 5):
                    break
                # hop in a small box: standing still gets you hit
                self.w.walk(1.2, [("left", "forward", "right", "back")[int((self.tick() - t0) * 1.5) % 4]])
        finally:
            self.g.mouse(False)
            self.w.look(0, 0)
        if died:
            self.say("warn", f"{mob} won", "Waiting for the bees, then trying once more" if again else "Trying again in 5 minutes", hook=True)
            self.reset()
            if again:
                return self.hunt(mob, field, home, False)
            seen = False
            home = False
        # nothing there: look again in 5 minutes instead of after a whole respawn
        self.store.mark(f"mob:{mob}:{field}", self.now() - (0 if seen else max(0, D.MOBS[mob]["respawn"] - 300)))
        if seen:
            self.stats.add("kills", D.MOBS[mob]["fields"][field], mob)
            self.say("good", f"Defeated {mob}", field, hook=True, pic=mob)
            if b["mobs"][mob]["loot"]:
                if b["ai_loot"]:
                    self.loot(12, f"Looting {mob}", D.FIELDS[field]["half"],
                              {t for t, on in b["loot"].items() if on}, field)
                else:
                    self.w.go_to(0, 0)
                    self.w.strokes(patterns.build("Snake", 48, 24, 2))
        elif not died:
            self.say("info", f"{mob} was not there", field, hook=True, pic="field" + field)
        if home:
            self.reset()
        return not home and not died

    def kill(self, name):
        """Go for one boss right now, again and again until it is down, and then stop."""
        n, keeps = 1, D.BOSSES[name].get("keeps")
        while n <= KILL_TRIES:
            t0, since = self.tick(), self.now()
            try:
                self.back_in_game()
                self.set_task(f"Killing {name}", f"Try {n} of {KILL_TRIES}")
                down = self.boss(name, now=True)
            except (Halt, KeyError) as e:
                self.g.release_all()
                down = self.bosses.get(name, -1e9) > since  # only the way home went wrong
                self.stats.add("errors")
                if not down:
                    self.say("warn", f"{name}: the try failed", str(e), hook=True, shot=True)
            except NotReady as e:
                if self.gave_up:
                    raise
                self.lost_game(e)
                continue  # not the fault of this try
            if down:
                self.say("good", f"{name} is down", "Done, so Mirror stopped", hook=True, shot=True)
                return SAID
            n = 1 if keeps and self.tick() - t0 > LONG_TRY else n + 1
            if n <= KILL_TRIES:
                self.say("info", f"Going to {name} again", f"Try {n} of {KILL_TRIES}", hook=True)
        self.say("error", f"{name} was not defeated", f"Stopped after {KILL_TRIES} tries", hook=True, shot=True)
        return SAID

    def boss(self, name, again=0, now=False):
        """Go to a boss, stay out of its way while the bees fight, and pick up what it leaves. True when it is down.
        now: you asked for it with Kill now, which does the trying again itself."""
        b, mine = D.BOSSES[name], self.cfg()["bosses"][name]
        key, in_field = f"boss:{name}", b["field"] in D.FIELDS and not b.get("path")
        half = b.get("half") or (D.FIELDS[b["field"]]["half"] if in_field else (5, 5))
        if b.get("enter"):
            def on_land():
                (x, y), (dx, dy) = self.landing(b["field"])[1] or (0.0, 0.0), b["enter"]
                self.shift(x + dx, y + dy)
                self.w.go_to(*b["wait"])
            self.w.early, self.on_land = b["enter"][0], on_land
            try:
                self.travel("gtf", b["field"])
            finally:
                self.w.early = self.on_land = None
        elif b["field"]:
            self.travel("gtf", b["field"])
        else:
            if not self.at_hive:
                self.reset()
            self.convert()
            self.wait_for_bees()
            self.at_hive, self.place = False, None
            self.say("info", f"Travelling to {name}", b["place"], hook=True)
        if b.get("path"):
            how = self.w.method()
            self.w.play(b["walk"] if how == "walk" and "walk" in b else b["path"], how)
            self.w.anchor()
            self.ai.begin(half)
        else:
            if not b.get("enter"):
                self.w.zoom(5)
                self.settle_at(b["field"], b.get("wait"))  # where it does not come out of the ground right below the player
                self.w.level()
            self.ai.begin(half, field=b["field"])
            self.fence_off(b["field"])
        self.arm_for(name)
        if b.get("stay"):
            self.sprinkle()
        self.set_detail(f"Looking for {name}")
        t0, seen, last, n, first = self.tick(), False, self.tick(), 0, 0
        since, died, safe, asked = self.now(), False, None, -9.0
        self.gap, self.gap_at, self.backed = 25.0, self.w.clock(), 0.0  # tiles to a boss that comes after us, and how far we backed off
        won = lambda: self.bosses.get(name, -1e9) > since
        longest = min(mine["minutes"], b["minutes"] if b["fight"] == "retreat" else 240) * 60
        if now and b.get("keeps"):  # it has so much health that this takes hours
            longest = 24 * 3600
        moved = self.tick()
        if self.cfg()["gather"]["use_dipper"]:
            self.use_tool()
        try:
            died = bool(b.get("path")) and self.fell()  # on the way in
            while not died and self.tick() - t0 < longest and not won():
                if self.at_hive_prompt():  # nothing near a boss offers that: it woke up at the hive
                    died = True
                    break
                line = b["fight"] == "line"
                bars = [] if line else self.s.health_bars()
                before = self.ai.foe.seen if line else 0.0
                far = self.ai.fight() if line else None
                here = self.ai.foe.seen > before or self.w.clock() - before < 0.5 if line else bool(bars)  # a jolt takes a second, and nobody looks during it
                first = first + 1 if here else first
                if here and (first >= 2 or seen):  # one look can be fooled
                    if not seen:
                        self.say("info", f"Fighting {name}", b["place"], hook=True, shot=True)
                    seen, last = True, self.tick()
                    left = self.ai.foe.health if line else min(x[4] for x in bars)
                    self.set_detail(f"Fighting {name}" + (f", {left}% health" if left is not None else "") + (f", {far * 4:.0f} studs away" if far else ""))
                    self.hotbar("attacking", self.tick() - t0)
                    if safe is None and b.get("moves"):  # into the corner its lunges do not reach
                        safe = True
                        self.w.play(b["moves"], "walk")
                        last = self.tick()
                elif line and seen and (self.ai.foe.health or 100) <= 2 and self.w.clock() - self.ai.foe.seen > 1.5:
                    self.bosses[name] = self.now()  # its bar ran out and went: the message only tells later
                    continue
                elif self.tick() - last > (5 if seen and self.ai.foe.falls else 40 if seen and self.ai.foe.stay else 20 if seen else 12):  # it cannot walk away from its wall: the player is no longer in the field
                    break
                if line:
                    before = self.ai.foe.seen
                    self.keep_in_view(self.tick() - last)
                    if seen and self.ai.foe.seen > before:  # found again by looking round
                        last = self.tick()
                elif not self.keep_clear(b["fight"], bars, n, half):
                    self.say("info", f"{name} came too close", "Leaving before it hits")
                    break
                if name in D.AMULETS and self.tick() - asked > 3:  # it can be over before the chat says so
                    asked = self.tick()
                    if self.amulet_asked():
                        self.bosses[name] = self.now()
                if b.get("stay") and self.tick() - moved > 300:  # the game disconnects who does nothing for 20 minutes
                    moved = self.tick()
                    self.w.press("jump")
                n += 1
        finally:
            self.ai.hold([])
            self.ai.foe = self.ai.policy.only = None
            self.g.mouse(False)
        if won():
            self.store.mark(key, self.now())
            if mine["loot"] and b.get("drops", True):  # tokens do not wait, the amulet question does
                self.boss_loot(name, b, half, safe, in_field)
            self.answer_amulet(name)
        elif now:  # the timer stays as it was: it may be there again long after
            self.say("warn" if died or seen else "info", f"{name} won" if died else f"{name} got away" if seen else f"{name} was not there", b["place"], hook=True)
        elif seen and not died and b.get("enter") and again < 3 and not self.stop_flag.is_set():
            self.say("warn", f"Lost sight of {name}", "Going back to it", hook=True)
            self.reset()
            return self.boss(name, again + 1)
        else:  # not there: look again in an hour. Still alive: its health is kept only by some, so come back sooner
            wait = 1800 if seen and b.get("keeps") else 3600
            self.store.mark(key, self.now() - (0 if b.get("hourly") else b["respawn"] * (1 - self.cfg()["general"]["monster_respawn"] / 100) - wait))
            self.say("warn" if died else "info", f"{name} won" if died else f"{name} got away" if seen else f"{name} was not there", b["place"], hook=True)
        down = won()
        self.reset()
        return down

    def arm_for(self, name):
        """What AI Gather needs to know for this fight: the boss to stay away from, and the tokens you chose, best first."""
        b, order = D.BOSSES[name], self.cfg()["bosses"][name]["tokens"]
        self.ai.policy.only = {t: 10 - 8 * i / max(1, len(order) - 1) for i, k in enumerate(order) for t in D.RANKS[k][1].split()}
        self.ai.foe = Foe(name, b.get("near", 8.0), b.get("far", 12.0), D.BAR, b.get("falls", False), b.get("stay", False))

    def keep_in_view(self, gone):
        """Keep the camera on the boss. gone: seconds since it was last seen. The crab never leaves the back wall, so there the
        camera stays as it is."""
        if self.ai.foe.falls:
            return
        if not self.ai.foe.stay and self.ai.face_foe():
            return
        if gone > (8 if self.ai.foe.stay else 1.5) and self.w.clock() - self.ai.last_scan > 4:  # one it stays at needs no watching
            self.ai.foe.at = None  # it is not where it was
            self.ai.scan(lambda: self.w.clock() - self.ai.foe.seen < 0.3)

    def boss_loot(self, name, b, half, safe, in_field):
        """Collect what a boss left, for as long as you set."""
        t0, seconds = self.tick(), self.cfg()["bosses"][name]["loot_seconds"]
        what = {*D.LOOT, "token_link", "triangulate", "target_practice", "tornado"}  # these bring in the rest
        if b["fight"] == "retreat":  # its tokens lie in one line between where it fell and where it came from
            self.set_detail(f"Looting {name}")
            far = min(84.0, self.backed + 30)
            self.w.walk(far, ["forward"])  # over all of it once, then the AI goes for what is left, token links first
            self.w.walk(far / 2, ["back"])
            self.loot(max(5, seconds - (self.tick() - t0)), f"Looting {name}", (far / 2, 3), what)
            return
        if safe and b.get("back"):
            self.w.play(b["back"], "walk")
            self.w.anchor()
        self.loot(max(5, seconds - (self.tick() - t0)), f"Looting {name}", half, what, b["field"] if in_field else None)

    def amulet_asked(self):
        """Where the game asks whether to keep the amulet you wear, or None."""
        w, _ = self.s.size()
        x0, y0 = w // 2 - 250, self.s.offset
        at = find_word(self.g.grab(x0, y0, 500, self.s.size()[1] - y0), HUD["keep"], 14)
        return at and (x0 + at[0], y0 + at[1])

    def answer_amulet(self, name):
        """A boss that left an amulet: keep the old one, take the new one, or wait for the player to choose."""
        if name not in D.AMULETS:
            return
        self.set_detail(f"Checking for an amulet from {name}")
        for _ in range(12):
            if self.amulet_asked():
                break
            self.w.rest(0.5)
        else:
            return
        mine = self.cfg()["bosses"][name]
        if mine["amulet"] == "wait":
            t0, moved = self.tick(), self.tick()
            self.say("info", f"{name} left an amulet", f"Choose in the game. Mirror waits up to {mine['amulet_minutes']} minutes and keeps you connected.", hook=True, shot=True)
            self.set_detail("Waiting for you to choose the amulet")
            while self.amulet_asked():
                if self.tick() - t0 > mine["amulet_minutes"] * 60:
                    self.say("info", "Nobody chose an amulet", "Keeping the old one", hook=True)
                    break
                if self.tick() - moved > 120:  # the game disconnects who does nothing for 20 minutes
                    moved = self.tick()
                    self.w.press("jump")
                self.w.rest(1)
            else:
                return
        elif mine["amulet"] == "take":
            x, y = self.amulet_asked()
            self.say("info", f"{name} left an amulet", "Taking the new one", hook=True, shot=True)
            self.g.click(x + 190, y + 10)
            self.w.rest(0.5)
            self.dialog(True)
            self.w.rest(0.5)
            if not self.amulet_asked():
                return
        self.keep_amulet()

    CLOSING = 3.0  # tiles a second a boss is thought to come closer while it is out of sight

    def keep_clear(self, how, bars, n, half):
        """One small move that keeps a boss away from us. False when it is about to hit and there is nowhere left to go."""
        if how == "retreat":  # it comes straight at us and one touch kills: always keep a good distance, also while it is out of sight
            now = self.w.clock()
            self.gap, self.gap_at = max(2.0, self.gap - self.CLOSING * (now - self.gap_at)), now
            if bars:
                wide = max(x[2] for x in bars)
                seen = FOCAL * self.s.size()[1] * D.BAR / wide - self.w.far * math.cos(math.radians(self.w.tilt))
                self.close = self.close + 1 if seen < 3 and self.backed > 12 else 0
                self.gap = 0.3 * self.gap + 0.7 * max(2.0, seen)
                if self.close >= 4:  # it catches up although we walk: the end of the tunnel
                    self.close = 0
                    return False
            if self.gap < 12:
                step = 1.5 if self.gap < 9 else 0.8
                self.w.walk(step, ["back"])
                self.gap, self.backed = self.gap + step, self.backed + step
            else:
                self.w.rest(0.08)
        else:  # it stands where the lunges end short of it
            self.w.rest(0.25)
        return True

    # menus -------------------------------------------------------------------------
    MENU = {"itemmenu": 30, "questlog": 85}

    def use_tool(self):
        """Hold the mouse down to use the tool. A click on a bee opens its window, so first the mouse goes to the bottom left:
        that is the ground between the player and the camera, where hardly any bee flies."""
        if not self.w.locked:  # with shift lock the game keeps the mouse in the middle, and moving it would turn the camera
            self.g.move(160, self.s.size()[1] - 60)
        self.g.mouse(True)

    def close_bee(self):
        """Close the window of a bee that was clicked by accident. True when there was one."""
        for n in range(3):
            at = self.s.bee_window()
            if not at:
                return n > 0
            locked, held = self.w.locked, self.g.mouse_held
            if held:
                self.g.mouse(False)
            if locked:  # the mouse cannot leave the middle then
                self.w.shift_lock(False)
            self.g.click(*at)
            self.w.rest(0.3)
            if locked:
                self.w.shift_lock(True)
            if held:
                self.use_tool()
        return True

    def menu(self, name):
        """Open one left-side menu, or close them all with None."""
        off = self.s.offset
        self.close_bee()
        for _ in range(4):
            now = self.s.open_menu()
            if now == name:
                return True
            if now == "other":  # opening the inventory closes any other menu
                now = "itemmenu" if name is None else name
            lit = self.s.lit_menu()
            self.g.click(self.MENU[name or now], off + 120)  # the button of the open menu closes it
            self.g.move(450, off + 100)
            for _ in range(8):  # the panel slides in or out
                self.w.rest(0.12)
                if self.s.open_menu() == name:
                    self.w.rest(0.15)
                    return True
            if name and lit != name and self.s.lit_menu() == name:  # its button went on, so it is open. Another click would only close it again
                return True
        return False

    def list_view(self):
        """The item search reads names, so switch the inventory from pictures to its list."""
        for _ in range(3):
            box = self.s.grid_view()
            if not box or not box[0]:
                return True
            self.g.click(box[1], box[2])
            self.g.move(450, self.s.offset + 100)
            self.w.rest(0.5)
        return False

    def open_chat(self):
        """Show the chat window so corruption messages can be read. Only clicks its button, never types."""
        for _ in range(2):
            lit = self.s.chat_icon()
            if lit is None or lit:
                return bool(lit)
            self.g.click(137, self.s.offset + 11)
            self.g.move(450, self.s.offset + 100)
            self.w.rest(0.6)
        return bool(self.s.chat_icon())

    def ready_chat(self):
        c = self.cfg()["corrupt"]
        if c["enabled"] and c["open_chat"] and not self.open_chat():
            self.say("warn", "The chat did not open", "Open it yourself so corrupted fields can be read.")

    def dialog_open(self):
        return self.answers() is not None

    def answers(self):
        """Where Yes and No are when the game asks something, or None. Always both, side by side."""
        w, h = self.s.size()
        x0, y0 = w // 2 - 250, h // 2 - 52
        a = self.g.grab(x0, y0, 500, 150)
        no = find_word(a, HUD["no"])
        yes = no and find_word(a, HUD["yes"])
        if not yes or abs(yes[1] - no[1]) > 8 or not 120 < no[0] - yes[0] < 280:
            return None
        return (x0 + yes[0], y0 + yes[1]), (x0 + no[0], y0 + no[1])

    def dialog(self, yes):
        """Answer a Yes / No box if one is showing, and again while it is still there: a click can get lost."""
        for k in range(4):
            both = self.answers()
            if not both:
                return k > 0
            x, y = both[0 if yes else 1]
            self.g.click(x + 10, y + 7)
            self.g.move(450, self.s.offset + 100)
            self.w.rest(0.4)
        return True

    # planters -----------------------------------------------------------------------
    def read_nectar(self):
        """Refresh nectar levels from the buff bar, when it is not covered by a prompt."""
        if self.s.has_prompt():
            return
        off = self.s.offset
        a = self.g.grab(0, off + 30, 860, 120)
        now = self.now()
        for name, info in D.NECTARS.items():
            v = int(info["color"][1:], 16)
            m = near(a, (v & 255, v >> 8 & 255, v >> 16), 2)
            if m.any():
                col = int(m.sum(axis=0).argmax())
                planters.observe(self.store.state, name, min(100, round(m[:, col].sum() / 38 * 100)), now)

    def bag_top(self):
        """Open the inventory at its beginning, as a list."""
        if not self.menu("itemmenu"):
            raise Halt("The inventory did not open")
        _, h = self.s.size()
        top, before = self.s.offset + 150, None
        self.g.activate()
        for _ in range(8):  # one long turn of the wheel is not enough when there is a lot in it
            self.g.move(30, top + 50)
            self.g.wheel(40)
            self.w.rest(0.3)
            a = self.g.grab(0, top, 306, h - top - 40)
            if same_page(before, a):
                break
            before = a
        if not self.list_view():  # its box is at the very top
            raise Halt("Grid View could not be turned off in the inventory")
        return top, h

    def bag(self, step=3):
        """The inventory from top to bottom, as the text in each part of it: [(text, x, y, width, height)], y from the top of the game."""
        (top, h), prev, same = self.bag_top(), None, 0
        for _ in range(110):
            a = self.g.grab(0, top, 306, h - top - 40)
            same = same + 1 if same_page(prev, a) else 0
            if same > 1:
                return  # the end. Once is not enough, a slow computer can miss a turn of the wheel
            if not same:
                self.bag_view = a, top
                yield [(text, x, y + top, tw, th) for text, x, y, tw, th in self.ocr.read(a)]
            prev = a
            self.g.move(30, top + 50)
            self.g.wheel(-step)
            self.w.rest(0.35)

    def find_item(self, name):
        """Scroll the inventory for an item by its label. Returns its row's y, or None after a second and slower search."""
        want = re.sub(r"[^a-z]", "", name.lower().replace("the ", ""))
        for step in (3, 2):
            for lines in self.bag(step):
                for text, _, y, _, th in lines:
                    if named(want, re.sub(r"[^a-z]", "", text.lower())):
                        self.bag_page = lines
                        return y + th // 2
        return None

    def left_bag(self, name):
        """Whether an item that was on this page of the inventory a moment ago is not there any more. The rest of the page has to be."""
        want = re.sub(r"[^a-z]", "", name.lower().replace("the ", ""))
        clean = lambda lines: {re.sub(r"[^a-z]", "", l[0].lower()) for l in lines} - {""}
        _, h = self.s.size()
        top = self.s.offset + 150
        now, before = clean(self.ocr.read(self.g.grab(0, top, 306, h - top - 40))), clean(self.bag_page)
        return not any(named(want, t) for t in now) and len(now & before) >= max(4, len(before) // 3)

    def to_planter(self, field, most=None):
        """Go to where the planter of this field stands."""
        spot = D.PLANT_SPOTS.get(field)
        most = self.cfg()["general"]["pad_retries"] if most is None else most
        for n in range(most + 1):
            try:
                self.trip("gtf" if spot else "gtp", field, None, False)
                if spot:
                    self.settle_at(field, spot)
            except Halt:
                if self.s.disconnected() or n == most:
                    raise
            for _ in range(4):
                if self.s.on_field():
                    return
                self.w.rest(0.3)
            if n < most:  # a slow computer can lose a part of the way
                self.say("info", f"Missed {field}", f"Going there again ({n + 1} of {most})")
                self.at_hive = False
        raise Halt(f"Did not get to the planter spot in {field}")

    def plant(self, pick):
        if not self.ocr.engine:
            self.skip["planters"] = self.now() + 3600
            raise Interrupted("Planters need Windows text recognition to find items")
        if not self.at_hive:
            self.reset()
        self.read_nectar()
        self.to_planter(pick["field"])
        name = D.PLANTERS[pick["planter"]]["name"]
        self.set_detail(f"Placing {name}")
        y = self.find_item(name)
        if y is None:
            self.menu(None)
            if "id" in pick:
                self.store.set("planters.slots", [[dict(b, missing=b["missing"] or b["id"] == pick["id"]) for b in s] for s in self.cfg()["planters"]["slots"]])
            else:
                self.store.set(f"planters.owned.{pick['planter']}", False)
            self.say("warn", f"{name} is not in your inventory", "Skipped on your track" if "id" in pick else "It was turned off on the Planters tab")
            self.reset()
            return
        w, h = self.s.size()
        stock = planters.STOCK.get(pick["planter"])
        for _ in range(3):  # until it really stands there: a mob, a bubble or a slow moment can spoil it
            for _ in range(4):
                self.g.drag(40, y, w // 2, h // 2)
                self.w.rest(0.6)
                if self.dialog(True):
                    break
            else:
                self.menu(None)
                raise Halt(f"{name} could not be placed")
            self.w.rest(0.8)
            gone = not stock and self.left_bag(name)
            self.menu(None)
            if self.at_hive_prompt():  # it was knocked out in the meantime, and nothing can be planted at the hive
                raise Halt(f"{name} could not be placed")
            if gone or self.wait_prompt(2.5) or stock:  # we stand right next to it, so it offers to be harvested
                break
            y = self.find_item(name)
            if y is None:  # it left the bag, so it does stand there
                self.menu(None)
                break
            self.say("info", f"{name} is still in your inventory", "Placing it again")
        else:
            self.menu(None)
            raise Halt(f"{name} could not be placed")
        gl = self.cfg()["planters"]["glitter_slot"]
        if gl:
            self.g.press(str(gl))
        if stock:
            self.store.set(f"planters.{stock}", max(0, self.cfg()["planters"][stock] - 1))
        planters.record_plant(self.cfg(), self.store.state, pick, self.now())
        if "id" in pick:  # each one of your own plan is planted once
            self.store.set("planters.slots", planters.without(self.cfg()["planters"]["slots"], pick["id"]))
        self.store.save_state()
        self.say("good", f"Planted {name}", f"{pick['field']}. {pick['why']}", hook=True, pic="pot" + pick["planter"])
        self.reset()

    def is_smoking(self):
        """Pale puffs drifting above the planter. Compares a few frames for moving light grey."""
        w, h = self.s.size()
        box = (int(w * 0.36), int(h * 0.12), int(w * 0.28), int(h * 0.36))
        frames = []
        for _ in range(5):
            frames.append(self.g.grab(*box).astype(np.int16))
            self.w.rest(0.18)
        moving = np.max([np.abs(b - a).max(axis=2) for a, b in zip(frames, frames[1:])], axis=0) > 18
        f = frames[-1]
        pale = (f.min(axis=2) > 140) & (f.max(axis=2) - f.min(axis=2) < 28)
        return float((moving & pale).mean()) > 0.035

    def harvest(self, p):
        st, name = self.store.state, D.PLANTERS[p["planter"]]["name"]
        if self.keep_out(p["field"]):
            p["held"] = True
            return
        most = self.cfg()["general"]["pad_retries"]
        for n in range(most + 1):
            self.to_planter(p["field"], None if not n else min(1, most))
            self.set_detail(f"Harvesting {name}")
            if self.wait_prompt(3) or self.search_prompt():
                p.pop("misses", None)
                break
            p["misses"] = p.get("misses", 0) + 1
            self.at_hive = False
            if n < most:
                self.say("info", f"Missed the {name} in {p['field']}", f"Going there again ({n + 1} of {most})")
        else:
            if p["misses"] >= 3:
                st["planters"].remove(p)
                self.store.save_state()
                self.say("warn", f"{name} is gone", f"Nothing was found in {p['field']}, so the slot was freed")
                self.reset()
                return
            raise Missed(f"Could not find the {name} in {p['field']}")
        if self.at_hive_prompt():  # knocked out on the way: this is the hive asking, not the planter
            raise Halt(f"Could not get to the {name} in {p['field']}")
        grown = self.s.planter_progress()
        if grown is not None and grown > 0.95:
            p["smoking"] = p["planter"] in ("Ticket", "Sticker") or self.is_smoking()
        act = planters.smoke_action(self.cfg(), p)
        if act != "harvest":
            p["held"] = True
            self.store.save_state()
            self.say("warn", f"{name} is smoking", f"Left in {p['field']} for you", hook=True, shot=True, pic="pot" + p["planter"])
            if act == "stop":
                raise Stopped()
            self.reset()
            return
        full = p["due"] >= p["ready"]  # else you want it picked up before it is fully grown
        for _ in range(3):
            self.press_e()
            t0 = self.now()
            while self.now() - t0 < 1.5 and not self.dialog_open() and self.s.has_prompt():
                self.w.rest(0.1)
            early = full and grown is not None and grown < 0.98
            if self.dialog(not early) and early:
                left = (p["ready"] - p["planted"]) * (1 - grown)
                p["ready"] = p["due"] = self.now() + max(300, left)
                self.store.save_state()
                self.say("info", f"{name} is {grown:.0%} grown", f"Checking again in {clock(max(300, left))}")
                self.reset()
                return
            self.w.rest(1)
            if not self.s.has_prompt() or not re.search("arves|lanter|grow", self.s.prompt_text(), re.I):  # "Harves he Plas ic Planter", it once read
                break
        else:  # it still offers to be harvested, so it stands there
            raise Halt(f"{name} could not be harvested in {p['field']}")
        share = max(0.0, min(1.0, (self.now() - p["planted"]) / max(1, p["ready"] - p["planted"])))
        nectar = planters.gain(p["planter"], p["field"], D.planter_stats(p["planter"], p["field"])[2] * share)
        planters.record_harvest(st, p, self.now())
        short = name.replace("The ", "").replace(" Planter", "")
        self.stats.add("planters", 1, f"{short} in {p['field']}")
        self.stats.add("nectar", nectar, D.FIELDS[p["field"]]["nectar"])
        st["planters"].remove(p)
        self.store.save_state()
        self.say("good", f"Harvested {name}", f"{p['field']}. {nectar:.0f}% {D.FIELDS[p['field']]['nectar']} nectar" + (f", for {D.BONUS_ITEMS[D.BONUS_WAYS[p['bonus']]['item']]['name']}" if p.get("bonus") in D.BONUS_WAYS else ""), hook=True, pic="pot" + p["planter"])
        if self.cfg()["planters"]["loot"]:
            self.loot(10, "Collecting planter loot")
        self.reset()
        self.read_nectar()

    def search_prompt(self):
        """Small spiral to find a prompt that is just out of reach."""
        hit = self.w.strokes(patterns.build("Spiral", 60, 60, 2), self.s.has_prompt)
        return hit and self.wait_prompt(1)

    # quests -------------------------------------------------------------------------------
    def quest_mob(self, mob):
        """A field where this quest mob should be alive, or None. Best one where a quest wants pollen too, then where most of them live."""
        bonus, live = 1 - self.cfg()["general"]["monster_respawn"] / 100, D.MOBS[mob]["fields"]
        up = [f for f in live if self.ready(f"mob:{mob}:{f}", D.MOBS[mob]["respawn"] * bonus)]
        return max(up, key=lambda f: (self.quest_wants(f), live[f]), default=None)

    def quest_open(self):
        """The unfinished lines of every quest that is being done, as (giver, kind, what)."""
        on = self.cfg()["quests"]
        return [(g, kind, what) for g, st in self.quests.items() if on[g]["enabled"] and st["name"] and not on[g]["skip"].get(st["name"])
                for kind, what, done in st["rows"] if not done]

    def quest_wants(self, field):
        """How many unfinished lines of all quests get pollen from this field."""
        color = D.FIELDS[field]["color"]
        return sum(kind == "collect" and what == field or kind == "color" and what == color or kind == "any" for _, kind, what in self.quest_open())

    def quest_field(self, color, bees):
        """The field for pollen of a colour, or of any kind when color is None: one that another line asks for, if there is one."""
        asked = [w for _, kind, w in self.quest_open() if kind == "collect" and color in (None, D.FIELDS[w]["color"])]
        return max(asked, key=self.quest_wants, default=None)

    def quest_step(self, giver):
        """The next job for this giver as (key, label, function), or None when there is nothing to do right now."""
        info, q, st = D.QUESTS[giver], self.cfg()["quests"][giver], self.quests.get(giver)
        who = info["name"]
        if not st or st["fresh"]:
            return giver, f"Check {who} quest", self.check_quests
        if st["name"] and q["skip"].get(st["name"]):
            return None
        rows = [r for r in st["rows"] if not r[2]]
        if not rows:
            return giver, f"Hand in {who} quest" if st["name"] else f"Get a quest from {who}", lambda: self.visit_giver(giver)
        named = lambda text, fn: (giver, f"{who}: {text}", self._then_check(giver, fn))
        kills = [(what, f) for kind, what, _ in rows if kind == "kill" for f in [self.quest_mob(what)] if f]
        if kills:  # the things that are only possible now and then go first, and of those the ones in a field it needs anyway
            m, f = max(kills, key=lambda k: self.quest_wants(k[1]))
            return named(f"{m} in {f}", lambda: self.quest_hunt(giver, m, f))
        for kind, what, _ in rows:
            if kind == "booster" and self.ready(f"{what}_booster", D.COLLECT[f"{what}_booster"]["cooldown"]):
                return named(f"{what} booster", lambda k=f"{what}_booster": self.collect(k))
            if kind == "feed" and q.get("feed") and self.ready(f"feed:{giver}", 1800):
                return named(f"feed {what}", lambda w=what: self.feed(giver, w))
            if (kind == "ant" or kind == "rage" and q.get("ant_challenge")) and self.ready("ant_challenge", 600):
                return named("Ant Challenge", lambda: self.ant_challenge(q["buy_ant_pass"]))
        color, bees = info.get("color"), self.cfg()["general"]["hive_bees"]

        def order(row):  # what one field gives counts for "any field" as well, so that goes last. And nothing keeps the others waiting for ever
            kind, what, _ = row
            wide = kind == "any" or kind == "petals" and " in " not in what
            return self.quest_tries.get((giver, st["name"], kind, what), 0) // 3, 2 if wide else 1 if kind == "color" else 0, -self.quest_wants(what) if kind == "collect" else 0
        for kind, what, _ in sorted(rows, key=order):
            petals, there = D.petal_row(what, bees) if kind == "petals" else (None, None)
            field = dict(collect=what, petals=there, any=self.quest_field(None, bees) or D.color_field(color or "white", bees), rage=D.color_field("red", bees),
                         color=(self.quest_field(what, bees) or D.color_field(what, bees)) if kind == "color" else None, goo=(what if what in D.FIELDS else D.color_field(what, bees)) if kind == "goo" else None).get(kind)
            if kind == "goo" and not q["gumdrops"]:
                continue
            if field:
                text = {"petals": f"{petals} bloom petals in {field}", "goo": f"goo in {field}", "rage": f"rage tokens in {field}"}.get(kind, f"gather {field}")
                tries = giver, st["name"], kind, what
                return named(text, lambda f=field, k=kind, p=petals, t=tries: (self.quest_tries.update({t: self.quest_tries.get(t, 0) + 1}),
                                                                              self.quest_gather(giver, f, petals=p, goo=k == "goo", need=("rage",) if k == "rage" else ())))
        if self.now() - st["at"] > 900:  # other jobs may have finished it by now
            return giver, f"Check {who} quest", self.check_quests
        return None

    def _then_check(self, giver, fn):
        def go():
            self.quest_read = False
            fn()
            if giver in self.quests and not self.quest_read:  # otherwise it read the log just before it left the field
                self.quests[giver]["fresh"] = True
        return go

    def quest_hunt(self, giver, mob, field):
        """Kill a mob for a quest. When a quest wants pollen from that field as well, stay there for it: that saves a whole trip."""
        kind = next((k for g, k, w in self.quest_open() if g == giver and k == "collect" and w == field), None)
        if not self.hunt(mob, field, home=not kind):
            return
        try:
            self.look_at_quests()
        except Halt:
            pass
        else:
            if not self.quest_wants(field):
                self.quest_read = True
                return self.reset()
        self.quest_gather(giver, field, here=True)

    def look_at_quests(self, only=None):
        """Read the quest log where we stand, and remember what it says about the quests we know. only: just this one, which takes a second."""
        givers = [g for g, st in self.quests.items() if self.cfg()["quests"][g]["enabled"] and st["name"] and only in (None, g)]
        for g, (name, rows) in self.read_quests(givers).items():
            if name == self.quests[g]["name"]:  # one that could not be read keeps what it had
                self.quests[g].update(rows=rows, at=self.now(), fresh=False)

    def quest_gather(self, giver, field, petals=None, goo=False, here=False, need=()):
        """Gather for a quest. Now and then it looks in the quest log, and leaves once this field has nothing more to give."""
        slot = dict(self.cfg()["gather"]["field_defaults"][field], mode="ai")
        color = D.FIELDS[field]["color"]
        mine = lambda: [(i, not done) for i, (kind, what, done) in enumerate(self.quests[giver]["rows"])
                        if kind == "collect" and what == field or kind == "color" and what == color or kind == "any"]
        fill = lambda: sum(self.quest_part.get(giver, [0] * 9)[i] for i, _ in mine())
        seen = [None, 0.0, 0.0]  # the next look, and when and how full it was at the last one

        def look():
            now = self.tick()
            if seen[0] is None:  # just got here
                seen[:] = now + QUEST_LOOK / 2, now, fill()  # it may have been nearly full already
            if now < seen[0]:
                return None
            self.ai.hold([])
            self.g.mouse(False)
            self.set_detail("Looking in the quest log")
            try:
                self.look_at_quests(giver)
                if not any(todo for _, todo in mine()) and self.quest_wants(field):
                    self.look_at_quests()  # another quest wanted this field too: is that still so?
            except Halt:  # the menu did not open: gather on, and try again later
                seen[0] = self.tick() + 180
                return None
            now = self.tick()
            speed = (fill() - seen[2]) / max(1.0, now - seen[1])
            left = sum(todo for _, todo in mine()) - sum(self.quest_part[giver][i] for i, todo in mine() if todo) if giver in self.quest_part else 1
            seen[:] = now + (max(QUEST_LOOK / 2, min(240, left / speed)) if speed > 0 else 2 * QUEST_LOOK), now, fill()  # about when it should be full
            self.quest_read = not self.quest_wants(field)
            return f"The quest has enough from {field}" if self.quest_read else None
        self.gathering_for = giver
        try:
            self.gather(slot, QUEST_MINUTES, f"{D.QUESTS[giver]['name']} quest", stop=self.urgent, petals=petals, goo=goo, here=here, need=need,
                        look=None if petals or goo else look)
        finally:
            self.gathering_for = None

    def read_quests(self, givers):
        """Look through the quest log. Returns {giver: (name, rows)} for the ones it found."""
        if not self.menu("questlog"):
            raise Halt("The quest log did not open")
        _, h = self.s.size()
        top, found, prev, other = self.s.offset + 150, {}, None, {}
        self.unread = {}  # giver -> title of a quest that is there, but of which not every line could be read
        self.g.move(30, top + 50)
        self.w.rest(0.15)
        at_top = False  # the log opens where it was left, which is often right where the quest is
        try:
            for _ in range(41):
                a = self.g.grab(0, top, 306, h - top - 20)
                bottom = prev is not None and np.abs(a[:500].astype(np.int16) - prev[:500]).mean() < 1.5  # it does not scroll any further
                for text, x, y, tw, th in self.ocr.read(a):
                    giver = next((g for g in givers if g not in found and D.QUESTS[g]["name"].split()[0].lower() in text.lower()), None)
                    name = giver and quest_named(text, giver)
                    if not name and not (giver and re.match(rf"\W*{D.QUESTS[giver]['name']}\s*[:;]", text, re.I)):
                        continue
                    part, whole = quest_cards(a, y + th // 2)
                    self.unread.setdefault(giver, name or text.strip())
                    if not whole and not (name and part and bottom):
                        continue  # part of it is cut off: scroll a little further
                    rows = D.QUESTS[giver]["quests"][name] if name else []
                    if len(part) < len(rows):
                        continue
                    rows = [*rows, *[("other", "Something else")] * (len(part) - len(rows))]  # a line we know nothing about still has to be complete
                    out = [(kind, what, p >= 1) for (kind, what), p in zip(rows, part)]
                    if not name:
                        other[giver] = (text.strip(), out), part
                        continue
                    found[giver], self.quest_part[giver] = (name, out), part
                if len(found) == len(givers):
                    break
                if not at_top:
                    at_top = True
                    self.g.move(30, top + 50)
                    self.g.wheel(50)
                    self.w.rest(0.4)
                    continue
                if bottom:
                    break
                prev = a
                self.g.move(30, top + 50)
                self.g.wheel(-2)
                self.w.rest(0.35)
            for g in other.keys() - found.keys():  # a quest that is not in our list
                found[g], self.quest_part[g] = other[g]
            self.unread = {g: t for g, t in self.unread.items() if g not in found}
            return found
        finally:
            self.menu(None)

    def check_quests(self):
        givers = [g for g in D.QUESTS if self.cfg()["quests"][g]["enabled"]]
        if not self.ocr.engine:
            self.skip.update({g: self.now() + 3600 for g in givers})
            raise Interrupted("Quests need Windows text recognition to read the quest log")
        if not self.at_hive:
            self.reset()
        self.convert()
        found = self.read_quests(givers)
        for g in givers:
            old, (name, rows) = self.quests.get(g), found.get(g, (None, []))
            who, handed = D.QUESTS[g]["name"], (old or {}).get("handed")
            if g in self.unread:  # never go there on a guess
                self.quests[g] = dict(name=None, rows=[], at=self.now(), fresh=True, empty=0, handed=handed, refused=(old or {}).get("refused", 0))
                self.skip[g] = self.now() + 300
                self.say("warn", f"Could not read the whole {who} quest", f"{self.unread[g]}. Looking again in 5 minutes", pic=g)
                continue
            self.quests[g] = dict(name=name, rows=rows, at=self.now(), fresh=False, empty=(old or {}).get("empty", 0) if name is None else 0)
            if old and name and old["name"] in (name, None):
                self.quests[g]["refused"] = old.get("refused", 0)
            if handed and name != handed:
                self.stats.add("quests", 1, who)
                self.say("good", f"{who} quest complete", handed, hook=True, pic=g)
            elif handed and all(done for _, _, done in rows):  # it is still in the log, so it was not taken
                n = self.quests[g]["refused"] = (old or {}).get("refused", 0) + 1
                self.quests[g]["fresh"] = True
                wait = min(60, 10 * n)
                self.skip[g] = self.now() + wait * 60
                self.say("warn", f"{who} did not take the quest", f"{name}. Trying again in {wait} minutes", hook=True, pic=g)
            if name and (not old or old["name"] != name):
                self.say("info", f"{D.QUESTS[g]['name']} quest: {name}", "Skipped, as you asked" if self.cfg()["quests"][g]["skip"].get(name) else "", hook=True, pic=g)

    def visit_giver(self, giver):
        who, st = D.QUESTS[giver]["name"], self.quests[giver]
        self.to_pad("gtq", giver, who)
        for _ in range(2):  # first talk hands in, second picks up the next quest
            if not self.wait_prompt(2):
                break
            self.press_e()
            self.w.rest(1.2)
            w, h = self.s.size()
            for _ in range(40):  # click through the dialogue until the prompt returns
                if self.s.has_prompt():
                    break
                self.g.click(w // 2, int(h * 0.76))
                self.w.rest(0.18)
            self.close_bee()  # one that flew by where the dialogue was a moment ago
        if st["name"]:
            st["handed"] = st["name"]  # whether that worked shows in the quest log
        else:
            st["empty"] += 1
            if st["empty"] >= 2:  # talked twice and still no quest we can read: do not stand there all day
                self.skip[giver] = self.now() + 1800
                self.say("warn", f"No {who} quest was found", "Trying again in 30 minutes", hook=True, pic=giver)
                st["empty"] = 0
        st["fresh"] = True
        self.reset()

    def feed(self, giver, food):
        """Give berries to the bee in the middle of the hive, for the quests that ask for it."""
        self.store.mark(f"feed:{giver}", self.now())
        if not self.at_hive:
            self.reset()
        y = self.find_item(food)
        if y is None:
            self.menu(None)
            self.say("warn", f"No {food} to feed", "Skipped for 30 minutes", hook=True, pic=food)
            return
        w, h = self.s.size()
        x0, y0 = int(w * 0.54) - 300, self.s.offset + int(h * 0.46) - 59
        button = lambda: find(self.g.grab(x0, y0, 250, 100), HUD["feed"], 14)
        for n in range(6):
            self.g.drag(40, y, w // 2, int(h * 0.41) - 10 * n)
            self.w.rest(0.7)
            at = button()
            if at:
                break
        else:
            self.menu(None)
            raise Halt(f"{food} could not be given to a bee")
        self.g.click(x0 + at[0] + 140, y0 + at[1] + 5)
        self.w.rest(0.1)
        for k in "100":
            self.g.press(k)
        self.w.rest(0.8)
        self.g.click(x0 + at[0], y0 + at[1])
        self.w.rest(0.5)
        self.menu(None)
        self.say("good", f"Fed 100 {food}", D.QUESTS[giver]["name"] + " quest", hook=True, pic=food)

    def ant_challenge(self, buy=False):
        """Pick up the free Ant Pass, then fight in the Ant Challenge until it is over."""
        self.store.mark("ant_challenge", self.now())
        if self.to_pad("gtc", D.COLLECT["ant_pass"]["route"], "the Ant Pass Dispenser", other=lambda: self.s.cooldown() is not None and "wait") is True:
            self.press_e()
            self.store.mark("ant_pass", self.now())
        self.w.walk(12, ["forward", "right"])
        self.w.walk(4, ["forward"])
        ready = self.wait_prompt(1.5)
        if not ready and buy:
            self.w.walk(6, ["left"])
            self.w.walk(10, ["back", "left"])
            if self.wait_prompt(1.5):
                self.press_e()
                self.say("info", "Bought an Ant Pass", "For 10 tickets", hook=True, pic="ant_pass")
            self.w.walk(10, ["forward", "right"])
            self.w.walk(6, ["right"])
            ready = self.wait_prompt(1.5)
        if not ready:
            self.say("info", "Ant Challenge skipped", "No Ant Pass", hook=True, pic="ant_pass")
            self.store.mark("ant_challenge", self.now() + 3600)
            self.reset()
            return
        self.press_e()
        self.set_detail("Ant Challenge")
        self.say("info", "Ant Challenge started", hook=True, pic="ant_pass")
        spr = next((str(i) for i, b in enumerate(self.cfg()["boost"]["slots"], 1) if b["enabled"] and b["item"] == "Sprinkler"), None)
        if spr:
            self.g.press(spr)
        self.w.walk(9, ["back"])
        self.w.walk(3, ["right", "forward"])
        self.w.walk(1, ["forward"])
        t0 = self.tick()
        self.use_tool()
        try:
            while self.tick() - t0 < 320 and not self.keep_amulet():
                self.w.rest(1)
        finally:
            self.g.mouse(False)
        self.say("good", "Ant Challenge finished", clock(self.tick() - t0), hook=True, pic="ant_pass")
        self.reset()

    def keep_amulet(self):
        """Answer the amulet question by keeping the one you wear."""
        at = self.amulet_asked()
        if not at:
            return False
        self.g.click(at[0] + 20, at[1] + 10)
        self.g.move(450, self.s.offset + 100)
        return True

    # corrupted fields (Glitched Drive quest) ------------------------------------------------
    def farm_corrupt(self, field):
        """Stay for as many minutes as you chose, counted from when it gets there. No look at the buff bar: that icon
        is not read well on every screen, and then it left while the field was still corrupted."""
        c = self.cfg()
        slot = dict(c["gather"]["field_defaults"][field], mode="ai", backpack=100)
        stay, asked, before = c["corrupt"]["stay"] * 60, self.corrupt.get("asked"), self.store.state["dupes"]
        end, looked, died = None, 0.0, False
        self.corrupt_next = None

        def done():
            nonlocal end, looked, died
            now = self.now()
            if end is None:
                end = now + stay
                if self.corrupt:
                    self.corrupt["until"] = end
            if now >= end - 1:
                return f"The {c['corrupt']['stay']} minutes are over"
            if self.corrupt and self.corrupt["field"] != field:  # you asked for another one
                return f"{self.corrupt['field']} is corrupted now"
            if now - looked > 1:
                looked = now
                if self.at_hive_prompt():
                    died = True
                    return "Died and woke up at the hive"
            return "Goal reached" if not asked and self.store.state["dupes"] >= c["corrupt"]["goal"] else None
        for _ in range(4):
            died = False
            self.gather(slot, c["corrupt"]["stay"], "Collecting duped tokens", done, dupes=True)
            if not died or end - self.now() < 40:  # no use in going back for less
                break
            self.say("info", f"Going back to {field}", f"{clock(end - self.now())} left")
        if self.corrupt and self.corrupt["field"] == field:
            self.corrupt, self.corrupt_next = self.corrupt_next, None
        got = self.store.state["dupes"] - before
        self.store.save_state()
        self.say("good", f"Got {got} duped token{'' if got == 1 else 's'} this session", f"In {field}. {self.store.state['dupes']:,} of {c['corrupt']['goal']:,} in total", hook=True, pic="glitched")

    def on_chat(self, lines):
        """Look for corruption announcements and defeated bosses in the game's messages."""
        c, now = self.cfg()["corrupt"], self.now()
        for b in {boss_in(t) for t in lines} - {None}:
            if now - self.bosses.get(b, -1e9) > 300:  # the same message stays readable for a while
                self.stats.add("bosses", 1, b)
                self.say("good", f"Defeated {b}", hook=True)
            self.bosses[b] = now
        if not c["enabled"]:
            return
        for f, text in self.chat.new(lines, self.now()):
            if c["fields"][f] and not (self.corrupt and self.corrupt["field"] == f and self.now() - self.corrupt["at"] < 90):
                new = dict(field=f, at=self.now(), until=self.now() + c["minutes"] * 60)
                if self.corrupt and self.corrupt["field"] != f and self.task == f"Corrupted field: {self.corrupt['field']}":
                    self.corrupt_next = new  # first finish the one it is in
                else:
                    self.corrupt = new
                if c["notify"]:
                    self.say("info", f"{f} is corrupted", text.strip()[:160], hook=True, pic="field" + f)

    # background watcher ----------------------------------------------------------------------
    def _watch(self):
        """Slow checks on their own thread: chat, honey, frozen or black frames, hourly report."""
        last = dict(chat=0, yellow=0, honey=0, rate=0, frame=0)
        prev, still = None, self.now()
        while not self.stop_flag.wait(0.5):
            now, c = self.now(), self.cfg()
            if self.paused or self.recovering:
                still = self.honey_at = now
                continue
            try:
                if not self.trouble and self.s.disconnected():
                    self.trouble = "Disconnected from the game"
                log = self.log.poll()
                if not self.trouble and log.joins != self.joined:
                    self.trouble = MOVED
                elif not self.trouble and log.left and now - log.left > 20:
                    self.trouble = "You are no longer in the game"
                if c["corrupt"]["enabled"] and now - last["yellow"] > 0.9:  # only the announcements: quick enough for every second
                    last["yellow"] = now
                    self.on_chat(self.s.chat(True))
                if now - last["chat"] > 12:
                    last["chat"] = now
                    self.on_chat(self.s.chat())
                if now - last["honey"] > 60:
                    last["honey"] = now
                    v = self.s.honey_total()
                    if v:
                        self.stats.honey_sample(v)
                    self.no_honey(v, now)
                if now - last["rate"] > 20:
                    last["rate"] = now
                    self.stats.rate_sample(*self.s.rates())
                if c["capture"]["frame_check"] and now - last["frame"] > 2:
                    last["frame"] = now
                    f = cv2.resize(self.g.grab(), (160, 90), interpolation=cv2.INTER_AREA).astype(np.int16)
                    if prev is None or np.abs(f - prev).mean() > 0.35:
                        still = now
                    prev = f
                    if now - still > c["capture"]["freeze_seconds"] and self.g.held:
                        self.trouble = "The game froze"
                    elif c["capture"]["black_check"] and f.max() < 12 and now - still > 10:
                        self.trouble = "The game window is black"
                if c["reconnect"]["enabled"] and c["reconnect"]["daily"] and not self.trouble \
                        and time.strftime("%H:%M") == c["reconnect"]["daily_time"] and now - self.store.last("daily") > 3600:
                    self.store.mark("daily", now)
                    self.trouble = "Daily reconnect"
                if now - self.stats.hour_at >= 3600:
                    since, self.stats.hour_at = self.stats.hour_at, now
                    self.report("hourly", "Hourly report", since)
            except NotReady as e:
                if not self.g.hwnd():
                    self.trouble = "Roblox closed"
                else:
                    self.detail = str(e)
            except Exception as e:
                self.stats.write("warn", "Background check failed", f"{type(e).__name__}: {e}")

    def no_honey(self, v, now):
        """The honey always goes up a little while it gathers. When it stands still for long, the player is stuck somewhere."""
        limit = self.cfg()["reconnect"]["stall"] * 60
        if v and v != self.honey_was or self.task in D.BOSSES or self.task == "Waiting":  # a boss can take long, and waiting brings nothing
            self.honey_was, self.honey_at = v or self.honey_was, now
        elif limit and self.honey_was and now - self.honey_at > limit:
            self.honey_at = now
            self.fresh_start(f"No honey came in for {limit // 60} minutes")

    def report(self, kind, title, since=0):
        if not self.cfg()["status"]["webhook"]:
            return
        p = self.stats.public()
        n = p["count"]
        h, pol = self.stats.per_second(since)
        self.hook.send(title, f"Running for {clock(self.now() - p['started'])}", "info", report_image(self.stats, since, title, self.blending.goals()), [
            ("Honey made", human(self.stats.earned(since))), ("Honey per second", human(h)), ("Pollen per second", human(pol)),
            ("Honey per hour", human(p["per_hour"])), ("Total honey", human(p["honey"]) if p["honey"] else "Not read"), ("Quests done", n["quests"]),
            ("Bugs defeated", n["kills"]), ("Bosses defeated", sum(p["parts"].get("bosses", {}).values())), ("Tokens", n["tokens"]), ("Duped tokens", n["dupes"]),
            ("Items collected", n["collected"]), ("Planters", n["planters"]), ("Disconnects", n["disconnects"]),
            *([("Items gained", self.listed(p["items"], 1))] if any(d > 0 for _, d, _ in p["items"]) else []), *([("Items used", self.listed(p["items"], -1))] if any(d < 0 for _, d, _ in p["items"]) else []),
            *([("Blender", ", ".join(f"{k} {v}" for k, v in blended(p, self.blending.goals())))] if n["blended"] or self.blending.goals() else [])], thumb="honey")

    @staticmethod
    def listed(items, way):
        """The items that went up (1) or down (-1), as one line of text."""
        l = [f"{signed(d)} {k}" for k, d, _ in items if d * way > 0]
        return ", ".join(l[:12]) + (f" and {len(l) - 12} more" if len(l) > 12 else "")

    # reconnecting ---------------------------------------------------------------------------
    @staticmethod
    def join_link(server):
        """Roblox link for a private server address, or the public game when blank."""
        m = re.search(r"privateServerLinkCode=([\w-]+)", server, re.I)
        if m:
            return f"roblox://placeID={D.PLACE_ID}&linkcode={m.group(1)}"
        m = re.search(r"share\?code=([\w-]+)&type=Server", server, re.I)
        if m:
            return f"roblox://navigation/share_links?code={m.group(1)}&type=Server"
        return f"roblox://placeID={D.PLACE_ID}"

    def reconnect(self, why):
        r = self.cfg()["reconnect"]
        self.g.release_all()
        self.set_task("Reconnecting", why)
        self.stats.add("disconnects")
        self.say("warn", "Reconnecting", why, hook=True, shot=True)
        if not r["enabled"]:
            self.gave_up = True
            raise NotReady(f"{why}. Automatic reconnect is turned off.")
        t0, n, here = self.now(), 0, why == MOVED
        while True:  # until it is back, however long that takes
            n += 1
            if n > r["max_attempts"]:
                self.say("warn", "Still not back in the game", f"Trying again in 5 minutes. {why}", hook=True)
                self.set_detail("Trying again in 5 minutes")
                self.w.rest(300)
                n = 1
            self.set_detail(f"{why}. Attempt {n}")
            try:
                if not (here and n == 1):
                    self.g.close()
                    self.w.rest(r["delay"])
                    os.startfile(self.join_link(r["private_server"] if n <= 5 or not r["public_fallback"] else ""))
                loaded = self.wait_loaded(90 if here and n == 1 else 240)
                if loaded and self.settle(here and n == 1):
                    for p in self.store.state["planters"]:  # planters pause while offline
                        p["due"] += self.now() - t0
                        p["ready"] += self.now() - t0
                    self.store.mark("wealth_clock", self.now())  # its hour restarts on joining
                    self.say("good", "Back at a hive", f"Took {clock(self.now() - t0)}", hook=True)
                    return
                why_not = "No free hive on this server" if loaded else "The game did not load"
            except Stopped:
                raise
            except Exception as e:  # whatever it is: joining again is the way out
                why_not = str(e) or type(e).__name__
            self.g.release_all()
            self.say("info", "Not back yet", f"{why_not}. Joining again")

    def settle(self, here):
        """In the game again: get a hive. here: it was never closed, so the player can be anywhere and may still have one."""
        self.trouble, self.at_hive, self.place, self.boost = "", False, None, None
        self.log.poll().left = None
        self.joined = self.log.joins
        if here:
            self.w.shift_lock(False)
            self.menu(None)
            self.respawn()
            if self.at_hive_prompt():
                self.reset()
                self.hive_known = self.g.hwnd(), self.joined
                self.ready_chat()
                return True
            self.face_hive()  # the way to every hive starts with the hives in front
        if not self.claim_hive():
            return False
        self.ready_chat()
        return True

    def wait_loaded(self, limit=240):
        t0 = self.now()
        while self.now() - t0 < limit:
            self.w.rest(2)
            try:
                self.g.activate()
                if self.s.disconnected():
                    return False
                if self.s.calibrate():
                    self.w.rest(3)
                    return True
            except NotReady:
                continue
        return False

    def can_claim(self):
        return self.s.prompt() == "claim_hive"

    def try_claim(self, slot):
        for _ in range(4):  # it may have walked on a little past the spot
            self.w.rest(0.2)
            if self.can_claim():
                break
            self.w.walk(1.2, ["right"])
        else:
            return False
        self.g.press("use", 1, 0.1)
        self.w.rest(0.8)
        if self.can_claim():  # someone else was faster, or the key did not come through
            self.g.press("use", 1, 0.1)
            self.w.rest(0.8)
        if self.can_claim():
            return False
        self.store.set("general.hive_slot", slot)
        self.hive_known, self.slot_read, self.w.learn_slot = (self.g.hwnd(), self.joined), None, self.slot_found
        self.no_hive = 0
        self.say("good", "Claimed a hive", f"Slot {slot}")
        if self.at_hive_prompt():  # we stand on our pad already, facing the honeycomb
            self.w.press("zoom_out", 14)
            self.w.anchor()
            self.at_hive, self.up_at = True, self.tick()
        else:
            self.reset()
        return True

    def claim_hive(self):
        """Go to a free hive, and when it is not free after all, walk past the others until one is."""
        how, mine = self.cfg()["reconnect"]["claim_method"], self.cfg()["general"]["hive_slot"]
        targets = [mine] if how == "preferred" else self.free_slots(mine) if how == "detect" else []
        for slot in targets[:1] + [1]:
            if slot in targets:
                for tiles, keys in SLOT_MOVES[slot]:
                    self.w.walk(tiles, keys)
            else:  # to the far right, where slot 1 is
                self.w.walk(4, ["right"])
                self.w.walk(20, ["right", "forward"])
            x0, ends = self.w.x, [(9.2 * (6 - slot) + 2, "left"), (9.2 * 5 + 4, "right")]
            for tiles, way in ends:
                self.w.rest(0.15)
                if self.can_claim() or self.w.walk(tiles, [way], self.can_claim):
                    if self.try_claim(max(1, min(6, slot + round((x0 - self.w.x) / 9.2)))):
                        return True
            self.respawn()
        return False

    def respawn(self, wait=8):
        gap = self.key_gap()
        for k in ("esc", "reset", "enter"):  # a slow computer has to draw the menu before it takes the next key
            self._check()
            self.g.press(k, 1, max(0.06, min(0.2, gap / 4)), gap)
        self.w.rest(wait)

    def key_gap(self):
        """Seconds between the keys of a reset."""
        return min(4.0, self.cfg()["general"]["reset_delay"] / 1000 * self.slow)

    def menu_open(self):
        """Whether the menu of Roblox itself is open, read from its buttons."""
        w, h = self.s.size()
        try:
            text = self.ocr.text(self.g.grab(w // 6, h // 6, w * 2 // 3, h * 2 // 3), 1).lower() if self.ocr.engine else ""
        except NotReady:
            raise
        except Exception:
            return False
        return "want to re" in text or sum(t in text for t in ("resume", "reset character", "respawn", "leave", "settings")) > 1

    def free_slots(self, mine):
        """Slots whose sign is red-tinted (unclaimed), your usual one first."""
        self.w.press("cam_up", 5)
        self.w.press("zoom_in", 5)
        free = []
        for _ in range(4):
            self.w.rest(0.2)
            w, h = self.s.size()
            bw, bh = int(h * 0.8), int(h * 0.1)
            a = self.g.grab(w // 2 - bw // 2, int(h * 0.25), bw, bh).astype(int)
            for i, (fx, fy) in enumerate(zip((0.9013, 0.7007, 0.4954, 0.3046, 0.1021, 0.0561), (0, 0, 0, 0, 0, 0.6985)), 1):
                b, g, r = a[min(bh - 1, int(bh * fy)), min(bw - 1, int(bw * fx))]
                if r > g + 7 and r > b + 7:
                    free.append(i)
            if free:
                break
            self.w.press("cam_right", 4)
        self.w.press("cam_down", 5)
        self.w.press("zoom_out", 5)
        return sorted(free, key=lambda s: s != mine)

    # single tests from the interface -----------------------------------------------------------
    def test(self, kind, name):
        """A callable for start(only=...)."""
        def field_trip():
            g = self.cfg()["gather"]
            self.enter(next((s for s in g["slots"] if s["field"] == name), g["field_defaults"][name]))
        jobs = dict(field=field_trip, collect=lambda: self.collect(name), overlay=self.preview, reset=self.reset, jelly_way=self.blending.learn, blender=self.blending.try_route,
                    machine=lambda: getattr(self.machines, name)(), boss=lambda: self.kill(name))
        return jobs[kind]

    def preview(self):
        t0 = self.now()
        self.set_task("AI preview", "Showing what the AI sees. Nothing is pressed.")
        self.ai.begin((8, 8))
        while self.now() - t0 < 120:
            self.ai.look()
            self.w.rest(pause(self.cfg))
