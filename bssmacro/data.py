"""Static Bee Swarm Simulator facts.

Sources: bee-swarm-simulator.fandom.com (fields, mobs, cooldowns, quests,
nectar, tokens) and Natro Macro (GPL-3.0; field sizes, planter growth table,
default gather settings). Cooldowns are seconds.
"""
import json
import math
import re
from pathlib import Path

from . import bonus

ASSETS = Path(__file__).parent / "assets"
PLACE_ID = 1537690962
H, M = 3600, 60


def _f(color, zone, nectar, fwd, side, pattern, cam, turns, spr, dist, reps, ilr, boost):
    # fwd / side: half-size of the field in tiles in the arrival camera direction
    return dict(color=color, zone=zone, nectar=nectar, half=[fwd, side], pattern=pattern,
                camera_dir=cam, camera_turns=turns, location=spr, distance=dist, reps=reps,
                invert_lr=ilr, booster=boost)


FIELDS = {
    "Sunflower": _f("white", 0, "Satisfying", 5.6, 9.0, "Corner Snake", "none", 1, "Upper Left", 8, 4, True, "mountain"),
    "Dandelion": _f("white", 0, "Comforting", 11.2, 4.5, "Corner Snake", "none", 1, "Upper Left", 10, 6, True, "mountain"),
    "Mushroom": _f("red", 0, "Motivating", 5.6, 7.9, "Corner Snake", "none", 1, "Upper Left", 8, 2, True, "red"),
    "Blue Flower": _f("blue", 0, "Refreshing", 12.4, 3.4, "Corner Snake", "right", 2, "Center", 1, 7, False, "blue"),
    "Clover": _f("mixed", 0, "Invigorating", 9.0, 6.8, "Stationary", "none", 1, "Center", 1, 1, False, "mountain"),
    "Strawberry": _f("red", 5, "Refreshing", 6.8, 9.0, "Corner Snake", "right", 2, "Upper Right", 6, 1, True, "red"),
    "Spider": _f("white", 5, "Motivating", 9.0, 9.0, "Corner Snake", "none", 1, "Upper Left", 6, 1, True, "mountain"),
    "Bamboo": _f("blue", 5, "Comforting", 13.5, 5.6, "Corner Snake", "left", 2, "Upper Left", 4, 3, True, "blue"),
    "Pineapple": _f("white", 10, "Satisfying", 7.9, 13.5, "Corner Snake", "none", 1, "Upper Left", 8, 1, True, "mountain"),
    "Stump": _f("blue", 10, "Motivating", 6.8, 6.8, "Stationary", "none", 1, "Center", 1, 1, False, "blue"),
    "Cactus": _f("mixed", 15, "Invigorating", 6.8, 11.2, "Stationary", "none", 1, "Center", 1, 1, False, "mountain"),
    "Pumpkin": _f("white", 15, "Satisfying", 6.8, 11.2, "Corner Snake", "right", 2, "Right", 8, 5, True, "mountain"),
    "Pine Tree": _f("blue", 15, "Comforting", 11.2, 7.9, "Corner Snake", "left", 2, "Upper Left", 7, 3, False, "blue"),
    "Rose": _f("red", 15, "Motivating", 11.2, 6.8, "Corner Snake", "left", 4, "Lower Right", 10, 1, True, "red"),
    "Mountain Top": _f("mixed", 25, "Invigorating", 10.1, 6.8, "Corner Snake", "left", 4, "Lower Left", 5, 3, False, None),
    "Coconut": _f("white", 35, "Refreshing", 6.8, 10.1, "Corner Snake", "right", 2, "Right", 6, 3, True, None),
    "Pepper": _f("red", 35, "Invigorating", 6.8, 10.1, "Corner Snake", "none", 1, "Upper Right", 7, 5, False, "red"),
}
# the real size of the fields in flowers: along the arrival view, and across it. Stump is round
FLOWERS = {"Sunflower": (20, 33), "Dandelion": (36, 18), "Mushroom": (23, 32), "Blue Flower": (43, 17), "Clover": (29, 26), "Strawberry": (22, 26),
           "Spider": (26, 28), "Bamboo": (39, 18), "Pineapple": (23, 33), "Cactus": (18, 33), "Pumpkin": (17, 33), "Pine Tree": (31, 23),
           "Rose": (31, 20), "Mountain Top": (28, 24), "Coconut": (21, 30), "Pepper": (21, 27)}
FLOWER = 0.97  # flowers to a tile of walking
SHADE = {"Spider": 3.8}  # tiles at the far end that lie in deep shadow, so that the field seems to end before them


# Storms drop their tokens in the fields, not at the machine: (field, the walk from the pad into it, where that ends in tiles from the middle, the token to go for first)
STORMS = {"honeystorm": ("Clover", [["walk", 0.5, ["left"]], ["walk", 7.0, ["forward", "left"]], ["walk", 12.0, ["forward"]], ["press", "cam_left", 2]], (-2.0, -1.5), "honey"),
          "snow_machine": ("Clover", [["walk", 20.0, ["left"]], ["walk", 17.0, ["forward"]], ["walk", 4.0, ["forward", "left"]], ["walk", 9.0, ["forward"]], ["press", "cam_left", 2]], (-0.5, -1.25), "snowflake")}
