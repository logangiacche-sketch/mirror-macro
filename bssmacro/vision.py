"""Reading the game's HUD from pixels: backpack, prompts, health bars, quest log, text."""
import asyncio
import base64
import json
import math
import os
import re
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from .data import ASSETS


def _load(name):
    out = {}
    for k, b in json.loads((ASSETS / name).read_text()).items():
        im = cv2.imdecode(np.frombuffer(base64.b64decode(b), np.uint8), cv2.IMREAD_UNCHANGED)
        if im.ndim == 2:
            im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGRA)
        if im.shape[2] == 3:
            im = np.dstack([im, np.full(im.shape[:2], 255, np.uint8)])
        out[k] = im
    return out


HUD = _load("hud_icons.json")
BUFF = _load("buff_icons.json")
CELLS = np.load(ASSETS / "hive_cells.npz")["cells"].astype(np.float32)  # the edges of the cells of a hive, seen from its pad with the camera furthest away, in a picture 540 high
STATUS = dict(np.load(ASSETS / "status_icons.npz"))  # icons of the buff bar at half size, without their numbers
CARDS = _load("memory_cards.json")  # "Item|n": a small piece of its Memory Match card
DIGITS = dict(np.load(ASSETS / "digits.npz"))  # the characters of the amounts in the inventory
E_KEY = cv2.imdecode(np.fromfile(ASSETS / "e_key.png", np.uint8), 0)


def quest_cards(a, title):
    """The lines of the quest whose title has its middle at y = title, in a picture of the quest log: ([how full from 0 to 1], whether its end is in view).
    Only 1 means complete. Only what really looks like a line counts, since the picture goes on below the log with the game itself."""
    b, g, r = (a[:, :, i].astype(np.int16) for i in range(3))
    red = (abs(b - 0x55) < 14) & (abs(g - 0x6C) < 14) & (abs(r - 0xF4) < 14)
    busy = (abs(b - 0x60) < 14) & (abs(g - 0xFF) < 14) & (abs(r - 0x6E) < 14)  # the filled part of an unfinished line
    green = (g > 225) & (b > 80) & (b < 165) & (r > 80) & (r < 170)
    solid = np.minimum((red | green)[:, 11:18].mean(axis=1), (red | green)[:, 288:294].mean(axis=1)) > 0.8  # beside the text
    gap = (abs(a[:, 20:280].astype(np.int16) - (152, 131, 90)).max(axis=2) < 40).mean(axis=1) > 0.95  # the strip between two quests
    out, y = [], title + 18
    while y < min(len(a), title + 36) and not solid[y]:
        y += 1
    while y < len(a) and solid[y]:
        end = y + int(np.argmin(np.append(solid[y:], False)))
        bar = slice(y + 2, y + 5), slice(14, 292)  # above the text
        if not 37 <= end - y <= 43 or (red | green)[bar].mean() < 0.9:
            return out, False  # cut off by the edge of the log
        full = float(green[bar].mean())
        out.append(1.0 if full > 0.97 and busy[bar].mean() < 0.1 else min(0.99, full))
        y = end
        while y < min(len(a), end + 14) and not solid[y]:
            y += 1
        if y == end + 14:
            return out, bool(gap[end + 12:end + 17].all())
    return out, False


def read_amount(a, y):
    """The amount on the picture of an item in the inventory: 'x1270' or '12/15'. y is the middle of its name.
    The text reader fails on these: they are small, with a black edge, and on top of the picture."""
    c = a[max(0, y + 28):y + 64, 24:97]
    if c.shape[:2] != (36, 73):
        return None
    low, ring = c.min(axis=2), np.ones((3, 3), np.uint8)
    dark = cv2.dilate((c.max(axis=2) < 90).astype(np.uint8), ring)
    n, lab, st, _ = cv2.connectedComponentsWithStats((low > 200).astype(np.uint8), connectivity=8)
    parts = []
    for i in range(1, n):
        x, top, w, h, area = (int(v) for v in st[i])
        if not (7 <= h <= 28 and w <= 15 and area >= 8 and top > 2):
            continue
        near = cv2.dilate((lab == i).astype(np.uint8), ring) > 0
        if dark[near & (lab != i)].mean() > 0.8:  # black all around it
            parts.append((x, top, w, h, np.where(near, low, 0)[top:top + h, x:x + w].astype(np.float32)))
    if not parts:
        return None
    foot, tall = np.median([p[1] + p[3] for p in parts]), max(p[3] for p in parts)
    if foot > 33:  # cut off by the edge of the list
        return None
    text = ""
    line = sorted((p for p in parts if abs(p[1] + p[3] - foot) <= 7 and p[3] >= 0.65 * tall), key=lambda p: p[0])
    for i, (x, top, w, h, pic) in enumerate(line):
        pic = cv2.resize(pic, (10, 16), interpolation=cv2.INTER_AREA)
        off = np.abs(DIGITS["pics"] - pic).mean(axis=(1, 2)) / 255 + 0.4 * np.abs(DIGITS["shape"] - w / h)
        k = int(off.argmin())
        if off[k] > 0.17:
            if 0 < i < len(line) - 1 and line[i + 1][0] - line[i - 1][0] - line[i - 1][2] < 5:
                continue  # no digit fits in there: a bright spot of the picture between two of them
            return None
        text += str(DIGITS["names"][k])
    m = re.fullmatch(r"x(\d+)|(\d+)/\d+", text)
    return int(m[1] or m[2]) if m else None


