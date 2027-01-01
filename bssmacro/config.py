"""Settings, profiles and run state. Unknown or damaged values fall back to defaults."""
import copy
import json
import math
import os
import re
import threading
import uuid
from pathlib import Path

from . import bonus
from . import data as D
from . import patterns

ROOT = Path(__file__).resolve().parent.parent
USER = Path(os.environ.get("BSSMACRO_HOME") or ROOT / "userdata")


VERSION = 9
FIRST_BONUS = ("loaded_dice:HeatTreated:Mushroom", "loaded_dice:Hydroponic:BlueFlower", "glue:Candy:Stump>Stump>Stump", "stinger:RedClay:Clover>Spider>Cactus")  # on in a new profile
MOVING = dict(distance_weight=50, leash=85, stay=20, dupe_priority=10)  # how AI Gather moves, the same for every hive


def field_defaults(name):
    f = {**D.FIELDS[name], **D.FIELD_PATHS[name]}
    return dict(enabled=True, field=name, mode="pattern", pattern=f["pattern"], length=f["length"], width=f["width"], reps=f["reps"],
                invert_lr=f["invert_lr"], invert_fb=f["invert_fb"], shift_lock=False, minutes=10, backpack=95,
                return_method="reset", location=f["location"], distance=f["distance"], camera_dir=f["camera_dir"],
                camera_turns=f["camera_turns"], camera_pitch=0, zoom=5, drift=False, drift_every=2,
                drift_method="sprinkler")


def hive_defaults(hive):
    """What the choice of a hive decides: which tokens come first."""
    return dict(tokens={k: dict(enabled=on, priority=pr) for k, (on, pr) in D.hive_tokens(hive).items()})


