"use strict";
// The AI Editor: a view of its own where a hive is picked, its tokens sorted, its playstyle tuned and tried in a pretend field.
const hiveNow = () => cfg().ai.hive;
const hivePath = () => `ai.hives.${hiveNow()}`;
const openEditor = tab => { S.extra.from = [S.page, S.sub]; go("editor", tab || S.extra.edtab || "tokens"); };
const closeEditor = () => go(...(S.extra.from || ["gather", "ai"]));
/** Mixed, Red or Blue. It only decides which tokens go first. */
const hiveSeg = () => h("div.seg.hiveseg", { role: "group", "aria-label": "Hive" }, Object.entries(S.data.hives).map(([k, v]) =>
  h("button", { "aria-pressed": String(k === hiveNow()), "data-key": "hive" + k, class: k, title: v.about, onclick: () => { S.extra.tok = null; S.extra.sim = null; save("ai.hive", k, true); } }, h("i.dot", { class: k }), v.name)));

// tokens ------------------------------------------------------------------------
/** One row for each kind of token, best first. The three colours of Boost share a row, like all tokens that do the same thing. */
function tokenBoard() {
  const p = `${hivePath()}.tokens`, T = at(p), R = S.data.ranks, H = S.data.hives[hiveNow()], all = !!S.extra.alltok, main = new Set(H.rank);
  const rows = Object.keys(R).sort((a, b) => T[R[b].tokens[0]].priority - T[R[a].tokens[0]].priority), shown = all ? rows : rows.filter(k => main.has(k));
  const store = list => save(p, Object.fromEntries(list.flatMap((k, i) => R[k].tokens.map(t => [t, { enabled: T[t].enabled, priority: Math.round((10 - 9.5 * i / (list.length - 1)) * 100) / 100 }]))), true);
  // a row that is dropped keeps its place next to the row above it, also when some rows are hidden
  const moved = (l, a, b) => { const k = l[b], rest = rows.filter(x => x !== k); rest.splice(b ? rest.indexOf(l[b - 1]) + 1 : 0, 0, k); return store(rest); };
  const icon = t => t === "bloom" ? art("bloom") : art("tok" + t);
  const line = k => { const on = R[k].tokens.some(t => T[t].enabled);
    return [h("span.rank", {}, `${shown.indexOf(k) + 1}`), h("span.icons", { class: on ? "" : "gone" }, R[k].tokens.slice(0, 3).map(icon)), h("b", { class: on ? "" : "gone" }, R[k].name), h("input.sw", { type: "checkbox", role: "switch", "aria-label": R[k].name, "data-key": "rank" + k, checked: on, onchange: e => save(p, { ...T, ...Object.fromEntries(R[k].tokens.map(t => [t, { ...T[t], enabled: e.target.checked }])) }, true) })]; };
  return [h("div.acts", {}, h("span.note", { style: "flex:1" }, "The best one goes first, unless a lower one is much closer. Drag by the dots."), btn("Reset", () => act(async () => { put(hivePath(), await api("hive_reset", hiveNow(), "tokens")); draw(); }, `Back to the best order for a ${H.name.toLowerCase()} hive`), "bare")),
    sortable(shown, line, moved, "ranks"),
    h("button.row.all.moretok", { "data-key": "moretok", onclick: () => { S.extra.alltok = !all; draw(); } }, all ? "Show fewer" : `Show ${rows.length - shown.length} more`)];
}

