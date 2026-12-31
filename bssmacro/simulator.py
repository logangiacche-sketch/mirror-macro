"""A pretend field for the AI Editor. The real AI Gather plays in it with your settings, on a clock that runs
faster than real time, so a change can be watched and compared without opening the game."""
import math
import random

import numpy as np

from . import data as D
from .config import field_defaults
from .ai import HEAD_UP, DUPE, ASIDE, LAND, RING, Det, Gatherer, line_box, ring, screen, stand, style
from .movement import VEC, Walker

SIZE = (1920, 1080)
RATE = 20000.0  # pollen a second that falls to a bloom next to the player
PETALS = 6.0  # seconds petals lie there
STEP = 0.1  # seconds between the moments that are kept for playing back

# what shows up, for each kind of hive: how many tokens a second, which ones, and the rest
COMMON = "token_link inspire haste focus white_bomb white_boost honey_mark pollen_mark baby_love melody honey treat"
MIX = {
    "mixed": dict(rate=1.5, tokens="red_bomb blue_bomb red_boost blue_boost rage scratch blueberry strawberry fuzz_bombs impale", bubbles=0.4, balloons=2, practice=0),
    "blue": dict(rate=1.6, tokens="blue_boost blue_boost blue_bomb blue_sync blue_pulse inflate inflate summon_frog summon_frog rage red_bomb blueberry", bubbles=4.0, balloons=7, practice=0),
    "red": dict(rate=1.6, tokens="red_boost red_boost red_bomb red_sync red_pulse inferno flame_fuel triangulate mark_surge rage blue_bomb strawberry", bubbles=0, balloons=0, practice=5),
}