def defaults():
    slot = field_defaults("Sunflower")
    first = dict(item="Sprinkler", enabled=True, trigger="gather_start", minute=0, every=60, backpack=90, field="Any")
    empty = dict(item="Other", enabled=False, trigger="gather_minute", minute=0, every=300, backpack=90, field="Any")
    quest = lambda k, **kw: dict(enabled=False, gather_interrupt=False, skip={q: False for q in D.QUESTS[k]["quests"]}, **kw)
    return dict(
        version=VERSION,
        general=dict(move_speed=28.0, hive_slot=1, hive_bees=25, move_method="cannon", auto_update=True, red_cannon=True, glider=True,
                     key_delay=20, reset_delay=350, walls=True, eco=False, setup_done=False, max_task_retries=3, pad_retries=5, monster_respawn=0, bee_wait=15),
        hotkeys=dict(start="F1", pause="F2", stop="F3", overlay="F4"),
        capture=dict(fps=20, frame_check=True, freeze_seconds=30, black_check=True, activate_window=True),
        appearance=dict(theme="dark", accent="mint", on_top=False, motion=True),
        reconnect=dict(enabled=True, private_server="", public_fallback=True, claim_method="detect", max_attempts=10,
                       delay=5, daily=False, daily_time="04:00", hive_misses=5, recover=True, stall=30),
        gather=dict(enabled=True, use_dipper=True, inactive_honey_timeout=30, full_bag_timeout=10,
                    sprinkler="Basic Sprinkler", sprinkler_spacing=4.5, balloon=True, balloon_mode="smart",
                    balloon_min_minutes=15, balloon_max_minutes=60, balloon_min_backpack=0, balloon_max_backpack=100, balloon_wait=6,
                    slots=[slot], field_defaults={k: field_defaults(k) for k in D.FIELDS}),
        boost=dict(slots=[first] + [copy.deepcopy(empty) for _ in range(6)]),
        ai=dict(confidence=60, detector="builtin", onnx_path="", onnx_labels="", onnx_size=640,
                mode="honey", loot=list(D.LOOT_FIRST), bloom_colours="mine", dupes=True, dupe_height=3.5,
                overlay=True, overlay_labels=True, overlay_ignored=False, overlay_path=True,
                scan=True, scan_every=30, scan_idle=4, scan_return=True, idle_pattern="Stationary", **MOVING,
                hive="mixed", hives={h: hive_defaults(h) for h in D.HIVES}),
        collect=dict(items={k: dict(enabled=False, gather_tokens=bool(v.get("tokens"))) for k, v in D.COLLECT.items()},
                     gather_boosted=False,
                     boosted_fields={k: v["booster"] is not None for k, v in D.FIELDS.items()}, booster_gap=0,
                     memory=dict(loot={i: "normal" for i in D.MEMORY_ITEMS}, games={k: {i: True for i in v} for k, v in D.MEMORY.items()})),
        bugs=dict(ai_loot=True, loot={k: True for k in D.LOOT}, gather_interrupt=False,
                  mobs={k: dict(loot=True, minutes=round(v["respawn"] / 60), fields={f: False for f in v["fields"]}) for k, v in D.MOBS.items()}),
        bosses={k: dict(enabled=False, loot=True, loot_seconds=60, minutes=v["minutes"], tokens=list(v.get("tokens", D.BOSS_FIRST)), amulet="keep", amulet_minutes=60) for k, v in D.BOSSES.items()},
        quests=dict(polar=quest("polar"), bucko=quest("bucko", gumdrops=False, buy_ant_pass=False, feed=False),
                    riley=quest("riley", gumdrops=False, buy_ant_pass=False, ant_challenge=False, feed=False)),
        corrupt=dict(enabled=False, open_chat=True, goal=1024, notify=True, minutes=9, stay=5, interrupt=True, fields={k: True for k in D.FIELDS}),
        machines=dict(printer=dict(enabled=False, egg="Basic", left=5), stack=dict(enabled=False, tickets=100, every=15),
                      condenser=dict(enabled=False, keep=0, nectars={n: True for n in D.NECTARS})),
        tad=dict(enabled=False, role="main", code="", follow_start=False, alone="own"),  # two computers side by side
        blender=dict(enabled=False, gather=True, minutes=10, buy_jelly=True, jelly_honey=100, tickets=True, ticket_max=20, ticket_for="all", override=[]),  # jelly_honey: in millions
        planters=dict(enabled=False, setup_done=False, auto=True, max_planters=3, owned={k: k in ("Plastic",) for k in D.PLANTERS},
                      paper_stock=0, ticket_stock=0, festive_stock=0, sticker_stock=0,
                      nectars={k: dict(enabled=True, target=v, priority=i + 1) for i, (k, v) in enumerate(
                          dict(Comforting=70, Motivating=80, Satisfying=50, Refreshing=50, Invigorating=40).items())},
                      fields={k: k not in ("Coconut", "Pepper", "Mountain Top") for k in D.FIELDS},
                      protected={k: False for k in D.FIELDS}, harvest="full", harvest_hours=2.0, smoking="harvest",
                      smoking_planters={k: False for k in D.PLANTERS}, avoid_degraded=True, loot=True,
                      gather_in_field=False, glitter_slot=0,
                      loot_schedule=False, bonus={k: dict(on=k in FIRST_BONUS, days=w["days"], first=False) for k, w in D.BONUS_WAYS.items()}, slots=[[], [], []]),
        status=dict(webhook="", live_feed=False, items=True, bot=False, bot_token="", bot_users=""),
        priorities=["planters", "polar", "bucko", "riley", "corrupt", "boosters", "beesmas", "machines", "memory", "bosses", "bugs", "blender", "gather"],
    )


