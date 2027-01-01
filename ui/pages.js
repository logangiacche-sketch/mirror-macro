"use strict";
// Every screen. PAGES at the end lists the sections and their tabs.
const RETURNS = [["glide", "Glide"], ["walk", "Walk"], ["reset", "Reset"]];
const pct = { step: 5, show: v => v + "%" };
const studs = { show: v => v + " studs" };
const nectarOf = f => S.data.fields[f].nectar;
/** Fields for a drop-down, each with its picture. byNectar sorts them under the nectar they give. */
const fieldList = byNectar => !byNectar ? fieldNames().map(f => ({ v: f, t: f, pic: () => art("field" + f) }))
  : Object.keys(S.data.nectars).flatMap(n => fieldNames().filter(f => nectarOf(f) === n).map(f => ({ v: f, t: f, pic: () => art("field" + f), group: n, gpic: () => nectarIcon(n) })));
const fieldPick = (label, value, onpick, opt = {}) => picker(label, fieldList(opt.byNectar), value, onpick, opt);
/** Field chips in groups, one for each nectar. */
const nectarFields = path => h("div.groups", {}, Object.keys(S.data.nectars).map(n => h("div.group", {}, h("div.gname", {}, nectarIcon(n), h("b", {}, n)), chips(path, fieldNames().filter(f => nectarOf(f) === n), f => f, dot, false))));
const cfg = () => S.config;
const fieldNames = () => Object.keys(S.data.fields);
const test = (kind, name) => act(() => api("test", kind, name), "Test started. Watch Roblox.");
const setJob = (key, ready) => act(() => api("timer", key, ready), ready ? "Set to ready" : "Cooldown restarted");
const cooldown = (key, seconds) => live(h("span.unit"), (s, el) => {
  const left = (s.timers[key] || 0) + seconds - s.now;
  el.textContent = left > 0 ? dur(left) : "Ready"; el.className = left > 0 ? "unit" : "unit good";
});
const list = names => names.length > 3 ? `${names.slice(0, 2).join(", ")} and ${names.length - 2} more` : names.join(", ");
const eye = () => h("svg.eye", { viewBox: "0 0 44 44", fill: "none", stroke: "var(--accent)", "stroke-width": 2.6, "stroke-linecap": "round", "aria-hidden": "true" },
  h("path", { d: "M4 14V9a5 5 0 0 1 5-5h5M30 4h5a5 5 0 0 1 5 5v5M40 30v5a5 5 0 0 1-5 5h-5M14 40H9a5 5 0 0 1-5-5v-5" }), h("circle", { cx: 22, cy: 22, r: 8 }), h("circle", { cx: 22, cy: 22, r: 2.6, fill: "var(--accent)", stroke: "none" }));
