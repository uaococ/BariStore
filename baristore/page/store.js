"use strict";
// ---------------------------------------------------------------- source
const appOf = (key) => catalogApps().find((a) => a.key === key);
function matches(a, q) {
  q = (q || "").trim().toLowerCase();
  return !q || [a.name, a.developer, a.subtitle, a.bundle_id, ...a.versions.map((v) => v.app_name),
    ...Object.values(a.by_source || {}).flatMap((f) => [f.name, f.developer, f.subtitle])]
    .some((x) => (x || "").toLowerCase().includes(q));
}
/** BariStore's installs of a store app: from its own catalog entry, or added by hand with its identifier. */
function copyOf(i, a) { if(a.module)return !!a.bundle_id && (i.ipa_id||i.original_id)===a.bundle_id; return i.store_key ? i.store_key === a.key : i.original_id === a.bundle_id; }
function copiesOf(a) { return (S.installed || []).filter((i) => copyOf(i, a)); }
function isInstalled(a) { return (S.installed || []).some((i) => copyOf(i, a)); }
/** One line about the app: its subtitle, else its description's first sentence. */
function shortText(a) {
  if (a.subtitle) return tr(a.subtitle);
  const d = plain(tr(a.description || "")).replace(/\s+/g, " ").trim();
  const first = d.split(/(?<=[.!?])\s/)[0] || d;
  return first.length > 140 ? first.slice(0, 137) + "…" : first;
}
function appMark(a) {
  return isInstalled(a) ? `<span class="good" role="img" aria-label="${t("Installed")}">${ic("check")}</span>` : chev();
}
/** The app as the source of version `i` shows it (issue 146): name, developer, subtitle,
 *  description and icon from that source where it said them, else the first source's.
 *  Display only: merging and the default version do not change. */
function asShown(a, i) {
  const v = a.versions[i == null ? defaultVersion(a) : i];
  const said = v && a.by_source?.[v.source_url];
  if (!said) return a;
  const shown = { ...a };
  for (const k of ["name", "developer", "subtitle", "description", "icon"]) if (said[k]) shown[k] = said[k];
  return shown;
}
/** The whole row opens the app's page. */
function lockup(a, { i = "", name = "", sub = "" } = {}) {
  const shown = asShown(a, i === "" ? null : +i);
  return `<button class="lock" data-key="${esc(a.key)}" data-i="${i}"
    onclick="openApp(this.dataset.key, this.dataset.i)">${iconHtml(shown)}
    <div class="grow"><div class="nm ell" dir="auto">${esc(name || shown.name)}</div><div class="ds ell" dir="auto">${esc(a.module?t("Module")+" · "+moduleById(a.module).manifest.name:sub || shortText(shown) || shown.developer || "")}</div></div>
    ${appMark(a)}</button>`;
}
/** A list shows a batch at a time: the next one when its end comes near (scrolling). */
const BATCH = 30;
const moreObserver = new IntersectionObserver((entries) => {
  for (const e of entries) {
    if (!e.isIntersecting || !e.target.isConnected) continue;
    if (!topLayer()?.contains(e.target)) continue;
    moreObserver.unobserve(e.target);
    const p = cur();
    p.shown = (p.shown || BATCH) + BATCH;
    if (p.kind === "home" && $("#homeresults")) morph($("#homeresults"), homeResults(p));
    else if (p.kind === "home" && $("#mineresults")) morph($("#mineresults"), mineResults(p));
    else if (p.kind === "source" && $("#srcapps")) morph($("#srcapps"), sourceRows(p));
    else render();
  }
}, { rootMargin: "600px 0px" });
function batched(list, p, row) {
  const shown = p.shown || BATCH;
  return list.slice(0, shown).map(row).join("") + (list.length > shown ? '<div class="more"><span class="spin"></span></div>' : "");
}
/** Source: every app in one list, in the sources' own order (owner, 2026-12-23: no categories,
 *  no news, no recommended shelf), installed ones too, marked with a check. A pill search box
 *  under the title filters the list as it is typed (owner, 2026-12-23); Add IPA is the + at
 *  the title's right. */
