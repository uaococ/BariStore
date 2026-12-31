"use strict";
// ---------------------------------------------------------------- my apps
const installedOf = (id) => (S.installed || []).find((x) => x.bundle_id === id);
const updatesCount = () => moduleUpdates().length + (S.updates || []).length;
/** An installed app's row: its icon, its name and version, and a pill with the days it has left (a tap
 *  refreshes it, owner, 2026-12-23); with a newer version out, the pill says Update and the version
 *  line shows both. On the Apps page the shelves are a two-column grid instead (ucoooa, 2026-12-30,
 *  scheme B2): icon, name on one line and the pill under it where the version was, no version shown;
 *  the pill's every state and tap are the row's own. A module's folder page keeps the row. */
let expiryTimer;
function watchExpiry() {
  clearTimeout(expiryTimer);
  if (tab !== "apps" || cur().kind !== "home") return;
  const now = Date.now();
  const next = (S.installed || []).reduce((at, i) => i.expires * 1000 > now ? Math.min(at, i.expires * 1000) : at, Infinity);
  if (next - now <= 60000) expiryTimer = setTimeout(refreshTimes, next - now + 10);
}
function refreshTimes() {
  if (!document.hidden && booted && !closed && S && tab === "apps" && ["home", "appids"].includes(cur().kind)) render();
}
/** Refreshing (owner, 2026-12-23): the days go, a spinner turns in the pill and its green
 *  fills from the left with the task's progress; done, the days are back and a toast says how
 *  it went. Refresh all (the Apple ID shelf alone, owner, 2026-12-24): one account's apps
 *  quick-refresh in one pass, so their pills turn together and finish together (ucoooa,
 *  2026-12-29); an app signed again takes its own turn, waiting ones dimmed. */
function pillState(i) {
  const task = S?.task;
  if (!task || task.done) return null;
  if (task.action === "refresh_all" || task.action === "refresh") {
    const state = task.apps?.[i.bundle_id];
    if (state) return { task, state };
    if (task.action === "refresh" && task.app === i.bundle_id) return { task, state: "busy" };
    return null;
  }
  if (task.action === "update_app" && task.app === i.bundle_id) return { task, state: "busy" };
  return null;
}
const pillAsked = new Set();
async function pillAct(id, action, extra) {
  if (pillAsked.has(id)) return;
  pillAsked.add(id); render();
  const r = await act(action, { bundle_id: id, ...extra });
  pillAsked.delete(id);
  if (!r.ok) toast(r.message, true);
  render();
}
function mineRow(i, cell = false) {
  const left = appLeft(i);
  const update = (S.updates || []).find((u) => u.bundle_id === i.bundle_id);
  const busy = pillState(i);
  const updating = busy?.task.action === "update_app";
  const pill = pillAsked.has(i.bundle_id) && !busy
    ? update
      ? `<button class="get upd busy" aria-label="${t("Updating apps")}" disabled><span class="capspin"></span></button>`
      // Spinner alone from the tap (ucoooa, 2026-12-30): no "Refreshing…" words flashing
      // before the task state lands and the busy pill shows the spinner alone anyway.
      : `<button class="get days ${left ? left.cls : ""} busy" aria-label="${t("Refreshing…")}" disabled><span class="capspin"></span></button>`
    : busy?.state === "busy"
    ? `<button class="get ${updating ? "upd" : `days ${left ? left.cls : ""}`} busy" aria-label="${t(updating ? "Updating apps" : "Refreshing…")}" disabled>
        <span class="fillbar" data-key="fill" style="width:${busy.task.pct || 0}%"></span><span class="capspin"></span></button>`
    : busy?.state === "waiting"
    ? `<button class="get days waiting ${left ? left.cls : ""}" aria-label="${t("Refreshing…")}" disabled>${left ? esc(left.pill) : t("Refresh")}</button>`
    : update
    ? `<button class="get upd" data-id="${esc(i.bundle_id)}" data-offer="${esc(update.offer)}" data-name="${esc(i.name)}"
        aria-label="${t("Update")}" onclick="event.stopPropagation();pillAct(this.dataset.id,'update_app',{name:this.dataset.name,offer:this.dataset.offer})">${t("Update")}</button>`
    : i.options.keep_signature
    ? (left ? `<span class="get days ${left.cls}">${esc(left.pill)}</span>` : "")
    : `<button class="get days ${left ? left.cls : ""}" data-id="${esc(i.bundle_id)}" data-name="${esc(i.name)}"
        aria-label="${t("Refresh")}" onclick="event.stopPropagation();refreshApp(this.dataset.id, this.dataset.name)">${left ? esc(left.pill) : t("Refresh")}</button>`;
  if (cell) return `${iconHtml(i, "i44")}<div class="grow cellcol"><div class="ell b" dir="auto">${esc(i.name)}</div>${pill}</div>`;
  return `<button class="rowopen">${iconHtml(i)}<div class="grow approw"><div class="ell b" dir="auto">${esc(i.name)}</div>
    <div class="ell small verline${update ? " updline" : " muted"}">${update ? t("New version found: {0}", ver(update.to)) : ver(i.version)}</div></div></button>${pill}`;
}
function refreshApp(id, name) { pillAct(id, "refresh", { name }); }
/** Refresh all says so at once (ucoooa, 2026-12-26): the cycle icon starts turning and the button
 *  stops taking taps in the tap itself, before BariStore's task state comes back; from then the task
 *  carries it (the shelf below), and its end, or the ask refused, brings the still icon back,
 *  tappable again (ucoooa, 2027-01-01). `act` answers when the task starts, not when it ends, so
 *  the asked flag only covers that gap. */