LANDINGS = {"Spider/cannon": (3.0, 9.8), "Pine Tree/cannon": (0.0, 4.6), "Blue Flower/cannon": (-1.8, 0.2), "Bamboo/cannon": (-3.6, 0.2), "Rose/cannon": (4.8, 0.5),
            "Sunflower/walk": (0.0, 2.2), "Clover/cannon": (-5.2, -2.5), "Strawberry/cannon": (3.5, 0.8), "Mushroom/walk": (-3.5, 1.5), "Pineapple/cannon": (3.8, 3.2),
            "Dandelion/walk": (4.0, -1.0), "Pumpkin/cannon": (1.3, 6.3), "Mountain Top/cannon": (1.2, 0.8), "Coconut/walk": (3.0, 0.0), "Pepper/walk": (0.5, 0.75)}  # "field/cannon": where that trip ends, in tiles from the middle of the field. Measured in the game


def outline(field):
    """The part of a field that can be seen: half its depth and width in tiles, and how far its middle lies from the real one."""
    deep, wide = (n / 2 / FLOWER for n in FLOWERS[field])
    dark = SHADE.get(field, 0.0) / 2
    return [deep - dark, wide], (0.0, -dark)
FIELD_PATHS = json.loads((ASSETS / "field_paths.json").read_text())  # made by tools/fit_defaults.py, sizes in studs
LOCATIONS = ["Center", "Upper Left", "Upper", "Upper Right", "Left", "Right", "Lower Left", "Lower", "Lower Right"]
SPRINKLERS = {"None": 0, "Basic Sprinkler": 1, "Silver Soakers": 2, "Golden Gushers": 3,
              "Diamond Drenchers": 4, "The Supreme Saturator": 1}

# respawn is the wiki base time. Gifted Vicious Bee takes 15% off.
MOBS = {
    "Ladybug": dict(respawn=5 * M, level="1-3", bees=0, fields={"Mushroom": 1, "Clover": 1, "Strawberry": 2}),
    "Rhino Beetle": dict(respawn=5 * M, level="1-5", bees=0,
                         fields={"Blue Flower": 1, "Clover": 1, "Bamboo": 2, "Pineapple": 1}),
    "Spider": dict(respawn=30 * M, level="4", bees=5, fields={"Spider": 1}),
    "Mantis": dict(respawn=20 * M, level="4-6", bees=10, fields={"Pineapple": 1, "Pine Tree": 2}),
    "Scorpion": dict(respawn=20 * M, level="5-6", bees=15, fields={"Rose": 2}),
    "Werewolf": dict(respawn=1 * H, level="7", bees=15, shared=True,
                     fields={"Pumpkin": 1}),
}


def _c(name, group, route, cooldown, gives, need, **kw):
    return dict(name=name, group=group, route=route, cooldown=cooldown, gives=gives, need=need, **kw)


COLLECT = {
    # dispensers
    "blueberry": _c("Blueberry Dispenser", "dispenser", "blueberrydis", 4 * H, "Blueberries", "BSS Club, Blue HQ"),
    "strawberry": _c("Strawberry Dispenser", "dispenser", "strawberrydis", 4 * H, "Strawberries", "BSS Club, Red HQ"),
    "coconut": _c("Coconut Dispenser", "dispenser", "coconutdis", 4 * H, "Coconuts", "Coconut Cave"),
    "glue": _c("Glue Dispenser", "dispenser", "gluedis", 22 * H, "Glue and Unlimited Gumdrops", "Goo Hotshot badge",
               hotbar="Gumdrops"),
    # passes and machines
    "wealth_clock": _c("Wealth Clock", "machine", "clock", 1 * H, "Tickets and Honey Per Pollen", "5 bee types"),
    "ant_pass": _c("Free Ant Pass", "machine", "antpass", 2 * H, "1 Ant Pass (max 10)", "Ant Gate"),
    "robo_pass": _c("Free Robo Pass", "machine", "robopass", 22 * H, "1 Robo Pass (max 10)", "30 bees"),
    # HQ boosters
    "blue_booster": _c("Blue HQ Booster", "booster", "blue", 45 * M, "Random blue field boost, 15 min",
                       "5 blue bee types", kind="gtb"),
    "red_booster": _c("Red HQ Booster", "booster", "red", 45 * M, "Random red field boost, 15 min",
                      "5 red bee types", kind="gtb"),
    "mountain_booster": _c("Mountain Top Booster", "booster", "mountain", 45 * M,
                           "Random white or mixed field boost, 15 min", "20 bee types", kind="gtb"),
    # memory match
    "mm_basic": _c("Memory Match (Basic)", "memory", "normalmm", 2 * H, "4x4 board, 25,000 honey", "Pro Shop area",
                   grid=[4, 4]),
    "mm_mega": _c("Mega Memory Match", "memory", "megamm", 4 * H, "4x4 board, 500,000 honey", "Badge Bearer's Guild",
                  grid=[4, 4]),
    "mm_night": _c("Night Memory Match", "memory", "nightmm", 8 * H, "4x4 board, night only", "Night time", grid=[4, 4]),
    "mm_extreme": _c("Extreme Memory Match", "memory", "extrememm", 8 * H, "5x4 board, best rewards", "35 bee zone",
                     grid=[5, 4]),
    "mm_winter": _c("Winter Memory Match", "memory", "wintermm", 4 * H, "5x4 board, Beesmas only", "Beesmas",
                    grid=[5, 4], beesmas=True),
    # misc
    "honeystorm": _c("Honeystorm", "misc", "honeystorm", 4 * H, "20 seconds of honey and ticket tokens",
                     "4 legendary types", tokens=True, storm=24),
    # Beesmas
    "stockings": _c("Stockings", "beesmas", "stockings", 1 * H, "1 beequip and 2 items", "Brown Bear's quest", tokens=True),
    "feast": _c("Beesmas Feast", "beesmas", "feast", 90 * M, "Bond, treats, Bitterberries", "Polar Bear's quest", tokens=True),
    "samovar": _c("Samovar", "beesmas", "samovar", 6 * H, "Nectar and Honeysuckle", "Dapper Bear's quest", tokens=True),
    "snow_machine": _c("Snow Machine", "beesmas", "snowmachine", 2 * H, "30 second snowstorm of tokens",
                       "Bucko Bee's quest", tokens=True, storm=30),
    "candles": _c("Honeyday Candles", "beesmas", "candles", 4 * H, "3 red bees and 3 waxes", "Riley Bee's quest", tokens=True),
    "lid_art": _c("Onett's Lid Art", "beesmas", "lidart", 8 * H, "Items, 3 bees, Guiding Star", "Onett's quest", tokens=True),
    "gingerbread": _c("Gingerbread House", "beesmas", "gingerbread", 2 * H, "Gingerbread Bears", "Mother Bear's quest"),
    "wreath": _c("Honey Wreath", "beesmas", "wreath", 30 * M, "Converts your bag, 8 honey tokens", "Black Bear's quest",
                 tokens=True),
    "gummy_beacon": _c("Gummy Beacon", "beesmas", "gummybeacon", 8 * H, "5 minute Gummy Siege", "Gummy Bear's quest",
                       cannon_only=True),
    "robo_party": _c("Robo Party Cake", "beesmas", "rbpdelevel", 3 * H, "Robo Party challenge", "Robo Bear's quest",
                     cannon_only=True),
}

