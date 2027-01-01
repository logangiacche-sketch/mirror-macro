"""The blender queue: what to craft next, what is missing for it, and doing it in the game."""
import math
import re

import cv2
import numpy as np

from . import data as D
from .movement import Halt, Interrupted
from .vision import _load, find, match, read_amount

EACH = 300  # seconds the blender needs for one item
JELLY = 1_000_000  # honey for one royal jelly at most: 250,000 for the first, 10,000 more for each one after it
RECOUNT = 1200  # seconds after which it looks in the inventory again
RETRY = 1800  # seconds something that did not work is left alone
TEN = ("gumdrops", "moon_charm")  # one ticket finishes ten of these, and one of anything else

# what the blender makes, in the words of the wiki: key -> (name, {ingredient: amount})
RECIPES = {
    "red_extract": ("Red Extract", dict(royal_jelly=10, strawberry=50)),
    "blue_extract": ("Blue Extract", dict(royal_jelly=10, blueberry=50)),
    "enzymes": ("Enzymes", dict(royal_jelly=10, pineapple=50)),
    "oil": ("Oil", dict(royal_jelly=10, sunflower_seed=50)),
    "glue": ("Glue", dict(royal_jelly=10, gumdrops=50)),
    "tropical_drink": ("Tropical Drink", dict(coconut=10, enzymes=2, oil=2)),
    "gumdrops": ("Gumdrops", dict(pineapple=3, strawberry=3, blueberry=3)),
    "moon_charm": ("Moon Charm", dict(royal_jelly=1, pineapple=5, gumdrops=5)),
    "glitter": ("Glitter", dict(moon_charm=25, magic_bean=1)),
    "star_jelly": ("Star Jelly", dict(royal_jelly=100, glitter=3)),
    "purple_potion": ("Purple Potion", dict(neonberry=3, red_extract=3, blue_extract=3, glue=3)),
    "soft_wax": ("Soft Wax", dict(honeysuckle=5, oil=1, enzymes=1, royal_jelly=10)),
    "hard_wax": ("Hard Wax", dict(soft_wax=3, enzymes=3, bitterberry=33, royal_jelly=33)),
    "swirled_wax": ("Swirled Wax", dict(hard_wax=3, soft_wax=9, purple_potion=6, royal_jelly=3333)),
    "caustic_wax": ("Caustic Wax", dict(hard_wax=5, enzymes=5, neonberry=25, royal_jelly=5252)),
    "field_dice": ("Field Dice", dict(soft_wax=1, whirligig=1, red_extract=1, blue_extract=1)),
    "smooth_dice": ("Smooth Dice", dict(field_dice=3, soft_wax=3, whirligig=3, oil=3)),
    "loaded_dice": ("Loaded Dice", dict(smooth_dice=3, hard_wax=3, oil=3, glue=1)),
    "super_smoothie": ("Super Smoothie", dict(neonberry=3, star_jelly=3, purple_potion=3, tropical_drink=6)),
    "turpentine": ("Turpentine", dict(super_smoothie=10, caustic_wax=10, star_jelly=100, honeysuckle=1000)),
}
# what goes in: key -> (name, where Mirror gets it). field: gathered there, the best one first. use: a dispenser
RAW = {
    "royal_jelly": ("Royal Jelly", {}),
    "sunflower_seed": ("Sunflower Seed", dict(field="Sunflower")),
    "pineapple": ("Pineapple", dict(field="Pineapple")),
    "strawberry": ("Strawberry", dict(field="Strawberry", use="strawberry")),
    "blueberry": ("Blueberry", dict(field="Blue Flower", use="blueberry")),
    "coconut": ("Coconut", dict(field="Coconut", use="coconut")),
    "neonberry": ("Neonberry", {}), "bitterberry": ("Bitterberry", {}), "honeysuckle": ("Honeysuckle", {}),
    "whirligig": ("Whirligig", {}), "magic_bean": ("Magic Bean", {}),
}
NAMES = {k: v[0] for k, v in {**RAW, **RECIPES}.items()}
SHOTS = _load("blender.json")  # pieces of the blender window


def art(key):
    return key.replace("_", "")


# planning ----------------------------------------------------------------------
def fresh(state):
    """The blender's part of the run state, with everything in it."""
    b = state.setdefault("blender", {})
    for k, v in dict(queue=[], stock={}, counted=0.0, making=None, spent=0, tickets=0, hold={}, note="").items():
        b.setdefault(k, v)
    return b


def left(q):
    return max(0, q["amount"] - q["made"])