def same_page(a, b):
    """Whether two pictures of the inventory show the same part of it. Only the dark letters count: the game moves behind and below the list."""
    if a is None or b is None or a.shape != b.shape:
        return False
    ink = [p[:-90, 98:300].max(axis=2) < 75 for p in (a, b)]
    return bool((ink[0] ^ ink[1]).sum() < 0.12 * max(200, (ink[0] | ink[1]).sum()))


def match(img, tpl):
    """Best place for a BGRA template (transparent pixels ignored): (error per channel, (x, y))."""
    h, wd = tpl.shape[:2]
    if img.shape[0] < h or img.shape[1] < wd:
        return 999.0, None
    mask = (tpl[:, :, 3] > 127)
    if not mask.any():
        return 999.0, None
    m3 = np.repeat(mask[:, :, None], 3, 2).astype(np.float32)
    res = cv2.matchTemplate(img.astype(np.float32), tpl[:, :, :3].astype(np.float32), cv2.TM_SQDIFF, mask=m3)
    lo, _, at, _ = cv2.minMaxLoc(res)
    return (max(0.0, lo) / (mask.sum() * 3)) ** 0.5, at


def find(img, tpl, tol=12):
    """(x, y) of a template, or None when nothing is within tol."""
    err, at = match(img, tpl)
    return at if err <= tol else None


def find_word(img, tpl, tol=14):
    """Like find, for a white word on a button. Between the letters there must be one even, darker colour,
    or every plain white patch would be the word."""
    h, w = tpl.shape[:2]
    if img.shape[0] < h or img.shape[1] < w:
        return None
    ink, f = tpl[:, :, 3] > 127, img.astype(np.float32)
    err = cv2.matchTemplate(f, tpl[:, :, :3].astype(np.float32), cv2.TM_SQDIFF, mask=np.repeat(ink[:, :, None], 3, 2).astype(np.float32))
    if err.min() > tol * tol * ink.sum() * 3:
        return None
    paper = (cv2.dilate(ink.astype(np.uint8), np.ones((7, 7), np.uint8)) == 0).astype(np.float32)  # not the soft edges of the letters
    paper /= paper.sum()
    mean = lambda a: cv2.filter2D(a, -1, paper, anchor=(0, 0), borderType=cv2.BORDER_REPLICATE)[:err.shape[0], :err.shape[1]]
    m = mean(f)
    uneven = np.sqrt(np.maximum(0, mean(f * f) - m * m)).max(axis=2)
    err[(uneven > 12) | (m.min(axis=2) > 130)] = np.inf
    lo, _, at, _ = cv2.minMaxLoc(np.minimum(err, 1e12))
    return at if lo <= tol * tol * ink.sum() * 3 else None


def near(img, bgr, tol):
    """Boolean mask of pixels within tol of a colour on every channel."""
    if img.size == 0 or img.dtype != np.uint8:
        return (np.abs(img.astype(np.int16) - np.array(bgr, np.int16)) <= tol).all(axis=2)
    return cv2.inRange(img, tuple(max(0, int(c) - tol) for c in bgr), tuple(min(255, int(c) + tol) for c in bgr)) > 0


# --- backpack ------------------------------------------------------------
# Fill colour runs green to red. (percent, red, green) knots along that gradient.
_BAG = np.array([(5, 0x41, 0xFF), (15, 0x44, 0xFB), (20, 0x47, 0xF7), (25, 0x4B, 0xF2), (30, 0x4F, 0xEC), (35, 0x55, 0xE5),
                 (40, 0x5B, 0xDC), (45, 0x62, 0xD2), (50, 0x69, 0xC8), (55, 0x72, 0xBC), (60, 0x7B, 0xAF), (65, 0x85, 0xA0),
                 (70, 0x90, 0x91), (75, 0x9C, 0x80), (80, 0xA9, 0x6E), (85, 0xB6, 0x5D), (90, 0xC4, 0x4A), (95, 0xD3, 0x32),
                 (100, 0xF7, 0x00)], float)


def bag_percent(bgr):
    """Backpack fill from the counter's colour, or None when something covers it."""
    r, g = float(bgr[2]), float(bgr[1])
    fine = np.linspace(5, 100, 381)
    rr, gg = np.interp(fine, _BAG[:, 0], _BAG[:, 1]), np.interp(fine, _BAG[:, 0], _BAG[:, 2])
    d = np.hypot(rr - r, gg - g)
    i = int(d.argmin())
    if d[i] > 14:
        return None
    return 0.0 if fine[i] <= 5.5 else float(round(fine[i]))


# --- text ------------------------------------------------------------------
class Ocr:
    """Windows' built-in text recognition. Works offline."""

    def __init__(self):
        self.engine, self.error, self.lock = None, "", threading.Lock()
        try:
            from winrt.windows.media.ocr import OcrEngine
            self.engine = OcrEngine.try_create_from_user_profile_languages()
            if self.engine is None:
                self.error = "Windows has no text recognition language installed."
        except Exception as e:
            self.error = f"Text recognition is unavailable: {e}"

    def read(self, img, scale=2):
        """[(text, x, y, w, h)] per line, in the pixel space of img."""
        if self.engine is None or img.size == 0:
            return []
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter
        big = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC) if scale != 1 else img
        bgra = cv2.cvtColor(big, cv2.COLOR_BGR2BGRA)
        with self.lock:
            dw = DataWriter()
            dw.write_bytes(bgra.tobytes())
            bmp = SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), BitmapPixelFormat.BGRA8,
                                                         bgra.shape[1], bgra.shape[0])

            async def run():
                return await self.engine.recognize_async(bmp)
            result = asyncio.run(run())
        out = []
        for line in result.lines:
            rs = [wd.bounding_rect for wd in line.words]
            x, y = min(r.x for r in rs), min(r.y for r in rs)
            x2, y2 = max(r.x + r.width for r in rs), max(r.y + r.height for r in rs)
            out.append((line.text, *(int(v / scale) for v in (x, y, x2 - x, y2 - y))))
        return out

    def text(self, img, scale=2):
        return " ".join(t[0] for t in self.read(img, scale))


