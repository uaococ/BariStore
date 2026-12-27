"use strict";
// ---------------------------------------------------------------- Picture in Picture
// iOS stops a-Shell when it is not in front unless it plays something. Two tasks go on behind another app:
// pairing (Settings) and Install to LiveContainer of an added IPA (LiveContainer downloads it from BariStore). JIT
// needs none: its task ends once the app runs (owner, 1.2.4-alpha.2), and serving the app's requests after it keeps
// a-Shell running with silent audio (awake.py). Their tap starts a Picture in Picture of this canvas:
// it keeps a-Shell running and shows how the task goes, the pairing code above all (a-Shell cannot post
// notifications). a-Shell's web view plays video only full screen on an iPhone (no allowsInlineMediaPlayback):
// so Picture in Picture is asked for on the paused video first, then it plays (inside the Picture in Picture);
// both only inside the tap, never a play() outside one (docs/pairing.md).
const pipCv = $("#pipcv"), pipCtx = pipCv.getContext("2d"), pipVid = $("#pipvid");
let pipWanted = "", pipSince = 0, pipDoneAt = 0, pipTick = 0;
pipVid.srcObject = pipCv.captureStream(8);        // attached at load, not played
const pipLogo = new Image();
pipLogo.src = "logo.png";
const PIP_FONT = '-apple-system, "SF Pro Display", system-ui, sans-serif';
const PIP_GOOD = "#7CE3A1", PIP_BAD = "#FF9A8F";
/** What the Picture in Picture shows: lines [text, px, colour, weight] and a progress (null, -1: going on). */
function pipFace() {
  const task = S?.task, step = task?.step || "";
  const L = (text, px, colour = "#fff", weight = 700) => [text, px, colour, weight];
  if (pipWanted === "pair") {
    if (task?.done && task.silent) return [[L("BariStore", 44)], null];
    if (task?.done && task.error) return [[L(t("Not paired"), 56, PIP_BAD), L(t("See BariStore for why."), 26, "rgba(255,255,255,.8)", 500)], null];
    if (step.startsWith("Paired with") || (task?.done && !task.error)) return [[L("✓ " + t("Paired"), 76, PIP_GOOD)], null];
    if (S?.pairing_code) {
      const c = S.pairing_code;
      return [[L(t("Pairing code"), 28, "rgba(255,255,255,.75)", 600), L(c.slice(0, 3) + " " + c.slice(3), 112)], null];
    }
    if (step.startsWith("Wrong code")) return [[L(t("Wrong code"), 60, PIP_BAD), L(t("Tap Pair with BariStore again."), 26, "#fff", 500)], null];
    return [[L(t("Settings › Privacy & Security"), 28, "#fff", 600), L("› " + t("Developer Mode"), 28, "#fff", 600),
      L(t("Tap Pair with BariStore"), 34)], null];
  }
  if (!task) return [[L("BariStore", 44)], null];
  if (task.done) return [[L(tr(task.title), 36), L(tr(task.error || step) || t("Done."), 26, task.error ? PIP_BAD : PIP_GOOD, 600)], null];
  return [[L(tr(task.title), 36), L(tr(step) || t("Working…"), 26, "rgba(255,255,255,.85)", 500)], task.progress ?? -1];
}
/** Splits `text` into lines no wider than `width` in the context's font (at most `max` lines); a word wider than a
 *  line (Chinese and Japanese have no spaces) is split between its characters. */