let refreshAllAsked = false;
async function refreshAll(button) {
  if (refreshAllAsked) return;
  refreshAllAsked = true;
  button.disabled = true;
  button.classList.add("spinning");
  button.setAttribute("aria-label", t("Refreshing…"));
  haptic();
  const r = await act("refresh_all");
  refreshAllAsked = false;
  if (!r.ok) toast(r.message, true);
  render();
}
/** Apps' search (ucoooa, 2026-12-27): Source's pill search box under the title, filtering the
 *  installed apps as it is typed, by name or identifier; the shelves and their order stay,
 *  a shelf with no match is not shown, and module folders and the device matches wait until
 *  the search is cleared. Refresh all sits at the title's right (ucoooa, 2026-12-27) and
 *  refreshes the Apple ID shelves alone, in their shown order (app.refresh_all); a
 *  certificate app's own pill still refreshes it. */
function mineMatches(i, q) {
  q = (q || "").trim().toLowerCase();
  return !q || [i.name, i.bundle_id, i.original_id].some((x) => (x || "").toLowerCase().includes(q));
}
function searchedMine(q) {
  const p = cur();
  p.q = q; p.shown = BATCH;
  morph($("#mineresults"), mineResults(p));
}
function mineResults(p) {
  const list = (S.installed || []).slice().sort(byName);
  const q = (p.q || "").trim();
  const shown = q ? list.filter((i) => mineMatches(i, q)) : list;
  // Two shelves (owner, 2026-12-24): the Apple ID's apps above, a
  // certificate's below (the record's signer: an certificate serial,
  // else the Apple ID, as the detail pill tells them apart), each by name
  // alone (ucoooa, 2026-12-26); an empty shelf is not shown.
  // LiveContainer first in the Apple ID shelf when it is there (owner,
  // 2026-12-24), the rest by name. It is told by the last
  // segment of its Bundle ID being "livecontainer", whatever the rest
  // of the identifier is (owner, 2026-12-24); the original identifier
  // is looked at too, since an Apple ID install's own identifier ends
  // in the team instead.
  const lcFirst = (i) => [i.bundle_id, i.original_id]
    .some((id) => (id || "").split(".").pop().toLowerCase() === "livecontainer");
  const apple = shown.filter((i) => !i.signer && !i.options.keep_signature)
      .sort((a, b) => lcFirst(b) - lcFirst(a) || byName(a, b)),
    cert = shown.filter((i) => i.signer),
    signed = shown.filter((i) => !i.signer && i.options.keep_signature);
  // One card per Apple ID (ucoooa, 2026-12-27): the title is "Apple ID"
  // and the account's email, the card that account's apps alone, in the
  // accounts' own order; an app whose account is signed out keeps a card
  // of its own after them, titled "Apple ID" alone. Each head's right
  // says how many apps the card holds in all (ucoooa, 2026-12-27): the
  // whole shelf's count, not the search's matches.
  const appleAll = list.filter((i) => !i.signer && !i.options.keep_signature);
  const cards = [];
  for (const k of S.accounts || []) {
    const apps = apple.filter((i) => i.team === k.team);
    if (apps.length) cards.push({ title: `${t("Apple ID")} · <span class="headsub">${esc(k.email)}</span>`, apps,
      total: appleAll.filter((i) => i.team === k.team).length });
  }
  for (const i of apple) {
    if ((S.accounts || []).some((k) => k.team === i.team)) continue;
    let card = cards.find((c) => c.team === i.team);
    if (!card) cards.push(card = { title: t("Apple ID"), team: i.team, apps: [],
      total: appleAll.filter((x) => x.team === i.team).length });
    card.apps.push(i);
  }
  // One card per certificate too (ucoooa, 2026-12-30): its head is
  // "Certificate" and the certificate's Bundle ID, tapped to copy it
  // whole; an app whose certificate is gone keeps a card titled
  // "Certificate" alone, after them. Counts as the Apple ID cards'.
  const certAll = list.filter((i) => i.signer);
  const certCards = [];
  for (const c of S.setup.certificates || []) {
    const apps = cert.filter((i) => i.signer === c.serial);
    if (apps.length) certCards.push({
      title: `<span class="ell certhead"><span>${t("Certificate")} ·&nbsp;</span><button class="certbid headsub ell" dir="ltr" data-v="${esc(c.app_id)}" onclick="copyValue(this.dataset.v)">${esc(c.app_id)}</button></span>`,
      apps, total: certAll.filter((i) => i.signer === c.serial).length });
  }
  const goneCert = cert.filter((i) => !(S.setup.certificates || []).some((c) => c.serial === i.signer));
  if (goneCert.length) certCards.push({ title: `<span class="ell">${t("Certificate")}</span>`, apps: goneCert,
    total: certAll.filter((i) => !(S.setup.certificates || []).some((c) => c.serial === i.signer)).length });
  const other = q ? [] : S.other_apps || [];
  const row = (i) => `<div class="li tap cell" data-id="${esc(i.bundle_id)}">${mineRow(i, true)}</div>`;
  const shelf = (title, apps, total) => apps.length
    ? `<div class="sechead">${title}<span class="seccount">${plural(total, "app")}</span></div>
       <div class="card apps mine grid">${batched(apps, p, row)}</div>` : "";
  const folders = q ? "" : moduleFolders();
  // No LiveContainer row of its own (owner, 2026-12-24): tapping its app
  // row in the Apple ID shelf opens its page; the long press keeps the menu.
  if (q && !shown.length)
    return `<div class="card apps mine" style="margin-top:12px"><div class="empty">${t("No apps match.")}</div></div>`;
  return `${cards.map((c) => shelf(`<span class="ell">${c.title}</span>`, c.apps, c.total)).join("")}
    ${certCards.map((c) => shelf(c.title, c.apps, c.total)).join("")}${shelf(`<span class="ell">${t("Its own signature")}</span>`, signed,
      list.filter((i) => !i.signer && i.options.keep_signature).length)}
    ${folders ? `<div class="card apps mine" style="margin-top:12px">${folders}</div>` : ""}
    ${!list.length && !folders && !other.length ? `<div class="card apps mine" style="margin-top:12px"><div class="empty">${t("No apps installed yet")}</div></div>` : ""}
    ${other.length ? otherApps(other, p.otherOpen) : ""}`;
}
VIEWS.home_apps = (p) => {
  const refreshingAll = refreshAllAsked || (S.task && !S.task.done && S.task.action === "refresh_all");
  const refresh = (S.installed || []).some((i) => !i.signer && !i.options.keep_signature)
    ? `<button class="refreshall${refreshingAll ? " spinning" : ""}" ${refreshingAll ? "disabled" : ""} aria-label="${t(refreshingAll ? "Refreshing…" : "Refresh all")}" onclick="refreshAll(this)">${ic("cycle")}</button>` : "";
  return `<div class="large"><h1>${t("Apps")}</h1>${refresh}</div>
    <label class="searchbox pill">${ic("search")}<input id="mineq" type="text" inputmode="email" enterkeyhint="search" onkeydown="if(event.key==='Enter')this.blur()" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false"
      placeholder="${t("Search apps")}" value="${esc(p.q || "")}" oninput="this.parentElement.querySelector('.clearq').hidden = !this.value; searchedMine(this.value)"><button type="button" class="clearq" aria-label="${t("Clear")}" ${p.q ? "" : "hidden"} onclick="const i=this.parentElement.querySelector('input');i.value='';i.dispatchEvent(new Event('input'));i.focus()">${ic("x")}</button></label>
    <div id="mineresults">${mineResults(p)}</div>`;
};
/** A home pulled down at its top (owner, 2026-12-23): Apps checks for updates (the sources read
 *  again and BariStore's own newer build looked for, nothing refreshed; an app with a newer version
 *  then says Update in its pill), Source refreshes the sources alone, Setting checks for a newer
 *  BariStore alone (owner, 2026-12-24). */