const tile = f => art("field" + f, "patch");
const TRIGGERS = [["gather_start", "When I start gathering"], ["gather_minute", "At a minute I pick"], ["interval", "Over and over"], ["backpack", "When my bag fills up"], ["boosted", "In a boosted field"], ["at_hive", "At the hive"], ["attacking", "In a fight"], ["quest", "Only for goo quests"]];
function stage() {
  const shot = S.extra.shot, box = S.extra.box, use = fn => act(async () => { S.extra.shot = await fn(); S.extra.box = null; draw(); });
  const file = h("input", { type: "file", accept: "image/png,image/jpeg", hidden: true, onchange: e => { const r = new FileReader(); r.onload = () => use(() => api("studio_image", r.result)); if (e.target.files[0]) r.readAsDataURL(e.target.files[0]); } });
  const label = k => k === "background" ? "Not a token" : S.data.tokens[k].name;
  const teach = k => act(async () => { const v = await api("studio_teach", k, S.extra.box); S.extra.shot = v; S.extra.samples = v.samples; S.extra.box = null; draw(); }, k === "background" ? "Got it, ignoring that" : `Learned ${label(k)}`);
  if (!S.extra.samples) { S.extra.samples = {}; act(async () => { S.extra.samples = await api("studio_samples"); if (Object.keys(S.extra.samples).length) draw(); }); }
  const taught = Object.entries(S.extra.samples), tail = taught.length > 0 && h("div.chips", { style: "padding:0" }, taught.map(([k, n]) => h("span.chip", {}, `${label(k)} ×${n}`, icoBtn("x", `Forget ${label(k)}`, () => act(async () => { S.extra.samples = await api("studio_forget", k); draw(); }, "Forgotten")))));
  if (!shot) return [h("div.stage", {}, h("div.hint", {}, "Take a picture of your game to see what the AI finds, then click anything it got wrong.", h("div.acts", {}, btn("Capture game", () => use(() => api("studio_capture")), "main"), btn("Open picture", () => file.click())), file)), tail];
  const svg = h("svg", { viewBox: `0 0 ${shot.width} ${shot.height}` }), u = shot.width / 580;
  for (const d of shot.dets) {
    const c = d.duped ? "#ff6fdc" : d.wanted ? "#74dfc3" : "#aaa", x = d.x - d.w / 2, y = d.y - d.h / 2;
    svg.append(h("rect", { x, y, width: d.w, height: d.h, rx: 3 * u, fill: "transparent", stroke: c, "stroke-width": 1.8 * u }), h("text", { x, y: y - 3 * u, fill: c, "font-size": 11 * u, "font-weight": 600, stroke: "#000", "stroke-width": 2.5 * u, "paint-order": "stroke" }, d.name));
  }
  const sel = h("rect", { fill: "#fff3", stroke: "#fff", "stroke-width": 2 * u }), show = b => { sel.setAttribute("x", Math.min(b[0], b[2])); sel.setAttribute("y", Math.min(b[1], b[3])); sel.setAttribute("width", Math.abs(b[2] - b[0])); sel.setAttribute("height", Math.abs(b[3] - b[1])); };
  if (box) show(box);
  svg.append(sel);
  const pos = e => { const r = svg.getBoundingClientRect(); return [(e.clientX - r.left) / r.width * shot.width, (e.clientY - r.top) / r.height * shot.height]; };
  let from = null;
  svg.onpointerdown = e => { from = pos(e); svg.setPointerCapture(e.pointerId); };
  svg.onpointermove = e => { if (from) show([...from, ...pos(e)]); };
  svg.onpointerup = e => {
    if (!from) return;
    const to = pos(e), hit = shot.dets.find(d => Math.abs(d.x - to[0]) < d.w / 2 && Math.abs(d.y - to[1]) < d.h / 2);
    S.extra.box = Math.hypot(to[0] - from[0], to[1] - from[1]) > 6 * u ? [...from, ...to] : hit ? [hit.x - hit.w / 2, hit.y - hit.h / 2, hit.x + hit.w / 2, hit.y + hit.h / 2] : null;
    from = null; draw();
  };
  return [h("div.stage", {}, h("img", { src: shot.image, alt: "Your game" }), svg),
    box ? h("div.acts", {}, h("b", {}, "This is"), picker("Token name", Object.entries(S.data.tokens).filter(([k]) => k !== "unknown").map(([k, v]) => ({ v: k, t: v.name, pic: () => art("tok" + k) })), null, teach, { place: "Pick a token" }), btn("Not a token", () => teach("background")), btn("Cancel", () => { S.extra.box = null; draw(); }, "bare"))
      : h("div.acts", {}, btn("Capture again", () => use(() => api("studio_capture"))), btn("Open picture", () => file.click(), "bare"), h("span.note", {}, `${shot.dets.length} found. Click a mistake, or drag around a miss.`)), file, tail];
}
const pname = k => S.data.planters[k].name.replace(/^The /, "").replace(/ Planter$/, "");
const orderRow = key => { const l = cfg().priorities; return row(["Priority", help("When several jobs are ready at once, the one with the lower number goes first. The Order tab in Settings shows them all.")], null, picker("Priority", l.map((_, n) => [n, n === 0 ? "1, first" : n === l.length - 1 ? `${n + 1}, last` : `${n + 1}`]), l.indexOf(key), v => { const n = l.filter(k => k !== key); n.splice(v, 0, key); return save("priorities", n, true); })); };
/** Everything from this session, one card for each part. */
function details() {
  const part = (title, lines, none) => [h("h2", {}, title), card(live(h("div"), (s, el) => { const l = lines(s).filter(Boolean); el.replaceChildren(...(l.length ? l : [h("p.note", {}, none)])); }))];
  const bars = (o, fmt, name) => { const l = Object.entries(o).sort((a, b) => b[1] - a[1]).slice(0, 12), top = l[0]?.[1] || 1; return l.map(([k, v]) => row(name(k), h("div.prog", {}, h("i", { style: `width:${v / top * 100}%` })), h("span.val", {}, fmt(v)))); };
  const val = (k, v) => row(k, null, h("span.val", {}, v)), n = v => v.toLocaleString(), same = k => k;
  return [part("Honey", s => s.stats.honey == null && !s.stats.rates.length ? [] : [val("Made this session", big(s.stats.earned)), val("Per hour", big(s.stats.per_hour)), val("Per second", big(s.stats.honey_s)), val("Pollen per second", big(s.stats.pollen_s)), s.stats.honey != null && val("Honey you have", big(s.stats.honey))], "Shows up a minute after you press Start."),
    part("Activity", s => bars(s.stats.time, dur, same), "Where the time goes, once the macro runs."),
    part("Bug runs", s => bars(s.stats.parts.kills || {}, n, same), "No bugs defeated yet."),
    part("Bosses", s => bars(s.stats.parts.bosses || {}, n, same), "No bosses defeated yet. Mirror counts them when the game says so."),
    part("Planters", s => [...bars(s.stats.parts.planters || {}, n, same), ...bars(s.stats.parts.nectar || {}, v => Math.round(v) + "%", k => `${k} nectar`)], "No planters harvested yet."),
    part("Quests", s => bars(s.stats.parts.quests || {}, n, same), "No quests finished yet."),
    part("Blended", s => bars(s.stats.parts.blended || {}, n, same), "Nothing blended yet."),
    part("Collected", s => bars(s.stats.parts.collected || {}, n, same), "Nothing collected yet."),
    part("Tokens", s => [s.stats.count.missed > 0 && val("Picked up at the first try", `${Math.round(100 * (s.stats.count.tokens + s.stats.count.dupes) / (s.stats.count.tokens + s.stats.count.dupes + s.stats.count.missed))}%`), s.stats.count.dupes > 0 && val("Duped tokens", n(s.stats.count.dupes)), ...bars(s.stats.names, n, k => h("span.nect", {}, art("tok" + k), S.data.tokens[k]?.name || k))], "Shows up when AI Gather collects tokens.")];
}
function chart(box, s) {
  const pts = s.stats.series;
  if (pts.length < 2 || pts.at(-1)[1] <= pts[0][1]) return box.replaceChildren(h("p.note", {}, "Your honey graph appears here after a few minutes."));
  const W = 560, H = 170, L = 56, B = 22, t0 = pts[0][0], span = pts.at(-1)[0] - t0, h0 = pts[0][1], top = Math.max(...pts.map(p => p[1])) - h0;
  const X = t => L + (t - t0) / span * (W - L - 6), Y = v => H - B - (v - h0) / top * (H - B - 12), line = pts.map(p => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(" ");
  const tip = h("div.tip", { hidden: true }), mark = h("circle", { r: 4, fill: "var(--accent)", stroke: "var(--card)", "stroke-width": 2, visibility: "hidden" });
  const svg = h("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Honey made: ${big(top)} over ${dur(span)}` },
    [0, .5, 1].map(k => [h("line", { x1: L, x2: W - 6, y1: Y(h0 + top * k), y2: Y(h0 + top * k), stroke: "var(--line)" }), h("text", { x: L - 7, y: Y(h0 + top * k) + 4, "text-anchor": "end" }, big(top * k))]),
    [0, 1].map(k => h("text", { x: L + (W - L - 6) * k, y: H - 5, "text-anchor": k ? "end" : "start" }, dur(span * k))),
    h("polygon", { points: `${line} ${X(pts.at(-1)[0])},${H - B} ${L},${H - B}`, fill: "var(--soft)" }), h("polyline", { points: line, fill: "none", stroke: "var(--accent)", "stroke-width": 2 }), mark);
  svg.onpointermove = e => { const r = svg.getBoundingClientRect(), k = Math.min(r.width / W, r.height / H), t = t0 + ((e.clientX - r.left - (r.width - W * k) / 2) / k - L) / (W - L - 6) * span, p = pts.reduce((a, b) => Math.abs(b[0] - t) < Math.abs(a[0] - t) ? b : a);
    mark.setAttribute("cx", X(p[0])); mark.setAttribute("cy", Y(p[1])); mark.setAttribute("visibility", "visible"); tip.hidden = false; tip.textContent = `${big(p[1] - h0)} after ${dur(p[0] - t0)}`; tip.style.left = `${Math.min(r.width - 140, X(p[0]) * k)}px`; tip.style.top = `${Math.max(0, Y(p[1]) * k - 34)}px`; };
  svg.onpointerleave = () => { tip.hidden = true; mark.setAttribute("visibility", "hidden"); };
  box.replaceChildren(svg, tip);
}
function discord() {
  const w = cfg().status;
  return [card(row("Webhook link", "Discord channel settings, Integrations, Webhooks. Keep it private.", h("div", { style: "width:210px" }, textBox("status.webhook", "Webhook link", { type: "password", place: "Paste it here", redraw: true }))), w.webhook && [
    toggle("status.live_feed", "Live feed", { redraw: true, hint: "Your whole screen in Discord while the macro runs", help: "One message that keeps changing its picture, as fast as Discord allows, about once or twice a second at best. It moves down by itself when another message comes in. Discord does not let a webhook send real video. Everything on your screen can be seen in that channel." }),
    row("Check it works", "Sends an example report", btn("Send a test", async e => { const b = e.currentTarget; b.disabled = true; await act(() => api("test_webhook"), "Sent. Check Discord."); b.disabled = false; }))]),
    live(h("p.note.bad"), (s, el) => { el.textContent = s.webhook_error; el.hidden = !s.webhook_error; }),
    h("p.note", {}, w.webhook ? "On. You get what it is doing, travelling, honey and pollen per second with a picture, every kill, quest and planter, problems, and reports with your items and blender queue each hour and when you stop." : "Paste a link and updates turn on by themselves."),
    h("h2", {}, "Control it from Discord"),
    card(toggle("status.bot", "Discord bot", { redraw: true, hint: "Start, stop and change the macro with buttons" }), w.bot && [
      row("Bot token", "From the Bot page of your application. Keep it private.", h("div", { style: "width:210px" }, textBox("status.bot_token", "Bot token", { type: "password", place: "Paste it here", redraw: true }))),
      row("Who else may use it", "Discord user IDs. You always can.", h("div", { style: "width:210px" }, textBox("status.bot_users", "Who else may use the bot", { place: "Nobody else" }))),
      live(h("div"), (s, el) => { const b = s.bot, key = `${b.online}${b.invite}${b.name}`; if (el.dataset.k === key) return; el.dataset.k = key;
        el.replaceChildren(b.online ? row(`${b.name || "Your bot"} is online`, "Type /mirror in your server", btn("Add it to a server", () => act(() => api("bot_page", "invite")))) : h("span")); })]),
    w.bot && live(h("p.note.bad"), (s, el) => { el.textContent = s.bot.error; el.hidden = !s.bot.error; }),
    w.bot && !w.bot_token && card(h("div", { style: "padding:12px 14px" }, h("b", {}, "Make your bot once"), h("ol", { style: "margin:8px 0 12px;padding-left:20px;line-height:1.6" }, ["Open the Discord developer page and press New Application.", "On the Bot page, press Reset Token and copy it.", "Paste it above. Your bot comes online.", "Press Add it to a server here, and pick your own server.", "Type /mirror there."].map(t => h("li", {}, t))),
      btn("Open the Discord page", () => act(() => api("bot_page", "make")))))];
}
const JOBS = { planters: "Planters", polar: "Polar Bear", bucko: "Bucko Bee", riley: "Riley Bee", corrupt: "Duped tokens", boosters: "Boosters", beesmas: "Beesmas", machines: "Dispensers", memory: "Memory Match", bosses: "Bosses", bugs: "Bug runs", blender: "Blender", gather: "Gathering" };
const order = () => [h("p.note", {}, "Drag by the dots. When several jobs are ready, the highest one goes first."),
  cfg().blender.enabled && h("p.note", {}, "The blender queue is on, so it goes before everything in this list."),
  card(sortable(cfg().priorities, (k, i) => h("div.job", {}, h("span.num", {}, i + 1), h("b", {}, JOBS[k])), l => save("priorities", l, true), "lines"))];
function hotkey(name, label) {
  const p = `hotkeys.${name}`;
  return row(label, null, h("button.btn", { "data-key": p, style: "min-width:92px;text-align:center", onclick: e => { const b = e.currentTarget; b.textContent = "Press a key"; b.onkeydown = async ev => { ev.preventDefault(); b.onkeydown = null; if (ev.key !== "Escape") { await save(p, ev.key.length === 1 ? ev.key.toUpperCase() : ev.key); labels(); } draw(); }; b.onblur = () => { b.textContent = at(p) || "None"; b.onkeydown = null; }; } }, at(p) || "None"));
}
const hotkeyPage = () => [card(hotkey("start", "Start"), hotkey("pause", "Pause and resume"), hotkey("stop", "Stop"), hotkey("overlay", "Show or hide overlay")), live(h("p.note.warn"), (s, el) => { el.hidden = !s.hotkey_failed.length; el.textContent = `Another program uses ${s.hotkey_failed.map(k => at("hotkeys." + k)).join(", ")}. Pick another key.`; })];
const look = () => card(segment("appearance.theme", "Theme", [["dark", "Dark"], ["light", "Light"], ["system", "System"]]), segment("appearance.accent", "Colour", [["mint", "Mint"], ["gold", "Gold"], ["sky", "Sky"], ["rose", "Rose"]]), toggle("appearance.on_top", "Keep window on top"), toggle("appearance.motion", "Animations"));
function reconnect() {
  const R = cfg().reconnect;
  return [card(toggle("reconnect.enabled", "Rejoin if I disconnect", { redraw: true }), R.enabled && [row("Private server link", "Empty joins a public server", h("div", { style: "width:210px" }, textBox("reconnect.private_server", "Private server link", { type: "password", place: "https://www.roblox.com/…" }))),
    more("re", () => [toggle("reconnect.public_fallback", "Try public after 5 fails"), number("reconnect.max_attempts", "Wait 5 minutes after", "tries", { hint: "Then it tries again, until it is back" }), number("reconnect.hive_misses", "Rejoin when the hive is not found", "times", { hint: "In a row. Then it claims a free hive" }), toggle("reconnect.recover", "Recover by itself", { redraw: true, hint: "Goes on after errors, and rejoins when everything fails" }), R.recover && number("reconnect.stall", "Rejoin after no honey for", "min", { hint: "0 turns it off" }), number("reconnect.delay", "Wait before joining", "sec"), toggle("reconnect.daily", "Rejoin every day", { redraw: true, hint: "Clears up slow servers" }), R.daily && row("At", null, h("input", { type: "time", value: R.daily_time, "aria-label": "Daily rejoin time", onchange: e => save("reconnect.daily_time", e.target.value) }))])])];
}
function profiles() {
  return [h("p.note", {}, "A profile keeps everything: every field and its settings, AI, boosts, collecting, planters, quests and the rest."), card(S.profiles.map(n => row(n, n === S.profile ? "In use" : null, n !== S.profile && [btn("Use", () => act(async () => { take(await api("profile", "use", n)); draw(); }, `Switched to ${n}`)), btn("Delete", async () => { if (await ask(`Delete ${n}?`, "This cannot be undone.", "Delete", { danger: true })) act(async () => { take(await api("profile", "delete", n)); draw(); }, "Deleted"); }, "bare danger")]))),
    h("div.acts", {}, btn("New profile", async () => { const n = await ask("New profile", "Starts as a copy of this one.", "Create", { input: "My profile" }); if (n) act(async () => { take(await api("profile", "create", n)); draw(); }, "Created"); }, "main")),
    card(row("Copy my settings", "Leaves out your private links", btn("Copy", () => act(async () => { await navigator.clipboard.writeText(await api("export")); }, "Copied"))),
      row("Load settings from a file", null, (() => { const f = h("input", { type: "file", accept: ".json,.txt", hidden: true, onchange: async e => { const x = e.target.files[0]; if (x && await ask("Replace this profile?", `${S.profile} will be replaced by ${x.name}.`, "Replace")) act(async () => { take(await api("import", await x.text())); draw(); }, "Loaded"); } }); return [f, btn("Choose file", () => f.click())]; })()))];
}
function advanced() {
  const g = cfg().general, C = cfg().capture;
  return [h("h2", {}, "Travel"), card(toggle("general.walls", "Notice walls on the way", { hint: "Goes on in the next direction when it stops moving" }), segment("general.move_method", "Travel by", [["cannon", "Cannon"], ["walk", "Walking"]], { hint: g.red_cannon && g.glider ? null : "Always walks without a cannon and glider" }), slider("general.key_delay", "Extra key delay", { step: 5, show: v => v + " ms", help: "How long each key is held down. Raise it if camera turns get missed on a slow computer." }), row("Reset check", "Resets and faces away from your hive", btn("Try it", () => test("reset")))),
    h("h2", {}, "When something fails"), card(number("general.max_task_retries", "Tries per job", "", { hint: "Then skipped for 10 minutes" }), number("general.pad_retries", "Retries when it misses a pad", "", { help: "When the button of a machine, bear or planter does not show up, or it does not land in the field, Mirror resets and goes again. It changes between walking and the cannon where both are possible. After this many retries the job is skipped for 10 minutes." }), toggle("capture.frame_check", "Notice a frozen game", { redraw: true }), C.frame_check && [number("capture.freeze_seconds", "Frozen after", "sec", { step: 5 }), toggle("capture.black_check", "Notice a black screen")], toggle("capture.activate_window", "Bring Roblox to the front"))];
}
// SHARED PIECES -----------------------------------------------------------------
/** Small tabs inside a page. list: [[id, label, body]]. Only the open one is built. */
function mini(key, list, cls = "") {
  const cur = list.find(t => t[0] === S.extra[key]) || list[0];
  return [h("div.mini", { class: cls, role: "tablist" }, list.map(t => h("button", { role: "tab", "aria-selected": String(t === cur), "data-key": "mini" + key + t[0], onclick: () => { S.extra[key] = t[0]; draw(); } }, t[1]))), cur[2]()];
}
/** A drop-down with its name above it. */
const drop = (label, box) => h("label.drop", {}, h("span", {}, label), box);
const dropPick = (path, label, items, redraw, opt) => drop(label, pickBox(path, label, items, redraw, opt));
/** One thing to switch on: drawing (if any), name, switch. Its name opens the few details it has. */
function thing(key, pic, name, path, body) {
  const open = S.open[key];
  return h("div.thing", { class: open ? "wide" : "" }, h("div.top", {}, h("button.name", { "aria-expanded": String(!!open), "data-key": "thing" + key, title: "Details", onclick: () => { S.open[key] = !open; draw(); } }, pic && art(pic), h("b", {}, name)), sw(path, name, true)), open && h("div.inner", {}, body()));
}

/** A small window with its own contents. body(redraw) gives what is in it. */
function sheet(title, body, done = "Done") {
  const inside = h("div.inside"), d = h("dialog.sheet", { onclose: () => { d.remove(); draw(); } }, h("div.top", {}, h("h2", {}, title), icoBtn("x", "Close", () => d.close())), inside, done && h("div.acts", {}, btn(done, () => d.close(), "main")));
  const redraw = () => { const y = inside.scrollTop, k = document.activeElement?.dataset?.key; inside.replaceChildren(...[body(redraw, d)].flat(9).filter(Boolean)); inside.scrollTop = y; if (k) inside.querySelector(`[data-key="${CSS.escape(k)}"]`)?.focus({ preventScroll: true }); };
  d.addEventListener("pointerdown", e => { if (e.target === d) d.close(); });
  redraw(); document.body.append(d); d.showModal();
  return d;
}
/** Pictures to switch on and off. */
const grid = (names, on, flip, { pic = art, name = n => n, note } = {}) => h("div.grid", {}, names.map(n => h("button", { "aria-pressed": String(on(n)), "data-key": "grid" + n, onclick: () => flip(n) }, pic(n), h("span", {}, name(n)), note?.(n) && h("small", {}, note(n)))));
/** A drop-down where several can be on. Closed, it shows only those. */
function multi(key, label, names, on, set, { pic, none = "None yet, click to choose", disabled } = {}) {
  const open = S.open[key] && !disabled, mine = names.filter(on);
  const box = h("div.multi", { class: `${open ? "shown" : ""} ${disabled ? "dark" : ""}` }, h("button.face", { "aria-expanded": String(!!open), "aria-label": label, "data-key": "multi" + key, disabled, onclick: () => { S.open[key] = !open; draw(); } },
    h("span", {}, open ? `${mine.length} chosen` : mine.length ? mine.map(n => h("i.pill", {}, pic?.(n), n)) : h("span.place", {}, none)), chevDown()),
    open && h("div.list", { role: "group", "aria-label": label }, names.map(n => h("button.opt", { "aria-pressed": String(on(n)), "data-key": key + n, onclick: () => set(n, !on(n)) }, h("i.tickbox", {}, on(n) && icon("check")), pic?.(n), h("span", {}, n)))));
  if (open) setTimeout(() => addEventListener("pointerdown", function away(e) { if (!box.isConnected) return removeEventListener("pointerdown", away, true); if (!box.contains(e.target)) { removeEventListener("pointerdown", away, true); S.open[key] = false; setTimeout(draw, 160); } }, true));
  return box;
}

// FIRST RUN ---------------------------------------------------------------------
const setup = () => h("div.setup", {}, h("h1", {}, "Quick setup"),
  card(row("Your movement speed", "Bee Swarm menu, Settings. No haste active.", numInput("general.move_speed", "movement speed")), number("general.hive_bees", "Bees in my hive"), toggle("general.glider", "I have a glider"), toggle("general.red_cannon", "I can use the red cannon")),
  h("p.note", {}, "Your hive is found, or claimed, by itself when you press Start."), h("button.big", { onclick: () => save("general.setup_done", true, true) }, "Done"));

// GATHER ------------------------------------------------------------------------
const PAD = [["Upper Left", "↖"], ["Upper", "↑"], ["Upper Right", "↗"], ["Left", "←"], ["Center", ""], ["Right", "→"], ["Lower Left", "↙"], ["Lower", "↓"], ["Lower Right", "↘"]];
/** Where to stand: a circle in the middle and arrows to each side and corner. */
const pad = p => h("div.pad", { role: "group", "aria-label": "Where to stand" }, PAD.map(([n, a]) => h("button", { "aria-pressed": String(at(`${p}.location`) === n), title: n === "Center" ? "Middle" : n, "aria-label": n, "data-key": p + n,
  onclick: async () => { await save(`${p}.location`, n); if (n !== "Center" && at(`${p}.distance`) < 5) await save(`${p}.distance`, 7); draw(); } }, a || h("i.ring"))));
const FACES = ["Ahead", "Half right", "Right", "Back right", "Behind", "Back left", "Left", "Half left"];
const TILTS = { "-2": "Low", "-1": "A bit low", 0: "Normal", 1: "A bit high", 2: "High", 3: "From above" };
const lens = () => h("g.lens", {}, h("circle.grab", { r: 17 }), h("rect", { x: -9, y: -7, width: 14, height: 14, rx: 3.5 }), h("path", { d: "M6 -3.500L12 -7V7L6 3.500z" }));
/** The camera as you would hold it: drag it round the player to choose where it looks, and along the arc for how far down. */
function cameraDial(p) {
  const s = at(p), v = { yaw: s.camera_dir === "none" ? 0 : ((s.camera_dir === "left" ? -s.camera_turns : s.camera_turns) % 8 + 8) % 8, tilt: Math.max(-2, Math.min(3, s.camera_pitch)) };
  const keep = () => save(p, { ...at(p), camera_dir: v.yaw ? "right" : "none", camera_turns: v.yaw || 1, camera_pitch: v.tilt });
  /** key: which value it turns. aim(x, y): the value for a spot in the drawing. */
  const part = (key, name, box, kids, lo, hi, say, aim, paint) => {
    const text = h("span.said"), svg = h("svg", { viewBox: box, role: "slider", tabindex: 0, "aria-label": name, "aria-valuemin": lo, "aria-valuemax": hi, "data-key": p + key }, kids);
    const show = () => { paint(); text.textContent = say(); svg.setAttribute("aria-valuenow", v[key]); svg.setAttribute("aria-valuetext", say()); };
    const move = e => { const r = svg.getBoundingClientRect(), [x0, y0, w, hh] = box.split(" ").map(Number), n = aim(x0 + (e.clientX - r.left) / r.width * w, y0 + (e.clientY - r.top) / r.height * hh); if (n !== v[key]) { v[key] = n; show(); } };
    svg.addEventListener("pointerdown", e => { if (e.button) return; e.preventDefault(); svg.focus({ preventScroll: true }); svg.setPointerCapture(e.pointerId); svg.classList.add("held"); const was = v[key]; move(e);
      const up = () => { svg.removeEventListener("pointermove", move); svg.classList.remove("held"); if (v[key] !== was) keep(); };
      svg.addEventListener("pointermove", move); svg.addEventListener("lostpointercapture", up, { once: true }); });
    svg.addEventListener("keydown", e => { const d = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[e.key]; if (!d) return; e.preventDefault(); v[key] = key === "yaw" ? (v.yaw + d + 8) % 8 : Math.max(lo, Math.min(hi, v[key] + d)); show(); keep(); });
    show();
    return h("div.dial", {}, svg, h("div", {}, h("b", {}, name), text));
  };
  const cam = lens(), beam = h("path.beam", { d: "M0 0L-26 -92A96 96 0 0 1 26 -92Z" }), ticks = Array.from({ length: 24 }, (_, i) => h("path.tick", { d: i % 3 ? "M0 -51V-54" : "M0 -49V-55", transform: `rotate(${i * 15})` }));
  const round = part("yaw", "Looks", "-64 -64 128 128", [h("circle.disc", { r: 58 }), h("g", { "clip-path": "circle(58px)" }, beam), ticks, h("circle.track", { r: 40 }), h("g.me", {}, h("ellipse", { rx: 11, ry: 6 }), h("circle", { r: 5.5 })), cam], 0, 7, () => FACES[v.yaw],
    (x, y) => (Math.round((Math.atan2(x, -y) * 180 / Math.PI + 180) / 45) % 8 + 8) % 8,
    () => { const a = v.yaw * 45, q = (a + 180) * Math.PI / 180, x = Math.sin(q) * 40, y = -Math.cos(q) * 40; cam.setAttribute("transform", `translate(${x} ${y}) rotate(${a - 90})`); beam.setAttribute("transform", `translate(${x} ${y}) rotate(${a})`); });
  const eye_ = lens(), look = h("path.aim"), deg = n => 35 + 15 * n;
  const side = part("tilt", "Height", "-20 -104 128 128", [h("path.disc", { d: "M-10 10V-94A104 104 0 0 1 94 10Z" }), h("path.ground", { d: "M-10 10H94" }), h("path.track", { d: "M0 -78A78 78 0 0 1 78 0" }), look, h("g.me", {}, h("circle", { cx: 0, cy: -11, r: 5 }), h("path", { d: "M-5 9V-1a5 5 0 0 1 10 0V9z" })), eye_], -2, 3, () => TILTS[v.tilt],
    (x, y) => Math.max(-2, Math.min(3, Math.round((Math.atan2(-y, Math.max(0.01, x)) * 180 / Math.PI - 35) / 15))),
    () => { const a = deg(v.tilt) * Math.PI / 180, x = Math.cos(a) * 78, y = -Math.sin(a) * 78; eye_.setAttribute("transform", `translate(${x} ${y}) rotate(${180 - deg(v.tilt)}) scale(1 -1)`); look.setAttribute("d", `M${x * .82} ${y * .82}L${x * .16} ${y * .16 - 5}`); });
  return h("div.cam", { role: "group", "aria-label": "Camera" }, h("span.cap", {}, "Camera", help("Drag the camera. Left: from which side it looks at you, seen from above. Ahead is how you arrive in the field. Right: how high it is. The arrow keys work too.")), h("div.dials", {}, round, side));
}

const PATTERNS = () => Object.keys(S.patterns).map(k => ({ v: k, t: k, group: "Patterns" }));
/** The built-in ways to play, those for one field only where they fit. */
const builtIn = field => Object.entries(S.data.presets).filter(([, v]) => !field || !v.field || v.field === field).map(([k, v]) => ({ v: k, t: v.name, note: v.field && !v.name.includes(v.field) ? v.field : v.field ? null : "Any field", group: "Built in" }));
const modeName = s => S.data.presets[s.mode]?.name || (s.mode === "ai" ? "AI Gather" : s.pattern);

/** Every choice for one field. p is where its settings live, so field defaults use it too. */
function editor(p, buttons) {
  const s = at(p), ai = s.mode === "ai", [deep, wide] = S.data.fields[s.field].half.map(v => v * 8), stays = ai && cfg().ai.idle_pattern === "Stationary";
  const slot = p.includes(".slots."), fixed = S.data.presets[s.mode];
  const how = picker("Pattern", [...builtIn(slot ? null : s.field), { v: "ai", t: "AI Gather", note: "Any field", group: "AI" }, ...PATTERNS()], s.mode === "pattern" ? s.pattern : s.mode, async v => {
    const own = S.data.presets[v], to = own?.field && own.field !== s.field ? { ...cfg().gather.field_defaults[own.field], minutes: s.minutes, enabled: s.enabled } : s;
    await save(p, { ...to, ...(v in S.patterns ? { mode: "pattern", pattern: v } : { mode: v }) }, true); return v; }, { key: p + "how" });
  const size = () => {
    if (stays) return h("p.note", {}, "AI Gather goes back to the sprinkler when nothing is in sight, so there is no path to size.");
    const turned = s.camera_dir !== "none" && s.camera_turns % 4 === 2, [L, W] = turned ? [wide, deep] : [deep, wide], warn = h("p.note"), fit = () => { const over = at(`${p}.length`) > L || at(`${p}.width`) > W; warn.className = over ? "note warn" : "note"; warn.textContent = over ? `Bigger than ${s.field}, which is ${Math.round(L)} studs long and ${Math.round(W)} wide from here.` : `${s.field} is ${Math.round(L)} studs long and ${Math.round(W)} wide from here.`; };
    fit();
    return h("div", {}, slider(`${p}.length`, "Length", { ...studs, onlive: fit, help: "How far the path goes forwards and back. One flower is 4 studs." }), slider(`${p}.width`, "Width", { ...studs, onlive: fit, help: "How far the path goes from side to side. One flower is 4 studs." }), number(`${p}.reps`, "Amount", "", { help: "How many times the pattern is packed into that size. More means tighter lines." }), warn);
  };
  const stay = h("div.drops", {}, drop("Pattern", how), drop("Minutes", numInput(`${p}.minutes`, "Minutes")), dropPick(`${p}.return_method`, "Go home by", s.field === "Pine Tree" ? RETURNS.slice(1) : RETURNS), drop("Leave when bag is", h("div.ctl", {}, range(`${p}.backpack`, "Bag full at", pct))));
  if (fixed) return [h("div.cols.main", {}, stay, h("div.fixed", {}, h("b", {}, icon("lock"), fixed.name), h("p", {}, fixed.about), h("small", {}, "Place, camera and tokens are set for you."))), h("div.acts.foot", {}, buttons)];
  return [h("div.cols.main", {}, stay, h("div.where", {}, h("div", {}, h("span.cap", {}, "Stand"), pad(p)), cameraDial(p))),
    mini("fieldtab", [["size", "Size", size], ["align", "Align", () => h("div", {}, toggle(`${p}.drift`, "Stay lined up", { help: "You slowly slide off the spot while gathering. This walks you back to where you started every few loops.", redraw: true }), s.drift && [choose(`${p}.drift_method`, "Using", [["sprinkler", "Supreme Saturator"], ["corner", "Field corner"]], { help: "Supreme Saturator looks for your sprinkler and walks to it. Field corner walks into the corner of the field, then back out." }), number(`${p}.drift_every`, "Every", "loops")])],
      ["misc", "Misc", () => h("div", {}, slider(`${p}.zoom`, "Camera zoom"), !ai && toggle(`${p}.shift_lock`, "Shift lock", { help: "Your character faces the way the camera does, so tools that hit in front of you keep pointing the same way." }))]]),
    h("div.acts.foot", {}, buttons)];
}
function fields() {
  const slots = cfg().gather.slots, put_ = l => save("gather.slots", l, true), open = S.extra.slot ?? -1;
  const one = (s, i) => {
    const p = `gather.slots.${i}`, on = i === open;
    const pick = fieldPick("Field", s.field, v => save(p, { ...cfg().gather.field_defaults[v], mode: S.data.presets[s.mode]?.field ? "ai" : s.mode, minutes: s.minutes }, true).then(() => v), { key: p + "field" });
    return h("section.card.fieldcard", { class: s.enabled ? "" : "off" }, h("div.slot", {}, on ? [pick, h("span", { style: "flex:1" })] : h("div.open", {}, tile(s.field), h("span", {}, h("b", {}, s.field), h("small", {}, `${modeName(s)}, ${s.minutes} min`))),
      btn(on ? "Done" : "Edit", () => { S.extra.slot = on ? -1 : i; draw(); }, on ? "main" : "", { "data-key": "slot" + i, "aria-label": on ? `Close ${s.field}` : `Edit ${s.field}` }), sw(`${p}.enabled`, `Gather in ${s.field}`, true)),
      on && editor(p, [btn("Try it", () => test("field", s.field), "main", { title: "Walks there and stops" }), btn("Reset", () => act(async () => { put("gather.slots", await api("slot_reset", i)); draw(); }, "Back to defaults")), btn("Save as default", () => act(async () => put("gather.field_defaults", await api("slot_save_default", i)), `${s.field} always starts like this now`), "bare"),
        slots.length > 1 && btn("Remove", () => { S.extra.slot = -1; put_(slots.filter((_, n) => n !== i)); }, "bare danger")]));
  };
  return [!cfg().gather.enabled && h("p.note.warn", {}, "Gathering is off. Turn it on in the Settings tab."), slots.length > 1 && h("p.note", {}, "Gathers from top to bottom. Drag a field by its dots to change the order."),
    sortable(slots, one, (l, a, b) => { if (open >= 0) S.extra.slot = l.indexOf(slots[open]); put_(l); }, "cards"),
    slots.length < 10 && fieldPick("Add a field", null, async f => { const v = await act(() => api("slot_add", f)); if (v) { put("gather.slots", v); S.extra.slot = v.length - 1; } draw(); }, { place: "+ Add a field", cls: "add" })];
}
function boosts() {
  const n = S.extra.hot ??= 0, B = cfg().boost.slots, b = B[n], p = `boost.slots.${n}`, spr = b.item === "Sprinkler", longest = Math.max(1, ...cfg().gather.slots.filter(s => s.enabled).map(s => s.minutes));
  const cap = (label, box, unit) => drop(label, h("div.ctl", {}, box, unit && h("span.unit", {}, unit)));
  return [h("div.hotbar", {}, B.map((x, i) => h("button", { "aria-pressed": String(i === n), class: x.enabled ? "" : "off", "data-key": "hot" + i, "aria-label": `Slot ${i + 1}, ${x.enabled ? x.item : "empty"}`, onclick: () => { S.extra.hot = i; draw(); } }, h("small", {}, i + 1), x.enabled ? art(x.item) : h("i.none")))),
    card(row(`Slot ${n + 1}`, b.enabled ? null : "Match this to your hotbar in the game", sw(`${p}.enabled`, `Slot ${n + 1}`, true)), b.enabled && h("div.drops.two", {}, dropPick(`${p}.item`, "What is in it", S.data.hotbar, true, { pic: art }),
      !spr && [dropPick(`${p}.trigger`, "Use it", TRIGGERS, true), b.trigger === "gather_minute" && cap(`Minute (up to ${longest})`, range2(`${p}.minute`, longest)), b.trigger === "backpack" && cap("Bag above", range(`${p}.backpack`, "Bag above", pct)),
        !["gather_start", "gather_minute"].includes(b.trigger) && cap("Wait between uses", numInput(`${p}.every`, "Wait between uses", { step: 5 }), "sec"), dropPick(`${p}.field`, "Only in", [["Any", "Any field"], ...fieldList()])]), b.enabled && spr && h("p.note", {}, "Placed in every field you gather in."))];
}
/** A slider whose end is not a fixed limit. */
function range2(path, hi) {
  const out = h("span.val", {}, at(path)), paint = el => el.style.setProperty("--p", `${el.value / hi * 100}%`), el = h("input", { type: "range", min: 0, max: hi, "aria-label": "Minute", oninput: e => { paint(e.target); out.textContent = e.target.value; }, onchange: e => save(path, +e.target.value) });
  el.value = Math.min(at(path), hi); paint(el);
  return [el, out];
}
function gatherSettings() {
  const g = cfg().gather, slot = cfg().boost.slots.findIndex(b => b.enabled && b.item === "Sprinkler"), F = S.extra.deffield ||= "Sunflower";
  return mini("gset", [
    ["main", "Gathering", () => card(toggle("gather.enabled", "Gathering", { redraw: true }), toggle("gather.use_dipper", "Use dipper", { help: "Keeps clicking to use your tool. Leave it on unless your tool works by itself." }), choose("gather.sprinkler", "Sprinkler", S.data.sprinklers.map(k => ({ v: k, t: k, pic: k === "None" ? null : () => art(k) })), { redraw: true, hint: slot < 0 ? "Set a slot to Sprinkler in Boosts first" : null }),
      ["Silver Soakers", "Golden Gushers", "Diamond Drenchers"].includes(g.sprinkler) && number("gather.sprinkler_spacing", "Sprinkler spacing", "tiles", { step: .5, help: "How far apart your sprinklers are placed. One tile is one flower." }), number("gather.full_bag_timeout", "Stay after bag is full", "sec", { help: "Keeps gathering this long after your bag fills up, so your bees can finish." }), number("gather.inactive_honey_timeout", "Leave if no pollen for", "sec", { help: "If your bag stops filling, something is wrong. It resets and tries again." }))],
    ["convert", "Converting", () => card(toggle("gather.balloon", "Convert balloon", { redraw: true }), g.balloon && [choose("gather.balloon_mode", "When", [["smart", "Smart"], ["after_gather", "After each field"], ["always", "Every time"]], { redraw: true, help: "Smart looks at how long it has been and how full your bag is, and converts the balloon when it costs the least time." }), number("gather.balloon_min_minutes", "At least every", "min"), number("gather.balloon_max_minutes", "At most every", "min"), number("gather.balloon_wait", "Wait after the balloon is gone", "sec", { help: "Your bees are not done the moment the balloon disappears. It waits this long, and longer while honey still comes in." }),
      g.balloon_mode === "smart" && [slider("gather.balloon_min_backpack", "Bag above", pct), slider("gather.balloon_max_backpack", "Bag below", pct)]])],
    ["defaults", "Field defaults", () => h("section.card.fieldcard", {}, h("div.slot", {}, fieldPick("Field", F, v => { S.extra.deffield = v; draw(); return v; }), h("span.note", {}, "Used when you add this field")),
      editor(`gather.field_defaults.${F}`, [btn("Back to original", () => act(async () => { const v = await api("field_default_reset", F); put("gather.field_defaults", v); draw(); }, "Reset"))]))]]);
}
/** What loot mode goes for, best first. */
function lootTokens() {
  const p = "ai.loot", T = S.data.tokens, on = [...at(p)], pic = k => art("tok" + k), set = async (l, redo) => { await save(p, l, true); on.splice(0, 99, ...l); redo(); };
  return sheet("Loot mode tokens", redo => [h("p.note", {}, "Click what you want. Boosts and other abilities are left alone. Token Link collects everything in the field."),
    grid(S.data.loot_tokens, k => on.includes(k), k => set(on.includes(k) ? on.filter(x => x !== k) : [...on, k], redo), { pic, name: k => T[k].name }),
    h("p.note", {}, "The top one goes first, unless a lower one is much closer. Drag to sort."),
    on.length ? sortable(on, k => h("div.job", {}, h("span.num", {}, on.indexOf(k) + 1), pic(k), h("b", {}, T[k].name)), l => set(l, redo), "lines") : h("p.note", {}, "None picked: it stays at the sprinkler.")]);
}
function aiPage() {
  const a = cfg().ai, slots = cfg().gather.slots, honey = a.mode === "honey";
  return [h("section.card.tight.hero", {}, eye(), h("div.txt", {}, h("b", {}, "AI Gather"), h("span", {}, "Sees tokens and walks to them")), h("input.sw", { type: "checkbox", role: "switch", "aria-label": "AI Gather in every field", checked: slots.length > 0 && slots.every(s => s.mode !== "pattern"), onchange: e => save("gather.slots", slots.map(s => ({ ...s, mode: !e.target.checked ? "pattern" : s.mode === "pattern" ? "ai" : s.mode })), true) })),
    h("section.card.hivecard", {}, h("div.row", {}, h("div.txt", {}, h("b", {}, "My hive is"), h("span", {}, "Only decides which tokens go first")), hiveSeg()), h("button.row.toeditor", { onclick: () => openEditor() }, h("div.txt", {}, h("b", {}, "Open AI Editor"), h("span", {}, "Tokens, tuning and a simulator")), chev())),
    card(segment("ai.mode", "Go for", [["honey", "Honey"], ["loot", "Loot"]], { redraw: true, hint: honey ? "Ability tokens, duped tokens and blooms" : "Only the tokens you pick, no boosts" }),
      !honey && row("Tokens to go for", a.loot.length ? a.loot.slice(0, 3).map(k => S.data.tokens[k].name).join(", ") + (a.loot.length > 3 ? ` and ${a.loot.length - 3} more` : "") : "None", btn("Choose", lootTokens, "", { "data-key": "loottok" })),
      toggle("ai.dupes", "Duped tokens", { redraw: true, help: "Tokens copied by a Digital Bee. They have a ring around them that fills up, and only count if you stand under them until it closes." }), toggle("ai.scan", "Camera sweep", { redraw: true, hint: "One quick look all the way round" }),
      choose("ai.idle_pattern", "With nothing in sight", [["Stationary", "Go back to the sprinkler"], ...Object.keys(S.patterns).filter(k => k !== "Stationary").map(k => [k, `Walk ${k}`])], { help: "Whatever you pick, it never leaves the field." }), toggle("ai.overlay", "Show what it sees", { redraw: true, hint: "Boxes drawn over the game" })),
    card(slider("capture.fps", "Checks a second", { hint: "How often it looks at the screen", help: "More reacts faster and uses more of your processor. If the computer cannot keep up, it checks as often as it can." }))];
}

// COLLECT -----------------------------------------------------------------------
const PIC = { wealth_clock: "ticket" };
const aThing = k => { const v = S.data.collect[k]; return thing("item" + k, v.group === "beesmas" ? null : PIC[k] || k, v.name, `collect.items.${k}.enabled`, () => [row(v.gives, `Every ${every(v.cooldown)}. Needs ${v.need}`, cooldown(k, v.cooldown)), v.tokens && toggle(`collect.items.${k}.gather_tokens`, k === "honeystorm" ? "Gather honey tokens" : "Gather the tokens"),
  h("div.acts", {}, btn("Try it", () => test("collect", k)), btn("I just used it", () => setJob(k, false), "bare"))]); };
const thingsOf = keys => h("div.things", {}, keys.map(k => aThing(k)));
const inGroup = group => Object.keys(S.data.collect).filter(k => S.data.collect[k].group === group);
const FRUITS = ["blueberry", "strawberry", "coconut"], PASSES = ["ant_pass", "robo_pass", "glue", "wealth_clock"];
const dispensers = () => mini("disp", [["fruits", "Fruits", () => thingsOf(FRUITS)], ["passes", "Passes", () => thingsOf(PASSES)]]);
const collectMisc = () => thingsOf(["honeystorm"]);
/** Sticker Printer, Sticker Stack and Nectar Condenser. */
function machinesPage() {
  const M = cfg().machines, one = (k, name, about, rows) => card(row(name, about, sw(`machines.${k}.enabled`, name, true)), M[k].enabled && [rows(), h("div.acts.foot", {}, btn("Try it", () => test("machine", k)))]);
  return [S.ocr && h("p.note.warn", {}, S.ocr),
    one("printer", "Sticker Printer", "One sticker for an egg, every hour. Needs 25 bees", () => [
      choose("machines.printer.egg", "Egg to spend", S.data.eggs, { redraw: true, help: "It only ever uses this kind. When you run out it tries again later." }),
      number("machines.printer.left", "Eggs it may spend", "", { hint: "Counts down with every sticker, and stops at 0" })]),
    one("stack", "Sticker Stack", "Boosts your stack with 25 tickets", () => [
      number("machines.stack.tickets", "Tickets it may spend", "", { step: 25, hint: "Counts down by 25, and stops at 0. Your stickers are never given away" }),
      number("machines.stack.every", "Time between boosts", "min", { step: 5, hint: "At least until the last one has run out" })]),
    one("condenser", "Nectar Condenser", "Turns 12 hours of a nectar into a vial of 4 hours. Needs 35 bees", () => [
      row("Nectars", null, h("div.chips", {}, Object.keys(S.data.nectars).map(n => h("button.chip", { "aria-pressed": String(M.condenser.nectars[n]), "data-key": "cond" + n, onclick: () => save(`machines.condenser.nectars.${n}`, !M.condenser.nectars[n], true) }, nectarIcon(n), n)))),
      number("machines.condenser.keep", "Always keep", "hours", { hint: "Of each nectar, after making the vial" })])];
}
/** Two computers side by side. */
function tadPage() {
  const T = cfg().tad, alt = T.role === "alt", ok = /^[A-Z0-9]{4}(-[A-Z0-9]{4}){2}$/.test(T.code);
  const state = live(h("p.note"), (s, el) => { const t = s.tad, o = t.other;
    el.className = t.error || t.clash ? "note warn" : "note";
    el.textContent = !t.on ? "Not connected: this computer has no code yet." : t.error ? t.error : t.clash ? `Both computers are set to ${alt ? "Tad alt" : "main"}. Change one of them.`
      : o ? `Connected. The ${o.role === "main" ? "main" : "alt"} ${o.state === "off" ? "is not macroing" : o.role === "main" && o.field ? `is in ${o.field}` : "is macroing"}.` : t.linked ? "Connected. Waiting for the other computer." : "Connecting…"; });
  return [h("section.card.tight.hero", {}, h("div.txt", {}, h("b", {}, "Tad sync"), h("span", {}, "Your alt gathers in the same field as your main, on another computer.")), sw("tad.enabled", "Tad sync", true)),
    T.enabled && [state,
      card(segment("tad.role", "This computer is", [["main", "The main"], ["alt", "The Tad alt"]], { redraw: true }),
        row(named("Code", { help: "Both computers need the same one. Keep it to yourself: whoever has it can see which field you are in." }), alt ? "Type in the code of the main" : "Type it in on the alt", textBox("tad.code", "Code", { place: "ABCD-2345-WXYZ", redraw: true }), !alt && btn(ok ? "New code" : "Make a code", () => act(async () => { put("tad.code", await api("tad_code")); draw(); }, "Type this code in on the other computer"), ok ? "bare" : "main"), ok && btn("Copy", () => navigator.clipboard.writeText(T.code).then(() => toast("Copied")), "bare"))),
      alt && card(choose("tad.alone", "While the main is away", [["own", "Gather in my own fields"], ["wait", "Wait at the hive"]]), toggle("tad.follow_start", "Start and stop with the main", { help: "When the main starts or stops macroing, this computer does too. Mirror has to be open here." })),
      h("p.note", {}, alt ? "It uses its own settings for each field, so its sprinkler and pattern can differ from the main." : "Everything else stays the same here. The alt follows by itself."),
      h("p.note", {}, "Join the same server on both: paste the same private server link under Settings, Reconnect. Messages go through ntfy.sh, encrypted with your code.")]];
}
function collectBoosts() {
  const c = cfg().collect, on = c.gather_boosted, all = fieldNames().filter(f => S.data.fields[f].booster);
  const one = k => { const v = S.data.collect[k], p = `collect.items.${k}`; return thing("item" + k, null, v.name, `${p}.enabled`, () => [row(v.gives, `Every ${every(v.cooldown)}. Needs ${v.need}`, cooldown(k, v.cooldown)), h("div.acts", {}, btn("Try it", () => test("collect", k)), btn("I just used it", () => setJob(k, false), "bare"))]); };
  return [h("section.card.tight", {}, h("div.stack", {}, inGroup("booster").map(one))), card(toggle("collect.gather_boosted", "Gather in the boosted field", { redraw: true, hint: "Goes to the field a booster picked" }),
    multi("boosted", "Fields to gather in when boosted", all, f => c.boosted_fields[f], (f, v) => save(`collect.boosted_fields.${f}`, v, true), { pic: dot, disabled: !on, none: on ? "No fields yet, click to choose" : "No fields" })),
    card(number("collect.booster_gap", "Wait between boosters", "min", { help: "A field boost lasts 15 minutes. Waiting 15 between boosters stops them from overlapping." }))];
}
const MATCH = { mm_basic: "Basic", mm_mega: "Mega", mm_extreme: "Extreme", mm_winter: "Winter" };
function memory() {
  const L = cfg().collect.memory.loot, items = S.data.memory_items, set = to => (i, v) => save(`collect.memory.loot.${i}`, v ? to : "normal", true);
  const game = k => {
    const v = S.data.collect[k], pool = S.data.memory[k], p = `collect.memory.games.${k}`, on = i => at(p)[i] && L[i] !== "off", n = pool.filter(on).length;
    const settings = () => sheet(`${v.name} loot`, redo => [h("p.note", {}, "Click what you want. The rest is only matched when nothing else is left."), grid(pool, on, async i => { if (L[i] === "off") return toast(`${i} is off for every game, in Settings.`, true); await save(`${p}.${i}`, !at(p)[i]); redo(); }, { note: i => L[i] === "off" ? "Off everywhere" : L[i] === "first" ? "First" : null }),
      h("div.acts", {}, btn("All", async () => { await save(p, Object.fromEntries(pool.map(i => [i, true]))); redo(); }, "bare"), btn("None", async () => { await save(p, Object.fromEntries(pool.map(i => [i, false]))); redo(); }, "bare"))]);
    return card(row(v.name, `${v.gives}. Every ${every(v.cooldown)}. Needs ${v.need}`, cooldown(k, v.cooldown), sw(`collect.items.${k}.enabled`, v.name)), row("Loot", `${n} of ${pool.length} on`, btn("Settings", settings, "", { "data-key": "loot" + k })),
      row("Test", "Goes there and plays it", btn("Try it", () => test("collect", k)), btn("I just played it", () => setJob(k, false), "bare")));
  };
  return mini("mm", [["settings", "Settings", () => [h("p.note", {}, "For every Memory Match."), card(h("div.pickrow", {}, h("b", {}, "Priority loot"), h("span.note", {}, "Matched first"), multi("mmfirst", "Priority loot", items, i => L[i] === "first", set("first"), { pic: i => art(i) })), h("div.pickrow", {}, h("b", {}, "Disabled loot"), h("span.note", {}, "Left alone, unless nothing else is left"), multi("mmoff", "Disabled loot", items, i => L[i] === "off", set("off"), { pic: i => art(i) })))]],
    ...inGroup("memory").map(k => [k, MATCH[k], () => game(k)])]);
}
/** Machines that only cannon and glider reach. */
const grounded = () => { const g = cfg().general; return g.glider && g.red_cannon ? [] : Object.keys(S.data.collect).filter(k => S.data.collect[k].cannon_only && at(`collect.items.${k}`).enabled); };
const beesmas = () => { const no = grounded(), g = cfg().general; return [h("p.note", {}, "These machines are only in the game during Beesmas."),
  no.length > 0 && h("p.note.warn", {}, `${no.map(k => S.data.collect[k].name).join(" and ")} can only be reached by gliding. You do not have ${g.glider ? "the red cannon" : "a glider"}, so ${no.length > 1 ? "they are" : "it is"} skipped.`), thingsOf(inGroup("beesmas"))]; };
/** Time left, and nothing at all once it is over. */
const wait = (key, seconds) => live(h("span.unit"), (s, el) => { const left = (s.timers[key] || 0) + seconds - s.now; el.textContent = left > 0 ? dur(left) : ""; el.title = "Until it can be back"; });
function bugRuns() {
  const B = cfg().bugs, loot = Object.keys(B.loot);
  const one = (n, m) => {
    const p = `bugs.mobs.${n}`, F = Object.keys(m.fields), real = m.respawn * (1 - cfg().general.monster_respawn / 100), on = at(p).fields, all = F.every(f => on[f]);
    return [h("section.card.bugs", {}, F.map(f => row(h("span.nect", {}, art("field" + f), h("span", {}, f, m.fields[f] > 1 && h("small", {}, `${m.fields[f]} of them`))), null, wait(`mob:${n}:${f}`, Math.max(at(p).minutes * 60, real)), sw(`${p}.fields.${f}`, `${n} in ${f}`, true))),
      F.length > 1 && h("button.row.all", { "aria-pressed": String(all), "data-key": "killall", onclick: () => save(`${p}.fields`, Object.fromEntries(F.map(f => [f, !all])), true) }, all ? "Turn all off" : "Kill all")),
    card(toggle(`${p}.loot`, "Pick up loot"), number(`${p}.minutes`, "Time between kills", "min", { hint: `Level ${m.level}, back after ${dur(real)}` }))];
  };
  const choose_ = () => sheet("Loot to look for", redo => [grid(loot, k => B.loot[k] && at("bugs.loot")[k], async k => { await save(`bugs.loot.${k}`, !at("bugs.loot")[k]); redo(); }, { pic: k => art("tok" + k), name: k => S.data.tokens[k].name })]);
  return mini("mob", [["settings", "Settings", () => [card(toggle("bugs.gather_interrupt", "Gather interrupt", { help: "Leaves the field you are gathering in as soon as a bug is back. Off waits until that field is done." }), number("general.monster_respawn", "Monster respawn", "%", { help: "How much faster monsters come back for you. Add up the bonus from your gear, bees and badges." }), number("general.bee_wait", "Wait for bees after a reset", "sec", { help: "Your bees leave the hive one by one after a reset, and all of them are out after about 15 seconds. Time spent making honey counts." })),
    card(toggle("bugs.ai_loot", "AI loot collection", { redraw: true, help: "The AI looks for what the bug dropped and walks to it. Off sweeps the whole field instead." }), B.ai_loot && row("Loot to look for", `${loot.filter(k => B.loot[k]).length} of ${loot.length} on`, btn("Settings", choose_, "", { "data-key": "bugloot" })))]], ...Object.entries(S.data.mobs).map(([n, m]) => [n, n, () => one(n, m)])]);
}
/** The tokens that are worth walking to during a boss fight, best first. */
function bossTokens(name) {
  const p = `bosses.${name}.tokens`, R = S.data.ranks, D = S.data, on = at(p), pic = k => art("tok" + R[k].tokens[0]);
  return sheet(`${name}: tokens`, redo => [h("p.note", {}, "The top one goes first. Everything else on the ground is ignored until the boss is down."),
    on.length ? sortable(on, k => h("div.job", {}, h("span.num", {}, on.indexOf(k) + 1), pic(k), h("b", {}, R[k].name)), async l => { await save(p, l); on.splice(0, 99, ...l); redo(); }, "lines") : h("p.note", {}, "None picked: it only keeps its distance."),
    grid(D.boss_tokens, k => on.includes(k), async k => { const l = on.includes(k) ? on.filter(x => x !== k) : [...on, k]; await save(p, l); on.splice(0, 99, ...l); redo(); }, { pic, name: k => R[k].name })]);
}
const killNow = n => act(() => api("test", "boss", n), `Going for ${n}. Watch Roblox.`);
function bosses() {
  const one = (n, b) => {
    const p = `bosses.${n}`, real = b.hourly ? 3600 : b.respawn * (1 - cfg().general.monster_respawn / 100), a = at(p);
    return card(row(n, `${b.place}, level ${b.level}. ${b.hourly ? "Comes at every full hour" : `Back after ${dur(real)}`}`, wait(`boss:${n}`, b.hourly ? 0 : real), btn("Kill now", () => killNow(n), "", { "data-key": "kill" + n, title: `Goes to ${n} at once and stops when it is down` }), sw(`${p}.enabled`, n, true)), a.enabled && [
      b.fight === "line" && row(named("Tokens during the fight", { help: "Mirror keeps the boss at a safe distance, walks to these tokens, and otherwise steps closer and away in a straight line." }), a.tokens.length ? a.tokens.slice(0, 3).map(k => S.data.ranks[k].name).join(", ") + (a.tokens.length > 3 ? ` and ${a.tokens.length - 3} more` : "") : "None", btn("Choose", () => bossTokens(n), "", { "data-key": "bosstok" + n })),
      b.drops !== false && [toggle(`${p}.loot`, "Pick up loot", { redraw: true }), a.loot && number(`${p}.loot_seconds`, "Collect loot for", "sec", { step: 5 })],
      S.data.amulets.includes(n) && [choose(`${p}.amulet`, "If it leaves an amulet", [["keep", "Keep mine"], ["take", "Take the new one"], ["wait", "Wait for me"]], { redraw: true, help: "Wait for me leaves the question open so that you can compare them. The game does not disconnect you meanwhile." }),
        a.amulet === "wait" && number(`${p}.amulet_minutes`, "Wait up to", "min", { hint: "Then it keeps yours" })],
      number(`${p}.minutes`, "Fight for up to", "min")]); };
  return [h("p.note", {}, h("span.beta", {}, "Beta"), " Bosses can kill you. Watch the first fight with each one before you leave it alone."), h("p.note", {}, "Kill now goes to that boss at once, tries up to 5 times and stops when it is down. For Stump Snail it keeps fighting for hours, until the snail is gone. The switch is for doing it by itself whenever the boss is back."), Object.entries(S.data.bosses).map(([n, b]) => one(n, b))];
}

// PLANTERS ----------------------------------------------------------------------
const nectars = () => card(Object.keys(S.data.nectars).map(n => row(h("span.nect", {}, nectarIcon(n), n), null, range(`planters.nectars.${n}.target`, `${n} target`, pct), sw(`planters.nectars.${n}.enabled`, n))));
const pots = () => h("div.pots", {}, Object.keys(S.data.planters).map(k => h("button", { "aria-pressed": String(cfg().planters.owned[k]), "data-key": "pot" + k, onclick: () => save(`planters.owned.${k}`, !cfg().planters.owned[k], true) }, art("pot" + k), pname(k))));
const STOCKS = { Paper: "paper_stock", Ticket: "ticket_stock", Festive: "festive_stock", Sticker: "sticker_stock" };
const stock = () => { const l = Object.keys(STOCKS).filter(k => cfg().planters.owned[k]); return l.length > 0 && card(l.map(k => number(`planters.${STOCKS[k]}`, `${pname(k)} planters left`))); };
const leave = () => nectarFields("planters.protected");
function planterSetup() {
  const P = cfg().planters, own = Object.values(P.owned).some(Boolean), n = S.extra.pstep || 0, step = d => () => { S.extra.pstep = n + d; draw(true); };
  const pages = [() => [h("h2.big2", {}, "Who picks what to plant?"), planterMode()], P.auto && (() => [h("h2.big2", {}, "Which planters do you have?"), pots(), stock()]),
    P.auto && (() => [h("h2.big2", {}, "How much of each nectar do you want?"), nectars()]),
    () => [h("h2.big2", {}, "Is a planter growing that I should leave alone?"), h("p.note", {}, "Pick its field. The macro will never pick up or place a planter there."), card(leave())]].filter(Boolean);
  const finish = async () => { S.extra.pstep = 0; await save("planters.enabled", true); await save("planters.setup_done", true, true); };
  return [h("div.steps", {}, pages.map((_, i) => h("i", { class: i <= n ? "on" : "" }))), pages[n](),
    h("div.acts.foot", {}, n > 0 && btn("Back", step(-1)), h("span", { style: "flex:1" }), n < pages.length - 1 ? btn("Next", step(1), "main", { disabled: P.auto && n === 1 && !own }) : btn("Finish", finish, "main"))];
}
/** Automatic or manual. Both use the same three slots below. */
const planterMode = () => { const P = cfg().planters, one = (v, name, text) => h("button", { "aria-pressed": String(P.auto === v), "data-key": "pmode" + v, onclick: () => { save("planters.auto", v, true); } }, h("b", {}, name), h("span", {}, text));
  return h("div.modes", { role: "group", "aria-label": "Who picks what to plant" }, one(true, "Automatic", "Mirror picks for the nectar and bonus items you want"), one(false, "Manual", "You put the planters on the track yourself")); };

const hm = t => { const m = Math.round(t * 60); return m % 60 ? (m >= 60 ? `${Math.floor(m / 60)}h ` : "") + `${m % 60}m` : `${m / 60}h`; };
/** Follow the pointer from here on: move(event) while it is held, then end(true), or end(false) when that was broken off. */
function follow(move, end) {
  const off = ok => { removeEventListener("pointermove", move); removeEventListener("pointerup", up); removeEventListener("pointercancel", no); end(ok); }, up = () => off(true), no = () => off(false);
  addEventListener("pointermove", move); addEventListener("pointerup", up); addEventListener("pointercancel", no);
}
/** Make something draggable onto the track. drop(slot, id of the planter it lands in front of) and click() when it was not moved. */
function carry(el, { drop, click }) {
  el.addEventListener("pointerdown", e => {
    if (e.button || e.target.closest(".edge")) return; e.preventDefault(); el.focus({ preventScroll: true });
    const fly = h("div.fly", {}, el.querySelector(".art").cloneNode(true), h("b", {}, el.dataset.name)), mark = h("i.mark"); let to = null, off = false;
    follow(ev => { if (!off) { if (Math.hypot(ev.clientX - e.clientX, ev.clientY - e.clientY) < 5) return; off = true; S.extra.pull = true; document.body.append(fly); el.classList.add("away"); }
      fly.style.left = `${ev.clientX - 20}px`; fly.style.top = `${ev.clientY - 20}px`;
      const rails = [...document.querySelectorAll(".rail[data-slot]")], rail = rails.find(x => { const r = x.getBoundingClientRect(); return ev.clientY >= r.top - 4 && ev.clientY <= r.bottom + 4 && ev.clientX >= r.left - 60; });
      rails.forEach(x => x.classList.toggle("over", x === rail)); mark.remove(); to = null;
      if (rail) { const own = [...rail.querySelectorAll(".blk2[data-id]")].filter(x => x !== el), next = own.find(x => { const r = x.getBoundingClientRect(); return ev.clientX < r.left + r.width / 2; }), before = next || [...rail.querySelectorAll(".blk2")].filter(x => x !== el).at(-1);
        to = [+rail.dataset.slot, next?.dataset.id || ""]; mark.style.left = before ? `${next ? next.offsetLeft - 1 : before.offsetLeft + before.offsetWidth - 1}px` : "0"; rail.append(mark); } },
    ok => { fly.remove(); mark.remove(); el.classList.remove("away"); document.querySelectorAll(".rail.over").forEach(x => x.classList.remove("over")); S.extra.pull = false; if (ok && !off) click?.(); else if (ok && to) drop(...to); });
  });
  el.addEventListener("keydown", e => { if ("123".includes(e.key)) { e.preventDefault(); drop(+e.key - 1, ""); } else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); click?.(); } });
  return el;
}
/** The track: a line for each slot, what grows there now and what follows. In Manual every planter on it can be moved, and its right side dragged to set how long it grows. */
function board(d, reload, add) {
  const P = cfg().planters, rows = d.rows.filter(r => !r.kept), from = d.now, ends = P.auto ? 0 : Math.max(0, ...rows.flatMap(r => r.blocks.filter(b => b.id).map(b => (b.end - from) / 3600))), H = Math.max(24, Math.ceil((ends + 2) / 12) * 12), pos = t => (t - from) / 36 / H;
  const clock = t => { const x = new Date(t * 1000); return (t - from > 72000 ? x.toLocaleDateString([], { weekday: "short" }) + " " : "") + x.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); }, change = (...a) => act(async () => { await api("plan", ...a); }).then(reload);
  const first = new Date(from * 1000); first.setMinutes(0, 0, 0); first.setHours(first.getHours() + 1);
  const ticks = []; for (let t = first.getTime() / 1000; t < from + H * 3600; t += 3600) if (new Date(t * 1000).getHours() % 4 === 0) ticks.push(t);
  const about = b => { const d_ = sheet(`${pname(b.planter)} in ${b.field}`, () => [h("p.note", {}, b.kind === "growing" ? (b.held ? "Left for you." : b.end > from ? `Growing since ${clock(b.start)}, done at ${clock(b.end)}.` : "Ready to harvest.") : `From ${clock(b.start)} to ${clock(b.end)}.${b.why && !b.id ? ` ${b.why}.` : ""}`),
    h("div.acts", {}, b.kind === "growing" ? [btn("Harvest now", () => { d_.close(); act(() => api("planter_due", b.index), "Next up").then(reload); }, "main"), btn("Forget this planter", () => { d_.close(); act(() => api("planter_clear", b.index), "Forgotten").then(reload); }, "bare danger", { title: "When you picked it up yourself" })]
      : b.id && [btn("Remove", () => { d_.close(); change("remove", b.id); }, "danger"), b.end < b.full - 1 && btn("Let it grow fully", () => { d_.close(); change("hours", b.id, P.harvest === "full" ? 0 : 48); })])], b.id || b.kind === "growing" ? null : "Done"); };
  const block = (b, i) => {
    const start = Math.max(b.start, from), end = Math.max(start, Math.min(b.end, from + H * 3600)), grown = (from - b.start) / 3600, full = (b.full - b.start) / 3600, own = !P.auto && b.kind === "planned" && !!b.id, mine = own || !P.auto && b.kind === "growing" && !b.held && b.full > from, wide = v => `${Math.max(.6, pos(Math.min(v, from + H * 3600)) - pos(start))}%`;
    const label = h("small", {}, b.kind === "growing" ? (b.held ? "Left for you" : b.end > from ? `${hm((b.end - from) / 3600)} left` : "Ready") : hm((b.end - b.start) / 3600));
    const el = h("div.blk2", { class: b.kind + (own ? " own" : "") + (b.bonus ? " extra" : ""), "data-id": own ? b.id : null, "data-name": pname(b.planter), "data-key": `blk${b.id || b.kind + b.index + "-" + Math.round(b.start / 60)}`, tabindex: 0, role: "button", "aria-label": `${pname(b.planter)} in ${b.field}, ${clock(b.start)} to ${clock(b.end)}`, style: `left:${pos(start)}%;width:${wide(end)};--n:${NECTAR[nectarOf(b.field)]}`, title: `${pname(b.planter)} in ${b.field}${b.bonus ? `, a bonus item` : ""}\n${clock(b.start)} to ${clock(b.end)}${b.why && !b.id ? `\n${b.why}` : ""}` }, art("pot" + b.planter), h("span", {}, h("b", {}, pname(b.planter)), h("em", {}, b.field), label), b.bonus && art(S.data.bonus_items[S.data.bonus_ways[b.bonus].item].name));
    if (own) { carry(el, { drop: (to, before) => change("move", b.id, to, before), click: () => about(b) }); el.addEventListener("keydown", e => { if (e.target === el && e.key === "Delete") change("remove", b.id); }); }
    else { el.onclick = e => { if (!e.target.closest(".edge")) about(b); }; el.onkeydown = e => { if (e.target === el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); about(b); } }; }
    if (!mine) return el;
    const low = b.kind === "growing" ? Math.max(.25, Math.ceil(grown * 4) / 4) : .25, now = (b.end - b.start) / 3600, snap = v => v >= full - .13 ? full : Math.max(Math.min(low, full), Math.round(v * 4) / 4);
    const show = v => { el.style.width = wide(b.start + v * 3600); label.textContent = v >= full ? `${hm(full)}, full` : hm(v); grip.setAttribute("aria-valuenow", v.toFixed(2)); grip.setAttribute("aria-valuetext", hm(v)); };
    const keep = v => b.kind === "growing" ? act(() => api("planter_hours", b.index, v)).then(reload) : change("hours", b.id, v >= full ? (P.harvest === "full" ? 0 : 48) : v);
    const grip = h("button.edge", { role: "slider", "data-key": `edge${b.id || b.index}`, "aria-label": `How long ${pname(b.planter)} grows in ${b.field}`, "aria-valuemin": low, "aria-valuemax": full.toFixed(2), "aria-valuenow": now.toFixed(2), title: "Drag to change how long it grows",
      onkeydown: e => { const s = { ArrowRight: .25, ArrowUp: .25, ArrowLeft: -.25, ArrowDown: -.25 }[e.key]; e.stopPropagation(); if (!s) return; e.preventDefault(); const v = snap((+grip.getAttribute("aria-valuenow")) + s); show(v); clearTimeout(grip.wait); grip.wait = setTimeout(() => keep(v), 500); } });
    grip.addEventListener("pointerdown", e => { if (e.button) return; e.preventDefault(); e.stopPropagation(); const w = el.parentElement.getBoundingClientRect().width / H; let v = now; el.classList.add("pull"); S.extra.pull = true;
      follow(ev => { v = snap(now + (ev.clientX - e.clientX) / w); show(v); }, ok => { el.classList.remove("pull"); S.extra.pull = false; if (ok && Math.abs(v - now) > .01) keep(v); else show(now); }); });
    el.append(grip); return el; };
  const wide = { style: `width:${H / .24}%` }, scroll = h("div.reel", { onscroll: e => { S.extra.reel = e.target.scrollLeft; } }, rows.map((r, i) => h("div.rail", { ...wide, "data-slot": !P.auto && i < 3 ? i : null }, ticks.map(t => h("u", { style: `left:${pos(t)}%` })), r.blocks.map(b => block(b, i)), !r.blocks.length && (P.auto || i > 2 ? h("span.nothing", {}, "Nothing planned") : h("button.nothing", { "data-key": "into" + i, onclick: () => add(i) }, S.extra.adding ? (S.extra.into === i ? "Pick a planter above" : "Drop a planter here") : "Add a planter")))),
    h("div.rail.axis", wide, ticks.map(t => { const x = new Date(t * 1000); return h("i", { style: `left:${pos(t)}%` }, H > 24 && !x.getHours() ? x.toLocaleDateString([], { weekday: "short" }) : x.toLocaleTimeString([], { hour: "numeric" })); })));
  requestAnimationFrame(() => { scroll.scrollLeft = S.extra.reel || 0; });
  const left = rows.flatMap(r => r.left || []);
  return [h("section.card.board", { class: P.auto ? "" : "manual" }, h("div.names", {}, rows.map((_, i) => h("b", {}, `Slot ${i + 1}`))), scroll),
    ends > 0 && h("p.note", {}, "Drag a planter to move it, or its right side to change its time. Click it to remove it."),
    left.map(b => h("div.stuck", {}, art("pot" + b.planter), h("p.note.warn", {}, `${pname(b.planter)} in ${b.field} is skipped. ${b.why}.`), b.missing && btn("Try again", () => change("again", b.id), "bare"), btn("Remove", () => change("remove", b.id), "bare")))];
}
/** Every planter there is, after Add track. Drag one to a slot or click it, then pick its field. Each time adds one. */
function tray(d, reload) {
  const free = () => { const e = [0, 1, 2].map(i => Math.max(0, ...d.rows[i].blocks.map(b => b.end))); return e.indexOf(Math.min(...e)); };
  const place = (k, slot, before) => fieldSheet(k, slot, (f, to) => act(async () => { const l = d.slots[to], i = to === slot ? l.findIndex(b => b.id === before) : -1; await api("plan", "add", to, i < 0 ? l.length : i, [{ planter: k, field: f, hours: 0 }]); }).then(reload));
  return h("section.card.tray", {}, h("span.note", {}, "Drag a planter to a slot, or click it. Each one is planted once."),
    h("div.chips_", {}, Object.keys(S.data.planters).map(k => carry(h("button.chip_", { "data-name": pname(k), "data-key": "chip" + k, title: S.data.planters[k].name }, art("pot" + k), h("span", {}, pname(k))), { drop: (s, before) => place(k, s, before), click: () => place(k, S.extra.into ?? free(), "") }))));
}
/** Pick the field for a planter: a tab for each nectar, with its fields below. All of it fits without scrolling. */
function fieldSheet(k, slot, done) {
  const names = Object.keys(S.data.nectars), P = cfg().planters, hours = f => (S.data.growth[f]?.[k] || [0, 0, S.data.planters[k].hours])[2];
  let to = slot, n = S.extra.nectar || names[0];
  const s = sheet(`${pname(k)}: pick a field`, redo => [
    h("div.ntabs", { role: "tablist", "aria-label": "Nectar" }, names.map(x => h("button", { role: "tab", "aria-selected": String(x === n), "data-key": "ntab" + x, onclick: () => { n = S.extra.nectar = x; redo(); } }, nectarIcon(x), x))),
    h("div.fpick", {}, fieldNames().filter(f => nectarOf(f) === n).map(f => h("button", { "data-key": "fpick" + f, disabled: P.protected[f], title: P.protected[f] ? "Set to be left alone" : f, onclick: () => { s.close(); done(f, to); } }, dot(f), h("span", {}, f), h("small", {}, P.protected[f] ? "Left alone" : dur(hours(f) * 3600))))),
    h("div.fslot", {}, h("span.note", {}, "Goes in"), h("div.seg", { role: "group", "aria-label": "Slot" }, [0, 1, 2].map(i => h("button", { "aria-pressed": String(i === to), "data-key": "fslot" + i, onclick: () => { to = i; redo(); } }, `Slot ${i + 1}`))))], null);
  s.classList.add("fsheet");
}
function planterPage() {
  const P = cfg().planters, plan = h("div.stackup", {});
  const fill = d => { const k = document.activeElement?.dataset?.key; plan.replaceChildren(...[head(), !P.auto && S.extra.adding && tray(d, load), board(d, load, i => { S.extra.adding = true; S.extra.into = i; fill(S.extra.board); plan.querySelector(".chip_")?.focus(); })].flat(3).filter(Boolean)); if (k) plan.querySelector(`[data-key="${CSS.escape(k)}"]`)?.focus({ preventScroll: true }); };
  const load = () => api("timeline").then(d => { S.extra.board = d; put("planters.slots", d.slots); if (!S.extra.pull) fill(d); }).catch(e => plan.replaceChildren(h("p.note.bad", {}, e.message)));
  const kept = Object.keys(P.protected).filter(f => P.protected[f]);
  const clear = async () => { if (await ask("Start over?", "Forgets which planters are growing. Nothing in the game is touched, and your settings stay.", "Start over", { danger: true })) act(async () => { await api("planters_clear"); load(); }, "Done"); };
  const refresh = () => act(load, "Schedule refreshed");
  const empty = P.auto ? clear : async () => { if (await ask("Clear the schedule?", `Takes every planter off the track that is not planted yet. What is growing now stays and is still harvested.`, "Clear", { danger: true })) act(async () => { await save("planters.slots", [[], [], []]); await load(); }, "Schedule cleared"); };
  const adding = open => { S.extra.adding = open; S.extra.into = null; if (S.extra.board) fill(S.extra.board); };
  const head = () => h("div.boardhead", {}, h("h2", {}, "Schedule"), h("span.note", {}), !P.auto && btn(S.extra.adding ? "Done adding" : "Add track", () => adding(!S.extra.adding), S.extra.adding ? "" : "main", { "data-key": "addtrack", "aria-expanded": String(!!S.extra.adding) }), btn("Refresh", refresh, "", { "data-key": "refresh" }), btn("Clear", empty, "bare danger", { "data-key": "clearplan" }));
  if (S.extra.board) fill(S.extra.board); else plan.append(h("p.note", { style: "padding:14px" }, "Working it out…"));
  load();
  return [S.ocr && h("p.note.warn", {}, S.ocr), !P.enabled && h("p.note.warn", {}, "Planters are off. Turn them on with the switch above."), planterMode(), plan,
    live(h("i", { hidden: true }), s => { const now = `${s.planters.map(p => p.field + p.due).join()}`, d = S.extra.board; if (d && !S.extra.pull && (S.extra.grows !== now || s.now - d.now > 60)) { S.extra.grows = now; d.now = s.now; load(); } }),
    kept.length > 0 && h("p.note", {}, `Left alone: ${kept.join(", ")}.`),
    h("h2", {}, "Nectar right now"), h("section.card.levels", {}, live(h("div.lv"), (s, el) => el.replaceChildren(...Object.keys(S.data.nectars).map(n => { const v = Math.round(s.nectar[n]), t = P.nectars[n], goal = P.auto && t.enabled; return h("div", { title: `${n}: ${v}%${goal ? `, you want ${t.target}%` : ""}` }, nectarIcon(n), h("div", {}, h("span", {}, n), h("div.prog", {}, h("i", { style: `width:${v}%;background:${NECTAR[n]}` }), goal && h("u", { style: `left:${t.target}%` }))), h("b", {}, v + "%")); })))),
    !P.auto && h("div.acts", {}, btn("Forget what is growing", clear, "bare danger"))].filter(Boolean);
}
/** Until the first setup is done, every planter tab is the setup. */
const planted = page => () => cfg().planters.setup_done ? page() : planterSetup();
/** Bonus items: pick an item, and the planters that are certain to give it are listed with their fields in order, their cooldown, a tick and settings. */
const GROUP = { any: "Any field", red: "Red fields", blue: "Blue fields", white: "White fields" };
const potArt = k => art("pot" + k);
const waitText = (w, d) => d >= 3000 ? "once" : !d ? "no wait" : (d < 1 ? `${Math.round(d * 24)}h` : `${+d.toFixed(1)}d`) + (w.guess && d === w.days ? "?" : "");
const stepText = (w, i) => w.any[i] ? GROUP[w.any[i]].toLowerCase() : w.steps[i].join(" or ");
const potHours = (w, f) => (S.data.growth[f]?.[w.planter] || [0, 0, S.data.planters[w.planter]?.hours || 0])[2];
/** The fields as pictures: › between the ones that follow each other, / between the ones that will do as well. */
const wayFields = w => h("span.way", { class: w.steps.length > 3 ? "long" : "" }, w.steps.map((s, i) => [i > 0 && h("i.arrow", {}, "›"), w.any[i] ? h("i.anyf", { class: w.any[i] }, GROUP[w.any[i]]) : [s.slice(0, 3).map((f, n) => [n > 0 && h("i.slash", {}, "/"), dot(f)]), s.length > 3 && h("i.slash", {}, `+${s.length - 3}`)]]));
function wayCard(k) {
  const w = S.data.bonus_ways[k], item = S.data.bonus_items[w.item].name, d = cfg().planters.bonus[k].days, st = S.status?.bonus?.[k], left = st ? st.next - S.status.now : 0, hours = w.steps.reduce((t, s) => t + Math.min(...s.map(f => potHours(w, f))), 0);
  return [h("b", {}, S.data.planters[w.planter].name),
    w.steps.length > 1 ? h("ol", {}, w.steps.map((s, i) => h("li", {}, stepText(w, i)))) : h("p", {}, `In ${stepText(w, 0)}`),
    w.steps.length > 1 && h("p", {}, "In this order, fully grown each time."),
    h("p", {}, `Gives ${w.gives}${/^[\d-]+$/.test(w.gives) ? " " + item : ""}`),
    h("p", {}, d >= 3000 ? "Each player gets it once." : d ? `Pays again after ${d < 1 ? `${Math.round(d * 24)} hours` : `${+d.toFixed(1)} day${d === 1 ? "" : "s"}`}.${w.guess && d === w.days ? " Nobody has measured this one, so it is a guess." : ""}` : "No cooldown."),
    hours > 0 && h("p", {}, `Takes about ${dur(hours * 3600)}.`), left > 0 && h("p.soon", {}, `Ready again in ${dur(left)}.`), st?.step > 0 && h("p.soon", {}, `${st.step} of ${w.steps.length} done.`)];
}
function bonusSettings(k) {
  const w = S.data.bonus_ways[k], base = `planters.bonus.${k}`;
  const mark = got => act(async () => { await api("bonus_mark", k, got); }, got ? "The cooldown starts now" : "It can grow again");
  sheet(`${pname(w.planter)} for ${S.data.bonus_items[w.item].name}`, () => [h("div.waybig", {}, potArt(w.planter), wayFields(w)), card(
    w.days < 3000 && number(`${base}.days`, "Wait before growing it again", "days", { help: w.guess ? "The wiki has no cooldown for this one, so a month is assumed. Change it if you know better." : w.days ? "This is what the wiki says. 0 grows it again and again." : "It has no cooldown, so it can grow again and again." }),
    toggle(`${base}.first`, "Grow this one first")),
    h("div.acts", {}, btn("I just got this one", () => mark(true)), btn("It can pay again", () => mark(false), "bare"))]);
}
function bonusPage() {
  const I = S.data.bonus_items, W = S.data.bonus_ways, P = () => cfg().planters, on = k => P().bonus[k].on, count = i => I[i].ways.filter(on).length;
  if (!I[S.extra.bonus]) S.extra.bonus = Object.keys(I).find(count) || "swirled_wax";
  const panel = h("section.card.bonus"), shelf = h("div.shelf", { role: "group", "aria-label": "Bonus items" });
  const flip = async k => { const w = W[k], v = !on(k); put(`planters.bonus.${k}.on`, v); paint();
    if (v && !P().owned[w.planter]) { await save(`planters.owned.${w.planter}`, true); toast(`${pname(w.planter)} is now one of your planters`); }
    await save(`planters.bonus.${k}.on`, v); if (v && !P().loot_schedule) await save("planters.loot_schedule", true, true); else paint(); };
  const line = k => { const w = W[k], name = `${pname(w.planter)}, ${w.steps.map((_, i) => stepText(w, i)).join(", then ")}`;
    return h("div.wline", { class: on(k) ? "on" : "" }, hover(h("button.who", { "data-key": "who" + k, "aria-label": name, onclick: () => flip(k) }, potArt(w.planter), h("span", {}, h("b", {}, pname(w.planter)), h("small", {}, w.gives))), () => wayCard(k)), wayFields(w),
      live(h("span.cool"), (s, el) => { const r = s.bonus?.[k], left = r ? r.next - s.now : 0, d = P().bonus[k].days; el.textContent = left > 0 && d < 3000 ? dur(left).split(" ")[0] : r?.step ? `${r.step}/${w.steps.length}` : waitText(w, d); el.title = left > 0 ? "Until it can pay again" : r?.step ? "Fields done" : "Cooldown"; el.classList.toggle("soon", left > 0 || !!r?.step); }),
      h("button.tickbtn", { role: "checkbox", "aria-checked": String(on(k)), "aria-label": `Grow ${name}`, "data-key": "tick" + k, onclick: () => flip(k) }, h("i.tickbox", {}, on(k) && icon("check"))), icoBtn("gear", `Settings of ${name}`, () => bonusSettings(k))); };
  let shown = null;
  const paint = () => { const it = I[S.extra.bonus], old = panel.querySelector(".wlist"), y = shown === it ? old?.scrollTop || 0 : 0, key = document.activeElement?.dataset?.key; shown = it;
    const list = h("div.wlist", {}, it.ways.map(line));
    panel.replaceChildren(h("div.whead", {}, h("span.round", {}, art(it.name)), h("b", {}, it.name)), list); list.scrollTop = y;
    shelf.replaceChildren(...Object.keys(I).map(i => h("button", { "aria-pressed": String(S.extra.bonus === i), "data-key": "bonus" + i, onclick: () => { S.extra.bonus = i; paint(); } }, art(I[i].name), h("span", {}, I[i].name), count(i) > 0 && h("i.count", { title: `${count(i)} chosen` }, count(i)))));
    if (key) [...panel.querySelectorAll("[data-key]"), ...shelf.children].find(e => e.dataset.key === key)?.focus({ preventScroll: true }); };
  paint();
  const full = !P().auto && P().slots.every(s => s.length), any = Object.keys(W).some(on);
  return [h("section.card", {}, toggle("planters.loot_schedule", "Grow bonus items", { redraw: true, hint: P().auto ? "Uses one of the three slots for what you tick below" : "Uses a slot with nothing on its track", help: "These planters are certain to give the item when they are fully grown in certain fields, some only in the right order. Mirror grows what you tick step by step and waits until each one can pay again." })),
    P().loot_schedule && full && any && h("p.note.warn", {}, "All three slots have planters in them, so these wait until one is empty."),
    h("div.bonusgrid", {}, shelf, panel), h("p.note", {}, "Point at a planter's name for its fields and cooldown. A ? means nobody has measured that cooldown. From the Bee Swarm Simulator wiki.")];
}
function planterSettings() {
  const P = cfg().planters;
  return [P.auto && [h("h2", {}, "Planters I have"), pots(), stock(), h("h2", {}, "How much nectar I want"), nectars(), h("h2", {}, "Fields it may use"), card(nectarFields("planters.fields"))],
    h("h2", {}, "Harvesting"), card(choose("planters.harvest", "Harvest when", [["full", "Fully grown"], ["interval", "After a set time"]], { redraw: true }), P.harvest === "interval" && number("planters.harvest_hours", "Harvest after", "hours", { step: .25 }), toggle("planters.loot", "Pick up what they drop"),
      choose("planters.smoking", "If a planter smokes", [["harvest", "Harvest it"], ["hold", "Leave it for me"], ["stop", "Stop the macro"]], { redraw: true, help: "A smoking planter gives an extra reward if you pick it up yourself. This is a beta and can miss smoke." }), P.smoking !== "harvest" && [h("p.note", {}, "Only for these"), chips("planters.smoking_planters", Object.keys(S.data.planters), pname, k => art("pot" + k))]),
    h("h2", {}, "Growing"), card(P.auto && number("planters.max_planters", "Planters at once"), toggle("planters.gather_in_field", "Gather next to my planters", { help: "Gathers in the fields where your planters grow. Standing there makes them grow faster and gives more nectar." }),
      choose("planters.glitter_slot", "Use glitter after planting", [[0, "No"], ...[1, 2, 3, 4, 5, 6, 7].map(n => [n, `From hotbar slot ${n}`])], { help: "Glitter makes a planter grow 25% faster. This uses one each time." }),
      P.auto && toggle("planters.avoid_degraded", "Let used fields rest", { help: "A field gets worn out after each harvest and grows the next planter slower. This prefers fields that have rested." })),
    h("h2", {}, "Fields to leave alone"), h("p.note", {}, "For planters you look after yourself. Mirror never picks up or plants there."), card(leave())];
}

