"use strict";
// Shared helpers: talking to the macro, building elements, and setting controls bound to a path.
const S = { data: null, config: null, limits: [], patterns: {}, keys: [], status: null, page: "gather", sub: null, open: {}, live: [], extra: {} };
const DEV = location.search.includes("dev");

const ready = DEV ? Promise.resolve() : new Promise(ok => window.pywebview?.api ? ok() : addEventListener("pywebviewready", ok));
async function api(name, ...args) {
  await ready;
  const r = DEV
    ? await (await fetch("/", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, args }) })).json()
    : await window.pywebview.api.call(name, args);
  if (!r.ok) throw new Error(r.error);
  return r.value;
}

// elements -----------------------------------------------------------------
const SVG = new Set(["svg", "path", "rect", "circle", "line", "polyline", "polygon", "g", "text", "animateMotion", "ellipse"]);
function h(tag, attrs, ...kids) {
  const [name, ...cls] = tag.split(".");
  const el = SVG.has(name) ? document.createElementNS("http://www.w3.org/2000/svg", name) : document.createElement(name || "div");
  if (cls.length) el.setAttribute("class", cls.join(" "));
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value" || k === "checked") el[k] = v;
    else if (k === "class") el.setAttribute("class", [...cls, v].join(" "));
    else el.setAttribute(k, v === true ? "" : v);
  }
  if (name === "button" && !attrs?.type) el.type = "button";
  el.append(...kids.flat(9).filter(k => k != null && k !== false));
  if (name === "select" && attrs?.value != null) el.value = attrs.value;
  return el;
}
const ICONS = {
  gather: "M12 3l7.500 4.300v9.400L12 21l-7.500-4.300V7.300zM12 8.500v7M8.900 10.200l6.200 3.600M15.100 10.200l-6.200 3.600",
  boost: "M13 3L5 13.500h6L10 21l8-10.500h-6z", collect: "M4 9h16v11H4zM4 9l2.500-5h11L20 9M9.500 13h5",
  quests: "M6 3h12v18l-6-3.500L6 21zM9.500 8h5M9.500 11.500h5", planters: "M5 13h14l-2 8H7zM12 13V7M12 8c0-3 2-5 5-5 0 3-2 5-5 5zM12 10c0-2.500-2-4-4.500-4 0 2.500 2 4 4.500 4z",
  tools: "M14.500 5a4.500 4.500 0 0 0-5.800 5.800L3.500 16v4.500H8l5.200-5.200A4.500 4.500 0 0 0 19 9.500l-3 3-3.500-.900L11.600 8z",
  reports: "M4 20V10M10 20V4M16 20v-8M21 20H3", settings: "M4 7h10M18 7h2M4 17h2M10 17h10M16 4.500v5M8 14.500v5",
  right: "M9 6l6 6-6 6", back: "M15 6l-6 6 6 6", play: "M8 5l11 7-11 7z", pause: "M9 5v14M15 5v14",
  train: "M12 4l9 4.500-9 4.500-9-4.500zM6.500 10.500V16c2 2 9 2 11 0v-5.500M21 8.500V14", down: "M6 9l6 6 6-6", check: "M5 12.500l4.500 4.500L19 7.500", plus: "M12 5v14M5 12h14",
  lock: "M6 11h12v9H6zM8.500 11V8a3.500 3.500 0 0 1 7 0v3",
  gear: "M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM19.400 13.500l1.800 1.400-2 3.400-2.100-.8a7.500 7.500 0 0 1-2 1.200L14.700 21h-4l-.4-2.300a7.500 7.500 0 0 1-2-1.200l-2.100.8-2-3.400L6 13.500a7.500 7.500 0 0 1 0-3L4.200 9.100l2-3.400 2.100.8a7.500 7.500 0 0 1 2-1.200L10.700 3h4l.4 2.300a7.500 7.500 0 0 1 2 1.200l2.100-.8 2 3.400-1.800 1.400a7.500 7.500 0 0 1 0 3z",
  grip: "M9 6h.01M15 6h.01M9 12h.01M15 12h.01M9 18h.01M15 18h.01", edit: "M4 20h4L19 9l-4-4L4 16zM13 7l4 4", bin: "M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13", x: "M6 6l12 12M18 6L6 18", reset: "M4 12a8 8 0 1 0 2.500-5.800M4 4v5h5",
};
const icon = n => h("svg", { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 1.8, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" }, h("path", { d: ICONS[n] }));
const icoBtn = (n, label, onclick, disabled) => h("button.ico", { title: label, "aria-label": label, onclick, disabled }, icon(n));
const btn = (label, onclick, cls = "", attrs = {}) => h("button.btn", { class: cls, onclick, ...attrs }, label);

function toast(text, bad) {
  const t = h("div.toast", { class: bad ? "bad" : "" }, text);
  document.getElementById("toasts").append(t);
  setTimeout(() => t.remove(), bad ? 7000 : 2800);
}
/** Run an action, showing any problem as a toast. */
async function act(fn, done) {
  try { const v = await fn(); if (done) toast(done); return v; } catch (e) { toast(e.message, true); }
}
function ask(title, text, yes, { danger, input } = {}) {
  return new Promise(ok => {
    const box = input != null ? h("input.wide", { type: "text", value: input, "aria-label": title, maxlength: 40 }) : null;
    const d = h("dialog", { onclose: () => { d.remove(); ok(d.returnValue === "yes" ? (box ? box.value : true) : null); } },
      h("form", { method: "dialog" }, h("h2", {}, title), text && h("p.note", {}, text), box,
        h("div.acts", {}, h("button.btn", { type: "button", onclick: () => d.close("") }, "Cancel"), h("button.btn", { type: "submit", value: "yes", class: danger ? "danger" : "main" }, yes))));
    document.body.append(d); d.showModal(); box?.select();
  });
}

// formatting -----------------------------------------------------------------
function big(n) {
  if (n == null) return "–";
  for (const u of ["", "K", "M", "B", "T", "Qd", "Qn", "Sx"]) { if (Math.abs(n) < 1000) return u ? n.toFixed(2) + u : Math.round(n).toLocaleString(); n /= 1000; }
  return n.toFixed(2) + "Sp";
}
function dur(s) {
  s = Math.max(0, Math.round(s));
  const d = Math.floor(s / 86400), hr = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
  return d ? `${d}d ${hr}h` : hr ? `${hr}h ${String(m).padStart(2, "0")}m` : m ? `${m}m ${String(s % 60).padStart(2, "0")}s` : `${s}s`;
}
const every = s => s % 3600 === 0 ? `${s / 3600} hour${s === 3600 ? "" : "s"}` : `${Math.round(s / 60)} min`;

// settings ---------------------------------------------------------------------
const at = path => path.split(".").reduce((o, k) => o[k], S.config);
function put(path, v) {
  const k = path.split("."), last = k.pop();
  k.reduce((o, x) => o[x], S.config)[last] = v;
}
let saving = 0, overlap = false;
async function save(path, value, redraw) {
  const old = at(path);
  put(path, value);
  if (saving++) overlap = true;
  try { const v = await api("set", path, value); if (!overlap) put(path, v); } catch (e) { put(path, old); toast(e.message, true); redraw = true; }
  if (!--saving && overlap) { overlap = false; S.config = (await api("boot")).config; redraw = true; }  // several changes at once: take what was stored
  if (path.startsWith("appearance.")) dress();
  if (redraw) draw();
  refreshNav();
  return at(path);
}
const limit = path => { for (const [re, lo, hi] of S.limits) if (re.test(path)) return [lo, hi]; return [0, 100]; };

/** A small question mark that explains something when you point at it. */
function help(text) {
  let tip = null;
  const hide = () => { tip?.remove(); tip = null; };
  const show = e => {
    if (tip) return;
    const r = e.currentTarget.getBoundingClientRect();
    tip = h("div.helptip", { role: "tooltip" }, text);
    document.body.append(tip);
    tip.style.left = `${Math.max(8, Math.min(innerWidth - tip.offsetWidth - 8, r.left + r.width / 2 - tip.offsetWidth / 2))}px`;
    tip.style.top = `${r.top - tip.offsetHeight - 7 > 4 ? r.top - tip.offsetHeight - 7 : r.bottom + 7}px`;
  };
  return h("button.help", { "aria-label": `Help: ${text}`, onpointerenter: show, onpointerleave: hide, onfocus: show, onblur: hide, onclick: e => { e.preventDefault(); e.stopPropagation(); } }, "?");
}
/** A card that shows more about something while you point at it, or when it has the focus. fill() gives what is on it. */
function hover(el, fill) {
  let tip = null;
  const hide = () => { tip?.remove(); tip = null; removeEventListener("wheel", hide); };
  const show = () => { if (tip) return; const r = el.getBoundingClientRect(); tip = h("div.helptip.hovercard", { role: "tooltip" }, fill()); (el.closest("dialog") || document.body).append(tip); addEventListener("wheel", hide, { passive: true });
    tip.style.left = `${Math.max(8, Math.min(innerWidth - tip.offsetWidth - 8, r.left))}px`; tip.style.top = `${r.bottom + tip.offsetHeight + 10 < innerHeight ? r.bottom + 6 : Math.max(4, r.top - tip.offsetHeight - 6)}px`; };
  const out = new MutationObserver(() => { if (tip && !el.isConnected) hide(); }); out.observe(document.body, { childList: true, subtree: true });
  el.addEventListener("pointerenter", show); el.addEventListener("pointerleave", hide); el.addEventListener("focus", show); el.addEventListener("blur", hide);
  return el;
}
const named = (label, opt) => opt.help ? [label, help(opt.help)] : label;

/** A settings line: label and hint on the left, control on the right. */
const row = (label, hint, ...ctl) => h("div.row", {}, h("div.txt", {}, h("b", {}, label), hint && h("span", {}, hint)), h("div.ctl", {}, ctl));
const sw = (path, label, redraw) => h("input.sw", { type: "checkbox", role: "switch", "aria-label": label, "data-key": path, checked: at(path), onchange: e => save(path, e.target.checked, redraw) });
const toggle = (path, label, opt = {}) => row(named(label, opt), opt.hint, sw(path, label, opt.redraw));

/** Minus, value, plus. */
function numInput(path, label, { step = 1, redraw } = {}) {
  const [lo, hi] = limit(path);
  const go = async v => { box.value = await save(path, Math.max(lo, Math.min(hi, Math.round(v / step) * step)), redraw); };
  const box = h("input", { type: "number", min: lo, max: hi, step: "any", value: at(path), "aria-label": label, "data-key": path, onchange: async e => { e.target.value = await save(path, +e.target.value || 0, redraw); } });
  return h("div.step", {}, h("button", { "aria-label": `Less ${label}`, onclick: () => go(at(path) - step) }, "−"), box, h("button", { "aria-label": `More ${label}`, onclick: () => go(at(path) + step) }, "+"));
}
const number = (path, label, unit, opt = {}) => row(named(label, opt), opt.hint, numInput(path, label, opt), unit && h("span.unit", {}, unit));

function range(path, label, { step = 1, show, redraw, onlive, bare } = {}) {
  const [lo, hi] = limit(path);
  const fmt = show || (v => v);
  const out = h("span.val", {}, fmt(at(path)));
  const paint = el => el.style.setProperty("--p", `${(el.value - lo) / (hi - lo) * 100}%`);
  const el = h("input", { type: "range", min: lo, max: hi, step, "aria-label": label, "data-key": path,
    oninput: e => { paint(e.target); out.textContent = fmt(+e.target.value); if (onlive) { put(path, +e.target.value); onlive(); } },
    onchange: e => save(path, +e.target.value, redraw) });
  el.value = at(path); paint(el);
  return bare ? el : [el, out];
}
const slider = (path, label, opt = {}) => row(named(label, opt), opt.hint, range(path, label, opt));

/** A drop-down that belongs to its button. list: values, [value, text] pairs or { v, t, pic, group, note }. pic(value) draws a picture. */
function picker(label, list, value, onpick, { pic, key, place = "Choose", cls = "", redraw } = {}) {
  const items = list.map(o => Array.isArray(o) ? { v: o[0], t: o[1] } : typeof o === "object" ? o : { v: o, t: o }), draw_ = o => o.pic?.() ?? pic?.(o.v);
  const face = h("span.face"), b = h("button.pick", { class: cls, "aria-haspopup": "listbox", "aria-expanded": "false", "aria-label": label, "data-key": key }, face, chevDown());
  const paint = () => { const o = items.find(o => o.v === value); face.replaceChildren(...(o ? [draw_(o), h("span", {}, o.t)].filter(Boolean) : [h("span.place", {}, place)])); };
  let menu = null, on = -1, typed = "", typedAt = 0;
  const close = focus => { if (!menu) return; menu.remove(); menu = null; b.setAttribute("aria-expanded", "false"); b.classList.remove("shown", "above"); removeEventListener("pointerdown", away, true); removeEventListener("resize", shut); document.getElementById("main").removeEventListener("scroll", shut); if (focus) b.focus({ preventScroll: true }); };
  const shut = () => close(), away = e => { if (!menu.contains(e.target) && !b.contains(e.target)) close(); };
  const mark = i => { on = Math.max(0, Math.min(items.length - 1, i)); [...menu.querySelectorAll("[role=option]")].forEach((el, n) => { el.classList.toggle("on", n === on); if (n === on) { el.scrollIntoView({ block: "nearest" }); menu.setAttribute("aria-activedescendant", el.id); } }); };
  const take = async i => { const o = items[i]; close(true); if (!o || o.v === value && !redraw) return; const v = await onpick(o.v); value = v === undefined ? o.v : v; if (b.isConnected) paint(); };
  const open = () => {
    let group = null;
    const id = "opt" + Math.random().toString(36).slice(2, 7), r = b.getBoundingClientRect();
    menu = h("div.menu", { role: "listbox", "aria-label": label, tabindex: -1 }, items.map((o, i) => [o.group !== group && (group = o.group) && h("div.grp", {}, o.gpic?.(), o.group),
      h("div.opt", { role: "option", id: id + i, "aria-selected": String(o.v === value), onpointermove: () => on !== i && mark(i), onclick: () => take(i) }, draw_(o), h("span", {}, o.t, o.note && h("small", {}, o.note)), o.v === value && icon("check"))]));
    menu.style.minWidth = `${r.width}px`;
    document.body.append(menu);
    const below = innerHeight - r.bottom - 10, up = below < Math.min(menu.scrollHeight, 240) && r.top > below;
    menu.style.maxHeight = `${Math.min(340, up ? r.top - 10 : below)}px`;
    menu.style.left = `${Math.max(6, Math.min(r.left, innerWidth - menu.offsetWidth - 6))}px`;
    menu.style.top = `${up ? r.top - menu.offsetHeight + 1.5 : r.bottom - 1.5}px`;
    b.classList.add("shown"); if (up) { b.classList.add("above"); menu.classList.add("above"); }
    if (menu.offsetWidth > r.width + 1) menu.classList.add("wider");
    b.setAttribute("aria-expanded", "true");
    addEventListener("pointerdown", away, true); addEventListener("resize", shut); document.getElementById("main").addEventListener("scroll", shut);
    menu.focus({ preventScroll: true }); mark(Math.max(0, items.findIndex(o => o.v === value)));
    menu.onkeydown = e => {
      const go = { ArrowDown: on + 1, ArrowUp: on - 1, Home: 0, End: items.length - 1, PageDown: on + 8, PageUp: on - 8 }[e.key];
      if (go !== undefined) mark(go); else if (e.key === "Enter" || e.key === " ") take(on); else if (e.key === "Escape") close(true); else if (e.key === "Tab") return close(true);
      else if (e.key.length === 1) { typed = Date.now() - typedAt < 700 ? typed + e.key.toLowerCase() : e.key.toLowerCase(); typedAt = Date.now(); const n = items.findIndex(o => o.t.toLowerCase().startsWith(typed)); if (n >= 0) mark(n); } else return;
      e.preventDefault(); e.stopPropagation();
    };
  };
  b.addEventListener("click", () => menu ? close() : open());
  b.addEventListener("keydown", e => { if (!menu && (e.key === "ArrowDown" || e.key === "ArrowUp")) { e.preventDefault(); open(); } });
  paint();
  return b;
}
const chevDown = () => { const i = icon("down"); i.setAttribute("class", "tick"); return i; };
const pickBox = (path, label, list, redraw, opt = {}) => picker(label, list, at(path), v => save(path, v, redraw), { key: path, ...opt });
const choose = (path, label, list, opt = {}) => row(named(label, opt), opt.hint, pickBox(path, label, list, opt.redraw, opt));

/** Rows you can drag into another order by their six dots. render(item, i) gives the row's contents. */
function sortable(items, render, onorder, cls = "") {
  const box = h("div.sort", { class: cls, role: "list" });
  const shift = (a, b) => { if (b < 0 || b >= items.length || a === b) return; const l = [...items]; l.splice(b, 0, l.splice(a, 1)[0]); onorder(l, a, b); };
  items.forEach((it, i) => {
    const grip = h("button.grip", { title: "Drag to move", "aria-label": `Move ${typeof it === "string" ? it : "item " + (i + 1)}. Use the arrow keys.`, "data-key": "grip" + (typeof it === "string" ? it : i), onkeydown: e => { const d = { ArrowUp: -1, ArrowDown: 1 }[e.key]; if (d) { e.preventDefault(); shift(i, i + d); } } }, icon("grip"));
    const el = h("div.item", { role: "listitem" }, items.length > 1 && grip, render(it, i));
    grip.onpointerdown = e => {
      if (e.button) return;
      e.preventDefault(); grip.setPointerCapture(e.pointerId);
      const all = [...box.children], tops = all.map(x => x.offsetTop), tall = el.offsetHeight + (tops[1] - tops[0] - all[0].offsetHeight || 0), y0 = e.clientY, main = document.getElementById("main"), s0 = main.scrollTop;
      let to = i; el.classList.add("held"); box.classList.add("moving");
      const move = ev => {
        const r = main.getBoundingClientRect(); if (ev.clientY > r.bottom - 30) main.scrollTop += 8; else if (ev.clientY < r.top + 30) main.scrollTop -= 8;
        const dy = ev.clientY - y0 + main.scrollTop - s0, mid = tops[i] + el.offsetHeight / 2 + dy;
        el.style.transform = `translateY(${dy}px)`;
        to = all.reduce((n, x, k) => k < i && mid < tops[k] + x.offsetHeight / 2 ? Math.min(n, k) : k > i && mid > tops[k] + x.offsetHeight / 2 ? Math.max(n, k) : n, i);
        all.forEach((x, k) => { if (k !== i) x.style.transform = k > i && k <= to ? `translateY(${-tall}px)` : k < i && k >= to ? `translateY(${tall}px)` : ""; });
      };
      const up = () => { grip.removeEventListener("pointermove", move); el.classList.remove("held"); box.classList.remove("moving"); all.forEach(x => { x.style.transform = ""; }); shift(i, to); };
      grip.addEventListener("pointermove", move); grip.addEventListener("pointerup", up, { once: true }); grip.addEventListener("pointercancel", up, { once: true });
    };
    box.append(el);
  });
  return box;
}

const segBox = (path, label, list, redraw = true) => h("div.seg", { role: "group", "aria-label": label },
  list.map(([v, t]) => h("button", { "aria-pressed": String(at(path) === v), "data-key": path + v, onclick: () => save(path, v, redraw) }, t)));
const segment = (path, label, list, opt = {}) => row(named(label, opt), opt.hint, segBox(path, label, list, opt.redraw));
const textBox = (path, label, { type = "text", place = "", redraw } = {}) => h("input.wide", { type, placeholder: place, value: at(path), "aria-label": label, "data-key": path, autocomplete: "off", spellcheck: "false", onchange: e => save(path, e.target.value, redraw) });

const dot = field => art("field" + field);
/** Toggle chips over {name: bool} at a path, with all / none buttons. */
function chips(path, names, label = n => n, deco = () => null, all_ = names.length > 3) {
  const box = h("div.chips", { role: "group" });
  const all = on => save(path, { ...at(path), ...Object.fromEntries(names.map(n => [n, on])) }, true);
  box.append(...names.map(n => h("button.chip", { "aria-pressed": String(at(path)[n]), "data-key": path + n, onclick: async e => {
    const b = e.currentTarget, v = await save(`${path}.${n}`, !at(path)[n]); b.setAttribute("aria-pressed", String(v)); } }, deco(n), label(n))));
  if (all_) box.append(btn("All", () => all(true), "bare"), btn("None", () => all(false), "bare"));
  return box;
}
const fieldChips = (path, names) => chips(path, names || Object.keys(S.data.fields), n => n, dot);
const card = (...body) => h("section.card", {}, body);
const chev = () => { const i = icon("right"); i.setAttribute("class", "chev"); return i; };

/** Options most people never need. */
function more(key, body, label = "More options") {
  const open = !!S.open[key];
  return h("div.more", { class: open ? "on" : "" }, h("button", { "aria-expanded": String(open), "data-key": "more" + key, onclick: () => { S.open[key] = !open; draw(); } }, chev(), label), open && body());
}

/** Keep part of the page current: fn(status) runs on every status update. */
function live(el, fn) { const run = s => fn(s, el); S.live.push(run); if (S.status) run(S.status); return el; }

// drawing -------------------------------------------------------------------------
function draw(toTop) {
  const main = document.getElementById("main"), y = toTop ? 0 : main.scrollTop, key = document.activeElement?.dataset?.key;
  S.live = [];
  document.body.classList.toggle("full", !!PAGES[S.page][3]);
  document.querySelectorAll("body > .menu, body > .helptip").forEach(x => x.remove());
  const [name, all, extra, leave] = PAGES[S.page], tabs = all.filter(t => !t[3] || t[3]()), tab = tabs.find(t => t[0] === S.sub) || tabs[0];
  main.replaceChildren(!S.config.general.setup_done ? setup() : h("div.wrap", {}, h("div.head", {}, leave && icoBtn("back", "Back", leave), h("h1", {}, name), extra?.()),
    tabs.length > 1 && h("div.tabs", { role: "tablist" }, tabs.map(([id, label]) => h("button", { role: "tab", "aria-selected": String(id === tab[0]), "data-key": "tab" + id, onclick: () => go(S.page, id) }, label))), tab[2]()));
  main.scrollTop = y;
  if (key) main.querySelector(`[data-key="${CSS.escape(key)}"]`)?.focus({ preventScroll: true });
}
function dress() {
  const a = S.config.appearance, d = document.documentElement.dataset;
  d.theme = a.theme === "system" ? (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark") : a.theme;
  d.accent = a.accent; d.motion = a.motion ? "on" : "off";
}