let pull = null, checkingUpdates = false;
const PULL_AT = 64;
function pullLayer() {
  return (tab === "apps" || tab === "source" || tab === "setting") && stack().length === 1 && cur().kind === "home" && !overlayParts() && !exitOpen && !closed
    ? topLayer() : null;
}
function pullShow(layer, dy, spinning) {
  const pc = layer.querySelector(".pc");
  let mark = layer.querySelector(".pullmark");
  if (!mark) {
    mark = document.createElement("div");
    mark.className = "pullmark";
    mark.innerHTML = '<span class="spin"></span>';
    layer.appendChild(mark);
  }
  const shown = spinning ? 44 : Math.min(dy * .55, 84);
  pc.style.transform = shown ? `translateY(${shown}px)` : "";
  pc.style.transition = pull?.held || spinning ? "" : "transform .25s ease";
  mark.style.opacity = Math.min(1, shown / 44);
  mark.style.transform = `translateY(${shown - 44}px)`;
  mark.firstChild.style.animationPlayState = spinning || dy >= PULL_AT ? "running" : "paused";
  if (!shown) setTimeout(() => { if (!pull && !checkingUpdates) { mark.remove(); pc.style.transform = ""; pc.style.transition = ""; } }, 260);
}
document.addEventListener("touchstart", (e) => {
  pull = null;
  if (e.touches.length !== 1 || checkingUpdates || !S || !booted) return;
  const layer = pullLayer();
  if (!layer || layer.firstChild.scrollTop > 0) return;
  const t = e.touches[0];
  pull = { layer, tab, x0: t.clientX, y0: t.clientY, dy: 0, held: true, told: false };
}, { passive: true });
document.addEventListener("touchmove", (e) => {
  const g = pull;
  if (!g || e.touches.length !== 1) return;
  const t = e.touches[0], dy = t.clientY - g.y0, dx = t.clientX - g.x0;
  if (dy <= 0 || Math.abs(dx) > dy) { if (g.dy) pullShow(g.layer, 0); pull = null; return; }
  if (g.layer.firstChild.scrollTop > 0) { pull = null; return; }
  e.preventDefault();
  g.dy = dy;
  if (dy >= PULL_AT && !g.told) { g.told = true; haptic(); }
  if (dy < PULL_AT) g.told = false;
  pullShow(g.layer, dy);
}, { passive: false });
function pullEnd() {
  const g = pull;
  pull = null;
  if (!g || !g.dy) return;
  if (g.dy < PULL_AT) { pullShow(g.layer, 0); return; }
  checkingUpdates = true;
  pullShow(g.layer, PULL_AT, true);
  (g.tab === "source" ? refreshSources() : g.tab === "setting" ? checkSelf() : checkUpdates()).finally(() => {
    checkingUpdates = false;
    if (g.layer.isConnected) pullShow(g.layer, 0);
  });
}
document.addEventListener("touchend", pullEnd, { passive: true });
document.addEventListener("touchcancel", pullEnd, { passive: true });
/** Source pulled down at its top refreshes the sources (owner, 2026-12-23): every source
 *  read again and the list redrawn, nothing else checked or refreshed. */