# numeric limits: path pattern -> (min, max)
LIMITS = {
    r"general\.move_speed": (10, 80), r"general\.hive_slot": (1, 6), r"general\.hive_bees": (1, 50),
    r"general\.key_delay": (0, 200), r"general\.reset_delay": (100, 3000), r"general\.max_task_retries": (1, 10), r"general\.pad_retries": (0, 20), r"general\.monster_respawn": (0, 60),
    r"capture\.fps": (10, 30), r"capture\.freeze_seconds": (10, 300), r"reconnect\.max_attempts": (1, 50), r"reconnect\.hive_misses": (3, 10), r"reconnect\.stall": (0, 240),
    r"reconnect\.delay": (0, 600), r".*\.length": (4, 120), r".*\.width": (4, 120), r".*\.reps": (1, 10),
    r".*\.loot_seconds": (10, 180), r"machines\.printer\.left": (0, 999), r"machines\.stack\.tickets": (0, 100000), r"machines\.stack\.every": (15, 1440), r"machines\.condenser\.keep": (0, 12), r".*\.amulet_minutes": (1, 720), r"bugs\..*\.minutes": (1, 1440), r"corrupt\.minutes": (1, 60), r"corrupt\.stay": (1, 30), r".*\.minutes": (1, 240),
    r".*\.gather_minutes": (1, 240), r".*\.minute": (0, 240), r".*\.every": (1, 86400), r".*\.backpack": (5, 100),
    r".*\.distance": (0, 10), r".*\.camera_turns": (0, 7), r".*\.camera_pitch": (-4, 4), r".*\.zoom": (0, 10),
    r".*\.drift_every": (1, 50), r"gather\.inactive_honey_timeout": (5, 600), r"gather\.full_bag_timeout": (0, 300),
    r"gather\.sprinkler_spacing": (1, 12), r"gather\.balloon_m.._minutes": (0, 600),
    r"gather\.balloon_m.._backpack": (0, 100), r"gather\.balloon_wait": (0, 30), r"ai\.confidence": (10, 99), r".*priority": (0, 10),
    r"ai\.dupe_height": (1, 7), r"ai\.scan_every": (3, 600), r"ai\.scan_idle": (1, 60),
    r".*\.leash": (20, 100), r".*\.stay": (3, 20), r"general\.bee_wait": (0, 40), r".*\.distance_weight": (0, 100), r"ai\.onnx_size": (320, 1280),
    r"collect\.booster_gap": (0, 60),
    r"blender\.jelly_honey": (0, 1000000), r"blender\.ticket_max": (0, 100000), r"corrupt\.goal": (1, 100000), r"planters\.max_planters": (1, 3),
    r"planters\.harvest_hours": (0.25, 24), r"planters\.bonus\..*\.days": (0, bonus.ONCE), r"planters\..*_stock": (0, 9999), r"planters\..*\.target": (0, 100),
    r"planters\.glitter_slot": (0, 7),
}
CHOICES = {
    r".*\.return_method": ["glide", "walk", "reset"], r"general\.move_method": ["cannon", "walk"],
    r"reconnect\.claim_method": ["detect", "preferred", "scan"], r"ai\.mode": ["honey", "loot"], r"ai\.bloom_colours": ["mine", "all"], r".*\.mode": ["pattern", "ai", *D.PRESETS],
    r"collect\.memory\.loot\..*": ["normal", "first", "off"],
    r".*\.camera_dir": ["none", "left", "right"], r".*\.drift_method": ["sprinkler", "corner"],
    r"gather\.balloon_mode": ["smart", "always", "after_gather"], r"ai\.detector": ["builtin", "onnx"],
    r"ai\.hive": list(D.HIVES),
    r".*\.trigger": ["gather_start", "gather_minute", "interval", "at_hive", "attacking", "backpack", "boosted", "quest"],
    r"blender\.ticket_for": ["all", "ten"], r"machines\.printer\.egg": ["Basic", "Silver", "Gold", "Diamond", "Mythic"], r"tad\.role": ["main", "alt"], r"tad\.alone": ["own", "wait"], r"bosses\..*\.amulet": ["keep", "take", "wait"], r"planters\.harvest": ["full", "interval"], r"planters\.smoking": ["harvest", "hold", "stop"],
    r"appearance\.theme": ["dark", "light", "system"], r"appearance\.accent": ["mint", "gold", "sky", "rose"],
    r".*\.location": D.LOCATIONS, r"gather\.sprinkler": list(D.SPRINKLERS),
}


