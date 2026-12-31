"""AI Gather: find tokens on screen, decide which one is worth it, and steer to it.

Detection is one neural net that looks at the whole field at once and gives, for every
token, where it is, how big, what it is and whether it is duped. It finds blooms and their
petals the same way. It is made by tools/train_detector.py and runs on the processor through OpenCV. It learned to ignore
the inventory, the hotbar and messages. Samples you teach in the AI Editor are compared with
what it found, so corrections apply immediately. A custom YOLO model can replace it.
"""
import math
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import data as D
from .data import ASSETS, DUPED, SIGHTS, THINGS, TOKENS
from .edges import Edges

PATCH = 16


def pause(cfg):
    """Seconds from one look at the game to the next. ECO mode looks at most 12 times a second."""
    c = cfg()
    return 1 / (min(12, c["capture"]["fps"]) if c["general"]["eco"] else c["capture"]["fps"])


WORK_H = 720
PLAYER = (0.5, 0.51)  # where the player's feet are, as a fraction of the window
MARK = 4.5  # tiles around a Precise Mark that count as standing in it (18 studs)


ONE = threading.Lock()  # the graphics card driver crashes the whole program when two threads use it at once


class Model:
    """A neural network from a file. It runs on the graphics card when that is possible, which is about eight times faster
    for the large one, and otherwise on the processor. The small ones are quicker on the processor anyway."""

    def __init__(self, path, card=True, threads=None, change=lambda data: data):
        data, self.on, self.x = change(Path(path).read_bytes()), "processor", None
        self.net = self.run = None
        try:
            import onnxruntime as ort
            ort.set_default_logger_severity(4)
            o = ort.SessionOptions()
            o.intra_op_num_threads = threads or max(1, min(4, (os.cpu_count() or 4) // 2))  # the game needs the others
            o.add_session_config_entry("session.intra_op.allow_spinning", "0")  # do not keep them busy between two pictures
            ways = ["CPUExecutionProvider"]
            if card and "DmlExecutionProvider" in ort.get_available_providers():
                ways.insert(0, "DmlExecutionProvider")
                o.enable_mem_pattern, o.execution_mode = False, ort.ExecutionMode.ORT_SEQUENTIAL
            with ONE:
                self.run = ort.InferenceSession(data, o, providers=ways)
            self.on = "graphics card" if self.run.get_providers()[0] == "DmlExecutionProvider" else "processor"
            self.name = self.run.get_inputs()[0].name
        except Exception:  # not installed, or a card that cannot do it
            self.fall_back(data)
        self.data = data

    def fall_back(self, data):
        self.run, self.on = None, "processor"
        self.net = cv2.dnn.readNetFromONNX(np.frombuffer(data, np.uint8))  # bytes: any folder name works

    def __call__(self, x):
        if self.run:
            try:
                with ONE:
                    return self.run.run(None, {self.name: x})[0]
            except Exception:  # the driver restarted, for example
                self.fall_back(self.data)
        self.net.setInput(x)
        return self.net.forward()


# how normal AI Gather plays, whatever the hive. Presets change parts of this. face: it keeps facing what the tool should hit.
# pull: how much balloons and bubbles in front count against tokens, bubbles: worth of walking through one, away: how far into
# the corner, swap: seconds before it looks the other way, smile: worth of a smiley, blooms: from one bloom to the next.
PLAIN = dict(picked=False, face=False, pull=30, bubbles=0, away=90, swap=0, targets="all", marks=False, flames=False, smile=0, blooms=False)


ORDER = {h: {k: dict(enabled=on, priority=pr) for k, (on, pr) in D.hive_tokens(h).items()} for h in D.HIVES}  # what presets go by


def style(cfg, preset=None, loot=True):
    """The AI settings with the token order of the hive laid over them, and what a preset fixes on top of that.
    loot: in loot mode the tokens picked for it take the place of that order, and nothing else is worth a step."""
    a = cfg()["ai"]
    out = {**a, **PLAIN, **a["hives"][a["hive"]]}
    p = D.PRESETS.get(preset)
    if p:
        out.update(p["play"], face=p["kind"] in ("corner", "line"))
        if p["hive"]:
            out.update(hive=p["hive"], tokens=ORDER[p["hive"]])
    elif loot and a["mode"] == "loot":
        last = max(1, len(a["loot"]) - 1)
        out.update(picked=True, tokens={**{k: dict(enabled=False, priority=0.0) for k in out["tokens"]},
                                        **{k: dict(enabled=True, priority=10 - 8 * i / last) for i, k in enumerate(a["loot"])}})
    return out


# The game's camera, measured from the flowers of a real field: 70 degrees from top to bottom, turning around a point just above
# the ground where the player stands. Each press tilts it by 15 degrees, and it stops at 80. One flower is one tile.
FOCAL = 0.5 / math.tan(math.radians(35))
HEAD, FAR, ASIDE = 0.38, 15.25, 0.44  # tiles: height of that point, distance at zoom 5, how far shift lock moves the camera to the right


DUPE = 2.2  # tiles: how wide the black and white ring of a duped token is. It floats ai.dupe_height above the ground


def ground(x, y, size, tilt=35.0, far=FAR, up=0.0):
    """A spot on the ground in the picture -> (right, ahead) of the player in tiles. tilt: degrees the camera looks down.
    up: for something that floats this many tiles above the ground."""
    w, h = size
    t, v = math.radians(tilt), 0.5 - y / h
    high = max(0.5, HEAD + far * math.sin(t) - up)
    z = high / max(FOCAL * math.sin(t) - v * math.cos(t), high / 60)  # at the horizon it would be endless
    return (x - w / 2) / h * z, z * (FOCAL * math.cos(t) + v * math.sin(t)) - far * math.cos(t)


def screen(side, ahead, size, tilt=35.0, far=FAR, up=0.0):
    """The reverse: (x, y, pixels to a tile) of a spot, up tiles above the ground. None when it is behind the camera."""
    w, h = size
    t = math.radians(tilt)
    away, high = ahead + far * math.cos(t), HEAD + far * math.sin(t) - up
    z = away * math.cos(t) + high * math.sin(t)
    if z < 0.5:
        return None
    k = FOCAL * h / z
    return w / 2 + side * k, h / 2 - (away * math.sin(t) - high * math.cos(t)) * k, k


def seen_at(at, camera, size, up=0.0):
    """Where in the picture a spot of the field is: (x, y, pixels to a tile), or None.
    camera: where the player is and which way it looks: x, y, turn, tilt, distance, and tiles moved aside by shift lock."""
    x, y, yaw, tilt, far, aside = camera
    dx, dy, a = at[0] - x, at[1] - y, math.radians(45 * yaw)
    return screen(dx * math.cos(a) - dy * math.sin(a) - aside, dx * math.sin(a) + dy * math.cos(a), size, tilt, far, up)


def saturators(frame, tilt=35.0, far=FAR):
    """Where glowing Supreme Saturators stand: [(right, ahead)] of the player in tiles. The light balls in a field are bigger."""
    if not frame.size:
        return []  # practice without pictures
    k = 720 / frame.shape[0]
    f = cv2.resize(frame, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    size = f.shape[1], f.shape[0]
    on = cv2.inRange(cv2.cvtColor(f, cv2.COLOR_BGR2HSV), (85, 151, 226), (103, 255, 255))
    on[:80] = on[640:] = 0  # not the menus
    _, _, boxes, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(on, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)))
    out = []
    for x, y, w, h, n in boxes[1:]:
        if n < 150 or n < 0.4 * w * h:
            continue
        at = ground(x + w / 2, y + h * 0.86, size, tilt, far)
        p = screen(*at, size, tilt, far)
        if p and math.hypot(*at) < 22 and 0.9 < w / p[2] < 2.8 and 1.1 < h / p[2] < 3:
            out.append(at)
    return out


RING = 3.7  # tiles from a bloom to where its petals land, in an even circle
HEAD_UP = 0.85  # tiles from the ground to the middle of a bloom
LAND, LIE = 1.6, 7.0  # seconds after it popped until petals can be taken, and until they are thought to be gone
SET_FAST = 0.8  # the same for a bloom that is full in no time
SET_OFF = 0.4  # what a petal of a bloom that has not popped yet counts for next to one that has


def ring(centre, count, turn=0.0):
    """Where the petals of a bloom with this many petals land: three are a triangle, six a hexagon, eleven all but a circle."""
    return [(centre[0] + math.cos(turn + i * 2 * math.pi / count) * RING, centre[1] + math.sin(turn + i * 2 * math.pi / count) * RING) for i in range(count)]


def tour(start, items, pace, now, fade=5.0, wide=24, deep=7):
    """The best way through things that lie around: [(spot, from when, until when, worth, seconds it takes there)] -> their
    numbers in order.
    What comes later counts for less, and nothing is walked to that is gone by then."""
    ways = best = [(0.0, start, now, 0.0, ())]
    for _ in range(min(deep, len(items))):
        more = []
        for _, at, t, got, way in ways:
            for i, (spot, ready, until, worth, *stay) in enumerate(items):
                if i in way:
                    continue
                there = max(ready, t + math.dist(at, spot) / pace) + (stay[0] if stay else 0)
                if there > until:
                    continue
                g = got + worth * math.exp(-(there - now) / fade)
                more.append((g / (1 - 0.8 * math.exp(-(there - now) / fade)), spot, there, g, way + (i,)))
        if not more:
            break
        ways = sorted(more, key=lambda w: -w[0])[:wide]
        best = ways
    return list(max(best, key=lambda w: w[3])[4])


# what the leaves of a bloom are worth to a hive: 1 for its own colour, 0 for that of the other one
GOOD = {"blue": {"blue": 1.0, "cyan": 1.0, "red": 0.0}, "red": {"red": 1.0, "blue": 0.0, "cyan": 0.0}}


def bloom_cut(img, x, y, w, h, side=64):
    """The square piece of a picture around a bloom, always equally big."""
    r = max(w, h, 8) * 0.62
    x0, y0 = 0, 0
    if r > side:  # shrinking: soften first
        x0, y0 = max(0, int(x - r - 4)), max(0, int(y - r - 4))
        img = cv2.GaussianBlur(img[y0:int(y + r + 4), x0:int(x + r + 4)], (0, 0), 0.5 * r / side)
    k = side / (2 * r)
    return cv2.warpAffine(img, np.float32([[k, 0, side / 2 - (x - x0) * k], [0, k, side / 2 - (y - y0) * k]]), (side, side),
                          flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


CLOCK = re.compile(r"^\D{0,3}(\d{1,2})\b(?![.,/\d])|\b(\d{1,2})\s+(?:[o0q@]\s*){1,2}\d*\s*/")  # the seconds left, in the circle in front
LEVEL = re.compile(r"[l1i|]\s*[vy]\s*[l1it|]?[\s.'\"]*([0-9]{1,2}|[oilszg])\b")  # "(Lvl 3)" and the ways it gets misread


def sign_levels(text, field=None):
    """The level a sign like "Bloom (Lvl 3) 0 / 26,400" tells: {level: how sure}. How much pollen it takes tells the level as
    well, since that differs from level to level in each field."""
    text, votes = text.lower(), {}
    m = LEVEL.search(text)
    if m:
        n = int(m[1].translate(str.maketrans("oilszg", "011529")))
        if 0 < n <= 20:
            votes[n] = 1
    if field in D.BLOOM_POLLEN:
        numbers = {int(re.sub(r"\D", "", n.replace("o", "0")) or 0) for n in re.findall(r"\d[\do., ]*\d", text[text.rfind("/") + 1:])}
        for n in range(1, 21):
            takes = D.bloom_pollen(field, n)
            if any(abs(v - takes) < 0.006 * takes for v in numbers):  # the sign shows three digits of it
                votes[n] = votes.get(n, 0) + 2
    return votes


class Signs:
    """Reads the sign above a bloom, and what colours its leaves have."""

    def __init__(self, ocr=None):
        self.ocr = ocr

    def read(self, img, d, field=None):
        """(its level as sign_levels tells it, how many seconds it still stays or None)"""
        x0, x1, y0, y1 = (int(max(0, n)) for n in (d.x - 0.6 * d.w - 32, d.x + 0.8 * d.w + 44, d.y - 0.95 * d.w - 50, d.y - 0.2 * d.w - 8))
        if self.ocr is None or not self.ocr.engine or y1 - y0 < 20:
            return {}, None
        thin = cv2.morphologyEx(img[y0:y1, x0:x1].min(axis=2), cv2.MORPH_TOPHAT, np.ones((9, 9), np.uint8))  # only what is thin and white stays
        text = self.ocr.text(cv2.cvtColor(255 - cv2.convertScaleAbs(thin, alpha=1.6), cv2.COLOR_GRAY2BGR), 3)
        m = CLOCK.search(text.lower())
        left = int(m[1] or m[2]) if m else None
        return sign_levels(text, field), left if left and left <= D.BLOOM_TIME else None

    @staticmethod
    def colours(img, d):
        """The colours of its leaves, the most common ones first."""
        cut = cv2.cvtColor(bloom_cut(img, d.x, d.y, d.w, d.h, 32), cv2.COLOR_BGR2HSV)
        k = 16 / (0.62 * max(d.w, d.h, 8))
        far = np.hypot((np.arange(32) - 16) / (d.w * k / 2), (np.arange(32)[:, None] - 16) / (d.h * k / 2))
        h, s, v = cut[(far > 0.5) & (far < 0.95)].astype(int).T
        clear, pale = (s > 150) & (v > 110), (s < 40) & (v > 205)
        n = {c: int((clear & m).sum()) for c, m in dict(red=(h < 7) | (h > 170), yellow=(h >= 7) & (h < 34), green=(h >= 34) & (h < 80) & (v > 175), cyan=(h >= 80) & (h < 102),
                                                        blue=(h >= 102) & (h < 128), purple=(h >= 128) & (h <= 170)).items()}
        n["white"], n["pink"] = int(pale.sum()), int(((h > 145) & (s > 60) & (s <= 150) & (v > 190)).sum())
        return [c for c in sorted(n, key=n.get, reverse=True) if n[c] > 0.2 * max(20, sum(n.values()))]


class Blooms:
    """Follows the blooms in the field, their level and their colours. One that is gone before its time was up has popped."""

    def __init__(self):
        self.known, self.popped = [], []

    def update(self, found, now, visible):
        """found: [(spot, what its sign told, seconds it has left, its colours)]"""
        self.popped = [b for b in self.popped if now - b["at"] < 12]
        for spot, votes, left, colours in found:
            b = self.near(spot)
            if b is None:
                b = dict(spot=spot, votes={}, tries=0, colours={}, looks=0, seen=now, missed=0, born=now, near=0.0, clock=False)
                self.known.append(b)
            k = 0.3 if b["looks"] else 1
            b["spot"] = tuple(o + (n - o) * k for o, n in zip(b["spot"], spot))
            for n, v in (votes or {}).items():
                b["votes"][n] = b["votes"].get(n, 0) + v
            if left and now + left - D.BLOOM_TIME <= b["born"] + 1:  # it stood there before it came into view
                b["born"], b["clock"] = min(b["born"], now + left - D.BLOOM_TIME), True
            for c in colours:
                b["colours"][c] = b["colours"].get(c, 0) + 1
            b["looks"], b["seen"], b["missed"] = b["looks"] + 1, now, 0
        for b in list(self.known):
            gone = now - b["seen"]
            if not gone:
                continue
            b["missed"] += visible(b["spot"])
            if gone > 25:
                self.known.remove(b)
            elif b["missed"] >= 3 and gone > 0.35:
                self.known.remove(b)
                early = b["seen"] - b["born"] < D.BLOOM_TIME - 1.5
                if b["looks"] >= 3 and early and (b["near"] > 0.2 or b["clock"]):
                    self.popped.append({**b, "at": b["seen"] + 0.1})

    def shift(self, x, y):
        """The player was believed to be elsewhere, and so was everything it saw."""
        for b in self.known + self.popped:
            b["spot"] = b["spot"][0] + x, b["spot"][1] + y

    def worth(self, b, hive):
        """0 to 1: how much of it has a colour that helps this hive."""
        good, n = GOOD.get(hive, {}), sum(b["colours"].values())
        return sum(good.get(c, 0.6) * k for c, k in b["colours"].items()) / n if n else 0.6

    @staticmethod
    def level(b):
        """What its sign says. The lowest, until that could be read."""
        return max(b["votes"], key=b["votes"].get) if b["votes"] else 1

    @staticmethod
    def sure(b):
        """No need to read its sign again: twice the same, or it cannot be read."""
        best = sorted(b["votes"].values())[::-1] + [0, 0]
        return best[0] - best[1] >= 3 or b["tries"] >= 25

    def near(self, spot, far=2.2):
        return min((b for b in self.known if math.dist(b["spot"], spot) < far), key=lambda b: math.dist(b["spot"], spot), default=None)


def stand(half, away, yaw):
    """Where a blue hive puts the sprinkler and stands: ((camera turns to switch between), x, y).
    It is the corner at the near left of the usual view of a field. From there it looks straight along the edge, then
    half a turn to the right across the field, so that all bubbles and balloons come in front of the tool."""
    yaw = yaw // 2 * 2 % 8
    fx, fy = {0: (0, 1), 2: (1, 0), 4: (0, -1), 6: (-1, 0)}[yaw]
    k = min(away, 95) / 100
    return (yaw, yaw + 1), (-fx - fy) * half[1] * k, (-fy + fx) * half[0] * k


def line_box(preset, field):
    """The end of a field that a preset of the kind "line" uses: (middle, half-sizes)."""
    if not preset or preset["kind"] != "line":
        return None
    (deep, wide), _ = D.outline(field)
    top = preset["box"] * deep
    return 0.0, (top - deep) / 2, wide, (top + deep) / 2


@dataclass
class Det:
    label: str
    conf: float
    x: float  # centre, in window pixels
    y: float
    w: float
    h: float
    duped: bool = False
    score: float = 0.0
    seen: float = 0.0
    id: int = 0
    wanted: bool = True
    hits: int = 1  # how many looks it has been seen in
    nudge: float = 0.0  # how much closer to the camera to stand than usual, in tiles
    sign: tuple = None  # of a pretend bloom: what its sign tells
    at: tuple = None  # the spot in the field it lies on, in tiles
    gain: float = 0.0  # what it is worth by itself
    was: tuple = None  # where it was thought to lie before this look
    rel: tuple = None  # the same seen from the player: (right, ahead)
    off: tuple = None  # how far from there it was seen in the picture, pixels to a tile, and tiles above the ground. For the overlay
    colour: str = ""  # of a pretend bloom or petal

    def public(self):
        name = THINGS.get(self.label) or TOKENS.get(self.label, (self.label.replace("_", " ").title(),))[0]
        return dict(label=self.label, name=("Duped " if self.duped else "") + name, conf=round(self.conf * 100),
                    x=round(self.x), y=round(self.y), w=round(self.w), h=round(self.h), duped=self.duped,
                    wanted=self.wanted, score=round(self.score, 2), id=self.id, at=self.at, off=self.off)


def features(crops):
    """List of BGR crops -> (n, 768) float array."""
    return np.stack([cv2.resize(c, (PATCH, PATCH), interpolation=cv2.INTER_AREA).astype(np.float32).ravel() / 127.5 - 1
                     for c in crops])


def close_ups(img, dets, side=48, wide=1.3):
    """Each find cut out of the picture as a square, all equally big: (n, 3, side, side)."""
    out = []
    for _, _, x, y, w, h, _ in dets:
        k = 2 * side / (wide * max(w, h, 4))
        m = np.float32([[k, 0, side - 0.5 - (x - 0.5) * k], [0, k, side - 0.5 - (y - 0.5) * k]])
        big = cv2.warpAffine(img, m, (2 * side, 2 * side), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        out.append(cv2.resize(big, (side, side), interpolation=cv2.INTER_AREA).transpose(2, 0, 1))
    return np.stack(out).astype(np.float32)


class Net:
    """The built-in token detector. It looks at rows TOP to TOP + IN_H of a 720 line frame."""
    IN_W, IN_H, TOP, CELL, LINES, THREADS = 1280, 576, 64, 8, 720, None
    LOOKS = 40  # finds that get a close look, the likeliest first. It keeps a crowded field from slowing it down

    def __init__(self, path=ASSETS / "token_detector.onnx"):
        self.net = Model(path, True, self.THREADS, self.resized)
        if self.net(np.zeros((1, 3, self.IN_H, self.IN_W), np.float32)).shape[1] != len(SIGHTS) + 11:
            raise ValueError("This model was trained for another version of Mirror.")
        names = Path(path).with_name("token_names.onnx")  # a second network that looks at each find up close
        self.names = Model(names, False, self.THREADS) if names.exists() else None

    @classmethod
    def resized(cls, data):
        """The same network for a picture of another size. Only the height and width of its input are written in the file."""
        size = lambda h, w: b"".join(b"\x0a\x03\x08" + bytes([n & 127 | 128, n >> 7]) for n in (h, w))
        return data.replace(size(Net.IN_H, Net.IN_W), size(cls.IN_H, cls.IN_W), 1)

    def find(self, img, conf):
        """[(label, confidence, x, y, w, h, duped)] in pixels of a 720 line frame, best first."""
        view, shift = self.view(img)
        return self.check(img, self.read(self.net(view[None].astype(np.float32))[0], shift, self.hunch(conf))[:self.LOOKS], conf)

    @staticmethod
    def hunch(conf):
        """How sure the first network must be to pass a find on: much less than asked for, since the close look decides with it."""
        return max(0.08, (conf / 1.35) ** 2)

    def check(self, img, dets, conf):
        """Name each find by a close look, and drop what turns out to be nothing."""
        if self.names is None or not dets:
            return [d for d in dets if d[1] >= conf]
        return self.renamed(dets, self.names(close_ups(img, dets)).reshape(len(dets), -1), conf)

    @staticmethod
    def renamed(dets, chance, conf):
        out = []
        for d, p in zip(dets, chance):
            names = SIGHTS[len(TOKENS):] if d[0] in THINGS else SIGHTS[:len(TOKENS)]
            q = p[len(TOKENS):-1] if d[0] in THINGS else p[:len(TOKENS)]
            sure = min(0.99, (1.25 if d[0] in THINGS else 1.35) * math.sqrt(d[1] * float(q.max())))  # both have a say
            if sure >= conf:
                out.append((names[int(q.argmax())], sure, *d[2:]))
        return sorted(out, key=lambda d: -d[1])

    @classmethod
    def view(cls, img):
        """(the part of a frame the network sees, how far it is moved sideways)"""
        self, w = cls, img.shape[1]
        view = np.full((self.IN_H, self.IN_W, 3), 90, np.uint8)
        off = (w - self.IN_W) // 2  # wide windows lose their edges, narrow ones get a border
        part = img[self.TOP:self.TOP + self.IN_H, max(0, off):max(0, off) + self.IN_W]
        left = max(0, -off)
        view[:part.shape[0], left:left + part.shape[1]] = part
        return view.transpose(2, 0, 1), max(0, off) - left

    @classmethod
    def read(cls, o, shift, conf):
        """What the network's answer says. It has one layer for tokens and one for everything else, so a bubble does not hide a token."""
        n, m = len(TOKENS), 6 + len(SIGHTS)
        out = []
        for hot, box, which, first in ((o[0], o[1:5], o[6:6 + n], 0), (o[m], o[m + 1:m + 5], o[6 + n:m], n)):
            i, j = np.nonzero((hot >= conf) & (hot >= cv2.dilate(hot, np.ones((3, 3), np.uint8))))
            found = []
            for k in np.argsort(-hot[i, j])[:80]:
                at = i[k], j[k]
                v = box[:, at[0], at[1]]
                x, y = float((at[1] + .5 + v[0]) * cls.CELL) + shift, float((at[0] + .5 + v[1]) * cls.CELL) + cls.TOP
                bw, bh = 32 * math.exp(min(3.0, v[2])), 32 * math.exp(min(3.0, v[3]))
                label = SIGHTS[first + int(which[:, at[0], at[1]].argmax())]
                # the same thing twice, unless a small one is in front of a big one
                if all(abs(x - q[2]) > .5 * max(bw, q[4]) or abs(y - q[3]) > .5 * max(bh, q[5]) or label != q[0] and not 0.5 < bh / q[5] < 2 for q in found):
                    found.append((label, float(hot[at]), x, y, bw, bh, bool(o[5][at] > .5) and not first))
            out += found
        return sorted(out, key=lambda d: -d[1])


class SmallNet(Net):
    """The same network on a picture with three quarters of the lines, for half the work. Small and far tokens are missed more often."""
    IN_W, IN_H, TOP, LINES, THREADS = 960, 448, 48, 540, 2
    LOOKS = 16


class Memory:
    """Samples taught in the AI Editor, matched by nearest neighbour."""

    def __init__(self, folder):
        self.dir = Path(folder)
        self.reload()

    def reload(self):
        xs, self.labels, self.files = [], [], []
        for p in sorted(self.dir.glob("*/*.png")):
            if p.parent.name not in TOKENS and p.parent.name != "background":
                continue
            im = cv2.imread(str(p))
            if im is not None:
                xs.append(im)
                self.labels.append(p.parent.name)
                self.files.append(p)
        self.x = features(xs) if xs else None

    def add(self, label, crop):
        if label not in TOKENS and label != "background":
            raise ValueError("Pick a token from the list.")
        if min(crop.shape[:2]) < 6:
            raise ValueError("Draw a larger box around the token.")
        d = self.dir / label
        d.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(d / f"{time.time_ns()}.png"), crop)
        self.reload()

    def counts(self):
        return {k: self.labels.count(k) for k in sorted(set(self.labels))}

    def forget(self, label):
        for p, lab in zip(self.files, self.labels):
            if lab == label:
                p.unlink(missing_ok=True)
        self.reload()

    def match(self, x, limit=0.30):
        """(label, confidence) or None per row."""
        if self.x is None:
            return [None] * len(x)
        d = np.sqrt(((x[:, None] - self.x[None]) ** 2).mean(axis=2))
        i = d.argmin(axis=1)
        return [(self.labels[j], float(1 - d[n, j])) if d[n, j] < limit else None for n, j in enumerate(i)]


class Onnx:
    """Optional custom YOLOv8/v11 style model through OpenCV."""

    def __init__(self, path, labels, size):
        self.net, self.size = cv2.dnn.readNetFromONNX(path), int(size)
        self.labels = [s.strip() for s in labels.replace("\n", ",").split(",") if s.strip()]
        if not self.labels:
            raise ValueError("Add the model's class names, in order, separated by commas.")

    def detect(self, frame, conf):
        h, w = frame.shape[:2]
        k = self.size / max(h, w)
        canvas = np.full((self.size, self.size, 3), 114, np.uint8)
        small = cv2.resize(frame, (int(w * k), int(h * k)))
        canvas[:small.shape[0], :small.shape[1]] = small
        self.net.setInput(cv2.dnn.blobFromImage(canvas, 1 / 255, swapRB=True))
        o = np.squeeze(self.net.forward())
        if o.ndim != 2:
            raise ValueError("Unsupported model output. Export a YOLO detection model without NMS.")
        o = o.T if o.shape[0] < o.shape[1] else o
        s = o[:, 4:4 + len(self.labels)]
        c, p = s.argmax(1), s.max(1)
        keep = p > conf
        boxes = [[float(x - bw / 2), float(y - bh / 2), float(bw), float(bh)] for x, y, bw, bh in o[keep, :4]]
        out = []
        for i in np.array(cv2.dnn.NMSBoxes(boxes, p[keep].tolist(), conf, 0.45)).ravel():
            x, y, bw, bh = (v / k for v in boxes[i])
            name = self.labels[c[keep][i]]
            dup = name.startswith(DUPED)
            out.append(Det(name[len(DUPED):].strip("_ ") or "unknown" if dup else name, float(p[keep][i]),
                           x + bw / 2, y + bh / 2, bw, bh, dup))
        return out


class Detector:
    def __init__(self, cfg, studio_dir, trained=None):
        self.cfg, self.net, self.memory = cfg, Net(), Memory(studio_dir)
        self.onnx, self._onnx_key, self.error = None, None, ""
        self.trained, self.own, self._own_at = Path(trained) if trained else None, None, None
        self.small = None  # the light one for ECO mode, once it is asked for

    def _net(self):
        """The built-in network, or the one trained on this computer. In ECO mode it looks at a smaller picture."""
        kind = SmallNet if self.cfg()["general"]["eco"] else Net
        at = kind, self.trained.stat().st_mtime_ns if self.trained and self.trained.exists() else 0
        if at != self._own_at:
            self._own_at, self.own = at, None
            try:
                self.own, self.error = kind(self.trained) if at[1] else None, ""
            except Exception as e:
                self.error = f"Your trained model could not be used, so the built-in one is. {str(e).splitlines()[0][:160]}"
        if self.own or kind is Net:
            return self.own or self.net
        self.small = self.small or SmallNet()
        return self.small

    def _custom(self):
        a = self.cfg()["ai"]
        if a["detector"] != "onnx":
            if a["detector"] == "builtin":
                self.error = ""
            return None
        key = (a["onnx_path"], a["onnx_labels"], a["onnx_size"])
        if key != self._onnx_key:
            self._onnx_key, self.onnx = key, None
            try:
                self.onnx = Onnx(*key)
                self.error = ""
            except Exception as e:
                self.error = f"Custom model not loaded, using the built-in one. {str(e).splitlines()[0][:160]}"
        return self.onnx

    def detect(self, frame, dupes=True):
        a = self.cfg()["ai"]
        conf = a["confidence"] / 100
        custom = self._custom()
        if custom:
            return custom.detect(frame, conf)
        H, W = frame.shape[:2]
        net = self._net()
        k = net.LINES / H
        img = cv2.resize(frame, (round(W * k), net.LINES), interpolation=cv2.INTER_AREA) if abs(k - 1) > 0.01 else frame
        found = net.find(img, min(conf, 0.15) if self.memory.x is not None else conf)
        taught = [None] * len(found)
        if self.memory.x is not None and found:
            taught = self.memory.match(features([img[max(0, int(y - h / 2)):int(y + h / 2) + 1, max(0, int(x - w / 2)):int(x + w / 2) + 1]
                                                 for _, _, x, y, w, h, _ in found]))
        out = []
        for (label, c, x, y, w, h, duped), hit in zip(found, taught):
            if y / k < 150 and (x / k < 345 or x / k > W - 170):
                continue  # the menu buttons and the help button
            if hit:
                label, c = hit[0], max(c, hit[1])
            if label not in ("background", "petal") and c >= (max(conf, 0.6) if label in THINGS else conf):  # more shapes look like a petal than like a token
                out.append(Det(label, c, x / k, y / k, w / k, h / k, duped))
        return out


@dataclass
class Tracker:
    """Remembers what lies where. Tokens stay for a moment while they spin edge-on or a bee covers them, and longer
    while they are only out of the picture, such as after the camera turned."""
    keep: float = 0.6
    memory: float = 4.0
    tracks: list = field(default_factory=list)
    next_id: int = 1

    @staticmethod
    def apart(t, d):
        """How far two finds are from being the same thing: below 1 they are."""
        if t.at and d.at:  # by where they lie. Far away that is less exact
            return math.dist(t.at, d.at) / ((1.4 if t.label == d.label else 0.6) + 0.07 * math.hypot(*d.rel))
        return math.hypot(t.x - d.x, t.y - d.y) / (max(110, d.h * 3.5) if t.label == d.label else max(40, d.h * 1.6))

    def update(self, dets, now, visible=lambda at: True):
        free, out, pairs = list(self.tracks), [], {}
        close = sorted((self.apart(t, d), i, j)
                       for i, d in enumerate(dets) for j, t in enumerate(free) if t.duped == d.duped)
        for far, i, j in close:
            if far < 1 and i not in pairs and j not in pairs.values():
                pairs[i] = j
        free = [t for j, t in enumerate(free) if j not in pairs.values()]
        for i, d in enumerate(dets):
            if i in pairs:
                t = self.tracks[pairs[i]]
                d.id, d.hits = t.id, t.hits + 1
                if t.label != d.label and t.conf > d.conf + 0.15:
                    d.label, d.conf = t.label, t.conf * 0.97
                d.was = t.at
                if t.at and d.at and d.label not in THINGS:  # it does not move: the average of all looks is better than one
                    k = 0.5 if math.hypot(*d.rel) < 8 else 0.35
                    d.at = tuple(o + (n - o) * k for o, n in zip(t.at, d.at))
            else:
                d.id = self.next_id
                self.next_id += 1
            d.seen = now
            out.append(d)
        out += [t for t in free if now - t.seen < (self.memory if t.at and t.hits > 1 and not visible(t.at) else self.keep)]
        self.tracks = out
        return out


class Policy:
    """Scores tokens: priority first, then distance, clusters and duped tokens."""

    def __init__(self, cfg):
        self.cfg, self.extra = cfg, {}  # extra: other things worth walking to right now, with their priority
        self.dupes_first = False  # in a corrupted field nothing is worth more than a duped token
        self.only = None  # {token: priority} during a boss fight: nothing else is worth a step
        self.pace, self.trip, self.inside = 7.25, [], lambda d: True  # tiles a second, the tokens of the best trip in order, whether one may be reached
        self.need = frozenset()  # what this trip is for, such as supplies for the blender: always before anything else
        self.preset = None  # the built-in way to play that is used
        self.storm = None  # what a storm the macro itself just started drops: worth more than any other loot until it is over
        self.floor = 0.0  # tokens that bring less than this per second of walking are left for what is in front

    def high(self, d):
        """How many tiles above the ground the middle of it is, for what is placed by its height."""
        return self.cfg()["ai"]["dupe_height"] if d.duped else HEAD_UP if d.label == "bloom" else 0.0

    def foot(self, d):
        """The spot on the ground to stand on for this token."""
        if d.label in ("target", "far_target", "bloom"):  # flat on the ground, or placed by its height
            return d.x, d.y
        if d.label in WEIGHT:  # a balloon hangs on its string, a bubble sits on the ground
            return d.x, d.y + d.h * (1.7 if "balloon" in d.label else 0.4)
        return d.x, d.y + d.h * (0 if d.duped else 0.8 if d.label == "precise_mark" else 0.45)  # a duped one is placed by its height

    def style(self, loot, dupes_only):
        """Loot mode is for normal gathering. Looting a mob has its own list, and in a corrupted field every ability counts."""
        return style(self.cfg, self.preset, not (loot or dupes_only or self.dupes_first))

    def needs(self, d):
        return d.label in self.need and not d.duped

    def wants(self, d, loot=False, dupes_only=False):
        a = self.style(loot, dupes_only)
        if self.needs(d):
            return True
        if self.only is not None and not loot and not dupes_only:
            return not d.duped and d.label in self.only
        if d.label in THINGS:
            return d.label in self.extra
        if d.duped:
            return dupes_only or a["dupes"] and (not a["picked"] or a["tokens"].get(d.label, {}).get("enabled", False))
        if isinstance(loot, (set, frozenset)):  # an exact list, such as the loot groups for mobs
            return d.label in loot
        if loot and d.label == self.storm:
            return True
        t = a["tokens"].get(d.label)
        group = TOKENS.get(d.label, ("", "ability"))[1]
        if not t or not t["enabled"]:
            return False
        return not dupes_only and (not loot or group == "loot")

    def rank(self, dets, size, loot=False, dupes_only=False, blocked=()):
        """The tokens worth walking to, best first. Each is worth the best trip that starts with it: what lies on the way
        counts, and everything counts for less the later it gets there, since tokens disappear and others are quicker."""
        a = self.style(loot, dupes_only)
        good = []
        for d in dets:
            if d.rel is None:
                d.rel = ground(*self.foot(d), size, up=self.high(d))
            far = math.hypot(*d.rel)
            # once can be a flash or a passing bee; sure ones may be chased straight away
            d.wanted = self.wants(d, loot, dupes_only) and d.id not in blocked and (d.hits > 1 or d.conf >= 0.7) \
                and (far < 24 or d.conf >= 0.8) and self.inside(d)
            d.score = 0
            if not d.wanted:
                continue
            pr = self.only.get(d.label, 5) if self.only is not None else self.extra.get(d.label) or (60 if d.label == "smile" and self.dupes_first else a["smile"] * (1.25 if d.duped else 1) if d.label == "smile" and a["smile"] else 30 if d.duped and self.dupes_first else a["dupe_priority"] * 2.5 if d.duped else a["tokens"][d.label]["priority"])
            if pr == 10:  # the very first one, Token Link, brings in all the others
                pr += 8
            if (loot or a["mode"] == "loot" and not a["picked"]) and TOKENS.get(d.label, ("", ""))[1] == "loot":
                pr += 6
            if loot and d.label == self.storm:
                pr = 22
            if loot and d.label == "token_link":  # one of these picks up all the rest
                pr = 24
            if self.needs(d):
                pr = max(pr, 20)
            elif self.floor and not loot and (1 + pr) / (0.5 + far / 8) < self.floor and d.label not in THINGS:
                d.wanted = False
                continue
            d.gain = (1 + pr) * (0.6 + 0.4 * d.conf)
            good.append(d)
        fade = 3.2 / max(0.15, a["distance_weight"] / 50)  # seconds
        need = lambda p, d: 0.12 + math.dist(p, d.rel) / self.pace
        stay = lambda d: 1.1 if d.duped else 0.0
        for d in good:
            d.score = d.gain * math.exp(-(need((0, 0), d) + stay(d)) / fade)
        order = lambda d: (not self.needs(d), -d.score)
        good.sort(key=order)
        near, self.trip = good[:7], []

        def on(p, t, left, deep, last=None):
            if last is not None and last.label == "token_link" and not last.duped:  # it brings in all others at once, wherever they lie
                return sum(d.gain for d in good if d is not last and not d.duped and d.label not in THINGS) * math.exp(-t / fade), ()
            best = (0.0, ())
            for d in left if deep else ():
                t2 = t + need(p, d) + stay(d)
                v = d.gain * math.exp(-t2 / fade)
                more, rest = on(d.rel, t2, [o for o in left if o is not d], deep - 1, d)
                if v + more > best[0]:
                    best = (v + more, (d, *rest))
            return best
        trips = []
        for d in near:
            t = need((0, 0), d) + stay(d)
            more, rest = on(d.rel, t, [o for o in near if o is not d], 3, d)
            trips.append((d.score + more, (d, *rest)))
        for v, trip in trips:
            trip[0].score = v
        good.sort(key=order)
        if good:
            self.trip = next((list(trip) for _, trip in trips if trip[0] is good[0]), [good[0]])
            if self.needs(good[0]):  # and then straight on to the next one of those
                self.trip = [d for d in self.trip if self.needs(d)]
        return good


WAYS = [["right"], ["forward", "right"], ["forward"], ["forward", "left"], ["left"], ["back", "left"], ["back"], ["back", "right"]]


def steer(dx, dy, dead, tilt=1.6):
    """Screen offset -> movement keys. Vertical distance looks shorter because of the camera tilt."""
    dy *= tilt
    if math.hypot(dx, dy) < dead:
        return []
    a = math.degrees(math.atan2(-dy, dx)) % 360
    return WAYS[int((a + 22.5) // 45) % 8]


WEIGHT = {"balloon": 1.5, "gold_balloon": 2.5, "bubble": 1.0, "gold_bubble": 2.0}


def lane(dets, width=1.6):
    """The best sideways step to have balloons and bubbles straight ahead: (tiles, what it is worth per second)."""
    spots = []
    for d in dets:
        if d.label in WEIGHT and d.rel:
            x, ahead = d.rel
            if ahead > -1:
                spots.append((x, WEIGHT[d.label] * (1 if ahead < 14 else 0.5)))
    best = (0.0, 0.0, 0.0)
    for c in [0.0] + [s[0] for s in spots]:
        value = sum(k for x, k in spots if abs(x - c) < width)
        rate = value / (0.4 + abs(c) / 8)  # per second, counting the time to get there
        if rate > best[2] + 0.01:
            best = (c, value, rate)
    return best[0], best[2]


class Practice:
    """What to do with Precise Bee's targets. Running over all three collects every token and adds Precision.
    Only the purple one, the farthest, leaves a Precise Mark that boosts critical hits while you stand in it."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.plan, self.seen, self.hits, self.full = None, -1e9, set(), -1e9

    def update(self, dets, size, how, now):
        """Returns "all", "purple" or None while no targets are out."""
        out = [d for d in dets if d.label in ("target", "far_target") and now - d.seen < 0.3]
        if out:
            if self.plan is None:
                marks = sum(d.label == "precise_mark" for d in dets)
                # Precision runs out a minute after the last full set, so keep that going first and fill up on marks in between
                self.plan = how if how != "smart" else "purple" if marks < 3 and now - self.full < 38 else "all"
                self.hits = set()
            self.seen = now
        elif self.plan and now - self.seen > 1.5:
            if len(self.hits) >= 3:
                self.full = now
            self.plan = None
        return self.plan


class Pickups:
    """Looks back at every token it walked over. Gone: it was picked up. Still there: walk over it again and aim a little
    differently. Still there after three tries: it is not a token, or out of reach, so that spot is left alone for a while."""
    NUDGE = (0.0, 0.6, -0.5)  # where to stand on each try, in tiles closer to the camera
    FADE, NEAR, REST = 0.6, 1.1, 40  # seconds a picked up token takes to disappear, tiles that count as the same spot, seconds to ignore it

    def __init__(self):
        self.reset()

    def reset(self):
        self.wait, self.tries, self.done, self.low = [], [], [], {False: 0.0, True: 0.0}  # low: the correction that turned out to work

    @staticmethod
    def counts(d):
        return d.label not in THINGS

    def tried(self, d, at):
        return next((t for t in self.tries if t["like"] == (d.label, d.duped) and math.dist(t["at"], at) < self.NEAR), None)

    def aim(self, d, at, now):
        """Sets where to stand for this token. Returns False while it should be left alone."""
        t = self.tried(d, at)
        n = t["n"] if t else 0
        d.nudge = self.low[d.duped] + (self.NUDGE[n] if n < 3 else 0)
        return n < 3 and not any(not w["by"] and w["like"] == (d.label, d.duped) and math.dist(w["at"], at) < self.NEAR for w in self.wait)

    def over(self, d, at, now, by=False):
        """It just walked over this one: check that it stays gone. by: it was only on the way to something else."""
        self.done = [q for q in self.done if now - q["t"] < 3]
        if not any(w["like"] == (d.label, d.duped) and math.dist(w["at"], at) < self.NEAR * 1.3 for w in self.wait + self.done):
            self.wait.append(dict(like=(d.label, d.duped), at=at, t=now, gone=0, there=0, det=d, by=by))

    def missed(self, d, at, now):
        """It is still there. Returns how often that happened now."""
        t = self.tried(d, at)
        if t is None:
            t = dict(like=(d.label, d.duped), at=at, n=0)
            self.tries.append(t)
        t["n"], t["until"] = t["n"] + 1, now + self.REST
        return t["n"]

    def check(self, seen, now, visible=lambda at: True):
        """seen: [(token, spot)] of this very look. visible: whether a spot is in the picture. Returns (picked up, missed)."""
        self.tries = [t for t in self.tries if t["until"] > now]
        got, missed, left = [], [], []
        for w in self.wait:
            here = any((d.label, d.duped) == w["like"] and math.dist(at, w["at"]) < self.NEAR for d, at in seen)
            if not here and not visible(w["at"]):  # out of sight says nothing
                if now - w["t"] < 4:
                    left.append(w)
                continue
            w["gone"] = 0 if here else w["gone"] + 1
            w["there"] += here and now - w["t"] > self.FADE
            if w["there"] and w["by"]:
                continue  # it did not pass closely enough, which does not matter
            if w["there"] >= 2:
                self.missed(w["det"], w["at"], now)
                missed.append(w["det"])
            elif w["gone"] >= 2 and now - w["t"] > self.FADE:
                t = self.tried(w["det"], w["at"])
                if t:  # it worked with another aim, so start there from now on
                    dup = w["det"].duped
                    self.low[dup] = max(-0.5, min(0.7, self.low[dup] + 0.5 * self.NUDGE[min(t["n"], 2)]))
                    self.tries.remove(t)
                got.append(w["det"])
                self.done.append(w)  # what is left of it in memory must not count again
            else:
                left.append(w)
        self.wait = left
        return got, missed


POP = 3.0  # how much more bubbles are worth during a Pop Star


CIRCLE = 5.6  # tiles from the middle to the edge of the red circle that shows where a coconut lands


def circles(frame, tilt=35.0, far=FAR):
    """The red circles on the ground: [(right, ahead, tiles to the edge)] from the player."""
    H, W = frame.shape[:2]
    w, h = 480, round(480 * H / W)
    b, g, r = cv2.split(cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA).astype(np.int16))
    m = ((r > 170) & (r - g > 55) & (r - b > 60) & (g - b < 70)).astype(np.uint8)
    m[:round(h * 0.1)] = m[round(h * 0.9):] = m[round(h * 0.3):round(h * 0.7), round(w * 0.85):] = 0  # the game's own signs
    side, rows = round(w * 0.03), slice(round(h * 0.45), round(h * 0.85))
    hurt = min(float((r - g)[rows, :side].mean()), float((r - g)[rows, -side:].mean())) > 25  # then the edges of the screen flash red
    k, out, raw = np.ones((9, 9), np.uint8), [], m
    m = cv2.morphologyEx(cv2.morphologyEx(m, cv2.MORPH_CLOSE, k), cv2.MORPH_OPEN, k)
    for c in cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]:
        if cv2.contourArea(c) < 0.004 * w * h or hurt and (c[:, 0, 0].min() < side or c[:, 0, 0].max() > w - side):
            continue
        p = np.array([ground(x * W / w, y * H / h, (W, H), tilt, far) for x, y in c[:, 0]], np.float32)
        (x, y), size = cv2.minEnclosingCircle(p)
        if size < 4 or math.hypot(x, y) > 25:
            continue
        x0, y0, cw, ch = cv2.boundingRect(c)
        inside = cv2.drawContours(np.zeros((ch, cw), np.uint8), [c], -1, 1, -1, offset=(-x0, -y0)) > 0
        if raw[y0:y0 + ch, x0:x0 + cw][inside].mean() < 0.4:  # red numbers and tokens close together, no solid red
            continue
        spots = [(x, y)]
        if size > 1.4 * CIRCLE:  # two that touch
            spots = cv2.kmeans(p, 2, None, (3, 20, 0.1), 3, cv2.KMEANS_PP_CENTERS)[2]
        out += [(float(x), float(y), CIRCLE) for x, y in spots]
    return out


class Foe:
    """A boss in the field: where it is, and how close it may come. It is seen by its body or by its health bar."""

    def __init__(self, name, near, far, bar, falls=False, stay=False):
        self.stay = stay  # whether the player keeps to its place in the middle, since the bees reach the boss from there
        self.run_from, self.stood = -9.0, 0.0  # when its last run began, and where the player stood then
        self.aim = 0.0  # how far right it strikes: where the player stood when it began to run
        self.goal, self.left_at = None, -9.0  # how far right the player goes in this round of claws, and which run of the boss that was decided for
        self.path, self.walks_at, self.runs_at, self.pull = [], -9.0, -9.0, 0  # where it was in the last moments: (when, how far right), when it last walked and last ran, and to which side
        self.looked, self.way, self.way_at = 0.0, None, -9.0  # when it was last looked at, and the last way out of the circles
        self.still = False  # whether the run it is on is the one that the player has already left for
        self.doubt = None  # when it rained before, while only one look has shown a circle
        self.level = 0.0, 0.0  # how far ahead it last stood still, and since when
        self.depth, self.wall = [], None  # how far ahead its last looks showed it, and how far that is as a rule
        self.pin = None  # where it stood when the player began to glide
        self.rain_from = self.rained_at = -9.0  # when the coconuts of this phase began, and when they last kept it from striking
        self.rain_at = -9.0  # when a new circle last showed. It goes back to its claws before the last coconut is down
        self.falls, self.red = falls, []  # whether it lets things fall, and the circles where they land: (x, y, size, when seen)
        self.name, self.label = name.lower(), name.lower().replace(" ", "_")
        self.near, self.far, self.bar = near, far, bar  # tiles: never closer, never further, and how wide its health bar is
        self.odd = 0  # looks in a row that found it somewhere else
        self.at, self.seen, self.health, self.away = None, -9.0, None, True  # away: which way along the line to it we walk

    def agrees(self, dy, now):
        """Whether the player can really stand this much further ahead: the crab never leaves the back wall, so it tells."""
        if self.wall is None or not self.at or now - self.seen > 1 or abs(dy) < 0.5:
            return True
        return abs(self.at[1] + dy - self.wall) < abs(self.at[1] - self.wall) + 0.5

    def runs(self, now, me):
        """Notice when the crab begins to run: it leaves the place where it stood. It also sways, and its label jumps, by a tile or so."""
        self.path = [p for p in self.path if now - p[0] < 1.5] + [(now, self.at[0], me)]
        if any(now - p[0] < 0.9 and abs(self.at[0] - p[1]) > 1.2 for p in self.path):
            self.walks_at = now
        p = next((p for p in self.path[:-1] if now - p[0] <= 0.55), (self.path[-2:-1] or self.path)[0])  # a slow computer looks less often than that
        gone = self.at[0] - p[1]
        if abs(gone) <= max(0.8, 2.5 * (now - p[0])):
            return
        way = 1 if gone > 0 else -1
        stood = sorted(p[1] for p in self.path[:-1])
        if len(stood) > 3 and (self.at[0] - stood[len(stood) // 2]) * way < 1.2:
            return
        still = now - self.left_at < 3 and way == self.pull and (self.aim - p[1]) * way > 0.5  # on its way to where it was going: nobody looks during a jolt
        if (now - self.runs_at > 0.6 or self.still and way == self.pull) and not still:  # and when it runs on past that, it is a new run
            self.run_from, self.stood = now, p[2]
        self.still = still
        self.runs_at, self.pull = now, way

    def shift(self, dx, dy):
        """The player was not where it was believed to be, and so neither was all that was seen from there. That is no run of the boss."""
        self.at = self.at and (self.at[0] + dx, self.at[1] + dy)
        self.path = [(t, x + dx, stood + dx) for t, x, stood in self.path]
        self.aim, self.stood = self.aim + dx, self.stood + dx
        self.red = [(x + dx, y + dy, *more) for x, y, *more in self.red]

    def mine(self, text):
        """Whether the name above a health bar is this one. One word of it is enough, since bees and numbers fly in front."""
        return text is None or any(w in text for w in self.name.split())

    def places(self, dets, bars, size, tilt, far, named=None):
        """Where the boss could be in this picture: [(how sure, (right, ahead), health)]. bars: the health bars in it.
        named: which of them has its name above it, when that was looked at."""
        t = math.radians(tilt)
        out, boxes = [], [d for d in dets if d.label == self.label and d.conf > 0.5 and d.rel]
        used = set()
        for i, (x, y, w, h, left) in enumerate(bars):
            z = FOCAL * size[1] * self.bar / w
            side, up = ((x + w / 2 - size[0] / 2) / size[1] / FOCAL * z, (0.5 - (y + h / 2) / size[1]) / FOCAL * z)  # seen from the camera
            ahead = z * math.cos(t) + up * math.sin(t) - far * math.cos(t)
            if not 0 < z < 45:
                continue
            of = next((d for d in boxes if abs(d.x - x - w / 2) < 0.75 * d.w and y < d.y + 0.3 * d.h), None)
            used.add(id(of))
            out.append((2 if of or i == named else 1, (side, ahead), left))
        for d in boxes:  # one that is cut off by the edge of the picture says little about where it stands
            if id(d) not in used:
                cut = d.x - d.w / 2 < 4 or d.x + d.w / 2 > size[0] - 4 or d.y + d.h / 2 > size[1] - 4
                out.append((1 if cut else 2, d.rel, None))
        return out

    def update(self, spots, now):
        """spots: [(how sure, where in the field, health)]. A boss walks, it does not jump: what lies too far from where it was is something else."""
        since = now - self.seen
        if self.wall is not None:  # it leaps, but another bar far behind or before its wall is not the crab
            spots = [p for p in spots if abs(p[1][1] - self.wall) < 6]
        if self.at and self.falls:  # it runs along the back wall, sometimes right across the field between two looks
            near = [p for p in spots if p[0] == 2 or abs(p[1][1] - self.at[1]) < 4]
        elif self.at and since < 6:
            near = [p for p in spots if math.dist(p[1], self.at) < 4 + 5 * since]
        else:
            near = [p for p in spots if p[0] == 2]
        best = max(near, key=lambda p: (p[0], -math.dist(p[1], self.at) if self.at else 0), default=None)
        if best is None:
            sure = next((p for p in spots if p[0] == 2), None)
            self.odd = self.odd + 1 if sure else max(0, self.odd - 1)
            if not sure or self.odd < 4:
                return False
            best, self.at = sure, None  # seen there again and again: that is where it is
        if self.falls and self.at and since < 0.35:  # its label is misread for a look or two, and crossing over because of that ends in the claws
            dx, dy = abs(best[1][0] - self.at[0]), abs(best[1][1] - self.at[1])
            if dx > max(1.8, 20 * since) or dx > 1.5 and dy > 1:  # further than it can run
                return False
        self.odd = 0
        k = 0.55 if self.at and since < 1.5 and not (self.falls and math.dist(best[1], self.at) > 1) else 1.0
        self.at = best[1] if k == 1 else tuple(a + k * (b - a) for a, b in zip(self.at, best[1]))
        self.seen, self.health = now, self.health if best[2] is None else best[2]
        return True


class Gatherer:
    """Closed-loop token collection. One step() is one look at the screen."""

    def __init__(self, game, walker, detector, cfg, live, stats=lambda *a: None, ocr=None):
        self.g, self.w, self.det, self.cfg, self.live, self.stat = game, walker, detector, cfg, live, stats
        self.track, self.policy = Tracker(), Policy(cfg)
        self.blocked, self.target, self.since, self.near_since, self.at, self.goal = {}, None, 0.0, None, None, None
        self.last_found = self.last_scan = 0.0
        self.half, self.home, self.size = (8.0, 8.0), (0.0, 0.0), (1920, 1080)
        self.policy.inside = lambda d: d.at is None or self.past(*d.at, d.duped) < 0.4 and not self.guarded(d.at)
        self.glance = 0.12  # seconds one look takes
        self.facing, self.practice, self.base, self.avoid, self.picks = (), Practice(), {}, [], Pickups()
        self.whole, self.duped_at, self.under = False, 0.0, None
        self.odd = False  # the field got corrupted while it was gathering there
        self.signs, self.blooms, self.any_colour, self.only_colour = Signs(ocr), Blooms(), False, None
        self.post, self.posts, self.fixed_at, self.near = None, [], 0.0, False
        self.began, self.early = 0.0, (0.0, 0.0)
        self.edges, self.full, self.mid, self.pop = Edges(), None, (0.0, 0.0), False
        self.edged_at = self.edge_ok = 0.0
        self.budget, self.budget_at = [3.0, 3.0], 0.0  # tiles the edges may still correct, across and along
        self.sure_at = [0.0, 0.0]  # when the edges last told where it is, across and along the field
        self.errors = ([], [])
        self.preset = self.box = self.kept = self.goal_bloom = self.came = None
        self.stood, self.start, self.rings = {}, (0.0, 0.0), 0  # blooms that did not pop, the sprinkler, blooms whose petals were collected
        self.field, self.rate, self.tended, self.tend_until, self.lap = None, {}, 0.0, 0.0, 0  # rate: pollen a second it gets around a bloom in each field, as far as is known
        self.lost = 0  # looks in a row at which it did not stand on field
        self.lamps, self.lamps_at, self.own = [], -9.0, []  # sprinklers in view, when it last looked for them, and where it placed its own
        self.foe, self.landed = None, -9.0  # the boss being fought, and when the last jolt with the glider ended
        self.petals = []  # where some lie or will soon

    def begin(self, half, home=(0.0, 0.0), facing=(), whole=False, near=False, preset=None, box=None, field=None):
        """Start a session in a field with these half-sizes (tiles). home is where it waits, next to the sprinkler.
        facing: the camera turns it switches between, to pop what is in front of it.
        whole: duped tokens may lie anywhere, so it uses the entire field.
        near: do not go further from home than the settings say.
        preset: the built-in way to play, see data.PRESETS. box: the only part it uses, as its middle and half-sizes."""
        self.preset = self.policy.preset = preset
        self.box = self.kept = box
        self.field, self.tended = field, self.w.clock()
        self.goal_bloom, self.stood, self.came, self.start = None, {}, None, home
        self.foe = self.policy.only = None
        self.policy.need = frozenset()
        self.petals = []
        now = self.w.clock()
        self.track, self.blocked, self.target, self.near_since = Tracker(), {}, None, None
        self.last_found = self.last_scan = now
        self.half, self.home, self.policy.extra, self.policy.floor = half, home, {}, 0.0
        self.facing, self.base, self.avoid, self.turned = facing, {}, [], now
        self.whole, self.near, self.policy.dupes_first, self.duped_at, self.odd = whole, near, whole, now, False
        self.blooms, self.any_colour, self.only_colour = Blooms(), False, None
        self.post, self.posts, self.fixed_at = None, [], now  # where the sprinkler is seen to stand
        self.began, self.early = self.w.clock(), (0.0, 0.0)  # early: corrections of the first seconds, which tell where the trip really ended
        self.full, self.mid, self.pop, self.errors = None, (0.0, 0.0), False, ([], [])  # full, mid: half the depth and width of the field, and its middle, as far as it can be seen
        self.edged_at = self.edge_ok = now
        self.sure_at, self.budget, self.budget_at = [now, now], [3.0, 3.0], now
        self.practice.reset()
        self.picks.reset()
        self.lost, self.lamps, self.lamps_at, self.own = 0, [], -9.0, []
        self.guard()

    def off_edges(self, frame, here, now):
        """How far off the believed position is, judged by the edges of the field in view. Three looks have to agree."""
        if not self.full or now - self.edged_at < (0.0 if now - self.landed < 1.5 else 0.5 if self.cfg()["general"]["eco"] else 0.3):  # every look counts after a jolt, which can go three tiles too far
            return None
        self.edged_at = now
        # steps go wrong slowly, so a sudden large difference is a misread picture, unless it stays that way
        self.budget = [min(3.0, b + 1.0 * (now - self.budget_at)) for b in self.budget]
        self.budget_at = now
        crab = bool(self.foe and self.foe.falls)
        view = self.edges.look(frame, here[2], self.w.tilt, self.w.far, ASIDE if self.w.locked else 0.0, screen, crab)
        below = self.ground_below(view) if not self.whole and not self.odd else None  # a corrupted field has another colour
        self.lost = self.lost + 1 if below is False else 0 if below else self.lost
        out, window = [0.0, 0.0], 5.0 if now - min(self.sure_at) < 5 else 9.0 if now - min(self.sure_at) < 10 else 16.0
        if crab:  # its field looks the same all the time, and one wrong step there ends in the claws
            window = 12.0  # a glide that the claws stopped fell 9 tiles short
            self.budget = [9.0, 6.0]
        got = self.edges.solve([view], here[:2], self.full, window, self.mid)
        if crab and got[0] and here[0] + got[0] > 12:  # inside the crates
            got = None, got[1]
        for i, v in enumerate(got):
            seen = self.errors[i]
            if v is not None and not (i and now - self.landed < 0.6):  # still coming down from a jolt, the edges ahead and behind look shifted
                seen.append((now, v))
            seen[:] = [s for s in seen if now - s[0] < 3][-7:]
            v = sorted(s[1] for s in seen)
            mid = v[len(v) // 2] if v else 0.0
            if len(v) >= 3 and sorted(abs(q - mid) for q in v)[len(v) // 2] < 0.7:
                self.edge_ok = self.sure_at[i] = now
                if abs(mid) > 0.35:
                    out[i] = max(-self.budget[i], min(self.budget[i], 0.7 * mid))
                    self.budget[i] -= abs(out[i])
                    seen[:] = [(t, q - out[i]) for t, q in seen]
        return tuple(out) if any(out) else None

    def sprinklers(self, frame, here, now):
        """Every sprinkler in the picture, as spots in the field. Supreme Saturators are recognised by how they glow."""
        if now != self.lamps_at:
            aside = ASIDE if self.w.locked else 0.0
            self.lamps, self.lamps_at = [self.spot((x + aside, y), *here) for x, y in saturators(frame, self.w.tilt, self.w.far)], now
        return self.lamps

    def lamp_marks(self):
        """The sprinklers as things to show: the ones it sees, and the ones it placed itself where those cannot be told by their look."""
        out = []
        for i, at in enumerate(self.lamps or self.own):
            p = seen_at(at, (self.w.x, self.w.y, self.w.yaw, self.w.tilt, self.w.far, ASIDE if self.w.locked else 0.0), self.size, 1.0)
            if p:
                d = Det("sprinkler", 1.0, p[0], p[1], 1.7 * p[2], 2.0 * p[2])
                d.id, d.at, d.off, d.wanted = f"sprinkler{i}", at, (0.0, 0.0, p[2], 1.0), True
                out.append(d)
        f = self.foe
        if f and f.at and self.w.clock() - f.seen < 3:  # and the boss it keeps away from
            p = seen_at(f.at, (self.w.x, self.w.y, self.w.yaw, self.w.tilt, self.w.far, ASIDE if self.w.locked else 0.0), self.size, 1.5)
            if p:
                d = Det("boss", 1.0, p[0], p[1], 5 * p[2], 5 * p[2])
                d.id, d.at, d.off, d.wanted = "boss", f.at, (0.0, 0.0, p[2], 1.5), True
                out.append(d)
        return out

    def strayed(self, frame, here, now):
        """How far off the believed position is, judged by the sprinkler, which never moves. None when it is not in view.
        Steps alone are a few tiles off after a minute or two, and then it leaves the field or misses the way home."""
        if self.cfg()["gather"]["sprinkler"] != "The Supreme Saturator":
            return None
        if self.cfg()["general"]["eco"] and now - self.lamps_at < 0.3:
            return None
        seen = self.sprinklers(frame, here, now)
        post = self.post or self.start
        at = min(seen, key=lambda s: math.dist(s, post), default=None)
        if at is None or math.dist(at, post) > min(6, 2.5 + 0.1 * (now - self.fixed_at)):  # someone else's
            return None
        self.fixed_at = now
        if self.post and self.full and now - self.edge_ok < 3:  # the edges know better: see where it really stands
            self.post = tuple(p + 0.15 * (s - p) for p, s in zip(self.post, at))
            return None
        if self.post is None:
            self.posts.append(at)
            if len(self.posts) >= 4:
                self.post = tuple(sorted(p[i] for p in self.posts)[len(self.posts) // 2] for i in (0, 1))
            return None
        return 0.2 * (post[0] - at[0]), 0.2 * (post[1] - at[1])

    def to_post(self):
        """Back to the sprinkler, so that the way home starts from a known place."""
        self.hold([])
        self.home, self.box = self.start, None
        self.fixed_at = -1e9  # it may be far off by now
        for _ in range(4):
            self.w.go_to(*self.home)
            for _ in range(8):  # each look takes away a part of the error
                self.look()
            if math.dist(self.home, (self.w.x, self.w.y)) < 0.7:
                return

    def play(self, dets, size, now):
        """The part that differs per hive: decide what else is worth walking to right now."""
        a, extra = style(self.cfg, self.preset), dict(self.base)
        self.avoid = []
        plan = self.practice.update(dets, size, a["targets"], now) if a["targets"] != "off" else None
        if plan:
            self.practice.hits |= {d.id for d in dets if d.label in ("target", "far_target") and math.hypot(*d.rel) < 1.3}  # also those on the way to another
            extra["far_target"] = 40
            if plan == "all":
                extra["target"] = 40
            else:  # touching another one would spoil the mark
                self.avoid = [(*d.rel, 1.9) for d in dets if d.label == "target"]
        marks = [d.rel for d in dets if d.label == "precise_mark"]
        if a["marks"] and marks and min(math.hypot(*m) for m in marks) > MARK * 0.7:
            extra["precise_mark"] = 9
        if a["flames"]:
            extra["flame"] = 2
        if self.facing and a["bubbles"]:  # walking through a bubble pops it too. In a Pop Star every one makes the star stronger
            k = a["bubbles"] / 50 * (POP if self.pop else 1)
            extra["bubble"], extra["gold_bubble"] = 1.2 * k, 2.4 * k
        self.policy.extra = extra
        self.policy.floor = min(12, lane(dets)[1]) * a["pull"] / 50 if self.facing else 0.0

    def swap(self):
        """Look the other way when it is time. True when it turned."""
        every, now = style(self.cfg, self.preset)["swap"], self.w.clock()
        if len(self.facing) < 2 or not every or now - self.turned < (every * 1.5 if self.target else every):  # first finish a walk to a token
            return False
        self.hold([])
        self.w.look(self.facing[(self.facing.index(self.w.yaw) + 1) % len(self.facing)] if self.w.yaw in self.facing else self.facing[0], self.w.pitch)
        self.turned = now  # what it saw stays where it is
        return True

    def aim(self):
        """Nothing better to collect: step sideways until the most balloons and bubbles are straight ahead."""
        if not self.facing:
            return False
        side, value = lane(self.track.tracks)
        self.hold([])
        vec = math.radians(-45 * self.w.yaw)
        ahead = lambda x, y: x * -math.sin(vec) + y * math.cos(vec)
        back = ahead(self.w.x, self.w.y) - ahead(*self.home)
        if abs(back) > 2.5:  # it went for a token: return to the line it stands on
            keys, far = ["back" if back > 0 else "forward"], min(1.5, abs(back))
        elif value and abs(side) > 0.7:
            keys, far = ["right" if side > 0 else "left"], min(3, abs(side))
        else:
            return False
        if self.leaving(keys, far):
            return False
        self.hold(keys)
        self.w.dist(far)
        self.hold([])
        return True

    def hold(self, keys):
        """Hold exactly these movement keys."""
        self.w.settle()
        for k in ("forward", "back", "left", "right"):
            if k in self.g.held and k not in keys:
                self.g.up(k)
        for k in keys:
            if k not in self.g.held:
                self.g.down(k)
        self.w.arm()

    def guard(self):
        """Put the fence around the field. The longer it has not seen for certain where it is, the further it stays from the edge."""
        if self.whole or self.field:
            now, unsure = self.w.clock(), [0.0, 0.0]
            if self.full:
                unsure = [min(1.5, 0.12 * max(0.0, now - t - 4)) for t in self.sure_at]
            if self.field in D.FLOWERS:
                (deep, wide), mid = D.outline(self.field)
                half = wide - 0.8, deep + abs(mid[1]) - 0.8
            else:
                half = self.half[1] + 0.3, self.half[0] + 0.3
            if self.foe:  # while running from a boss a little more room to the edge
                half = [h - 1.2 for h in half]
            self.w.fence = (0.0, 0.0, *(max(1.0, h - u) for h, u in zip(half, unsure)))
        else:
            self.w.fence = None

    def ground_below(self, view, pull=0.7, share=0.42):
        """Whether it stands on the field. None when that cannot be told. Boosted patches and bubbles hide the flowers underfoot,
        so what counts is that beside the field all of it lies on one side."""
        if view is None:
            return None
        x, y, g = view
        far = np.hypot(x, y)
        near = (far < 5) & (far > 0.4)
        on = near & (g > 0)
        if near.sum() < 60:
            return None
        if on.sum() < 6:
            return False
        return bool((g[near] > 0).mean() > share or math.hypot((x[on] / far[on]).mean(), (y[on] / far[on]).mean()) < pull)

    def rescue(self):
        """The picture shows other ground underfoot, whatever the count of steps says: walk straight to where the field is."""
        self.hold([])
        self.lost, self.w.fence, self.target = 0, None, None
        for _ in range(12):
            view = self.edges.look(self.g.grab(), self.w.yaw, self.w.tilt, self.w.far, ASIDE if self.w.locked else 0.0, screen)
            if view is None or self.ground_below(view, 0.6, 0.55) is not False:
                break
            x, y, g = view
            on = g > 0
            if on.sum() < 20:
                break
            near = np.argsort(np.hypot(x[on], y[on]))[:max(20, int(on.sum() * 0.3))]  # the closest part of it
            dx, dy = float(x[on][near].mean()), float(y[on][near].mean())
            k = min(1.0, 1.5 / max(0.1, math.hypot(dx, dy)))
            self.w.go_to(self.w.x + dx * k, self.w.y + dy * k)
        now = self.w.clock()
        self.sure_at, self.budget, self.budget_at, self.errors = [now - 20, now - 20], [15.0, 15.0], now, ([], [])
        self.guard()

    def outside(self):
        return self.past(self.w.x, self.w.y, True, False) > 0

    def reach(self):
        """How much of the field it may use."""
        return 0.98 if self.whole else style(self.cfg, self.preset)["leash"] / 100

    def past(self, x, y, wide=False, box=True):
        """How many tiles a spot lies past the edge it may go to. wide: the entire field, which duped tokens are worth."""
        lim, stay = self.reach(), style(self.cfg, self.preset)["stay"]
        far = 0.0 if wide or not self.near or stay >= 20 or self.target and self.target.duped else max(0.0, math.dist((x, y), self.home) - stay)
        room = [self.half[1] * lim, self.half[0] * lim]
        if self.full:  # the longer it has not seen for certain where it is, the further it stays from the edge
            now = self.w.clock()
            room = [r - min(5.0, (0.1 if self.whole else 0.35) * r, 0.3 * max(0.0, now - t - 3)) for r, t in zip(room, self.sure_at)]
        if self.box and box:  # duped tokens are worth a few steps out of it
            cx, cy, w, h = self.box
            far = max(far, max(0.0, abs(x - cx) - w) + max(0.0, abs(y - cy) - h) - (4 if wide else 0))
        return max(far, max(0.0, abs(x) - room[0]) + max(0.0, abs(y) - room[1]))

    def off(self, x, y):
        return self.past(x, y) > 0

    def leaving(self, keys, far):
        """Whether walking on would take it over the edge, or further past it."""
        return self.past(*self.w.ahead(keys, far)) > self.past(self.w.x, self.w.y) + 0.05

    def go_home(self, stop=lambda: False):
        """Walk back to the sprinkler. Ends early when something worth collecting shows up."""
        home = self.w.inside(*self.home)
        far = math.dist(home, (self.w.x, self.w.y))
        if far < 0.4:
            return False
        self.hold([])
        k = min(1, (4.0 if self.goal_bloom else 2.0) / far)  # a short piece at a time, so it keeps looking
        self.w.go_to(self.w.x + (home[0] - self.w.x) * k, self.w.y + (home[1] - self.w.y) * k, stop)
        return True

    def look(self, loot=False, dupes_only=False):
        """Capture, detect, track and rank once. Returns ranked wanted tokens."""
        self.w.settle()
        here = self.w.x, self.w.y, self.w.yaw  # where it was when the picture was taken, not when it has been read
        now = self.w.clock()
        frame = self.g.grab()
        self.size = size = (frame.shape[1], frame.shape[0])
        found = []
        for d in self.det.detect(frame, True):
            d.rel = self.from_here(d)
            if self.real(d):
                found.append(d)
        for d in found:
            d.at = self.spot(d.rel, *here)
        dets = self.track.update(found, now, lambda at: self.visible(at, here))
        edge = self.off_edges(frame, here, now)
        if edge and self.foe and not self.foe.agrees(edge[1], now):  # a misread edge, and believing it once sent the player off the field
            edge, self.errors[1][:] = (edge[0], 0.0), []
        if edge:  # it was believed to be elsewhere for a while, and so was everything it saw from there
            for t in dets:
                if t.at and not any(t is d for d in found):
                    t.at = t.at[0] + edge[0], t.at[1] + edge[1]
            self.posts = [(p[0] + edge[0], p[1] + edge[1]) for p in self.posts]
            self.blooms.shift(*edge)
            for p in self.petals:
                p["at"] = p["at"][0] + edge[0], p["at"][1] + edge[1]
        if edge and now - self.began < 12:
            self.early = self.early[0] + edge[0], self.early[1] + edge[1]
        slip = edge or self.strayed(frame, here, now) or self.slipped(found)
        if slip:  # things that lie still seem to have moved: it was the player who did not get as far as thought
            stands = self.foe and self.foe.goal is not None and abs(self.foe.goal - self.w.x) < 1
            self.w.x, self.w.y = self.w.x + slip[0], self.w.y + slip[1]
            here = here[0] + slip[0], here[1] + slip[1], here[2]
            for d in found:
                d.at = d.at[0] + slip[0], d.at[1] + slip[1]
            if self.foe:
                self.foe.shift(*slip)
                if stands:  # it is where it wants to be, wherever that is
                    self.foe.goal = self.w.x
                elif self.foe.goal is not None and self.foe.falls:  # it was chosen from there as well
                    self.foe.goal = max(-self.CRAB[0], min(self.CRAB[1], self.foe.goal + slip[0]))
        aside = ASIDE if self.w.locked else 0.0
        for d in found:
            up = self.policy.high(d)
            p = seen_at(d.at, (*here, self.w.tilt, self.w.far, aside), size, up)
            d.off = p and (d.x - p[0], d.y - p[1], p[2], up)
        self.w.settle()  # it kept walking meanwhile
        self.glance += 0.2 * (min(0.4, self.w.clock() - now) - self.glance)
        for d in dets:
            if d.at:
                d.rel = self.seen_from(d.at)
        self.blocked = {i: t for i, t in self.blocked.items() if t > now}
        spots = [(d, d.at) for d in dets if self.picks.counts(d)]
        got, missed = self.picks.check([s for s in spots if s[0].seen >= now], now, lambda at: self.visible(at, here))
        for d in got:
            self.stat("dupes" if d.duped else "tokens", 1, d.label)
        for d in missed:
            self.stat("missed", 1, d.label)
        for d, at in spots:
            if d.seen >= now and not d.duped and d.hits > 1 and math.dist(at, (self.w.x, self.w.y)) < 0.9:
                self.picks.over(d, at, now, True)
            if not self.picks.aim(d, at, now):
                self.blocked[d.id] = max(now + 0.2, self.blocked.get(d.id, 0))
        if any(d.duped and d.seen >= now for d in dets):
            self.duped_at = now
        if self.base:
            self.watch_blooms(frame, dets, now, here)
            self.tend(now)
        self.policy.pace = max(3.0, self.w.speed / 4)
        if self.foe:
            self.watch_foe(frame, found, size, now, here)
        elif not dupes_only and not loot:
            self.play(dets, size, now)
        ranked = self.policy.rank(dets, size, loot, dupes_only, self.blocked)
        if self.field and now - self.lamps_at > (1.5 if self.cfg()["general"]["eco"] else 0.7):
            self.sprinklers(frame, here, now)
        self.live.show([d for d in dets if d.seen >= now - 0.6] + self.lamp_marks(), self.target, size)
        self.guard()
        self.w.arm()
        if self.lost >= 4:
            self.rescue()
        return ranked, dets, size, now

    # bosses ------------------------------------------------------------------------
    def watch_foe(self, frame, found, size, now, here):
        """Note where the boss is, and keep every walk to a token out of its reach."""
        f = self.foe
        aside, bars, named = ASIDE if self.w.locked else 0.0, self.w.s.health_bars(frame), None
        if bars and (f.at is None or now - f.seen > 2):  # reading takes a moment, so only to find it or to find it again
            for i in sorted(range(len(bars)), key=lambda i: -bars[i][2])[:2]:
                if f.mine(self.w.s.bar_name(frame, bars[i])):
                    named = i
                    break
        spots = lambda: [(sure, self.spot((x + aside, y), *here), left) for sure, (x, y), left in places]
        places = f.places(found, bars, size, self.w.tilt, self.w.far, named)
        if f.pin and now - self.landed > 0.6:  # too long ago, it may have walked
            f.pin = None
        if f.pin:  # it came down from a glide, and the boss stood still meanwhile: that tells how far the glide really went
            seen = min((p for p in spots() if p[0] == 2 and math.dist(p[1], f.pin) < 6), key=lambda p: math.dist(p[1], f.pin), default=None)
            if seen:
                dx, dy = f.pin[0] - seen[1][0], f.pin[1] - seen[1][1]
                self.w.x, self.w.y = self.w.x + dx, self.w.y + dy
                here, f.pin = (here[0] + dx, here[1] + dy, here[2]), None
                f.shift(dx, dy)
                f.at = f.at[0] - dx, f.at[1] - dy  # this one was the measure
                for d in found:
                    d.at = d.at[0] + dx, d.at[1] + dy
        got = f.update(spots(), now)
        rain = f.falls and (self.raining() or now - f.rain_at < 4)  # it leaps then, and its label with it
        if rain and f.wall is None or now - self.landed < 0.6:
            f.depth = []
        elif got and f.falls:  # it never leaves the back wall, so how far off its label shows tells how far back the player stands
            f.depth = (f.depth + [f.at[1]])[-9:]
            wall = f.wall = f.wall if f.wall is not None else sorted(f.depth)[4] if len(f.depth) == 9 else None
            off = None if wall is None else wall - f.at[1]
            if abs(f.at[1] - f.level[0]) > 0.5:
                f.level = f.at[1], now
            if off and len(f.depth) > 3 and (not rain or now - f.level[1] > 1.3) and 1.5 < abs(off) < 8 and max(f.depth[-4:]) - min(f.depth[-4:]) < 0.8:  # four times the same, and while coconuts fall for longer than it leaps
                f.level = wall, now
                self.w.y, here, f.at = self.w.y + off, (here[0], here[1] + off, here[2]), (f.at[0], wall)
                f.depth = [wall]
                for d in found:
                    d.at = d.at[0], d.at[1] + off
        self.avoid = [(*self.seen_from(f.at), f.near)] if f.at else []
        if f.falls:
            if f.at and f.seen >= now:
                f.runs(now, here[0])
            new = [(*self.spot((x + aside, y), *here), r, now) for x, y, r in circles(frame, self.w.tilt, self.w.far)]
            f.red = [c for c in f.red if now - c[4] < 2.4 and (c[3] >= f.looked or now - c[4] < 1.7)]  # none lasts longer, so what shows there now is the next one
            old = [min((c for c in f.red if math.dist(c[:2], n[:2]) <= 4), key=lambda c: c[4], default=None) for n in new]
            new = [(*o[:2], *n[2:]) if o and now - o[4] > 1 else n for n, o in zip(new, old)]  # the coconut covers a part of it by now, so where it showed before is right
            new = [(*n, *(o[4:6] if o else (now, max(f.looked, now - 1.0)))) for n, o in zip(new, old)]  # since when it shows, and since when it may: nobody looks during a jolt
            f.looked = now
            if any(all(math.dist(c[:2], n[:2]) > 4 for c in f.red) for n in new):
                if now - f.rain_at > 4:
                    f.doubt, f.rain_from = (f.rain_at, f.rain_from), now
                f.rain_at = now
            elif f.doubt and any(old):  # there it is again
                f.doubt = None
                if now - f.rain_at > 4:
                    f.rain_from = f.rain_at = now
            elif f.doubt:  # gone at the next look, so it was no coconut
                f.rain_at, f.rain_from = f.doubt
            f.red = new + [c for c in f.red if now - c[3] < 0.8 and now - c[4] < self.FALL[1] and all(math.dist(c[:2], n[:2]) > 4 for n in new)]
            self.avoid += [(*self.seen_from(c[:2]), c[2] + 0.4) for c in f.red]

    def raining(self):
        """Whether the crab is dropping coconuts, and so not using its claws. It walks again before the last one is down."""
        now = self.w.clock()
        return now - self.foe.rain_at < (1.6 if self.foe.red else 0.8) and (now - self.foe.walks_at > 0.5 or now - self.foe.rain_from < 3)  # it may still walk when the first ones show

    def red(self, at, room=0.8):
        """Whether something is about to fall on this spot."""
        return bool(self.foe) and any(math.dist(at, c[:2]) < c[2] + room for c in self.foe.red)

    FALL = 1.5, 2.3  # a coconut comes down this many seconds after its circle was first seen, give or take

    def dodge(self):
        """Out of the red circles, the best way: where it would be at the moment each coconut lands, how close it gets to the boss
        and how far it is. Sometimes that means to wait until an older one is down. True when it did something."""
        me = self.w.x, self.w.y
        if not self.red(me, 0.4):
            return False
        if self.foe.doubt and all(self.w.clock() - c[5] < 0.25 and c[3] == c[4] for c in self.foe.red):  # no coconuts fell, and only one look has shown this: the next one tells whether it is really there
            self.hold([])
            self.w.rest(0.03)
            return True
        f, now, pace, best = self.foe, self.w.clock(), self.policy.pace, None
        falls = []
        for c in f.red:
            first = max(0.0, c[5] + self.FALL[0] - now)
            last = max(first, c[4] + self.FALL[1] - now)
            first = max(0.0, first - 0.2)  # it is a big ball: it strikes before it is down
            falls.append((c, [first + k * (last - first) / 4 for k in range(5)]))
        for keys in WAYS:
            forwards = self.w.ahead(keys, 1.0)[1] > me[1] + 0.1
            if forwards and not self.raining():
                continue
            for far in range(1, 15):
                end = self.w.inside(*self.w.ahead(keys, far))
                if self.red(end, 0.4) and far % 3:
                    continue
                if not self.safe(end, True):  # the corners are a trap
                    continue
                close = max(0.0, f.near + end[1] - f.at[1]) if f.at and forwards else 0.0  # it stands at the back wall, across the whole width
                claws = 25 * bool(f.at and not self.raining() and abs(end[0] - f.at[0]) < self.CLAWS)
                for wait in (0.0, 0.35, 0.7):
                    cost = far + claws + 0.4 * math.dist(end, (0.0, self.LINE + 1)) - 4 * (keys == f.way and now - f.way_at < 0.6) + 6 * wait + 8 * close + 60 * (close > f.near - 5) + 3 * max(0.0, -self.CRAB[0] - end[0], end[0] - self.CRAB[1])
                    for c, times in falls:
                        for t in times:
                            k = min(1.0, max(0.0, t - wait) * pace / far)
                            d = math.dist((me[0] + (end[0] - me[0]) * k, me[1] + (end[1] - me[1]) * k), c[:2])
                            cost += 12 * (d < c[2] + 0.3) + 3 * (d < c[2] + 0.8)
                    if best is None or cost < best[0]:
                        best = cost, far, keys, wait
        best = min(filter(None, (best, self.jolts(falls))), key=lambda b: b[0], default=None)
        if not best:
            return False
        self.target = None
        f.way, f.way_at = best[2], now  # it keeps to that, rather than turning round at the next look
        if best[3]:
            self.hold([])
            self.w.rest(0.1)
        elif best[3] is None:
            f.pin = f.at if now - f.seen < 0.6 and now - f.walks_at > 0.9 else None
            self.leap(best[2], best[4])
        else:
            self.hold(best[2])
            self.w.dist(min(best[1], 2.0))  # and look again on the way
            if best[1] < 2.0 + pace * 0.3:  # but stop on the spot: the gap between two circles is small
                self.w.dist(max(0.0, best[1] - 2.0))
                self.hold([])
        return True

    SLOW = 45.0  # studs a second. Below this a jolt with the glider is quicker than walking

    def jolts(self, falls):
        """The best way out of the red circles with the glider, for a slow player: (cost, tiles, keys, None, seconds it pulls).
        Just far enough to be out, only where the field goes on for longer than that, and never close to the crab."""
        w, f = self.w, self.foe
        if f.pin or w.speed >= self.SLOW or not self.cfg()["general"]["glider"] or not self.raining():
            return None
        best = None
        for burst in (0.15, 0.25, 0.35):
            for keys in WAYS:
                turn = w.run_up(keys)
                last = turn + w.OPEN + burst + w.FALL
                far = w.jolted(last, burst, turn)
                end = w.ahead(keys, far)
                if not self.safe(end) or not self.safe(w.ahead(keys, far + 1)) or not self.safe((w.x, w.y)) or f.at and end[1] > w.y + 0.1 and f.at[1] - end[1] < f.near:
                    continue
                if any(times[-1] > last and math.dist(end, c[:2]) < c[2] + 0.8 for c, times in falls):  # one that is down by then is no danger
                    continue
                cost = 5.0 + 4 * burst + max(0.0, end[1] - self.LINE - 4) + 0.4 * math.dist(end, (0.0, self.LINE + 1)) + 3 * max(0.0, -self.CRAB[0] - end[0], end[0] - self.CRAB[1])  # walking is steadier when there is time
                for c, times in falls:
                    for t in times:
                        d = math.dist(w.ahead(keys, w.jolted(min(t, last), burst, turn)), c[:2])
                        cost += 12 * (d < c[2] + 0.3) + 3 * (d < c[2] + 0.8)
                if best is None or cost < best[0]:
                    best = cost, far, keys, None, burst
        return best

    LINE = -6.8  # as far back as it stands: two tiles from the back edge, and clear of the rock at the right of it

    def safe(self, at, walk=False):
        """Whether this is a spot to be in a fight with the crab: not in a corner, at the edge or on the rock. From outside, what is
        closer to the middle is fine, and on foot also what is no further out, as long as that is less than a tile."""
        over = lambda x, y: max(0.0, -self.CRAB[0] - 1.5 - x, x - self.CRAB[1] - 1.5) + max(0.0, self.LINE - 0.7 - y)
        out = over(self.w.x, self.w.y)
        return over(*at) == 0 or over(*at) < out - 0.3 or walk and over(*at) <= min(out, 0.8) + 0.01

    def leap(self, keys, burst):
        self.w.jolt(keys, burst)
        self.landed = self.w.clock()
        if self.foe:
            self.foe.path = []
        self.budget, self.errors = [3.0, 3.0], ([], [])  # a jolt is the least certain step, so the edges may put it right at once

    def jolt_away(self, keys, room, aim):
        """From the claws with a jolt, for a slow player: as far as there is room, and to a spot they do not reach."""
        w = self.w
        if w.speed >= self.SLOW or not self.cfg()["general"]["glider"]:
            return False
        for burst in (0.35, 0.25, 0.15):
            turn = w.run_up(keys)
            far = w.jolted(turn + w.OPEN + burst + w.FALL, burst, turn)
            if far <= room + 2 and self.LINE - 1 < w.y < self.LINE + 3 and self.safe(w.ahead(keys, far + 1)) and abs(w.ahead(keys, far)[0] - aim) > 3:
                self.leap(keys, burst)
                return True
        return False

    def guarded(self, at):
        """Whether a boss stands so close to this spot that it is not worth going there. Towards the crab only while coconuts fall."""
        if self.foe and self.foe.falls and not self.raining() and at[1] > self.w.y + 0.5:
            return True
        if self.foe and self.foe.falls and at[0] > self.CRAB[1] + 0.5:  # behind the crates there the circles cannot be seen
            return True
        return self.red(at) or bool(self.foe and self.foe.at) and math.dist(at, self.foe.at) < self.foe.near + 0.3

    CRAB = 10.0, 7.5  # tiles to the left and to the right of the middle where it turns round: crates hide the ground further right
    START = 8.0  # tiles to wait away from the crab where there is room: from here the player has always been past it in time when it ran
    CLAWS = 6.0  # tiles to the left and right of the crab that its claws reach, with some room: running past is what gets it hit, so only when it must

    def clear(self, x, jolt=False):
        """How many tiles the player can get sideways towards x before a red circle whose coconut comes down just then. Under one that
        takes longer it only passes, it does not stop there."""
        w, now = self.w, self.w.clock()
        pace, lead, room = (16.0, 0.4, 0.0) if jolt else (self.policy.pace, 0.0, 0.8)  # a jolt is past the edge of a circle in no time
        ends = lambda c: math.dist((x, w.y), c[:2]) < c[2] + 0.8
        way, far = 1 if x > w.x else -1, abs(x - w.x)
        for i in range(1, int(far) + 2):
            at = w.x + way * i, w.y
            if any(math.dist(at, c[:2]) < c[2] + (0.8 if ends(c) else room) and (ends(c) or now + lead + i / pace > c[5] + self.FALL[0] - 0.2) and now + lead + i / pace < c[4] + self.FALL[1] for c in self.foe.red):
                return min(far, i - 1.0)
        return far

    def fight_crab(self):
        """It has two phases. While coconuts fall it does not strike: out of the red circles, and to tokens. Then, three times, it runs
        to where the player stands and strikes there seven times, across the whole field but only in front of it. So the player
        stays at the back and off to one side, and leaves as soon as the crab starts to run: further away, or past it to the
        other side when there is no room. Never forwards, since touching it can kill. The crab runs again before the last coconut
        is down."""
        f, w = self.foe, self.w
        gone = lambda: f.at[1] - w.y if f.at else None
        if self.dodge():
            if self.raining():
                f.goal = None
            self.look()
            return gone()
        if w.clock() - f.runs_at > 1.2 and (w.y < self.LINE - 0.7 or w.x > self.CRAB[1] + 1.5 or w.x < -self.CRAB[0] - 1.5):  # carried too far: back in first, that is not towards its claws
            to = max(-self.CRAB[0], min(self.CRAB[1], w.x)), max(self.LINE, w.y)
            if f.at and not self.raining() and abs(to[0] - f.at[0]) < min(14.0, abs(w.x - f.at[0])):  # not towards its claws: it may run at any moment, and nobody looks during a walk
                to = w.x, to[1]
            if not self.red(to, 0.4) and math.dist(to, (w.x, w.y)) > 0.3:
                if abs(to[0] - w.x) > 0.3:
                    f.goal = None  # the old one lies out there, and it would go to and fro
                w.go_to(*to)
                self.look()
                return gone()
        back = self.LINE
        if self.raining():
            f.rained_at = w.clock()
        if self.raining() and not (f.at and w.clock() - f.rain_from > 4):  # nothing to fear but the circles: tokens, or wait at the back. But it strikes right after the last ones, so away from it by then
            f.goal = None
            if self.step():
                return gone()
            to = w.inside(max(-5.0, min(5.0, w.x)), back)
            if f.at and abs(to[0] - f.at[0]) < min(self.CLAWS + 1, abs(w.x - f.at[0])):  # not closer to where it strikes next
                to = w.inside(w.x, back)
            if math.dist(to, (w.x, w.y)) > 2.0:  # a piece at a time, and look again
                k = 2.0 / math.dist(to, (w.x, w.y))
                to = w.x + (to[0] - w.x) * k, w.y + (to[1] - w.y) * k
            if math.dist(to, (w.x, w.y)) > 0.5 and not any(self.red((w.x + (to[0] - w.x) * k / 8, w.y + (to[1] - w.y) * k / 8)) for k in range(1, 9)):
                w.go_to(*to)
            else:
                w.rest(0.05)
            return gone()
        self.look()
        if not f.at:
            w.rest(0.05)
            return gone()
        now, gap = w.clock(), w.x - f.at[0]
        if now - f.runs_at < 0.5 and f.pull * gap > 0 and f.run_from > f.left_at:  # it has just begun to run to where the player stands
            f.left_at = now
            f.aim = w.x - 0.4 * gap  # it stops and strikes where the two meet, so past it early, and on until it cannot reach
            out = f.aim + math.copysign(self.CLAWS, gap)
            if abs(gap) < 3 and -self.CRAB[0] <= out <= self.CRAB[1]:  # too close to get past it, and there is room on this side
                f.goal = out
            else:
                f.goal = max(-self.CRAB[0], min(self.CRAB[1], f.aim - math.copysign(self.CLAWS + 2.5, gap)))
        elif now - max(f.left_at, f.runs_at) > 0.5 or f.goal is None:  # it stands there and strikes: far enough away is good enough
            f.aim = f.at[0]
            if f.goal is None or abs(f.goal - w.x) < 1.0:
                out = max(-self.CRAB[0], min(self.CRAB[1], f.aim + math.copysign(self.START, gap)))
                f.goal = self.aside(f.aim) if abs(gap) <= self.CLAWS - 1 else out if abs(out - f.aim) > abs(gap) + 1 else w.x  # only when it is worth a walk
        if (f.goal - f.aim) * (w.x - f.aim) > 0 and abs(f.goal - f.aim) < abs(w.x - f.aim) and abs(gap) > self.CLAWS - 1:  # further out than it needs to be: not back towards the crab
            f.goal = w.x
        there = abs(f.goal - w.x) < 1.0
        down = max(-1.0, min(1.0, (w.y - back) / 2))  # and back to its line, when a jolt or a token brought it off that
        if there and abs(down) < 0.2:
            self.hold([])
            w.rest(0.03)
            return gone()
        way = 1 if f.goal > w.x else -1
        room, over = (0.0, 0.0) if there else (self.clear(f.goal), self.clear(f.goal, True))
        side = min(WAYS, key=lambda keys: math.dist(w.ahead(keys, 1.0), (w.x + way, w.y)))
        if over > 5 and self.jolt_away(side, over, f.aim):
            return gone()
        if room < 0.3 and abs(down) < 0.2:  # a red circle is in the way
            self.hold([])
            w.rest(0.03)
            return gone()
        want = way * (room >= 0.3), -down * (abs(down) >= 0.2)
        far = math.hypot(*want) or 1.0

        def off(keys):
            x, y = w.ahead(keys, 1.0)
            return math.dist((x - w.x, y - w.y), (want[0] / far, want[1] / far))
        self.hold(min(WAYS, key=off))
        w.dist(min(room, 1.0) if room >= 0.3 else min(1.0, abs(w.y - back)))  # and it walks on while it looks
        if room < 1.0 + self.policy.pace * 0.3:  # but not past the spot it goes to
            w.dist(max(0.0, room - 1.0))
            self.hold([])
        return gone()

    def aside(self, aim):
        """Where to go when the crab strikes at aim: out of its reach on one side or the other, rather without passing it, and no
        further than that, so that the next way is short as well."""
        w, f = self.w, self.foe

        side = 1 if w.x > f.at[0] else -1
        out = max(-self.CRAB[0] - 1, min(self.CRAB[1] + 1, aim + side * self.START))
        if abs(out - aim) >= 4 and abs(w.x - f.at[0]) > 1 and not self.raining():  # never past it while it stands and strikes, as long as there is any room on this side
            return out

        def worth(x):
            return 3 * min(self.CLAWS + 1, abs(x - aim)) - 0.5 * abs(x - w.x) - 2 * ((x - f.at[0]) * (w.x - f.at[0]) < 0) - 5 * (abs(x - w.x) - self.clear(x))
        return max((max(-self.CRAB[0], aim - self.CLAWS - 2.5), min(self.CRAB[1], aim + self.CLAWS + 2.5)), key=worth)

    def fight(self):
        """One step of a boss fight: away from the boss when it is too close, else to a token, else to and fro on a straight line
        between it and us. Returns how many tiles away it is, or None while nobody knows where it is."""
        f = self.foe
        if f.falls:
            return self.fight_crab()
        gone = lambda: math.dist(f.at, (self.w.x, self.w.y)) if f.at else None
        if f.at and gone() < f.near + 0.5:  # out of its reach first, whatever lies around
            self.look()
            if gone() < f.near + 0.5:
                self.target, stood = None, (self.w.x, self.w.y)
                self.flee(2.0)
                if stood == (self.w.x, self.w.y):
                    self.w.rest(0.1)
                return gone()
        elif self.step():
            return gone()
        if f.at is None and not f.stay:
            return None
        if f.stay:
            if math.dist(self.home, (self.w.x, self.w.y)) > 0.7:
                self.hold([])
                self.w.go_to(*self.home)
            else:
                self.w.rest(0.15)
            return gone()
        far, stood = gone(), (self.w.x, self.w.y)
        f.away = far < f.near + 1.5 or f.away and far < f.far - 0.5
        if f.away:
            self.flee(1.0)
        else:
            self.hold([])
            k = 1.0 / max(far, 1.0)
            self.w.go_to(self.w.x + (f.at[0] - self.w.x) * k, self.w.y + (f.at[1] - self.w.y) * k)
        if stood == (self.w.x, self.w.y):  # nowhere to go: look again in a moment
            self.w.rest(0.1)
        return gone()

    def flee(self, far):
        """Straight away from the boss. At the edge of the field it goes along that edge, to the side with the most room."""
        f, best = self.foe, None
        self.hold([])
        now = math.dist(f.at, (self.w.x, self.w.y))
        for keys in WAYS:
            x, y = self.w.inside(*self.w.ahead(keys, far))
            went = math.dist((x, y), (self.w.x, self.w.y))
            x2, y2 = self.w.inside(*self.w.ahead(keys, far * 4))  # where that way leads
            gain = math.dist(f.at, (x, y)) - now + 0.35 * (math.dist(f.at, (x2, y2)) - now)
            if went > 0.3 * far and (best is None or gain > best[0]):
                best = gain, keys
        if best and best[0] > 0:
            self.w.walk(far, best[1])
        elif best:  # in a corner: past it, to the open side
            self.w.walk(far * 2, best[1])

    def face_foe(self):
        """Turn the camera so that the boss is in the picture. True when it turned."""
        f = self.foe
        if f.at is None or self.visible(f.at):
            return False
        x, y = self.seen_from(f.at)
        steps = round(math.degrees(math.atan2(x, y)) / 45)
        if not steps:
            return False
        self.hold([])
        self.w.turn(steps)
        self.w.rest(0.05)
        return True

    def watch_blooms(self, frame, dets, now, here):
        """Read the signs of the blooms in view, notice when one pops, and leave alone what is not worth a walk."""
        new = [d for d in dets if d.seen >= now]
        flowers = sorted((d for d in new if d.label == "bloom" and math.hypot(*d.rel) < 24 and abs(d.at[0]) < self.half[1] + 1 and abs(d.at[1]) < self.half[0] + 1), key=lambda d: math.hypot(*d.rel))[:4]
        found, read = [], False
        for d in flowers:
            b, sign = self.blooms.near(d.at), d.sign
            if sign is None and b and not read and not self.blooms.sure(b):  # one sign a look, until its level is known
                sign, read = self.signs.read(frame, d, self.field), True
                b["tries"] += 1
            found.append((d.at, *(sign or ({}, None)), [d.colour] if d.colour else self.signs.colours(frame, d) if not b or b["looks"] < 12 else []))
        self.blooms.update(found, now, lambda at: self.visible(at, here))
        for d in dets:
            if d.label == "bloom":
                b = self.blooms.near(d.at)
                if b and b["looks"] > 1 and not self.suits(b):
                    self.blocked[d.id] = now + 1  # the wrong colour
                elif b and b["looks"] > 1 and self.hopeless(b):
                    self.blocked[d.id] = now + 1  # it will be gone before it is full
        self.fall(now)

    NEAR = 3.0  # tiles from a bloom where what is collected surely counts for it

    def tend(self, now):
        """Learn how fast pollen fills a bloom here, from how long it stood at those that popped and at those that did not."""
        dt, self.tended = min(0.5, now - self.tended), now
        for b in self.blooms.known:
            b["near"] += dt * (math.dist(b["spot"], (self.w.x, self.w.y)) < self.NEAR + 0.5)
            if b["near"] > 4 and now - b["born"] > D.BLOOM_TIME - 1 and not b.get("told"):  # it runs out without popping
                b["told"] = True
                self.learn(b, False)

    def learn(self, b, popped):
        if self.field not in D.BLOOM_POLLEN:
            return
        got, old = self.pollen(b) / max(0.3, b["near"]), self.rate.get(self.field)
        if old is None:
            new = got
        elif popped:  # popped at once: it is at least this fast
            new = max(old, got) if b["near"] < 0.6 else math.exp(0.6 * math.log(old) + 0.4 * math.log(got))
        else:
            new = min(old, got)
        self.rate[self.field] = new

    def pollen(self, b):
        """How much it takes to pop this bloom, judged by its level."""
        return D.bloom_pollen(self.field, self.blooms.level(b)) if self.field in D.BLOOM_POLLEN else 1000

    def filling(self, b):
        """(seconds of gathering around it that it still takes, seconds until it is gone)"""
        rate = self.rate.get(self.field)
        return max(0.3, self.pollen(b) / rate - b["near"]) if rate else 2.0, D.BLOOM_TIME - (self.w.clock() - b["born"])

    def hopeless(self, b):
        """It cannot be filled in the time it has left. How fast pollen comes in changes, so with some room."""
        need, left = self.filling(b)
        return self.field in self.rate and 0.5 * need + max(0.0, math.dist(b["spot"], (self.w.x, self.w.y)) - self.NEAR) / self.policy.pace > left

    def suits(self, b):
        """Whether it has a colour that is wanted: the one a quest asks for, or any that helps the hive."""
        if self.only_colour:
            return b["colours"].get(self.only_colour, 0) > 0.3 * b["looks"]
        return self.any_colour or self.blooms.worth(b, style(self.cfg, self.preset)["hive"]) >= 0.35

    def fits(self, b):
        return b["looks"] > 1 and self.suits(b) and not self.hopeless(b) and not any(math.dist(k, b["spot"]) < 1.5 for k in self.stood)

    def next_bloom(self):
        """Bloom Gather: the bloom to work at. The most petals for the least time, counting the walk, the filling and the way
        through the petals. Those of a higher level pay more for each petal."""
        now, me = self.w.clock(), (self.w.x, self.w.y)

        def worth(b):
            n = D.bloom_petals(self.blooms.level(b))
            time_ = math.dist(me, b["spot"]) / self.policy.pace + self.filling(b)[0] + LAND + 2 * n * RING * math.sin(math.pi / n) / self.policy.pace
            return n * (1 + self.blooms.level(b) / 10) / time_ * (1.3 if b is self.goal_bloom else 1)  # do not keep changing its mind
        self.stood = {k: t for k, t in self.stood.items() if t > now}
        return max((b for b in self.blooms.known if self.past(*b["spot"], True, False) <= 0 and self.fits(b)), key=worth, default=None)

    TETHER = 4.0  # tiles it may go from the bloom it works at for a token

    def bloom_step(self):
        """Go to a bloom and keep gathering around it, only fetching the tokens close by, until it is full and pops. Bloom
        Gather picks the bloom here. Otherwise it is one that was worth the walk, for a short while."""
        now, b, chained = self.w.clock(), self.goal_bloom, style(self.cfg, self.preset)["blooms"]
        if chained:
            b = self.next_bloom()
        elif b and (not any(b is k for k in self.blooms.known) or now > self.tend_until or self.hopeless(b)):
            b = None
        if b is None:
            if self.goal_bloom:
                self.goal_bloom, self.home, self.box = None, self.start, self.kept
            return
        self.goal_bloom, self.home = b, self.w.inside(*b["spot"])
        far = math.dist(self.home, (self.w.x, self.w.y))
        r = max(self.TETHER, far + 1.5)  # what lies on the way there is taken along
        self.box = (*self.home, r, r)
        if now - b["born"] > D.BLOOM_TIME + 4:  # no bloom stays that long, so it is something else
            self.stood[tuple(self.home)] = now + 60
            self.goal_bloom = None

    def work(self, over=lambda: False):
        """Nothing to pick up at this bloom: walk small rounds over the flowers next to it, since those underfoot run empty."""
        b = self.goal_bloom
        if not b:
            return False
        self.lap += 1
        a, r = self.lap * 2 * math.pi / 5, (1.3, 2.3)[self.lap // 5 % 2]
        self.w.go_to(b["spot"][0] + math.cos(a) * r, b["spot"][1] + math.sin(a) * r, over)
        return True

    def fall(self, now):
        """Work out where the petals of the blooms that popped lie. Its level tells how many there are. They land in an even
        circle around it, and the first one always in the same direction, so there is no need to look for them."""
        out = 0.6 if style(self.cfg, self.preset)["blooms"] else -0.2  # how far outside the field it goes for one
        room = lambda s: abs(s[0]) < self.half[1] + out and abs(s[1]) < self.half[0] + out and (
            not self.kept or abs(s[0] - self.kept[0]) < self.kept[2] and abs(s[1] - self.kept[1]) < self.kept[3])
        for b in self.blooms.popped:
            if any(k["looks"] > 1 and math.dist(k["spot"], b["spot"]) < 2 for k in self.blooms.known):  # it still stands, something was in front of it
                self.petals = [p for p in self.petals if p["of"] is not b]
            if b.get("done"):
                continue
            b["done"] = True
            self.learn(b, True)
            if now - b["at"] < 4 and self.suits(b):
                spots = ring(b["spot"], D.bloom_petals(self.blooms.level(b)), D.bloom_turn(self.field))
                self.petals += [dict(at=s, ready=b["at"] + LAND, until=b["at"] + LIE, of=b) for s in spots if room(s)]
                self.rings += 1
        self.petals = [p for p in self.petals if now < p["until"]]

    def pass_petals(self):
        """The ones it just walked over are taken."""
        now, me = self.w.clock(), (self.w.x, self.w.y)
        self.petals = [p for p in self.petals if now < p["ready"] or math.dist(p["at"], me) > 0.55]

    def pick_petals(self, over, tell=lambda text: None):
        """Walk the shape: a triangle for three petals, a square for four, all but a circle for eleven, with good tokens on
        the way. It looks while it runs and plans again after every look. True when it did something."""
        if not self.petals or self.target and self.target.duped and self.near_since:  # first finish the duped token it is under
            return False
        ranked, _, _, now = self.look()
        if not self.petals or over():
            return False
        self.target = None
        tell(f"Collecting {len(self.petals)} petal{'' if len(self.petals) == 1 else 's'}")
        worth = self.base.get("petal", 5) + 1
        things = [(p["at"], p["ready"], p["until"], worth, p) for p in self.petals]
        things += [(d.at, now, now + 5, d.gain, d) for d in ranked[:6] if d.at and not d.duped and self.picks.counts(d)]
        if style(self.cfg, self.preset)["blooms"]:  # end up near the next one, and set it off on the way
            things += [(b["spot"], now, b["born"] + D.BLOOM_TIME, worth * (SET_OFF if self.filling(b)[0] > 0.6 else SET_FAST) * D.bloom_petals(self.blooms.level(b)), self.filling(b)[0], b) for b in self.blooms.known if self.fits(b)][:4]
        way = [things[i] for i in tour((self.w.x, self.w.y), [t[:-1] for t in things], self.policy.pace, now)]
        left = max(0.3, self.policy.pace * (self.every() - self.glance))  # tiles before it looks again
        for spot, ready, *_, what in way:
            flower = not isinstance(what, Det) and "ready" not in what
            while left > 0:
                keys, far = self.leg(spot, self.NEAR - 0.6 if flower else 0.45)
                if not keys:
                    break
                self.hold(keys)
                self.w.dist(min(far, left))
                left -= far
                self.pass_petals()
            if left <= 0:
                return True
            if isinstance(what, Det):
                self.picks.over(what, spot, self.w.clock())
                self.blocked[what.id] = self.w.clock() + 0.9
            elif flower:  # gather around it until it pops
                self.goal_bloom = what
                return self.work(over)
            elif self.w.clock() < ready + 0.05:  # there before it is
                self.hold([])
                self.w.rest(min(0.15, max(0.02, ready + 0.05 - self.w.clock())))
                self.pass_petals()
                return True
        if not way:  # none of them can be reached in time
            self.petals = []
        self.hold([])
        return bool(way)

    def real(self, d):
        """Every token is about 1.1 tiles wide, so one that would be far bigger or smaller where it lies is something else."""
        if d.duped:  # the round icon above the player's head looks like one too, but is far too small to float there
            p = screen(*d.rel, self.size, self.w.tilt, self.w.far, self.cfg()["ai"]["dupe_height"])
            return p is None or 0.6 < max(d.w, d.h) / (DUPE * p[2]) < 1.7
        head = screen(-ASIDE / 2 if self.w.locked else 0.0, 0.0, self.size, self.w.tilt, self.w.far, 1.95)
        if d.label in TOKENS and abs(d.x - head[0]) < 0.45 * head[2] and abs(d.y - head[1]) < 0.25 * head[2]:  # that same icon
            return False
        if d.label in THINGS or math.hypot(*d.rel) > 25:
            return True
        p = screen(*d.rel, self.size, self.w.tilt, self.w.far)
        return p is None or 0.5 < max(d.w, d.h) / p[2] < 2.4

    def from_here(self, d):
        """Where a find lies as seen from the player: (right, ahead) in tiles."""
        side, ahead = ground(*self.policy.foot(d), self.size, self.w.tilt, self.w.far, self.policy.high(d))
        return side + (ASIDE if self.w.locked else 0.0), ahead

    @staticmethod
    def spot(rel, x, y, yaw):
        a = math.radians(-45 * yaw)
        return x + rel[0] * math.cos(a) - rel[1] * math.sin(a), y + rel[0] * math.sin(a) + rel[1] * math.cos(a)

    def seen_from(self, at, here=None):
        """The reverse of spot, from where the player is now."""
        x, y, yaw = here or (self.w.x, self.w.y, self.w.yaw)
        dx, dy, a = at[0] - x, at[1] - y, math.radians(45 * yaw)
        return dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a)

    def visible(self, at, here=None):
        """Whether this spot is in the picture, and not behind the hotbar."""
        side, ahead = self.seen_from(at, here)
        p = screen(side - (ASIDE if self.w.locked else 0.0), ahead, self.size, self.w.tilt, self.w.far, 0.5)
        if p is None:
            return False
        x, y = p[0] / self.size[0], p[1] / self.size[1]
        return 0.03 < x < 0.97 and 0.1 < y < 0.93 and not (y > 0.85 and 0.38 < x < 0.67)

    def slipped(self, found):
        """How far the player is from where the steps say, judged by at least three things that lie still. None when that cannot be told."""
        off = [(d.was[0] - d.at[0], d.was[1] - d.at[1]) for d in found
               if d.was and d.hits > 2 and d.conf > 0.7 and d.label not in THINGS and math.hypot(*d.rel) < 10]
        if len(off) < 3:
            return None
        x, y = (sorted(o[i] for o in off)[len(off) // 2] for i in (0, 1))
        return (0.6 * x, 0.6 * y) if math.hypot(x, y) < 1.2 else None  # d.at went halfway already

    def where(self, d, nudge=0.0):
        """The spot in the field this token lies on, in tiles. nudge: d.nudge for where to stand instead."""
        at, a = d.at or self.spot(self.from_here(d), self.w.x, self.w.y, self.w.yaw), math.radians(-45 * self.w.yaw)
        return at[0] + nudge * math.sin(a), at[1] - nudge * math.cos(a)

    def took(self, d):
        """It was on top of this one and it is gone. Tokens are only counted once the spot stays empty."""
        if d.label in ("target", "far_target"):
            self.practice.hits.add(d.id)
        now = self.w.clock()
        # a duped token takes about a second underneath. One that went sooner ran out of time or someone else got it
        if self.picks.counts(d) and (not d.duped or self.under and d.seen - self.under > 0.6):
            self.picks.over(d, self.at, now)

    REACH = {"precise_mark": 3.0, "bloom": 1.3, "bubble": 0.8, "gold_bubble": 0.8}  # tiles from the middle that are close enough

    def touch(self, d):
        """Goes the moment the player touches it, so there is no need to stop there."""
        return "bubble" in d.label or self.picks.counts(d) and not d.duped

    def every(self):
        """Seconds from one look to the next."""
        return pause(self.cfg)

    def wait(self):
        """Stand still until the next look is due."""
        self.w.rest(max(0.01, self.every() - self.glance))

    def step(self, loot=False, dupes_only=False):
        """Do one control step. Returns True while there is something to chase."""
        ranked, dets, _, now = self.look(loot, dupes_only)
        cur = next((d for d in ranked if self.target and d.id == self.target.id), None)
        if self.target and cur is None:  # it vanished: collected if we were on top of it
            if self.goal and math.dist(self.goal, (self.w.x, self.w.y)) < 1.4 and self.at:
                self.took(self.target)
            self.target = None
        if ranked:
            self.last_found = now
            best = ranked[0]
            # only switch targets for something clearly better, otherwise we zig-zag
            sooner = cur is not None and self.policy.needs(best) and not self.policy.needs(cur)  # drop everything for what this trip is for
            if cur is None or sooner or (best.id != cur.id and best.score > cur.score * 1.2 and self.near_since is None):
                cur = best
                self.chase(best, now)
            self.target = cur
        if not cur:
            self.hold([])
            return False
        self.at, self.goal = cur.at, self.where(cur, cur.nudge)
        trip = [d for d in self.policy.trip if d is not cur] if self.policy.trip and self.policy.trip[0] is cur else []
        far = lambda: math.dist(self.goal, (self.w.x, self.w.y))
        if cur.seen < now - 0.12 and self.picks.counts(cur) and not cur.duped and far() < 1:  # we stand on it and it is gone
            self.took(cur)
            self.blocked[cur.id] = now + 1
            self.target = None
            self.hold([])
            return True
        self.under = (self.under or now) if far() < 1.1 else None  # since when it stands below it
        enough = self.REACH.get(cur.label, 0.6 if cur.duped else 0.35)
        touch = self.touch(cur)  # then it runs on to the next
        left = min(1.3, max(0.0, self.w.speed / 4 * (self.every() - self.glance)))  # tiles before it looks again
        for _ in range(40):  # then it looks again, whatever happens
            keys, leg = self.leg(self.goal, enough)
            if keys and self.avoid:
                keys = self.around(keys, *self.seen_from(self.goal))
            if not keys:
                if not touch:
                    break
                if self.picks.counts(cur):
                    self.picks.over(cur, self.at, self.w.clock())
                self.blocked[cur.id] = self.w.clock() + 0.9
                cur = next((d for d in trip if not d.duped or left > 0), None)
                self.target = cur
                if cur is None:
                    break
                trip.remove(cur)
                self.chase(cur, now)
                touch = self.touch(cur)
                enough = self.REACH.get(cur.label, 0.6 if cur.duped else 0.35)
                if left <= 0:  # already on the way there while it looks
                    self.hold(self.leg(self.goal, enough)[0])
                    return True
                continue
            if self.leaving(keys, min(leg, 0.5)) and self.past(*self.goal) > 0.4:  # it lies past the edge of the field
                self.blocked[cur.id] = now + 30
                self.target = None
                self.hold([])
                return True
            # it walks on while it looks, so a stretch that would end by then is finished first
            last = leg > max(0.0, left) + self.glance * self.policy.pace
            go = max(0.0, left) if last else leg
            self.near_since = None
            self.hold(keys)
            if go:
                self.w.dist(go)
            left -= go
            if last or left < -self.glance * self.policy.pace:  # going round something it may never get there: look first
                break
        if cur is None:
            self.hold([])
            return True
        if not keys:
            self.hold([])
            self.near_since = self.near_since or now
        # duped tokens need about a second underneath
        if self.near_since and now - self.near_since > (3.0 if cur.duped else 0.5):
            if cur.label in ("target", "far_target"):
                self.practice.hits.add(cur.id)
            if not self.picks.counts(cur):
                self.blocked[cur.id] = now + (25 if cur.label == "bloom" else 4)
                self.target = None
                b = cur.label == "bloom" and self.blooms.near(cur.at)
                if b:  # it only pops once it is full of pollen, so keep gathering around it for a while
                    self.goal_bloom, self.tend_until = b, now + 8
            else:  # standing on it and it is still there
                self.stat("missed", 1, cur.label)
                self.since, self.near_since = now, None
                if self.picks.missed(cur, self.at, now) >= 3:
                    self.target = None
        elif now - self.since > (8 if cur.duped else 4.5):  # unreachable
            self.blocked[cur.id] = now + 6
            self.target = None
        if self.outside():
            self.blocked[cur.id] = now + 30
            self.target = None
            self.hold([])
            lim = self.reach() * 0.9
            self.w.go_to(max(-self.half[1] * lim, min(self.half[1] * lim, self.w.x)), max(-self.half[0] * lim, min(self.half[0] * lim, self.w.y)))
        elif not keys:
            self.wait()
        return True

    def chase(self, d, now):
        """Start going for this one."""
        self.since, self.near_since, self.under = now, None, None
        self.at, self.goal = d.at, self.where(d, d.nudge)

    def leg(self, goal, enough):
        """(keys, tiles) of the next straight piece of the way to a spot. There are eight directions to walk in, and any
        spot is reached by two pieces next to each other. ([], 0) when it is close enough."""
        x, y = self.seen_from(self.w.inside(*goal))
        far = math.hypot(x, y)
        if far <= enough:
            return [], 0.0
        a = math.degrees(math.atan2(y, x)) % 360
        i = round(a / 45)
        off = math.radians(abs(a - 45 * i))
        return WAYS[i % 8], max(0.12, far * (math.cos(off) - math.sin(off)))

    def around(self, keys, x, y):
        """Turn away when the straight way leads over something to avoid. x, y: the goal, in tiles from here."""
        def clear(i, far=1.2):
            px, py = math.cos(i * math.pi / 4) * far, math.sin(i * math.pi / 4) * far
            return all(math.hypot(px - ax, py - ay) > r or math.hypot(px - ax, py - ay) > math.hypot(ax, ay) for ax, ay, r in self.avoid)
        i = WAYS.index(keys)
        return next((WAYS[(i + d) % 8] for d in (0, 1, -1, 2, -2, 3, -3) if clear((i + d) % 8)), keys)

    def scan(self, stop=lambda: False):
        """Sweep the camera all the way round in about a second, to see what lies behind it. What it saw stays in memory.
        Then it looks the way it did before, or if you like it better, to where most of the tokens lie."""
        self.hold([])
        first, worth = self.w.yaw, {}
        for i in range(8):
            if stop():
                break
            self.w.rest(0.02)  # the picture has to catch up
            here = self.w.yaw
            self.look()
            for d in self.track.tracks:  # what lies straight ahead in this view, by what it is worth
                if d.wanted and d.at:
                    side, ahead = self.seen_from(d.at)
                    if ahead > 0 and abs(side) < ahead:
                        worth[here] = worth.get(here, 0) + d.gain
            self.w.press("cam_right")
        if not self.cfg()["ai"]["scan_return"] and worth:
            first = max(worth, key=lambda y: worth[y] + (0.01 if y == first else 0))
        self.w.look(first, self.w.pitch)  # a whole turn ends where it began, so mostly this does nothing
        self.target = None
        self.last_scan = self.last_found = self.w.clock()
        return bool(worth)

    def should_scan(self):
        a, now = self.cfg()["ai"], self.w.clock()
        if self.facing or self.target or self.practice.plan or self.goal_bloom or self.petals or self.blooms.known and style(self.cfg, self.preset)["blooms"]:  # not while it is after something, or has to keep facing one way
            return False
        return a["scan"] and (now - self.last_scan > a["scan_every"]
                              or (now - self.last_found > a["scan_idle"] and now - self.last_scan > a["scan_idle"]))