// QUESTS --------------------------------------------------------------------------
const giver = k => () => {
  const Q = S.data.quests[k], p = `quests.${k}`, bee = k !== "polar", kinds = { kill: "Kill", feed: "Feed", booster: "Use booster:", ant: "Ant", rage: "Collect rage", petals: "Bloom petals:", goo: "Goo in", color: "Gather", any: "Gather in", collect: "Gather" };
  return [S.ocr && h("p.note.warn", {}, S.ocr), card(toggle(`${p}.enabled`, `${Q.name} quests`, { hint: Q.need, redraw: true }), live(h("div"), (s, el) => { const c = s.quests?.[k], done = s.stats.parts.quests?.[Q.name] || 0; el.replaceChildren(row(c ? c.name : "Current quest", c ? c.rows.map(([a, b, d]) => `${d ? "✓ " : ""}${kinds[a] || ""} ${a === "goo" && !S.data.fields[b] ? `any ${b} field` : b}`).join(", ") || "Will pick one up" : "Read when the macro runs", h("span.unit", {}, `${done} done`))); }),
      toggle(`${p}.gather_interrupt`, "Gather interrupt", { help: "Leaves the field you are gathering in for this quest. Off waits until that field is done." }), orderRow(k)),
    bee && card(toggle(`${p}.gumdrops`, "Use gumdrops", { help: "Goo quests need gumdrops. Uses the ones in your hotbar, so set their slot in Gather, Boosts." }), toggle(`${p}.buy_ant_pass`, "Buy ant pass", { help: "Uses the free pass when there is one. With this on it buys one for 10 tickets when you have none." }), k === "riley" && toggle(`${p}.ant_challenge`, "Ant Challenge for rage tokens", { help: "Runs the Ant Challenge to get rage tokens, which come quickly there. Off collects them while gathering." }), toggle(`${p}.feed`, `Feed ${k === "bucko" ? "blueberries" : "strawberries"}`, { help: "Picnic quests ask you to feed berries to a bee. This uses the ones in your inventory." })),
    card(h("p.note", {}, "Skip these quests", help("When it gets one of these it leaves it alone and works on other things. The giver keeps the quest until you finish it yourself.")), chips(`${p}.skip`, Q.list))];
};
/** Collects duped ability tokens for the Glitched Drive quest. */
function dupes() {
  const c = cfg().corrupt, F = S.extra.cfield ||= "Sunflower", pick = fieldPick("Corrupted field", F, v => { S.extra.cfield = v; return v; });
  return [S.ocr && h("p.note.warn", {}, S.ocr), h("section.card.tight.hero", {}, art("glitched", "huge"), h("div.txt", {}, h("b", {}, "Duped ability tokens"), h("span", {}, "For the Glitched Drive quest. Reads the chat every second and goes there at once. It stays there for the minutes you set below, and then goes back to what it was doing. It collects every ability token, because that is what makes duped ones, and searches the whole field.")), sw("corrupt.enabled", "Duped ability tokens", true)),
    card(live(h("div"), (s, el) => el.replaceChildren(row(`${s.dupes.toLocaleString()} of ${c.goal.toLocaleString()} tokens`, h("span", {}, h("div.prog", {}, h("i", { style: `width:${Math.min(100, s.dupes / c.goal * 100)}%` })), s.corrupt && s.corrupt.until > s.now ? `${s.corrupt.field} is corrupted` : !c.enabled ? "Off" : s.running ? "Watching the chat" : "Press Start and it opens the chat by itself"), s.corrupt && s.corrupt.until > s.now && art("field" + s.corrupt.field)))),
      row("Missed the message?", null, pick, btn("Go there", () => act(() => api("corrupt_now", S.extra.cfield).then(() => toast(`Going to ${S.extra.cfield}`))), "", { disabled: !c.enabled })), row("Correct the count", "Copy it from your quest log", h("div.step", {}, h("input", { type: "number", min: 0, placeholder: "0", "aria-label": "Tokens collected", style: "width:76px;height:32px", onchange: e => act(() => api("dupes", +e.target.value), "Count updated") })))),
    card(toggle("corrupt.interrupt", "Gather interrupt", { redraw: true, hint: c.interrupt ? "Goes before everything else" : "Waits for its turn", help: "On, it leaves whatever field you are in and goes before every other job. Off, it waits until the field is done and follows the order in Settings." }), !c.interrupt && orderRow("corrupt"), number("corrupt.stay", "Stay in the field for", "min", { hint: "Counted from when it gets there" }), number("corrupt.goal", "Goal", "", { step: 64, redraw: true }), toggle("corrupt.notify", "Tell me when it finds one"), toggle("corrupt.open_chat", "Open the chat by itself", { hint: "Only clicks the chat button, never types" })),
    card(h("p.note", {}, "Go to these fields"), fieldChips("corrupt.fields"))];
}