async function refreshSources() {
  const r = await act("refresh_sources");
  await loadCatalog();
  if (!r.ok) { toast(r.message, true); return; }
  toast(t("Refreshed."));
  render();
}
async function checkUpdates() {
  const r = await act("check_updates");
  if (mods.enabled) await moduleCall("check");
  await loadCatalog();
  if (!r.ok) { toast(r.message, true); return; }
  if (S.self?.state === "available") toast(t("BariStore update available."));
  else {
    const n = (S.updates || []).length + moduleUpdates().length;
    toast(n ? plural(n, "update available", "updates available") : t("No updates."));
  }
  render();
}
/** Device matches without an installation record have no refresh or delete actions. */
function otherApps(apps, open) {
  return `<div class="card apps" style="margin-top:14px">
    <button class="li tap" aria-expanded="${!!open}" onclick="toggleSection(this,'otherOpen')">
      ${sq("grid")}<span class="grow t">${t("Also on this device")}</span>
      <span class="val">${apps.length}</span>${ic("right", "chev turn" + (open ? " on" : ""))}</button>
    ${open ? `<div class="open">${apps.map((a) =>
      `<div class="li"><div class="grow approw"><div class="ell b" dir="auto">${esc(a.name || a.bundle_id)}</div>
        <div class="ell muted small" dir="ltr">${esc(a.bundle_id)}</div></div></div>`).join("")}</div>` : ""}</div>
    ${open ? foot(t("Reinstall with the same App ID to register in BariStore.")) : ""}`;
}
// ---------------------------------------------------------------- in LiveContainer
/** One LiveContainer copy's apps (lcapps.py): read on the device each time its page opens, its last list shown meanwhile.
 *  One tap opens one with JIT: LiveContainer starts under the debugger with it (owner, 1.4.0-alpha.3). Its shared
 *  apps (in its app group) cannot be read, nor are its hidden or locked ones shown. */
OPEN.lcapps = (p) => {
  p.loading = true; p.error = "";
  act("lc_apps", { bundle_id: p.id }).then((r) => { p.loading = false; if (!r.ok) p.error = r.message || "LiveContainer could not be read."; render(); });
};
/** This copy's apps alone (ucoooa, 2026-12-28): another copy's list never shows here. */
const lcApps = (lc) => (S.lc_apps?.[lc]?.apps || []).slice().sort(byName);
/** The sources' app with this identifier, in any case. */
const catalogApp = (id) => { const want = String(id || "").toLowerCase(); return C.apps.find((a) => String(a.bundle_id || "").toLowerCase() === want); };
/** A LiveContainer app with its source's icon when a source has it, which is big and drawn as the page's own shape
 *  cuts it; else the app's own (owner, 1.4.0-alpha.4: the one LiveContainer draws for its list looked poor here). */
const lcPic = (a) => { const c = catalogApp(a.bundle_id); return c?.icon ? { name: a.name, icon: c.icon } : a; };
const lcAppOf = (id, lc) => (S.lc_apps?.[lc]?.apps || []).find((a) => a.bundle_id === id);
function lcJit(id, name, lc) { haptic(); act("jit", { bundle_id: id, name, lc: true, lc_id: lc }).then((r) => { if (!r.ok) toast(r.message, true); }); }
/** A newer version a source offers, sent through LiveContainer's own install. */
function lcUpdate(b) {
  const { name, id, offer } = b.dataset;
  const lc = cur().lc || cur().id;
  const update = lcAppOf(id, lc)?.update;
  if (!update || offer !== update.offer) return toast("This version is no longer offered.", true);
  const send = ({ key, version, offer }) => actShown("lc_install", { key, version, offer, name, lc });
  const list = update.choices;
  if (!list) return send(update);
  ask({ title: t("Choose a version"), message: name, picks: list.map((v) => () => send(v)),
    html: `<div class="signers">${list.map((v, i) => `<button class="signer" onclick="picked(${i})" ${v.eligible ? "" : "disabled"}>
      <div class="grow"><div class="b" dir="auto">${esc(v.name)} · ${ver(v.to)}</div>
      <div class="muted small" dir="auto">${esc(v.source)}</div></div></button>`).join("")}</div>` });
}
/** Update, in words everywhere: capsules carry text only, no icon (owner, 2026-12-25). */
const lcUpdateBtn = (a) => `<button class="get fill" data-id="${esc(a.bundle_id)}" data-offer="${esc(a.update.offer)}" data-name="${esc(a.name)}"
  onclick="event.stopPropagation();lcUpdate(this)">${t("Update")}</button>`;