function pipWrap(text, width, max) {
  const out = [];
  let line = "";
  const add = (piece, gap) => {
    const next = line ? line + gap + piece : piece;
    if (pipCtx.measureText(next).width <= width || !line) line = next;
    else { out.push(line); line = piece; }
  };
  for (const word of String(text).split(/\s+/)) {
    if (pipCtx.measureText(word).width <= width) add(word, " ");
    else [...word].forEach((ch, i) => add(ch, i ? "" : " "));
  }
  if (line) out.push(line);
  if (out.length > max) { out.length = max; out[max - 1] += " …"; }
  return out;
}
/** BariStore's look: its black, its logo and name at the top left, the system font. */
function pipDraw() {
  const [lines, pct] = pipFace(), c = pipCtx, W = pipCv.width, H = pipCv.height;
  const bg = c.createLinearGradient(0, 0, 0, H);
  bg.addColorStop(0, "#3A3A3E"); bg.addColorStop(1, "#111114");
  c.fillStyle = bg; c.fillRect(0, 0, W, H);
  const glow = c.createRadialGradient(W * .2, 0, 0, W * .2, 0, W * .9);
  glow.addColorStop(0, "rgba(255,255,255,.16)"); glow.addColorStop(1, "rgba(255,255,255,0)");
  c.fillStyle = glow; c.fillRect(0, 0, W, H);
  if (pipLogo.complete && pipLogo.naturalWidth) c.drawImage(pipLogo, 24, 20, 44, 44);
  c.fillStyle = "#fff"; c.textAlign = "left"; c.textBaseline = "middle";
  c.font = `700 28px ${PIP_FONT}`; c.fillText("BariStore", 78, 43);
  c.textAlign = "center";
  const rows = [];
  for (const [text, px, colour, weight] of lines) {
    // A text longer in another language gets smaller (to 60%) before it is cut.
    const max = px > 60 ? 1 : 2;
    let size = px;
    for (;;) {
      c.font = `${weight} ${size}px ${PIP_FONT}`;
      if (pipWrap(text, W - 64, Infinity).length <= max || size <= px * .6) break;
      size -= 2;
    }
    for (const r of pipWrap(text, W - 64, max)) rows.push([r, size, colour, c.font]);
  }
  const top = 76, bottom = pct != null ? 56 : 20;
  let y = top + (H - top - bottom - rows.reduce((h, [, px]) => h + px * 1.25, 0)) / 2;
  for (const [r, px, colour, font] of rows) {
    // The code reads left to right in Arabic too ("123 456").
    c.direction = /^[\d ]+$/.test(r) ? "ltr" : "inherit";
    c.font = font; c.fillStyle = colour; c.fillText(r, W / 2, y + px * .62); y += px * 1.25;
  }
  c.direction = "inherit";
  if (pct != null) {
    const x0 = 64, w = W - 128, yb = H - 44;
    c.fillStyle = "rgba(255,255,255,.22)"; c.fillRect(x0, yb, w, 8);
    c.fillStyle = "#fff";
    if (pct >= 0) c.fillRect(x0, yb, w * Math.min(pct, 100) / 100, 8);
    else c.fillRect(x0 + ((Date.now() / 4) % (w - 110)), yb, 110, 8);
  }
  c.fillStyle = (Date.now() / 500 | 0) % 2 ? "#111114" : "#111115"; c.fillRect(W - 1, H - 1, 1, 1);   // a new frame each time
}
// Drawn four times a second while it is wanted; once a second otherwise, so it is ready when a tap asks for it.
setInterval(() => { if (pipWanted || ++pipTick % 4 === 0) pipDraw(); }, 250);
function toPip() {
  try {
    if (pipVid.webkitSupportsPresentationMode && pipVid.webkitSupportsPresentationMode("picture-in-picture")) pipVid.webkitSetPresentationMode("picture-in-picture");
    else if (pipVid.requestPictureInPicture) pipVid.requestPictureInPicture().catch(() => {});
  } catch (e) {}
}
/** Called straight from a tap: kind "pair" or "lc". */
function startPip(kind) {
  pipWanted = kind; pipSince = Date.now(); pipDoneAt = 0; pipSeen = false;
  pipDraw(); toPip(); pipVid.play().catch(() => {});
}
function stopPip() {
  if (!pipWanted) return;
  pipWanted = "";
  pipVid.pause();
  try {
    if (inPip()) {
      if (pipVid.webkitPresentationMode === "picture-in-picture") pipVid.webkitSetPresentationMode("inline");
      else document.exitPictureInPicture().catch(() => {});
    }
  } catch (e) {}
}
let pipShown = false, pipSeen = false;     // pipSeen: it was shown since this task's start
function inPip() {
  return pipShown || pipVid.webkitPresentationMode === "picture-in-picture" || document.pictureInPictureElement === pipVid;
}
pipVid.addEventListener("enterpictureinpicture", () => { pipShown = pipSeen = true; renderOverlay(); });
pipVid.addEventListener("leavepictureinpicture", () => { pipShown = false; renderOverlay(); });
// An iPhone opens its full-screen player when a video plays outside Picture in Picture: back into it while it is
// wanted, out of it otherwise.
pipVid.addEventListener("webkitpresentationmodechanged", () => {
  const mode = pipVid.webkitPresentationMode;
  pipShown = mode === "picture-in-picture";
  if (pipShown) pipSeen = true;
  if (mode === "fullscreen") {
    if (pipWanted) toPip(); else pipVid.webkitSetPresentationMode("inline");
  }
  renderOverlay();       // its "Show Picture in Picture" button comes and goes
});
setInterval(() => {
  if (!pipKind()) return;
  if (pipVid.webkitPresentationMode !== undefined) pipShown = pipVid.webkitPresentationMode === "picture-in-picture";
  renderOverlay();
}, 1000);
// WebKit pauses the video once a-Shell leaves the front (owner, 1.2.4-alpha.1: the Picture in Picture stayed, paused):
// a muted video may play again without a tap, and while it plays a-Shell keeps running.
function keepPlaying() { if (pipWanted && inPip() && pipVid.paused) pipVid.play().catch(() => {}); }
pipVid.addEventListener("pause", () => setTimeout(keepPlaying, 50));
document.addEventListener("visibilitychange", () => { if (document.hidden) { keepPlaying(); setTimeout(keepPlaying, 500); } });
setInterval(keepPlaying, 1000);
/** The kind of Picture in Picture the running task wants (a page opened again knows it from the task's request). */
function pipKind() {
  const task = S?.task;
  return task && !task.done ? pipWanted || task.pip || "" : "";
}
/** After each answer: the Picture in Picture ends a few seconds after its task (once its end was seen). */
function pipFollow() {
  if (!pipWanted || Date.now() - pipSince < 3000) return;
  const task = S?.task;
  if (task && !task.done) { pipDoneAt = 0; return; }
  if (!pipDoneAt) pipDoneAt = Date.now();
  else if (Date.now() - pipDoneAt > (task ? 4000 : 0)) stopPip();
}
/** A task that goes on behind another app, from a tap: its Picture in Picture starts first (only a tap may). */
async function actWithPip(kind, action, extra) {
  startPip(kind);
  const r = await act(action, extra);
  if (!r.ok) { stopPip(); toast(r.message, true); }
  return r;
}
const PIP_ACTIONS = { pair: "pair", lc_install_local: "lc" };
function startPairing() { actWithPip("pair", "pair"); }