function homeResults(p) {
  const q = (p.q || "").trim();
  const list = q ? filteredApps(p).filter((a) => matches(a, q)) : catalogApps();
  if (q && !list.length) return statusFilter(p) + `<div class="empty">${t("No apps match.")}</div>`;
  return (q ? statusFilter(p) : "") + `<div class="card" style="margin-top:6px">${batched(list, p, (a) => lockup(a))}</div>`;
}
function searchedHome(q) {
  const p = cur();
  const show = !!q.trim() && !p.q?.trim();
  p.q = q; p.shown = BATCH;
  if (show || !q.trim()) p.filter = 0;
  morph($("#homeresults"), homeResults(p));
  if (show) revealSection($("#homeresults .chiprow"));
}
VIEWS.home_source = (p) => {
  const apps = catalogApps();
  const head = `<div class="large"><h1>${t("Source")}</h1>
    <button class="circ addplus" onclick="addIpaMenu(this)" aria-label="${t("Add IPA")}">${ic("plus")}</button></div>
    <label class="searchbox pill">${ic("search")}<input id="homeq" type="text" inputmode="email" enterkeyhint="search" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false"
      placeholder="${t("Search apps")}" value="${esc(p.q || "")}" oninput="this.parentElement.querySelector('.clearq').hidden = !this.value; searchedHome(this.value)"><button type="button" class="clearq" aria-label="${t("Clear")}" ${p.q ? "" : "hidden"} onclick="const i=this.parentElement.querySelector('input');i.value='';i.dispatchEvent(new Event('input'));i.focus()">${ic("x")}</button></label>`;
  if (!apps.length) {
    const failed = catalogFailures || offlineNow() || C.sources.some((x) => !x.off && x.error);
    if (failed && !S.refreshing) return head + `<div class="empty" style="padding-top:18vh">${t("Could not load sources.")}
      <p class="small">${srcErrors()}</p>
      <div class="btns"><button class="btn" onclick="${catalogFailures ? "loadCatalog()" : "actShown('catalog_refresh')"}">${t("Try again")}</button>
      <button class="btn sec" onclick="push({kind:'sources'})">${t("Sources")}</button></div></div>`;
    // No source added at all is said as it is, with no way onward drawn (ucoooa, 2026-12-26); sources
    // there but no app in them keeps its words and its button.
    const noneAdded = !C.sources.length && !activeModules("featured").length;
    return head + `<div class="empty" style="padding-top:18vh">${S.refreshing ? `<div style="position:relative;height:40px"><span class="spin"></span></div>${t("Loading sources…")}`
      : noneAdded ? t("No source added yet")
      : `${t("No apps.")}<div class="btns"><button class="btn sec" onclick="push({kind:'sources'})">${t("Sources")}</button></div>`}</div>`;
  }
  const errors = S.refreshing ? [] : C.sources.filter((x) => x.error);
  return head + `<div id="homeresults">${homeResults(p)}</div>`
    + `${S.refreshing ? foot(t("updating…")) : ""}`
    + `${errors.length ? `<div class="notice">${offlineNow() ? offlineText() : errors.map((x) => `${esc(x.name)}: ${esc(tr(x.error))}`).join("<br>")}</div>` : ""}`;
};
/** Search's status filter: all, not installed, installed. */
function statusFilter(p) {
  return `<div class="chiprow">${[t("All"), t("Not installed"), t("Installed")].map((title, i) => {
    const active = (p.filter || 0) === i;
    return `<button class="${active ? "on" : ""}" aria-pressed="${active}" onclick="setStatusFilter(${i})">${title}</button>`;
  }).join("")}</div>`;
}
function setStatusFilter(filter) {
  const p = cur();
  if ((p.filter || 0) === filter) return;
  p.filter = filter;
  p.shown = BATCH;
  if ($("#homeresults")) morph($("#homeresults"), homeResults(p));
  else render();
  revealSection($(".chiprow"));
}
const filteredApps = (p) => p.filter ? catalogApps().filter((a) => isInstalled(a) === (p.filter === 2)) : catalogApps();
// ---------------------------------------------------------------- an app's page
/** custom_bundle_id: a Bundle ID typed for either signing ("" the app's own): a certificate takes it
 *  exactly as typed, the Apple ID with the team appended; icon: a picture BariStore keeps for the
 *  app's icon ("": the app's own), icon_url to show it; main_profile: Use main profile (its
 *  extensions on the app's App ID and profile). */
function freshOpts() {
  return { remove_extensions: !!S.settings.remove_extensions, remove_watch: !!S.settings.remove_watch,
           increased_memory: !!S.settings.increased_memory, file_access: !!S.settings.file_access, rename: "",
           main_profile: mainProfileOn(), custom_bundle_id: "", icon: "", icon_url: "", libraries: [] };
}
/** The app of an install page: a store app, or an added IPA. */
const pageApp = (p) => p.kind === "local" ? p.ipa : asShown(appOf(p.key), p.v);
/** The version an app's page starts on: the highest stable version number; a track's (nightly, beta) when no
 *  stable one is left that its developers do not mark (owner, 1.4.0: "if the newest stable is marked outdated,
 *  nightly"). The same version from several sources: the source higher in the list wins, never the later date
 *  (ucoooa, 2026-12-27: his own source is first, so its LiveContainer is the one picked). */
