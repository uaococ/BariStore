"use strict";
/** Every press is felt (owner, 1.3.4-alpha.3): what can be tapped sinks while held and springs back when let go,
 *  a quick tap too (:active lasts as long as the finger, too short to see on a tap); a press that turns into a
 *  scroll lets go at once. */
const PRESSABLE = ".btn, .get, .circ, .li.tap, .lock, .choice, .seg button, .chiprow button, .menu button, .dropmenu button, .alert .acts button, "
  + ".back, .lclink, .textbtn, select.pick, .acct, #side .it, "
  + ".desc .morebtn, .switch, #tabs button, #exit .half";
let pressed = null;
function letGo(now) {
  const p = pressed;
  if (!p) return;
  pressed = null;
  setTimeout(() => p.el.classList.remove("press"), now ? 0 : Math.max(0, 120 - (performance.now() - p.at)));
}
document.addEventListener("pointerdown", (e) => {
  const el = e.target.closest?.(PRESSABLE);
  letGo(true);
  if (!el || el.disabled || el.querySelector?.("input:disabled")) return;
  pressed = { el, x: e.clientX, y: e.clientY, at: performance.now() };
  el.classList.add("press");
}, { passive: true });
document.addEventListener("pointermove", (e) => {
  if (pressed && Math.hypot(e.clientX - pressed.x, e.clientY - pressed.y) > 10) letGo(true);
}, { passive: true });
document.addEventListener("pointerup", () => letGo(), { passive: true });
document.addEventListener("pointercancel", () => letGo(true), { passive: true });
/** A tap the device feels, where WebKit gives its switch one (iOS 18): the hidden switch is toggled by the page.
 *  Untested on device in a-Shell's web view; nothing happens where it has none. */
function haptic() { try { $("#haptic").click(); } catch (e) {} }

const T = location.pathname.replace(/\/$/, "");
/** Diagnosis for the delete freeze (1.7.1.9, ucoooa, 2026-12-27): every
 *  step of a danger confirmation is sent to BariStore's log as it happens
 *  (`diag:` lines in `baristore log`), fire and forget -- never waited for,
 *  never able to throw into the tap. The last line before a freeze names
 *  the step it froze in; the snapshots after ask() say whether the sheet
 *  was drawn, where, and whether it could be seen. No names or text of
 *  the user's go in a line, only step codes, shapes and sizes. */
let diagSeq = 0;
function diag(step, detail) {
  try {
    const body = JSON.stringify({ seq: ++diagSeq, at: Math.round(performance.now()), step, detail: detail || {} });
    if (!(navigator.sendBeacon && navigator.sendBeacon(T + "/api/diag", new Blob([body], { type: "application/json" }))))
      fetch(T + "/api/diag", { method: "POST", headers: { "Content-Type": "application/json" },
        body, keepalive: true, cache: "no-store" }).catch(() => {});
  } catch (e) {}
}
addEventListener("error", (e) => diag("window-error", { msg: String(e.message || "").slice(0, 160),
  src: String(e.filename || "").split("/").pop(), line: e.lineno || 0 }));
addEventListener("unhandledrejection", (e) => diag("unhandled-rejection",
  { msg: String(e.reason?.message || e.reason || "").slice(0, 160) }));
diag("page-core", { w: innerWidth, h: innerHeight, dpr: devicePixelRatio });
let S = null, C = { apps: [], sources: [], refreshing: false };
/** The app BariStore runs in, as the device names it (Files, Settings, Shortcuts): a-Shell or a-Shell mini. */
let APP = "a-Shell";
/** What to do when BariStore stopped (HTML). */
const startAgain = () => t("Type <b>baristore</b> in {0}, or tap the BariStore Shortcut.", APP);
const notAnswering = () => t("BariStore does not answer.") + " " + startAgain().replace(/<\/?b>/g, "");
/** An element by its selector: in the page shown first (each page is a layer of its own, `nav.js`; one page's ids
 *  may be in a page under it too), else anywhere. */