NECTARS = {
    "Comforting": dict(color="#7e9eb3", perk="Convert at hive, blue pollen"),
    "Motivating": dict(color="#937db3", perk="Ability rate, convert rate"),
    "Satisfying": dict(color="#b398a7", perk="White pollen, honey at hive"),
    "Refreshing": dict(color="#78b375", perk="Unique instant conversion, red pollen"),
    "Invigorating": dict(color="#b35951", perk="Bee attack, red pollen"),
}
PLANTERS = {  # base growth hours, one-time use
    "Paper": dict(name="Paper Planter", hours=1, single=True),
    "Ticket": dict(name="Ticket Planter", hours=2, single=True),
    "Festive": dict(name="Festive Planter", hours=4, single=True),
    "Sticker": dict(name="Sticker Planter", hours=10, single=True),
    "Plastic": dict(name="Plastic Planter", hours=2, single=False),
    "Candy": dict(name="Candy Planter", hours=4, single=False),
    "RedClay": dict(name="Red Clay Planter", hours=6, single=False),
    "BlueClay": dict(name="Blue Clay Planter", hours=6, single=False),
    "Tacky": dict(name="Tacky Planter", hours=8, single=False),
    "Pesticide": dict(name="Pesticide Planter", hours=10, single=False),
    "HeatTreated": dict(name="Heat-Treated Planter", hours=12, single=False),
    "Hydroponic": dict(name="Hydroponic Planter", hours=12, single=False),
    "Petal": dict(name="Petal Planter", hours=14, single=False),
    "Plenty": dict(name="The Planter Of Plenty", hours=16, single=False),
}
GROWTH = json.loads((ASSETS / "planter_growth.json").read_text())


def planter_stats(planter, field):
    """(nectar multiplier, growth multiplier, hours to full) for a fresh field."""
    row = GROWTH.get(field, {}).get(planter)
    if row:
        return tuple(row)
    nectar = {"Festive": 3.0, "Sticker": 2.0, "Ticket": 2.0, "Paper": 0.75}.get(planter, 1.0)
    return nectar, 1.0, float(PLANTERS[planter]["hours"])


BONUS_ITEMS, BONUS_WAYS = bonus.read(FIELDS, PLANTERS)


# Quest rows are listed in quest-log order, matching the progress bars top to bottom.
POLAR_QUESTS = {
    "Spooky Stew": [("collect", "Spider"), ("collect", "Mushroom"), ("kill", "Spider"), ("kill", "Werewolf")],
    "Scorpion Salad": [("collect", "Rose"), ("kill", "Scorpion")],
    "Strawberry Skewers": [("collect", "Strawberry"), ("collect", "Bamboo"), ("kill", "Scorpion")],
    "Trail Mix": [("collect", "Sunflower"), ("collect", "Pineapple")],
    "Pumpkin Pie": [("collect", "Pumpkin"), ("collect", "Sunflower"), ("kill", "Mantis")],
    "Beetle Brew": [("collect", "Pineapple"), ("collect", "Dandelion"), ("kill", "Ladybug"), ("kill", "Rhino Beetle")],
    "Aromatic Pie": [("collect", "Rose"), ("collect", "Pine Tree"), ("kill", "Mantis"), ("kill", "Ladybug")],
    "Spiced Kebab": [("collect", "Clover"), ("collect", "Bamboo"), ("kill", "Werewolf")],
    "Candied Beetles": [("collect", "Strawberry"), ("collect", "Blue Flower"), ("kill", "Rhino Beetle")],
    "Mantis Meatballs": [("collect", "Pine Tree"), ("kill", "Mantis")],
    "Spider Pot-Pie": [("collect", "Mushroom"), ("kill", "Spider")],
    "Exotic Salad": [("collect", "Cactus"), ("collect", "Rose"), ("collect", "Blue Flower"), ("collect", "Clover")],
    "High Protein Bug Bar": [("collect", "Sunflower"), ("kill", "Mantis"), ("kill", "Scorpion"), ("kill", "Spider")],
    "Teriyaki Jerky": [("collect", "Pineapple"), ("collect", "Spider"), ("kill", "Werewolf")],
    "Thick Smoothie": [("collect", "Strawberry"), ("collect", "Pumpkin")],
    "Ladybug Poppers": [("collect", "Blue Flower"), ("kill", "Ladybug")],
    "Extreme Stir-Fry": [("collect", "Cactus"), ("collect", "Bamboo"), ("collect", "Dandelion"), ("kill", "Spider"),
                         ("kill", "Scorpion"), ("kill", "Werewolf")],
    "Prickly Pears": [("collect", "Cactus")],
    "Mashed Blooms": [("collect", "Pumpkin"), ("petals", "White"), ("petals", "Cyan"), ("kill", "Spider")],
    "Petal Tabbouleh": [("petals", "Green"), ("petals", "Pink"), ("kill", "Rhino Beetle")],
}