function defaultVersion(a) {
  const all = a.versions.map((v, i) => ({ v, i }));
  const usable = all.filter(({ v }) => !v.warning);
  const stable = usable.filter(({ v }) => !v.channel || /^(stable|release)$/i.test(v.channel));
  const pool = stable.length ? stable : usable.length ? usable : all;
  const numbers = (v) => {
    const n = String(v.version || "").match(/\d+/g)?.map(Number) || [];
    while (n.length && n[n.length - 1] === 0) n.pop();   // 1.2 is 1.2.0
    return n;
  };
  const higher = (x, best) => {
    const a = numbers(x.v), b = numbers(best.v);
    for (let k = 0; k < Math.max(a.length, b.length); k++)
      if ((a[k] || 0) !== (b[k] || 0)) return (a[k] || 0) > (b[k] || 0);
    return false;   // the same version: the earlier source stays
  };
  return pool.reduce((best, x) => higher(x, best) ? x : best, pool[0])?.i || 0;
}
/** An app's page; from a source's apps (`from`: its address) with that source's version picked. */
function openApp(key, version) {
  const app=appOf(key);
  if(!app)return;
  if(app.ipa)return moduleOffer(app);
  push({ kind: "app", key, v: version === "" || version == null ? null : +version });
}
OPEN.app = (p) => {
  const a = appOf(p.key);
  if (!a || !S) return;
  if (p.offer) p.v = a.versions.findIndex((v) => v.offer === p.offer);
  else {
    if (p.v == null) p.v = defaultVersion(a);
    p.offer = a.versions[p.v]?.offer;
  }
  p.opts = freshOpts();
  loadIpaInfo(p);
};
function pickVersion(i) { const p = cur(); p.versionsOpen = false; p.v = i; p.offer = appOf(p.key).versions[i].offer; render(); loadIpaInfo(p); }
/** Counts the chosen version's extensions (BariStore reads only the IPA's file list). */
async function loadIpaInfo(p) {
  const { key, offer, v: version } = p;
  if (!offer || version < 0) return;
  p.info = { state: "loading" };
  const r = await act("ipa_info", { key, version, offer });
  if (p.key !== key || p.offer !== offer) return;
  p.info = r.ok ? { state: "ok", ...r.info } : { state: "error" };
  if (!r.ok) toast(r.message, true);
  render();
}
function versionPicker(a, p, v) {
  return `<div class="card adv"><button class="li tap versions" aria-expanded="${!!p.versionsOpen}" onclick="toggleSection(this,'versionsOpen')">
    <div class="grow"><div class="b ell">${t("Choose a version")}</div>
    <div class="muted small ell" dir="auto">${esc(channelName(a, v))} · ${ver(versionOf(a, v))}</div></div>
    ${ic("down", "chev flip" + (p.versionsOpen ? " up" : ""))}</button>${p.versionsOpen ? `<div class="version-list">${versionRows(a, p)}</div>` : ""}</div>`;
}
/** A size in MB with one decimal, never rounded away to 0 MB; "" when unknown. */
const sizeText = (bytes) => bytes ? (bytes / 1e6).toFixed(1) + " MB" : "";
function versionRows(a, p) {
  return `${batched(a.versions.map((x, i) => ({ x, i })), p, ({ x, i }) => `<button class="choice ${i === p.v ? "on" : ""}" aria-pressed="${i === p.v}" data-i="${i}" onclick="pickVersion(+this.dataset.i)">
      <div class="radio"></div><div class="grow"><div class="b">${esc(channelName(a, x))} <span class="muted" style="font-weight:400">${ver(versionOf(a, x))}</span></div>
      <div class="muted small" dir="auto">${esc(x.source)}${x.date ? " · " + esc(String(x.date).slice(0, 10)) : ""}${x.size ? " · " + sizeText(x.size) : ""}</div>
      ${x.warning ? `<div class="note">${esc(tr(x.warning))}</div>` : ""}</div></button>`)}`;
}
function installOptionsHtml(app, p) {
  const o = p.opts, info = p.info;
  const shown = o.icon ? { name: app.name, icon_url: o.icon_url } : app;
  const noExt = info?.state === "ok" && !info.extensions;
  const modules = installSelection(p), handled = moduleHandles(modules), ours = (k, row) => handled.has(k) ? "" : row;
  if (asSigned(modules)) return `<div class="card ics installcard">${foot(t("Keeps its own signature. No refresh needed."))}${processorRows(p)}</div>`;
  return `<div class="card ics installcard">
      ${toggleRow("opt:file_access", t("File access"), t("Shows in Files"),
        o.file_access, false, sq("folder"))}
      ${ours("remove_extensions", toggleRow("opt:remove_extensions", t("Remove extensions"), t("Widgets and share extensions will be removed"),
        o.remove_extensions, false, sq("puzzle")))}
      ${toggleRow("opt:remove_watch", t("Remove Watch App"), t("The Watch app will be removed"),
        o.remove_watch, false, sq("watch"))}
      ${toggleRow("opt:main_profile", t("Use main profile"),
        noExt ? t("This app has no extensions") : t("Extensions share the main profile to save App IDs"),
        o.main_profile && !o.remove_extensions, o.remove_extensions || noExt || !S.setup.signed_in || info?.state !== "ok", sq("idc"))}
      ${toggleRow("opt:increased_memory",t("Increased Memory Limit"),t("More memory for emulators and LiveContainer."),
        o.increased_memory, !S.setup.signed_in && !S.setup.certificates.some(c=>c.memory && c.expires*1000>Date.now()) && !o.increased_memory, sq("cpu"))}
      ${ours("rename", navRow("renameApp()", sq("idc"), t("Rename App"), esc(o.rename || app.name)))}
      ${!S.setup.signed_in && !S.setup.certificates.length ? "" :
        `<button class="li tap" onclick="changeBundleId()">${sq("idc")}<div class="grow"><div>${t("Change Bundle ID")}</div>
          <div class="muted small ell">${ver(o.custom_bundle_id || app.bundle_id)}</div></div>${chev()}</button>`}
      ${ours("icon", `<div class="li">${iconHtml(shown, "i30")}<div class="grow"><div>${t("App icon")}</div>
        <div class="muted small">${o.icon ? t("Your picture") : t("The app's own")}</div></div>
        ${o.icon ? `<button class="get" onclick="const o = cur().opts; o.icon = ''; o.icon_url = ''; render()">${t("Reset")}</button>` : ""}
        <button class="get" onclick="choosePageIcon()">${t("Choose")}</button></div>`)}
      ${(o.libraries || []).map((n) => `<div class="li">${sq("cpu")}<div class="grow"><div class="ell" dir="ltr">${esc(libraryName(n))}</div>
        <div class="muted small">${t("Loaded as the app opens. One that is not made for the app can crash it.")}</div></div>
        <button class="get" data-n="${esc(n)}" onclick="const o = cur().opts; o.libraries = o.libraries.filter((x) => x !== this.dataset.n); render()">${t("Remove")}</button></div>`).join("")}
      <button class="li tap" onclick="addLibrary()">${sq("cpu")}<div class="grow"><div>${t("Add .dylib")}</div>
        <div class="muted small">${t("Loaded as the app opens. One that is not made for the app can crash it.")}</div></div>${chev()}</button>
    ${processorRows(p)}</div>`;
}
/** Change Bundle ID: one field for either signing. Empty is the app's own identifier; typed, a
 *  certificate takes it exactly and the Apple ID takes it with the team appended. */