let scope = null;
const $ = (s) => scope?.querySelector(s) || document.querySelector(s);
/** Reduce Motion: what moves by script (the Shortcuts' cards, a scroll) moves at once. */
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
/** A version, escaped, read left to right. */
const ver = (v) => `<bdi dir="ltr">${esc(v)}</bdi>`;
/** A certificate's name as shown: Apple's kind prefix ("iPhone Distribution: ") says nothing
 *  the page has not, so only the name and team show (owner, 2026-12-23). */
const certName = (name) => String(name || "").replace(
  /^(?:iPhone|Apple|iOS|Mac|Developer ID|3rd Party Mac Developer)(?: (?:Distribution|Development|Developer|Application|Installer))?:\s*/, "");
/** A source's text as it reads: its Markdown marks taken off (headings, bold, code, links), list items as bullets;
 *  `drop`: a first line that only repeats it (the version heading of release notes). */
function plain(text, drop) {
  const out = String(text || "").replace(/^#{1,6}\s+/gm, "").replace(/(\*\*|__)(.+?)\1/g, "$2").replace(/`([^`\n]+)`/g, "$1")
    .replace(/!?\[([^\]\n]*)\]\([^)\s]+\)/g, "$1").replace(/^\s*[-*+]\s+/gm, "• ").replace(/\n{3,}/g, "\n\n").trim();
  const first = out.split("\n", 1)[0].trim().replace(/^v/i, "");
  return drop && first === drop ? out.slice(out.indexOf("\n") + 1).trim() : out;
}

/** fetch with a deadline: a server that hangs must not leave the page waiting forever. */
async function timed(url, init, ms) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  try { return await fetch(url, { cache: "no-store", ...init, signal: ctl.signal }); }
  finally { clearTimeout(timer); }
}
async function api(path, ms = 5000) { const r = await timed(T + path, {}, ms); return r.json(); }
/** One of BariStore's actions; the state asked again after it, unless `after` is false (what changes no state). `ms`:
 *  how long its answer is waited for. */
const DIAG_ACTIONS = new Set(["delete", "clear_ipas", "clear_cache", "clear_offline",
  "certificate_remove", "source_remove", "script_remove", "remove_pairing"]);
async function act(action, extra = {}, after = true, ms = 120000) {
  if (!(ms > 0)) ms = 120000;
  if (DIAG_ACTIONS.has(action)) diag("act-start", { action });
  try {
    // Some answers wait for the device or Apple (connection check, App IDs).
    const r = await timed(T + "/api/action", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, ...extra }) }, ms);
    const j = await r.json();
    if (DIAG_ACTIONS.has(action)) diag("act-answer", { action, ok: !!j.ok });
    if (after) await poll();
    return j;
  } catch (e) {
    if (DIAG_ACTIONS.has(action)) diag("act-error", { action, msg: String(e?.message || e).slice(0, 120) });
    if (after) poll();
    return { ok: false, message: notAnswering() };
  }
}
/** An action whose refusal (BariStore busy, not answering) is shown at the top; the answer comes back.
 *  `label`: a capsule with these words from the tap itself, until BariStore's own task shows or the
 *  answer is in -- a tap that closes its sheet and then shows nothing until the next poll reads as a
 *  frozen page (ucoooa, 2026-12-27: Delete and Clear stored IPAs). Such an action is only ever
 *  answered "started" or refused, so it is not waited for two minutes either (`ms`). */
async function actShown(action, extra, after, ms, label) {
  if (label) showAsked(label);
  try {
    const r = await act(action, extra, after, ms);
    if (!r.ok) toast(r.message, true);
    return r;
  } finally {
    if (label) clearAsked(label);
  }
}
/** A word at the top: `bad` for what went wrong. Text only, no button in it
 *  (ucoooa, 2026-12-26: the failure toast's Try again is gone). */
function toast(msg, bad) {
  haptic();
  document.querySelectorAll(".toast").forEach((el) => el.remove());
  const el = document.createElement("div");
  el.className = bad ? "toast bad" : "toast";
  el.setAttribute("role", bad ? "alert" : "status");
  el.innerHTML = `<span class="tmsg"></span>`;
  // No sentence-ending punctuation in a toast (owner, 2026-12-24): strip it
  // here so every message, the backend's included, comes out clean.
  el.querySelector(".tmsg").textContent = tr(String(msg ?? "")).replace(/<\/?bdi[^>]*>/g, "")
    .replace(/[。.．!！?？]+$/, "");
  document.body.appendChild(el);
  const stay = bad ? 4500 : el.querySelector(".tmsg").textContent.length > 60 ? 5000 : 2800;
  setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 300); }, stay);
}

