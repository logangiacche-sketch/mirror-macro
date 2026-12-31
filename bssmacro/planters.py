"""Planters: choose what to plant, where, and when to harvest. Either by the nectar you want,
with bonus loot on the side, or by what you put in the three slots yourself.

Nectar is a percentage of its 24 hour cap. The live reading from the buff bar is used
whenever it is visible, otherwise the level is estimated from past harvests.
"""
import copy
import time

from . import bonus
from . import data as D

DAY = 86400.0
STOCK = {"Paper": "paper_stock", "Ticket": "ticket_stock", "Festive": "festive_stock", "Sticker": "sticker_stock"}


def gain(planter, field, hours=None):
    """Nectar percent added by growing for this long (to full by default)."""
    mult, _, full = D.planter_stats(planter, field)
    base = D.PLANTERS[planter]["hours"]
    share = 1.0 if hours is None else min(1.0, hours / full)
    return base * share * mult / 24 * 100


def level(state, nectar, now):
    """Estimated percent right now. Nectar drains one hour per hour."""
    rec = state["nectar"].get(nectar)
    return max(0.0, rec["pct"] - (now - rec["at"]) / DAY * 100) if rec else 0.0


def add(state, nectar, pct, now):
    state["nectar"][nectar] = {"pct": min(100.0, level(state, nectar, now) + pct), "at": now}


def observe(state, nectar, pct, now):
    state["nectar"][nectar] = {"pct": float(pct), "at": now}


def degrade(state, field, now):
    """Hours of field degradation left."""
    rec = state["degrade"].get(field)
    return max(0.0, rec["hours"] - (now - rec["at"]) / 3600) if rec else 0.0


def record_harvest(state, p, now):
    """Update nectar and degradation after harvesting planter record p."""
    grown = max(0.0, min(1.0, (now - p["planted"]) / max(1, p["ready"] - p["planted"])))
    hours = D.planter_stats(p["planter"], p["field"])[2] * grown
    add(state, D.FIELDS[p["field"]]["nectar"], gain(p["planter"], p["field"], hours), now)
    state["degrade"][p["field"]] = {"hours": min(48.0, degrade(state, p["field"], now) + hours + 1), "at": now}
    note_bonus(state, p["planter"], p["field"], grown >= 0.98, now)


def note_bonus(state, planter, field, full, now):
    """The game counts every harvest, whatever it was planted for: move each bonus of this planter on, and note what paid."""
    for k, way in D.BONUS_WAYS.items():
        if way["planter"] != planter:
            continue
        rec, steps = state["bonus"].get(k) or dict(step=0, paid=0.0), way["steps"]
        if full and field in steps[min(rec["step"], len(steps) - 1)]:
            rec["step"] += 1
        else:  # another field or picked up early: the row starts over
            rec["step"] = 1 if full and field in steps[0] else 0
        if rec["step"] >= len(steps):
            rec["step"] = 0
            if now >= rec["paid"] + way["days"] * DAY or not rec["paid"]:
                rec["paid"] = now
        if rec["step"] or rec["paid"]:
            state["bonus"][k] = rec
        else:
            state["bonus"].pop(k, None)


def grow_seconds(planter, field, state, now):
    # degraded fields grow slower: up to twice as long at the 48 hour maximum
    return D.planter_stats(planter, field)[2] * 3600 * (1 + degrade(state, field, now) / 48)


def usable(cfg, state):
    """Planters owned, in stock and not already in the ground."""
    pc = cfg["planters"]
    out = {p["planter"] for p in state["planters"]}
    return [k for k in D.PLANTERS if pc["owned"][k] and k not in out and (k not in STOCK or pc[STOCK[k]] > 0)]


def room(cfg):
    """How many planters the macro may have growing: the ones you keep yourself use a place too."""
    pc = cfg["planters"]
    return max(0, pc["max_planters"] - sum(pc["protected"].values()))


def settle(cfg, state):
    """In your own plan every planter that grows has a slot. One without gets a free slot, an empty one first. Returns the slots in use."""
    slots = cfg["planters"]["slots"]
    used = {p["track"] for p in state["planters"] if "track" in p}
    for p in state["planters"]:
        free = sorted((i for i in range(len(slots)) if i not in used), key=lambda i: bool(slots[i]))
        if "track" not in p and free:
            p["track"] = free[0]
            used.add(free[0])
    return used


def slot_free(cfg, state):
    """The first slot with nothing in it, now or later, so a bonus item can grow there. None when there is none."""
    used = settle(cfg, state)
    return next((i for i, s in enumerate(cfg["planters"]["slots"]) if not s and i not in used), None)


def bonus_open(cfg, way):
    """The fields it may grow in at each step, or None when a step has none left."""
    steps = [[f for f in s if not cfg["planters"]["protected"][f]] for s in way["steps"]]
    return steps if all(steps) else None