class Field:
    """The game: a player who walks, things that appear and go, and a tool that swings where the player faces."""

    def __init__(self, hive, half, speed, seed, blooms=0.06, field="Clover"):
        self.t, self.x, self.y, self.yaw, self.tilt, self.face = 0.0, 0.0, 0.0, 0, 25.0, 0.0
        self.speed, self.half, self.mix, self.rng = speed, half, MIX[hive], random.Random(seed)
        self.held, self.mouse_held, self.locked, self.things, self.seen, self.glance = set(), True, False, [], [], 0.05
        self.log, self.kept, self.next_practice, self.swing = [], 0.0, 4.0, 0.0
        self.got = dict(tokens={}, value=0.0, popped=0, splashed=0, targets=0, full=0, marked=0.0, duped=0, walked=0.0, starred=0)
        self.boosts, self.star, self.stars = 26, 0.0, []  # a Pop Star soon after the start
        self.blooms, self.next_bloom, self.start, self.field = blooms, 1.0 if blooms > 0.1 else 8.0, (0.0, 0.0), field if field in D.BLOOM_POLLEN else "Clover"
        self.empty = {}  # flowers that were just used
        self.got.update(petals=0, fell=0, blooms=0, level=0)
        self.worth = D.hive_tokens(hive)
        for _ in range(self.mix["balloons"]):
            self.add(self.rng.choice(["balloon"] * 4 + ["gold_balloon"]), 1e9)

    # what is in the field -----------------------------------------------------
    def spot(self, edge=0.95, spread=7.0):
        """Somewhere in the field. Bees work around the player and the sprinkler, so that is where most of it appears."""
        r = self.rng
        cx, cy = (self.x, self.y) if r.random() < 0.6 else self.start
        for _ in range(8):
            x, y = r.gauss(cx, spread), r.gauss(cy, spread)
            if abs(x) < self.half[1] * edge and abs(y) < self.half[0] * edge:
                return x, y
        return self.rng.uniform(-self.half[1], self.half[1]) * edge, self.rng.uniform(-self.half[0], self.half[0]) * edge

    def add(self, label, life, at=None, **kw):
        x, y = at or self.spot()
        t = dict(id=len(self.seen), label=label, x=x, y=y, born=self.t, end=self.t + life, how="", vx=0.0, vy=0.0, **kw)
        if "balloon" in label:
            a = self.rng.uniform(0, 6.3)
            t.update(vx=math.cos(a) * 0.25, vy=math.sin(a) * 0.25)
        self.things.append(t)
        self.seen.append(t)
        return t

    def grow(self, level, chain, colour):
        """A bloom somewhere in the field. The ones that follow it until the time in chain are of a higher level."""
        r = self.rng
        self.add("bloom", D.BLOOM_TIME, (r.uniform(-0.9, 0.9) * self.half[1], r.uniform(-0.9, 0.9) * self.half[0]), level=level, chain=chain, colour=colour,
                 leaves=D.bloom_petals(level), turn=D.bloom_turn(self.field), needs=D.bloom_pollen(self.field, level))

    def drop(self, t, how):
        t["end"], t["how"] = self.t, how
        self.things.remove(t)

    def tick(self, dt):
        self.t += dt
        dx, dy = (sum(VEC[k][i] for k in self.held if k in VEC) for i in (0, 1))
        n, turn = math.hypot(dx, dy), -math.pi / 4 * self.yaw
        if n:
            go = self.speed * dt / 4
            wx, wy = (dx * math.cos(turn) - dy * math.sin(turn)) / n, (dx * math.sin(turn) + dy * math.cos(turn)) / n
            self.x, self.y = self.x + wx * go, self.y + wy * go
            self.got["walked"] += go
            if not self.locked:
                self.face = math.atan2(wy, wx)
        if self.locked:
            self.face = turn + math.pi / 2
        r = self.rng
        if r.random() < self.mix["rate"] * dt:
            self.add(r.choice(COMMON.split() + self.mix["tokens"].split() * 2), r.uniform(5, 9), duped=r.random() < 0.05)
        if r.random() < self.mix["bubbles"] * dt:
            near = [t for t in self.things if t["label"] == "gold_balloon"]
            gold = near and r.random() < 0.25
            c = r.choice(near) if gold else None
            self.add("gold_bubble" if gold else "bubble", 4, (c["x"] + r.uniform(-2, 2), c["y"] + r.uniform(-2, 2)) if gold else None)
        if self.mix["practice"] and self.t > self.next_practice:
            self.next_practice = self.t + self.mix["practice"] * r.uniform(0.7, 1.3)
            spots = sorted((self.spot(0.8) for _ in range(3)), key=lambda p: math.hypot(p[0] - self.x, p[1] - self.y))
            for i, p in enumerate(spots):
                self.add("far_target" if i == 2 else "target", 6, p, set=self.next_practice)
        if self.mix["practice"] and r.random() < 0.9 * dt:
            self.add("flame", 4)
        if self.blooms and self.t > self.next_bloom:  # they grow anywhere in the field
            self.next_bloom = self.t + r.expovariate(self.blooms)
            self.grow(1, self.t + 60, r.choice(["blue", "green", "purple", "red"]))
        here = round(self.x), round(self.y)
        fresh = 1.0 if self.t - self.empty.get(here, -9) > 4 else 0.35  # flowers underfoot run empty
        if self.t - self.empty.get(here, -9) > 4 and self.t - self.empty.get("in " + str(here), self.t) > 0.5:
            self.empty[here] = self.t
        self.empty.setdefault("in " + str(here), self.t)
        if here != getattr(self, "was", here):
            self.empty.pop("in " + str(self.was), None)
        self.was = here
        for t in list(self.things):
            if t["how"]:  # something else just took it
                continue
            t["x"], t["y"] = t["x"] + t["vx"] * dt, t["y"] + t["vy"] * dt
            if abs(t["x"]) > self.half[1]:
                t["vx"] = -abs(t["vx"]) if t["x"] > 0 else abs(t["vx"])
            if abs(t["y"]) > self.half[0]:
                t["vy"] = -abs(t["vy"]) if t["y"] > 0 else abs(t["vy"])
            if self.t >= t["end"]:
                self.drop(t, "gone")
                continue
            d, label = math.hypot(t["x"] - self.x, t["y"] - self.y), t["label"]
            if label == "bloom":  # it takes pollen gathered next to it
                t["needs"] -= dt * (d < 4) * RATE * fresh
                if t["needs"] < 0:
                    self.drop(t, "popped")
                    self.got["blooms"] += 1
                    self.got["level"] = max(self.got["level"], t["level"])
                    if self.t < t["chain"]:
                        self.grow(t["level"] + 1, t["chain"], t["colour"])
                    for at in ring((t["x"], t["y"]), t["leaves"], t["turn"]):
                        if abs(at[0]) < self.half[1] + 1.2 and abs(at[1]) < self.half[0] + 1.2:
                            self.got["fell"] += 1
                            self.add("petal", LAND + PETALS, at, start=(t["x"], t["y"]), colour=t["colour"])
            elif label == "petal":
                if d < 1.1 and self.t - t["born"] > LAND:
                    self.drop(t, "took")
                    self.got["petals"] += 1
            elif label == "precise_mark":
                self.got["marked"] += dt * (d < 4.5)
            elif "bubble" in label:
                if d < 1.1:  # walking through one pops it
                    self.pop(t)
            elif label in ("target", "far_target"):
                if d < 1.1:
                    self.drop(t, "hit")
                    self.hit(t)
            elif label in D.TOKENS:
                t["under"] = t.get("under", 0) + dt if d < 1 else 0
                if t["under"] > (1.1 if t.get("duped") else 0):
                    self.drop(t, "took")
                    self.take(t)
        self.swing += dt
        if self.swing > 0.5 and self.mouse_held:  # a wave straight ahead
            self.swing = 0.0
            ux, uy = math.cos(self.face), math.sin(self.face)
            for t in list(self.things):
                ahead, side = (t["x"] - self.x) * ux + (t["y"] - self.y) * uy, (t["x"] - self.x) * -uy + (t["y"] - self.y) * ux
                if -1 < ahead < 14 and abs(side) < 1.6:
                    if "bubble" in t["label"]:
                        self.pop(t)
                    elif "balloon" in t["label"]:
                        self.got["splashed"] += 1
        if self.t >= self.kept:
            self.kept += STEP
            self.log.append([round(self.x, 2), round(self.y, 2), round(math.degrees(self.face)) % 360, -1])

    def pop(self, t):
        self.drop(t, "popped")
        self.got["popped"] += 1
        self.got["starred"] += self.t < self.star

    def pop_star(self):
        return self.t < self.star

    def take(self, t):
        g, k = self.got, t["label"]
        if k.endswith("_boost"):  # every 30th makes a Pop Star of 45 seconds
            self.boosts += 1
            if self.boosts % 30 == 0 and self.mix["bubbles"] >= 1:
                self.star = self.t + 45
                self.stars.append([round(self.t, 1), round(self.star, 1)])
        g["tokens"][k] = g["tokens"].get(k, 0) + 1
        g["value"] += self.worth[k][1] + 1
        g["duped"] += bool(t.get("duped"))
        if k == "token_link":  # it brings in everything else on the ground
            for o in [o for o in self.things if o["label"] in D.TOKENS and not o.get("duped") and o is not t]:
                self.drop(o, "took")
                g["tokens"][o["label"]] = g["tokens"].get(o["label"], 0) + 1
                g["value"] += self.worth[o["label"]][1] + 1

    def hit(self, t):
        self.got["targets"] += 1
        mates = [o for o in self.seen if o.get("set") == t["set"]]
        done = [o for o in mates if o["how"] == "hit"]
        if len(done) == 3:
            self.got["full"] += 1
        if t["label"] == "far_target":
            t["alone"] = len(done) == 1
        elif any(o.get("alone") for o in mates):  # a second one was touched, so no mark after all
            for o in [o for o in self.things if o["label"] == "precise_mark" and o.get("of") == t["set"]]:
                self.drop(o, "gone")
        if t["label"] == "far_target" and len(done) == 1:
            self.add("precise_mark", 20, (t["x"], t["y"]), of=t["set"])
        self.add("focus" if t["how"] == "hit" else "red_boost", 7, (t["x"], t["y"]))

    # the parts of the game and the screen that the AI and the walking use --------
    def clock(self):
        self.t += 1e-4  # looking at the clock takes a moment, so waiting loops always end
        return self.t

    def sleep(self, s):
        self.tick(max(s, 0.002))

    def grab(self, *a, **k):
        return np.empty((SIZE[1], SIZE[0], 0), np.uint8)

    def down(self, k):
        self.held.add(k)

    def up(self, k):
        self.held.discard(k)

    def press(self, k, times=1, hold=0.05, gap=0.05):
        self.yaw = (self.yaw + (k == "cam_right") - (k == "cam_left")) % 8
        self.tilt = max(-60.0, min(80.0, self.tilt + 15 * ((k == "cam_up") - (k == "cam_down"))))
        self.sleep(hold + gap)

    def activate(self):
        pass

    def release_all(self):
        self.held.clear()

    def speed_buffs(self):
        return (0, False, False, False, False, False)

    # what the detector would find -------------------------------------------------
    def detect(self, frame, dupes=True):
        spot = self.x, self.y  # the picture shows where it was, not where it is once that has been read
        self.sleep(self.glance)
        (W, H), a, out, r = SIZE, math.pi / 4 * self.yaw, [], self.rng
        for t in self.things:
            px, py, up = t["x"], t["y"], 3.5 if t.get("duped") else HEAD_UP if t["label"] == "bloom" else 0.0
            if t["label"] == "petal":  # not looked for
                continue
            dx, dy = px - spot[0], py - spot[1]
            side, ahead = dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a)
            p = screen(side - (ASIDE if self.locked else 0), ahead, SIZE, self.tilt, up=up)
            if p is None:
                continue
            x, y, tile = p
            label, big = t["label"], t["label"].split("_")[-1]
            s = tile * dict(balloon=3, bubble=3, target=2.4, mark=1.6, flame=1, bloom=2.2).get(big, DUPE if t.get("duped") else 1)
            y -= s * {"balloon": 1.7, "bubble": 0.4, "target": 0, "bloom": 0, "mark": 0.8}.get(big, 0 if t.get("duped") else 0.45)
            if 0 < x < W and H * 0.09 < y < H * 0.9 and r.random() > 0.06:  # now and then a bee is in front of it
                x, y = x + r.gauss(0, 0.06) * tile, y + r.gauss(0, 0.06) * tile
                out.append(Det(label, 0.9, x, y, s, s, bool(t.get("duped"))))
                if label == "bloom":  # its sign can be read about every second look
                    out[-1].colour = t["colour"]
                    out[-1].sign = ({t["level"]: 2}, round(t["end"] - self.t)) if r.random() < 0.5 else ({}, None)
        return out