// Links copied by the user are launch shortcuts, separate from the device scan.
function addLcLink(label = "", url = "", error = "") {
  ask({ title: t("Add launch link"), message: error || t("In LiveContainer, hold the app and copy its launch URL."),
    html: `<input class="field" id="lcurl" dir="ltr" type="text" inputmode="email" autocomplete="off" autocorrect="off" spellcheck="false" autocapitalize="none"
        placeholder="livecontainer://…" aria-label="LiveContainer URL" value="${esc(url)}">
      <input class="field" id="lcname" inputmode="email" maxlength="80" placeholder="${t("Name (optional)")}" aria-label="${t("Name (optional)")}" value="${esc(label)}">`,
    ok: "Add", check: () => {
      label = $("#lcname").value.trim(); url = $("#lcurl").value.trim();
      if (!url) { toast("Enter the LiveContainer link.", true); $("#lcurl").focus(); }
      return !!url;
    },
    run: async () => {
      const p = cur(), r = await act("lc_link_add", { url, label });
      if (!r.ok && cur() === p && !alertBox) addLcLink(label, url, t(r.message));
    } });
}
function removeLcLink(id) {
  ask({ title: t("Remove link?"), message: t("The app stays in LiveContainer."), danger: true, ok: "Remove",
    run: () => actShown("lc_link_remove", { id }) });
}
function lcLinks() {
  if (!S.lc_links?.length) return "";
  return `${lab(t("Saved links"))}<div class="card ics">${S.lc_links.map((entry) => `<div class="li">
    <button class="rowopen" data-id="${esc(entry.id)}" onclick="actShown('lc_link_open',{id:this.dataset.id},false)">
      ${sq("link")}<span class="grow ell" dir="auto">${esc(entry.name)}</span></button>
    <button class="circ" aria-label="${t("Remove")}" data-id="${esc(entry.id)}" onclick="removeLcLink(this.dataset.id)">${ic("x")}</button>
    </div>`).join("")}</div>`;
}
/** While LiveContainer is read, it says so in the list, with a spinner, and nowhere else (owner, 1.4.3: it said so
 *  above the list too). An app with an update has Update beside JIT (owner, 1.4.3: only its page had it). */
VIEWS.lcapps = (p) => {
  const apps = lcApps(p.id);
  const error = !p.loading && p.error
    ? `<div class="foot" style="padding-top:0">${esc(tr(p.error))} <button class="textbtn" onclick="OPEN.lcapps(cur());render()">${t("Try again")}</button></div>` : "";
  const rows = batched(apps, p, (a) => `<div class="li tap"><button class="rowopen" data-lc="${esc(a.bundle_id)}" onclick="push({kind:'lcapp',id:this.dataset.lc,lc:cur().id})">
      ${iconHtml(lcPic(a))}<div class="grow approw"><div class="ell b" dir="auto">${esc(a.name)}</div>${a.update
        ? `<div class="ell vers small verline updline">${t("New version found: {0}", ver(a.update.to))}</div><div class="ell vers muted small verline">${t("Now {0}", ver(a.version || "?"))}</div>`
        : `<div class="ell muted small verline">${ver(a.version)}</div>`}</div></button>
      ${a.update ? lcUpdateBtn(a) : ""}
      <button class="get" data-id="${esc(a.bundle_id)}" data-name="${esc(a.name)}" onclick="event.stopPropagation();lcJit(this.dataset.id, this.dataset.name, cur().id)">JIT</button></div>`);
  const reading = rows || S.lc_links?.length ? `<div class="li reading"><span class="spin"></span><div class="grow muted">${t("Reading LiveContainer…")}</div></div>`
    : `<div class="empty"><div style="position:relative;height:40px"><span class="spin"></span></div>${t("Reading LiveContainer…")}</div>`;
  return pageHtml(t("In LiveContainer"), `${lcLinks()}${error}
    <div class="card apps" style="margin-top:${error || S.lc_links?.length ? 12 : 0}px">${p.loading ? reading : ""}${rows || (p.loading || error || S.lc_links?.length ? "" : `<div class="empty">${t("No apps detected.")}</div>`)}</div>
    ${foot(t("Add shared apps with +. Saved links open in LiveContainer and are not checked for updates."))}`,
    `<button class="circ addplus" onclick="addLcLink()" aria-label="${t("Add launch link")}">${ic("plus")}</button>`);
};
/** A row of an app's details: what it is, then its value. */
const line = (k, v) => `<div class="li"><div class="grow muted">${k}</div><div class="small" style="max-width:62%;overflow-wrap:anywhere;text-align:end">${v}</div></div>`;
const versionLine = (value) => value ? line(t("Version"), ver(value)) : "";
function showIdentifiers(ids) {
  inform({ title: ids.length > 1 ? t("App IDs") : t("Identifier"),
    html: ids.map((id) => `<div class="cmd"><code dir="ltr">${esc(id)}</code>
      <button class="get" data-t="${esc(id)}" onclick="copyText(this.dataset.t)">${t("Copy")}</button></div>`).join("") });
}
function identifierRow(ids, label = ids.length > 1 ? t("App IDs") : "App ID") {
  return `<button class="li tap" data-ids="${esc(JSON.stringify(ids))}" onclick="showIdentifiers(JSON.parse(this.dataset.ids))">
    <span class="muted">${label}</span><span class="grow ell small" style="text-align:end">${ver(ids[0])}</span>
    ${ids.length > 1 ? `<span class="small muted">+${ids.length - 1}</span>` : ""}${chev()}</button>`;
}
/** An app in LiveContainer: its head as an app's page in Featured has it (owner, 1.4.3: its buttons were not under
 *  its name, nor centred): the icon beside its name, Open with JIT wide under them, Open small. */