def bonus_ways(cfg, state, now):
    """[(way, step, when)] for the bonuses you ticked and have a planter for, best first. when is the time it can pay again.
    A row of fields that has begun comes first, then the ones you put first, and what can always grow comes last."""
    pc, out = cfg["planters"], []
    if not pc["loot_schedule"] or not (pc["auto"] or slot_free(cfg, state) is not None):
        return out
    for i, (k, way) in enumerate(D.BONUS_WAYS.items()):
        mine = pc["bonus"][k]
        if not mine["on"] or not pc["owned"][way["planter"]] or not bonus_open(cfg, way):
            continue
        rec = state["bonus"].get(k) or dict(step=0, paid=0.0)
        when = rec["paid"] + mine["days"] * DAY if rec["paid"] else 0
        step = rec["step"] if when <= now else 0
        out.append(((step == 0, not mine["first"], mine["days"] == 0, rec["paid"], i), k, step, when))
    return [o[1:] for o in sorted(out)]


def bonus_status(cfg, state, now):
    """{way: {step, next}} for the interface: every bonus that is on its way or waiting, ticked or not."""
    pc = cfg["planters"]["bonus"]
    return {k: dict(step=r["step"], next=r["paid"] + pc[k]["days"] * DAY if r["paid"] else 0) for k, r in state["bonus"].items() if k in pc}


def choose_bonus(cfg, state, now, used, ready):
    """One bonus grows at a time, so the other places stay free for nectar or your own plan."""
    if any(p.get("bonus") for p in state["planters"]):
        return None
    pc = cfg["planters"]
    for k, step, when in bonus_ways(cfg, state, now):
        way = D.BONUS_WAYS[k]
        pot = way["planter"]
        fields = [f for f in bonus_open(cfg, way)[step] if f not in used]
        if when > now or pot not in ready or not fields:
            continue
        f = min(fields, key=lambda f: (not pc["fields"][f], grow_seconds(pot, f, state, now)))
        n = len(way["steps"])
        return dict(planter=pot, field=f, nectar=D.FIELDS[f]["nectar"], bonus=k, **({} if pc["auto"] else dict(track=slot_free(cfg, state))),
                    why=f"For {D.BONUS_ITEMS[way['item']]['name']}" + (f", step {step + 1} of {n}" if n > 1 else ""))
    return None


def stuck(cfg, b):
    """Why something in a slot can not be planted at all, or an empty text."""
    pc = cfg["planters"]
    if pc["protected"][b["field"]]:
        return f"{b['field']} is set to be left alone"
    if not pc["owned"][b["planter"]]:
        return "This planter is not ticked under Settings"
    if b["planter"] in STOCK and pc[STOCK[b["planter"]]] <= 0:
        return "You have none of these left"
    return ""


def choose_slot(cfg, state):
    """The next planter of a slot in which nothing grows. Each one is planted once, in the order they stand in.
    When its planter or its field is still in use in another slot, it waits for that."""
    used = settle(cfg, state)
    for i, slot in enumerate(cfg["planters"]["slots"]):
        for b in slot if i not in used else ():
            if stuck(cfg, b):
                continue
            busy = [p for p in state["planters"] if p["planter"] == b["planter"] or p["field"] == b["field"]]
            if not busy:
                return dict(planter=b["planter"], field=b["field"], nectar=D.FIELDS[b["field"]]["nectar"], why=f"For slot {i + 1}", track=i, hours=b["hours"], id=b["id"])
            if not all(p.get("held") for p in busy):
                break
    return None


def without(slots, id_):
    """The slots after one planter was planted or taken out."""
    return [[b for b in s if b["id"] != id_] for s in slots]


def choose(cfg, state, now):
    """Next thing to plant: dict(planter, field, nectar, why), or None."""
    pc = cfg["planters"]
    if len(state["planters"]) >= room(cfg):
        return None
    used = {p["field"] for p in state["planters"]} | {f for f, on in pc["protected"].items() if on}
    ready = usable(cfg, state)
    if not pc["auto"]:
        return choose_slot(cfg, state) or choose_bonus(cfg, state, now, used, ready)
    extra = choose_bonus(cfg, state, now, used, ready)
    if extra:
        return extra
    busy = {D.BONUS_WAYS[k]["planter"] for k, step, _ in bonus_ways(cfg, state, now) if step}
    ready = [k for k in ready if k not in busy]  # a row of harvests only counts when the planter grows nowhere else in between
    pending = {}
    for p in state["planters"]:
        n = D.FIELDS[p["field"]]["nectar"]
        pending[n] = pending.get(n, 0) + gain(p["planter"], p["field"])
    best = None
    for nectar, want in pc["nectars"].items():
        if not want["enabled"] or want["target"] <= 0:
            continue
        have = level(state, nectar, now) + pending.get(nectar, 0)
        short = (want["target"] - have) / want["target"]  # 1 = empty, 0 = on target
        urgency = max(short, 0.02) * (1 + (6 - min(5, want["priority"])) * 0.12) if short > 0 else 0.01 / (1 - short)
        for field, info in D.FIELDS.items():
            if info["nectar"] != nectar or not pc["fields"][field] or field in used:
                continue
            for planter in ready:
                hours = grow_seconds(planter, field, state, now) / 3600
                if pc["harvest"] == "interval":
                    hours = min(hours, pc["harvest_hours"])
                got = gain(planter, field, hours)
                per_hour = got / hours
                # overshooting the target wastes nectar once it passes the cap
                waste = max(0.0, have + got - 100)
                fit = per_hour * (1 - waste / max(got, 1e-6) * 0.6)
                if pc["avoid_degraded"]:
                    fit /= 1 + degrade(state, field, now) / 12
                value = urgency * 100 + fit
                if best is None or value > best[0]:
                    best = (value, dict(planter=planter, field=field, nectar=nectar,
                                        why=f"{nectar} is at {have:.0f}% of a {want['target']}% target"))
    return best[1] if best else None