function bundleIdNote(value) {
  const el = $("#bundlenote"), id = value.trim();
  if (el) el.textContent = !id || /^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$/.test(id) && id.length <= 155 ? ""
    : t("Letters, digits, '-' and dots, such as com.example.app.");
}
function changeBundleId() {
  const p = cur(), o = p.opts;
  let id = "";
  ask({title: t("Change Bundle ID"),
    message: t("Empty: the app's own ID. Typed: a certificate installs it exactly as typed, the Apple ID with your team appended. Notifications may not arrive under a changed ID."),
    html: `<input id="bundleField" class="field" inputmode="email" maxlength="155" autocapitalize="none" autocorrect="off" spellcheck="false"
      value="${esc(o.custom_bundle_id || "")}" placeholder="${esc(pageApp(p).bundle_id)}" oninput="bundleIdNote(this.value)">
      <div class="muted small" id="bundlenote" style="margin-top:6px"></div>`,
    ok: t("Done"),
    check: () => { id = document.getElementById("bundleField").value.trim();
      if (!id || /^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$/.test(id) && id.length <= 155) return true;
      bundleIdNote(id); return false; },
    run: () => { o.custom_bundle_id = id; render(); },
    other: o.custom_bundle_id ? {label: t("Reset"), run: () => { o.custom_bundle_id = ""; render(); }} : null});
}
/** The install options, always shown: no fold. */
function optionsCard(app, p) {
  return installOptionsHtml(app, p);
}
/** App icon › Choose: the picture shows at once and goes with the install. */
function choosePageIcon() {
  const p = cur();
  pickIcon((r) => { p.opts.icon = r.icon; p.opts.icon_url = r.url; render(); });
}
/** Photos or Files for an app's icon. The page makes it square (the middle of the picture), 512 px, on white
 *  (iOS shows an icon's see-through parts black), and BariStore keeps it; `done` gets {icon, url}. */
function pickIcon(done) {
  pickFile("image/*", async (file) => {
    try {
      const png = await squareIcon(file);
      const r = await (await timed(T + "/api/upload-icon", { method: "POST", body: png }, 60000)).json();
      if (r.ok) done(r); else toast(r.message, true);
    } catch (e) { toast("That picture cannot be used.", true); }
  }, "file");
}
const libraryName = (kept) => kept.slice(25);
/** Add .dylib: a library file, kept by BariStore and loaded as the app opens. */
function addLibrary() {
  pickFile("*/*", async (file) => {
    if (file.size > 64 * 1024 * 1024) { toast(t("{0} is larger than 64 MB.", file.name), true); return; }
    try {
      const r = await (await timed(T + "/api/library?name=" + encodeURIComponent(file.name),
        { method: "POST", body: file }, 120000)).json();
      if (!r.ok) { toast(r.message, true); return; }
      const o = cur().opts;
      if (!o.libraries.includes(r.library)) o.libraries.push(r.library);
      render();
    } catch (e) { toast(t("Sending failed."), true); }
  }, "file");
}
function squareIcon(file) {
  return new Promise((resolve, reject) => {
    const img = new Image(), url = URL.createObjectURL(file);
    img.onload = () => {
      const side = Math.min(img.naturalWidth, img.naturalHeight), canvas = document.createElement("canvas");
      canvas.width = canvas.height = 512;
      const g = canvas.getContext("2d");
      g.fillStyle = "#fff"; g.fillRect(0, 0, 512, 512);
      g.drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, 512, 512);
      URL.revokeObjectURL(url);
      canvas.toBlob((b) => b ? resolve(b) : reject(new Error("no PNG")), "image/png");
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("not a picture")); };
    img.src = url;
  });
}
/** Whether LiveContainer is on this device, whoever installed it (the device's app list, asked when BariStore
 *  connects and with the App IDs; BariStore's own list before that): Install to LiveContainer is offered then
 *  (`app`: not for LiveContainer itself). */
const isLc = (id) => String(id || "").toLowerCase().startsWith("com.kdt.livecontainer");
const isLcKind = (kind) => kind === "livecontainer" || kind === "livecontainer+sidestore";
/** LiveContainer is on the device (BariStore installed it, or the device's apps last seen have it). */
function lcOnDevice() {
  return (S.installed || []).some((i) => isLcKind(i.kind))
    || (S.device_apps || []).some((d) => isLc(d.bundle_id) || d.name === "LiveContainer");
}
// Not on LiveContainer's own pages, its copies' (com.kdt.LiveContainer2, 3) too.
function hasLiveContainer(app) { return !app?.versions?.some(v=>v.account) && !isLc(app?.bundle_id) && lcOnDevice(); }
/** The LiveContainer copies BariStore installed, each named by who signed it
 *  (ucoooa, 2026-12-28): the account's email, else the certificate's team. */