// tuning --------------------------------------------------------------------------
function tuning() {
  const a = cfg().ai, p = "ai";
  return [h("p.note", {}, "These are for AI Gather. The built-in ones, such as AI Pine, have their own settings that do not change."),
    h("h2", {}, "Camera sweep"), card(toggle("ai.scan", "Sweep the camera round", { redraw: true, hint: "About a second, all the way round", help: "Turns the camera once round you to see the tokens behind it, and remembers where they are. It stands still for that second." }),
      a.scan && [slider("ai.scan_every", "Every", { step: 5, show: v => v + " s" }), number("ai.scan_idle", "Or if nothing seen for", "sec"), choose("ai.scan_return", "Afterwards", [[true, "Back to where it looked"], [false, "Look at the most tokens"]])]),
    h("h2", {}, "Moving"), card(slider(`${p}.distance_weight`, "Near or valuable", { step: 5, show: v => v < 35 ? "Valuable" : v < 70 ? "Both" : "Near", help: "To the right it takes what is close. To the left it walks further for a better token." }),
    slider(`${p}.stay`, "Stay near the sprinkler", { show: v => v >= 20 ? "Off" : Math.round(v * 4) + " studs", help: "How far from the sprinkler it may walk for a token. Closer means the way home always starts from the right place." }),
    slider(`${p}.leash`, "Use of the field", { ...pct, help: "How far from the middle it may go. It always stays inside the field." }), a.dupes && slider(`${p}.dupe_priority`, "Duped tokens", { show: v => v > 8 ? "First" : v > 4 ? "Normal" : "Low" })),
    a.mode === "honey" && [h("h2", {}, "Blooms, also for Bloom Gather"), card(choose("ai.bloom_colours", "Collect petals of", [["mine", "Blooms that help my hive"], ["all", "Every bloom"]], { help: "The sign above a bloom tells its level, and that tells how many petals there are. When it pops, Mirror walks their shape: a triangle for 3, a square for 4, up to nearly a circle for 11. The colour only decides whether it goes: a blue hive leaves red blooms alone." }))],
    h("h2", {}, "Seeing"), card(slider("ai.confidence", "How sure it must be", { ...pct, help: "Raise it if it walks to things that are not tokens. Lower it if it misses real ones." }), a.dupes && slider("ai.dupe_height", "Height of duped tokens", { step: .1, show: v => (v * 4).toFixed(0) + " studs", help: "Duped tokens float, and it has to stand right below them. Change it only if it stops in the wrong place: raise it if it stands too far away from the camera." }),
      slider("capture.fps", "Checks a second", { help: "How often it looks at the screen while gathering. More reacts faster and uses more of your processor. If the computer cannot keep up, it checks as often as it can." }),
      more("see", () => [a.overlay && [toggle("ai.overlay_labels", "Overlay names"), toggle("ai.overlay_path", "Overlay path")],
        choose("ai.detector", "Model", [["builtin", "Mirror"], ["onnx", "Another file"]], { redraw: true }), a.detector === "onnx" && [row("Model file", "YOLO .onnx without NMS", textBox("ai.onnx_path", "Model file", { place: "C:\\models\\tokens.onnx" })), row("Class names", "In order, with commas", textBox("ai.onnx_labels", "Class names")), number("ai.onnx_size", "Input size", "px", { step: 32 })]])),
    live(h("p.note.warn"), (s, el) => { el.textContent = s.model_error || s.overlay_error; el.hidden = !el.textContent; }),
    h("div.acts", {}, btn("Reset tuning", () => act(async () => { put("ai", await api("tuning_reset")); draw(); }, "Back to the tested settings"), "bare"))];
}

