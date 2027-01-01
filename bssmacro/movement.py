"""Walking by distance, the camera, and playing back travel routes."""
import json
import math
import re
import threading
import time

from . import patterns
from .data import ASSETS, route_name
from .vision import buffed_speed

ROUTES = json.loads((ASSETS / "routes.json").read_text())
TILE = 4.0  # studs per flower tile


REST = 25.0  # degrees the camera looks down after a respawn
ZOOMS = [8.3, 11.3, 13.9] + [15.25] * 8  # tiles from the camera to the player at each zoom setting. The game stops at 3

class Stopped(Exception):
    """The user pressed stop."""


class Interrupted(Exception):
    """The current task should end early. The reason is shown to the user."""


class Halt(Exception):
    """Travel cannot continue: reset and try again."""


class Missed(Halt):
    """It went there as often as it may and never arrived, so there is no use in trying right away again."""


VEC = {"forward": (0, 1), "back": (0, -1), "left": (-1, 0), "right": (1, 0)}


def has_walk(kind, name):
    """True when a route has its own version for walking instead of the cannon."""
    return "'method', '=', 'walk'" in str(ROUTES.get(kind, {}).get(route_name(name)))


class Walker:
    """Turns distances into key holds, tracking position relative to an anchor.

    x is right and y is forward in the frame of the camera when the anchor was set.
    """

    def __init__(self, game, screen, cfg, check=lambda: None):
        self.g, self.s, self.cfg, self.check = game, screen, cfg, check
        self.clock, self.sleep = time.perf_counter, time.sleep
        self.tilt, self.far, self.locked, self.level_at = REST, ZOOMS[5], False, REST  # the camera: degrees down, tiles away, shift lock
        self.landed = (0.0, 0.0)  # where the last trip ended, from which the way home starts
        self.yaw = self.pitch = 0  # camera turns since the anchor: yaw in 45 degree steps
        self.x = self.y = 0.0
        self.speed = float(cfg()["general"]["move_speed"])
        self._speed_at = -1.0
        self.pause = threading.Event()
        self.paused_for = self.counted = 0.0
        self.learn_slot = None  # called with the hive slot, when the next trip should find out which one is ours
        self.use_tool = lambda: game.mouse(True)  # holds the mouse down, which uses the tool
        self.early = None  # how many tiles before its end the next trip stops, with the camera turned for a fight
        self.late = 0.0  # seconds a route is behind, which the next wait makes up for
        self.short = False  # the last hop to the cannon did not work at once: the hive slot may be wrong
        self.at_pad = None  # called while standing at the red cannon, before it is fired
        self.pace = 1.0  # how much further it really gets than the icons say, learned from the edges of the field
        self.fence = None  # (middle x, middle y, half width, half depth) in tiles: no step goes past it. None while travelling
        self.bumps = 0  # walls noticed on trips
        self.fix = 0.0, 0.0, 0.0  # position, and the moment it was last counted
        self._due, self._cut, self._bell, self._guard = None, None, threading.Event(), None

    # speed --------------------------------------------------------------
    def current_speed(self):
        g = self.cfg()["general"]
        base = float(g["move_speed"])
        if self.clock() - self._speed_at > 0.08:
            self.speed = buffed_speed(base, self.s.speed_buffs()) * self.pace
            self._speed_at = self.clock()
        return self.speed

    def wait_if_paused(self):
        """Blocks while paused with all keys released, then restores them."""
        if not self.pause.is_set():
            return
        held, mouse, t0 = list(self.g.held), self.g.mouse_held, self.clock()
        self.g.release_all()
        while self.pause.is_set():
            self.check()
            self.sleep(0.05)
        self.paused_for += self.clock() - t0
        self.g.activate()
        for k in held:
            self.g.down(k)
        if mouse:
            self.use_tool()

    def rest(self, seconds):
        end = self.clock() + seconds
        while True:
            self.check()
            before = self.paused_for
            self.wait_if_paused()
            end += self.paused_for - before
            left = end - self.clock()
            if left <= 0:
                return
            self.sleep(min(left, 0.02) if left > 0.003 else 0)

    # walking ------------------------------------------------------------
    def ahead(self, keys, tiles):
        """Where walking this way would end up."""
        x, y = self.x, self.y
        self._track(keys, tiles)
        out, self.x, self.y = (self.x, self.y), x, y
        return out

    def _track(self, keys, tiles):
        dx = sum(VEC[k][0] for k in keys if k in VEC)
        dy = sum(VEC[k][1] for k in keys if k in VEC)
        n = math.hypot(dx, dy)
        if n:
            a = math.radians(-45 * self.yaw)
            dx, dy = dx / n * tiles, dy / n * tiles
            self.x += dx * math.cos(a) - dy * math.sin(a)
            self.y += dx * math.sin(a) + dy * math.cos(a)

    def settle(self):
        """Count the steps taken since the last count while keys were held, such as during a look at the screen."""
        now, cut = self.clock(), self._cut
        if cut:  # the guard let go of the keys in the meantime
            self._cut = None
            self._track(cut[1], self.speed * max(0.0, cut[0] - self.counted) / TILE)
        elif any(k in VEC for k in self.g.held):
            self._track(self.g.held, self.current_speed() * min(2.0, max(0.0, now - self.counted)) / TILE)
        self.counted = now
        self.fix = self.x, self.y, now

    def peek(self):
        """Where the player is at this very moment: (x, y, camera turn). Changes nothing, so any thread may ask."""
        (x, y, at), a = self.fix, math.radians(-45 * self.yaw)
        held = [VEC[k] for k in tuple(self.g.held) if k in VEC]
        dx, dy = sum(v[0] for v in held), sum(v[1] for v in held)
        n = math.hypot(dx, dy)
        if n and not self._cut:
            far = self.speed * min(1.5, max(0.0, self.clock() - at)) / TILE / n
            x, y = x + (dx * math.cos(a) - dy * math.sin(a)) * far, y + (dx * math.sin(a) + dy * math.cos(a)) * far
        return *self.inside(x, y), self.yaw

    # the fence ------------------------------------------------------------
    def inside(self, x, y):
        """The spot itself, or the nearest one within the fence."""
        if not self.fence:
            return x, y
        cx, cy, w, d = self.fence
        return max(cx - w, min(cx + w, x)), max(cy - d, min(cy + d, y))

    def room(self, keys):
        """How many tiles these keys may still carry the player before the fence."""
        if not self.fence:
            return math.inf
        (x, y), (cx, cy, w, d) = self.ahead(keys, 1.0), self.fence
        out = math.inf
        for u, at, half in ((x - self.x, self.x - cx, w), (y - self.y, self.y - cy, d)):
            if abs(u) > 1e-6:
                out = min(out, max(0.0, half - at if u > 0 else half + at) / abs(u))
        return out

    def arm(self):
        """Tell the guard when the held keys would reach the fence. It lets go of them then, however busy everything else is."""
        due, held = None, [k for k in self.g.held if k in VEC]
        if self.fence and held and self.clock is time.perf_counter:
            far = self.room(held)
            due = None if far == math.inf else self.clock() + far * TILE / max(self.speed, 1) + 0.02
        old, self._due = self._due, due
        if due is not None:
            if not self._guard or not self._guard.is_alive():
                self._guard = threading.Thread(target=self._stand_guard, daemon=True, name="fence")
                self._guard.start()
            if old is None or due < old:
                self._bell.set()

    def _stand_guard(self):
        while True:
            due = self._due
            left = None if due is None else due - time.perf_counter()
            if left is None or left > 0:
                self._bell.wait(left)
                self._bell.clear()
                continue
            with self.g.lock:
                if self._due == due:
                    keys, self._due = [k for k in self.g.held if k in VEC], None
                    try:
                        for k in keys:
                            self.g.up(k)
                    except Exception:  # Roblox was closed. The macro finds that out by itself
                        pass
                    if keys:
                        self._cut = time.perf_counter(), keys

    def dist(self, tiles, until=None):
        """Let already-held keys carry the player for a distance. True if until() ended it."""
        self.check()  # also when there is nothing left to walk
        if self._cut:
            self.settle()
        speed = self.current_speed()
        keys = [k for k in self.g.held if k in VEC]
        if self.fence and keys:
            far = self.room(keys)
            if far < float(tiles):
                tiles = far
                if far < 0.02:  # right at the edge
                    for k in keys:
                        self.g.up(k)
                    self.sleep(0.01)
            self.arm()
        left, t = float(tiles) * TILE, self.clock()
        self.fix = self.x, self.y, t
        done = 0.0
        hit = False
        while left > 0:
            self.check()
            if self.pause.is_set():
                self.wait_if_paused()
                t = self.clock()
            if until and until():
                hit = True
                break
            now_speed = self.current_speed()
            t2, cut = self.clock(), self._cut
            if cut:
                self._cut = None
                done += speed * max(0.0, cut[0] - t)
                t = t2
                break
            if self.fence and now_speed > speed * 1.02:
                self.arm()
            moved = (speed + now_speed) / 2 * (t2 - t)
            speed, t = now_speed, t2
            left -= moved
            done += moved
            eta = left / max(speed, 1)
            if eta > 0.004:
                self.sleep(min(eta - 0.002, 0.012))
        self._track(keys, done / TILE)
        self.counted = t
        self.fix = self.x, self.y, t
        return hit

    def walk(self, tiles, keys, until=None):
        for k in keys:
            self.g.down(k)
        try:
            return self.dist(tiles, until)
        finally:
            for k in keys:
                self.g.up(k)
            self._due = None

    # The glider goes 70 studs a second, whatever the speed of the player. Measured from the jump on: the key for it comes at
    # JUMP, it pulls from OPEN on, the key that folds it works after LAG, and then it takes FALL to the ground.
    GLIDER, JUMP, OPEN, LAG, FALL = 70.0, 0.25, 0.40, 0.10, 0.25
    TURN = 0.15  # seconds it walks that way first. A glider that opens while the player still turns flies a bend

    def run_up(self, keys):
        """Seconds to walk before a jolt that way, so that the player faces where it goes."""
        return 0.0 if {k for k in self.g.held if k in VEC} == set(keys) else self.TURN

    def jolted(self, t, burst, turn=0.0):
        """How many tiles a jolt has covered after t seconds. burst: how long the glider pulls, turn: how long it walks before it."""
        walked, t = self.speed * min(t, turn) / TILE, max(0.0, t - turn)
        fast = max(0.0, min(burst, t - self.OPEN))
        return walked + (self.speed * (min(t, self.OPEN + burst + self.FALL) - fast) + self.GLIDER * fast) / TILE

    def jolt(self, keys, burst):
        """Jump, open the glider, and fold it again at once: a short leap that is quicker than a slow player walks. It cannot be
        steered, so the caller makes sure there is room. It returns when the player stands on the ground again."""
        self.settle()
        turn = self.run_up(keys)
        for k in [k for k in self.g.held if k in VEC and k not in keys]:
            self.g.up(k)
        for k in keys:
            self.g.down(k)
        self._due = None  # the fence counts with walking
        self.sleep(turn)
        t = self.clock()
        for at in (0.0, self.JUMP, self.OPEN + burst - self.LAG):
            self.sleep(max(0.0, at - (self.clock() - t)))
            self.g.press("jump", 1, 0.03, 0.0)
        end = self.OPEN + burst + self.FALL
        self.sleep(max(0.0, end - (self.clock() - t)))
        self._track(keys, self.jolted(turn + end, burst, turn))
        self.counted = self.clock()
        self.fix = self.x, self.y, self.counted
        self.arm()

    def strokes(self, strokes, until=None):
        if self.fence:  # by where each one should end, so that a stroke the fence cut short does not move the rest of the pattern
            x, y, a = self.x, self.y, math.radians(-45 * self.yaw)
            for dx, dy in strokes:
                x, y = x + dx * math.cos(a) - dy * math.sin(a), y + dx * math.sin(a) + dy * math.cos(a)
                if self.go_to(x, y, until):
                    return True
            return False
        return self._strokes(strokes, until)

    def _strokes(self, strokes, until=None):
        for tiles, keys in patterns.to_keys(strokes):
            if self.walk(tiles, keys, until):
                return True
        return False

    def go_to(self, x, y, until=None):
        """Straight line, by dead reckoning, to a point relative to the anchor."""
        x, y = self.inside(x, y)
        dx, dy = x - self.x, y - self.y
        a = math.radians(45 * self.yaw)
        return self._strokes([(dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a))], until)

    def anchor(self):
        self.x = self.y = 0.0
        self.fix = 0.0, 0.0, self.clock()
        self.fence = self._due = None
        self.landed = (0.0, 0.0)
        self.yaw = self.pitch = 0
        self.tilt = self.level_at = REST

    # camera --------------------------------------------------------------
    def press(self, key, times=1):
        delay = 0.03 + self.cfg()["general"]["key_delay"] / 1000
        for _ in range(times):
            self.check()
            self.g.press(key, 1, 0.03, delay)
        if key in ("cam_left", "cam_right"):
            self.yaw = (self.yaw + (times if key == "cam_right" else -times)) % 8
        elif key in ("cam_up", "cam_down"):
            self.pitch += times if key == "cam_up" else -times
            self.tilt = max(-60.0, min(80.0, self.tilt + 15 * (times if key == "cam_up" else -times)))

    def turn(self, steps):
        if steps:
            self.press("cam_right" if steps > 0 else "cam_left", abs(steps))

    def look(self, yaw=0, pitch=0):
        """Return the camera to an absolute angle relative to the anchor."""
        d = (yaw - self.yaw) % 8
        self.turn(d - 8 if d > 4 else d)
        if pitch != self.pitch:
            more = (min(80.0, self.level_at + 15 * pitch) - self.tilt) / 15
            n = math.ceil(more - 0.01) if more > 0 else round(more)
            if n:
                self.press("cam_up" if n > 0 else "cam_down", abs(n))
            self.pitch = pitch

    def level(self, pitch=0):
        """Tilt the camera to a known angle, by way of straight down, which is as far as it goes. pitch: steps above the usual view."""
        self.press("cam_up", 5)
        self.press("cam_down", 3 - min(3, pitch))
        self.pitch, self.level_at = pitch, 35.0

    def zoom(self, level):
        """0 is closest, 10 is furthest. Zooms fully in first so the result is repeatable."""
        self.press("zoom_in", 14)
        self.press("zoom_out", 2 + level)
        self.far = ZOOMS[int(level)]

    def shift_lock(self, on):
        if self.s.shift_lock() != bool(on):
            self.press("shiftlock")
        self.locked = bool(on)

    # routes ----------------------------------------------------------------
    def value(self, v):
        """A route distance: a number, or simple arithmetic with 'hive' (the hive slot)."""
        if isinstance(v, (int, float)):
            return float(v)
        expr = v.replace("hive", str(self.cfg()["general"]["hive_slot"]))
        if not re.fullmatch(r"[\d.+\-*()]+", expr):
            raise ValueError(f"bad distance {v!r}")
        return float(eval(expr, {"__builtins__": {}}))  # digits and + - * ( ) only, checked above

    def method(self, wanted=None):
        g = self.cfg()["general"]
        ok = g["red_cannon"] and g["glider"]
        return "cannon" if ok and (wanted or g["move_method"]) != "walk" else "walk"

    def play(self, ops, method):
        g = self.cfg()["general"]
        try:
            self._play(ops, method, g)
        finally:
            for k in list(self.g.held):
                self.g.up(k)

    def _play(self, ops, method, g):
        for op in ops:
            self.check()
            self.wait_if_paused()
            kind, late = op[0], self.late
            self.late = 0.0
            if kind == "walk":
                self.leg(self.value(op[1]), op[2])
            elif kind == "dist":
                self.dist(self.value(op[1]))
            elif kind in ("down", "press") and op[1] == "use" and self.s.trade():
                pass  # never send a trade request
            elif kind == "down":
                self.g.down(op[1])
                self.late = late
            elif kind == "up":
                self.g.up(op[1])
                self.late = late
            elif kind == "press":
                t0 = self.clock()
                self.press(op[1], op[2])
                over = self.clock() - t0 - op[2] * (0.06 + g["key_delay"] / 1000)
                self.late = min(0.5, late + (over if over > 0.04 else 0.0))
            elif kind == "sleep":  # a flight still ends in the same spot when the computer was busy for a moment
                end = self.clock() + op[1] / 1000 - late
                self.rest(max(0.0, op[1] / 1000 - late))
                over = self.clock() - end
                self.late = min(0.5, over) if over > 0.04 else 0.0
            elif kind == "leap":  # off a high edge, with the glider when there is one
                self.press("jump", 1)
                if g["glider"]:
                    self.rest(0.35)
                    self.press("jump", 1)
            elif kind == "glide":  # low over the ground, this many seconds
                if g["glider"]:
                    self.jolt(op[2], op[1])
                    for k in op[2]:
                        self.g.up(k)
                else:
                    self.walk(self.GLIDER / TILE * op[1], op[2])
            elif kind == "wall":  # on until something stops us, at most this far
                far = self.value(op[1])
                self.dist(far * 0.25)
                self.dist(far * 0.75, self.s.stuck())
            elif kind == "camera":
                self.zoom(5)
                self.level()
            elif kind == "ramp":
                self.walk(5, ["forward"])
                if self.learn_slot:
                    self._ramp_and_slot()
                else:
                    self.walk(9.2 * g["hive_slot"] - 1, ["right"])  # a little more than it takes: the block the cannon stands on stops us
            elif kind == "cannon":
                self.to_cannon()
            elif kind == "hive":
                self._play(op[1].get(str(g["hive_slot"]), op[1].get("default", [])), method, g)
            elif kind == "if":
                have = method if op[1] == "method" else g["hive_bees"]
                yes = {"=": have == op[3], "<": op[2] == "<" and have < op[3], ">": op[2] == ">" and have > op[3],
                       ">=": op[2] == ">=" and have >= op[3], "<=": op[2] == "<=" and have <= op[3]}[op[2]]
                self._play(op[4] if yes else op[5], method, g)
            else:
                raise ValueError(f"unknown route step {kind!r}")

    def leg(self, tiles, keys):
        """One straight piece of a trip. Pushing against a wall gets it nowhere, so as soon as it sees that the world stands
        still it goes on in the next direction."""
        if tiles < 6 or not self.cfg()["general"]["walls"]:
            return self.walk(tiles, keys)
        if self.walk(tiles, keys, self.s.bumped()):
            self.bumps += 1

    def _ramp_and_slot(self):
        """Walk right until the wall next to the cannon. How far that was tells which hive we came from."""
        learn = self.learn_slot
        test, seen = self.s.stuck(), []

        def stop():
            seen.append((self.clock(), self.x))
            return test()
        self.settle()
        x0 = self.x
        for k in ("right",):
            self.g.down(k)
        try:
            hit = False
            for _ in range(62):
                hit = self.dist(1, stop)
                if hit:
                    break
        finally:
            self.g.up("right")
        end = next((x for t, x in reversed(seen) if t < seen[-1][0] - 1.25), self.x) if hit else self.x  # it stood there for a second
        slot = (end - x0 + 4.5) / 9.2
        if hit and 0.6 < slot < 6.4:  # anything else was no walk along the hives
            self.learn_slot = None
            learn(round(slot))

    def uses_cannon(self, kind, name, method=None):
        return self.method(method) == "cannon" and "'cannon']" in str(ROUTES.get(kind, {}).get(route_name(name)))

    def to_cannon(self):
        """From the ramp, hop across to the red cannon and stop on its pad. When that does not work the walk was too short, so it
        goes on to the block the cannon stands on and hops again."""
        self.short = False
        for n in range(3):
            if n:
                self.walk(1.7, ["back"])  # the hop also goes a step forward, and there the sides of the hives are in the way
                self.g.down("right")
                try:
                    stuck = self.s.stuck()
                    self.dist(60, lambda: self.on_cannon() or stuck())
                finally:
                    self.g.up("right")
                if self.on_cannon() and self.settle_on(self.on_cannon, "left"):  # it was on the block already
                    if self.at_pad:
                        self.at_pad()
                    return
            if self.hop_to_cannon(4.0 if n < 2 else 6.0):
                return
        raise Halt("Could not find the red cannon")

    def on_cannon(self):
        return self.s.prompt() == "red_cannon"

    def settle_on(self, there, back):
        """A prompt was seen in passing. Step back until it stays. The game may show it late, so the next rounds wait longer."""
        ahead = "left" if back == "right" else "right"
        for wait, steps, key in ((0.2, 5, back), (0.6, 6, ahead), (0.6, 8, back)):
            for _ in range(steps):
                self.rest(wait)
                if there():
                    self.rest(0.35)  # it may also go away late
                    if there():
                        return True
                self.walk(1.5, [key])
        return False

    def hop_to_cannon(self, seconds):
        self.shift_lock(False)
        self.g.down("right")
        try:
            self.g.down("jump")
            self.rest(0.1)
            self.g.up("jump")
            self.dist(2)
            self.walk(1.5, ["forward"])
            t0, found = self.clock(), False
            again = t0 + 1.0
            while self.clock() - t0 < seconds and not found:
                self.check()
                self.wait_if_paused()
                found = self.on_cannon()
                if not found and self.clock() > again:  # against the block, or on it against the side of the cannon: a jump gets over both
                    self.g.press("jump", 1, 0.1, 0.0)
                    again, self.short = self.clock() + 0.9, True
        finally:
            self.g.up("right")
        if not found or not self.settle_on(self.on_cannon, "left"):
            return False
        if self.at_pad:
            self.at_pad()
        return True

    def route(self, kind, name, method=None):
        ops = ROUTES.get(kind, {}).get(route_name(name))
        if ops is None:
            raise KeyError(f"No route for {kind} {name}")
        self.shift_lock(False)
        if self.early is not None:  # something waits there: stop this many tiles before the end, and turn the camera on the way
            tiles, ops = self.early, list(ops)
            ops[-1] = ["walk", ops[-1][1] - tiles, ops[-1][2]]
            walk = next(i for i, op in enumerate(ops) if op[0] == "walk")
            ops.insert(max((i for i in range(walk) if ops[i] == ["down", "jump"]), default=walk), ["camera"])  # standing on the ground, not in the middle of a jump
        self.play(ops, self.method(method))
        self.anchor()
        if self.early is not None:
            self.tilt = self.level_at = 35.0