function lcCopies() {
  return (S.installed || []).filter((i) => isLcKind(i.kind)).map((i) => ({
    id: i.bundle_id,
    who: (S.accounts || []).find((a) => a.team === i.team)?.email
      || S.setup.certificates.find((c) => c.serial === i.signer)?.team_name || i.team }));
}
/** A version's name: its track as its source names it ("Nightly", in every language), "Stable" beside tracks,
 *  else its source. */
function channelName(a, x) {
  if (x.channel) return x.channel[0].toUpperCase() + x.channel.slice(1);
  return a.versions.some((v) => v.source_url === x.source_url && v.channel) ? t("Stable") : x.source;
}
/** A version as it shows beside its track's name: "nightly 2026-12-05" of Nightly is "2026-12-05" (it said "Nightly
 *  nightly 2026-12-05"). */
function versionOf(a, x) {
  const name = channelName(a, x).toLowerCase(), v = String(x.version || "");
  return v.toLowerCase().startsWith(name + " ") ? v.slice(name.length + 1) : v;
}
/** The device's iOS is older than a version asks for. */
function tooOld(minOs) {
  const have = String(S.ios || "").split(".").map(Number), want = String(minOs || "").split(".").map(Number);
  if (!S.ios || !minOs || !want[0]) return false;
  for (let i = 0; i < 3; i++) { if ((have[i] || 0) !== (want[i] || 0)) return (have[i] || 0) < (want[i] || 0); }
  return false;
}
/** The head of an install page: a 72 px icon, the name beside it left-aligned, developer and
 *  subtitle on one grey line, then one full-width Install button (ucoooa, 2026-12-28). Tapping it
 *  asks how -- each signed-in Apple ID, each added certificate, LiveContainer, the other installs --
 *  unless there is one way alone, which installs at once. Progress shows in that same button. */
/** The install task running for this app, if any: its progress shows in the Install button,
 *  which a tap then cancels; no square over the page. A task names its
 *  app by key (a source app) or bundle id (an imported IPA, which has no key): the page
 *  sends that identity with every install, and only it matches -- never the name, which
 *  another app may share (ucoooa, 2026-12-27: an imported IPA sent no identity at all, so
 *  its Apple ID install showed no progress once the tap's own feedback expired). */
function installTask(app) {
  const task = S?.task;
  if (!task || task.done || task.show !== "place" || task.action.startsWith("refresh")) return null;
  return task.app && (task.app === app.key || task.app === app.bundle_id) ? task : null;
}
/** An install that just finished well: its button holds 100% for half a
 *  second before it is the Install button again (ucoooa, 2026-12-28). */
let installHeld = null;
function holdInstallDone(task) {
  installHeld = { app: task.app, at: Date.now() };
  setTimeout(() => { if (installHeld && Date.now() - installHeld.at >= 500) { installHeld = null; render(); } }, 550);
}
function cancelInstall() {
  ask({ title: t("Cancel the installation?"), ok: t("Cancel"), danger: true, run: () => cancelTask() });
}
/** Every way this app can be installed from its page, as rows for the Install question:
 *  each signed-in Apple ID, each added certificate, LiveContainer, and the other installs
 *  (a module's targets and the other devices, LiveContainer among them) as one row into
 *  their own list. An Apple TV app, an as-signed one and one with no signer at all keep
 *  their single way, which the button then runs as it always did. */
function installWays(app) {
  const p = cur(), ways = [];
  const go = (signer, account = "") => () => {
    p.installAsked = true; p.installAskedAt = Date.now(); render();
    if (p.kind === "app") install(signer, account); else installLocal(signer, account);
  };
  const row = (icon, name, sub, run) => ways.push({ icon, name, sub, run });
  if (forTv(app, p)) row("film", t("Install on Apple TV"), "", installOnTv);
  else if (asSigned(installSelection(p))) row("ipa", t("Install on Home Screen"), "", go(""));
  else {
    for (const a of S.accounts || []) {
      const left = appIdsLeft(a);
      row("person", a.email, ["Apple ID", plural(a.apps, "app"), left].filter(Boolean).join(" · "), go("apple", a.id));
    }
    for (const c of S.setup.certificates)
      row("cert", c.team_name, [t("certificate"), c.team, t("until {0}", dateText(c.expires, true))].join(" · "),
        go(c.serial));
  }
  if (moduleTargets(app).length || appDevices(app).length)
    row("box", t("Other Installs"), "", otherInstalls);
  else if (!forTv(app, p) && hasLiveContainer(app)) {
    const copies = lcCopies();
    for (const c of copies.length ? copies : [{ id: "", who: "" }])
      row("box", "LiveContainer",
        [t("Install to LiveContainer"), copies.length > 1 ? c.who : ""].filter(Boolean).join(" · "), () => {
          p.installAsked = true; p.installAskedAt = Date.now(); render();
          if (p.kind === "app") installToLc(c.id); else installLocalToLc(c.id);
        });
  }
  if (!ways.length) row("ipa", t("Install on Home Screen"), "", go(""));
  return ways;
}
/** The one Install button: its word, then Installing… from the tap until the task is
 *  there, then the task's fill, percentage and step, a tap cancelling it. */
