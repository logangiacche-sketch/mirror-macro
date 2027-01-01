"""What you gained and used since Start, read from the inventory while your bees make honey.

Each look is one page of the inventory, taken in a pause that converting has anyway. When the backpack is empty before the
end of the list, the rest is read right away, so that the inventory opens and closes only once in EVERY seconds.
"""
import re

import cv2

from .movement import Halt
from .vision import read_amount, same_page

EVERY = 1200  # seconds between two rounds through the whole inventory
REST = 30  # seconds the end of a round may take after the last honey was made
STEP = 3  # turns of the wheel from one page to the next, so every item is on several pages
NARROW = 1060  # in a window smaller than this the inventory would cover the prompt that converting looks at
# planters are left out: Mirror puts those down and picks them up all the time
NAMES = ("Royal Jelly", "Star Jelly", "Ticket", "Treat", "Star Treat", "Atomic Treat", "Sunflower Seed", "Strawberry", "Blueberry", "Pineapple", "Coconut",
         "Neonberry", "Bitterberry", "Moon Charm", "Gingerbread Bear", "Gumdrops", "Jelly Beans", "Red Extract", "Blue Extract", "Oil", "Enzymes", "Glue", "Glitter",
         "Tropical Drink", "Purple Potion", "Super Smoothie", "Marshmallow Bee", "Magic Bean", "Festive Bean", "Cloud Vial", "Night Bell", "Micro-Converter",
         "Honeysuckle", "Whirligig", "Field Dice", "Smooth Dice", "Loaded Dice", "Stinger", "Snowflake", "Present", "Puffshroom", "Ant Pass", "Robo Pass",
         "Soft Wax", "Hard Wax", "Swirled Wax", "Caustic Wax", "Turpentine", "Silver Egg", "Gold Egg", "Diamond Egg", "Mythic Egg", "Star Egg", "Basic Egg",
         "Box-O-Frogs", "Diamond Drenchers", "Comforting Vial", "Motivating Vial", "Satisfying Vial", "Refreshing Vial", "Invigorating Vial",
         "Pink Balloon", "Red Balloon", "White Balloon", "Slot Swapper", "Rascal Bee Egg")
plain = lambda text: re.sub(r"[^a-z]", "", text.lower())
KEYS = {plain(n): n for n in NAMES}
KEYS.update({k + "s": n for k, n in list(KEYS.items())} | {k[:-1]: n for k, n in KEYS.items() if k.endswith("s")})


def item_at(text):
    """The item this line of text is the name of, or None. One letter may be read wrong in the longer names."""
    t = plain(text)
    if t in KEYS:
        return KEYS[t]
    if len(t) < 7:
        return None
    near = {n for k, n in KEYS.items() if len(k) == len(t) and sum(a != b for a, b in zip(k, t)) == 1}
    return near.pop() if len(near) == 1 else None


def agreed(reads):
    """The amount most looks agree on, or None when it was seen once or they differ too much."""
    best = max(reads, key=reads.count)
    return best if reads.count(best) > 1 and reads.count(best) * 2 > len(reads) else None