VIEWS.lcapp = (p) => {
  const a = lcAppOf(p.id, p.lc);
  if (!a) return navBar() + `<div class="empty" style="padding-top:20vh">${t("LiveContainer no longer has this app.")}</div>`;
  const command = "baristore openjit lc " + a.bundle_id;
  const auto = a.lc_script ? t("LiveContainer's") : JIT_NAMES.universal;
  const lcApp = catalogApp("com.kdt.livecontainer");
  const jit = `data-id="${esc(a.bundle_id)}" data-name="${esc(a.name)}" onclick="lcJit(this.dataset.id, this.dataset.name, cur().lc)"`;
  return navBar(appBarMid(lcPic(a), a.name), `<button class="get fill late" ${jit}>JIT</button>`)
    + `<div class="dhead ins" id="dhead">${iconHtml(lcPic(a), "i140")}<div class="col"><h1 dir="auto">${esc(a.name)}</h1>
      <div class="acts"><button class="btn dl" ${jit}>${ic("bolt")}<span class="ell">${t("Open with JIT")}</span></button>
        <button class="lclink" data-f="${esc(a.folder)}" onclick="act('lc_open',{folder:this.dataset.f,lc_id:cur().lc}).then((r) => { if (!r.ok) toast(r.message, true); })">${lcApp ? iconHtml(lcApp, "i20") : ic("box")}<span class="ell">${t("Open")}</span></button>
      </div></div></div>
    ${a.update ? `${lab(t("Update"))}<div class="card"><div class="li"><div class="grow"><div class="updline">${t("New version found: {0}", ver(a.update.to))}</div>
      <div class="muted small">${t("Now {0}", ver(a.version || "?"))}</div></div>${lcUpdateBtn(a)}</div></div>
      ${foot(t("LiveContainer downloads and installs it."))}` : ""}
    ${lab("JIT")}<div class="card">${jitScriptRow("lc:" + a.bundle_id, auto)}</div>
    ${foot(t("Automatic: the script LiveContainer keeps for the app, else Universal, which answers what the app asks through LiveContainer."))}
    ${lab(t("Shortcut"))}<div class="card"><div class="li"><div class="cmd" style="flex:1;margin:0"><code>${esc(command)}</code>
      <button class="get" data-t="${esc(command)}" onclick="copyText(this.dataset.t)">${t("Copy")}</button></div></div></div>
    ${foot(t("For Execute Command in a Shortcut, as Setting › Shortcuts › Open with JIT shows."))}
    ${lab(t("About this app"))}<div class="card">${versionLine(a.version)}${identifierRow([a.bundle_id], t("Identifier"))}${line(t("Launch with JIT"), a.jit ? t("On") : t("Off"))}</div>`;
};
// A touch held (or a right click) opens an app's menu, the device's tap with it.
let holdTimer = 0, held = null;
document.addEventListener("pointerdown", (e) => {
  const row = e.target.closest?.(".mine .li[data-id]");
  if (!row || e.target.closest(".get")) return;
  held = { row, x: e.clientX, y: e.clientY, fired: false };
  clearTimeout(holdTimer);
  holdTimer = setTimeout(() => { if (held?.row === row) { held.fired = true; letGo(true); openMenu(row); } }, 300);
}, { passive: true });
document.addEventListener("pointermove", (e) => {
  if (held && !held.fired && Math.hypot(e.clientX - held.x, e.clientY - held.y) > 10) { clearTimeout(holdTimer); held = null; }
}, { passive: true });
document.addEventListener("pointercancel", () => { clearTimeout(holdTimer); held = null; }, { passive: true });
// Let go before the hold: no menu (a tap on the row's edge gets no click to cancel with).
document.addEventListener("pointerup", () => {
  if (held && !held.fired) { clearTimeout(holdTimer); held = null; }
}, { passive: true });
document.addEventListener("click", (e) => {
  // A tap on an app's row does nothing (owner, 2026-12-23): its menu is the long press.
  // LiveContainer's row alone opens its page (owner, 2026-12-24).
  const row = e.target.closest?.(".mine .li[data-id]");
  if (!row) return;
  const fired = held?.fired;
  clearTimeout(holdTimer); held = null;
  if (!fired && !e.target.closest(".get") && isLcKind(installedOf(row.dataset.id)?.kind)) push({ kind: "lcapps", id: row.dataset.id });
});
document.addEventListener("contextmenu", (e) => {
  const row = e.target.closest?.(".mine .li[data-id]");
  if (!row) return;
  e.preventDefault();
  if (!menu) openMenu(row);
});
function openMenu(row) {
  haptic();
  const r = row.getBoundingClientRect();
  menu = { id: row.dataset.id, grid: row.classList.contains("cell"),
    rect: { left: r.left, top: r.top, width: r.width, height: r.height } };
  renderOverlay();
}
function closeMenu() { menu = null; renderOverlay(); }
function menuItems(i) {
  const lc = isLcKind(i.kind);
  // Installed as it is signed: BariStore cannot sign, refresh or debug it.
  const own = appButtons(i).map((b) => [b.key, b.name, "puzzle"]);
  // Copy Bundle ID sits right under Change icon (ucoooa, 2026-12-31), with the idc icon.
  if (i.options.keep_signature) return [...own, ["copyid", t("Copy Bundle ID"), "idc"], "gap", ["delete", t("Delete app"), "trash"]];
  return [["jit", "JIT", "bolt"], ["refresh", t("Refresh"), "refresh"], ["icon", t("Change icon"), "image"],
    ["copyid", t("Copy Bundle ID"), "idc"],
    ...(lc ? [["cert", t("Give it the certificate"), "cert"]] : []),
    ...(PAIRING_KINDS.includes(i.kind) ? [["pairing", t("Give it the pairing file again"), "link"]] : []),
    ...own, "gap", ["delete", t("Delete app"), "trash"]];
}
/** The row lifted where it was, its menu under it (above it near the bottom of the screen).
 *  An account row held (account.js) is the same menu: its own row lifted, Sign in again
 *  and Sign out in red under it at the left. */