// simulator ---------------------------------------------------------------------------
const simPics = {};
function simPic(label) {
  const name = S.data.tokens[label] ? "tok" + label : { bloom: "bloom", petal: "petal" }[label];
  if (!name) return null;
  if (!simPics[name]) { const i = simPics[name] = new Image(); i.src = `img/${slug(name)}.webp`; }
  return simPics[name].complete && simPics[name].naturalWidth ? simPics[name] : null;
}
/** One moment of a run, seen from above. The top of the picture is the far end of the field. */
function simPaint(c, run, t) {
  const g = c.getContext("2d"), dpr = devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight, [half, side] = run.half;
  if (c.width !== Math.round(W * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
  g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  const k = Math.min(W / (2 * side + 2), H / (2 * half + 2)), X = x => W / 2 + x * k, Y = y => H / 2 - y * k, disc = (x, y, r, fill, line) => { g.beginPath(); g.arc(X(x), Y(y), r * k, 0, 7); if (fill) { g.fillStyle = fill; g.fill(); } if (line) { g.strokeStyle = line; g.stroke(); } };
  const css = getComputedStyle(document.documentElement), v = n => css.getPropertyValue(n).trim();
  g.fillStyle = v("--grass"); g.beginPath(); g.roundRect(X(-side), Y(half), side * 2 * k, half * 2 * k, 8); g.fill();
  g.fillStyle = v("--blade"); for (let x = -Math.floor(side); x <= side; x++) for (let y = -Math.floor(half); y <= half; y++) { g.beginPath(); g.arc(X(x), Y(y), 1.3, 0, 7); g.fill(); }
  const i = Math.min(run.path.length - 1, Math.floor(t / run.step)), at_ = run.path[i], next = run.path[Math.min(run.path.length - 1, i + 1)], f = t / run.step - i, px = at_[0] + (next[0] - at_[0]) * f, py = at_[1] + (next[1] - at_[1]) * f, ang = at_[2] * Math.PI / 180;
  const here = run.things.filter(q => q[4] <= t && q[5] + .35 > t), order = q => ({ precise_mark: 0, flame: 1, target: 2, far_target: 2, bubble: 4, gold_bubble: 4, balloon: 5, gold_balloon: 5 }[q[1]] ?? 3);
  if (run.facing) { g.save(); g.translate(X(px), Y(py)); g.rotate(-ang); const fade = g.createLinearGradient(0, 0, 14 * k, 0); fade.addColorStop(0, "#7fd3ff55"); fade.addColorStop(1, "#7fd3ff00"); g.fillStyle = fade; g.fillRect(0, -1.6 * k, 14 * k, 3.2 * k); g.restore(); }
  for (const q of here.sort((a, b) => order(a) - order(b))) {
    const [id, label, x, y, born, end, how, duped] = q, gone = t > end, a = gone ? 1 - (t - end) / .35 : Math.min(1, (t - born) / .2), grow = gone && how !== "gone" ? 1 + (1 - a) * .8 : 1;
    g.globalAlpha = Math.max(0, a); g.lineWidth = 2;
    if (label === "precise_mark") disc(x, y, 4.5, "#b06bff2e", "#b06bffcc");
    else if (label.includes("target")) { disc(x, y, 1.1 * grow, label === "target" ? "#ff5c4d66" : "#b06bff77", label === "target" ? "#ff5c4d" : "#c792ff"); disc(x, y, .4 * grow, "#fff"); }
    else if (label === "flame") { disc(x, y, .5, "#ff8a2acc"); disc(x, y, .25, "#ffe08a"); }
    else if (label.includes("bubble")) disc(x, y, .7 * grow, label === "bubble" ? "#8fdcff44" : "#ffd75a55", label === "bubble" ? "#c4ecff" : "#ffe58f");
    else if (label.includes("balloon")) disc(x, y, 1.2, label === "balloon" ? "#3f8df0" : "#f0b62c", "#fff8");
    else { const r = (label === "bloom" ? 1.2 : .62) * k * grow, im = simPic(label); if (duped) disc(x, y, .95, null, "#ff6fdc"); if (im) g.drawImage(im, X(x) - r, Y(y) - r, 2 * r, 2 * r); else disc(x, y, .5, "#ddd"); }
    g.globalAlpha = 1;
  }
  const goal = at_[3] >= 0 && run.things.find(q => q[0] === at_[3]);
  if (goal) { g.setLineDash([5, 4]); g.lineWidth = 2; g.strokeStyle = v("--accent"); g.beginPath(); g.moveTo(X(px), Y(py)); g.lineTo(X(goal[2]), Y(goal[3])); g.stroke(); g.setLineDash([]); }
  g.save(); g.translate(X(px), Y(py)); g.rotate(-ang); g.fillStyle = "#fff"; g.strokeStyle = "#111"; g.lineWidth = 2; g.beginPath(); g.moveTo(.95 * k, 0); g.lineTo(-.6 * k, .62 * k); g.lineTo(-.3 * k, 0); g.lineTo(-.6 * k, -.62 * k); g.closePath(); g.fill(); g.stroke(); g.restore();
}
function simulator() {
  const X = S.extra, hive = hiveNow(), how = X.simhow || "ai", fixed = S.data.presets[how], field = fixed?.field || X.simfield || "Clover";
  const load = seed => act(async () => { X.busy = true; draw(); try { X.sim = { ...await api("simulate", field, seed, how), seed, at: 0, on: true }; } finally { X.busy = false; if (S.page === "editor") draw(); } });
  if (!X.sim && !X.busy && X.simtry !== field + hive + how) { X.simtry = field + hive + how; setTimeout(() => load(1)); }  // starts by itself
  const sim = X.sim, bar_ = h("div.acts", {}, picker("Play", [{ v: "ai", t: "AI Gather" }, ...builtIn().map(o => ({ v: o.v, t: o.t }))], how, v => { X.simhow = v; X.sim = null; draw(); return v; }, { key: "simhow" }), !fixed?.field && fieldPick("Field", field, v => { X.simfield = v; X.sim = null; draw(); return v; }), h("span", { style: "flex:1" }),
    sim && btn("New game", () => load(Math.floor(Math.random() * 1e6)), "", { disabled: X.busy, title: "The same settings with other tokens" }), btn(X.busy ? "Playing" : sim ? "Play again" : "Play", () => load(sim?.seed ?? 1), "main", { disabled: X.busy }));
  if (!sim) return [h("p.note", {}, "Watch it play a pretend field before it does it in the game. It uses the same brain, only the tokens are made up."), bar_, X.busy && h("p.note", {}, "Playing a minute of Bee Swarm…")];
  const c = h("canvas.sim", { role: "img", "aria-label": "The AI playing a pretend field, seen from above" }), when = h("span.val", {}, ""), run = sim.yours;
  const seek = h("input", { type: "range", min: 0, max: run.seconds, step: .1, "aria-label": "Moment", oninput: e => { sim.at = +e.target.value; paint(); } });
  const paint = () => { simPaint(c, run, sim.at); seek.value = sim.at; seek.style.setProperty("--p", `${sim.at / run.seconds * 100}%`); when.textContent = `${Math.floor(sim.at)}s`; };
  const play = icoBtn(sim.on ? "pause" : "play", sim.on ? "Pause" : "Play", () => { sim.on = !sim.on; if (sim.on && sim.at >= run.seconds) sim.at = 0; play.replaceChildren(icon(sim.on ? "pause" : "play")); });
  let last = performance.now();
  const step = now => { if (!c.isConnected) return; if (sim.on) { sim.at = Math.min(run.seconds, sim.at + (now - last) / 1000 * (X.simrate || 2)); if (sim.at >= run.seconds) { sim.on = false; play.replaceChildren(icon("play")); } } last = now; paint(); requestAnimationFrame(step); };
  requestAnimationFrame(n => { last = n; step(n); });
  const tokens = [["value", "Token score"], ["tokens", "Tokens"]], blue = [["popped", "Bubbles popped"], ["starred", "In a Pop Star"], ["splashed", "Balloon hits"], ...tokens];
  const lines = { pine: blue, bamboo: blue, blue_flower: blue, pepper: [["full", "All three targets"], ["marked", "Seconds in a mark"], ...tokens], bloom: [["petals", "Petals"], ["blooms", "Blooms popped"], ...tokens] }[how] || [...tokens, ["duped", "Duped tokens"], ["petals", "Petals"]];
  const versus = lines.map(([k, name]) => { const a = Math.round(sim.average.yours[k]), b = Math.round(sim.average.tested[k]), top = Math.max(a, b, 1); if (fixed) return h("div.stat", {}, h("b", {}, a), h("span", {}, name)); return h("div.vs", {}, h("b", {}, name), h("div", {}, h("i", { style: `width:${a / top * 100}%` }), h("span", {}, a)), h("div.them", {}, h("i", { style: `width:${b / top * 100}%` }), h("span", {}, b))); });
  return [bar_, h("section.card.simcard", {}, c, h("div.acts", {}, play, seek, when, h("div.seg", { role: "group", "aria-label": "Speed" }, [1, 2, 4].map(n => h("button", { "aria-pressed": String((X.simrate || 2) === n), "data-key": "rate" + n, onclick: () => { X.simrate = n; draw(); } }, `${n}×`))))),
    card(h("div.vshead", {}, h("span", {}, `Average of ${sim.games} games of a minute`), !fixed && [h("em", {}, "Yours"), h("em.them", {}, "Mirror's own settings")]), fixed ? h("div.stats", {}, versus) : versus)];
}