// ---------------------------------------------------------------- what floats over the page
/** The alert open (`ask`, `inform`), the long-press menu, an IPA being added;
 *  BariStore's question and its task come first. One at a time, the most pressing. */
let alertBox = null, menu = null, dropMenu = null, adding = null;
/** A capsule asked for by a tap whose task BariStore has not shown yet (`actShown`'s label): the
 *  tap itself is answered, and BariStore's own capsule takes its place at the first poll. */
let askedTask = "";
function showAsked(label) { askedTask = label; renderOverlay(); }
function clearAsked(label) { if (askedTask === label) { askedTask = ""; renderOverlay(); } }
/** An alert: `title`, `message` (BariStore's words, translated), `ok` and what it runs; `danger` for one that
 *  deletes or forgets; `html` for a body of the page's own, `check` to read it first (false: the alert stays);
 *  `other`: a second way on ({label, run}). */
/** What the overlay looks like right now, for the log (core.js, diag): the
 *  sheet's place and size, whether it can be seen, and what locks the page
 *  under it. WKWebView-only behaviour (inert, focus, an animation clock
 *  that does not run, safe-area padding) shows here and nowhere else. */
function overlaySnapshot() {
  try {
    const box = document.getElementById("ovl"), el = box?.firstElementChild;
    const alert = box?.querySelector(".alert"), r = alert?.getBoundingClientRect();
    const cs = alert ? getComputedStyle(alert) : null, wrap = el ? getComputedStyle(el) : null;
    const vv = window.visualViewport;
    return { kids: box ? box.childElementCount : -1, elCls: el?.className || "", elKey: (el?.dataset.key || "").split(":")[0],
      elInert: !!el?.inert, alert: !!alert, alertCls: alert?.className || "",
      rect: r ? [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)] : null,
      opacity: cs?.opacity ?? "", display: cs?.display ?? "", visibility: cs?.visibility ?? "",
      transform: (cs?.transform || "").slice(0, 60), anim: cs?.animationName ?? "",
      wrapPadB: wrap?.paddingBottom ?? "",
      wrapRect: el ? (() => { const w = el.getBoundingClientRect();
        return [Math.round(w.x), Math.round(w.y), Math.round(w.width), Math.round(w.height)]; })() : null,
      wrapAlign: wrap?.alignItems ?? "", wrapDisplay: wrap?.display ?? "",
      sheetPos: cs?.position ?? "", sheetBottom: cs?.bottom ?? "", sheetZ: cs?.zIndex ?? "",
      appInert: !!document.getElementById("app")?.inert,
      locked: document.body.classList.contains("locked"),
      focus: (document.activeElement?.tagName || "") + "." + (document.activeElement?.className || ""),
      w: innerWidth, h: innerHeight, vvH: vv ? Math.round(vv.height) : -1,
      vvTop: vv ? Math.round(vv.offsetTop) : -1, hidden: document.hidden,
      task: S?.task ? S.task.action + "/" + (S.task.show || "") + (S.task.done ? "/done" : "") : "",
      question: !!S?.question, alertBox: !!alertBox, menu: !!menu };
  } catch (e) { return { snapError: String(e?.message || e).slice(0, 120) }; }
}
let diagAsk = 0, diagDraws = 0;
function ask(a) {
  const id = a.danger ? ++diagAsk : 0;
  if (id) { diagDraws = 0; diag("ask-enter", { id, sheet: sheetAlert(a), okLen: String(a.ok || "").length,
    titleLen: String(a.title || "").length, hasHtml: !!a.html, picks: !!a.picks, other: !!a.other }); }
  alertBox = a;
  renderOverlay();
  if (id) {
    diag("ask-after", { id, ...overlaySnapshot() });
    // Paint and time, told apart: no raf line is an animation/paint clock
    // that never ran; no timer line is a frozen script; both with an
    // off-screen or invisible rect is a sheet drawn where it cannot be seen.
    requestAnimationFrame(() => diag("ask-raf", { id, ...overlaySnapshot() }));
    setTimeout(() => diag("ask-350ms", { id, ...overlaySnapshot() }), 350);
    setTimeout(() => diag("ask-1500ms", { id, ...overlaySnapshot() }), 1500);
  }
  // The popup is there or the page is given back (ucoooa, 2026-12-27:
  // tapping Delete froze with no popup at all): never a locked page
  // behind a question that was not drawn.
  if (!S?.question && !document.querySelector("#ovl .alert")) {
    $("#ovl").innerHTML = "";
    renderOverlay();
  }
  if (!S?.question && !document.querySelector("#ovl .alert")) {
    alertBox = null;
    document.body.classList.remove("locked");
    document.getElementById("app").inert = false;
    toast(notAnswering(), true);
  }
}
/** An alert with one button (it only tells). */
function inform(a) { alertBox = { ok: "OK", ...a, only: true }; renderOverlay(); }
function closeAlert() {
  if (alertBox?.danger) diag("alert-close", overlaySnapshot());
  alertBox = null;
  renderOverlay();
  // Wait for the closing button's action before opening any queued link.
  setTimeout(checkLink, 0);
}
/** Cancel: the alert's own `cancel` too (a link's question lets its link go). */
function cancelAlert() {
  const a = alertBox;
  closeAlert();
  a?.cancel?.();
}
function confirmed(other) {
  const a = alertBox;
  if (a?.danger) diag("alert-confirmed", { other: !!other, check: !!a.check });
  if (!a || !other && a.check && !a.check()) return;
  closeAlert();
  try { (other ? a.other.run : a.run)?.(); }
  catch (e) { console.warn(e); toast(notAnswering(), true); }
}
/** An alert whose rows are its choices (`picks`: what each runs); only Cancel below them. */
function picked(i) {
  const a = alertBox;
  closeAlert();
  a?.picks[i]?.();
}
/** A plain confirmation (delete, reset, remove…: no field, no rows to pick) rises from the
 *  bottom as iOS's action sheet does (owner, 2026-12-23); fields and choices stay centred. */