def _q(text):
    """"Goo: goo blue" lines -> {name: [(kind, what)]}. A bare field name means gather there."""
    out = {}
    for line in text.strip().splitlines():
        name, rows = line.strip().split(": ")
        out[name] = [tuple(r.split(" ", 1)) if r.split(" ")[0] in QUEST_KINDS else ("collect", r) for r in rows.split(", ")]
    return out


# any: gather anywhere. color: in a red or blue field. goo: the same with gumdrops. booster: use the HQ booster.
# feed: berries for a bee. ant: Ant Challenge. rage: collect Rage tokens. petals: bloom petals of a colour, anywhere or in one field.
QUEST_KINDS = ("any", "color", "goo", "booster", "feed", "ant", "rage", "petals", "kill")
BUCKO_QUESTS = _q("""
    Abilities: any field
    Bamboo: Bamboo
    Bombard: any field, kill Rhino Beetle, ant challenge, ant challenge
    Booster: any field, booster blue
    Clean-Up: Blue Flower, Bamboo, Pine Tree
    Extraction: Clover, Cactus, Pumpkin
    Flowers: Blue Flower
    Goo: goo blue
    Medley: any field, Bamboo, Pine Tree
    Picnic: Blue Flower, color blue, feed Blueberry, ant challenge, ant challenge
    Pine Trees: Pine Tree
    Pollen: color blue
    Scavenge: color blue, any field, color blue
    Skirmish: Blue Flower, kill Rhino Beetle
    Tango: color blue, any field, kill Mantis
    Tour: Blue Flower, Bamboo, Pine Tree, kill Rhino Beetle, kill Mantis
    Petals: petals Blue, petals Blue in Clover, petals Blue in Pineapple""")
RILEY_QUESTS = _q("""
    Abilities: any field
    Booster: any field, booster red
    Clean-Up: Mushroom, Strawberry, Rose
    Extraction: Clover, Cactus, Pumpkin
    Goo: goo red
    Medley: any field, Strawberry, Rose
    Mushrooms: Mushroom
    Picnic: Mushroom, Strawberry, feed Strawberry, ant challenge
    Pollen: color red
    Rampage: rage tokens, kill Ladybug, ant challenge
    Roses: Rose
    Scavenge: color red, any field, Strawberry
    Skirmish: Mushroom, kill Ladybug
    Strawberries: Strawberry
    Tango: color red, any field, kill Scorpion
    Tour: Mushroom, Strawberry, Rose, kill Ladybug, kill Scorpion
    Petals: petals Red, petals Red in Clover, petals Red in Spider""")
QUESTS = {"polar": dict(name="Polar Bear", quests=POLAR_QUESTS, need="Asks for pollen from two or three fields and a few mobs"),
          "bucko": dict(name="Bucko Bee", quests=BUCKO_QUESTS, color="blue", need="Needs the Translator and 4 blue bee types"),
          "riley": dict(name="Riley Bee", quests=RILEY_QUESTS, color="red", need="Needs the Translator, 15 bees and 4 red bee types")}
# best field of each colour by bees in the hive
COLOR_FIELDS = {"red": [(35, "Pepper"), (15, "Rose"), (5, "Strawberry"), (0, "Mushroom")], "blue": [(15, "Pine Tree"), (5, "Bamboo"), (0, "Blue Flower")],
                "white": [(10, "Pineapple"), (5, "Spider"), (0, "Sunflower")]}


def color_field(color, bees):
    return next(f for need, f in COLOR_FIELDS[color] if bees >= need)


# where most blooms of a colour grow, by bees in the hive
PETAL_FIELDS = {"blue": COLOR_FIELDS["blue"], "red": [(15, "Rose"), (5, "Strawberry"), (0, "Mushroom")], "white": [(5, "Spider"), (0, "Dandelion")],
                "cyan": [(15, "Pumpkin"), (0, "Blue Flower")], "green": [(0, "Clover")], "pink": [(5, "Strawberry"), (0, "Sunflower")]}


def petal_row(what, bees):
    """"Blue in Clover" or just "Blue" -> (the colour, the field to go to)"""
    color, _, field = what.partition(" in ")
    return color.lower(), field or next(f for need, f in PETAL_FIELDS[color.lower()] if bees >= need)


# what can lie under the cards of each Memory Match
_BASIC = ["Royal Jelly", "Ticket", "Treat", "Sunflower Seed", "Pineapple", "Blueberry", "Strawberry", "Gumdrops", "Jelly Beans", "Moon Charm", "Honeysuckle", "Magic Bean",
          "Micro-Converter", "Field Dice", "Oil", "Enzymes", "Glitter"]
