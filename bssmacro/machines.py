"""The machines with a window of their own: Sticker Printer, Sticker Stack and Nectar Condenser.
Their windows are read as text, and nothing is spent unless the words on the screen are the ones that belong there."""
import re

import numpy as np

from . import data as D
from . import planters
from .movement import Halt, has_walk

EGGS = ["Basic", "Silver", "Gold", "Diamond", "Mythic"]  # in the order of the window
PLACES = {"stickerprinter": "the Sticker Printer", "stickerstack": "the Sticker Stack", "nectarcondenser": "the Nectar Condenser"}
TICKETS = 25  # one boost of the Sticker Stack
AGAIN = 1800  # seconds a machine that could not be used is left alone


class Machines:
    """e: the engine that runs them."""

    def __init__(self, engine):
        self.e = engine

    @property
    def cfg(self):
        return self.e.cfg()["machines"]

    def step(self):
        """The machines that can be used now: [(key, label, function)]."""
        e, c, out = self.e, self.cfg, []
        now, st = e.now(), e.store.state
        free = lambda k: now >= max(st["timers"].get(f"until:{k}", 0), e.skip.get(k, 0))
        if c["printer"]["enabled"] and c["printer"]["left"] > 0 and free("printer"):
            out.append(("printer", "Sticker Printer", self.printer))
        if c["stack"]["enabled"] and c["stack"]["tickets"] >= TICKETS and free("stack"):
            out.append(("stack", "Sticker Stack", self.stack))
        if c["condenser"]["enabled"] and free("condenser") and self.vial():
            out.append(("condenser", f"Nectar Condenser: {self.vial()}", self.condenser))
        return out

    def wait(self, key, seconds):
        self.e.store.state["timers"][f"until:{key}"] = self.e.now() + seconds
        self.e.store.save_state()

    # reading a window --------------------------------------------------------------
    def lines(self):
        """The text in the middle of the screen: [(text, x, y, w, h)] in window pixels."""
        w, h = self.e.s.size()
        wide = min(w, 1000)
        x0, y0 = (w - wide) // 2, int(h * 0.12)
        return [(t, x0 + x, y0 + y, tw, th) for t, x, y, tw, th in self.e.ocr.read(self.e.g.grab(x0, y0, wide, int(h * 0.76)))]

    @staticmethod
    def find(lines, words):
        """The first line that matches, or None."""
        return next((l for l in lines if re.search(words, l[0], re.I)), None)

    def seen(self, words, seconds=3.0):
        """Wait until this can be read. Returns (that line, all lines), or (None, the last ones)."""
        e, t0 = self.e, self.e.tick()
        while True:
            lines = self.lines()
            hit = self.find(lines, words)
            if hit or e.tick() - t0 > seconds:
                return hit, lines
            e.w.rest(0.25)

    def tap(self, line):
        _, x, y, w, h = line
        self.e.g.click(x + w // 2, y + h // 2)
        self.e.w.rest(0.3)

    def bright(self, line):
        """Whether the button around this line can be pressed. One that cannot is dimmed."""
        _, x, y, w, h = line
        a = self.e.g.grab(max(0, x - 6), max(0, y - 2), w + 12, h + 4)
        return float(np.percentile(a.max(axis=2), 90)) > 225

    def open(self, key, route, prompt, title):
        """Go to a machine and open its window. Returns the text in it."""
        e = self.e
        for method in (None, "walk"):
            if method and (e.w.method() == "walk" or not has_walk("gtc", route)):
                break
            e.at_hive = e.at_hive and not method
            e.travel("gtc", route, method)
            if e.wait_prompt() and re.search(prompt, e.s.prompt_text(), re.I):
                for _ in range(2):
                    e.press_e()
                    hit, lines = self.seen(title)
                    if hit:
                        return lines
                raise Halt("Its window did not open")
        raise Halt("Did not get to it: its prompt did not appear")

    def close(self):
        """Close the window the way it was opened, and go home."""
        self.e.g.press("use")
        self.e.w.rest(0.4)
        self.e.reset()

    def confirm(self, words):
        """Answer Yes to every question that is about this, and No to any other. True when there was one."""
        e, yes = self.e, 0
        for _ in range(16):
            e.w.rest(0.25)
            w, h = e.s.size()
            x0, y0 = w // 2 - 250, h // 2 - 170
            if not e.dialog_open():
                if yes:
                    break
                continue
            text = e.ocr.text(e.g.grab(x0, y0, 500, 240))
            if not text.strip():  # it is still opening, or closing after the answer
                continue
            if not re.search(words, text, re.I):
                if yes:  # the box we just answered, fading out with something behind it
                    continue
                e.dialog(False)
                raise Halt(f"An unexpected question: {text[:80]}")
            e.dialog(True)
            yes += 1
        return bool(yes)

    # sticker printer -----------------------------------------------------------------
    def printer(self):
        e, c = self.e, self.cfg["printer"]
        lines = self.open("printer", "stickerprinter", "printer|sticker", r"choose an egg|sticker printer")
        pick, lines = self.seen(r"choose an egg")
        button = self.find(lines, r"^confirm$")
        if not pick or not button:
            left = seconds_in(" ".join(l[0] for l in lines))
            self.wait("printer", left or AGAIN)
            e.say("info", "Sticker Printer is not ready", f"Back in {round((left or AGAIN) / 60)} min")
            return self.close()
        _, x, y, w, h = pick
        e.g.click(x + EGG_AT[0] + EGG_AT[1] * EGGS.index(c["egg"]), y + h // 2)
        e.w.rest(0.5)
        button = self.find(self.lines(), r"^confirm$")
        if not button or not self.bright(button):
            self.wait("printer", AGAIN)
            e.say("warn", f"The Sticker Printer did not take a {c['egg']} Egg", "You have none left, or it is still busy", hook=True, shot=True)
            return self.close()
        self.tap(button)
        if not self.confirm(rf"{c['egg']}|sticker|print|egg"):
            self.wait("printer", AGAIN)
            raise Halt("The Sticker Printer did not ask to confirm")
        e.store.set("machines.printer.left", c["left"] - 1)
        self.wait("printer", 3600)
        e.w.rest(8)  # it prints
        e.stats.add("collected", 1, "Sticker")
        e.say("good", "Printed a sticker", f"With a {c['egg']} Egg. {self.cfg['printer']['left']} more allowed", hook=True, shot=True, pic=c["egg"].lower() + "egg")
        self.close()

    # sticker stack -------------------------------------------------------------------
    def stack(self):
        e, c = self.e, self.cfg["stack"]
        lines = self.open("stack", "stickerstack", "stack|sticker", r"sticker stack|ticket")
        ticket = self.find(lines, r"ticket")
        if not ticket:
            self.wait("stack", AGAIN)
            raise Halt("The tickets were not found in the window of the Sticker Stack")
        lasts = seconds_in(" ".join(l[0] for l in lines), "boost") or 900
        self.tap(ticket)
        if not self.confirm(r"ticket"):
            self.wait("stack", AGAIN)
            raise Halt("The Sticker Stack did not take the tickets")
        e.store.set("machines.stack.tickets", c["tickets"] - TICKETS)
        self.wait("stack", max(lasts, c["every"] * 60))
        e.stats.add("collected", 1, "Sticker Stack boost")
        e.say("good", "Boosted the Sticker Stack", f"{TICKETS} tickets for {round(lasts / 60)} minutes. {self.cfg['stack']['tickets']} more allowed", hook=True, pic="ticket")
        self.close()

    # nectar condenser ------------------------------------------------------------------
    def vial(self):
        """The nectar to make a vial of: one you picked that there is the most of, over what you want to keep."""
        c, e = self.cfg["condenser"], self.e
        spare = {n: planters.level(e.store.state, n, e.now()) * 0.24 - 12 - c["keep"] for n in D.NECTARS if c["nectars"][n]}
        best = max(spare, key=spare.get, default=None)
        return best if best and spare[best] >= 0 else None

    def vials(self, lines):
        """The buttons of the Condenser: {nectar: (x, y, hours or None)}."""
        ask = self.find(lines, r"which nectar")
        if not ask:
            return {}
        x0, y0, out = ask[1] + ask[3] // 2, ask[2] + ask[4] // 2, {}
        for n, (dx, dy) in NECTAR_AT.items():
            x, y = x0 + dx, y0 + dy
            near = next((l for l in lines if abs(l[1] + l[3] / 2 - x) < 70 and abs(l[2] + l[4] / 2 - y - 10) < 20 and hours_in(l[0]) is not None), None)
            out[n] = (x, y, hours_in(near[0]) if near else None)
        return out

    def lit(self, x, y):
        """Whether a nectar can be pressed. The dimmed ones are darker than the window around them."""
        a = self.e.g.grab(x - 70, y - 30, 140, 60)
        return float(np.median(a.max(axis=2))) > 125

    def condenser(self):
        e, c, now = self.e, self.cfg["condenser"], self.e.now()
        lines = self.open("condenser", "nectarcondenser", "nectar condenser", r"which nectar")
        at = self.vials(lines)
        for n, (_, _, hours) in at.items():  # the window knows better than the estimate
            if hours is not None:
                planters.observe(e.store.state, n, min(100.0, hours / 0.24), now)
        e.store.save_state()
        pick = self.vial()
        if not pick or at[pick][2] is None or not self.lit(*at[pick][:2]):
            self.wait("condenser", AGAIN)
            e.say("info", "No nectar to condense yet", "A vial takes 12 hours of one nectar")
            return self.close()
        x, y, had = at[pick]
        e.g.click(x, y)
        self.confirm(r"nectar|vial|condens|convert")
        e.w.rest(1.5)
        left = self.vials(self.seen(r"which nectar", 6)[1]).get(pick, (0, 0, None))[2]
        self.wait("condenser", 60)
        if left is None:  # the window closed by itself
            left = had - 12
        elif left > had - 11:
            self.wait("condenser", AGAIN)
            raise Halt(f"The Condenser did not take the {pick} Nectar")
        planters.observe(e.store.state, pick, max(0.0, left / 0.24), now)
        e.store.save_state()
        e.stats.add("collected", 1, f"{pick} Vial")
        e.say("good", f"Made a {pick} Vial", f"{round(left, 1)} hours of {pick} Nectar left", hook=True, shot=True)
        self.close()


# the middle of every nectar's button, from the middle of the question above them
NECTAR_AT = {"Refreshing": (-173, 68), "Comforting": (2, 68), "Satisfying": (178, 68), "Motivating": (-91, 160), "Invigorating": (90, 158)}
EGG_AT = (166, 56)  # from the words Choose an Egg to the first egg, and from one to the next


def hours_in(text):
    """A time such as 7h24m18s in hours, or None. Read by a machine that mistakes an l for a 1 and a q for a 4."""
    t = text.lower().replace(" ", "").translate(str.maketrans("liioqg|", "1110491"))
    m = re.fullmatch(r"(?:(\d{1,2})d)?(?:(\d{1,2})h)?(?:(\d{1,2})m)?(?:(\d{1,2})[s5]?)?", t)
    return int(m[1] or 0) * 24 + int(m[2] or 0) + int(m[3] or 0) / 60 if m and (m[1] or m[2] or m[3]) else None


def seconds_in(text, after=""):
    """A time such as 12:34 or 1:02:03 in this text, in seconds, or None. after: a word it has to follow."""
    part = text.lower().split(after, 1)[-1] if after and after in text.lower() else text
    m = re.search(r"(?:(\d{1,2})[:;.])?(\d{1,2})[:;.](\d{2})\b", part)
    return int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3]) if m else None