const sheetAlert = (a) => !a.only && !a.picks && !a.html && !a.other;
function alertHtml(a) {
  if (sheetAlert(a)) return `<div class="alert sheet"><div class="tx"><h3 dir="auto">${esc(tr(a.title))}</h3>
    ${a.message ? `<p>${esc(tr(a.message))}</p>` : ""}</div>
    <div class="acts col"><button class="main ${a.danger ? "bad" : ""}" onclick="confirmed()">${esc(tr(a.ok))}</button>
    <button onclick="cancelAlert()">${t("Cancel")}</button></div></div>`;
  const col = a.other || !a.only && !a.picks && [tr(a.ok), t("Cancel")].some((s) => s.length > 13);
  const cancel = a.only ? "" : `<button onclick="cancelAlert()">${t("Cancel")}</button>`;
  const html = typeof a.html === "function" ? a.html() : a.html || "";
  return `<div class="alert${html ? " wide" : ""}"><div class="tx"><h3 dir="auto">${esc(tr(a.title))}</h3>${a.message ? `<p>${esc(tr(a.message))}</p>` : ""}${html}</div>
    <div class="acts${col ? " col" : ""}">${col ? "" : cancel}
      ${a.picks ? "" : `<button class="main ${a.danger ? "bad" : ""}" onclick="confirmed()">${esc(tr(a.ok))}</button>`}
      ${a.other ? `<button onclick="confirmed(true)">${esc(a.other.label)}</button>` : ""}${col ? cancel : ""}</div></div>`;
}
/** The question whose other ways to get the code are shown in place of the code's boxes (a new question opens on its boxes). */
let waysOf = null;
function showWays(id) {
  document.activeElement?.blur();        // a redraw leaves a field with the keyboard alone
  waysOf = id;
  renderOverlay();
}
function hideWays() {
  waysOf = null;
  renderOverlay();
  setTimeout(() => $("#answer")?.focus(), 60);
}
/** BariStore's question: a code (two-factor), a password, a line of text, or a choice. */
function questionHtml(q) {
  const code = q.kind === "code", ways = code && waysOf === q.id && !!q.options?.length;
  const way = (o) => { const [v, l] = o.split("\t"); return `<button data-v="${esc(v)}" onclick="answer(${q.id}, this.dataset.v)">${esc(tr(l || v))}</button>`; };
  const buttons = q.kind === "choice"
    ? q.options.map((o) => `<button class="${o === "Cancel" || o === "Try again" ? "" : "main"}" data-v="${esc(o)}" onclick="answer(${q.id}, this.dataset.v)">${esc(tr(o))}</button>`).join("")
    : ways ? `${q.options.map(way).join("")}<button class="main" onclick="hideWays()">${t("Back")}</button>`
    : `<button class="main" onclick="answer(${q.id}, $('#answer').value)">${t("Continue")}</button>
       ${code && q.options?.length ? `<button onclick="showWays(${q.id})">${t("Didn't get a verification code?")}</button>` : ""}
       <button onclick="answer(${q.id}, null)">${t("Cancel")}</button>`;
  return `<div class="alert wide"><div class="tx"><h3 dir="auto">${esc(tr(q.title))}</h3><p>${esc(tr(q.message))}</p>
    ${q.kind === "choice" || ways ? "" : code ? otpHtml(q) : q.kind === "password"
      ? `<input class="field" id="answer" type="password" autocomplete="current-password" maxlength="200" aria-label="${t("Password")}">`
      : `<input class="field" id="answer" inputmode="email" maxlength="200">`}
</div>
    <div class="acts col">${buttons}</div></div>`;
}
function answer(id, value) { act("answer", { id, value }); }
/** A menu dropped under the button that opened it, as iOS drops one from a + (owner, 2026-12-24): no dim
 *  behind it, a tap outside closes it, each row an icon then its name. `items`: {name, icon, run}. */