// The blender queue. It lives next to the cooldowns, not in the settings, because the macro counts it down.
const blend = (...a) => act(async () => { S.status.blend = await api("blend", ...a); draw(); });
const smallNum = (label, value, key, onset, max = 9999) => h("input.numbox", { type: "number", min: 0, max, value, "aria-label": label, "data-key": key, onchange: e => onset(Math.max(0, Math.min(max, Math.round(+e.target.value || 0)))) });
/** Redraws part of the page when what it shows changes, but never while you type in it. */
const fresh = (cls, pick, fn) => { let was = null; return live(h(cls), (s, el) => { const v = JSON.stringify(pick(s)); if (v === was || el.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return; was = v; el.replaceChildren(...[fn(s.blend, s)].flat(9).filter(Boolean)); }); };
/** What goes before the blender queue. Only what is on in Collect, unless you ask for the rest. */
const OVER = () => ({ ...Object.fromEntries(Object.entries(S.data.collect).map(([k, v]) => [k, v.name])), bugs: "Bug runs", bosses: "Bosses" });
const overOn = k => k === "bugs" ? Object.values(cfg().bugs.mobs).some(m => Object.values(m.fields).some(Boolean)) : k === "bosses" ? Object.values(cfg().bosses).some(b => b.enabled) : cfg().collect.items[k].enabled;
function overrides() {
  const names = OVER(), pic = k => k === "bugs" ? art("ladybug") : k === "bosses" ? art("stinger") : art((PIC[k] || k).replaceAll("_", "")), list = () => cfg().blender.override;
  const flip = async (k, redo) => {
    const on = list().includes(k) && overOn(k);
    if (!on && !overOn(k)) {
      if (k === "bugs" || k === "bosses") return toast(`Pick the ${k} you want in Collect first.`, true);
      await save(`collect.items.${k}.enabled`, true);
    }
    await save("blender.override", on ? list().filter(x => x !== k) : [...new Set([...list(), k])], true); redo(); };
  let all = false;
  return sheet("Override tasks", redo => { const keys = Object.keys(names), shown = keys.filter(k => all || overOn(k));
    return [h("p.note", {}, all ? "Everything there is. Clicking one that is off also turns it on in Collect." : "These are on in Collect. Click the ones that may interrupt the blender queue when they are ready."),
      grid(shown, k => list().includes(k) && overOn(k), k => flip(k, redo), { pic, name: k => names[k] }),
      h("div.acts", {}, btn(all ? "Show fewer" : `Show ${keys.length - shown.length} more`, () => { all = !all; redo(); }, "bare", { "data-key": "moreover" }))]; });
}
function blenderPage() {
  const c = cfg().blender, N = S.extra.blend ||= { item: "tropical_drink", amount: 50, batch: 5 }, pic = k => art(k.replaceAll("_", ""));
  const add = () => blend("add", N.item, N.amount, N.batch);
  return [S.ocr && h("p.note.warn", {}, S.ocr),
    h("section.card.tight.hero", {}, art("tropicaldrink", "huge"), h("div.txt", {}, h("b", {}, "Blender queue"), h("span", {}, "Collects what is missing, crafts the parts first, and empties and refills the blender when it is done.")), sw("blender.enabled", "Blender queue", true)),
    card(h("div.drops.adder", {}, drop("Make", picker("Item", Object.entries(S.data.blends).map(([v, t]) => ({ v, t, pic: () => pic(v) })), N.item, v => { N.item = v; return v; }, { key: "blenditem" })), drop("How many", smallNum("How many", N.amount, "blendamount", v => { N.amount = Math.max(1, v); })), drop("At a time", smallNum("At a time", N.batch, "blendbatch", v => { N.batch = Math.max(1, v); }, 100)), btn("Add", add, "main"))),
    fresh("div.bqueue", s => [s.blend.queue, s.blend.making, s.blend.making && Math.ceil((s.blend.making.until - s.now) / 60)], (b, s) => [
      b.queue.length ? card(sortable(b.queue, (q, i) => h("div.job", {}, h("span.num", {}, i + 1), art(q.pic), h("div.txt", {}, h("b", {}, q.name), h("div.prog", {}, h("i", { style: `width:${Math.min(100, q.made / q.amount * 100)}%` })), h("span", {}, q.made >= q.amount ? `All ${q.amount} done` : `${q.made} of ${q.amount} done`)),
        h("label.mini2", {}, "Amount", smallNum(`Amount of ${q.name}`, q.amount, "ba" + i, v => blend("change", i, "amount", v))), h("label.mini2", {}, "At a time", smallNum(`${q.name} at a time`, q.batch, "bb" + i, v => blend("change", i, "batch", v), 100)), icoBtn("bin", `Remove ${q.name}`, () => blend("remove", i))), (l, a, z) => blend("move", a, z), "lines")) : h("p.note", {}, "Nothing queued yet. Pick something above and press Add."),
      b.making && card(row(`Blending ${b.making.n} ${b.making.name}`, b.making.until > s.now ? `Done in ${dur(Math.ceil((b.making.until - s.now) / 60) * 60)}` : "Done. Picked up on the next visit"))]),
    card((() => { const on = c.override.filter(overOn).map(k => OVER()[k]); return row("Override tasks", on.length ? on.slice(0, 3).join(", ") + (on.length > 3 ? ` and ${on.length - 3} more go before the queue` : on.length > 1 ? " go before the queue" : " goes before the queue") : "Nothing interrupts the queue", btn("Choose", overrides, "", { "data-key": "overrides" })); })()),
    fresh("div.bqueue", s => [s.blend.rows, s.blend.note, s.blend.crafts, s.blend.short], b => b.rows.length ? [h("div.headline", {}, h("h2", {}, "Supplies for the whole queue"), btn("Count again", () => blend("recount").then(() => toast("Counted on the next visit to the hive")), "bare")), b.note && h("p.note.warn", {}, b.note), h("p.note", {}, b.short.length ? `The next batch still needs ${b.short.map(x => `${x.n.toLocaleString()} ${x.name}`).join(", ")}.` : "Everything for the next batch is there."),
      card(h("div.supply.top", {}, h("span", {}), h("span", {}, "Needed"), h("span", {}, "You have")), b.rows.map(r => h("div.supply", {}, art(r.pic), h("div.txt", {}, h("b", {}, r.name), h("span", { class: r.lack ? "warn" : "" }, r.lack ? `${r.lack.toLocaleString()} missing. ${r.how}` : r.craft ? `${r.craft.toLocaleString()} to craft` : "Enough")), h("span.val", {}, r.need.toLocaleString()), smallNum(`${r.name} you have`, r.have, "bs" + r.key, v => blend("stock", r.key, v), 1e9)))),
      h("p.note", {}, `${b.crafts.toLocaleString()} crafts, parts included: ${dur(b.seconds)} of blending while you are in the game.`)] : []),
    h("h2", {}, "Tickets"),
    card(toggle("blender.tickets", "Speed up with tickets", { redraw: true, hint: "Finishes each craft at once instead of in 5 minutes per item" }), c.tickets && [
      choose("blender.ticket_for", "Use them on", [["all", "Everything"], ["ten", "Only Gumdrops and Moon Charms"]], { redraw: true, help: "One ticket finishes 10 Gumdrops or 10 Moon Charms, but only 1 of anything else. Mirror makes those two in full tens when it can, so that no part of a ticket is lost. What is left over is used for the next batch." }),
      number("blender.ticket_max", "Spend at most", "tickets", { step: 5, redraw: true, help: "After that it blends at the normal speed. Mirror reads the price on the button first, and only pays what it expects." }),
      fresh("div", s => [s.blend.tickets, s.blend.ticket_cost], b => row(`${b.tickets.toLocaleString()} of ${cfg().blender.ticket_max.toLocaleString()} spent`, b.ticket_cost ? `What is left of the queue costs about ${b.ticket_cost.toLocaleString()}` : "Nothing left to speed up", btn("Start over", () => blend("tickets"), "", { disabled: !b.tickets })))]),
    h("h2", {}, "Royal Jelly"),
    card(toggle("blender.buy_jelly", "Buy Royal Jelly with honey", { redraw: true, hint: "Only what the next batch is missing" }), c.buy_jelly && [
      number("blender.jelly_honey", "Spend at most", "million honey", { step: 10, redraw: true, help: "One costs up to 1 million honey. Mirror always counts 1 million, so it never spends more than this." }),
      fresh("div", s => [s.blend.spent, s.blend.jelly_cost, s.blend.way], b => [row(`${big(b.spent)} of ${big(cfg().blender.jelly_honey * 1e6)} spent`, b.jelly_cost ? `What is missing costs up to ${big(b.jelly_cost)}` : "None missing", btn("Start over", () => blend("spent"), "", { disabled: !b.spent })),
        row(["The way to the shop", help("Mirror goes to the red cannon. Then you walk to the Royal Jelly Shop once, with W A S D, Space and the , and . keys, and press E there. Do not turn the camera with the mouse. From then on Mirror walks there by itself.")], b.way ? "Mirror knows it" : "Show it once, or nothing is bought", btn(b.way ? "Show it again" : "Show Mirror the way", () => act(() => api("test", "jelly_way"), "Going to the cannon. Then it is your turn."), b.way ? "" : "main"))])]),
    h("h2", {}, "Collecting"),
    card(toggle("blender.gather", "Collect missing supplies", { redraw: true, hint: "Dispensers, and AI Gather in the field that drops them" }), c.gather && number("blender.minutes", "Minutes in a field", "min", { hint: "Then it counts again" }), row("Priority", "The queue goes before every other job, except for your override tasks", h("span.unit", {}, "1, first"))),
    h("div.acts", {}, btn("Try the route", () => test("blender"))), h("p.note", {}, "Goes to the blender and opens it once. Nothing is put in or taken out.")];
}

// REPORTS AND SETTINGS --------------------------------------------------------------
const itemPic = k => { const i = art(k); i.onerror = () => { i.style.visibility = "hidden"; }; return i; };
/** What the inventory gained and lost since Start, with the number you have now. */
const itemsCard = () => card(toggle("status.items", "Track my items", { redraw: true, hint: "Looks in your inventory while your bees make honey", help: "It reads one page at a time in the pauses that making honey has anyway, about every 20 minutes. It never leaves a field for it, and the inventory opens only once each time. The window of the game has to be at least 1060 wide." }),
  live(h("div"), (s, el) => { const l = s.stats.items, key = JSON.stringify([l, s.stats.items_at, cfg().status.items]); if (el.key === key) return; el.key = key;
    el.replaceChildren(l.length ? h("div.gains", {}, l.map(([k, d, now]) => h("div", { class: d > 0 ? "up" : "down", title: `${k}: you have ${now.toLocaleString()}` }, itemPic(k), h("span", {}, k), h("b", {}, `${d > 0 ? "+" : "−"}${Math.abs(d).toLocaleString()}`)))) : h("p.note", {}, !cfg().status.items ? "Off." : s.stats.items_at ? "Counted. Nothing gained or used yet." : "Counted the first time your bees make honey after you press Start.")); }));
/** How far the blender queue is, and the parts that were made for it. */
const blendCard = () => live(h("div.stackup"), (s, el) => { const made = s.stats.parts.blended || {}, q = s.blend.queue, names = q.map(x => x.name), rest = Object.entries(made).filter(([k]) => !names.includes(k)), key = JSON.stringify([q, made]); if (el.key === key) return; el.key = key;
  el.replaceChildren(...(q.length || rest.length ? [h("h2", {}, "Blender"), card(q.map(x => h("div.blendrow", {}, art(x.pic), h("div.txt", {}, h("b", {}, x.name), h("div.prog", {}, h("i", { style: `width:${Math.min(100, x.made / x.amount * 100)}%` }))), made[x.name] > 0 && h("span.unit.good", {}, `+${made[x.name].toLocaleString()} this session`), h("span.val", {}, `${x.made.toLocaleString()} of ${x.amount.toLocaleString()}`))),
    rest.map(([k, n]) => h("div.blendrow", {}, art(k), h("div.txt", {}, h("b", {}, k)), h("span.val", {}, `${n.toLocaleString()} made`))))] : [])); });
const overview = () => [live(h("div.tiles"), (s, el) => { const c = s.stats.count; el.replaceChildren(...[["Honey made", big(s.stats.earned)], ["Honey per second", big(s.stats.honey_s)], ["Pollen per second", big(s.stats.pollen_s)], ["Time", s.running ? dur(s.now - s.stats.started) : "–"], ["Tokens", c.tokens.toLocaleString()], ["Bugs", c.kills]].map(([k, v]) => h("div.tile", {}, h("span", {}, k), h("b", {}, v)))); }),
  card(live(h("div.chart"), (s, el) => { if (!el.matches(":hover")) chart(el, s); })), h("h2", {}, "Items since Start"), itemsCard(), blendCard(), h("h2", {}, "What happened"),
  card(live(h("div.log"), (s, el) => { const L = s.stats.log, key = L.length + (L.at(-1)?.t || 0); if (el.key === key) return; el.key = key; el.replaceChildren(...(L.length ? [...L].reverse().map(l => h("div", {}, h("time", {}, new Date(l.t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false })), h("p", {}, h("b", { class: { warn: "warn", error: "bad" }[l.level] || "" }, l.title), l.detail && h("span", {}, l.detail)))) : [h("p.note", {}, "Nothing yet. Press Start.")])); }))];