function menuHtml(m) {
  const acct = m.kind === "account" ? (S.accounts || []).find((a) => a.id === m.id) : null;
  const i = acct ? null : installedOf(m.id);
  if (!acct && !i) return "";
  const items = acct ? [["reauth", t("Sign in again"), "refresh"], "gap", ["signout", t("Sign out"), "x"]] : menuItems(i), r = m.rect;
  const height = items.reduce((h, x) => h + (x === "gap" ? 8 : 47), 0);
  const room = innerHeight - 24;
  let top = r.top + r.height + 8;
  if (top + height > room) top = Math.max(16, r.top - height - 8);
  const width = menuWidth(items.filter((x) => x !== "gap").map((x) => x[1]), MENU_FONT(16.5), 32 + 20 + 16 + 48);
  // The menu's left edge lines up with the lifted row's (ucoooa, 2026-12-30), either column of
  // the grid or a full row alike; only a menu too wide to fit from there is pulled back to the
  // screen's right margin.
  const left = Math.min(Math.max(12, r.left), innerWidth - width - 12);
  const row = acct ? `${sq("person")}<span class="grow t ell b" dir="auto">${esc(acct.email)}</span>` : mineRow(i, m.grid);
  return `<div class="lift li${m.grid ? " cell" : ""}" inert style="left:${r.left}px;top:${r.top}px;width:${r.width}px;height:${r.height}px;display:flex">${row}</div>
    <div class="menu" style="left:${left}px;top:${top}px;width:${width}px">${items.map((x) => x === "gap" ? '<div class="gap"></div>'
      : `<button class="${x[0] === "delete" || x[0] === "signout" ? "bad" : ""}" onclick="menuDo('${x[0]}')">${ic(x[2])}<span class="ell">${esc(x[1])}</span></button>`).join("")}</div>`;
}
function menuDo(what) {
  if (menu?.kind === "account") {
    const id = menu.id;
    closeMenu();
    if (what === "reauth") signInAgain(id);
    else if (what === "signout") confirmSignOut(id);
    return;
  }
  const i = installedOf(menu?.id);
  closeMenu();
  if (!i) return;
  const id = i.bundle_id, name = i.name;
  if (what === "jit") actShown("jit", { bundle_id: id, name });
  else if (what === "refresh") refreshApp(id, name);
  else if (what === "icon") changeIcon(id);
  else if (what === "copyid") copyValue(id);
  else if (what === "cert") actShown("lc_certificate", { bundle_id: id, name });
  else if (what === "pairing") actShown("place_pairing", { bundle_id: id });
  else if (what === "delete") deleteApp(id, name);
  else if (what.startsWith("mod:")) pressAppButton(id, what);
}

const JIT_NAMES = { universal: "Universal", legacy: "Legacy", geode: "Geode", macios: "maciOS", detach: "Attach only" };
/** The app's JIT script, as StikDebug's: universal.js, legacy.js, Geode.js and maciOS.js answer the app's requests
 *  while it runs (an emulator, LiveContainer's apps), "Attach only" marks it debugged and lets go. Automatic:
 *  StikDebug's lists, else the requests found in the app's code (universal when it was not read); attach only on a
 *  device without TXM. */
function jitScriptRow(key, auto) {
  const saved = (S.settings.jit_scripts || {})[key] || "";
  const opt = (v, label) => `<option value="${esc(v)}"${saved === v ? " selected" : ""}>${label}</option>`;
  const own = S.scripts || [];
  return `<div class="li"><div class="grow">${t("JIT script")}</div>
    <select class="pick" data-id="${esc(key)}" onchange="setJitScript(this.dataset.id, this.value)" aria-label="${t("JIT script")}">
      <optgroup label="${t("Automatic: {0}", auto)}">${opt("", t("Automatic"))}</optgroup>${Object.entries(JIT_NAMES).map(([v, label]) => opt(v, t(label))).join("")}
      ${own.length ? `<optgroup label="${t("Imported")}">${own.map((x) => opt(x.id, esc(x.name))).join("")}</optgroup>` : ""}</select></div>`;
}
function setJitScript(id, value) {
  const m = { ...(S.settings.jit_scripts || {}) };
  if (value) m[id] = value; else delete m[id];
  saveSettings({ jit_scripts: m });
}
/** An installed app's Increased Memory Limit or its icon, after the install. Both are in the app's signature:
 *  with its IPA still here BariStore signs it again at once (its data stays); without it, the change is kept for
 *  its next signing, and nothing is downloaded for it. */