function openDropMenu(button, label, items) {
  const r = button.getBoundingClientRect();
  dropMenu = { label, items, rect: { left: r.left, top: r.top, width: r.width, height: r.height } };
  renderOverlay();
}
function closeDropMenu() { dropMenu = null; renderOverlay(); }
function dropMenuDo(i) {
  const item = dropMenu?.items[i];
  closeDropMenu();
  item?.run();
}
function dropMenuHtml() {
  const { items, rect: r } = dropMenu, width = 200;
  const left = Math.min(Math.max(12, r.left + r.width - width), innerWidth - width - 12);
  const top = r.top + r.height + 8;
  return `<div class="dropmenu" style="left:${left}px;top:${top}px">${items.map((x, i) =>
    `<button onclick="dropMenuDo(${i})">${ic(x.icon)}<span class="ell">${esc(x.name)}</span></button>`).join("")}</div>`;
}
/** The code's six boxes, drawn from what was typed (a redraw keeps the field and what is in it). */
function otpHtml(q) {
  const f = $("#answer"), typed = f?.value || "", on = f && document.activeElement === f;
  const boxes = [...Array(6)].map((_, i) => `<span class="${on && i === Math.min(typed.length, 5) ? "on" : ""}">${esc(typed[i] || "")}</span>`);
  return `<label class="otp"><input id="answer" inputmode="numeric" pattern="[0-9]*" autocomplete="one-time-code" maxlength="6"
    aria-label="${esc(tr(q.title))}" data-q="${q.id}" oninput="otpTyped(this)" onfocus="otpTyped(this, true)" onblur="otpTyped(this, true)">${boxes.join("")}</label>`;
}
function otpTyped(f, moved) {
  const v = f.value.replace(/\D/g, "").slice(0, 6);
  if (v !== f.value) f.value = v;
  f.parentNode.querySelectorAll("span").forEach((b, i) => {
    b.textContent = v[i] || "";
    b.classList.toggle("on", document.activeElement === f && i === Math.min(v.length, 5));
  });
  if (!moved && v.length === 6) answer(+f.dataset.q, v);
}
/** The app a task is about, for its square: from what the page asked for (its request names it). */
function taskApp(task) {
  const id = task.app || "";
  if (!id) return taskIpa && task.action === taskIpa.action ? taskIpa : null;
  return (S.installed || []).find((i) => i.bundle_id === id) || C.apps.find((a) => a.key === id || a.bundle_id === id) || null;
}
/** An added IPA the page installs: its name and icon for the task's square (BariStore's request names no app). */
let taskIpa = null;
/** The task's ring: its progress when BariStore counts it, else turning. */
function taskRing(task, px, inner) {
  const r = px / 2 - 3, c = 2 * Math.PI * r, pct = task.progress;
  const known = pct != null && !task.done;
  return `<div class="ring" style="width:${px}px;height:${px}px"><svg class="${known ? "" : "run"}" viewBox="0 0 ${px} ${px}" width="${px}" height="${px}">
    <circle class="trk" cx="${px / 2}" cy="${px / 2}" r="${r}" stroke-width="3.5"/>
    <circle class="vl" cx="${px / 2}" cy="${px / 2}" r="${r}" stroke-width="3.5" stroke="var(--acc)" stroke-dasharray="${c.toFixed(1)}"
      stroke-dashoffset="${(c * (known ? 1 - pct / 100 : .72)).toFixed(1)}"/></svg>${inner}</div>`;
}
function elapsedTime(start) {
  const seconds = Math.max(0, Math.floor((Date.now() - start) / 1000));
  return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
}
function taskCapsule(task) {
  const offerPip = pipKind() && !inPip() && (!pipWanted || pipSeen || Date.now() - pipSince > 4000);
  return `<div class="taskcap" role="status"><span class="capspin"></span>
    <span class="capmsg ell">${esc(tr(task.step || task.title || "Working…"))}</span>
    ${task.progress != null ? `<bdi class="cappct">${task.progress}%</bdi>` : ""}
    ${task.wait ? `<button class="tact" onclick="actShown('wait_check')">${t("Check")}</button>` : ""}
    ${offerPip ? `<button class="tact" onclick="startPip(pipKind())">${t("Show Picture in Picture")}</button>` : ""}
    <button class="capx" aria-label="${t("Cancel")}" onclick="cancelTask()"${task.cancelling ? " disabled" : ""}>${ic("x")}</button></div>`;
}
/** The task, in a square in the middle: the app's icon in a ring that turns (or fills), or the ring alone for a
 *  task about no app (owner, 1.4.0-alpha.1: a picture for signing in said nothing), and what BariStore does now
 *  (its percent is in it: it showed twice). Done: a tick or a cross, its title as it ended, what it said, what comes
 *  next. */
