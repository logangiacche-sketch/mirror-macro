"""What a planter is certain to give on top of its random loot when it is fully grown, per item. From the Bee Swarm Simulator wiki, December 2026.

A line is: planter | fields | days until it pays again | what you get.
What it gives only with some luck, or just more of than others do, is left out on purpose.
Fields: "Stump > Mountain Top" is an order in which it has to grow, "Pepper / Spider" means either one does. red, blue, white and any stand for all those fields.
Days: "30?" is a cooldown nobody has measured, so the wiki's usual month is assumed. "-" has none, so it can grow there every time.
"""
import re

TABLE = """
# Loaded Dice
HeatTreated | Mushroom | 0.92 | 1
Hydroponic | Blue Flower | 0.92 | 1
Tacky | Mountain Top | 30 | 1-2
# Smooth Dice
Sticker | any | - | 1
# Field Dice
Tacky | any | - | 1 or more
# Glue
Candy | Stump > Stump > Stump | 7 | 10-20
# Stinger
RedClay | Clover > Spider > Cactus | 14 | 10
HeatTreated | Cactus | 30? | 10
# Neonberry
Pesticide | Stump > Mountain Top > Coconut | 7 | 25 or more
Plenty | any | - | 5 or more
Pesticide | any | - | 1 or more
# Bitterberry
Pesticide | Strawberry | 30 | 100
# Swirled Wax
Plastic | Coconut | 30 | 1
Candy | Cactus | 36 | 1
RedClay | Sunflower | 30 | 1
RedClay | Pine Tree | 7 | 1
BlueClay | Spider | 30 | 1
Tacky | Pumpkin | 30 | 1
Pesticide | Strawberry | 36 | 1
HeatTreated | Blue Flower | 36 | 1
Hydroponic | Mushroom | 36 | 1
Petal | Strawberry | 30 | 1
# Caustic Wax
Plastic | Rose | 30 | 1
Candy | Mountain Top | 36 | 1
RedClay | Clover | 30 | 1
BlueClay | Clover | 30 | 1
Tacky | Bamboo | 30 | 1
HeatTreated | Coconut | 36 | 1
Hydroponic | Coconut | 36 | 1
Petal | Dandelion | 30 | 1
# Soft Wax
RedClay | any | - | 2 or more
Sticker | any | - | 1
# Super Smoothie
Plenty | Bamboo | 30 | 10
# Purple Potion
Tacky | Mushroom > Blue Flower | 30? | 1
BlueClay | blue > red | 30? | 1
# Star Jelly
Petal | white | 30? | 10
# Glitter
Petal | white | 7 | 10
Petal | any | - | 1 or more
# Red Extract
HeatTreated | Mushroom > Strawberry > Rose > Pepper | 30 | 100
HeatTreated | any | - | 1 or more
RedClay | any | - | 1 or more
# Blue Extract
Hydroponic | Blue Flower > Bamboo > Pine Tree > Stump | 30 | 100
Hydroponic | any | - | 1 or more
BlueClay | any | - | 1 or 10
# Oil
Hydroponic | Sunflower > Sunflower > Sunflower | 30 | 100
Paper | Sunflower | 30? | 1-5
Hydroponic | any | - | 1 or more
# Enzymes
HeatTreated | Pineapple > Pineapple > Pineapple | 30 | 100
Paper | Pineapple | 30? | 1-7
HeatTreated | any | - | 1 or more
# Micro-Converter
BlueClay | Spider | 30? | 10-15
BlueClay | any | - | 1 or more
# Gumdrops
Candy | any | - | 5 or more
# Jelly Beans
Candy | any | - | 1 or more
# Honeysuckle
BlueClay | any | - | 3 or more
# Ticket
Ticket | any | - | 10-150
Festive | any | - | 15
Plenty | any | - | 10
Petal | any | - | 5
HeatTreated | any | - | 3
Hydroponic | any | - | 3
Sticker | any | - | 3
Pesticide | any | - | 2
Candy | any | - | 1
RedClay | any | - | 1
BlueClay | any | - | 1
Tacky | any | - | 1
# Whirligig
Sticker | any | - | 1
# Puffshroom
Sticker | any | - | rare or better
Ticket | any | - | common
# Sticker
Tacky | Clover > Coconut > Stump > Pepper > Mountain Top | once | Dapper From Above
Sticker | any | - | 5 or more stickers
"""
ONCE = 3650.0  # days: a bonus every player gets a single time


def read(fields, planters):
    """({key: {name, ways: [id]}}, {id: way}) of the table above."""
    group = lambda t: ([f for f, i in fields.items() if t == "any" or i["color"] == t] if t in ("any", "red", "blue", "white") else [f.strip() for f in t.split("/")])
    items, ways = {}, {}
    for line in TABLE.strip().splitlines():
        if line.startswith("#"):
            name = line[2:]
            key = re.sub(r"\W+", "_", name.lower())
            items[key] = dict(name=name, ways=[])
            continue
        planter, where, days, gives = [p.strip() for p in line.split("|")]
        parts = [p.strip() for p in where.split(">")]
        steps = [group(p) for p in parts]
        if planter not in planters or any(f not in fields for s in steps for f in s):
            raise ValueError(line)
        wid = base = f"{key}:{planter}:" + ">".join(p.replace(" ", "") for p in parts)
        while wid in ways:  # the same planter in the same place with another wait or prize
            wid += "+"
        cool = 0.0 if days == "-" else ONCE if days == "once" else float(days.strip("?"))
        ways[wid] = dict(item=key, planter=planter, steps=steps, any=[p if p in ("any", "red", "blue", "white") else "" for p in parts],
                         days=round(cool, 2), guess=days.endswith("?"), gives=gives)
        items[key]["ways"].append(wid)
    return items, ways


# What the 15 bonuses of before were called: {old name: (item, {planter: ...} in the order of its ways)}
OLD = {"loaded_dice": ("loaded_dice", "HeatTreated Hydroponic"), "glue": ("glue", "Candy"), "stingers": ("stinger", "RedClay"), "red_extract": ("red_extract", "HeatTreated"),
       "blue_extract": ("blue_extract", "Hydroponic"), "oil": ("oil", "Hydroponic"), "enzymes": ("enzymes", "HeatTreated"), "smoothie": ("super_smoothie", "Plenty"),
       "tacky_dice": ("loaded_dice", "Tacky"), "neonberry": ("neonberry", "Pesticide"), "converters": ("micro_converter", "BlueClay"), "glitter": ("glitter", "Petal"),
       "star_jelly": ("star_jelly", "Petal"), "swirled_wax": ("swirled_wax", "Plastic Candy RedClay Tacky Pesticide HeatTreated Hydroponic Petal"),
       "caustic_wax": ("caustic_wax", "Plastic Candy RedClay BlueClay Tacky HeatTreated Hydroponic Petal")}


def old_ways(items, ways, name):
    """The ids of an old bonus, in the old order."""
    item, pots = OLD[name]
    return [next(w for w in items[item]["ways"] if ways[w]["planter"] == p) for p in pots.split()]