MEMORY = {
    "mm_basic": _BASIC, "mm_mega": [*_BASIC, "Glue", "Coconut", "Star Jelly"],
    "mm_night": ["Moon Charm", "Magic Bean", "Glitter", "Oil", "Enzymes", "Micro-Converter", "Star Jelly", "Stinger", "Ticket", "Treat", "Honeysuckle", "Field Dice", "Night Bell", "Star Treat"],
    "mm_extreme": ["Star Jelly", "Royal Jelly", "Ticket", "Treat", "Sunflower Seed", "Pineapple", "Blueberry", "Strawberry", "Gumdrops", "Jelly Beans", "Coconut", "Magic Bean", "Oil", "Enzymes",
                   "Red Extract", "Blue Extract", "Tropical Drink", "Glitter", "Micro-Converter", "Stinger", "Cloud Vial", "Honeysuckle", "Gold Egg", "Diamond Egg", "Star Treat"],
    "mm_winter": ["Snowflake", "Festive Bean", "Gingerbread Bear", "Star Jelly", "Ticket", "Gumdrops", "Jelly Beans", "Magic Bean", "Oil", "Enzymes", "Tropical Drink", "Super Smoothie", "Glitter",
                  "Micro-Converter", "Field Dice", "Smooth Dice", "Honeysuckle", "Night Bell", "Soft Wax", "Hard Wax", "Swirled Wax", "Silver Egg", "Gold Egg", "Diamond Egg", "Star Treat"],
}
MEMORY_ITEMS = list(dict.fromkeys(i for v in MEMORY.values() for i in v))


# id: (label, group, default priority 0-10, on by default)
TOKENS = {
    "token_link": ("Token Link", "ability", 10, True), "inspire": ("Inspire", "ability", 9, True),
    "white_bomb": ("Buzz Bomb", "ability", 6, True), "red_bomb": ("Red Bomb", "ability", 6, True),
    "blue_bomb": ("Blue Bomb", "ability", 6, True), "white_boost": ("White Boost", "ability", 6, True),
    "red_boost": ("Red Boost", "ability", 6, True), "blue_boost": ("Blue Boost", "ability", 6, True),
    "red_sync": ("Red Bomb Sync", "ability", 6, True), "blue_sync": ("Blue Bomb Sync", "ability", 6, True),
    "haste": ("Haste", "ability", 7, True), "focus": ("Focus", "ability", 8, True),
    "melody": ("Melody", "ability", 8, True), "baby_love": ("Baby Love", "ability", 8, True),
    "honey_mark": ("Honey Mark", "ability", 7, True), "pollen_mark": ("Pollen Mark", "ability", 7, True),
    "mark_surge": ("Mark Surge", "ability", 6, True), "rage": ("Rage", "ability", 3, True),
    "red_pulse": ("Red Pulse", "ability", 6, True), "blue_pulse": ("Blue Pulse", "ability", 6, True),
    "beamstorm": ("Beamstorm", "ability", 7, True), "inferno": ("Inferno", "ability", 6, True),
    "flame_fuel": ("Flame Fuel", "ability", 6, True), "fuzz_bombs": ("Fuzz Bombs", "ability", 7, True),
    "pollen_haze": ("Pollen Haze", "ability", 6, True), "triangulate": ("Triangulate", "ability", 7, True),
    "target_practice": ("Target Practice", "ability", 8, True), "inflate": ("Inflate Balloons", "ability", 6, True),
    "surprise_party": ("Surprise Party", "ability", 7, True), "summon_frog": ("Summon Frog", "ability", 6, True),
    "glob": ("Glob", "ability", 6, True), "gumdrop_barrage": ("Gumdrop Barrage", "ability", 6, True),
    "impale": ("Impale", "ability", 4, True), "scratch": ("Scratch", "ability", 6, True),
    "tabby_love": ("Tabby Love", "ability", 8, True), "puppy_love": ("Puppy Love", "ability", 6, True),
    "fetch": ("Fetch", "ability", 6, True), "rain_cloud": ("Rain Cloud", "ability", 6, True),
    "tornado": ("Tornado", "ability", 6, True), "glitch": ("Glitch", "ability", 9, True),
    "map_corruption": ("Map Corruption", "ability", 9, True), "mind_hack": ("Mind Hack", "ability", 4, True),
    "smile": ("Smiley Token", "ability", 10, True), "festive_gift": ("Festive Gift", "ability", 8, True),
    "festive_blessing": ("Festive Blessing", "ability", 7, True), "beesmas_cheer": ("Beesmas Cheer", "ability", 7, True),
    "festive_mark": ("Festive Mark", "ability", 7, True), "snowglobe": ("Snowglobe Shake", "ability", 7, True),
    "honey": ("Honey", "loot", 5, True), "ticket": ("Ticket", "loot", 9, True), "treat": ("Treat", "loot", 4, True),
    "blueberry": ("Blueberry", "loot", 4, True), "strawberry": ("Strawberry", "loot", 4, True),
    "pineapple": ("Pineapple", "loot", 4, True), "sunflower_seed": ("Sunflower Seed", "loot", 4, True),
    "royal_jelly": ("Royal Jelly", "loot", 8, True), "gumdrops": ("Gumdrops", "loot", 5, True),
    "present": ("Present", "loot", 9, True), "snowflake": ("Snowflake", "loot", 7, True),
    "unknown": ("Other items", "loot", 4, True),
}
DUPED = "duped"
# what else the detector finds. New ones go at the end: models know them by their place in this list
MOBS_SEEN = dict(ladybug="Ladybug", rhino_beetle="Rhino Beetle", spider="Spider", mantis="Mantis", scorpion="Scorpion", werewolf="Werewolf", king_beetle="King Beetle",
                 tunnel_bear="Tunnel Bear", stump_snail="Stump Snail", coconut_crab="Coconut Crab", mondo_chick="Mondo Chick", commando_chick="Commando Chick",
                 vicious_bee="Vicious Bee", windy_bee="Windy Bee")