def parse_honey(text):
    """'1,234,567' or '12.5B' -> int, or None. Handles the usual OCR slips."""
    t = text.upper().replace("O", "0").replace("I", "1").replace("L", "1")
    m = re.search(r"\d{1,3}(?:[,. ]\d{3})+|\d+\.\d+|\d+", t)
    if not m:
        return None
    s, unit = m.group(0), re.match(r"\s*(K|M|B|T|QD?|SX)?\b", t[m.end():])
    mult = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12, "Q": 1e15, "QD": 1e15, "SX": 1e21}.get(
        (unit.group(1) or "") if unit else "", 1)
    if re.fullmatch(r"\d{1,3}(?:[,. ]\d{3})+", s) and mult == 1:
        return int(re.sub(r"\D", "", s))
    return int(float(s.replace(",", "").replace(" ", "")) * mult)


def parse_rate(text):
    """'(+26,410/sec)' -> 26410. The slash is often read as a 1. Anything doubtful gives None."""
    m = re.search(r"\+\s*(\d{1,3}(?:\s?[,.;:']\s?\d{3})*)\s*[/1lI|]\s*[s5]", text, re.I)
    return int(re.sub(r"\D", "", m.group(1))) if m else None


class Digits:
    """Reads long comma-grouped numbers, which Windows' text recognition skips.

    Each white glyph is compared with digits drawn in common fonts. The grouping of the
    commas has to make sense, so a bad read gives None instead of a wrong number."""
    FONTS = ("seguisb.ttf", "segoeuib.ttf", "arialbd.ttf", "ARIALNB.TTF", "verdanab.ttf", "tahomabd.ttf", "trebucbd.ttf", "calibrib.ttf")
    SHAPE = (12, 18)

    def __init__(self):
        from PIL import Image, ImageDraw, ImageFont
        self.x, self.y = [], []
        # Roblox keeps the exact fonts it draws with beside the game
        folders = Path(os.environ.get("LOCALAPPDATA", "")).glob("Roblox/Versions/*/content/fonts")
        game = {p.name: str(p) for d in folders for p in d.glob("*.[to]tf")
                if re.search(r"bold|semibold|black|heavy|fredoka|luckiest", p.name, re.I) and "talic" not in p.name}
        for name in (*self.FONTS, *list(game.values())[:40]):
            for size in (12, 17, 40):  # small sizes blur the way the game's text does
                try:
                    font = ImageFont.truetype(name, size)
                except OSError:
                    continue
                for d in range(10):
                    im = Image.new("L", (size * 2, size * 2))
                    ImageDraw.Draw(im).text((size // 2, size // 4), str(d), font=font, fill=255)
                    got = self.glyphs(np.asarray(im))
                    if len(got) == 1:
                        self.x.append(got[0][4])
                        self.y.append(d)
        self.x, self.y = np.array(self.x), np.array(self.y)

    def glyphs(self, gray):
        """[(x, y, w, h, vector)] of bright shapes, left to right, at four times the size."""
        g = cv2.resize(gray, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
        n, lab, st, _ = cv2.connectedComponentsWithStats((g > 165).astype(np.uint8))
        out = []
        for i in range(1, n):
            x, y, w, h, area = st[i]
            if area >= 24:
                part = np.where(lab[y:y + h, x:x + w] == i, g[y:y + h, x:x + w], 0)
                v = cv2.resize(part, self.SHAPE, interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
                v = np.append(v / (np.linalg.norm(v) + 1e-6), 0.6 * w / h)  # width tells 1 from 7
                out.append((x, y, w, h, v))
        return sorted(out, key=lambda o: o[0])

    def read(self, img):
        parts = self.glyphs(img.max(axis=2))  # the text turns gold while honey is coming in
        if not parts or not len(self.x):
            return None
        tall = max(p[3] for p in parts)
        text = ""
        for x, y, w, h, v in parts:
            if h > 0.75 * tall:
                d = np.linalg.norm(self.x - v, axis=1)
                best = int(d.argmin())
                if d[best] > 0.5 or d[self.y != self.y[best]].min() < d[best] * 1.12:
                    return None  # unclear or too close to another digit
                text += str(self.y[best])
            elif h > 0.15 * tall and text:
                text += ","
        return int(text.replace(",", "")) if re.fullmatch(r"\d{1,3}(,\d{3})*", text) else None


# --- the game screen -------------------------------------------------------
LIST = 330  # pixels from the left edge that the open inventory list covers


def world_still(a, b, right=1.0, left=0.0):
    """Whether two grey pictures show the same view. Bees and numbers may move. False when there is too little to go by.
    left, right: where the inventory list ends and where the chat and the event panels begin. They never move, and in a dark
    or foggy place they would be all there is to see."""
    spots = np.full(a.shape, 255, np.uint8)
    h, w = a.shape
    spots[:, round(w * 0.36):round(w * 0.64)] = 0  # the player and the backpack are always in the same place
    spots[:, round(w * right):] = spots[:, :round(w * min(0.25, max(0.0, left)))] = 0
    p = cv2.goodFeaturesToTrack(a, 120, 0.01, 8, mask=spots)
    if p is None or len(p) < 30:
        return False
    q, ok, _ = cv2.calcOpticalFlowPyrLK(a, b, p, None, winSize=(21, 21), maxLevel=3)
    far = np.hypot(*(q - p).reshape(-1, 2).T)[ok.ravel() == 1]
    return len(far) >= 30 and float((far < 0.6).mean()) > 0.6


class Screen:
    """Named questions about the current frame. game provides grab() and rect()."""

    def __init__(self, game, ocr=None):
        self.g, self.ocr, self.digits = game, ocr, None
        self.offset = 22  # where the game puts it with the current Roblox top bar
        self.last_bag = 0.0
        self._haste, self._haste_at, self._haste_x = 0, -9.0, None

    def size(self):
        r = self.g.rect()
        if not r:
            from .win import NotReady
            raise NotReady("Roblox is closed or minimised.")
        return r[2], r[3]

    def calibrate(self):
        """Find how far the game's HUD sits below the window top."""
        w, _ = self.size()
        a = self.g.grab(w // 2 - 20, 0, 120, 110)
        err, at, drop = min(((*match(a, HUD[k]), d) for k, d in (("toppollen_bold", 13), ("toppollen", 14))), key=lambda m: m[0])
        label = HUD["toppollen_bold"].shape
        under = a[at[1]:at[1] + label[0], at[0]:at[0] + label[1]] if at else a[:0]
        if err > 25 or not under.size or (under.max(axis=2) < 60).mean() > 0.6:  # a dark screen is not a label
            return False
        self.offset = at[1] - drop
        return True

    def bag(self):
        w, _ = self.size()
        # an empty bag has no fill, so the pixel is just the dark bar
        self.last_bag = bag_percent(self.g.grab(w // 2 + 62, self.offset + 6, 1, 1)[0, 0]) or 0.0
        return self.last_bag

    def honey_active(self, bees=50):
        """True while the honey or pollen counter is flashing, meaning it is changing."""
        w, _ = self.size()
        a = self.g.grab(w // 2 - 90, self.offset, 71, 35)
        if near(a, (0x80, 0xE2, 0xFF), 20).any():
            return True
        if bees >= 25:
            return False
        return bool(near(self.g.grab(w // 2 + 210, self.offset, 71, 35), (255, 255, 255), 6).any())

    def prompt_area(self):
        w, _ = self.size()
        return self.g.grab(w // 2 - 200, self.offset, 400, 160)

    @staticmethod
    def panel(area):
        """Where the blue label behind prompt text is."""
        a = area.astype(np.int16)
        blue = ((a[:, :, 0] - a[:, :, 2] > 35) & (a[:, :, 0] > 120)).astype(np.uint8)
        return cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))  # fill in the letters

    def has_prompt(self, area=None):
        """The E key itself. A white strip beside something blue is not enough: many walls and skies look like that."""
        a = self.prompt_area() if area is None else area
        return float(cv2.matchTemplate(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY), E_KEY, cv2.TM_CCOEFF_NORMED).max()) > 0.75

    def banner(self):
        """Whether a message of Roblox itself, such as "joined you", hides the place of the prompt. It is one even dark box."""
        a = self.prompt_area()[4:50, 270:390].astype(np.int16)
        return float((np.abs(a - np.median(a, axis=(0, 1))).max(axis=2) < 6).mean()) > 0.9 and 15 < np.median(a) < 50 and np.ptp(np.median(a, axis=(0, 1))) < 16

    def prompt(self):
        """What the prompt offers: make_honey, collect_pollen, claim_hive, red_cannon, other or None."""
        a = self.prompt_area()
        e, blue = self.has_prompt(a), self.panel(a)
        if blue.mean() < 0.05:
            return None
        found = []
        for key, name in (("redcannon", "red_cannon"), ("makehoney", "make_honey"), ("collectpollen", "collect_pollen"), ("claimhive", "claim_hive")):
            err, at = match(a, HUD[key])
            h, w = HUD[key].shape[:2]
            if at and (e or key == "collectpollen") and blue[at[1]:at[1] + h, at[0]:at[0] + w].mean() > 0.35:
                found.append((err, name))  # the labels share letters, so the closest one wins
        if found and min(found)[0] <= 9:
            return min(found)[1]
        return "other" if e else None

    def prompt_text(self):
        return self.ocr.text(self.prompt_area()) if self.ocr else ""

    def cooldown(self):
        """Seconds until a used dispenser is ready, from its red label, or None without one.

        The hour can go missing from a blurry label. That only means looking again too early."""
        a = self.prompt_area()[41:98, 25:375]  # the label always sits here
        b = a.astype(np.int16)
        # it is see-through, so over a blue wall it is only a little red
        red = ((b[:, :, 2] - b[:, :, 0] > 45) & (b[:, :, 2] - b[:, :, 1] > 50) & (b[:, :, 2] > 120)).mean()
        if red < 0.5 or not self.ocr:
            return None
        low = a[a.shape[0] // 2 - 3:]
        # what stands behind the label shines through, so which of these can be read differs from place to place
        for part, limit, scale in [(low, 150, 3), (low, 150, 2), (low, 170, 3), (low, 190, 3), (low, None, 3)] + \
                [(p, n, k) for p in (a, low) for n in (180, 150, 165, 200, 215) for k in (2, 3, 1)]:
            img = part if limit is None else cv2.cvtColor(((part.min(axis=2) < limit) * 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
            text = self.ocr.text(cv2.copyMakeBorder(img, 25, 25, 60, 60, cv2.BORDER_REPLICATE), scale)
            m = re.search(r"(?:(\d{1,2})[:.; ]+)?([0-5]?\d)[:.; ]+([0-5]\d)(?!\d)", text)
            if m:
                return int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3])
        text = self.ocr.text(a, 3)
        # a red wall has no words on it
        if re.search(r"\buse\b|dispens|activate|dig in|admire|check in|summon", text, re.I):  # the time on it could not be read
            return 600
        words = re.sub(r"^.*?pollen\s*", "", text, flags=re.I | re.S)
        if len(re.findall(r"[A-Za-z]{3,}", words)) >= 3:  # "You Already Have 10 or More Robo Passes", or what is missing to use it
            self.sign = " ".join(words.split())
            return math.inf
        return None

    def trade(self):
        """True when E would send a trade request to a player standing nearby."""
        return self.prompt() == "other" and "trade" in self.prompt_text().lower()

    def disconnected(self):
        """Whether the game's own window tells so. Its white button on dark grey also looks like a dark wall on white ground, so
        the grey has to go on at both sides of the button, or there have to be words that say it."""
        w, h = self.size()
        grey = HUD["disconnected"][0, 0, :3]
        at = find(self.g.grab(w // 2 - 20, h // 2 - 20, 260, 140), HUD["disconnected"], 14)
        if at is None:
            return False
        a = self.g.grab(w // 2 - 260, h // 2 - 200, 520, 400)
        row = a[180 + at[1] + 12:180 + at[1] + 16]
        if near(row[:, 64:76], grey, 14).mean() > 0.8 and near(row[:, 444:456], grey, 14).mean() > 0.8:
            return True
        return bool(self.ocr) and bool(re.search(r"connect|error code|kicked|leave", self.ocr.text(a, 1), re.I))

    def shift_lock(self):
        _, h = self.size()
        return find(self.g.grab(5, h - 54, 50, 50), HUD["shiftlock"], 14) is not None

    def faces_hive(self):
        """Whether the camera looks straight at a hive, from its pad or beside it, and zoomed out. It goes by the edges of the cells,
        which also show through a balloon that hangs in front of them, and not by their colour."""
        w, h = self.size()
        high, wide = CELLS.shape
        k = h / 540
        x = int(min(wide / 2 + 80, w / k / 2 - 1) * k)
        a = self.g.grab(w // 2 - x, int(h * 0.095 - 6 * k), 2 * x, int((high + 12) * k))
        a = cv2.GaussianBlur(cv2.resize(a, (round(2 * x / k), high + 12), interpolation=cv2.INTER_AREA).astype(np.float32), (0, 0), 0.8)
        edge = np.max([np.hypot(cv2.Sobel(c, cv2.CV_32F, 1, 0), cv2.Sobel(c, cv2.CV_32F, 0, 1)) for c in cv2.split(a)], axis=0)
        edge /= cv2.GaussianBlur(edge, (0, 0), 9) + 12
        low = int(high * 0.52)  # a small hive only has the lower cells
        return max(float(cv2.matchTemplate(edge[y:], CELLS[y:], cv2.TM_CCOEFF_NORMED).max()) for y in (0, low)) > 0.35

    def stuck(self):
        """A test for "the player walks but does not get any further": the world stands still in the picture for a second."""
        state = dict(at=0.0, old=None, still=0)

        def test():
            now = time.perf_counter()
            if now - state["at"] < 0.25:
                return False
            w, h = self.size()
            a = self.g.grab(round(w * 0.15), round(h * 0.14), round(w * 0.7), round(h * 0.6))
            a = cv2.cvtColor(cv2.resize(a, (640, round(640 * a.shape[0] / a.shape[1])), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            old, state["old"], state["at"] = state["old"], a, now
            if old is not None and np.abs(old.astype(np.int16) - a).mean() < 0.02:  # exactly the same picture: the game itself stood still
                return False
            state["still"] = state["still"] + 1 if old is not None and world_still(old, a, 0.84, (LIST / w - 0.15) / 0.7) else 0
            return state["still"] >= 4
        return test

    def bumped(self):
        """A test for a trip: three looks in a row at which the ground beside the player stands still. It costs next to nothing.
        A picture that is exactly the same as the last one says nothing: then the game itself stood still for a moment."""
        state = dict(at=time.perf_counter(), old=None, still=0)

        def test():
            now = time.perf_counter()
            if now - state["at"] < 0.28:
                return False
            w, h = self.size()
            a = self.g.grab(round(w * 0.1), round(h * 0.4), round(w * 0.8), round(h * 0.42))
            a = cv2.cvtColor(cv2.resize(a, (480, round(480 * a.shape[0] / a.shape[1])), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            old, state["at"] = state["old"], now
            # the player pushing against a wall and the bees keep moving. If they stand still too, the game itself stutters
            mid = slice(round(a.shape[1] * 0.36), round(a.shape[1] * 0.64))
            if old is not None and np.abs(old[:, mid].astype(np.int16) - a[:, mid]).mean() < 1.5:
                state["old"], state["still"] = a, 0
                return False
            state["old"] = a
            state["still"] = state["still"] + 1 if old is not None and world_still(old, a, 0.8, (LIST / w - 0.1) / 0.8) else 0
            return state["still"] >= 3
        return test

    def green(self):
        """How much of the ground in view is green, 0 to 1. In a field at least 0.07 to 0.15, at the hive hardly any."""
        w, h = self.size()
        a = self.g.grab(round(w * 0.12), round(h * 0.38), round(w * 0.76), round(h * 0.48))
        hsv = cv2.cvtColor(cv2.resize(a, (240, 85), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
        return float(((hsv[:, :, 0] > 38) & (hsv[:, :, 0] < 88) & (hsv[:, :, 1] > 70) & (hsv[:, :, 2] > 20)).mean())

    def on_field(self, frame=None):
        """True when there is flower field around the player's feet. Works at night too."""
        leaves, tinted = self.leaves(frame)
        return leaves > 0.16 or leaves > 0.07 and tinted > 0.3

    def leaves(self, frame=None):
        """How much of the ground in front of the player has the green of a flower field, and how much is green at all."""
        f = self.g.grab() if frame is None else frame
        h, w = f.shape[:2]
        a = cv2.resize(f[int(h * 0.5):int(h * 0.78), int(w * 0.25):int(w * 0.75)], (320, 100), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(a, cv2.COLOR_BGR2HSV)
        hue, sat, lit = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2] > 30
        leaves = float(((hue > 42) & (hue < 82) & (sat > 85) & lit).mean())
        tinted = float(((hue > 35) & (hue < 100) & (sat > 50) & lit).mean())  # goo and bubbles of other players colour the field
        return leaves, tinted

    def forget_haste(self):
        """After a respawn the icons of the buff bar stand in other places."""
        self._haste, self._haste_at, self._haste_x = 0, -9.0, None

    def haste(self, bar=None):
        """How many stacks of Haste the running figure in the buff bar shows. 0 without it, -1 when the number cannot be read."""
        if bar is None:
            bar = self.g.grab(0, self.offset + 36, min(self.size()[0], 1140), 38)
        g = cv2.cvtColor(bar, cv2.COLOR_BGR2GRAY).astype(np.float32)

        def plain(p):
            """Every row against its own background, which is white where time is left and grey above that."""
            p = p - np.median(p, axis=1, keepdims=True)
            return p / (np.sqrt((p * p).sum(1, keepdims=True)) + 12)
        want, best = plain(STATUS["runner"].astype(np.float32)), (0.0, 0)
        for x in range(0, g.shape[1] - 37, 38):  # icons are 38 wide and start at the left edge
            for dx in (0, -1, 1):
                if x + dx < 0 or x + dx + 38 > g.shape[1]:
                    continue
                # where the time is up, the figure can be lighter than what is behind it
                best = max(best, (float(np.abs((plain(g[3:22, x + dx:x + dx + 38]) * want).sum(1)).sum() / (want * want).sum()), x + dx))
        if best[0] < 0.64:  # it can look just like what is behind it. Then its number is still there
            x, d, at = self._haste_x or (0, None, 0.0)
            if time.perf_counter() - at > 8:  # other icons have moved there by now, and they have numbers too
                return 0
            if d is None or cv2.matchTemplate(g[19:38, x + 21:x + 38].astype(np.uint8), STATUS[f"n{d}"], cv2.TM_CCOEFF_NORMED).max() < 0.85:
                return 0
            return 10 if d == "0" else int(d)
        box = g[19:38, best[1] + 21:best[1] + 38].astype(np.uint8)
        score, d = max((float(cv2.matchTemplate(box, STATUS[f"n{d}"], cv2.TM_CCOEFF_NORMED).max()), d) for d in "023456789")
        if score < 0.6:
            return -1 if np.ptp(box) > 170 and (box < 60).any() else 1  # one stack has no number
        self._haste_x = best[1], d, time.perf_counter()
        return 10 if d == "0" else int(d)

    def buffs(self):
        """The buff bar at the size its icons were kept in."""
        w, _ = self.size()
        a = self.g.grab(0, self.offset + 42, min(w, 1400), 52)
        return cv2.resize(a, None, fx=0.508, fy=0.508, interpolation=cv2.INTER_AREA)

    def corrupted(self, bar=None, sure=0.55):
        """Is the icon of a corrupted field, the pink smiley on black, in the buff bar?"""
        a = self.buffs() if bar is None else bar
        pink = np.clip(np.minimum(a[:, :, 0].astype(np.float32), a[:, :, 2]) - a[:, :, 1], 0, 255)
        t = STATUS["corrupt"]
        r = np.nan_to_num(cv2.matchTemplate(pink, t.astype(np.float32), cv2.TM_CCOEFF_NORMED), posinf=0, neginf=0)
        _, best, _, (x, y) = cv2.minMaxLoc(r)
        return best > sure and float(np.median(a[y + 1:y + 12, x + 1:x + t.shape[1] - 1].max(axis=2))) < 70

    def pop_star(self, bar=None):
        """Is a Pop Star going? Its icon is the blue star with bubbles."""
        a = self.buffs() if bar is None else bar
        return cv2.minMaxLoc(cv2.matchTemplate(a, STATUS["star"], cv2.TM_CCOEFF_NORMED))[1] > 0.88

    def health_bars(self, frame=None):
        """Mob health bars: [(x, y, w, h, percent)]."""
        f = self.g.grab() if frame is None else frame
        live, lost = near(f, (0x44, 0xE7, 0x1F), 4), near(f, (0x1A, 0x13, 0x6B), 4)
        m = cv2.morphologyEx((live | lost).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((1, 5), np.uint8))
        n, _, st, _ = cv2.connectedComponentsWithStats(m)
        out = []
        for x, y, w, h, area in st[1:n]:
            # real ones are 6.6 times as wide as tall. White text covers a good part of a large one, but never its upper edge
            if h >= 3 and w >= 12 and 4 < w / h < 10 and y > f.shape[0] * 0.05 and (
                    area > 0.7 * w * h or h >= 9 and area > 0.45 * w * h and m[y:y + max(1, h // 8), x:x + w].mean() > 0.85):
                row = live[y:y + h, x:x + w].any(axis=0)
                out.append((int(x), int(y), int(w), int(h), round(100 * row.sum() / w)))
        return out

    def bar_name(self, frame, bar):
        """The text above a health bar, in small letters: whose it is. None without text recognition."""
        if not self.ocr or not self.ocr.engine:
            return None
        x, y, w, h = bar[:4]
        x0, y0 = max(0, int(x - 0.35 * w)), max(0, int(y - 3.6 * h))
        a = frame[y0:y, x0:int(x + 1.35 * w)]
        if a.size == 0:
            return ""
        return self.ocr.text(a, max(1, min(4, round(60 / max(4, h))))).lower()

    def planter_progress(self, frame=None):
        """Growth 0..1 from the planter's green bar, or None when no planter is visible."""
        f = self.g.grab() if frame is None else frame
        done, left = near(f, (0x70, 0xD5, 0x86), 5), near(f, (0x48, 0x78, 0x56), 5)
        m = cv2.morphologyEx((done | left).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((1, 5), np.uint8))
        n, _, st, _ = cv2.connectedComponentsWithStats(m)
        best = None
        for x, y, w, h, area in st[1:n]:
            if h >= 6 and w >= 30 and w > 3 * h and area > 0.7 * w * h and (best is None or area > best[0]):
                best = (area, float(done[y:y + h, x:x + w].any(axis=0).sum() / w))
        return best[1] if best else None

    def honey_total(self):
        if not self.ocr:
            return None
        w, _ = self.size()
        a = self.g.grab(w // 2 - 241, self.offset, 140, 36)
        self.digits = self.digits or Digits()
        return self.digits.read(a) or parse_honey(self.ocr.text(a, 3))

    def rates(self):
        """(honey per second, pollen per second) as the game shows them, or None for one it could not read."""
        if not self.ocr:
            return None, None
        mid, out = self.size()[0] // 2, []
        for x0, x1 in ((-120, -14), (200, 292)):
            a = cv2.copyMakeBorder(self.g.grab(mid + x0, self.offset + 2, x1 - x0, 32), 14, 14, 14, 14, cv2.BORDER_REPLICATE)
            out.append(next((v for v in (parse_rate(self.ocr.text(a, k)) for k in (3, 4)) if v is not None), None))
        return tuple(out)

    def chat(self, quick=False):
        """Lines of the chat window and the notifications at the bottom right. quick reads only the yellow announcements."""
        if not self.ocr:
            return []
        w, h = self.size()
        lines = []
        for x in (0, max(0, w - 520)):  # Roblox puts the chat left or right, depending on the player's layout
            a = self.g.grab(x, self.offset + 58, min(520, w // 2), min(420, h // 2))
            # game announcements are yellow: showing only yellow makes them readable over any background
            b = a.astype(np.int16)
            yellow = np.clip((np.minimum(b[:, :, 1], b[:, :, 2]) - b[:, :, 0]) * 1.6, 0, 255)
            if not quick or (yellow > 150).mean() > 0.001:  # a chat without yellow has nothing to say
                lines += self.ocr.read(cv2.cvtColor((255 - yellow).astype(np.uint8), cv2.COLOR_GRAY2BGR))
            if not quick:
                lines += self.ocr.read(a, 3)
        if not quick:
            lines += self.ocr.read(self.g.grab(w - 420, h - 420, 420, 420))
        return [t[0] for t in lines]

    def chat_icon(self):
        """Is the chat button lit up, meaning the chat window is showing? None when the button is not there."""
        a = self.g.grab(118, self.offset, 40, 24)
        white = (a.min(axis=2) > 200)
        if not 0.03 < white.mean() < 0.9:
            return None
        ys, xs = np.where(white)
        body = white[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
        return bool(body.mean() > 0.55)

    def open_menu(self):
        """Which left menu is showing: "itemmenu", "questlog", or None. Other menus count as the inventory's neighbour, "other"."""
        a = self.g.grab(0, self.offset + 72, 440, 90).astype(np.int16)
        # the panel starts with a dark line that runs from the window's edge to x = 320 and no further
        step = lambda x0, x1: float(np.abs(np.median(a[75, x0:x1] - a[72, x0:x1], axis=0)).sum())
        edge = step(5, 300)
        lit = [float(a[y0:y1, x0:x1].min(axis=2).mean()) > 252 for x0, x1, y0, y1 in ((24, 36, 40, 50), (66, 72, 30, 50))]
        # over a grey background that line is faint, but then the button of the open menu still stands out from the other one
        if edge < (10 if lit[0] != lit[1] else 24) or step(332, 430) > 0.5 * edge:
            return None
        if lit[0] != lit[1]:
            return "itemmenu" if lit[0] else "questlog"
        if not any(lit):
            return "other"
        b, _, r = np.median(a[78:88, 5:300], axis=(0, 1))  # both look lit over a white background: the quest log is blue
        return "questlog" if b - r > 35 else "itemmenu"

    def lit_menu(self):
        """The menu whose button is lit while the other one is not: that one is open, whatever is behind its panel."""
        a = self.g.grab(0, self.offset + 72, 440, 90)
        item, log = (float(a[y0:y1, x0:x1].min(axis=2).mean()) > 252 for x0, x1, y0, y1 in ((24, 36, 40, 50), (66, 72, 30, 50)))
        return None if item == log else "itemmenu" if item else "questlog"

    def bee_window(self):
        """Where the red cross is of the window that shows when a bee is clicked, or None. It can be anywhere on the screen."""
        a = self.g.grab()
        red = near(a, (52, 62, 224), 10).astype(np.uint8)
        red[:self.offset] = 0
        for x, y, w, h, n in cv2.connectedComponentsWithStats(red)[2][1:]:
            if not (24 <= w <= 70 and 24 <= h <= 70 and 0.75 < w / h < 1.35 and n > 0.55 * w * h):
                continue
            bar = near(a[y + h // 5:y + h * 4 // 5, x + w + w // 5:x + w * 6], (93, 232, 255), 14)  # the name of the bee, on yellow
            dark = near(a[y + h * 5 // 4:y + h * 2, x:x + w], (34, 40, 41), 12)  # the left side of its picture
            page = near(a[y + h * 15 // 4:y + h * 6, x + 1:x + max(3, w // 10)], (109, 234, 255), 14)  # and the yellow page below
            if bar.size and dark.size and page.size and bar.mean() > 0.4 and dark.mean() > 0.7 and page.mean() > 0.8:
                return int(x + w // 2), int(y + h // 2)
        return None

    def grid_view(self):
        """The inventory's Grid View box: (ticked, x, y), or None when it is not showing."""
        if not self.ocr:
            return None
        top = self.offset + 130
        a = self.g.grab(0, top, 322, 170)
        for text, x, y, w, h in self.ocr.read(a):
            if re.search(r"grid\s*v", text, re.I) and x > 20:
                cx, cy = x - 16, y + h // 2
                box = a[max(0, cy - 6):cy + 7, max(0, cx - 6):cx + 7]
                return bool((box.min(axis=2) > 190).mean() > 0.05), cx, top + cy
        return None

    # movement speed -----------------------------------------------------
    def speed_buffs(self):
        """(haste stacks, coconut haste, bear, haste+, oil, smoothie) from the buff bar."""
        w, _ = self.size()
        a = self.g.grab(0, self.offset + 48, w, 30)
        haste, x, spots = 0, 0, []
        row_ok = near(a, (0xF0, 0xF0, 0xF0), 6)
        # these buffs fill from the bottom, so their lowest rows are white for the full width of the icon
        base = [np.convolve(row_ok[yy].astype(np.int32), np.ones(32, np.int32), "valid") == 32 for yy in range(21, 27)]
        base = np.logical_or.reduce(base)
        cols = np.arange(len(base))
        base &= (np.minimum(cols % 38, -cols % 38) <= 6) & (cols < w // 2 - 200)  # icons sit side by side from the left edge
        row_ok &= np.convolve(np.pad(base, (0, w - len(base))).astype(np.int32), np.ones(38, np.int32))[:w].astype(bool)
        for _ in range(3):  # melody, haste and coconut haste share a shape
            hit = None
            for yy in range(14, 30):
                run = np.convolve(row_ok[yy, x:].astype(np.int32), np.ones(10, np.int32), "valid") == 10
                if run.any():
                    p = x + int(run.argmax())
                    if hit is None or p < hit[0]:
                        hit = (p, yy)
            if hit is None:
                break
            hx, hy = hit
            dark = near(a[max(0, hy - 14):hy + 1, hx + 2:hx + max(16, 2 * hy - 24)], (0x24, 0x24, 0x24), 12)
            if not (dark.size and (cv2.erode(dark.astype(np.uint8), np.ones((2, 3), np.uint8)).any())):
                haste += 1
                spots.append(hit)
            x = hx + 36  # icons are 38 wide
            if x >= w - 10:
                break
        stacks = self.haste()
        if stacks > 0:
            self._haste, self._haste_at = stacks, time.monotonic()
        elif self._haste_at > time.monotonic() - 1.5:  # its icon is drawn larger for a moment after it was renewed, and moves along
            stacks = self._haste
        elif stacks < 0 or spots:
            stacks = 1
        strip = a[24:29]
        plus = near(a[25:28], (0x4C, 0xDB, 0xED), 3)
        plus = any(np.convolve(r.astype(np.int32), np.ones(20, np.int32), "valid").max(initial=0) == 20 for r in plus)
        bear = any(find(strip, BUFF[k], 7) for k in BUFF if k.startswith("Bear"))
        return stacks, haste >= 2, bear, plus, bool(find(strip, BUFF["Oil"], 5)), bool(find(strip, BUFF["Smoothie"], 5))


def buffed_speed(base, buffs):
    """In-game speed formula. base is the speed shown in the stats page without buffs."""
    stacks, coconut, bear, plus, oil, smoothie = buffs
    perm = 1.0
    for m in (1.265, 1.15, 1.1):  # Gifted Hasty and Hasty Guard multiply temporary bonuses too
        if abs(base / m - round(base / m)) < 0.006 and abs(base - round(base)) > 0.004:
            perm = m
            break
    v = (base / perm + (10 if coconut else 0) + (4 if bear else 0)) * perm
    return v * (1 + 0.1 * stacks) * (2 if plus else 1) * (1.2 if oil else 1) * (1.25 if smoothie else 1)
