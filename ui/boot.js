"use strict";
// Start-up, navigation, the top bar and the once-a-second status update.
const $ = id => document.getElementById(id);

function take(b) {
  Object.assign(S, { data: b.data, config: b.config, patterns: b.patterns, keys: b.keys, profile: b.profile, profiles: b.profiles, ocr: b.ocr });
  S.limits = Object.entries(b.limits).map(([k, v]) => [new RegExp(`^(?:${k})$`), ...v]);
  dress(); refreshNav(); labels();
}
function refreshNav() {
  $("nav").replaceChildren(...Object.entries(PAGES).filter(([, p]) => !p[3]).map(([id, [name]]) => h("button", { "aria-current": id === S.page ? "page" : null, onclick: () => go(id) }, icon(id), name)));
}
function go(page, sub = null) { if (page === "editor" && sub) S.extra.edtab = sub; S.page = page; S.sub = sub; refreshNav(); draw(true); $("main").focus({ preventScroll: true }); }
function labels() {
  const k = S.config.hotkeys, s = S.status, set = (id, text, key) => $(id).replaceChildren(text, key ? h("small", {}, key) : "");
  if (s?.running && !s.paused) set("start", "Pause", k.pause); else set("start", s?.paused ? "Resume" : "Start", s?.paused ? k.pause : k.start);
  set("stop", "Stop", k.stop);
  $("start").className = s?.running && !s.paused ? "big plain" : "big"; $("stop").hidden = !s?.running;
}
function bar(s) {
  $("lamp").className = s.running ? (s.paused ? "wait" : "on") : s.error ? "off" : "";
  $("task").textContent = s.running ? (s.paused ? "Paused" : s.task || "Starting") : s.error ? "Stopped" : s.roblox ? "Ready" : "Roblox is closed";
  $("detail").textContent = s.running ? s.detail : s.error || (s.roblox ? "" : "Open Bee Swarm Simulator first.");
  $("fresh").hidden = !s.update.ready || s.running;
  $("bagbox").hidden = !s.running; $("bag").style.width = `${s.bag}%`;
}
async function poll() {
  try {
    const s = await api("status"), was = S.status;
    S.status = s; bar(s);
    if (!was || was.paused !== s.paused || was.running !== s.running) labels();
    if (was && was.rev !== s.rev && !document.activeElement?.matches("input, textarea")) { take(await api("boot")); draw(); } else if (was) s.rev = was.rev;
    for (const f of S.live) f(s);
  } catch (e) { $("task").textContent = "Not connected"; $("detail").textContent = "The macro stopped responding. Close and reopen it."; }
  setTimeout(poll, 1000);
}
$("start").onclick = () => act(() => api(S.status?.running ? "pause" : "start"));
$("fresh").onclick = () => go("settings", "general");
$("stop").onclick = () => act(() => api("stop"));
matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => S.config && dress());

// #page/screen opens a page directly
{ const [pg, tab] = location.hash.slice(1).split("/"); if (PAGES[pg]) { S.page = pg; S.sub = tab || null; } }
api("boot").then(b => { take(b); draw(true); poll(); }).catch(e => { $("task").textContent = "Could not start"; $("detail").textContent = e.message; });