THINGS = dict(bloom="Bloom", petal="Bloom petal", balloon="Balloon", gold_balloon="Golden balloon", bubble="Bubble", gold_bubble="Golden bubble", target="Precise target",
              far_target="Purple target", precise_mark="Precise Mark", flame="Flame", puffshroom="Puffshroom", **MOBS_SEEN)
SIGHTS = [*TOKENS, *THINGS]  # in the order of its outputs

# Tokens that do the same thing in different colours share one place in the ranking.
RANKS = {
    "link": ("Token Link", "token_link"), "boost": ("Boost", "blue_boost red_boost white_boost"), "sync": ("Bomb Sync", "red_sync blue_sync"), "pulse": ("Pulse", "red_pulse blue_pulse"),
    "bomb": ("Bomb", "blue_bomb red_bomb white_bomb"), "mark": ("Mark", "honey_mark pollen_mark"), "party": ("Party Balloons", "surprise_party"), "frogs": ("Frogs", "summon_frog"),
    "love": ("Puppy Love", "puppy_love fetch"), "festive": ("Festive tokens", "festive_blessing festive_gift festive_mark beesmas_cheer snowglobe"), "flames": ("Flame Fuel", "flame_fuel"),
    "treats": ("Treats and berries", "treat blueberry strawberry pineapple sunflower_seed gumdrops"), "rare": ("Tickets and royal jelly", "ticket royal_jelly present snowflake"),
    "glitches": ("Glitch and Map Corruption", "glitch map_corruption mind_hack"), "bloom": ("Bloom", "bloom"), "unknown": ("Other items", "unknown"),
}
for _k, _v in TOKENS.items():
    if not any(_k in names.split() for _, names in RANKS.values()):
        RANKS[_k] = (_v[0], _k)

# Which tokens come first for each kind of hive. That is all the choice of a hive changes. rank: the order it goes for things, best first. The ones in more are only shown on request.
HIVES = {
    "mixed": dict(name="Mixed", about="An order that is good for any hive.",
                  rank="link focus inspire haste baby_love tabby_love party frogs sync scratch boost gumdrop_barrage pulse inferno triangulate bomb tornado beamstorm mark mark_surge bloom fuzz_bombs",
                  more="smile rare glitches melody festive target_practice flames inflate love glob rain_cloud pollen_haze rage honey impale treats unknown"),
    "blue": dict(name="Blue", about="Boosts, balloons and bubbles tokens first.",
                 rank="link boost inflate party frogs baby_love bomb haste pulse sync inspire tabby_love focus melody mark bloom fuzz_bombs honey",
                 more="smile rare glitches festive tornado rain_cloud love glob beamstorm pollen_haze mark_surge scratch gumdrop_barrage target_practice triangulate rage flames inferno impale treats unknown"),
    "red": dict(name="Red", about="Haste, bombs and critical hit tokens first.",
                rank="link inspire haste sync triangulate mark_surge rage bomb mark bloom fuzz_bombs boost focus honey impale",
                more="target_practice smile rare glitches inferno flames pulse melody baby_love tabby_love scratch festive beamstorm gumdrop_barrage pollen_haze tornado love glob rain_cloud party inflate frogs treats unknown"),
}


def hive_ranks(hive):
    """Every row of the ranking, best first: the ones to show, with the rest worked in where they belong."""
    h = HIVES[hive]
    top, more = h["rank"].split(), h["more"].split()
    # the first of the others are about as good as what is shown in the upper half, the last ones come after everything
    place = {k: i for i, k in enumerate(top)}
    place.update({k: 1.5 + i * (len(top) + 4) / len(more) for i, k in enumerate(more)})
    return sorted(place, key=place.get)


def hive_tokens(hive):
    """{token: (on, priority)} to begin with. Token Link is 10, the last one 0.5."""
    rows = hive_ranks(hive)
    out = {}
    for i, r in enumerate(rows):
        for k in RANKS[r][1].split():
            out[k] = (True, round(10 - 9.5 * i / (len(rows) - 1), 2))
    return {**{k: out[k] for k in TOKENS}, "bloom": out["bloom"]}