const general = () => [card(number("general.move_speed", "Movement speed", "", { hint: "In-game settings, no haste", help: "Open the Bee Swarm menu, then Settings, and copy the movement speed while no haste is active. Mirror adjusts for haste by itself." }), number("general.hive_bees", "Bees in my hive", "", { help: "Opens shorter routes, and picks the best field for a quest you can already enter." }), toggle("general.glider", "I have a glider"), toggle("general.red_cannon", "I can use the red cannon")), card(toggle("general.eco", "ECO mode", { redraw: true, hint: "For slow computers", help: "Spots tokens in a smaller picture and looks at most 12 times a second, for about half the work. It misses about 4 in 100 more tokens, mostly small ones far away." }), slider("general.reset_delay", "Wait between reset keys", { step: 50, show: v => v + " ms", hint: "Raise it if resets fail", help: "Mirror presses Esc, R and Enter to reset. A slow computer needs longer between them. When a reset fails, Mirror waits longer by itself on the next try." })), card(row("My hive", "Found, or claimed, by itself when you press Start", h("b", {}, `Slot ${cfg().general.hive_slot}`))), updateCard()];
/** Which version this is, and the newer one when there is one. */
const updateCard = () => card(toggle("general.auto_update", "Update by itself", { hint: "Downloads new versions while Mirror is open" }),
  live(h("div"), (s, el) => { const u = s.update, key = JSON.stringify([u, s.running]); if (el.key === key) return; el.key = key;
    el.replaceChildren(row(`Version ${u.version}`, u.ready ? `${u.ready} is ready and is used the next time you open Mirror` : u.busy ? "Looking for a newer one" : !u.can ? "Only the installed Mirror updates itself" : u.error ? "Could not look for updates" : u.checked ? "This is the newest" : null,
      u.ready ? btn("Restart now", () => act(() => api("update_now")), "main", { disabled: s.running }) : u.can && btn("Check now", () => act(async () => { const v = await api("update_check"); toast(v ? `${v} is ready` : "This is the newest version"); }), "", { disabled: u.busy }))); }));