// ---------------------------------------------------------------- icons (line icons, drawn here)
const P = {
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.6-3.6"/>',
  ipa: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M12 11v6M9 14h6"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
  layers: '<path d="M12 4.5l9 5-9 5-9-5z"/><path d="M3 14.5l9 5 9-5"/>',
  star: '<path d="M12 3.85l2.6 5.6 6.1.6-4.6 4.1 1.3 6-5.4-3.1-5.4 3.1 1.3-6-4.6-4.1 6.1-.6z"/>',
  grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/>',
  refresh: '<path d="M20 11.78A8 8 0 1 1 17.6 6.28"/><path d="M20 4.28v5h-5"/>',
  right: '<path d="M8.5 6l7 6-7 6"/>', left: '<path d="M15 5l-7 7 7 7"/>', down: '<path d="M6 8.5l6 7 6-7"/>',
  bolt: '<path d="M13 2.5L4.5 14H11l-1 7.5L19.5 10H13z"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  sliders: '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
  moon: '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
  cmd: '<path d="M9 6a3 3 0 1 0-3 3h12a3 3 0 1 0-3-3v12a3 3 0 1 0 3-3H6a3 3 0 1 0 3 3z"/>',
  update: '<circle cx="12" cy="12" r="9"/><path d="M12 7v9M8 12.5l4 4 4-4"/>',
  box: '<rect x="3" y="4" width="18" height="5" rx="1.5"/><path d="M5 9v9a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V9M10 13h4"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  terminal: '<rect x="3" y="4.5" width="18" height="15" rx="2.5"/><path d="M7 9.5l3 2.5-3 2.5M12.5 15h4.5"/>',
  cert: '<circle cx="12" cy="8.5" r="5"/><path d="M9 13L8 20.5l4-2 4 2-1-7.5"/>',
  code: '<path d="M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14"/>',
  phone: '<rect x="6.5" y="2.5" width="11" height="19" rx="3"/><path d="M11 18.5h2"/>',
  film: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M7.5 4v16M16.5 4v16M3 9h4.5M3 15h4.5M16.5 9H21M16.5 15H21"/>',
  bag: '<path d="M5 7.5h14l-1 12H6z"/><path d="M9 7.5a3 3 0 0 1 6 0"/>',
  watch: '<rect x="7" y="6.5" width="10" height="11" rx="3.5"/><path d="M9.5 6.5L10 2.5h4l.5 4M9.5 17.5l.5 4h4l.5-4M12 9.5V12l1.8 1.2"/>',
  idc: '<rect x="3" y="5" width="18" height="14" rx="3"/><circle cx="9" cy="11" r="2"/><path d="M6 16a3 3 0 0 1 6 0M15 10h3M15 13h3"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2.5"/><path d="M9.5 2.5v3.5M14.5 2.5v3.5M9.5 18v3.5M14.5 18v3.5M2.5 9.5H6M2.5 14.5H6M18 9.5h3.5M18 14.5h3.5"/>',
  puzzle: '<path d="M10 6.25a2 2 0 0 1 4 0V7.75h4v4h-1.5a2 2 0 0 0 0 4H18v4h-4v-1.5a2 2 0 0 0-4 0V19.75H6v-4h1.5a2 2 0 0 0 0-4H6V7.75h4z"/>',
  share: '<path d="M12 3v12M8 7l4-4 4 4"/><path d="M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7"/>',
  wifi: '<path d="M2.5 8.61a14 14 0 0 1 19 0M5.5 12.11a9.5 9.5 0 0 1 13 0M8.8 15.61a5 5 0 0 1 6.4 0"/><path d="M12 19.11h.01"/>',
  shield: '<path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z"/>',
  warn: '<path d="M12 3.75l9.5 16.5h-19z"/><path d="M12 10.25v4.5M12 17.75h.01"/>',
  server: '<rect x="3.5" y="4" width="17" height="7" rx="2"/><rect x="3.5" y="13" width="17" height="7" rx="2"/><path d="M7.5 7.5h.01M7.5 16.5h.01"/>',
  person: '<circle cx="12" cy="7.5" r="4"/><path d="M4 20.5a8 8 0 0 1 16 0"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  grip: '<path d="M5 8h14M5 12h14M5 16h14"/>',
  loop: '<path d="M20.5 12a8.5 8.5 0 1 1-2.5-6"/><path d="M20.8 2.8v4.7h-4.7"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.01a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>',
};
const ic = (n, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${P[n] || ""}</svg>`;
const chev = () => ic("right", "chev");
/** A bare black line icon, no square behind it (owner, 2026-12-24: every
 *  page's row icons this one way, no colours; the shapes are the icons' own). */
const sq = (name) => `<span class="sq sq-${name}">${ic(name)}</span>`;

// ---------------------------------------------------------------- helpers
function applyTheme() {
  const theme = S?.settings?.theme || "system";
  const r = document.documentElement;
  if (theme === "system") r.removeAttribute("data-theme");
  else r.setAttribute("data-theme", theme);
  if (S?.settings?.oled) r.setAttribute("data-oled", ""); else r.removeAttribute("data-oled");
  // For the next load's first frame (index.html).
  try { localStorage.setItem("look", JSON.stringify({ theme, oled: !!S?.settings?.oled })); } catch (e) {}
}
/** A picture's address at BariStore, fitted into 120 px, or 360 px when `big` (icons drawn 64 px and more: 120
 *  enlarged was blurry). */
function iconUrl(u, big) { return u ? "icon?" + (big ? "s=360&" : "") + "u=" + encodeURIComponent(u) : ""; }
/** An app's icon (`size`: i20, i30, i44, i64, i120, i140; 56 px without). Its first letter until its picture comes. */
function iconHtml(app, size = "") {
  const letter = esc((app.name || "?").trim().charAt(0).toUpperCase());
  const img = iconUrl(app.icon || app.icon_url, ["i64", "i72", "i120", "i140"].includes(size));
  const has = img && !picFailed(img);
  return `<div class="icon ${size}${has && !shownPics.has(img) ? " loading" : ""}">${letter}${has ? pic(img) : ""}</div>`;
}
/** An image the loader fills in once it comes near the screen. One shown
 *  before is drawn shown (no spinner, no fade): it comes from the browser's cache. */
function pic(url) {
  return `<img class="fade${shownPics.has(url) ? " ok" : ""}" data-src="${esc(url)}" alt="" decoding="async">`;
}
/** A few pictures at a time, those near the screen first: BariStore makes each one ready on the device, and
 *  dozens at once only made every one of them slow. */
const picLane = { max: 8, busy: 0, queue: [] };
const picObserver = new IntersectionObserver((entries) => {
  for (const e of entries) if (e.isIntersecting) { picObserver.unobserve(e.target); picLane.queue.push(e.target); }
  pumpPics();
}, { rootMargin: "300px 300px" });
/** Pictures shown once already come straight from the browser's cache at the next redraw. One that failed is not
 *  asked for again for two minutes (BariStore waits longer itself): every redraw asked for it again. */
const shownPics = new Set(), failedPics = new Map();
const picFailed = (url) => Date.now() - (failedPics.get(url) || 0) < 120000;
function pumpPics() {
  while (picLane.busy < picLane.max && picLane.queue.length) {
    const img = picLane.queue.shift();
    if (!img.isConnected) continue;
    picLane.busy++;
    loadPic(img, () => { picLane.busy--; pumpPics(); });
  }
}
/** Loads one picture into its box; `then` once it is there or failed. One that never answers is let go after 30 s;
 *  that wait ends when it answers (it kept the picture, and the view it was in, 30 s after the view was left). */
function loadPic(img, then) {
  let finished = false, wait = 0;
  const done = (ok) => {
    if (finished) return;
    finished = true;
    clearTimeout(wait);
    const box = img.parentNode;
    if (box) box.classList.remove("loading");
    if (ok) { img.classList.add("ok"); shownPics.add(img.dataset.src); shrinkPic(img); }
    else {
      failedPics.set(img.dataset.src, Date.now());
      img.remove();
    }
    if (then) then();
  };
  img.onload = () => done(true);
  img.onerror = () => done(false);
  wait = setTimeout(() => done(img.complete && img.naturalWidth > 0), 30000);
  img.src = img.dataset.src;
}
/** A picture BariStore served bigger than it asked for (a-Shell mini has no Pillow to shrink it): drawn smaller
 *  here, shown so, and given back to BariStore to keep in its place. A source's 1024 px icons, each
 *  megabytes once decoded, filled the web view's memory as a big source was looked through. */
function shrinkPic(img) {
  const query = img.dataset.src.split("?")[1] || "", size = +(new URLSearchParams(query).get("s") || 120);
  const w = img.naturalWidth, h = img.naturalHeight, k = size / Math.max(w, h);
  if (!(k < 1) || img.src.startsWith("blob:")) return;
  const c = document.createElement("canvas");
  c.width = Math.max(1, Math.round(w * k)); c.height = Math.max(1, Math.round(h * k));
  try { c.getContext("2d").drawImage(img, 0, 0, c.width, c.height); } catch (e) { return; }
  c.toBlob((blob) => {
    if (!blob) return;
    const small = URL.createObjectURL(blob);
    img.addEventListener("load", () => URL.revokeObjectURL(small), { once: true });
    img.src = small;
    fetch(T + "/api/picture?" + query, { method: "POST", body: blob }).catch(() => {});
  }, size <= 360 ? "image/png" : "image/jpeg", 0.8);
}
/** Hands the new pictures in `root` to the loader, and watches the "more" rows of long lists. */
function hydrate(root) {
  root.querySelectorAll("img[data-src]:not([data-seen])").forEach((i) => {
    i.dataset.seen = "1";
    if (shownPics.has(i.dataset.src)) loadPic(i); else picObserver.observe(i);
  });
  root.querySelectorAll(".more").forEach((more) => moreObserver.observe(more));
}
/** Draws `html` into `el` by changing only what differs (owner, 1.3.4-alpha.3: a tap brought every icon back, as
 *  innerHTML made every node again). A node that stays keeps its picture, its scroll and its focus, and a switch, a
 *  choice or a button goes to its new look with its transition. Nodes are matched in order and by tag, and by id,
 *  data-key or an image's data-src where they have one; a picture with the same source is left as it is. */
function morph(el, html) {
  const tpl = document.createElement("template");
  tpl.innerHTML = html;
  morphChildren(el, tpl.content);
  drawn.set(el, html);
  hydrate(el);
}
/** The HTML each view was last drawn from: the same again changes nothing. */
const drawn = new WeakMap();
const keyOf = (n) => n.nodeType !== 1 ? "" : n.id || n.getAttribute("data-key") || (n.tagName === "IMG" ? n.getAttribute("data-src") || "" : "");
function morphChildren(from, to) {
  let a = from.firstChild;
  for (let b = to.firstChild; b;) {
    const next = b.nextSibling, key = keyOf(b);
    let match = a && a.nodeType === b.nodeType && a.nodeName === b.nodeName && keyOf(a) === key ? a : null;
    if (!match && key) {
      for (let c = a?.nextSibling; c && !match; c = c.nextSibling) if (c.nodeName === b.nodeName && keyOf(c) === key) match = c;
      if (match) from.insertBefore(match, a);
    }
    if (match) { morphNode(match, b); a = match.nextSibling; }
    else from.insertBefore(b, a);
    b = next;
  }
  while (a) { const n = a.nextSibling; a.remove(); a = n; }
}
function morphNode(a, b) {
  if (a.nodeType !== 1) { if (a.nodeValue !== b.nodeValue) a.nodeValue = b.nodeValue; return; }
  if (a.tagName === "IMG") return;
  const was = a.tagName === "TEXTAREA" ? a.defaultValue : a.getAttribute("value");
  for (const { name, value } of b.attributes) {
    const v = name === "class" && a.classList.contains("press") ? value + " press" : value;   // held: it stays down
    if (a.getAttribute(name) !== v) a.setAttribute(name, v);
  }
  for (const { name } of [...a.attributes]) if (!b.hasAttribute(name)) a.removeAttribute(name);
  morphChildren(a, b);
  // What a tap or typing changed lives in properties. A switch or a choice follows the new page; a field keeps
  // what was typed in it unless the page gives it another value (never while it is typed in).
  if (a.tagName === "INPUT" && (a.type === "checkbox" || a.type === "radio")) a.checked = b.hasAttribute("checked");
  else if (a.tagName === "INPUT" || a.tagName === "TEXTAREA") {
    const now = a.tagName === "TEXTAREA" ? b.defaultValue : b.getAttribute("value");
    if (now !== was && a !== document.activeElement) a.value = b.value;
  } else if (a.tagName === "OPTION") a.selected = b.hasAttribute("selected");
}

// ---------------------------------------------------------------- languages
/** The page speaks Simplified Chinese only (owner, 2026-12-23; the other
 *  catalogs went 2026-12-24). Its catalog, lang/zh.json, maps the English text to its translation: what it
 *  lacks stays English. `t` for the page's own text ({0}, {1}… stand for what is put in); `tr` for what BariStore
 *  says (messages, task steps, errors), which comes in English: a key with {0}… matches any text in its place, and a
 *  message made of several sentences is translated a sentence at a time. No language row: the device's language
 *  and any old setting are ignored. */
let LANG = {}, LANG_LOADED = false, LANG_PATTERNS = [];
/** Loads the Simplified Chinese catalog and draws the page again. */
let languageRequest = 0, retryLanguage = 0;
async function loadLanguage(attempt = 0) {
  const request = ++languageRequest;
  clearTimeout(retryLanguage);
  if (LANG_LOADED) return;
  let catalog;
  try {
    const response = await timed(T + "/lang/zh.json", {}, 10000);
    if (!response.ok) throw new Error("language");
    catalog = await response.json();
    if (!catalog || typeof catalog.Done !== "string") throw new Error("language");
  }
  catch (e) {
    if (request === languageRequest && attempt < 3)
      retryLanguage = setTimeout(() => loadLanguage(attempt + 1), 600 * 2 ** attempt);
    return;
  }
  if (request !== languageRequest) return;
  applyLanguage(catalog);
  if (S) render();
}
function applyLanguage(catalog) {
  translations.clear();
  LANG = catalog; LANG_LOADED = true;
  LANG_PATTERNS = Object.keys(catalog).filter((k) => /\{\d\}/.test(k)).map((k) => {
    const order = [];
    const re = k.split(/(\{\d\})/).map((part) => {
      const m = /^\{(\d)\}$/.exec(part);
      if (m) { order.push(+m[1]); return "([\\s\\S]+?)"; }
      return part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }).join("");
    return { re: new RegExp("^" + re + "$"), order, key: k, fixed: k.replace(/\{\d\}/g, "").length };
  }).sort((a, b) => b.fixed - a.fixed);    // the most particular first
  document.documentElement.lang = "zh-Hans";
  document.documentElement.dir = "ltr";
  chromeMade = false;
}
function fill(text, args) { return args.length ? text.replace(/\{(\d)\}/g, (m, i) => args[+i] ?? m) : text; }
function t(text, ...args) {
  const v = LANG[text];
  return fill(typeof v === "string" && v ? v : text, args);
}
/** What BariStore says, translated: the whole text, else its pattern, else sentence by sentence. */
const translations = new Map();
function tr(text) {
  if (!text || !LANG_LOADED || typeof text !== "string" || text.length < 80 || text.length > 12000)
    return translateText(text);
  if (translations.has(text)) return translations.get(text);
  const translated = translateText(text);
  if (translations.size >= 128) translations.delete(translations.keys().next().value);
  translations.set(text, translated);
  return translated;
}
function translateText(text) {
  if (!text || !LANG_LOADED) return text || "";
  text = String(text);
  const whole = trOne(text);
  if (whole !== null) return whole;
  // Sentences and the spaces between them (a blank line stays; Chinese puts no space after its 。): from
  // each sentence the longest run of sentences that is a key, else the sentence alone.
  const bits = text.split(/(?<=[.!?])(\s+)(?=[A-Z"(])/), parts = [];
  for (let i = 0; i < bits.length; i += 2) {
    let end = bits.length - 1 - ((bits.length - 1 - i) % 2), found = null;
    for (; end >= i && found === null; end -= 2) found = trOne(bits.slice(i, end + 1).join(""));
    end += 2;
    parts.push(found ?? bits[i]);
    if (end + 1 < bits.length) parts.push(bits[end + 1]);
    i = end;
  }
  return parts.map((p, i) => i % 2 && p === " " && /[。！？]$/.test(parts[i - 1]) ? "" : p).join("");
}
function trOne(text) {
  const v = LANG[text];
  if (typeof v === "string" && v) return v;
  if (text.length > 1000) return null;      // no message of BariStore's: a source's text, slow to try every pattern on
  for (const p of LANG_PATTERNS) {
    const m = p.re.exec(text);
    const to = LANG[p.key];
    // What stands for {0}… is a name or a number, never a sentence: a key cannot swallow the sentences around it.
    if (m && to && !m.slice(1).some((a) => /[.!?]\s+[A-Z"(]/.test(a))) {
      const args = [];
      p.order.forEach((n, i) => { args[n] = m[i + 1]; });
      const form = typeof to === "object" ? to.other : to;
      if (typeof form === "string" && form) return fill(form, args);
    }
  }
  return null;
}
/** A count with its noun: `one` is the English for 1 ("app"), `many` for more ("apps", else `one` + "s"); the
 *  catalog gives "{0} app" its one Chinese text. */
function plural(n, one, many) {
  const v = LANG["{0} " + one];
  const form = v && typeof v === "object" ? v.other : v;
  if (typeof form === "string" && form) return fill(form, [n]);
  return `${n} ${n === 1 ? one : many || one + "s"}`;
}
/** Dates and numbers, as Simplified Chinese writes them. */
function locale() { return "zh-Hans"; }
/** "6 days, 4 hours left", in short "7 days left" and in Apps' pill just "7 days" (days rounded, so a
 *  fresh 7-day app says 7), and its colour; null without an expiry. */
function timeLeft(expires) {
  if (!expires) return null;
  const ms = expires * 1000 - Date.now();
  if (ms <= 0) return { text: t("Expired"), short: t("Expired"), pill: t("Expired"), cls: "bad" };
  const hours = Math.floor(ms / 3600000), days = Math.floor(hours / 24), rest = hours % 24;
  const left = (n, unit) => plural(n, unit + " left", unit + "s left");
  const text = days && rest ? t("{0}, {1} left", plural(days, "day"), plural(rest, "hour"))
    : days ? left(days, "day") : hours ? left(hours, "hour") : t("Less than an hour left");
  const short = days ? left(Math.round(ms / 86400000), "day") : hours ? left(hours, "hour") : t("Under an hour left");
  const pill = days ? plural(Math.round(ms / 86400000), "day") : hours ? plural(hours, "hour") : t("Under an hour left");
  return { text, short, pill, cls: days < 1 ? "bad" : days < 3 ? "warn" : "good" };
}
function dateText(unix, year) {
  return unix ? new Date(unix * 1000).toLocaleDateString(locale(), { month: "short", day: "numeric", ...(year ? { year: "numeric" } : {}) }) : "";
}
/** A free Apple ID's team (10 App IDs a week, 7-day apps, 3 apps on a device); a paid one has none of these
 *  limits. Unknown until BariStore asked Apple: free. None without an Apple ID. */
function freeTeam() { return !!S.setup.signed_in && S.setup.free !== false; }
/** Use main profile for a new install: as chosen in Install options, else as the team is (feature 14: on for a
 *  free one, whose App IDs are few; off for a paid one). */
function mainProfileOn() {
  const v = S.settings.install_main_profile;
  return v === "on" || v !== "off" && freeTeam();
}
/** An installed app's time left: an app an added certificate signed lasts as its profile does. */
const appLeft = (i) => timeLeft(i.expires);
/** Apps that read BariStore's pairing file (install.rs reads_pairing_file). */
const PAIRING_KINDS = ["sidestore", "altstore", "livecontainer+sidestore", "stikdebug"];
function toggleRow(id, label, note, on, disabled, icon = "") {
  return `<div class="li">${icon}<div class="grow"><div>${label}</div>${note ? `<div class="muted small">${note}</div>` : ""}</div>
    <label class="switch"><input type="checkbox" switch aria-label="${esc(label)}" data-id="${id}" ${on ? "checked" : ""} ${disabled ? "disabled" : ""}
      onchange="toggled(this.dataset.id, this.checked)"><span></span></label></div>`;
}
/** A row that opens a page. */
function navRow(onclick, icon, label, value = "") {
  return `<button class="li tap" onclick="${onclick}">${icon}<span class="grow t">${label}</span>${value !== "" ? `<span class="val">${value}</span>` : ""}${chev()}</button>`;
}
/** A setting tapped and not saved yet: the state a poll brings meanwhile keeps it, so its switch does not slide
 *  back and forth. */
const pendingSettings = {};
function toggled(id, value) {
  if (id.startsWith("mod:")) return moduleToggle(id.split(":"), value);
  if (id.startsWith("opt:")) { cur().opts[id.slice(4)] = value; render(); return; }
  if (id.startsWith("page:")) { cur()[id.slice(5)] = value; render(); return; }
  if (!S?.settings) return;
  if (id === "install_main_profile") value = value ? "on" : "off";
  saveSettings({ [id]: value });
  applyTheme();
}
/** Settings changed on the page at once, kept over the polls until BariStore has them; put back if it refused. */
let saving = Promise.resolve(), settingSeq = 0;
const lastWrite = {};
function saveSettings(patch) {
  const seq = ++settingSeq;
  Object.assign(S.settings, patch);
  Object.assign(pendingSettings, patch);
  for (const k of Object.keys(patch)) lastWrite[k] = seq;
  saving = saving.then(async () => {
    const settings = Object.fromEntries(Object.entries(patch).filter(([k]) => lastWrite[k] === seq));
    if (!Object.keys(settings).length) return { ok: true };
    const r = await act("settings", { settings }, false);
    for (const k of Object.keys(settings)) {
      if (lastWrite[k] === seq) delete pendingSettings[k];
    }
    if (!r.ok) toast(r.message, true);
    rev = "";
    await poll();
    return r;
  });
  return saving;
}
/** A file picker. Its input stays in the page until it answers: iOS can drop a detached one, and its change event
 *  with it, while it copies a big file out of Files. */
function pickFile(accept, then, asText) {
  document.querySelectorAll("input.picker").forEach((i) => i.remove());
  const input = document.createElement("input");
  input.type = "file"; input.className = "picker";
  if (accept) input.accept = accept;
  document.body.appendChild(input);
  input.addEventListener("change", () => {
    const file = input.files[0];
    input.remove();
    if (!file) return;
    if (asText === "file") { then(file); return; }
    const reader = new FileReader();
    reader.onload = () => then(file.name, asText ? String(reader.result) : String(reader.result).split(",")[1] || "", file);
    reader.onerror = () => toast("That file cannot be read.", true);
    if (asText) reader.readAsText(file); else reader.readAsDataURL(file);
  });
  input.addEventListener("cancel", () => input.remove());
  input.click();
  return input;
}


// ---------------------------------------------------------------- pages and their views
/** A page's view by its kind: `VIEWS[kind](page)` gives its HTML. */
const VIEWS = {};
/** A page opened from another: the bar with ‹, its large title, then `body`. */
function pageHtml(title, body, end = "") {
  return navBar(`<span class="ell">${esc(title)}</span>`, end) + `<h1 class="ptitle" dir="auto">${esc(title)}</h1>` + body;
}
const lab = (text) => `<div class="lab">${text}</div>`;
const foot = (text) => `<div class="foot">${text}</div>`;