function hudHtml(task) {
  const app = taskApp(task);
  const measured = task.progress != null && !/%$/.test(task.step || "");
  const percent = measured ? new Intl.NumberFormat(locale(), { style: "percent" }).format(task.progress / 100) : "";
  const offerPip = pipKind() && !inPip() && (!pipWanted || pipSeen || Date.now() - pipSince > 4000);
  if (task.done) {
    const share = task.next?.share;
    return `<div class="hud wide"><div class="state" style="background:var(--${task.error ? "bad" : "good"})">${ic(task.error ? "x" : "check")}</div>
      <b dir="auto">${esc(tr(task.title))}</b>
      ${task.error || task.step ? `<div class="msg${task.error ? " bad" : ""}">${esc(tr(task.error || task.step))}</div>` : ""}
      ${!task.error && share?.password ? `<div class="secret">${esc(share.password)}</div>` : ""}
      <div class="acts">${task.error && task.retry ? `<button class="btn" onclick="retry()">${t("Try again")}</button>` : ""}
        ${task.next ? `<button class="btn${task.error && task.retry ? " sec" : ""}" onclick="nextStep()">${esc(tr(task.next.label))}</button>` : ""}
        <button class="btn ${task.error && task.retry || task.next ? "sec" : ""}" onclick="act('dismiss')">${task.error ? t("Close") : t("Done")}</button></div></div>`;
  }
  return `<div class="hud">${app ? taskRing(task, 96, iconHtml(app, "i64")) : taskRing(task, 56, "")}<b dir="auto">${esc(tr(task.title))}</b>
    <div role="status" class="msg${task.wait ? " pulse" : ""}">${esc(tr(task.step || "Working…"))}</div>
    ${task.started_ms && !task.wait ? `<div class="elapsed">${percent ? `<bdi>${percent}</bdi> · ` : ""}<span dir="ltr" role="timer" aria-live="off">${elapsedTime(task.started_ms)}</span></div>` : ""}
    ${task.note ? `<div class="msg">${esc(tr(task.note))}</div>` : ""}
    ${task.wait ? `<div class="acts"><button class="btn" onclick="actShown('wait_check')">${t("Check")}</button></div>` : ""}
    ${offerPip ? `<div class="acts"><button class="btn sec" onclick="startPip(pipKind())">${t("Show Picture in Picture")}</button>
      <div class="muted small">${t("It keeps BariStore running while you are in another app.")}</div></div>` : ""}
    <div class="acts"><button class="btn sec" onclick="cancelTask()"${task.cancelling ? " disabled" : ""}>${task.cancelling ? t("Cancelling…") : t("Cancel")}</button></div></div>`;
}
/** Pairing over everything: Settings drawn, the code once the device asks, how it goes. */
function pairingHtml(task) {
  const code = S.pairing_code, step = task.step || "";
  const offerPip = pipKind() && !inPip() && (!pipWanted || pipSeen || Date.now() - pipSince > 4000);
  if (task.done) return hudHtml(task);
  const here = task.action === "pair";       // else another iPhone or iPad, for a module (devices.py)
  return `<div class="pairing"><h3>${here ? t("Pair this device") : t("Pair an iPhone or iPad")}</h3>
    <p class="muted" style="margin:6px 0 0">${here ? "" : t("On the other device, open Settings › Privacy & Security › Developer Mode and leave it open.") + " "}${t("At the bottom of that page, tap <b>Pair with BariStore</b> and enter your passcode.")}</p>
    ${settingsDrawing()}
    <div class="codebox"><div class="eyebrow">${t("Pairing code")}</div>
      <div class="code">${code ? esc(code.slice(0, 3)) + " " + esc(code.slice(3)) : "— — —"}</div></div>
    <div class="wait" style="margin-top:12px"><span class="dot"></span><span>${esc(tr(step || "Working…"))}</span></div>
    ${here ? `<p class="muted small" style="margin:12px 0 0">${t("Developer Mode off? Turn it on first: the device restarts. Then type <b>baristore</b> in {0} and tap Start pairing again.", APP)}</p>` : ""}
    <div class="btns" style="padding:16px 0 0">${offerPip ? `<button class="btn" onclick="startPip(pipKind())">${t("Show Picture in Picture")}</button>` : ""}
      <button class="btn sec" onclick="cancelTask()">${t("Cancel")}</button></div></div>`;
}
/** Settings › Privacy & Security › Developer Mode, as the device shows it, and where to tap. */
function settingsDrawing() {
  return `<div class="illu"><div class="scr">
      <div class="top2">${ic("left")}<span>${t("Back")}</span><b>${t("Developer Mode")}</b></div>
      <div class="grp"><div class="r">${t("Developer Mode")}<span class="msw"></span></div></div>
      <div class="grp"><div class="r"><span class="hl">${t("Pair with BariStore")}</span><span class="tap"></span></div></div>
      <div class="cap">${t("Enter the code BariStore shows.")}</div></div>
    </div>`;
}
/** An IPA being sent: the top capsule, its percent and Cancel (no square). */
function addingCapsule(a) {
  const pct = a.size ? Math.min(100, Math.floor(a.sent * 100 / a.size)) : 0;
  return `<div class="taskcap" role="status"><span class="capspin"></span>
    <span class="capmsg ell">${esc(a.reading ? t("Received. Reading the app…") : t("Adding IPA") + " · " + a.name)}</span>
    ${a.reading ? "" : `<bdi class="cappct">${pct}%</bdi>`}
    <button class="capx" aria-label="${t("Cancel")}" onclick="cancelUpload()">${ic("x")}</button></div>`;
}
/** What shows over the page, and how it goes: in with a pop, out with a fade (`.out`), at once from one to another. */
function overlayParts() {
  const q = S?.question, task = S?.task;
  if (q) return { key: "q" + q.id, cls: "ov", html: questionHtml(q) };
  // The user's own question first (ucoooa, 2026-12-27: tapping Delete
  // froze with no popup at all): a confirmation the user just asked
  // for is never kept behind a task's square or pairing screen left
  // in the state; those show again once it is answered.
  if (alertBox) return { key: "a:" + alertBox.title, cls: sheetAlert(alertBox) ? "ov sheetwrap" : "ov", html: alertHtml(alertBox) };
  if (menu) return { key: "m:" + menu.id, cls: "ctx", html: menuHtml(menu) };
  if (dropMenu) return { key: "drop", cls: "dropwrap", label: dropMenu.label, html: dropMenuHtml() };
  // How the task shows is BariStore's decision alone (`task.show`, app.py):
  // the page only draws it (ucoooa, 2026-12-27).
  if (task?.show === "pairing") return { key: "pair", cls: "ov", html: pairingHtml(task) };
  if (task?.show === "square") return { key: "tdone", cls: "ov", html: hudHtml(task) };
  if (task?.show === "capsule")
    return { key: "cap", cls: "capwrap", html: taskCapsule(task) };
  if (askedTask && !task)
    return { key: "asked", cls: "capwrap", html: `<div class="taskcap" role="status"><span class="capspin"></span>
      <span class="capmsg ell">${esc(askedTask)}</span></div>` };
  if (adding?.kind === "upload") return { key: "capadd", cls: "capwrap", html: addingCapsule(adding) };
  return null;
}
let previousFocus = null;
document.addEventListener("keydown", (event) => {
  const box = exitOpen ? $("#exit") : document.querySelector("#ovl > :not(.out)");
  if (!box || event.key !== "Tab") return;
  const items = [...box.querySelectorAll("button, input, select, textarea, [tabindex]")].filter(
    (el) => !el.disabled && !el.closest("[inert]") && el.tabIndex >= 0 && el.getClientRects().length);
  const n = items.indexOf(document.activeElement);
  if (n < 0 || (event.shiftKey ? n === 0 : n === items.length - 1)) {
    event.preventDefault();
    (items[event.shiftKey ? items.length - 1 : 0] || box).focus();
  }
});
/** A plain end (BariStore marks it `toast`) is said at the top, with a tap of feedback, and its square
 *  never shows: the task is dismissed as its toast goes up. One toast for one task: a poll drawing it
 *  again does not say it again. While the page is hidden it waits: back in front, it is said then. */