function changeApp(id, change, what) {
  const i = installedOf(id);
  if (!i) return;
  ask({ title: i.ipa ? t("Sign {0} again?", i.name) : t("Keep for {0}'s next update?", i.name),
    message: i.ipa ? t("{0} is signed and installed again with {1}. Its data and App IDs stay.", i.name, t(what))
      : t("iOS reads this from the app's signature, so {0} must be signed again for it, and BariStore no longer has its IPA. It gets {1} with its next update; Install again on its page applies it now.", i.name, t(what)),
    ok: i.ipa ? "Sign again" : "Keep it", run: async () => {
      const r = await act("app_options", { bundle_id: id, name: i.name, ...change });
      if (!r.ok || r.message !== "started") toast(r.message, !r.ok);
    } });
}
function changeIcon(id) { pickIcon((r) => changeApp(id, { icon: r.icon }, "the new icon")); }
function deleteApp(id, name) {
  ask({ title: t("Delete {0}?", name), message: "It is removed from this device with its data.", ok: "Delete", danger: true,
    run: () => actShown("delete", { bundle_id: id, name }) });
}
/** Entering App IDs asks Apple again every time (ucoooa, 2026-12-27): the answer
 *  overwrites the count kept in that account's folder. A sign-in failure waits for Sign in again. */
OPEN.appids = (p) => {
  // A sign-in failure waits for Sign in again, for its own account alone: another
  // account's page asks afresh and never shows the first one's error.
  if (appIdsSignIn && appIdsErrorFor === p.account) return;
  appIdsError = ""; appIdsErrorFor = ""; appIdsSignIn = false;
  loadAppIds(p.account);
};
/** Apple ID › App IDs: each app's and extension's, what it is under, until when.
 *  Each account has its own place in the table (ucoooa, 2026-12-27): this
 *  account's last answer is drawn at once while Apple is asked again, and
 *  another account's is never shown in its place. */
VIEWS.appids = (p) => {
  const ids = S.app_ids?.[p.account] || null;
  const error = appIdsErrorFor === p.account ? appIdsError : "";
  if (!ids || !ids.list) {
    return pageHtml(t("App IDs"), `<div class="card"><div class="empty">${error
      ? `${esc(tr(error))}<br>${appIdsSignIn ? SIGN_IN_AGAIN() : `<button class="textbtn" onclick="appIdsError='';loadAppIds(cur().account)">${t("Try again")}</button>`}` : t("Loading your App IDs…")}</div></div>`);
  }
  // A row only sinks under the finger (ucoooa, 2026-12-30): no identifier
  // sheet, no copy, no chevron.
  const rows = batched(ids.list.slice().sort((a, b) => a.expires - b.expires), p, (a) => `<div class="li tap"><div class="grow">
      <div class="ell">${esc(a.title || a.name)}${a.note ? `<span class="tag" dir="auto">${esc(tr(a.note))}</span>` : ""}</div><div class="ell muted small" dir="auto">${esc(a.identifier)}</div></div>
      <div class="small muted" style="text-align:end;flex:none">${a.app ? "" : `<div class="note" style="margin:0">${t("Not on this device")}</div>`}${a.expires ? esc(t("until {0}", dateText(a.expires))) : ""}</div></div>`);
  return pageHtml(t("App IDs"), `${ids.free ? `<div class="foot" style="padding-top:0">${t("{0} of {1} left", ids.left, ids.max)}</div>` : ""}
    <div class="card" style="margin-top:12px">${rows || `<div class="empty">${t("No App IDs yet.")}</div>`}</div>
    ${foot(t("Each app and each of its extensions needs one.") + (ids.free ? " " + t("They free up 7 days after they were made.") : ""))}`);
};
let appIdsError = "", appIdsErrorFor = "", appIdsSignIn = false, appIdsLoading = false;
/** An error only a new sign-in helps (`signin`), as the pages with its button say it. */
const signInError = (r) => r.signin ? "The saved sign-in no longer works." : r.message;
const SIGN_IN_AGAIN = () => `<button class="textbtn" onclick="actShown('reauthenticate',{id:cur().account||''})">${t("Sign in again")}</button>`;
/** A task ended, and may have signed in again: what failed for the saved sign-in is asked for again. */
function retrySignIn() {
  if (appIdsError && appIdsSignIn) { const account = appIdsErrorFor; appIdsError = ""; loadAppIds(account); }
  const p = cur();
  if (p?.kind === "certs" && p.signin) OPEN.certs(p);
}
/** The App IDs of `account`, asked of Apple whenever its page is entered:
 *  the answer lands in that account's own place in the table. */
async function loadAppIds(account) {
  if (appIdsLoading || !account) return;
  appIdsLoading = true;
  const r = await act("app_ids", { id: account });
  appIdsLoading = false;
  if (r.ok) { appIdsError = ""; appIdsErrorFor = ""; appIdsSignIn = false; }
  else {
    appIdsError = signInError(r) || "Could not load the App IDs.";
    appIdsErrorFor = account; appIdsSignIn = !!r.signin; render();
  }
  // The page moved to another account while this was asked: ask for that one now.
  const p = cur();
  if (p.kind === "appids" && p.account && p.account !== account) loadAppIds(p.account);
}