function installButton(app) {
  const task = installTask(app);
  if (task) {
    const pct = task.pct || 0;
    return `<button class="btn instbtn busy" aria-label="${t("Cancel")}" onclick="cancelInstall()">
      <span class="fillbar" data-key="fill" style="width:${pct}%"></span>
      <span class="busyline"><span class="capspin"></span><bdi>${pct}%</bdi></span>
      <span class="busystep ell">${esc(tr(task.short))}</span></button>`;
  }
  if (installHeld && Date.now() - installHeld.at < 500
      && (installHeld.app === app.key || installHeld.app === app.bundle_id))
    return `<button class="btn instbtn busy" disabled>
      <span class="fillbar" data-key="fill" style="width:100%"></span>
      <span class="busyline"><bdi>100%</bdi></span>
      <span class="busystep ell">${t("Done.")}</span></button>`;
  if (cur().installAsked && (alertBox || Date.now() - cur().installAskedAt < 3000))
    return `<button class="btn instbtn busy" disabled><span class="busyline"><span class="capspin"></span><span>${t("Installing…")}</span></span></button>`;
  return `<button class="btn instbtn" onclick="installTap()"><span>${t("Install")}</span></button>`;
}
/** Install tapped: one way alone runs at once; several are asked, a row each. */
function installTap() {
  const p = cur(), app = p.kind === "app" ? appOf(p.key) : { ...p.ipa, bundle_id: p.ipa.bundle_id };
  const ways = installWays(app);
  if (ways.length === 1) return ways[0].run();
  ask({ title: t("Install {0}", app.name), picks: ways.map((w) => w.run),
    html: () => `<div class="signers">${ways.map((w, n) => `<button class="signer" onclick="picked(${n})">${sq(w.icon)}<div class="grow">
      <div class="b ell" dir="auto">${esc(w.name)}</div>${w.sub ? `<div class="muted small ell" dir="auto">${esc(w.sub)}</div>` : ""}</div></button>`).join("")}</div>` });
}
/** The installed copy a store app's page speaks for: the one with an update waiting,
 *  else the newest installed; its badge beside the name says how it was signed
 *  (the record's signer, owner, 2026-12-24). */
function pageCopy(a) {
  const copies = copiesOf(a);
  if (!copies.length) return null;
  const upd = (i) => (S.updates || []).find((u) => u.bundle_id === i.bundle_id);
  const copy = copies.find((i) => upd(i)) || copies.slice().sort((x, y) => (y.installed_at || 0) - (x.installed_at || 0))[0];
  return { copy, update: upd(copy) || null };
}
function installBadge(a) {
  const found = a && pageCopy(a);
  if (!found) return "";
  const how = found.copy.options.keep_signature ? t("Its own") : found.copy.signer ? t("certificate") : "Apple ID";
  return found.update ? `<span class="instpill upd">${t("Can update")} · ${how}</span>`
    : `<span class="instpill">${t("Installed")} · ${how}</span>`;
}
function installHead(app, p, { title, sub, version, meta, badge = "" }) {
  return `<div class="dhead" id="dhead">${iconHtml(app, "i72")}<div class="col"><div class="titlerow"><h1 dir="auto">${esc(title)}</h1>${badge}</div>
      <div class="subrow"><span class="sub ell" dir="auto">${esc(sub)}</span></div>${meta || ""}</div></div>
    <div class="installacts">${installButton(app)}</div>`;
}
/** An app page's bar (owner, 2026-12-25): icon and name in the middle once the head is scrolled
 *  away, and nothing on the other side -- no black install capsule in any state; installing is
 *  the buttons in the head, where its progress and cancel live too. */
function appBar(app, name) {
  return navBar(appBarMid(app, name));
}
/** The head's third line (owner, 2026-12-23): the full version and the size in small grey
 *  words, never cut short; an installed copy of another version is named too. With more
 *  than one version to choose from it is a button that opens the version picker. */
