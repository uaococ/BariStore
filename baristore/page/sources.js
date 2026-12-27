"use strict";
/** Setting › Sources: the user's AltSources (searched by name or address, dragged by their handle into the order
 *  shown, swiped to turn one off or remove it), those turned off, and one added by its address. */
const srcHost = (url) => url.replace(/^https?:\/\//, "");
/** A source's address as one readable line: a GitHub file as "GitHub · owner / repo / file" (the branch
 *  left out), any other as its host and path. */
function srcWhere(url) {
  const [host, ...rest] = srcHost(String(url).trim()).split("/");
  const parts = rest.join("/").split("?")[0].split("/").filter(Boolean)
    .map((p) => { try { return decodeURIComponent(p); } catch { return p; } });
  const h = host.toLowerCase().replace(/^www\./, "");
  if ((h === "raw.githubusercontent.com" || h === "github.com") && parts.length >= 2) {
    let file = parts.slice(2);
    if (h === "github.com" && (file[0] === "raw" || file[0] === "blob")) file = file.slice(1);
    if (file[0] === "refs" && file[1] === "heads") file = file.slice(3);
    else if (file.length > 1) file = file.slice(1);
    return `GitHub · ${parts[0]} / ${parts[1]}${file.length ? " / " + file.join(" / ") : ""}`;
  }
  return [h, ...parts].join(" / ");
}
/** A source's full address on one line, its middle cut with an ellipsis when too long; tapping copies it whole. */
const srcMiddle = (url) => url.length <= 52 ? url : url.slice(0, 30) + "…" + url.slice(-21);
/** No source's address could be found (issue 60, the owner's S26): a-Shell is not on the internet; one warning
 *  says so instead of each source's error. */
const offlineText = () => t("a-Shell cannot reach the internet. Check Wi-Fi and the VPN.");
const offlineNow = () => !S?.refreshing && C.offline === true;
const srcHit = (s, q) => !q || s.name.toLowerCase().includes(q) || s.url.toLowerCase().includes(q);
function srcIcon(s) {
  const img = s.icon ? iconUrl(s.icon) : "";
  return img && !picFailed(img) ? `<span class="sq srcicon">${ic("layers")}${pic(img)}</span>` : sq("layers");
}
/** A source's row: its handle (to drag it) when `grip`, swiped toward its start for its buttons. */
function srcRow(s, grip) {
  const acts = s.off ? [["del", "Remove"]] : [["off", "Disable"], ["del", "Remove"]];
  return `<div class="swipe${openSwipe === s.url ? " open" : ""}" data-key="src:${esc(s.url)}" data-url="${esc(s.url)}" style="--aw:${acts.length * 88}px">
    <div class="rowacts">${acts.map(([k, label]) => `<button class="${k}" tabindex="-1" aria-label="${t(label)}" onclick="srcAct('${k}', this)"><span>${t(label)}</span></button>`).join("")}</div>
    <div class="li tap slide">${grip ? `<span class="grip" aria-label="${t("Move")}" onpointerdown="gripDown(event)" onclick="event.stopPropagation()">${ic("grip")}</span>` : ""}
      <button class="rowopen" onclick="push({kind:'source',url:this.closest('.swipe').dataset.url})">${srcIcon(s)}<div class="grow"><div class="ell" dir="auto">${esc(s.name)}</div>
      <div class="ell muted small">${esc(srcWhere(s.url))}</div>${s.error && !offlineNow() ? `<div class="note ell">${esc(tr(s.error))}</div>` : ""}</div>
      ${s.off ? "" : chev()}</button>${s.off ? `<button class="get" onclick="event.stopPropagation(); srcOn(this.closest('.swipe').dataset.url)">${t("Enable")}</button>` : ""}</div></div>`;
}
function srcList(p) {
  const q = (p.q || "").trim().toLowerCase();
  const on = C.sources.filter((s) => !s.off), off = C.sources.filter((s) => s.off);
  const onShown = on.filter((s) => srcHit(s, q)), offShown = off.filter((s) => srcHit(s, q));
  const grip = !q && on.length > 1;
  return `${offlineNow() ? `<div class="notice" style="margin-top:14px">${offlineText()}</div>` : ""}${lab(t("Your sources") + (on.length ? " · " + on.length : ""))}<div class="card ics${grip ? " grips" : ""}" id="srcon">${onShown.map((s) => srcRow(s, grip)).join("")
      || `<div class="empty">${q ? t("No sources match.") : t("No sources.")}</div>`}</div>
    ${moduleSourceRows(q)}
    ${offShown.length ? `${lab(t("Disabled sources") + " · " + off.length)}<div class="card ics">${offShown.map((s) => srcRow(s, false)).join("")}</div>
      ${foot(t("A disabled source stays here: it is not read and its apps are not shown. Enable enables it again."))}` : ""}`;
}
/** Why no source could be read, each reason once with the sources it is for. */
function srcErrors() {
  if (offlineNow()) return offlineText();
  const by = new Map();
  for (const s of C.sources) if (!s.off && s.error) by.set(s.error, [...(by.get(s.error) || []), s.name]);
  return [...by].map(([error, names]) => `${names.map(esc).join(", ")}: ${esc(tr(error))}`).join("<br>");
}
VIEWS.sources = (p) => pageHtml(t("Sources"), `
    ${C.sources.length + activeModules("featured").length > 1 ? `<label class="searchbox pill">${ic("search")}<input type="text" inputmode="email" enterkeyhint="search" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false"
      placeholder="${t("Search sources")}" value="${esc(p.q || "")}" oninput="cur().q = this.value; this.parentElement.querySelector('.clearq').hidden = !this.value; morph($('#srclist'), srcList(cur()))"><button type="button" class="clearq" aria-label="${t("Clear")}" ${p.q ? "" : "hidden"} onclick="const i=this.parentElement.querySelector('input');i.value='';i.dispatchEvent(new Event('input'));i.focus()">${ic("x")}</button></label>` : ""}
    ${lab(t("Add a source"))}<div class="card addsrc"><input class="field" id="srcurl" type="text" inputmode="email" dir="ltr" autocapitalize="none" autocorrect="off" spellcheck="false"
      placeholder="https://example.com/apps.json" ${p.adding ? "disabled" : ""} onkeydown="if(event.key==='Enter')addSource(this.value)">
      <button class="get${p.adding && p.adding === p.typed ? " loading" : ""}" ${p.adding ? "disabled" : ""} onclick="addSource($('#srcurl').value)">${p.adding && p.adding === p.typed ? "" : t("Add")}</button></div>
    <div id="srclist">${srcList(p)}</div>`);
/** Sources › a source: its apps alone, each as this source gives it (its name, its version), a batch at a time. */
function sourceApps(url) {
  return C.apps.flatMap((a) => {
    const i = a.versions.findIndex((v) => v.source_url === url);
    return i < 0 ? [] : [{ a, i, name: a.versions[i].app_name || a.name }];
  }).sort(byName);
}
function sourceRows(p) {
  const found = sourceApps(p.url).filter((x) => matches(x.a, p.q));
  return found.length ? `<div class="card">${batched(found, p, ({ a, i, name }) => lockup(a, { i, name,
      sub: [a.versions[i].version, a.developer].filter(Boolean).join(" · ") }))}</div>`
    : `<div class="empty">${S.refreshing ? t("Loading sources…") : p.q ? t("No apps match.") : t("No apps.")}</div>`;
}
async function moveSource(delta) {
  const urls = C.sources.map((s) => s.url);
  const from = urls.indexOf(cur().url);
  const active = C.sources.filter((s) => !s.off).map((s) => s.url);
  const to = urls.indexOf(active[active.indexOf(cur().url) + delta]);
  if (from < 0 || to < 0) return;
  [urls[from], urls[to]] = [urls[to], urls[from]];
  if ((await actShown("sources_order", { urls })).ok) await loadCatalog();
}
VIEWS.source = (p) => {
  const s = C.sources.find((x) => x.url === p.url);
  if (!s) return pageHtml(t("Sources"), `<div class="empty">${t("This source is no longer in your list.")}</div>`);
  const count = sourceApps(p.url).length;
  const active = C.sources.filter((x) => !x.off), i = active.indexOf(s);
  return pageHtml(s.name, `<button class="foot address" dir="ltr" data-url="${esc(s.url)}" title="${esc(s.url)}" onclick="copyText(this.dataset.url)">${esc(srcMiddle(s.url))}</button>
    ${s.error && !s.off ? `<div class="notice">${esc(tr(s.error))}
      ${s.cached_at ? `<div>${t("Last saved")} · ${esc(new Date(s.cached_at * 1000).toLocaleString())}</div>` : ""}
      <button class="textbtn" onclick="actShown('catalog_refresh')" ${S.refreshing ? "disabled" : ""}>${t("Try again")}</button></div>` : ""}
    ${i >= 0 && active.length > 1 ? `<div class="card source-actions">
      <button aria-label="${t("Move up")}" onclick="moveSource(-1)" ${i ? "" : "disabled"}>↑</button>
      <span class="small muted">${i + 1}/${active.length}</span>
      <button aria-label="${t("Move down")}" onclick="moveSource(1)" ${i + 1 < active.length ? "" : "disabled"}>↓</button></div>` : ""}
    ${s.off ? `<div class="empty">${t("This source is disabled: it is not read and its apps are not shown.")}</div>` : `
    ${count > 8 ? `<label class="searchbox pill" style="margin-top:12px">${ic("search")}<input type="text" inputmode="email" enterkeyhint="search" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false"
      placeholder="${t("Search apps")}" value="${esc(p.q || "")}" oninput="const q = cur(); q.q = this.value; q.shown = BATCH; this.parentElement.querySelector('.clearq').hidden = !this.value; morph($('#srcapps'), sourceRows(q))"><button type="button" class="clearq" aria-label="${t("Clear")}" ${p.q ? "" : "hidden"} onclick="const i=this.parentElement.querySelector('input');i.value='';i.dispatchEvent(new Event('input'));i.focus()">${ic("x")}</button></label>` : ""}
    ${lab(plural(count, "app"))}<div id="srcapps">${sourceRows(p)}</div>`}
    `);
};
/** Added once BariStore has read it (one that does not answer, or is no AltSource, is not: M2, E9). */
async function addSource(url) {
  url = (url || "").trim();
  const p = cur();
  if (!url || p.adding) return;
  p.adding = url;
  p.typed = $("#srcurl")?.value.trim() || "";
  render();
  const r = await act("source_add", { url });
  delete p.adding;
  delete p.typed;
  if (!r.ok) { render(); toast(r.message, true); return; }
  const field = $("#srcurl");
  if (field && field.value.trim() === url) field.value = "";
  await loadCatalog();
  toast(t("{0} added.", r.message));
}
function removeSource(url, name) {
  ask({ title: t("Remove {0}?", name), message: "Its apps leave Source. Installed apps stay.", ok: "Remove", danger: true,
    run: async () => {
      const r = await act("source_remove", { url });
      if (!r.ok) { toast(r.message, true); return; }
      await loadCatalog();
      if (cur().kind === "source" && cur().url === url) goBack();
    } });
}
/** Turned off or on at once on the page, then as BariStore has it (one enabled is read, if it never was). */
async function srcTurn(url, off) {
  closeSwipe();
  const s = C.sources.find((x) => x.url === url);
  const before = s?.off;
  if (s) { s.off = off; render(); }
  const r = await act("source_off", { url, off });
  if (!r.ok) { if (s) s.off = before; render(); toast(r.message, true); }
  await loadCatalog();
}
const srcOff = (url) => srcTurn(url, true);
const srcOn = (url) => srcTurn(url, false);
function srcAct(kind, button) {
  const wrap = button.closest(".swipe"), s = C.sources.find((x) => x.url === wrap.dataset.url);
  if (!s) return;
  if (kind === "off") srcOff(s.url);
  else removeSource(s.url, s.name);
}
// ---------------------------------------------------------------- moving a row
/** A source dragged by its handle: it follows the finger, the others make room, the page scrolls near its top and
 *  bottom; let go, the list keeps the new order (the order shown only: the catalog's is the order added). While one
 *  is dragged, the page is not drawn again (its rows would jump back). The handle tells by the first 6 px: up or
 *  down drags the row; sideways is the page's swipe (back) or the row's (its buttons), as anywhere on the page. */
let sorting = null, gripTouch = null;
function gripDown(e) {
  if (sorting || e.button > 0 || !e.isPrimary) return;
  e.preventDefault();
  gripTouch = { grip: e.currentTarget, id: e.pointerId, x0: e.clientX, y0: e.clientY };
}
function startSort(g, e) {
  gripTouch = null;
  closeSwipe();
  const grip = g.grip, wrap = grip.closest(".swipe"), list = wrap.parentNode, rows = [...list.querySelectorAll(":scope > .swipe")];
  const sc = wrap.closest(".sc"), layer = wrap.closest(".pg");
  sorting = { wrap, list, rows, sc, id: g.id, from: rows.indexOf(wrap), to: rows.indexOf(wrap), y0: g.y0, y: e.clientY,
    s0: sc.scrollTop, tops: rows.map((r) => r.offsetTop), mids: rows.map((r) => r.offsetTop + r.offsetHeight / 2), h: wrap.offsetHeight,
    bar: layer?.querySelector(".pbar")?.offsetHeight || 0, tabs: $("#tabs")?.hidden ? 0 : $("#tabs")?.offsetHeight || 0 };
  try { grip.setPointerCapture(g.id); } catch (err) {}
  list.classList.add("sorting");
  wrap.classList.add("lifted");
  haptic();
  sorting.frame = requestAnimationFrame(sortFrame);
}
function sortFrame() {
  const d = sorting;
  if (!d) return;
  const r = d.sc.getBoundingClientRect(), zone = 70, top = r.top + d.bar + zone, bottom = r.bottom - d.tabs - zone;
  const v = d.y < top ? -Math.min(1, (top - d.y) / zone) : d.y > bottom ? Math.min(1, (d.y - bottom) / zone) : 0;
  if (v) d.sc.scrollTop += v * 16;
  placeSort();
  d.frame = requestAnimationFrame(sortFrame);
}
function placeSort() {
  const d = sorting, last = d.rows.length - 1;
  const dy = Math.max(d.tops[0] - d.tops[d.from], Math.min(d.tops[last] + d.rows[last].offsetHeight - d.h - d.tops[d.from],
    d.y - d.y0 + d.sc.scrollTop - d.s0));
  const mid = d.mids[d.from] + dy;
  let to = d.from;
  d.rows.forEach((row, i) => {
    let shift = 0;
    if (i > d.from && mid > d.mids[i]) { shift = -d.h; to++; }
    else if (i < d.from && mid < d.mids[i]) { shift = d.h; to--; }
    if (i !== d.from) row.style.translate = shift ? `0 ${shift}px` : "";
  });
  d.wrap.style.translate = `0 ${dy}px`;
  d.to = to;
}
// A touch that began on a handle is the drag's, not the page's scroll:
// WebKit took it over, fired pointercancel, and the row went back to
// where it was (ucoooa, 2026-12-27).
document.addEventListener("touchmove", (e) => {
  if (gripTouch || sorting) e.preventDefault();
}, { passive: false });
document.addEventListener("pointermove", (e) => {
  const g = gripTouch;
  if (g && e.pointerId === g.id) {
    const dx = Math.abs(e.clientX - g.x0), dy = Math.abs(e.clientY - g.y0);
    if (Math.max(dx, dy) < 6) return;
    if (dy > dx && !slide) startSort(g, e); else gripTouch = null;
    return;
  }
  if (!sorting || e.pointerId !== sorting.id) return;
  sorting.y = e.clientY;
}, { passive: true });
function sortEnd(e) {
  if (gripTouch?.id === e.pointerId) gripTouch = null;
  const d = sorting;
  if (!d || e.pointerId !== d.id) return;
  // Where it was let go decides, even if no frame ran since the last move;
  // a pointercancel (the system taking the touch) keeps that place too,
  // it does not put the row back.
  if (e.type !== "pointercancel" && e.clientY) { d.y = e.clientY; placeSort(); }
  cancelAnimationFrame(d.frame);
  sorting = null;
  const moved = d.to > d.from ? d.rows.slice(d.from + 1, d.to + 1) : d.rows.slice(d.to, d.from);
  const by = moved.reduce((n, r) => n + r.offsetHeight, 0) * (d.to > d.from ? 1 : -1);
  d.wrap.classList.add("drop");
  d.wrap.style.translate = `0 ${by}px`;
  d.rows.forEach((row, i) => { if (i !== d.from && !moved.includes(row)) row.style.translate = ""; });
  // The new order is kept and saved now, not after the drop animation:
  // a poll redrawing meanwhile showed the old order, and the row seemed
  // to go back (ucoooa, 2026-12-27).
  if (d.to !== d.from) {
    const urls = d.rows.map((row) => row.dataset.url);
    urls.splice(d.to, 0, ...urls.splice(d.from, 1));
    const at = new Map(urls.map((u, i) => [u, i]));
    // Those turned off keep their place after them.
    C.sources = [...C.sources].sort((a, b) => (at.get(a.url) ?? urls.length) - (at.get(b.url) ?? urls.length));
    act("sources_order", { urls: C.sources.map((s) => s.url) }).then(async (r) => {
      if (r.ok) await loadCatalog();   // the saved order, as BariStore has it
      else { toast(r.message, true); loadCatalog(); }
    });
  }
  setTimeout(() => {
    d.list.classList.remove("sorting");
    d.wrap.classList.remove("lifted", "drop");
    d.rows.forEach((row) => { row.style.translate = ""; });
    render();
  }, calm.matches ? 0 : 200);
}
document.addEventListener("pointerup", sortEnd);
document.addEventListener("pointercancel", sortEnd);

// ---------------------------------------------------------------- swiping a row
/** A row swiped toward its start stays open on its buttons (Disable, Remove; a disabled source has Remove);
 *  swiped most of the way, it asks to remove the source at once (owner, 1.4.0-alpha.4). A tap elsewhere, or on the
 *  open row, closes it. Swiped toward the back it is the page's swipe (back), as from the screen's edge. */
let openSwipe = null, rowSwipe = null;
function closeSwipe() {
  openSwipe = null;
  document.querySelectorAll(".swipe.open").forEach((w) => w.classList.remove("open"));
}
document.addEventListener("touchstart", (e) => {
  const row = e.target.closest?.(".swipe > .slide");
  if (openSwipe && !e.target.closest?.(".swipe.open")) closeSwipe();
  const x = e.touches[0]?.clientX ?? 0;
  rowSwipe = row && e.touches.length === 1 && !sorting && x >= EDGE
    ? { row, x0: x, y0: e.touches[0].clientY, x: 0, on: false, open: row.parentNode.classList.contains("open") } : null;
}, { passive: true });
document.addEventListener("touchmove", (e) => {
  const d = rowSwipe;
  if (!d || e.touches.length !== 1) return;
  if (sorting) { rowSwipe = null; return; }       // its handle took it up or down
  const dx = e.touches[0].clientX - d.x0, dy = e.touches[0].clientY - d.y0;
  if (!d.on) {
    if (Math.abs(dy) > 8 && Math.abs(dy) > Math.abs(dx)) { rowSwipe = null; return; }
    if (Math.abs(dx) < 8) return;
    if (dx > 0 && !d.open) { rowSwipe = null; return; }
    // From where it turned into a swipe: the row does not jump by the slop. Its sizes are read once: a read at
    // every move made the page lay itself out again.
    const wrap = d.row.parentNode;
    d.on = true;
    d.x0 = e.touches[0].clientX;
    d.w = d.row.offsetWidth;
    d.aw = parseFloat(wrap.style.getPropertyValue("--aw")) || 88;
    d.base = d.open ? -d.aw : 0;
    d.row.classList.remove("press");
    clearTimeout(wrap.settled);
    wrap.classList.remove("settle");
    wrap.classList.add("drag");
  }
  e.preventDefault();
  const x = Math.min(0, d.base + e.touches[0].clientX - d.x0), full = -x > d.w * 0.6;
  if (full !== d.full) { d.full = full; d.row.parentNode.classList.toggle("full", full); if (full) haptic(); }
  d.x = x;
  d.row.style.translate = `${x}px 0`;
}, { passive: false });
const endRowSwipe = () => {
  const d = rowSwipe;
  rowSwipe = null;
  if (!d?.on) return;
  const wrap = d.row.parentNode;
  wrap.classList.remove("drag", "full");
  wrap.classList.add("settle");
  wrap.settled = setTimeout(() => wrap.classList.remove("settle"), 350);
  d.row.style.translate = "";
  d.row.dataset.swiped = Date.now();
  if (d.full) { openSwipe = wrap.dataset.url; wrap.classList.add("open"); wrap.querySelector(".rowacts .del").click(); }
  else if (-d.x > 44) { openSwipe = wrap.dataset.url; wrap.classList.add("open"); }
  else if (wrap.classList.contains("open")) closeSwipe();
  if (heldRender) render();
};
document.addEventListener("touchend", endRowSwipe);
document.addEventListener("touchcancel", endRowSwipe);
document.addEventListener("click", (e) => {
  const row = e.target.closest?.(".swipe > .slide");
  if (row && (row.parentNode.classList.contains("open") || Date.now() - (+row.dataset.swiped || 0) < 500)) {
    e.stopPropagation(); e.preventDefault(); closeSwipe();
  }
}, true);