def plan(b):
    """What the queue comes down to: (steps, lack, need). steps: [(item, amount)] in the order to craft them.
    lack: things it cannot make that are missing. need: everything it takes, whether you have it or not."""
    have, steps, lack, need = dict(b["stock"]), [], {}, {}
    inside = dict(b["making"] or dict(item="", n=0))  # what is being blended counts as made
    if inside["n"] and not inside.get("goal"):
        have[inside["item"]] = have.get(inside["item"], 0) + inside["n"]

    def make(item, n):
        for k, each in RECIPES[item][1].items():
            want = each * n
            need[k] = need.get(k, 0) + want
            got = min(have.get(k, 0), want)
            have[k] = have.get(k, 0) - got
            if want > got:
                if k in RECIPES:
                    make(k, want - got)
                else:
                    lack[k] = lack.get(k, 0) + want - got
        steps.append((item, n))
    for q in b["queue"]:
        n = left(q)
        if inside.get("goal") and q["item"] == inside["item"]:
            took_off = min(n, inside["n"])
            n, inside["n"] = n - took_off, inside["n"] - took_off
        for _ in range(3):  # a few batches one by one, so the first ones are done early, and then the rest at once
            if n > 0:
                make(q["item"], min(n, q["batch"]))
                n -= q["batch"]
        if n > 0:
            make(q["item"], n)
    return steps, lack, need


def batches(b, now):
    """The next batch of everything in the queue, in order: (steps, lack) to make just that many, with what you have."""
    m = b["making"] or dict(item="", n=0)
    inside = m["n"] if m.get("goal") else 0
    for q in b["queue"]:
        n = left(q)
        if inside and q["item"] == m["item"]:  # what is in the blender now is not asked for again
            off = min(n, inside)
            n, inside = n - off, inside - off
        n = min(n, q["batch"])
        if n > 0 and b["hold"].get(q["item"], 0) <= now:
            steps, lack, _ = plan(dict(b, queue=[dict(q, amount=n, made=0)], making=None if m.get("goal") else b["making"]))
            yield steps, lack


def price(item, n):
    """How many tickets it takes to finish these at once."""
    return math.ceil(n / 10) if item in TEN else n


def sped(cfg, item):
    """Whether tickets are to be used on this item."""
    return cfg["tickets"] and (cfg["ticket_for"] == "all" or item in TEN)


