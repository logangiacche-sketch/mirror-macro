# Mirror Macro

A Bee Swarm Simulator macro for Windows with AI token gathering, blooms, planters, bug runs, quests, bosses (beta) and Discord reports. It has built-in ways to play Pine Tree, Bamboo, Blue Flower, Pepper and blooms.

| Page | What is there |
| --- | --- |
| Gather | Fields, hotbar boosts, settings, and AI Gather with the AI Editor |
| Collect | Dispensers, bug runs, bosses (beta), boosters, Memory Match, Beesmas, Honeystorm, and the Sticker Printer, Sticker Stack and Nectar Condenser |
| Planters | Three slots. **Automatic** picks for the nectar and guaranteed bonus items you want. In **Manual**, press Add track, pick any planter and its field, and it is planted once |
| Quests | Polar Bear, Bucko Bee and Riley Bee |
| Tools | The blender queue, Tad sync for a second computer, and collecting duped ability tokens for the Glitched Drive |
| Reports | Live numbers, the items you gained and used, how far the blender queue is, everything that happened, and Discord with a live feed |

**Using macros is at your own risk.** The macro only looks at the screen and presses keys. It does not read or change the game's memory.

## Start

1. Open Bee Swarm Simulator and join a server. Mirror Macro finds your hive slot, or claims a free hive if you have none.
2. Download [Mirror-Macro.exe](https://github.com/logangiacche-sketch/mirror-macro/releases/latest/download/Mirror-Macro.exe), open it and press **Install and open**. It brings everything it needs, asks for no admin rights and makes a shortcut. If you have the source folder instead, double-click `Start Macro.bat`. The first run installs what it needs and makes a `Mirror Macro` shortcut with the logo, which you can move to your desktop.
3. Answer the quick setup: movement speed, glider and red cannon.
4. Open a field on **Gather** and press **Try it**. If your character ends up in the middle of the field, you are ready.
5. Press Start, or F1 in the game. F2 pauses, F3 stops, F4 hides the overlay.

## Giving it to friends

Send them the link to the newest release on GitHub, or `Mirror-Macro.exe` from it, nothing else. It holds Mirror, Python and every library, and none of your settings, webhook or training pictures.

- Windows may say "Windows protected your PC", because the file is not signed. **More info**, then **Run anyway** opens it.
- It needs 64-bit Windows 10 or 11 and installs in `%LOCALAPPDATA%\Mirror Macro`.
- **Update:** Mirror updates itself. While it is open it looks for a newer release on GitHub every six hours, downloads it and uses it the next time it opens. Settings are kept, and when a new version can not open, the one before comes back. Settings, General turns it off.
- **Remove:** delete that folder and the shortcuts on the desktop and in the Start menu.

## In the game

- Use the default movement keys and camera: `Movement mode: Default`, `Camera mode: Default`.
- Set the Windows display scale so that Roblox is not stretched, and turn off night light, HDR and colour filters. The macro reads exact colours.
- The duped token tool opens the chat window by itself. It only clicks the chat button and never types.
- The inventory's Grid View is turned off when the macro looks for an item, because it finds items by name.
- Keep the Roblox window visible. The macro pauses itself if it cannot bring the game forward.

## How the AI plays

**Built in:** pick one at the top of Pattern in a field. Their place, camera and play are fixed.

| Pattern | What it does |
| --- | --- |
| AI Pine | Sprinkler in the corner, shift lock on, looks along the edge and across the field in turns to pop bubbles |
| AI Bamboo, AI Blue Flower | Sprinkler at the near end, shift lock on, farms in a line from side to side |
| AI Pepper | Smiley and duped tokens first, runs over the targets, stands in Precise Marks, keeps flames going |
| Bloom Gather | Any field. Works at blooms and collects their petals |

**AI Gather** plays every field the same way, without shift lock. Your hive only decides which tokens go first. **Open AI Editor** has the token order, the tuning and a simulator for AI Gather and each built-in. Tokens are ranked from best to worst. Drag them to change the order. **Show more** lists the less important ones.

**Loot mode:** set **Go for** to Loot and press **Choose** to pick the tokens you want and drag them into order. It leaves boosts and other abilities alone, except Token Link, which collects everything in the field. AI presets keep their own order.

**Camera sweep:** AI Gather turns the camera once all the way round, about a second, to find the tokens behind it. Tuning sets how often, and whether it goes back to where it looked.

**Blooms** pop once enough pollen was collected around them, and stay 20 seconds. Mirror reads the sign above a bloom, not the bloom itself: its level, and how long it stays. The level tells how much pollen it needs in that field and how many petals it has, level × 2 ÷ 5 rounded down, plus 3, up to 11. It gathers around it until it pops, learns how fast you fill one in that field, and leaves those alone that you cannot fill in time. Then it walks the shape of the petals: a triangle for 3, a square for 4, up to nearly a circle for 11. They land 3.7 tiles from the bloom, and the first one always in the same direction on the map, so it never has to look for them. A quest that asks for petals of one colour is done in a field where that colour grows, and only at blooms that have it.

**Speed:** finding tokens runs on the graphics card if it can (DirectML), otherwise on the processor.

**Slow computers:** switch on **ECO mode** in Settings, General. It spots tokens in a smaller picture and looks at most 12 times a second, for a bit more than half the work. Small and far tokens are missed more often. If resets fail, raise **Wait between reset keys** there too.

**Overlay:** the boxes stay on their tokens while you walk, because Mirror works out from your steps where they move to on the screen until the next look. Sprinklers get a blue box.

**Duped tokens** have a black and white ring and float 14 studs above the ground. Mirror stands right below them for about a second, and may use the entire field for them. The round yellow icon above your own head looks a little like one and is ignored.

**Finding the way from your hive:** after every reset Mirror looks for your honeycomb, turns the camera to it when it faces the wrong way, and measures your hive slot until it gets the same one twice. When the red cannon is not where it should be, it walks on to the cannon and measures the slot again.

**Missed pads:** when the button of a machine, bear or planter does not show up, or it does not land in the field, Mirror resets and goes again, by cannon and on foot in turn. It does so up to 5 times, which you can change in Settings, Advanced. Then the job waits 10 minutes.

**Quests:** Mirror looks in the quest log while it is still in the field, about when the line should be full, and leaves as soon as the field has nothing more to give. A bug that a quest asks for is fought in a field the quest also wants pollen from when there is one, and Mirror stays there to gather. When several quests are on, it prefers a field that helps more than one of them. A quest is only handed in when every line of it was seen and is complete.

**Planter bonus items:** Planters, Bonus items lists 41 items and the planters that give them, with the fields in order and the cooldown. Tick what you want. Mirror grows it step by step, one bonus at a time, waits until it can pay again and also counts harvests it made for something else. A cooldown with a ? has never been measured, so a month is assumed; the gear changes it. In Manual, bonus items use a slot that you leave empty.

**Planter schedule:** in Manual, drag the right side of a planter to set how long it grows, from 15 minutes to fully grown. Refresh works the plan out again and Clear empties it.

**Storms:** after starting the Honeystorm or the Snow Machine, Mirror walks into the Clover Field, tilts the camera to the second highest view and collects until the storm is over. Honey comes first in its own honeystorm and snowflakes in its own snowstorm. At any other time they rank as set under AI.

**Glider only:** the Gummy Beacon and the Robo Party Cake can only be reached by cannon and glider. Without them Mirror says so once and skips these two.

**Corrupted fields:** the chat is read every second. When Science Bear says a field is corrupted, Mirror stops what it is doing and goes there, except in the middle of planters, quests or memory match. It collects every ability token, because that is what makes duped ones, and searches all four parts of the field. It stays for 5 minutes, counted from when it gets there. You can change that under Tools, Duped tokens. If you die there, it goes back for the time that is left. If another field gets corrupted meanwhile, it finishes the first one and then goes there.

**Depth:** the AI sets the camera to an exact angle and works out from it where on the ground each token lies, near or far, in the middle or at the side. It takes the average of several looks, corrects its own position by things that lie still, and remembers for 4 seconds what the camera has turned away from.

**Choices:** it compares whole trips of up to four tokens and starts the one that brings the most before the tokens disappear. A group beats a single closer token. Token Link counts for everything it brings in. On the way it runs through a token to the next one without stopping.

**Staying in the field:** the AI knows the size of every field and sees where the flowers end, so it keeps correcting its own position and turns back before the edge. While it walks in a field the keys are let go before the edge, whatever it is doing, also in patterns. If it sees no field under its feet it walks back to the middle. With a Supreme Saturator it uses the sprinkler for that too. Tuning has a limit for how far it may go from the sprinkler, which is off at first. Before it goes home it returns to the sprinkler, so the way back starts from the right place. Petal quests, corrupted fields and loot from bugs may take it further.

After walking over a token, the AI looks back at the spot. Only a token that is really gone is counted. If it is still there, it tries again with a slightly different aim, remembers the aim that worked, and leaves the spot alone after three tries.

The simulator plays your settings and the tested ones in the same made-up field. It is good for comparing settings, not for predicting honey.

## Going places

- **Bees first:** after a reset it waits 15 seconds, until all your bees are out of the hive, before it goes to a field, bug or boss. It walks to the cannon in that time and waits there. Making honey counts towards it too. Change it under Bugs, Settings.
- **Speed:** Haste and the other speed icons at the top are read all the time, with their numbers, so every step has the right length.
- **Your hive:** the first trip starts along the hives, and Mirror learns on the way which one is yours. Without a hive it walks past them and claims the first free one.
- **Arriving:** every trip ends at a spot in the field that was measured in the game, so Mirror walks from there straight to the place you chose, once, without looking round or correcting. A trip it has no number for is measured the first time. Pepper is the only big field without a built-in number.
- **Dying:** if you wake up at the hive in the middle of gathering or a fight, it notices, waits for the bees and goes back. It tries a bug once more, then again 5 minutes later.
- **Way home:** Reset is the default, because it takes about 4 seconds instead of 16 to 37. Mirror makes honey and waits for your bees before it leaves again. Glide and Walk are still there under Go home by.
- **Home from Pine Tree:** on foot or by reset. On foot it jumps off the edge near Polar Bear and opens the glider.
- If a way home misses the hive once, it resets in that field until you restart Mirror.

- **Walls:** when the world stands still on a longer walk, it is pushing against something, so it goes on in the next direction of the route. Settings, Advanced has a switch for it.

## Bosses (beta)

Collect, Bosses. Mirror stays in front of the boss in a straight line and steps back when it comes closer, always inside the field. Watch the first fight with each one.

- **Kill now:** goes to that boss at once, tries up to 5 times and stops as soon as it is down. It works without turning the boss on. Stop the macro first.
- **Coconut Crab:** while coconuts fall it leaves the red circles, with the glider when the player is slow. While the crab uses its claws it stays far back and off to one side. As soon as the crab starts to run at it, it leaves early for the other side, never forwards.
- **Tokens during the fight:** pick which ability tokens are worth walking to, best first. Token Link is at the top.
- **Loot:** AI Gather collects what the boss leaves for a minute. Set how long.
- **Amulets** of King Beetle and Stump Snail: keep yours, take the new one, or wait until you choose. While it waits it moves now and then, so the game does not disconnect you.
- **Stump Snail** keeps its health when you leave, so a fight can take several visits. With Kill now it stays until the snail is gone, which can take many hours. A try of more than 15 minutes does not count towards the 5, and after a disconnect it joins again and goes on.

## Machines

Collect, Machines. Each has a limit on what it may spend, and stops there.

- **Sticker Printer:** one sticker an hour with the kind of egg you pick. No other egg is ever used.
- **Sticker Stack:** a boost with 25 tickets. It never gives away a sticker.
- **Nectar Condenser:** makes a vial once you have 12 hours of a nectar, on top of what you want to keep.

## Tad sync

Tools, Tad sync, for two computers that gather in the same field.

1. On the main: switch it on and press **Make a code**.
2. On the other computer: switch it on, pick **The Tad alt** and type in the code.
3. Join the same server on both, for example with the same private server link.

The alt goes to the field the main is in, and can start and stop with it. Messages go through ntfy.sh, a free public relay, encrypted with your code. No account is needed. Only the field and whether Mirror runs are sent.

## The blender queue

Tools, Blender. Queue what you want, such as 50 Tropical Drinks, 5 at a time. Mirror counts your supplies in the inventory, crafts the parts first, and comes back when the blender is done. It only collects what the next batch is missing: with enough for 3 of 5, it gets the supplies for 2. While the queue is on it goes before every other job: Mirror leaves the field as soon as the blender is done.

- **Missing supplies** come from the Coconut, Strawberry and Blueberry Dispensers and from AI Gather in the field that drops them. There it goes straight for what the queue is short of, before any other token. Neonberries, Bitterberries, Honeysuckle, Whirligigs and Magic Beans you need to get yourself.
- **Override tasks:** press **Choose** and click what may go before the queue, such as Beesmas machines, dispensers or bug runs. When one is ready, Mirror leaves the field, does it and carries on with the queue.
- **You have:** if a number could not be read, type it in.
- **Royal Jelly:** buying is on unless you switch it off. Set the most honey it may spend. Mirror counts one million for each, the highest price, and only presses Buy when the shop shows the right amount.
- **Tickets:** speeding up is on unless you switch it off. Set the most tickets it may spend. One ticket finishes 10 Gumdrops or Moon Charms, or 1 of anything else, so Mirror makes those two in full tens. It reads the price on the button before it pays, and puts the next part in right away, all in one visit.
- **The way to the shop** has to be shown once: press **Show Mirror the way**, and walk from the red cannon to the Royal Jelly Shop with the keyboard only.

## Train the AI

This is a separate program that Mirror does not need. Leave out `trainer`, `ui/trainer.html`, `ui/trainer.js` and `Train AI.bat` when you share Mirror.

1. Open `Train AI.bat` and press **Get it** once. This downloads PyTorch (2.5 GB) into `userdata/training/env`.
2. Switch on **Record**. It saves 21 pictures a second while Roblox is in front, about 17 hours in 50 GB, and then replaces the oldest video. It skips menus, frozen screens and moments when the game is covered.
3. Start training. Mirror can gather at the same time.
4. Look at **Check the data** now and then and mark what is wrong. Those are never learned, and answers you confirm count more than hours of video.
5. Press **Use it**. AI Gather then uses your model, and you can always go back.

There are two networks. One finds things, the other looks at each find up close and says what it is, or that it is nothing. They practise on drawn scenes, where the right answer is always known: every token from every side, behind bubbles and next to balloons. What they do badly in the exam is drawn more often. Your footage teaches them what the real game looks like.

The model only learns from things it sees in the same place in several pictures. Moments where the pictures disagree are thrown away. A mistake can look the same in every picture too, so a second model has to agree. That one was trained on finds that were checked by eye and never learns from your footage, so it cannot pick up mistakes. What it refuses is learned as "not a token". Things on the same spot of the screen again and again, such as buttons, are left out. A test on pictures it never learned from decides whether a round is kept. Your footage stays on your computer.

## Discord

Paste a webhook link on Reports, Discord, and updates are on. The live feed is one message whose picture changes about once a second. Discord does not let webhooks send video and slows them down when it is busy. The feed moves itself below newer messages. It shows your whole screen to everyone in that channel.

### Control it from Discord

A webhook can only post, so for buttons you make a bot of your own, once:

1. Turn on Discord bot on Reports, Discord, and press Open the Discord page.
2. Press New Application, then on the Bot page Reset Token, and copy the token.
3. Paste it in Mirror. The bot comes online. Press Add it to a server and pick a server of your own.
4. Type `/mirror` there.

The panel has the same pages and tabs as Mirror: Gather, Collect, Planters, Quests, Tools, Reports, Settings and the AI Editor, with a button or list for every setting. Start, Pause, Stop and a picture of the game are always at the top, and your items are always at the bottom, with what you gained or used since Start. Start also opens Roblox when it is closed. The overview goes on by itself every 15 seconds while something changes. Other pages change when you press something or when your items were counted, so that a list you have open does not close.

A few things need the computer: dragging on the planter schedule (the panel adds, moves and removes planters with lists), watching the simulator, teaching the AI with a picture, showing the way to the Royal Jelly Shop, loading a file with settings, and the bot token.

Your webhook, private server link and Tad code are never shown in Discord, and only the owner can change them. Everybody in the channel can see the panel, so use a private one. Only you, the owner of the bot, can use it, plus the Discord user IDs you add. The bot cannot read messages and asks for no rights in the server. Mirror has to be open on the computer. Use a bot for one computer only. Anyone with the token can act as your bot, so keep it private. If it gets out, press Reset Token again.

## Items

While your bees make honey at the hive, Mirror looks through your inventory one page at a time and compares it with what you had at Start. Reports, Overview shows what you gained and used, and so do the Discord reports. It never leaves a field for this. It opens the inventory once about every 20 minutes and reads the whole list in one go, which can take up to half a minute longer than making the honey. The game window has to be at least 1060 wide. Planters are not counted. Switch it off with Track my items.

## Getting back in

When you are disconnected, Roblox closes or freezes, or the game moves you to another server, Mirror joins again, claims a free hive and carries on. To notice a move it reads the log files that Roblox keeps on your computer. After 10 tries it waits 5 minutes and starts over, until you are back.

When your hive is not found 5 times in a row, Mirror closes Roblox, joins again and claims a free hive. You can change the number in Settings, Reconnect.

Recover by itself, in the same place, keeps one problem from ending the night:

- An unexpected error only skips that job for 10 minutes. After 3 in ten minutes Roblox is started again, and after 12 in an hour Mirror stops.
- A short job, such as a dispenser or a bug run, that takes over 15 minutes is broken off.
- When 5 jobs in a row fail, or no honey comes in for 30 minutes, Roblox is started again, at most twice an hour.
- When another window is in front, Mirror pauses, and goes on once nobody has used the computer for 2 minutes.

## If something is off

| Problem | Try |
| --- | --- |
| Stops short of fields or walks past them | Check movement speed in Settings. It must be the value with no haste active. |
| Misses the hive when walking back | Open the field and set Go home by to Reset. |
| Chases things that are not tokens | AI Editor, Check a picture, Capture game, click the mistake, Not a token. Or raise How sure it must be in Tuning. |
| Stands in the wrong place for duped tokens | Open AI Editor, Tuning, Height of duped tokens. |
| Quests, planters or chat do nothing | Windows needs an English text recognition language: Settings, Time and language, Language, English, Optional features. |

Settings live in `userdata`. Your webhook, bot token and private server link are stored there in plain text, so do not share that folder. Use Settings, Profiles, Copy my settings instead, which leaves them out.

## For developers

```
.venv\Scripts\python -m pytest -q            tests, with a pretend game
.venv\Scripts\python -m bssmacro --dev 8765  interface in a browser, with separate settings
```

**A new release:** commit and push, then `python tools\release.py 1.2.0 "path\to\an earlier Mirror-Macro.exe" "What is new" --publish`. It checks that the new version opens, makes the EXE and the update, and puts them on GitHub. Everyone's Mirror picks it up from there.

`tools/import_routes.py` converts Natro routes, `tools/fit_defaults.py` picks default path sizes, `tools/make_logo.py` draws the logo, `tools/train_detector.py` holds the network and its training pictures, and `trainer/train_ai.py` is what the trainer runs.

## Credits and licence

GPL-3.0, see `LICENSE.md`. Travel routes, planter growth tables, interface reference images, field start spots and many timings are adapted from [Natro Macro](https://github.com/NatroTeam/NatroMacro) by the Natro Team, also GPL-3.0. Game pictures in `ui/img` and game facts come from the [Bee Swarm Simulator Wiki](https://bee-swarm-simulator.fandom.com/wiki/Bee_Swarm_Simulator_Wiki). The pictures belong to Onett and the game's artists. Not affiliated with Onett or Roblox.