# The built-in ways to play one field. Nothing about them can be changed: not the place, not the camera, not what comes first.
# kind: corner (two views from a corner), line (from one end, looking along the field), free, or bloom.
# at, box: for a line, as parts of half the field from its middle: how far back the sprinkler stands and where the part ends that it uses.
# play: what differs from normal AI Gather, see PLAIN in ai.py.
BLUE_PLAY = dict(pull=30, bubbles=50, away=90, swap=4, leash=95, stay=20, distance_weight=60, dupe_priority=10, mode="honey")
PRESETS = {
    "pine": dict(name="AI Pine", field="Pine Tree", hive="blue", kind="corner", play=BLUE_PLAY,
                 about="Sprinkler in the corner. Shift lock on, and it looks along the edge and across the field in turns to pop every bubble."),
    "bamboo": dict(name="AI Bamboo", field="Bamboo", hive="blue", kind="line", at=-0.54, box=-0.34, play=BLUE_PLAY,
                   about="Sprinkler at the near end. Shift lock on, and it farms in a line from side to side with the whole field in front of it."),
    "blue_flower": dict(name="AI Blue Flower", field="Blue Flower", hive="blue", kind="line", at=-0.54, box=-0.34, play=BLUE_PLAY,
                        about="Sprinkler at the near end. Shift lock on, and it farms in a line from side to side with the whole field in front of it."),
    "pepper": dict(name="AI Pepper", field="Pepper", hive="red", kind="free",
                   play=dict(targets="smart", marks=True, flames=True, smile=20, leash=95, stay=20, distance_weight=50, dupe_priority=10, mode="honey"),
                   about="Smiley and duped tokens first. Runs over Precise Bee's targets, stands in Precise Marks and keeps flames going."),
    "bloom": dict(name="Bloom Gather", field=None, hive=None, kind="bloom", play=dict(blooms=True, leash=95, stay=20, distance_weight=50, dupe_priority=10, mode="honey"),
                  about="Looks down from high up, gathers around a bloom until it is full of pollen and pops, then runs over the petals to the next."),
}
# Blooms, from the wiki. One pops once this much pollen was collected around it, at level 1 and at level 20. In between it
# grows by the same factor every level. A new one stays 20 seconds. After it pops the next one is of a higher level, for a minute.
BLOOM_POLLEN = {"Sunflower": (30, 743e3), "Dandelion": (50, 6.25e6), "Mushroom": (50, 6.25e6), "Clover": (80, 31.7e6), "Blue Flower": (150, 3.45e6), "Bamboo": (250, 3.87e9),
                "Strawberry": (250, 3.87e9), "Spider": (1e3, 1e9), "Pineapple": (500, 2.8e9), "Stump": (5e3, 125e9), "Rose": (50, 39.1e12), "Cactus": (500, 2.8e9), "Pumpkin": (2.5e3, 6.25e6),
                "Pine Tree": (10e3, 99.4e6), "Mountain Top": (10e3, 10e9), "Coconut": (25e3, 749e9), "Pepper": (25e3, 749e9)}
BLOOM_TIME = 20.0


# camera turns to the right on the way to each field. All blooms on the map point the same way, so this tells where that is
BLOOM_SIDE = {"Bamboo": 6, "Blue Flower": 6, "Cactus": 0, "Clover": 0, "Coconut": 0, "Dandelion": 6, "Mountain Top": 0, "Mushroom": 4, "Pepper": 2, "Pineapple": 4,
              "Pine Tree": 4, "Pumpkin": 4, "Rose": 2, "Spider": 4, "Strawberry": 2, "Stump": 6, "Sunflower": 2}


def bloom_turn(field):
    """The direction from a bloom to its first petal, in radians, 0 being to the right."""
    return math.radians(180 + 45 * BLOOM_SIDE.get(field, 0))