def full_tens(b, item, n, steps):
    """Ten cost as much as one: how many to make so that no part of a ticket is lost.
    Never more than was asked for of the item itself, and never with something another part of the batch needs."""
    if item not in TEN:
        return n
    more = min(100, 10 * math.ceil(n / 10))
    if is_goal(b, item):
        more = min(more, sum(left(q) for q in b["queue"] if q["item"] == item))
    other = {}
    for i, m in steps:
        for k, each in RECIPES[i][1].items() if i != item else ():
            other[k] = other.get(k, 0) + each * m
    fits = min((b["stock"].get(k, 0) - other.get(k, 0)) // each for k, each in RECIPES[item][1].items())
    return more if fits >= more else n


def next_job(b, now, can=lambda k: False, tens=False):
    """What to do for the queue right now: ("craft", item, amount), ("get", {supply: how many are missing}) or None.
    A batch is only started whole. What it lacks is fetched first, as long as can(supply) says there is a way.
    When there is no way, it makes as many as it can and goes on to the next thing in the queue.
    tens: tickets are used, so fill them up."""
    for steps, lack in batches(b, now):
        ways = {k: n for k, n in lack.items() if can(k)}
        part = None
        for item, n in steps:
            if b["hold"].get(item, 0) > now:
                continue
            n = min(n, 100)
            have = min(b["stock"].get(k, 0) // each for k, each in RECIPES[item][1].items())
            if have >= n:
                return "craft", item, full_tens(b, item, n, steps) if tens else n
            if have > 0:
                part = part or ("craft", item, have)
        if ways:
            return "get", ways
        if part and lack:
            return part
        if b["making"] and not b["making"].get("goal"):
            return None  # a part of this batch is in the blender
    return None


def next_craft(b, now, can=lambda k: False, tens=False):
    """(item, amount) that can go into the blender right now, or None."""
    job = next_job(b, now, can, tens)
    return job[1:] if job and job[0] == "craft" else None


def jelly_left(b, cfg):
    """How many royal jellies fit in what may still be spent, counting the highest price for each."""
    return max(0, int((cfg["jelly_honey"] * 1e6 - b["spent"]) // JELLY)) if cfg["buy_jelly"] else 0


def jelly_to_buy(b, cfg, now=0.0):
    """How many royal jellies the next batch still needs, as far as the honey you allow reaches."""
    lack = next((lack["royal_jelly"] for _, lack in batches(b, now) if lack.get("royal_jelly")), 0)
    return min(lack, jelly_left(b, cfg))


def took(b, item, n):
    """These went into the blender."""
    for k, each in RECIPES[item][1].items():
        b["stock"][k] = max(0, b["stock"].get(k, 0) - each * n)


def finished(b, now):
    """What was in the blender is done and yours."""
    m, b["making"] = b["making"], None
    if not m:
        return None
    b["stock"][m["item"]] = b["stock"].get(m["item"], 0) + m["n"]
    q = next((q for q in b["queue"] if q["item"] == m["item"] and left(q)), None)
    if q and m.get("goal"):
        q["made"] += min(m["n"], left(q))
        b["stock"][m["item"]] -= m["n"]  # these are what you asked for, not something to use up
    return m


def is_goal(b, item):
    """True when an amount of this item is asked for itself, and not only as part of something above it in the queue."""
    q = next((q for q in b["queue"] if left(q)), None)
    return bool(q and q["item"] == item) or not any(item in _parts(q["item"]) for q in b["queue"] if left(q)) and any(q["item"] == item and left(q) for q in b["queue"])


def _parts(item):
    out = set()
    for k in RECIPES.get(item, ("", {}))[1]:
        out |= {k} | _parts(k)
    return out


def view(state, cfg, now):
    """What the interface shows."""
    b = fresh(state)
    steps, lack, need = plan(b)
    todo = {}
    for item, n in steps:
        todo[item] = todo.get(item, 0) + n
    rows, short = [], next((lack for _, lack in batches(b, now)), {})
    for k in sorted(need, key=lambda k: (k in RECIPES, k != "royal_jelly", NAMES[k])):
        where = RAW.get(k, ("", {}))[1]
        how = "Crafted" if k in RECIPES else "Bought with honey" if k == "royal_jelly" and cfg["buy_jelly"] else "Gathered in " + where["field"] if where and cfg["gather"] else "You need to get this"
        rows.append(dict(key=k, name=NAMES[k], pic=art(k), need=need[k], have=b["stock"].get(k, 0), lack=lack.get(k, 0), craft=todo.get(k, 0) if k in RECIPES else 0, how=how))
    return dict(queue=[dict(q, name=NAMES[q["item"]], pic=art(q["item"])) for q in b["queue"]], rows=rows, crafts=sum(todo.values()),
                seconds=sum(todo.values()) * EACH, making=b["making"] and dict(b["making"], name=NAMES[b["making"]["item"]]),
                short=[dict(name=NAMES[k], pic=art(k), n=n) for k, n in short.items()], spent=b["spent"], tickets=b["tickets"], ticket_cost=sum(price(k, n) for k, n in todo.items() if sped(dict(cfg, tickets=True), k)), jelly_cost=lack.get("royal_jelly", 0) * JELLY, counted=b["counted"], note=b["note"], way=bool(state.get("jelly_way")))


def edit(state, action, *a):
    """Change the queue from the interface."""
    b = fresh(state)
    whole = lambda v, lo, hi: max(lo, min(hi, int(v)))
    if action == "add":
        item, amount, batch = a
        if item not in RECIPES:
            raise ValueError("The blender cannot make that.")
        if len(b["queue"]) >= 20:
            raise ValueError("You can queue up to 20 things.")
        b["queue"].append(dict(item=item, amount=whole(amount, 1, 9999), batch=whole(batch, 1, 100), made=0))
    elif action == "change":
        q, key, v = b["queue"][int(a[0])], a[1], a[2]
        if key not in ("amount", "batch"):
            raise ValueError("Unknown setting.")
        q[key] = whole(v, 1, 9999 if key == "amount" else 100)
    elif action == "remove":
        b["queue"].pop(int(a[0]))
    elif action == "move":
        i, j = int(a[0]), int(a[1])
        b["queue"].insert(max(0, j), b["queue"].pop(i))
    elif action == "stock":
        if a[0] not in NAMES:
            raise ValueError("Unknown item.")
        b["stock"][a[0]] = whole(a[1], 0, 10**9)
    elif action == "recount":
        b["counted"], b["hold"], b["note"] = 0.0, {}, ""
    elif action == "spent":
        b["spent"] = 0
    elif action == "tickets":
        b["tickets"] = 0
    elif action == "forget_way":
        state.pop("jelly_way", None)
    else:
        raise ValueError("Unknown action.")


# in the game ---------------------------------------------------------------------
class Blending:
    """The jobs of the queue. e: the engine that runs them."""

    def __init__(self, engine):
        self.e = engine
        self.fetched = False  # something came from a dispenser since the last count

    @property
    def b(self):
        return fresh(self.e.store.state)

    def stale(self):
        """Whether the supplies have to be counted before the queue can go on."""
        e, b = self.e, self.b
        return bool(e.cfg()["blender"]["enabled"] and e.ocr.engine and (b["making"] or any(left(q) for q in b["queue"]))
                    and e.now() - b["counted"] > RECOUNT and e.now() >= max(e.skip.get("blend_count", 0), b["hold"].get("blend_count", 0)))

    def step(self):
        """The next job as (key, label, function), or None."""
        e, b, now = self.e, self.b, self.e.now()
        cfg = e.cfg()["blender"]
        if not cfg["enabled"] or not (b["making"] or any(left(q) for q in b["queue"])):
            return None
        ok = lambda k: now >= max(e.skip.get(k, 0), b["hold"].get(k, 0))
        if now - b["counted"] > RECOUNT and ok("blend_count"):
            return "blend_count", "Counting blender supplies", self.count
        busy = b["making"] and b["making"]["until"] > now
        job = next_job(b, now, self.can, cfg["tickets"])
        if self.fetched and not (job and job[0] == "get" and self.near_by(job[1])) and ok("blend_count"):  # first to all dispensers that are ready, then one look
            return "blend_count", "Counting blender supplies", self.count
        craft = job[1:] if job and job[0] == "craft" else None
        if not busy and (b["making"] or craft) and ok("blend"):
            return "blend", f"Blender: {NAMES[craft[0]]}" if craft else "Emptying the blender", self.blend
        if not job or job[0] != "get":
            return None
        lack = job[1]
        if "royal_jelly" in lack:
            return "jelly", f"Buying {jelly_to_buy(b, cfg, now):,} Royal Jelly", self.buy
        use = self.near_by(lack)
        if use:
            return "use:" + use, f"Blender supplies: {D.COLLECT[use]['name']}", lambda: self.dispense(use)
        k = max(lack, key=lack.get)
        return "blend_gather:" + k, f"Blender supplies: {lack[k]:,} {NAMES[k]}", lambda: self.gather(k, lack[k])

    def near_by(self, lack):
        """A dispenser that is ready and gives one of these, or None."""
        return next((u for k in lack if (u := RAW[k][1].get("use")) and self.usable(u)), None)

    def usable(self, use):
        e = self.e
        return e.ready(use, D.COLLECT[use]["cooldown"]) and e.now() >= max(e.skip.get("use:" + use, 0), self.b["hold"].get("use:" + use, 0))

    def can(self, k):
        """Whether Mirror can get this supply by itself right now."""
        e, b, cfg = self.e, self.b, self.e.cfg()["blender"]
        ok = lambda key: e.now() >= max(e.skip.get(key, 0), b["hold"].get(key, 0))
        if k == "royal_jelly":
            return bool(jelly_left(b, cfg) and e.store.state.get("jelly_way") and ok("jelly"))
        way = RAW[k][1]
        return bool(cfg["gather"] and (way.get("field") and ok("blend_gather:" + k) or way.get("use") and self.usable(way["use"])))

    def due(self):
        """Something to take out of the blender, and more to put in."""
        b, now = self.b, self.e.now()
        return bool(self.e.cfg()["blender"]["enabled"] and b["making"] and b["making"]["until"] <= now and now >= max(self.e.skip.get("blend", 0), b["hold"].get("blend", 0)))

    def dispense(self, use):
        self.e.collect(use)
        self.fetched = True

    def gather(self, k, n):
        e = self.e
        field = RAW[k][1]["field"]
        slot = dict(e.cfg()["gather"]["field_defaults"][field], mode="ai")

        def stop():
            self.b["counted"] = 0.0  # what it picks up here is counted while the bees make honey afterwards, so the inventory opens once
            return self.called_away()
        e.gather(slot, e.cfg()["blender"]["minutes"], f"{n:,} {NAMES[k]} needed for the blender", stop=stop, need=self.tokens(k))  # nothing goes before the queue

    def called_away(self):
        """Why to stop gathering supplies early, or None."""
        name = self.e.override()
        return f"{name} is ready" if name else "The blender is done" if self.due() else None

    def tokens(self, k):
        """The tokens to go for while gathering this: the supply itself, and whatever else the queue is short of.
        What it would have to craft, such as Enzymes, can lie there ready-made. The detector calls that other items."""
        steps, lack, _ = plan(self.b)
        parts = {p for q in self.b["queue"] if left(q) for p in _parts(q["item"])}
        return {i if i in D.TOKENS else "unknown" for i in {k, *lack, *(i for i, _ in steps if i in parts)}}

    def count(self):
        """Read how many of each supply you have from the inventory."""
        e, b = self.e, self.b
        if not e.ocr.engine:
            b["counted"], b["note"] = e.now(), "Windows text recognition is missing, so type in what you have."
            return
        if not e.at_hive:
            e.reset()
        want = {k for q in b["queue"] for k in _parts(q["item"])}
        if not e.items.count():  # that reads everything at once, for the report as well
            self.take_stock(want, *self.read_stock(want))
        e.say("info", "Counted blender supplies", ", ".join(f"{b['stock'].get(k, 0):,} {NAMES[k]}" for k in sorted(want))[:300])

    def heard(self, names, seen, sure=False):
        """The whole inventory was just read: {name: amount}, and every name in it. sure: it was opened for this, so what could
        not be read now will not be read a second time either."""
        b = self.b
        want = {k for q in b["queue"] for k in _parts(q["item"])}
        if self.e.cfg()["blender"]["enabled"] and want and (sure or all(NAMES[k] in names or NAMES[k] not in seen for k in want)):
            self.take_stock(want, {k: names[NAMES[k]] for k in want if NAMES[k] in names}, {k for k in want if NAMES[k] in seen})

    def take_stock(self, want, got, seen):
        e, b = self.e, self.b
        self.fetched = False
        for k in want:
            if k in got:
                b["stock"][k] = got[k]
            elif k not in seen:
                b["stock"][k] = 0  # not in the list, so there are none
        for q in b["queue"]:  # the ones you asked for are not there to be used up
            if q["item"] in got:
                b["stock"][q["item"]] = max(0, b["stock"][q["item"]] - q["made"])
        blind = sorted(NAMES[k] for k in seen if k not in got)
        b["counted"], b["note"] = e.now(), f"Could not read how many you have of: {', '.join(blind)}. Type it in." if blind else ""
        e.store.save_state()

    def read_stock(self, want):
        """Go down the inventory once: ({item: amount}, items that are in it)."""
        e, got, read, seen = self.e, {}, {}, set()
        for lines in e.bag():
            for k in want:
                y = row_of(lines, NAMES[k])
                if y is not None:
                    seen.add(k)
                    a, top = e.bag_view
                    n = read_amount(a, y - top)
                    if n is not None:
                        read.setdefault(k, []).append(n)
                    n = amount_at(lines, y)
                    if n is not None:
                        got[k] = n
        got.update({k: max(v, key=v.count) for k, v in read.items()})
        e.menu(None)
        return got, seen

    def reach(self):
        """Travel to the blender and open it."""
        e = self.e
        e.to_pad("gtc", "blender", "the blender", lambda text: "blend" in text)  # the game next to it costs 500,000 honey
        e.press_e()
        e.w.rest(0.5)

    def try_route(self):
        """Only the way there: open the blender's window, close it again and go home. Nothing is put in or taken out."""
        self.reach()
        self.e.say("good", "Reached the blender", "Nothing was put in or taken out")
        self.e.w.rest(1)
        self.close()
        self.e.reset()

    def click(self, dx, dy):
        w, h = self.e.s.size()
        self.e.g.click(w // 2 + dx, int(h * 0.48) + dy)
        self.e.w.rest(0.15)

    def sees(self, name, width=553, height=400, tol=12):
        w, h = self.e.s.size()
        a = self.e.g.grab(w // 2 - 275, int(h * 0.48) - 220, width, height)
        if find(a, SHOTS[name], tol) is not None:
            return True
        return name in ("cancel", "busy", "done") and self.button(a[300:]) == name

    def button(self, a):
        """What the buttons at the bottom of the window say, by their text and colour: cancel, busy, done or None.
        It is red with End while it works, and green once it is ready."""
        if not a.size:
            return None
        text = " ".join(l[0] for l in self.e.ocr.read(a)).lower()
        if "cancel" in text:
            return "cancel"
        if not re.search(r"\bend\b", text):
            return None
        b, g, r = (a[:, :, i].astype(int) for i in range(3))
        return "busy" if ((r - g > 100) & (r - b > 100)).sum() > ((g - r > 70) & (g - b > 70)).sum() else "done"

    def page(self):
        """The item the blender shows: the one whose picture fits best. The game's icons change a little now and then."""
        w, h = self.e.s.size()
        a = self.e.g.grab(w // 2 - 275, int(h * 0.48) - 220, 170, 245)
        err, item = min((match(a, SHOTS[k])[0], k) for k in RECIPES)
        return item if err < 22 else None

    def showing(self):
        """Whether the window of the blender is open: its red cross, and the blue bar next to it."""
        w, h = self.e.s.size()
        a = self.e.g.grab(w // 2 - 270, int(h * 0.48) - 212, 200, 24).astype(int)
        if a.shape[:2] != (24, 200):
            return False
        b, g, r = a[:, :, 0], a[:, :, 1], a[:, :, 2]
        cross, bar = (r - g > 100) & (r - b > 100), (b - r > 100) & (b - g > 50)
        return bool(cross[:, :48].mean() > 0.4 and bar[:, 70:].mean() > 0.4)

    def close(self):
        self.click(-250, -200)
        self.e.w.rest(0.3)

    def blend(self):
        """Take out what is done and put the next thing in."""
        e, b = self.e, self.b
        self.reach()
        if self.sees("cancel"):  # somebody left it at the question how many
            self.click(230, 130)
            e.w.rest(0.5)
        if self.sees("busy") and not (b["making"] and self.speed_up()):
            self.close()
            b["hold"]["blend"] = e.now() + 600
            if b["making"]:
                b["making"]["until"] = e.now() + 600
            b["note"] = "The blender is still working. Looking again in 10 minutes."
            e.say("info", "The blender is still busy", "Looking again in 10 minutes", hook=True)
            return self.leave()
        b["note"] = ""
        for _ in range(60):  # with tickets the next thing goes in right away
            if self.sees("done"):
                self.click(-120, 120)
                e.w.rest(0.8)
            m = finished(b, e.now())  # with nothing left in it, it was already taken out by hand
            if m:
                e.stats.add("blended", m["n"], NAMES[m["item"]])
                e.say("good", f"Blended {m['n']} {NAMES[m['item']]}", self.progress(), hook=True, pic=art(m["item"]))
                e.store.save_state()
            craft = next_craft(b, e.now(), self.can, e.cfg()["blender"]["tickets"])
            if not craft or not self.start(*craft) or not self.speed_up(True):
                break
        self.close()
        self.leave()

    def asked(self, box=False):
        """The number of tickets on the yellow button of the window, or in the question that follows it. Read twice, or None."""
        w, h = self.e.s.size()
        a = self.e.g.grab(w // 2 - 200, h // 2 - 95, 400, 90) if box else self.e.g.grab(w // 2 + 12, int(h * 0.48) + 86, 250, 90)
        ink = np.where(a.min(axis=2) > 170, 0, 255).astype(np.uint8)  # white letters on yellow are hard to read as they are
        a = cv2.cvtColor(cv2.copyMakeBorder(ink, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255), cv2.COLOR_GRAY2BGR)
        got = [re.search((r"blending" if box else r"up") + r"\s*for\s*([\dIl|O,]+)\s*tick", " ".join(l[0] for l in self.e.ocr.read(a, k)), re.I) for k in (2, 3)]
        got = [re.sub(r"\D", "", m[1].translate(str.maketrans("IilL|Oo", "1111100"))) for m in got if m]  # a lone 1 is read as the letter I
        return int(got[0]) if len(got) == 2 and got[0] and got[0] == got[1] else None

    def speed_up(self, just=False):
        """Finish what is in the blender with tickets. True when it is done. Only pays the price it expects, and never more than you allow.
        just: it was started right now, so the price has to be exactly that. Later it can be lower."""
        e, b = self.e, self.b
        cfg, m = e.cfg()["blender"], b["making"]
        if not sped(cfg, m["item"]):
            return False
        most = price(m["item"], m["n"])
        if b["tickets"] + most > cfg["ticket_max"]:
            if b["note"] != (note := f"No tickets used: {b['tickets']} of {cfg['ticket_max']} are spent, and this needs {most}."):
                b["note"] = note
                e.say("info", "Blending without tickets", note)
            return False
        n = self.asked()
        if not n or n > most or just and n != most:
            e.say("warn", "No tickets used", f"The button should say {most}, but " + (f"it says {n}" if n else "it could not be read"), shot=True)
            return False
        self.click(136, 130)
        for _ in range(8):  # "Complete blending for 1 Ticket?"
            e.w.rest(0.3)
            if e.dialog_open():
                break
        if self.asked(True) != n:
            e.dialog(False)
            e.say("warn", "No tickets used", f"The game did not ask for the {n} it showed on the button", shot=True)
            return False
        b["tickets"] += n  # counted before the click, so it can never spend more than you allow
        e.store.save_state()
        e.dialog(True)
        for _ in range(12):
            e.w.rest(0.4)
            if self.sees("done") or not self.sees("busy") and self.page():
                m["until"] = e.now()
                e.say("good", f"Used {n} ticket{'' if n == 1 else 's'} on {m['n']} {NAMES[m['item']]}", f"{b['tickets']} of {cfg['ticket_max']} spent", pic="ticket")
                return True
        b["tickets"] -= n
        e.dialog(False)
        e.say("warn", "The tickets were not taken", "Maybe you do not have enough. It blends at the normal speed")
        return False

    def leave(self):
        self.e.store.save_state()
        self.e.reset()

    def goals(self):
        """[(item, made, how many you want)] for the reports."""
        return [(NAMES[q["item"]], q["made"], q["amount"]) for q in self.b["queue"]]

    def progress(self):
        return ", ".join(f"{q['made']} of {q['amount']} {NAMES[q['item']]}" for q in self.b["queue"][:4])

    def start(self, item, n):
        """The window is open: find the item, choose how many, and confirm."""
        e, b = self.e, self.b
        for _ in range(60):
            if self.page() == item:
                break
            self.click(230, 110)
            e.w.rest(0.1)
        else:
            self.close()
            raise Halt(f"{NAMES[item]} was not found in the blender")
        e.w.rest(0.2)
        if self.sees("short"):  # the game says something is missing, so the count was wrong
            b["counted"], b["hold"][item] = 0.0, e.now() + RETRY
            b["note"] = f"The blender says you do not have enough for {NAMES[item]}."
            e.say("warn", f"Not enough for {NAMES[item]}", "Counting your supplies again")
            return False
        self.click(0, 130)
        for _ in range(n - 1):
            self.click(-60, 140)
        e.w.rest(0.2)
        self.click(70, 130)
        e.w.rest(0.7)
        if not self.sees("busy"):
            self.close()
            raise Halt(f"The blender did not start on {NAMES[item]}")
        goal = is_goal(b, item)
        took(b, item, n)
        b["making"] = dict(item=item, n=n, until=e.now() + n * EACH, goal=goal)
        e.say("good", f"Blending {n} {NAMES[item]}", f"Done in {math.ceil(n * EACH / 60)} min", hook=True, pic=art(item))
        return True

    # royal jelly -------------------------------------------------------------------
    def buy(self):
        """Buy royal jelly with honey. Only presses Buy when the window shows exactly the amount it asked for."""
        e, b = self.e, self.b
        n = jelly_to_buy(b, e.cfg()["blender"], e.now())
        try:
            self.walk_way()
            if "jelly" not in e.s.prompt_text().lower():
                raise Halt("This is not the Royal Jelly Shop. Show Mirror the way again.")
            before = e.s.honey_total()
            e.press_e()
            e.w.rest(0.8)
            lines = self.shop()
            box = next((l for l in lines if re.fullmatch(r"[x×]?\s*\d[\d,]*", l[0].strip())), None)
            if not box:
                raise Halt("The amount in the Royal Jelly Shop could not be read")
            self.tap(box)
            for k in ["backspace"] * 10 + list(str(n)):
                e.g.press(k)
            e.w.rest(0.4)
            lines = self.shop()
            shown = any(re.sub(r"\D", "", l[0]) == str(n) and re.fullmatch(r"[x×]?\s*\d[\d,]*", l[0].strip()) for l in lines)
            button = next((l for l in lines if re.match(r"(buy|purchase)\b", l[0].strip(), re.I)), None)
            if not shown or not button:
                raise Halt("The Royal Jelly Shop did not show the right amount, so nothing was bought")
            b["spent"] += n * JELLY  # counted before the click, so it can never spend more than you allow
            e.store.save_state()
            self.tap(button)
            e.w.rest(1)
        except Halt as err:
            b["hold"]["jelly"], b["note"] = e.now() + RETRY, str(err)
            e.g.release_all()
            e.say("warn", "Royal Jelly was not bought", str(err), hook=True, shot=True)
            return self.leave()
        after = e.s.honey_total()
        if before and after and n * 250_000 <= before - after < n * JELLY:
            b["spent"] -= n * JELLY - (before - after)  # it was cheaper than that
        b["hold"]["jelly"], b["counted"] = e.now() + 60, 0.0
        e.say("good", f"Bought {n:,} Royal Jelly", f"{b['spent']:,} honey spent so far", hook=True, pic="royaljelly")
        self.leave()

    def shop(self):
        """The text in the middle of the screen: [(text, x, y, w, h)] in window pixels."""
        w, h = self.e.s.size()
        x0, y0 = max(0, w // 2 - 400), int(h * 0.2)
        return [(t, x0 + x, y0 + y, tw, th) for t, x, y, tw, th in self.e.ocr.read(self.e.g.grab(x0, y0, min(w, 800), int(h * 0.65)))]

    def tap(self, line):
        _, x, y, w, h = line
        self.e.g.click(x + w // 2, y + h // 2)
        self.e.w.rest(0.3)

    def walk_way(self):
        """From the cannon to the Royal Jelly Shop, the way you showed."""
        e, most = self.e, self.e.cfg()["general"]["pad_retries"]
        for n in range(most + 1):
            if not e.at_hive:
                e.reset()
            e.convert()
            e.at_hive, e.place, e.w.at_pad = False, None, None
            e.set_detail("Walking to the Royal Jelly Shop")
            try:
                e.w.play([["ramp"], ["cannon"], *e.store.state["jelly_way"]], "walk")
                e.w.anchor()
                if e.wait_prompt() and "jelly" in e.s.prompt_text().lower():
                    return
            except Halt:
                if e.s.disconnected():
                    raise
            if n < most:
                e.say("info", "Missed the Royal Jelly Shop", f"Going there again ({n + 1} of {most})")
        raise Halt("The way you showed did not end at the Royal Jelly Shop")

    def learn(self):
        """Go to the cannon, then remember every key you press on your way to the shop."""
        e = self.e
        e.set_task("Learning the way", "Going to the red cannon first")
        e.reset()
        e.at_hive, e.w.at_pad = False, None
        e.w.play([["ramp"], ["cannon"]], "walk")
        e.set_detail("Your turn: walk to the Royal Jelly Shop with W A S D, Space and the , . keys, then press E")
        e.say("info", "Walk to the Royal Jelly Shop", "Use W A S D, Space and the , . keys. Press E when you are there")
        way = record(e.g.pressed, e.now, e.w.sleep, e.w.current_speed, e._check)
        if way is None:
            raise Halt("No key was pressed for a while, so the way was not kept")
        if "jelly" not in e.s.prompt_text().lower() + " ".join(l[0] for l in self.shop()).lower():
            raise Halt("That is not the Royal Jelly Shop, so the way was not kept. Its name has to show at the top of the screen")
        e.store.state["jelly_way"] = way
        self.b["hold"].pop("jelly", None)
        e.store.save_state()
        e.say("good", "Mirror knows the way to the Royal Jelly Shop", f"{sum(o[1] for o in way if o[0] == 'dist'):.0f} tiles on foot")


def record(pressed, now, sleep, speed, check=lambda: None, limit=240):
    """Turn what somebody presses into a route. Ends at E. None when nothing happens for 45 seconds."""
    move, ops, held, was = ("forward", "back", "left", "right"), [], set(), {}
    t0 = last = active = now()
    while now() - t0 < limit:
        check()
        sleep(0.008)
        t = now()
        down = {k for k in (*move, "jump", "cam_left", "cam_right", "use") if pressed(k)}
        if down != held:
            gap, last = t - last, t
            if held & set(move):
                ops.append(["dist", round(gap * speed() / 4, 3)])
            elif ops:
                ops.append(["sleep", round(gap * 1000)])
            for k in sorted(held - down):
                if k in (*move, "jump"):
                    ops.append(["up", k])
            for k in sorted(down - held):
                if k == "use":
                    ops += [["up", m] for m in sorted(down & held) if m in (*move, "jump")]
                    return ops
                if k.startswith("cam"):  # turned while standing still, or the turn itself would take it further
                    on = [o[1] for o in ops if o[0] == "down" and o[1] in down & set(move)]
                    on = [m for m in dict.fromkeys(on) if m in held]
                    ops += [*(["up", m] for m in on), ["press", k, 1], *(["down", m] for m in on)]
                else:
                    ops.append(["down", k])
            held, active = down, t
        elif not held and t - active > 45:
            return None
    return None


def named(want, text):
    """Whether this text holds the name, with one letter misread or missing when the name is long enough to tell."""
    if want in text:
        return True
    if len(want) < 9 or abs(len(text) - len(want)) > 1:
        return False
    k = next((i for i, (a, b) in enumerate(zip(want, text)) if a != b), min(len(want), len(text)))
    return want[k + (len(want) >= len(text)):] == text[k + (len(text) >= len(want)):]


def row_of(lines, name):
    """The y of an item's name in the inventory."""
    want = re.sub(r"[^a-z]", "", name.lower())
    for text, x, y, w, h in lines:
        t = re.sub(r"[^a-z]", "", text.lower())
        if t in (want, want + "s", want.rstrip("s")) or len(t) <= len(want) + 1 and named(want, t):
            return y + h // 2
    return None


def amount_at(lines, y):
    """The number next to a name: 'x1,819' or '162/200'."""
    best = None
    for text, x, ty, w, h in lines:
        m = re.fullmatch(r"[x×X]?\s*(\d[\d,. ]*)(?:\s*/\s*\d+)?", text.strip())
        far = abs(ty + h // 2 - y)
        if m and far < 34 and (best is None or far < best[0]):
            best = far, int(re.sub(r"\D", "", m[1]))
    return best and best[1]