def _rule(table, path):
    for pat, val in table.items():
        if re.fullmatch(pat, path):
            return val
    return None


def _clean(template, value, path=""):
    """Merge value into the shape of template, rejecting wrong types and clamping ranges."""
    if isinstance(template, dict):
        src = value if isinstance(value, dict) else {}
        return {k: _clean(v, src.get(k, v), f"{path}.{k}" if path else str(k)) for k, v in template.items()}
    if path == "gather.slots":
        items = [s for s in value if isinstance(s, dict)][:10] if isinstance(value, list) else template
        out = []
        for i, s in enumerate(items):
            name = s.get("field") if s.get("field") in D.FIELDS else "Sunflower"
            fixed = D.PRESETS.get(s.get("mode") if isinstance(s.get("mode"), str) else "")
            name = fixed["field"] or name if fixed else name  # AI Pine only plays in Pine Tree
            out.append(_clean(field_defaults(name), {**s, "field": name}, f"gather.slots.{i}"))
        return out
    if re.fullmatch(r"bosses\..*\.tokens", path):
        return list(dict.fromkeys(t for t in value if t in D.BOSS_TOKENS)) if isinstance(value, list) else list(template)
    if path == "ai.loot":
        return list(dict.fromkeys(t for t in value if t in D.LOOT_FIRST)) if isinstance(value, list) else list(template)
    if path == "blender.override":  # jobs that go before the queue
        return [k for k in [*D.COLLECT, "bugs", "bosses"] if k in value] if isinstance(value, list) else list(template)
    if path == "planters.slots":
        rows = value[:3] if isinstance(value, list) else []
        return [_slot(t) for t in rows + [[]] * (3 - len(rows))]
    if path == "priorities":
        good = [p for p in value if p in template] if isinstance(value, list) else []
        good = list(dict.fromkeys(good))
        for i, p in enumerate(template):  # a new job goes right after the one it normally follows
            if p not in good:
                good.insert(good.index(template[i - 1]) + 1 if i else len(good), p)
        return good
    if isinstance(template, list):  # fixed length lists of dicts
        src = value if isinstance(value, list) else []
        return [_clean(t, src[i] if i < len(src) else t, f"{path}.{i}") for i, t in enumerate(template)]
    if isinstance(template, bool):
        return value if isinstance(value, bool) else template
    if isinstance(template, (int, float)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            return template
        lim = _rule(LIMITS, path)
        if lim:
            value = max(lim[0], min(lim[1], value))
        return float(value) if isinstance(template, float) else int(round(value))
    if isinstance(template, str):
        if not isinstance(value, str):
            return template
        allowed = _rule(CHOICES, path)
        return template if allowed and value not in allowed else value[:500]
    return template


def _slot(items):
    """The planters of one slot of your own plan, in the order they grow. Each is planted once and has an id of its own."""
    good = lambda b: isinstance(b, dict) and b.get("planter") in D.PLANTERS and b.get("field") in D.FIELDS
    return [dict(id=str(b.get("id") or uuid.uuid4().hex)[:8], planter=b["planter"], field=b["field"], hours=_hours(b.get("hours")), missing=b.get("missing") is True) for b in items if good(b)][:12] if isinstance(items, list) else []


def _bonus(state):
    """{way: {step, paid}}, with what an older version kept per item taken along."""
    new, old = state.get("bonus"), state.pop("loot", None)
    out = {k: dict(step=int(r.get("step") or 0), paid=float(r.get("paid") or 0)) for k, r in new.items() if k in D.BONUS_WAYS and isinstance(r, dict)} if isinstance(new, dict) else {}
    for name, r in old.items() if isinstance(old, dict) else ():
        if name in bonus.OLD and isinstance(r, dict):
            for i, k in enumerate(bonus.old_ways(D.BONUS_ITEMS, D.BONUS_WAYS, name)):
                paid = r["paid"].get(str(i), 0) if isinstance(r.get("paid"), dict) else 0
                if k not in out and (paid or r.get("way") == i):
                    out[k] = dict(step=int(r.get("step") or 0) if r.get("way") == i else 0, paid=float(paid))
    return out


def _hours(v):
    """How long you want one of your planters to grow, in quarters of an hour. 0: as the settings say."""
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v > 0
    return max(0.25, min(48.0, round(min(v, 48) * 4) / 4)) if ok else 0.0


def _studs(slot, field):
    """Old sizes were percentages of the pattern's own strokes. Returns the same path measured in studs."""
    s = dict(slot)
    num = lambda k, d: s[k] if isinstance(s.get(k), (int, float)) and not isinstance(s.get(k), bool) and s[k] == s[k] else d
    if "length" in s or "width" in s:
        name = s.get("pattern") if s.get("pattern") in patterns.PATTERNS else D.FIELDS[field]["pattern"]
        ex, ey = patterns.extent(patterns.shape(name, num("length", 100), num("width", 100), max(1, min(10, num("reps", 1)))))
        s.pop("length", None), s.pop("width", None)
        if name != "Stationary":
            s.update(length=round(ey * patterns.STUDS) or 4, width=round(ex * patterns.STUDS) or 4)
    return s


OLD_BLUE = ["token_link", "white_boost", "red_boost", "blue_boost", "smile", "inflate", "ticket", "royal_jelly", "present"]


def migrate(v):
    """Settings saved by an earlier version, in the shape used now."""
    if not isinstance(v, dict) or not v or v.get("version") == VERSION:
        return v
    return _to_9(copy.deepcopy(v) if v.get("version") == 8 else _to_8(_to_7(v)))


def _to_9(v):
    """The Stump Snail is fought from the sprinkler in the middle, for its own three tokens. An order you changed stays as it is."""
    snail = _dig(v, ("bosses", "Stump Snail"))
    if snail.get("tokens") == D.BOSS_FIRST:
        snail.pop("tokens")
    v["version"] = VERSION
    return v


def _to_8(v):
    """The hive only orders the tokens now. How a blue or red hive plays became presets for their own fields."""
    ai = _dig(v, ("ai",))
    hive = ai.get("hive") if ai.get("hive") in D.HIVES else "mixed"
    own = _dig(ai, ("hives", hive))
    for k in MOVING:
        if k in own:
            ai.setdefault(k, own[k])
    played = {p["field"]: k for k, p in D.PRESETS.items() if p["hive"] == hive} if own.get("face", True) is not False else {}
    g = _dig(v, ("gather",))
    for s in g["slots"] if isinstance(g.get("slots"), list) else []:  # it goes on playing the way it did
        if isinstance(s, dict) and s.get("mode") == "ai" and s.get("location") != "Center" and s.get("field") in played:
            s["mode"] = played[s["field"]]
    for f in _dig(v, ("gather", "field_defaults")).values():  # measured: 4 seconds to the hive, against 16 to 37 the other ways
        if isinstance(f, dict):
            f["return_method"] = "reset"
    v["version"] = 8
    return v


def _to_7(v):
    if v.get("version") == 7:
        return copy.deepcopy(v)
    v = copy.deepcopy(v)
    part = lambda *path: _dig(v, path)
    if isinstance(part("planters").get("tracks"), list):  # a day laid out by the clock became slots
        part("planters")["slots"] = [t.get("blocks") if isinstance(t, dict) else [] for t in part("planters")["tracks"]]
    for hive in part("ai", "hives").values():  # it always knows where it is now, so it may use the whole field
        if isinstance(hive, dict) and hive.get("stay") == 8:
            hive["stay"] = 20
    if part("ai").get("confidence") == 55:  # the usual value for the model before this one
        part("ai")["confidence"] = 60
    if v.get("version") in (4, 5, 6):  # the best order for a blue hive is another one now. A list that was changed stays as it is
        blue = part("ai", "hives", "blue")
        t = blue.get("tokens")
        if isinstance(t, dict) and all(isinstance(d, dict) and d.get("enabled") is True for d in t.values()) \
                and sorted(t, key=lambda k: -t[k].get("priority", 0))[:9] == OLD_BLUE:
            blue.pop("tokens")
    if v.get("version") in (5, 6):
        v["version"] = 7
        return v
    if v.get("version") == 4:  # it finds the real corner now, so it can go further into it
        blue = part("ai", "hives", "blue")
        if blue.get("away") == 50:
            blue["away"] = 90
        v["version"] = 7
        return v
    if v.get("version") != 2:
        _from_1(v, part)
    a, c, b = part("ai"), part("collect"), part("bugs")
    if "hives" not in a:  # one list of tokens became one for each kind of hive
        a["hives"] = dict(mixed={k: a[k] for k in ("tokens", "distance_weight", "leash", "dupe_priority") if k in a})
    if c.get("beesmas") is False:  # it was one switch for the whole event
        for k, i in part("collect", "items").items():
            if isinstance(i, dict) and k in D.COLLECT and (D.COLLECT[k]["group"] == "beesmas" or D.COLLECT[k].get("beesmas")):
                i["enabled"] = False
    loot = part("collect", "memory", "loot")
    for game in part("collect", "memory", "first").values():
        for i, on in game.items() if isinstance(game, dict) else ():
            if on is True and loot.get(i) == "normal":
                loot[i] = "first"
    for m in part("bugs", "mobs").values():  # bugs were switched on three times over: all, each one and its fields
        if isinstance(m, dict) and not (b.get("enabled") is True and m.get("enabled") is True):
            m["fields"] = {}
    for hive in part("ai", "hives").values():  # tokens are ranked one by one now. What was switched off stays off
        t = hive.get("tokens") if isinstance(hive, dict) else None
        for k, d in list(t.items()) if isinstance(t, dict) else ():
            t[k] = {"enabled": False} if isinstance(d, dict) and d.get("enabled") is False else {}
        if isinstance(t, dict) and a.get("blooms") is False:
            t["bloom"] = {"enabled": False}
    v["version"] = 7
    return v


def _from_1(v, part):
    g = part("gather")
    if isinstance(g.get("slots"), list):
        g["slots"] = [_studs(s, s["field"] if s.get("field") in D.FIELDS else "Sunflower") for s in g["slots"] if isinstance(s, dict)]
    for name, s in part("gather", "field_defaults").items():
        if isinstance(s, dict) and name in D.FIELDS:
            g["field_defaults"][name] = _studs(s, name)
    a = part("ai")
    a["mode"] = "loot" if a.get("loot_only") is True or a.get("loot_mode") is True else "honey"
    if a.get("idle_pattern") == "Snake":
        a.pop("idle_pattern")  # it goes back to the sprinkler now
    b = part("bugs")
    if isinstance(b.get("loot_groups"), dict):
        b["loot"] = {t: b["loot_groups"].get(k) is not False for k, l in D.OLD_LOOT.items() for t in l}
    p = part("planters")
    if "mode" in p:
        p["auto"] = p["mode"] != "manual"
    if isinstance(p.get("manual"), list):
        rows = [m for m in p["manual"] if isinstance(m, dict) and m.get("enabled") and m.get("planter") in D.PLANTERS and m.get("field") in D.FIELDS]
        p["slots"] = [[dict(planter=m["planter"], field=m["field"])] for m in rows]
    if isinstance(p.get("loot_plans"), dict) and "bonus" not in p:  # one switch per item became one per planter
        p["bonus"] = {k: dict(on=False) for k in D.BONUS_WAYS}
        for name, on in p["loot_plans"].items():
            for k in bonus.old_ways(D.BONUS_ITEMS, D.BONUS_WAYS, name) if on is True and name in bonus.OLD else ():
                p["bonus"][k]["on"] = True


def _dig(v, path):
    """The dict at a path, or an empty one when something else is there."""
    for k in path:
        v = v.get(k) if isinstance(v, dict) else None
    return v if isinstance(v, dict) else {}


def clean(value):
    out = dict(_clean(defaults(), migrate(value)), version=VERSION)
    g = out["gather"]
    for s in [*g["slots"], *g["field_defaults"].values()]:
        if s["field"] == "Pine Tree" and s["return_method"] == "glide":  # there is no such way home from there
            s["return_method"] = "walk"
    for name, s in g["field_defaults"].items():
        if s["mode"] in D.PRESETS and D.PRESETS[s["mode"]]["field"] not in (None, name):
            s["mode"] = "ai"
    return out


def _write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (ValueError, OSError):
        try:  # keep the damaged file so nothing is lost
            os.replace(path, path.with_suffix(".damaged"))
        except OSError:
            pass
        return None


def _safe(name):
    name = re.sub(r"[^\w \-]", "", str(name)).strip()[:40]
    if not name:
        raise ValueError("Give the profile a name using letters or numbers.")
    return name


class Store:
    """Thread-safe settings with named profiles, plus run state such as cooldown timers."""

    def __init__(self, home=None):
        self.home = Path(home or USER)
        self.lock = threading.RLock()
        meta = _read(self.home / "app.json") or {}
        self.profile = meta.get("profile", "Default")
        self.data = clean(_read(self._path(self.profile)) or {})
        self.state = _read(self.home / "state.json") or {}
        self.state.setdefault("timers", {})
        self.state.setdefault("planters", [])
        self.state.setdefault("nectar", {})
        self.state.setdefault("degrade", {})
        self.state.setdefault("dupes", 0)
        self.state["bonus"] = _bonus(self.state)  # how far each bonus is, and when it last paid

    def _path(self, name):
        return self.home / "profiles" / f"{_safe(name)}.json"

    def profiles(self):
        found = {p.stem for p in (self.home / "profiles").glob("*.json")}
        return sorted(found | {self.profile})

    def save(self):
        with self.lock:
            _write(self._path(self.profile), self.data)
            _write(self.home / "app.json", {"profile": self.profile})

    def save_state(self):
        with self.lock:
            _write(self.home / "state.json", self.state)

    def set(self, path, value):
        """Set one dotted path, validated. Returns the stored value."""
        with self.lock:
            new = copy.deepcopy(self.data)
            keys = path.split(".")
            node = new
            for k in keys[:-1]:
                node = node[int(k)] if isinstance(node, list) else node[k]
            last = int(keys[-1]) if isinstance(node, list) else keys[-1]
            if isinstance(node, dict) and last not in node:
                raise KeyError(path)
            node[last] = value
            self.data = clean(new)
            self.save()
            node = self.data
            for k in keys:
                node = node[int(k)] if isinstance(node, list) else node[k]
            return node

    def get(self):
        with self.lock:
            return copy.deepcopy(self.data)

    def use_profile(self, name, create=False):
        with self.lock:
            name = _safe(name)
            self.save()  # the one we leave has to exist on disk to come back to
            if create:
                if name in self.profiles():
                    raise ValueError("A profile with that name already exists.")
            elif name not in self.profiles():
                raise ValueError("That profile no longer exists.")
            else:
                self.data = clean(_read(self._path(name)) or {})
            self.profile = name  # a new profile starts as a copy of the current one
            self.save()

    def delete_profile(self, name):
        with self.lock:
            if name == self.profile:
                raise ValueError("Switch to another profile before deleting this one.")
            self._path(name).unlink(missing_ok=True)

    def import_data(self, value):
        if not isinstance(value, dict) or not (set(value) & set(defaults())):
            raise ValueError("That file is not a macro settings file.")
        with self.lock:
            self.data = clean(value)
            self.save()

    # timers: name -> unix time of the last successful use
    def last(self, name):
        return self.state["timers"].get(name, 0)

    def mark(self, name, when):
        with self.lock:
            self.state["timers"][name] = when
            self.save_state()