def record_plant(cfg, state, choice, now):
    pc = cfg["planters"]
    full = grow_seconds(choice["planter"], choice["field"], state, now)
    if "bonus" in choice:
        due = full
    elif choice.get("hours"):  # you set this one yourself
        due = min(full, choice["hours"] * 3600)
    else:
        due = min(full, pc["harvest_hours"] * 3600) if pc["harvest"] == "interval" else full
    state["planters"].append(dict(planter=choice["planter"], field=choice["field"], nectar=choice["nectar"], planted=now,
                                  ready=now + full, due=now + due, smoking=False, held=False,
                                  **{k: choice[k] for k in ("bonus", "track", "hours", "id") if k in choice}))


def due(state, now):
    return [p for p in state["planters"] if now >= p["due"] and not p.get("held")]


def smoke_action(cfg, p):
    """What to do about a planter that smokes: harvest, hold or stop."""
    pc = cfg["planters"]
    return pc["smoking"] if p.get("smoking") and pc["smoking_planters"].get(p["planter"]) else "harvest"


def _mine(p):
    return {k: p[k] for k in ("track", "bonus", "id") if k in p}


def timeline(cfg, state, now, hours=24, most=336):
    """One row per planter place for the coming hours: what grows there now and what follows.
    Your own plan is shown to its end, however long that takes.

    Rows are {"kept": field} for your own planters, or {"blocks": [...], "left": [...]} with kind growing or planned, and what is in the slot but can not grow."""
    pc = dict(cfg["planters"], slots=[list(s) for s in cfg["planters"]["slots"]])
    cfg = dict(cfg, planters=pc)
    sim = copy.deepcopy(dict(planters=state["planters"], nectar=state["nectar"], degrade=state["degrade"], bonus=state["bonus"]))
    rows = [dict(blocks=[], left=[]) for _ in range(room(cfg) if pc["auto"] else 3)]
    if not pc["auto"]:
        settle(cfg, sim)
    rows += [dict(blocks=[], left=[]) for _ in range(len(sim["planters"]) - (len(rows) if pc["auto"] else sum("track" in p for p in sim["planters"])))]

    def row(p):
        """In your own plan that is its slot, or a row below them when all are taken."""
        if not pc["auto"] and "track" in p:
            return p["track"]
        taken = {q["row"] for q in sim["planters"] if "row" in q}
        return next(i for i in range(0 if pc["auto"] else 3, len(rows)) if i not in taken)

    for i, p in enumerate(sim["planters"]):
        p["row"] = row(p)
        rows[p["row"]]["blocks"].append(dict(kind="growing", planter=p["planter"], field=p["field"], start=p["planted"], end=p["due"], index=i, full=p["ready"], held=bool(p.get("held")), **_mine(p)))
    t, last = now, now + hours * 3600
    for _ in range(400):
        c = choose(cfg, sim, t) if t <= last else choose_slot(cfg, sim) if len(sim["planters"]) < room(cfg) else None
        if c:
            record_plant(cfg, sim, c, t)
            pc["slots"] = without(pc["slots"], c.get("id"))
            p = sim["planters"][-1]
            p["row"] = row(p)
            rows[p["row"]]["blocks"].append(dict(kind="planned", planter=p["planter"], field=p["field"], start=t, end=p["due"], full=p["ready"], why=c["why"], **_mine(p)))
            continue
        live = [p for p in sim["planters"] if not p.get("held")]
        if not live:
            break
        p = min(live, key=lambda p: p["due"])
        t = max(t, p["due"]) + 60
        if t > last and (pc["auto"] or not any(pc["slots"])) or t > now + most * 3600:
            break
        record_harvest(sim, p, t)
        sim["planters"].remove(p)
    if not pc["auto"]:
        for i, s in enumerate(pc["slots"]):
            rows[i]["left"] = [dict(b, why=stuck(cfg, b) or "It has to wait too long") for b in s]
    return rows + [dict(kept=f) for f, on in pc["protected"].items() if on]