def bloom_petals(level):
    return min(11, level * 2 // 5 + 3)


def bloom_pollen(field, level):
    low, high = BLOOM_POLLEN[field]
    return low * (high / low) ** ((level - 1) / 19)


PRESET_PITCH = {"bloom": 2}  # steps the camera looks further down than usual


# bosses. fight: how to stay alive, minutes: the longest one fight may take, moves: steps to a safe place once it is there and
# back: from there to where it leaves its loot, drops: whether it leaves tokens at all, walk: the way there without the cannon
BOSSES = {
    "King Beetle": dict(field="Blue Flower", respawn=24 * H, minutes=5, level=7, fight="corner", place="King Beetle's Lair",
                        path=[["walk", 22.5, ["right", "forward"]], ["walk", 18, ["forward"]], ["press", "cam_right", 2], ["sleep", 600], ["walk", 5, ["right"]], ["down", "jump"], ["sleep", 200],
                              ["up", "jump"], ["walk", 3, ["right"]], ["walk", 5, ["right", "forward"]], ["press", "cam_left", 2]],
                        moves=[["walk", 9, ["back"]], ["sleep", 1000], ["walk", 9, ["right"]], ["sleep", 100], ["walk", 9, ["back"]], ["sleep", 1000], ["walk", 9, ["right"]], ["sleep", 1000], ["walk", 18, ["back", "right"]]],
                        back=[["walk", 15.75, ["forward", "left"]], ["walk", 11.25, ["left"]]]),
    # it drops from the ceiling just behind the entrance 2.4 seconds after the player has set out, and crushes who is there. Walking is too slow for that
    "Tunnel Bear": dict(field=None, respawn=48 * H, minutes=3, level=9, fight="retreat", place="White Tunnel",
                        path=[["ramp"], ["cannon"], ["down", "use"], ["sleep", 100], ["up", "use"], ["sleep", 1000], ["down", "left"], ["sleep", 100], ["press", "jump", 2], ["sleep", 900], ["up", "left"], ["sleep", 6000],
                              ["walk", 10, ["forward", "left"]], ["walk", 5, ["back"]], ["walk", 15, ["right"]], ["walk", 10, ["back"]], ["sleep", 3000], ["press", "cam_right", 2], ["sleep", 2000], ["glide", 1.5, ["back"]], ["walk", 12, ["back"]], ["walk", 3.5, ["back", "left"]]],
                        walk=[["ramp"], ["walk", 67.5, ["back", "left"]], ["press", "cam_right", 4], ["walk", 23.5, ["forward"]], ["walk", 31.5, ["forward", "right"]], ["walk", 10, ["right"]], ["press", "cam_right", 2],
                              ["walk", 28, ["forward"]], ["walk", 13, ["left"]], ["walk", 25, ["right"]], ["down", "jump"], ["walk", 12, ["forward"]], ["up", "jump"], ["press", "cam_left", 2], ["walk", 35, ["forward"]],
                              ["walk", 25, ["right"]], ["walk", 12, ["forward"]], ["walk", 3.5, ["right"]], ["press", "cam_right", 4], ["walk", 37, ["forward"]],
                              ["walk", 10, ["forward", "left"]], ["walk", 5, ["back"]], ["walk", 15, ["right"]], ["walk", 10, ["back"]], ["sleep", 3000], ["press", "cam_right", 2], ["sleep", 2000], ["glide", 1.5, ["back"]], ["walk", 12, ["back"]], ["walk", 3.5, ["back", "left"]]]),
    "Coconut Crab": dict(field="Coconut", respawn=36 * H, minutes=15, level=12, fight="line", near=8.0, far=12.5, wait=(7.5, -6.8), enter=(5.0, 0.0), place="Coconut Field", falls=True),
    "Stump Snail": dict(field="Stump", half=(7, 7), respawn=96 * H, minutes=30, level=6, fight="line", near=3.0, far=7.5, wait=(0, 0), stay=True, tokens=["link", "focus", "rage"], place="Stump Field", keeps=True, drops=False),
    "Mondo Chick": dict(field="Mountain Top", respawn=1 * H, minutes=14, level=8, fight="line", near=8.0, far=13.0, wait=(0, -7.5), place="Mountain Top Field", hourly=True),
}
# Planter spots, in tiles from the middle, for fields whose own planter route ends too close to the edge or not always in the same place
PLANT_SPOTS = {"Pineapple": (7.0, 1.0), "Pumpkin": (-4.0, 2.5), "Rose": (2.0, 1.0), "Pine Tree": (0.0, 2.0)}
AMULETS = ("King Beetle", "Stump Snail")  # they can leave one, and ask whether to wear it
# ability tokens that help in a fight, best first, by their place in RANKS
BOSS_TOKENS = ["link", "impale", "focus", "rage", "melody", "haste", "inferno", "target_practice", "triangulate", "beamstorm", "scratch", "tabby_love", "baby_love",
               "bomb", "sync", "pulse", "mark", "boost", "tornado", "frogs", "fuzz_bombs", "glitches", "smile", "mark_surge"]
BOSS_FIRST = ["link", "impale", "focus", "rage", "melody", "haste"]  # those that are on at first

BAR = 2.4  # tiles: how wide a health bar is, measured in recordings. Rather too small than too large: then a boss seems closer than it is

HOTBAR_ITEMS = ["Sprinkler", "Glitter", "Field Dice", "Smooth Dice", "Loaded Dice", "Jelly Beans", "Gumdrops", "Coconut",
                "Stinger", "Micro-Converter", "Red Extract", "Blue Extract", "Oil", "Enzymes", "Glue", "Tropical Drink",
                "Super Smoothie", "Purple Potion", "Marshmallow Bee", "Magic Bean", "Cloud Vial", "Whirligig",
                "Honeysuckle", "Snowflake", "Planter", "Other"]


LOOT = [k for k, v in TOKENS.items() if v[1] == "loot"]
# loot mode: what can be picked, and the order to begin with. Token Link is the only ability in it, since it brings in the rest
LOOT_FIRST = ["token_link", "ticket", "present", "royal_jelly", "snowflake", "gumdrops", "unknown", "pineapple", "strawberry", "blueberry", "sunflower_seed", "treat", "honey"]
# groups older settings used for loot after a fight
OLD_LOOT = {"Treats": ["treat", "sunflower_seed"], "Berries": ["blueberry", "strawberry", "pineapple"], "Gumdrops": ["gumdrops"], "Tickets": ["ticket"],
            "Royal Jelly": ["royal_jelly"], "Honey": ["honey"], "Presents": ["present"], "Snowflakes": ["snowflake"], "Other items": ["unknown"]}


def route_name(field):
    return field.replace(" ", "").lower()


def public():
    """Everything the interface needs, as plain JSON."""
    from .blender import RECIPES
    return dict(blends={k: v[0] for k, v in RECIPES.items()}, fields=FIELDS, locations=LOCATIONS, sprinklers=list(SPRINKLERS), mobs=MOBS, collect=COLLECT,
                nectars=NECTARS, planters=PLANTERS, growth=GROWTH, bonus_items=BONUS_ITEMS, bonus_ways=BONUS_WAYS, memory=MEMORY, memory_items=MEMORY_ITEMS,
                quests={k: dict(name=v["name"], need=v["need"], list=list(v["quests"])) for k, v in QUESTS.items()},
                tokens={k: dict(name=v[0], group=v[1], priority=v[2]) for k, v in TOKENS.items()},
                hotbar=HOTBAR_ITEMS, presets={k: dict(name=v["name"], field=v["field"], about=v["about"]) for k, v in PRESETS.items()}, hives={k: dict(name=v["name"], about=v["about"], rank=v["rank"].split(), tokens={t: dict(enabled=on, priority=pr) for t, (on, pr) in hive_tokens(k).items()}) for k, v in HIVES.items()},
                ranks={k: dict(name=n, tokens=t.split()) for k, (n, t) in RANKS.items()},
                bosses={k: dict(level=v["level"], respawn=v["respawn"], place=v["place"], minutes=v["minutes"], hourly=v.get("hourly", False), keeps=v.get("keeps", False), fight=v["fight"], drops=v.get("drops", True)) for k, v in BOSSES.items()},
                amulets=list(AMULETS), eggs=["Basic", "Silver", "Gold", "Diamond", "Mythic"], boss_tokens=BOSS_TOKENS, loot_tokens=LOOT_FIRST)