const PAGES = {
  gather: ["Gather", [["fields", "Fields", fields], ["boosts", "Boosts", boosts], ["settings", "Settings", gatherSettings], ["ai", "AI Gather", aiPage]]],
  collect: ["Collect", [["dispensers", "Dispensers", dispensers], ["bugs", "Bug runs", bugRuns], ["bosses", ["Bosses", h("span.beta", {}, "Beta")], bosses], ["boosts", "Boosters", collectBoosts], ["memory", "Memory", memory], ["beesmas", "Beesmas", beesmas], ["machines", "Machines", machinesPage], ["misc", "Misc", collectMisc]]],
  planters: ["Planters", [["slots", "Planters", planted(planterPage)], ["bonus", "Bonus items", planted(bonusPage), () => cfg().planters.auto], ["settings", "Settings", planted(planterSettings)]], () => cfg().planters.setup_done && sw("planters.enabled", "Planters", true)],
  quests: ["Quests", [["polar", "Polar Bear", giver("polar")], ["bucko", "Bucko Bee", giver("bucko")], ["riley", "Riley Bee", giver("riley")]]],
  tools: ["Tools", [["blender", "Blender", blenderPage], ["dupes", "Duped tokens", dupes], ["tad", "Tad sync", tadPage]]],
  reports: ["Reports", [["overview", "Overview", overview], ["discord", "Discord", discord], ["details", "Details", details]]],
  settings: ["Settings", [["general", "General", general], ["keys", "Hotkeys", hotkeyPage], ["reconnect", "Reconnect", reconnect], ["look", "Look", look], ["profiles", "Profiles", profiles], ["order", "Order", order], ["advanced", "Advanced", advanced]]],
  editor: ["AI Editor", [["tokens", "Tokens", tokenBoard], ["tuning", "Tuning", tuning], ["simulator", "Simulator", simulator], ["check", "Check a picture", stage]], hiveSeg, closeEditor],
};