let toastedKey = "";
function followToast(p) {
  const task = S?.task;
  if (!task || !["toast", "dismiss"].includes(task.show) || document.hidden || exitOpen || closed || S?.question) return;
  const key = [task.action, task.started_ms, task.title].join("|");
  if (key === toastedKey) return;
  toastedKey = key;
  // A plain end at the top, its reason alone when it failed: no Try again
  // in a toast (ucoooa, 2026-12-26); the task is dismissed as it goes up.
  // The user's own Cancel (`dismiss`) says nothing. BariStore's own update
  // ends the same way; Setting's row reads its state from BariStore.
  if (task.show === "toast") toast(task.error || task.step || task.title, !!task.error);
  if (["clear_ipas", "clear_cache", "clear_offline"].includes(task.action)) { loadCatalog(); loadCacheSize(); }
  act("dismiss");
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) renderOverlay(); });
/** Drawing what floats over the page never leaves the page locked behind nothing: a throw here
 *  (a shape the page did not expect) once left `inert` and the scroll lock on with no overlay
 *  shown, and every tap after it did nothing -- a frozen page. The overlay is dropped and the
 *  page given back; the next poll draws it again. */
function renderOverlay() {
  try { drawOverlay(); }
  catch (e) {
    console.warn(e);
    diag("overlay-throw", { msg: String(e?.message || e).slice(0, 160),
      stack: String(e?.stack || "").split("\n").slice(0, 3).join(" | ").slice(0, 240) });
    document.body.classList.remove("locked");
    document.getElementById("app").inert = false;
    $("#ovl").innerHTML = "";
  }
}
function drawOverlay() {
  // The exit screen is over all of it (a task's square too: it says the task would be cancelled).
  const box = $("#ovl"), p = exitOpen || closed ? null : overlayParts();
  const tracing = alertBox?.danger && diagDraws < 6;
  if (tracing) { diagDraws++; diag("draw-enter", { n: diagDraws, pKey: (p?.key || "").split(":")[0], pCls: p?.cls || "",
    exitOpen: !!exitOpen, closed: !!closed, ...overlaySnapshot() }); }
  followToast(p);
  let el = box.firstElementChild;
  const capsule = p?.cls === "capwrap";
  document.body.classList.toggle("locked", !!p && p.cls !== "ctx" && !capsule);
  const app = document.getElementById("app");
  if (p && !capsule && !app.inert) previousFocus = document.activeElement;
  app.inert = (!!p && !capsule) || exitOpen || closed;
  if (!p) {
    if (el && !el.inert && !exitOpen && !closed) setTimeout(checkLink, 0);
    if (el) el.inert = true;
    if (previousFocus?.isConnected && !exitOpen && !closed) previousFocus.focus({ preventScroll: true });
    previousFocus = null;
    if (el && !el.classList.contains("out")) {
      el.classList.add("out");
      setTimeout(() => { if (el.classList.contains("out")) el.remove(); }, 200);
    }
    return;
  }
  if (el && (el.classList.contains("out") || el.dataset.key !== p.key)) { el.remove(); el = null; }
  // Never drawn again under typing hands (a poll while the code is typed).
  const typing = el && el.contains(document.activeElement) && ["INPUT", "TEXTAREA"].includes(document.activeElement.tagName);
  if (typing) { if (tracing) diag("draw-typing-return", overlaySnapshot()); return; }
  const fresh = !el;
  if (fresh) { el = document.createElement("div"); el.dataset.key = p.key; box.appendChild(el); }
  el.className = p.cls;
  el.inert = false;      // a reused element was made inert as it went out; shown again, it answers
  if (tracing) diag("draw-before-morph", { fresh, same: drawn.get(el) === p.html, htmlLen: p.html.length });
  if (drawn.get(el) !== p.html) morph(el, p.html);
  if (tracing) diag("draw-after-morph", overlaySnapshot());
  if (!el.firstElementChild) {
    // Nothing drawn: never a mask over a locked page.
    el.remove();
    document.body.classList.remove("locked");
    app.inert = false;
    return;
  }
  if (fresh && !capsule) {
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-modal", "true");
    el.setAttribute("aria-label", p.label || el.querySelector("h3,b")?.textContent || "BariStore");
    el.tabIndex = -1;
    const safe = el.querySelector('button[onclick="cancelAlert()"]');
    try { (safe || el).focus({ preventScroll: true }); } catch (e) {}
  }
  if (fresh && p.key.startsWith("q")) setTimeout(() => $("#answer")?.focus(), 60);
  if (fresh && p.cls.startsWith("ov")) el.addEventListener("click", (e) => { if (e.target === el && alertBox && !alertBox.only && p.key.startsWith("a:")) cancelAlert(); });
  if (fresh && p.cls === "ctx") el.addEventListener("click", (e) => { if (e.target === el) closeMenu(); });
  if (fresh && p.cls === "dropwrap") el.addEventListener("click", (e) => { if (e.target === el) closeDropMenu(); });
}
/** The done square's follow-up: share a file (the square stays: it shows the password), or the next action. */
function nextStep() {
  const n = S?.task?.next;
  if (!n) return;
  if (n.share) { shareFile(n.share); return; }
  act("dismiss").then(() => act(n.action, n));
}
/** Cancel, on every task's square (owner, item 17): BariStore stops it at its next step; what iOS already does
 *  (an install it began) ends first, and the square says how it ended. */