class Items:
    """Goes through the inventory in small steps. e: the engine it belongs to."""

    def __init__(self, engine):
        self.e = engine
        self.reset()

    def reset(self):
        """A new session: what the first round finds is what you started with."""
        self.first, self.now, self.maybe, self.missed = {}, {}, {}, {}
        self.rounds, self.ended, self.failed = 0, 0.0, 0
        self.open = False
        self._round()

    def _round(self):
        self.turns, self.seen, self.reads, self.whole = 0, set(), {}, True

    # reading ------------------------------------------------------------------
    def wanted(self):
        e = self.e
        due = e.cfg()["status"]["items"] and e.now() - self.ended >= EVERY or e.blending.stale()
        return bool(due and self.failed < 2 and e.ocr.engine and e.s.size()[0] >= NARROW)

    def begin(self):
        """Called when converting starts and will take a while."""
        self.busy, self.open = self.wanted(), False
        if self.busy and self.e.blending.stale():
            self._round()  # the blender needs the whole list as it is now, not half of it from before

    busy = counting = False

    def count(self):
        """Read the whole inventory right now, for the blender. False when that did not work, or not in a window this small."""
        e = self.e
        if self.failed > 1 or e.s.size()[0] < NARROW:
            return False
        self._round()
        self.busy, self.open, self.counting, rounds = True, False, True, self.rounds
        try:
            while self.look():
                pass
        finally:
            self.counting = False
            self.close()
        return self.rounds > rounds

    def look(self):
        """One short step. False when there is nothing to do, so the caller waits by itself."""
        if not self.busy:
            return False
        try:
            if not self.open:
                self._show()
            else:
                self._page()
        except (Halt, ValueError, cv2.error) as x:  # converting goes on as if nothing happened
            self.failed += 1
            self.busy = False
            self.e.stats.write("warn", "Could not read your inventory", str(x))
        return True

    def _show(self):
        e = self.e
        self.open = True
        self.top, _ = e.bag_top()
        self.turns = max(0, self.turns - 2 * STEP)  # some of the last pages again, because they count from here
        if self.turns:
            e.g.wheel(-self.turns)
            e.w.rest(0.35)
        self.last, self.same, self.page = None, 0, []

    def _page(self):
        e = self.e
        _, h = e.s.size()
        a = e.g.grab(0, self.top, 306, h - self.top - 40)
        still = same_page(self.last, a)
        self.same = self.same + 1 if still else 0
        if self.same > 1:  # once is not enough, a slow computer can miss a turn of the wheel
            self._count(self.page)
            return self._finish()
        if not still:
            self.page = []
            for text, x, y, _, th in e.ocr.read(a):
                name = item_at(text)
                if name:
                    self.seen.add(name)
                    n = read_amount(a, y + th // 2)
                    if n is not None:
                        self.page.append((name, n))
            for _ in range(1 if self.turns else 2):  # what stands at the very top or bottom is on one page only, so that page counts twice
                self._count(self.page)
        self.last = a
        e.g.move(30, self.top + 50)
        e.g.wheel(-STEP)
        self.turns += STEP
        e.w.rest(0.35)

    def _count(self, page):
        for name, n in page:
            self.reads.setdefault(name, []).append(n)

    def end(self):
        """Converting is over: read the rest, keep it, and close the inventory."""
        t0 = self.e.now()
        while self.open and self.busy and self.e.now() - t0 < REST and not self.e.hurry():
            self.look()
        if self.busy and self.open and self.turns:
            self.whole, self.ended = False, self.e.now()  # the next round goes on from here
            self._take()
        self.close()

    def close(self):
        self.busy = False
        if self.open:
            self.open = False
            self.e.menu(None)

    # counting ------------------------------------------------------------------
    def _take(self):
        """What the looks agree on becomes the amount you have now."""
        got = {}
        for name, reads in self.reads.items():
            n = agreed(reads)
            if n is None and self.maybe.get(name) == reads[-1]:  # seen once, twice in a row
                n = reads[-1]
            if n is None:
                self.maybe[name] = reads[-1]
                continue
            self.maybe.pop(name, None)
            got[name] = n
            if name not in self.first:  # after a whole round without it, it is new
                self.first[name] = self.e.store.state.get("items", {}).get(name, 0) if self.rounds else n
            self.now[name] = n
        self.reads = {}
        self._tell()
        return got

    def _finish(self):
        got = self._take()
        for name in list(self.now):
            self.missed[name] = 0 if name in self.seen else self.missed.get(name, 0) + 1
            if self.missed[name] > 1:  # gone from the list two rounds in a row
                self.now[name] = 0
        if self.whole:  # read from top to bottom just now, so the blender needs no count of its own
            self.e.blending.heard(got, self.seen, self.counting)
        self.rounds, self.ended, self.busy = self.rounds + 1, self.e.now(), False
        self.e.store.state["items"] = dict(self.now)
        self.e.store.save_state()
        self._tell()
        self._round()

    def _tell(self):
        if not self.e.cfg()["status"]["items"]:
            return
        self.e.stats.found({k: (self.first[k], self.now[k]) for k in self.now if k in self.first}, self.e.now())