function versionMeta(p, version, size, installed = "", choose = false, update = null) {
  const text = update ? `${ver(update.to)}${size ? " · " + sizeText(size) : ""}`
    : `${ver(version || "—")}${size ? " · " + sizeText(size) : ""}` +
    `${installed && installed !== version ? " · " + t("Installed {0}", ver(installed)) : ""}`;
  return choose ? `<button class="vmeta" aria-expanded="${!!p.versionsOpen}" onclick="toggleSection(this,'versionsOpen')">${text}${ic("right", "chev")}</button>`
    : `<div class="vmeta">${text}</div>`;
}
VIEWS.app = (p) => {
  let a = appOf(p.key);
  if (!a) return navBar() + `<div class="empty" style="padding-top:20vh">${S.refreshing || C.rev == null || !mods.rev && String(p.key).startsWith("module:") ? t("Loading sources…") : t("This app is no longer in your sources.")}</div>`;
  if (!p.opts) OPEN.app(p);
  if (p.offer && a.versions[p.v]?.offer !== p.offer) p.v = a.versions.findIndex((v) => v.offer === p.offer);
  const v = a.versions[p.v];
  if (!v || !p.offer) return pageHtml(a.name, `<div class="notice">${t("This version is no longer offered.")}</div>` + versionRows(a, p));
  a = asShown(a, p.v);
  const desc = plain(tr(a.description || "")), notes = plain(v?.notes, v?.version);
  const found = pageCopy(a);
  return appBar(a, v?.app_name || a.name) + installHead(a, p, { title: v?.app_name || a.name, sub: [a.developer, shortText(a)].filter(Boolean).join(" · "), version: v?.version,
      badge: installBadge(a),
      meta: versionMeta(p, v?.version, v?.size, found?.copy.version || "", a.versions.length > 1, found?.update) })
    + (v?.warning ? `<div class="notice">${esc(tr(v.warning))}</div>` : "")
    + (tooOld(v?.min_os) ? `<div class="notice bad">${t("This version needs iOS {0}; this device has {1}.", esc(v.min_os), esc(S.ios))}</div>` : "")
    + (a.versions.length > 1 ? versionPicker(a, p, v) : "")
    + (desc ? `<div class="desc${p.more ? " open" : ""}"><p dir="auto">${esc(desc.slice(0, 20000))}</p>
      ${!p.more && (desc.length > 150 || desc.includes("\n")) ? `<button class="morebtn" onclick="expandText(this,'more')">${t("more")}</button>` : ""}</div>` : "")
    + (notes ? `<div class="desc${p.notes ? " open" : ""}" style="padding-top:22px"><h3>${t("What's New")}<small>${ver(String(v.date || "").slice(0, 10) || v.version || "")}</small></h3>
      <p dir="auto">${esc(notes.slice(0, 20000))}</p>
      ${!p.notes && (notes.length > 150 || notes.includes("\n")) ? `<button class="morebtn" onclick="expandText(this,'notes')">${t("more")}</button>` : ""}</div>` : "")
    + optionsCard(a, p);
};
/** What the install sends. */
function installOpts(app, p) {
  const o = p.opts;
  return { rename: o.rename || "", processors: installSelection(p), remove_extensions: o.remove_extensions,
           remove_watch: o.remove_watch, increased_memory: o.increased_memory, file_access: o.file_access, icon: o.icon,
           main_profile: !!o.main_profile && !o.remove_extensions,
           custom_bundle_id: (o.custom_bundle_id || "").trim(), libraries: o.libraries || [] };
}
function install(signer, account = "") {
  const p = cur(), a = pageApp(p), o = a && installOpts(a, p);
  if (!o) return;
  const { offer, v: version } = p;
  reviewInstall(a, o, signer, async (signer) => {
    haptic();
    const r = await act("install", { key: a.key, version, offer, name: a.name, signer,
      account: signer === "apple" ? account : "", ...o });
    delete p.installAsked; render();
    if (!r.ok) toast(r.message, true);
  });
}
/** The certificates to choose from, only when there are several: team, Team ID and expiry. */
function signerRows(app) {
  const certs = S.setup.certificates.map((c, n) =>
    `<button class="signer" onclick="picked(${n})">${sq("cert")}<div class="grow">
      <div class="b ell" dir="auto">${esc(c.team_name)}</div><div class="muted small ell" dir="auto">${esc(c.team)} · ${esc(t("until {0}", dateText(c.expires, true)))}</div></div></button>`).join("");
  return `<div class="signers">${certs}</div>`;
}
/** LiveContainer keeps the app in its own container: no App ID, no signing here. An app from one of your sources
 *  goes through LiveContainer's Sources (the source is given to it first when it does not list it). */
function installToLc(lc) {
  const p = cur(), a = pageApp(p);
  if (!a) return;
  const { offer, v: version } = p;
  reviewShared(a, (more) => {
    const args = { key: a.key, version, offer, name: a.name, lc, ...more };
    if (more.processors) actWithPip("lc", "lc_install", args); else actShown("lc_install", args);
  });
}

// ---------------------------------------------------------------- add IPA
/** Add IPA (feature 8): a file from Files, or an address BariStore downloads (a link's `ipa` too); either way the
 *  app's page shows it, its name, icon, version and size, before anything is installed. */
/** The + drops a menu under itself (owner, 2026-12-24): a file straight to Files' picker, or the link page. */
function addIpaMenu(button) {
  openDropMenu(button, t("Add IPA"), [
    { name: t("Add a file"), icon: "file", run: () => pickIpa() },
    { name: t("Download from a link"), icon: "link", run: () => push({ kind: "addipa" }) }]);
}
/** The link page alone (ucoooa, 2026-12-25): the + menu already split file from link, so no
 *  Choose-a-file row here; a deep link's IPA lands on this page too. */
VIEWS.addipa = (p) => pageHtml(t("Download from a link"), `<div class="card addsrc"><input class="field" id="ipaurl" type="text" inputmode="email" dir="ltr" autocapitalize="none" autocorrect="off" spellcheck="false"
      placeholder="https://example.org/app.ipa" value="${esc(p.url || "")}" oninput="cur().url = this.value"
      onkeydown="if(event.key==='Enter')fetchIpa(this.value)">
      <button class="get" onclick="fetchIpa($('#ipaurl').value)">${t("Download")}</button></div>
    ${foot(t("BariStore downloads it and shows the app before anything is installed."))}`);