def run(cfg, seconds=60, field=None, seed=1, preset=None):
    """Play for a while. cfg() gives the settings, preset the built-in way to play, or None for normal AI Gather.
    Returns what to draw and how well it went."""
    fixed = D.PRESETS.get(preset)
    a = style(cfg, preset)
    hive = a["hive"]
    field = fixed and fixed["field"] or field or next((s["field"] for s in cfg()["gather"]["slots"] if s["enabled"]), "Pine Tree")
    half = [(n / 2 - 1.2) / D.FLOWER for n in D.FLOWERS[field]] if field in D.FLOWERS else D.FIELDS[field]["half"]
    w = Field(hive, half, cfg()["general"]["move_speed"], seed, 0.05, field)
    walk = Walker(w, w, cfg)
    walk.clock, walk.sleep = w.clock, w.sleep

    class Quiet:
        def show(self, *a):
            pass
    said = {}  # what the AI believes: tokens it counted, and the ones it had to try again
    ai, home = Gatherer(w, walk, w, cfg, Quiet(), lambda k, n, name: said.update({k: said.get(k, 0) + n})), (0.0, 0.0)
    facing, kind = (), fixed and fixed["kind"]
    if kind == "corner":
        view = field_defaults(field)
        facing, *home = stand(D.FIELDS[field]["half"], a["away"], {"left": -1, "right": 1}.get(view["camera_dir"], 0) * view["camera_turns"])
    elif kind == "line":
        facing, home = (0,), (0.0, fixed["at"] * D.outline(field)[0][0])
    walk.go_to(*home)
    if facing:
        walk.look(facing[0])
        w.locked = walk.locked = True
    walk.level(D.PRESET_PITCH.get(preset, 0))
    w.start = tuple(home)
    ai.strayed = lambda *a: None  # there is no picture to find the sprinkler in
    ai.begin(half, tuple(home), facing, near=True, preset=preset, box=line_box(fixed, field), field=field)
    flower = a["tokens"]["bloom"]
    if a["mode"] == "honey" and flower["enabled"]:
        ai.base = {"petal": 20} if a["blooms"] else {"bloom": flower["priority"], "petal": flower["priority"] + 1}
    ai.any_colour = a["bloom_colours"] == "all"
    over = lambda: w.t >= seconds
    while not over():
        n, ai.pop = len(w.log), w.pop_star()
        if ai.swap():
            continue
        if ai.should_scan():
            ai.scan(over)
        elif ai.base and ai.pick_petals(over):
            continue
        else:
            if ai.base:
                ai.bloom_step()
            if not ai.step() and not ai.work(over) and not ai.aim() and (w.t - ai.last_found < 1 or not ai.go_home(over)):
                ai.wait()
        goal = ai.target
        if goal:  # the thing in the field it is after
            px, py = goal.at
            k = min((o for o in w.things if o["label"] == goal.label), key=lambda o: math.hypot(o["x"] - px, o["y"] - py), default=None)
            for m in w.log[n:]:
                m[3] = k["id"] if k else -1
    g = w.got
    things = [[t["id"], t["label"], round(t["x"] - t["vx"] * (min(t["end"], w.t) - t["born"]), 2) if not t["vx"] else round(t["x"], 2), round(t["y"], 2), round(t["born"], 1), round(min(t["end"], w.t), 1), t["how"], int(bool(t.get("duped")))]
              for t in w.seen]
    return dict(field=field, half=half, hive=hive, preset=preset, facing=bool(facing), seconds=seconds, step=STEP, path=w.log, things=things, home=[round(v, 2) for v in home],
                said=said, stars=w.stars, score=dict(starred=g["starred"], tokens=sum(g["tokens"].values()), value=round(g["value"]), popped=g["popped"], splashed=g["splashed"], targets=g["targets"], full=g["full"],
                           marked=round(g["marked"]), duped=g["duped"], petals=g["petals"], fell=g["fell"], blooms=g["blooms"], level=g["level"], walked=round(g["walked"] * 4)))