async function cancelTask() {
  stopPip();
  await act("cancel");
}
function retry() {
  const r = S?.task?.retry;
  if (!r) return;
  if (r.action === "update_all" && r.offers) {
    const remaining = new Set((S.updates || []).map((u) => u.bundle_id));
    r.offers = Object.fromEntries(Object.entries(r.offers).filter(([id]) => remaining.has(id)));
  }
  const kind = PIP_ACTIONS[r.action];
  if (kind) startPip(kind);         // still inside the tap
  act("dismiss").then(() => actShown(r.action, r)).then((j) => { if (kind && !j.ok) stopPip(); });
}
/** The share sheet for a file from BariStore (Save to Files, AirDrop, another app). Called straight from a tap: iOS
 *  shows the sheet only during one. Without one (a-Shell's web view may give none, and takes no downloads),
 *  BariStore saves the file where the Files app shows it. */
function shareFile(f) {
  const save = async () => { const r = await act("save_export", { name: f.name, base64: f.base64 }); toast(r.message, !r.ok); };
  let file = null;
  try {
    const bytes = Uint8Array.from(atob(f.base64), (c) => c.charCodeAt(0));
    file = new File([bytes], f.name, { type: f.type || "application/octet-stream" });
  } catch (e) {}
  if (file && navigator.share && navigator.canShare && navigator.canShare({ files: [file] })) {
    navigator.share({ files: [file] }).catch((e) => { if (e.name !== "AbortError") save(); });
    return;
  }
  save();
}