/** The download is a task: its square shows how far it is and has Cancel; once done, the app's page opens. */
async function fetchIpa(url) {
  url = (url || "").trim();
  if (!url) return;
  haptic();
  const r = await act("ipa_fetch", { url });
  if (!r.ok) toast(r.message, true);
  poll();
}
function ipaFromLink(url) {
  linkTo("source", [{ kind: "addipa", url }]);
  fetchIpa(url);
}
let addedShown = 0;
function checkAdded() {
  const task = S?.task, a = S?.added;
  if (!task?.done || task.error || task.action !== "ipa_fetch" || !a || a.id === addedShown) return;
  addedShown = a.id;
  act("dismiss");
  push({ kind: "local", ipa: a });
}
/** Files' picker. Its input stays in the page until it answers: iOS can drop a detached one, and its change
 *  event with it, while it copies a big file out of Files. The square says what is going on meanwhile. */
function pickIpa() {
  let input = null;
  const waiting = () => adding?.kind === "picking" && adding.input === input;
  input = pickFile(".ipa,application/octet-stream", (file) => { if (waiting()) uploadIpa(file); }, "file");
  input.addEventListener("change", () => { if (!input.files[0] && waiting()) { adding = null; renderOverlay(); } });
  input.addEventListener("cancel", () => { if (waiting()) { adding = null; renderOverlay(); } });
  adding = { kind: "picking", input };
  renderOverlay();
}
/** Sends the file to BariStore, which keeps it on disk and reads the app inside. */
function uploadIpa(file) {
  if(file.size >= 512 * 1024 * 1024) return uploadParts(file);
  const xhr = new XMLHttpRequest();
  adding = { kind: "upload", name: file.name, size: file.size, sent: 0, reading: false, started: Date.now(), xhr };
  renderOverlay();
  const mine = () => adding?.xhr === xhr;
  xhr.upload.onprogress = (e) => { if (mine()) { adding.sent = e.loaded; renderOverlay(); } };
  xhr.upload.onload = () => { if (mine()) { adding.reading = true; renderOverlay(); } };
  xhr.onload = () => {
    if (!mine()) return;
    adding = null;
    renderOverlay();
    let r = {};
    try { r = JSON.parse(xhr.responseText); } catch (e) { r = { ok: false, message: "BariStore did not answer." }; }
    if (!r.ok) { toast(r.message, true); return; }
    push({ kind: "local", ipa: r });
  };
  xhr.onerror = () => { if (mine()) { adding = null; renderOverlay(); toast("Sending failed.", true); } };
  xhr.open("POST", T + "/api/upload");
  xhr.send(file);
}
async function uploadParts(file) {
  const id = [...crypto.getRandomValues(new Uint8Array(16))].map(v=>v.toString(16).padStart(2,"0")).join("");
  const base = T + "/api/part?id=" + id, ctl = new AbortController();
  const a = adding = {kind:"upload", name:file.name, size:file.size, sent:0, reading:false, started:Date.now(), xhr:ctl};
  renderOverlay();
  try {
    let r;
    while (a.sent < file.size) {
      const end = Math.min(a.sent+16*1024*1024,file.size);
      const response = await fetch(base+"&total="+file.size+"&offset="+a.sent,
        {method:"POST",body:file.slice(a.sent,end),signal:ctl.signal});
      r = await response.json();
      if (!r.ok || (end<file.size && r.next!==end)) throw Error(r.message || t("Sending failed."));
      if (adding!==a) throw Error();
      a.sent=end; renderOverlay();
    }
    if (!r.path) throw Error(t("Sending failed."));
    adding=null; renderOverlay(); push({kind:"local",ipa:r});
  } catch(e) {
    fetch(base+"&cancel=1",{method:"POST",body:""}).catch(()=>{});
    if(adding===a){adding=null;renderOverlay();toast(e.message||t("Sending failed."),true);}
  }
}
OPEN.local = (p) => {
  p.opts = freshOpts();
  p.info = { state: "ok", ...p.ipa.info };
};
VIEWS.local = (p) => {
  const ipa = p.ipa, app = { name: ipa.name, icon_url: ipa.icon_url, bundle_id: ipa.bundle_id };
  return appBar(app, ipa.name) + installHead({ ...ipa, ...app }, p, { title: ipa.name, sub: ipa.bundle_id, version: ipa.version,
      meta: versionMeta(p, ipa.version, ipa.size) })
    + optionsCard(ipa, p);
};
function installLocal(signer, account = "") {
  const p = cur(), ipa = p.ipa, o = installOpts(ipa, p);
  if (!o) return;
  reviewInstall(ipa, o, signer, async (signer) => {
    haptic();
    taskIpa = { name: ipa.name, icon_url: ipa.icon_url, action: "install_local" };
    const r = await act("install_local", { path: ipa.path, bundle_id: ipa.bundle_id, name: ipa.name, url: ipa.url || "",
      signer, account: signer === "apple" ? account : "", ...o });
    delete p.installAsked; render();
    if (!r.ok) toast(r.message, true);
  });
}
/** BariStore hands the IPA to LiveContainer from its own address and waits until it has it all. */
function installLocalToLc(lc) {
  const ipa = cur().ipa;
  reviewShared(ipa, (more) => {
    taskIpa = { name: ipa.name, icon_url: ipa.icon_url, action: "lc_install_local" };
    actWithPip("lc", "lc_install_local", { path: ipa.path, bundle_id: ipa.bundle_id, name: ipa.name, lc, ...more });
  });
}
