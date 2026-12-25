"use strict";
// ---------------------------------------------------------------- options
function confirmEnterpriseStop(serial) {
  ask({ title: "Remove the certificate?", message: "BariStore forgets it. Apps it signed stay until its profile expires.",
    ok: "Remove", danger: true, run: async () => {
      const r = await actShown("enterprise_stop", { serial });
      if (r.ok) toast(t("Certificate removed."));
    } });
}
function confirmSignOut() {
  ask({ title: "Sign out?", message: "BariStore forgets this Apple ID session. Installed apps stay.", ok: "Sign out", danger: true,
    run: () => act("sign_out") });
}
/** The account at the top of Setting: its initials, the Apple ID and its team. */
function accountCard() {
  const st = S.setup;
  // The name comes family name first; a Chinese name's first two characters are its initials.
  const who = st.name || st.team_name || st.email || "";
  const initials = /^[\u3400-\u9fff]/.test(who) ? [...who].slice(0, 2).join("")
    : who.split(/[\s@._-]+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("");
  const avatar = st.signed_in && initials ? `<span class="avatar">${esc(initials)}</span>` : `<span class="avatar" style="background:var(--track);color:var(--muted)">${ic("person")}</span>`;
  // The account holder's name large, the email under it (owner, 1.4.0-alpha.2); the email and the team without a name.
  const [name, sub] = !st.signed_in ? [t("Apple ID"), t("Not signed in.")] : st.name ? [st.name, st.email] : [st.email, st.team_name || st.team || "Apple ID"];
  // As far under the title as My Apps' Updates (owner, 1.4.0-alpha.3: Setting's card sat closer).
  return `<div class="card" style="margin-top:6px"><button class="acct" onclick="push({kind:'account'})">${avatar}<div class="grow"><div class="b ell" style="font-size:19px" dir="auto">${esc(name)}</div>
    <div class="muted small ell" dir="auto">${esc(sub)}</div></div>${chev()}</button></div>`;
}
const THEMES = { system: "System", light: "Light", dark: "Dark" };
/** Setting's check-for-updates row (owner, 2026-12-24): tapping the row only checks
 *  again; a newer build shows an Update pill at its right, and only that pill installs.
 *  Pulling Setting down checks too. Progress shows in the row itself. */
let selfCheck = null;   // {state: "checking" | "updating" | "latest" | "done" | "error", message}
async function checkSelf() {
  if (selfCheck?.state === "checking") return;
  haptic();
  selfCheck = { state: "checking" };
  render();
  const r = await act("check_self_update");
  selfCheck = r.ok ? (S.self_update ? null : { state: "latest" }) : { state: "error", message: r.message };
  if (selfCheck?.state === "latest") toast(t("Already up to date"));
  render();
}
async function updateSelf() {
  if (selfCheck?.state === "updating") return;
  haptic();
  // At once, in the row: the tap used to change nothing until the restart
  // (owner, 2026-12-24), the task's first poll coming after the download.
  selfCheck = { state: "updating" };
  render();
  const r = await act("update");
  if (!r.ok) {
    selfCheck = { state: "error", kind: "update", message: r.message };
    toast(r.message, true, { label: t("Try again"), stay: 9000, run: () => updateSelf() });
    render();
  }
}
function selfUpdateRow() {
  const task = S?.task;
  const icon = sq("refresh");
  const title = `<span class="grow t ell selftitle">${t("Check for updates")}</span>`;
  if ((task && task.action === "update" && !task.done) || selfCheck?.state === "updating") {
    const pct = task && task.action === "update" ? taskPct(task) : null;
    return `<button class="li tap" disabled>${icon}
      <span class="grow t ell">${t("Updating BariStore")}</span><span class="get upd busy"><span class="fillbar" style="width:${pct || 0}%"></span><span class="capspin"></span></span></button>`;
  }
  if (selfCheck?.state === "checking")
    return `<button class="li tap" disabled>${icon}${title}<span class="val selfval selfupdline"><span class="capspin"></span><span>${t("Checking…")}</span></span></button>`;
  const updBtn = `<button class="get upd" onclick="event.stopPropagation();updateSelf()">${t("Update")}</button>`;
  const newTitle = S.self_update ? `<span class="grow t ell selfnewtitle">${t("New version found: {0}", ver(S.self_update))}</span>` : "";
  if (selfCheck?.state === "error" && selfCheck.kind === "update")
    return `<div class="li tap" onclick="checkSelf()">${icon}<span class="grow t ell selfbadtitle">${t("Update failed")}</span>
      <button class="get selfretry" onclick="event.stopPropagation();updateSelf()">${t("Try again")}</button></div>`;
  if (selfCheck?.state === "error" && S.self_update)
    return `<div class="li tap selfnew" onclick="checkSelf()">${icon}${newTitle}${updBtn}</div>`;
  if (selfCheck?.state === "error")
    return `<div class="li tap" onclick="checkSelf()">${icon}<span class="grow t ell selfbadtitle">${esc(tr(selfCheck.message || ""))}</span>
      <button class="get selfretry" onclick="event.stopPropagation();checkSelf()">${t("Try again")}</button></div>`;
  if (S.self_update)
    return `<div class="li tap selfnew" onclick="checkSelf()">${icon}${newTitle}${updBtn}</div>`;
  if (selfCheck?.state === "latest" || selfCheck?.state === "done")
    return `<button class="li tap" onclick="checkSelf()">${icon}${title}
      <span class="val selfval goodval">${t("Up to date")}</span></button>`;
  return `<button class="li tap" onclick="checkSelf()">${icon}${title}</button>`;
}
VIEWS.home_options = () => {
  const st = S.setup, set = S.settings;
  return `<div class="large"><h1>Setting</h1></div>${accountCard()}
    <div class="card ics" style="margin-top:14px">
      ${navRow("push({kind:'sources'})", sq("layers"), t("Sources"), C.sources.filter((s) => !s.off).length)}
      ${navRow("push({kind:'modules'})", sq("puzzle"), t("Modules"), activeModules().length || "")}
      ${navRow("push({kind:'pairing'})", sq("link"), t("Pairing and loopback"), (st.paired || st.classic_paired) ? esc(st.device_name || t("Paired")) : t("Not paired"))}
      ${navRow("push({kind:'devices'})", sq("phone"), t("Other devices"), ownDevices().length || "")}
      ${navRow("push({kind:'enterprises'})", sq("cert"), t("Certificates"), st.enterprise.length || "")}
      ${navRow("push({kind:'install'})", sq("sliders"), t("Install options"))}
      ${navRow("push({kind:'scripts'})", sq("code"), t("JIT scripts"), (S.scripts || []).length || "")}</div>
    <div class="card ics">
      ${navRow("push({kind:'appearance'})", sq("moon"), t("Appearance"), t(THEMES[set.theme || "system"]))}
      ${navRow("push({kind:'shortcuts'})", sq("cmd"), t("Shortcuts"))}</div>
    <div class="card ics">
      ${navRow("push({kind:'storage'})", sq("box"), t("Storage"), cacheBytes != null ? mb(cacheBytes + ipaBytes + offlineBytes) : "")}
      ${selfUpdateRow()}</div>
    <div class="foot verfoot">BariStore ${ver(S.version)}</div>`;
};
VIEWS.account = () => {
  const st = S.setup, set = S.settings;
  const anisette = navRow("push({kind:'anisette'})", sq("server"), t("Anisette server"),
    esc(set.anisette ? set.anisette.replace(/^https?:\/\//, "") : t("Automatic")));
  const body = st.signed_in ? `<div class="card"><div class="li"><div class="grow"><div class="ell b" dir="auto">${esc(st.name || st.email)}</div><div class="muted small ell" dir="auto">${esc(st.name ? st.email : st.team_name || st.team)}</div></div></div></div>
    <div class="card ics" style="margin-top:22px">${navRow("push({kind:'appids'})", sq("idc"), t("App IDs"),
      S.app_ids?.list && S.app_ids.free ? t("{0} of {1} left", S.app_ids.left, S.app_ids.max) : "")}${navRow("push({kind:'certs'})", sq("cert"), t("Apple certificates"))}${anisette}</div>
    <div class="card" style="margin-top:22px"><button class="li tap" onclick="actShown('reauthenticate')"><span class="grow t center">${t("Sign in again")}</span></button>
      <button class="li tap danger" onclick="confirmSignOut()"><span class="grow t center">${t("Sign out")}</span></button></div>`
    : `<div class="card"><div class="li"><div class="grow muted">${t("Not signed in.")}</div>
      <button class="get fill" onclick="push({kind:'signin'})">${t("Sign in")}</button></div></div>
    <div class="card ics" style="margin-top:22px">${anisette}</div>`;
  return pageHtml(t("Apple ID"), body);
};
/** Setting › Certificates (owner, 2026-12-25): the + at the top right adds one (Source's own +);
 *  each certificate is one large card of its five facts, swiped whole to remove it. No list page,
 *  no detail page, no extension-profile or remove buttons. */
VIEWS.enterprises = () => {
  const line = (k, v) => `<div class="li"><span class="grow t">${k}</span><span class="val ell" dir="auto">${esc(v)}</span></div>`;
  const copyLine = (k, v) => `<button class="li tap copyline" data-v="${esc(v)}" onclick="copyValue(this.dataset.v)"><span class="t copyk">${k}</span>
      <span class="val" dir="auto">${esc(v)}</span></button>`;
  const cards = S.setup.enterprise.map((c) => `<div class="card"><div class="swipe${openSwipe === c.serial ? " open" : ""}" data-url="${esc(c.serial)}" style="--aw:88px">
    <div class="rowacts"><button class="del" tabindex="-1" aria-label="${t("Remove")}" data-serial="${esc(c.serial)}" onclick="confirmEnterpriseStop(this.dataset.serial)"><span>${t("Remove")}</span></button></div>
    <div class="slide">${copyLine(t("Bundle ID"), c.app_id)}${copyLine(t("Team ID"), c.team)}
      ${copyLine(t("Team"), c.team_name)}${copyLine(t("Type"), c.type || "")}
      ${line(t("Until"), dateText(c.expires, true))}</div></div></div>`).join("");
  const plus = `<button class="circ addplus" onclick="push({kind:'enterprise'})" aria-label="${t("Add a certificate")}">${ic("plus")}</button>`;
  return pageHtml(t("Certificates"), `${cards}
    ${foot(t("Sign apps with a certificate you have, beside or instead of an Apple ID. Install asks which signs."))}`, plus);
};
/** Tap a certificate value to copy it whole: a toast and a tap of feedback. */
async function copyValue(text) {
  try { await navigator.clipboard.writeText(text); haptic(); toast(t("Copied.")); }
  catch (e) {
    const r = await act("copy", { text });
    if (r.ok && r.message) haptic();
    toast(r.ok && r.message ? t("Copied.") : t("Could not copy."), !(r.ok && r.message));
  }
}
/** Setting › Pairing and loopback (owner, 2026-12-24): each pairing
 *  grouped with its own channel, checked for real on every entry.
 *  Only a check that really passed is green; a file that could not
 *  be checked is grey, a refused check or no file orange. Every
 *  capsule is text only (no mark, owner, 2026-12-25), the same
 *  three-word width flush right, the row's
 *  Import/Remove button to its left, so no state moves anything
 *  (owner, 2026-12-25). A channel row tapped checks again. */
function stateChip(state) {
  const chips = {
    checking: ["", t("Checking")],
    paired_ok: ["good", t("Paired")],
    paired_unverified: ["", t("Not verified")],
    paired_bad: ["warn", t("Not paired")],
    paired_none: ["warn", t("Not paired")],
    connected: ["good", t("Connected")],
    disconnected: ["warn", t("Not connected")] };
  const [kind, label] = chips[state] || chips.checking;
  return `<span class="statechip ${kind}">${label}</span>`;
}
const PAIR_CHECKING = { classic: "checking", remote: "checking",
  direct: "checking", loopback: "checking" };
/* Checked once when the page is entered (ucoooa, 2026-12-24), never
 * re-checked by itself while open; a channel row tapped, or a file
 * imported or removed, checks again. The direct channel is checked
 * first and lands on its own; the classic pairing then verifies,
 * the backend taking its current candidates itself, nothing handed
 * through the page (ucoooa, 2026-12-25). Remote and loopback run beside them, each
 * result shown as it lands; a newer check's results simply
 * overwrite an older one's as they arrive. */
OPEN.pairing = (p) => {
  p.pairCheck = { ...PAIR_CHECKING };
  const landed = (patch) => {
    p.pairCheck = { ...p.pairCheck, ...patch };
    render();
  };
  act("pairing_check", { part: "direct" }, false).then((r) => {
    landed({ direct: r.ok && (r.channel === "direct_wifi" || r.channel === "direct_hotspot")
      ? "connected" : "disconnected" });
    act("pairing_check", { part: "classic" }, false).then((c) => {
      if (c.ok && c.classic_error) toast(c.classic_error, true);
      landed({ classic: c.ok ? c.classic
        : S.setup.classic_paired ? "failed" : "none" });
    });
  });
  act("pairing_check", { part: "remote" }, false).then((r) => landed(r.ok
    ? { remote: r.remote }
    : { remote: S.setup.paired ? "failed" : "none" }));
  act("pairing_check", { part: "loopback" }, false).then((r) => landed(r.ok
    ? { loopback: r.loopback === "connected" ? "connected" : "disconnected" }
    : { loopback: "disconnected" }));
};
function pairingFileRow(kind, icon, title, has, state) {
  const chip = state === "checking" ? "checking"
    : !has || state === "none" ? "paired_none"
    : state === "verified" ? "paired_ok"
    : state === "failed" ? "paired_bad" : "paired_unverified";
  return `<div class="li status">${sq(icon)}<div class="grow">${t(title)}</div>
    ${has ? `<button class="pairbtn bad" onclick="removePairing('${kind}')">${t("Remove")}</button>`
          : `<button class="pairbtn" onclick="importPairing('${kind}')">${t("Import")}</button>`}
    ${stateChip(chip)}</div>`;
}
VIEWS.pairing = (p) => {
  const st = S.setup, check = p.pairCheck || PAIR_CHECKING;
  return pageHtml(t("Pairing and loopback"), `<div class="card ics">
      ${pairingFileRow("classic", "link", "Classic pairing (no loopback)", st.classic_paired, check.classic)}
      <button class="li status tap" onclick="OPEN.pairing(cur());render()">${sq("wifi")}<div class="grow">${t("Wi-Fi direct channel")}</div>${stateChip(check.direct)}</button></div>
    <div class="card ics">
      ${pairingFileRow("remote", "link", "Remote pairing (loopback)", st.paired, check.remote)}
      <button class="li status tap" onclick="OPEN.pairing(cur());render()">${sq("loop")}<div class="grow">${t("Local loopback channel")}</div>${stateChip(check.loopback)}</button></div>
    ${foot(st.classic_paired && st.paired
      ? t("Both channels are ready: Wi-Fi or Personal Hotspot uses the direct connection first, otherwise it falls back to the loopback.")
      : st.classic_paired
      ? t("Direct connection over Wi-Fi or Personal Hotspot is ready. Pair on this device too for the loopback when neither is there.")
      : t("Direct connection needs a classic pairing file exported once over USB from a computer. Pairing on this device makes the remote pairing, for the loopback only. Both can stay."))}
    ${st.devmode === false ? `<div class="notice">${t("Developer Mode is off: turn it on in {0} (the device restarts).", t("Settings › Privacy & Security › Developer Mode"))}</div>` : ""}
    <div class="card ics" style="margin-top:22px">
      ${st.paired ? `<button class="li tap act" onclick="exportPairing()">${sq("share")}<span class="grow t">${t("Export remote pairing file")}</span></button>` : ""}
      <button class="li tap act" onclick="startPairing()">${sq("refresh")}<span class="grow t">${t(st.paired ? "Redo remote pairing" : "Pair on this device")}</span></button></div>`);
};
function removePairing(kind) {
  ask({ title: kind === "classic" ? t("Remove the classic pairing?") : t("Remove the remote pairing?"),
    message: kind === "classic"
      ? "The direct connection stops until the file is imported again. The remote pairing stays."
      : "The loopback stops until this device is paired again. The classic pairing stays.",
    ok: "Remove", danger: true, run: async () => {
      const r = await act("remove_pairing", { kind });
      if (!r.ok) { toast(r.message, true); return; }
      toast(r.message);
      if (cur().kind === "pairing") OPEN.pairing(cur());
      render();
    } });
}
function importPairing(kind) {
  pickFile("", async (name, data) => {
    const r = await act("import_pairing", { kind, name, data });
    if (!r.ok) { toast(r.message, true); return; }
    toast(r.message);
    if (cur().kind === "pairing") OPEN.pairing(cur());
    render();
  });
}
async function exportPairing() {
  // Straight to the system share sheet (owner, 2026-12-25): no
  // intermediate dialog to tap through first.
  const r = await act("export_pairing");
  if (!r.ok) { toast(r.message, true); return; }
  shareFile(r.file);
}
VIEWS.install = () => {
  const set = S.settings;
  return pageHtml(t("Install options"), `<div class="card ics install-options">
    ${toggleRow("file_access", t("File access"), t("Shows the app's folder in the system Files app."), set.file_access, false, sq("folder"))}
    ${toggleRow("remove_extensions", t("Remove extensions"), t("Removing extensions saves App IDs but disables widgets and sharing extensions."), set.remove_extensions, false, sq("puzzle"))}
    ${toggleRow("remove_watch", t("Remove Watch App"), t("Removing the Apple Watch app saves App IDs. It does not reach the watch."), set.remove_watch, false, sq("watch"))}
    ${!S.setup.signed_in ? "" : toggleRow("install_main_profile", t("Use main profile"), t("The app and its extensions share one App ID. On by default for free accounts."), mainProfileOn(), false, sq("idc"))}
    ${toggleRow("increased_memory", t("Raise memory limit"), t("More memory for emulators and LiveContainer, where the device supports it."), set.increased_memory, false, sq("cpu"))}
    </div>
    <div class="install-info muted small">${t("Default for new installs.")}</div>`);
};
function setTheme(theme) {
  saveSettings({ theme });
  applyTheme();
  render();
}
/** The system's own dark mode, for Appearance: Black background is offered only where dark is
 *  (or will be) what shows -- Dark, or System while the system is dark; Light hides it
 *  (owner, 2026-12-24). A system change while the page is open redraws it. */
const systemDark = matchMedia("(prefers-color-scheme: dark)");
systemDark.addEventListener?.("change", () => { if (cur()?.kind === "appearance") render(); });
VIEWS.appearance = () => {
  const theme = S.settings.theme || "system";
  const rows = Object.entries(THEMES).map(([v, l]) =>
    `<button class="li tap" data-v="${v}" aria-pressed="${theme === v}" onclick="setTheme(this.dataset.v)"><span class="grow t">${t(l)}</span>${theme === v ? ic("check", "check") : ""}</button>`).join("");
  const dark = theme === "dark" || (theme === "system" && systemDark.matches);
  return pageHtml(t("Appearance"), `<div class="card">${rows}</div>
    ${dark ? `<div class="card">${toggleRow("oled", t("Black background"), t("Dark mode on pure black, for OLED screens."), S.settings.oled)}</div>` : ""}`);
};
// ---------------------------------------------------------------- JIT scripts
/** Setting › JIT scripts: StikDebug's, built in, and .js files the user imports, run as StikDebug runs them
 *  (jsjit.py: the same functions); each app's is chosen on its page (owner, 1.4.0-alpha.3). */
const SCRIPT_ABOUT = { universal: "Answers both kinds of request until the app lets go (emulators, LiveContainer).",
  legacy: "One region, then lets go (UTM, DolphiniOS, Flycast).", geode: "Geode's requests.", macios: "Three regions, then lets go." };
VIEWS.scripts = () => {
  const own = S.scripts || [];
  const built = Object.entries(SCRIPT_ABOUT).map(([k, about]) => `<div class="li"><div class="grow"><div>${t(JIT_NAMES[k])}</div>
    <div class="muted small">${t(about)}</div></div></div>`).join("");
  const rows = own.map((x) => `<div class="li">${sq("code")}<div class="grow"><div class="ell" dir="auto">${esc(x.name)}</div>
    <div class="muted small" dir="ltr">${Math.max(1, Math.round(x.size / 1000))} KB</div></div>
    <button class="get" data-id="${esc(x.id)}" data-name="${esc(x.name)}" onclick="removeScript(this.dataset.id, this.dataset.name)">${t("Delete")}</button></div>`).join("");
  return pageHtml(t("JIT scripts"), `<p class="foot" style="padding-top:0">${t("A script answers what an app asks of the debugger while it runs, as StikDebug's do. Choose each app's on its page.")}</p>
    ${lab(t("Imported"))}<div class="card ics">${rows || `<div class="empty">${t("None yet.")}</div>`}</div>
    <div class="card ics" style="margin-top:12px"><button class="li tap act" onclick="importScript()">${sq("plus")}<span class="grow t">${t("Import a script (.js)")}</span></button></div>
    ${foot(t("A script made for StikDebug works here: BariStore gives it the same functions."))}
    ${lab(t("Built in"))}<div class="card">${built}</div>`);
};
function importScript() {
  pickFile(".js,text/javascript,application/javascript", (name, text) => {
    try { new Function(text); } catch (e) { toast(t("That is not a script: {0}", e.message), true); return; }
    act("script_add", { name, text }).then((r) => { if (r.ok) toast(t("Script added")); else toast(r.message, true); });
  }, true);
}
function removeScript(id, name) {
  ask({ title: t("Delete {0}?", name), message: "Apps that use it go back to Automatic.", ok: "Delete", danger: true,
    run: () => actShown("script_remove", { id }) });
}

// ---------------------------------------------------------------- shortcuts
VIEWS.shortcuts = (p) => {
  const step = (what, more) => `<li><div>${what}</div>${more ? `<div class="muted small">${more}</div>` : ""}</li>`;
  // iOS's own Set VPN. It asks for the connection and goes on; no
  // Wait after it: a task waits for the VPN itself (session.VPN_WAIT).
  const vpn = (more = t("Set VPN: Connect, your loopback VPN.")) => step(t("Connect the loopback VPN"), more);
  const cmd = (text) => `<div class="cmd"><code>${esc(text)}</code><button class="get" data-t="${esc(text)}" onclick="copyText(this.dataset.t)">${t("Copy")}</button></div>`;
  // a-Shell's action and its setting are in English (a-Shell is); Show More is iOS's.
  const run = (command, open) => step(`<b>Execute Command</b> <span style="white-space:nowrap">(${APP})</span>`, `${cmd(command)}${t("Show More")} › Open the app: <b>${open}</b>`);
  // In the background as long as it takes (iOS 27; BariStore reports its progress): Execute Command there gives up
  // after 10 s (owner, 1.4.1: "The operation took too long").
  const runLong = (command) => step(`<b>Execute Long Command</b> <span style="white-space:nowrap">(${APP})</span>`, cmd(command));
  // A profile adds the icon with no Shortcut (home.py): its button and note are the card; the Shortcut's steps wait
  // under a disclosure (closed at first, kept in the page's state).
  const profile = (app) => `<button class="btn addhome" data-app="${esc(app)}" onclick="addHome(this.dataset.app)">${ic("plus")}<span>${t("Add to Home Screen")}</span></button>
    <p class="muted small">${t("Then Settings › Profile Downloaded › Install.")}</p>`;
  const card = (k, title, about, steps, after = "", more = "", lead = "") => {
    const open = !lead || !!p.shown?.[k];
    const expanded = (p.card ?? "home") === k;
    const head = `<button class="rowopen" aria-expanded="${expanded}" onclick="toggleShortcut(this)">
      <span class="grow b">${title}</span>${ic("down", "chev flip" + (expanded ? " up" : ""))}</button>`;
    if (!expanded) return `<div class="shortcut" data-sc="${k}">${head}</div>`;
    return `<div class="shortcut" data-sc="${k}">${head}<p class="muted small">${about}</p>${lead}${!lead ? "" :
      `<button class="disc" aria-expanded="${open}" data-sc="${k}" onclick="scDisclose(this)"><span class="grow">${open ? t("Hide the Shortcut") : t("Show the Shortcut")}</span>${ic("right", "chev turn" + (open ? " on" : ""))}</button>`}
      ${!open ? "" : `<ol class="actions">${steps}</ol>${after ? `<p class="muted small">${after}</p>` : ""}${more}`}</div>`;
  };
  // BariStore's apps, then LiveContainer's ("lc " before their identifier: `baristore openjit lc APP`).
  const apps = (S.installed || []).slice().sort((a, b) => a.name.localeCompare(b.name)).map((a) => ({ id: a.bundle_id, name: a.name }));
  const inLc = lcApps().map((a) => ({ id: "lc " + a.bundle_id, name: a.name }));
  const pick = [...apps, ...inLc].find((a) => a.id === p.app) || apps[0] || inLc[0];
  const opts = (list) => list.map((a) => `<option value="${esc(a.id)}"${a === pick ? " selected" : ""}>${esc(a.name)}</option>`).join("");
  const jit = pick ? `${vpn()}${run("baristore openjit " + pick.id, "Yes")}`
    : `<li class="plain"><div class="muted small">${t("Install an app first.")}</div></li>`;
  const picker = pick ? `<select class="pick" onchange="cur().app=this.value;render()" aria-label="${t("App")}">${opts(apps)}
    ${inLc.length ? `<optgroup label="${t("In LiveContainer")}">${opts(inLc)}</optgroup>` : ""}</select>${profile(pick.id)}` : "";
  return pageHtml(t("Shortcuts"), `<div class="sclist">
    ${moduleShortcuts(card, runLong)}
        ${card("home", t("BariStore on the Home Screen"), esc(APP),
      `${vpn(t("Optional: then it needs no tap. Set VPN: Connect, your loopback VPN."))}${run("baristore", "Yes")}`,
      t("Name it BariStore, then ⓘ › Add to Home Screen."),
      `<div class="scicon"><img src="icon.png" alt="BariStore" width="60" height="60"><span class="muted small">${t("Its icon: touch and hold it, Save to Photos, then choose it in Add to Home Screen.")}</span></div>`,
      profile(""))}
    ${card("refresh", t("Refresh all"), t("Renews every app for 7 more days, in the background."),
      `${vpn()}${runLong("baristore refresh")}${step(t("Show Notification"), t("With the result of Execute Long Command: BariStore's answer."))}`,
      t("A question only you can answer waits for BariStore's page."))}
    ${card("auto", t("Refresh by itself"), t("Runs Refresh all every day. Make Refresh all first."),
      `${step(t("Automation › New Automation"), t("Time of Day, Daily (or When Charger Is Connected), Run Immediately."))}
      ${step(t("Run Shortcut: Refresh all"))}`, t("Needs Wi-Fi with the loopback VPN; off Wi-Fi, the notification says so."))}
    ${card("jit", t("Open an app with JIT"), t("Starts the app with JIT at once."), jit, pick ? t("Name it after the app, then ⓘ › Add to Home Screen.") : "", "", picker)}
    </div><div class="btns"><button class="btn sec" onclick="openShortcuts()">${t("Open Shortcuts")}</button></div>`);
};
function toggleShortcut(button) {
  const card = button.closest(".shortcut"), key = card.dataset.sc;
  const opening = button.getAttribute("aria-expanded") !== "true";
  cur().card = opening ? key : "";
  render();
  revealSection(card, opening);
}
/** A card's Shortcut steps, under their disclosure. */
function scDisclose(button) {
  const p = cur(), k = button.dataset.sc;
  p.shown = { ...p.shown, [k]: !p.shown?.[k] };
  render();
  revealSection(button.nextElementSibling || button.closest(".shortcut"), p.shown[k]);
}
/** Add to Home Screen (`app`: "" BariStore, "<bundle id>", "lc <bundle id>"): a profile for Safari to install, no Shortcut. */
function addHome(app) {
  haptic();
  act("add_home", { app }).then((r) => { if (!r.ok) toast(r.message, true); });
}
async function copyText(text) {
  const r = await act("copy", { text });
  toast(r.ok && r.message ? "Copied." : "Select it and copy it.", !(r.ok && r.message));
}
async function openShortcuts() {
  const r = await act("open_shortcuts");
  if (!r.ok || !r.message) toast(r.message || "Shortcuts did not open: open it from the Home Screen.", true);
}

// ---------------------------------------------------------------- certificates
// The list Apple gave last shows at once (off Wi-Fi too, as long as it takes Apple to answer); Apple's answer replaces it.
OPEN.certs = (p) => {
  p.list = null; p.error = ""; p.at = 0; p.fresh = p.signin = false;
  act("kept_certificates").then((r) => { if (r.ok && r.list && !p.fresh) { p.list = r.list; p.at = r.at; render(); } });
  act("certificates").then((r) => { if (r.ok) Object.assign(p, { list: r.list, at: 0, fresh: true }); else { p.error = signInError(r); p.signin = !!r.signin; } render(); });
};
VIEWS.certs = (p) => {
  const rows = (p.list || []).map((c) => `<div class="li">${sq("cert")}<div class="grow"><div class="ell" dir="auto">${esc(certName(c.name))}</div>
      <div class="muted small">${c.expires ? esc(t("until {0}", dateText(c.expires, true))) : ""}${c.current ? `${c.expires ? " · " : ""}${t("BariStore signs with it")}` : ""}</div></div>
      <button class="get" data-serial="${esc(c.serial)}" data-name="${esc(certName(c.name))}" onclick="revokeCert(this.dataset.serial, this.dataset.name)">${t("Revoke")}</button></div>`).join("");
  return pageHtml(t("Apple certificates"), `<p class="foot" style="padding-top:0">${t("Your Apple ID's development certificates. It has room for only a few: when an install says it is full, revoke one you no longer use here.")}</p>
    <div class="card ics" style="margin-top:14px">${p.error && !p.list ? `<div class="empty">${esc(tr(p.error))}${p.signin ? `<br>${SIGN_IN_AGAIN()}` : ""}</div>` : !p.list ? `<div class="empty">${t("Loading…")}</div>`
      : rows || `<div class="empty">${t("None yet: BariStore makes one with the first install.")}</div>`}</div>
    ${p.list && p.at ? foot(p.error ? `${esc(t("As Apple listed them on {0}.", dateText(p.at, true)))} ${esc(tr(p.error))}${p.signin ? ` ${SIGN_IN_AGAIN()}` : ""}` : t("Asking Apple…")) : ""}
    <div class="card ics" style="margin-top:22px">
      <button class="li tap act" onclick="act('export_certificate',{bscert:true})">${sq("share")}<span class="grow t">${t("Export to BariStore on another device")}</span></button>
      <button class="li tap act" onclick="act('export_certificate')">${sq("share")}<span class="grow t">${t("Export BariStore's certificate")}</span></button>
      <button class="li tap act" onclick="pickP12()">${sq("plus")}<span class="grow t">${t("Import a certificate")}</span></button></div>`);
};
/** Import: a .bscert or .p12 exported by BariStore on another device, and its password. Any file can be picked (iOS
 *  may not offer one whose kind it does not know): the store checks it. */
function pickP12() {
  pickFile("", (name, base64) => {
    let password = "";
    ask({ title: t("Import a certificate"), ok: t("Import"),
      html: `<p class="ell b">${esc(name)}</p><p class="muted">${t("The password BariStore showed when it exported the file.")}</p>
        <input class="field" id="p12pass" type="text" autocapitalize="none" autocorrect="off" spellcheck="false" placeholder="${t("Password")}">`,
      check: () => { password = ($("#p12pass")?.value || "").trim(); if (!password) toast("Enter the file's password.", true); return !!password; },
      run: () => actShown("import_certificate", { base64, password }) });
  });
}
function revokeCert(serial, name) {
  ask({ title: t("Revoke {0}?", name), message: t("Apps signed with it stop opening until they are installed again."), ok: t("Revoke"), danger: true,
    run: () => actShown("revoke_certificate", { serial }) });
}

// ---------------------------------------------------------------- storage
let cacheBytes = null, ipaBytes = null, offlineBytes = 0;
const mb = (bytes) => `<span dir="ltr">${(bytes / 1e6).toFixed(1)} MB</span>`;
async function loadCacheSize() { const r = await act("cache_size"); if (r.ok) { cacheBytes = r.cache; ipaBytes = r.ipas; offlineBytes = r.offline || 0; render(); } }
OPEN.storage = () => loadCacheSize();
async function clearFiles(action) { const r = await act(action); toast(r.message, !r.ok); loadCatalog(); loadCacheSize(); }
/** Clear cache keeps the IPAs installed apps are signed from; Clear stored IPAs deletes only those. */
function confirmClearCache() {
  ask({ title: t("Clear the cache?"), message: t("Deletes pictures, the copy of the catalog and downloads no installed app needs. Installed apps and their stored IPAs stay."),
    ok: t("Clear cache"), run: () => clearFiles("clear_cache") });
}
function confirmClearIpas() {
  ask({ title: t("Clear stored IPAs?"), message: t("Deletes the IPA BariStore keeps for each installed app. The apps stay, but without their IPA: Increased Memory Limit or a new icon waits for the next update, a new certificate downloads the app again, and an IPA you added must be added again."),
    ok: t("Clear stored IPAs"), danger: true, run: () => clearFiles("clear_ipas") });
}
function clearOffline() {
  ask({ title: t("Clear offline sources?"), message: t("Source addresses stay. Apps reload online."),
    ok: t("Clear"), danger: true, run: () => clearFiles("clear_offline") });
}
VIEWS.storage = () => pageHtml(t("Storage"), `<div class="card ics">
    <button class="li tap" onclick="confirmClearCache()">${sq("image")}<span class="grow t">${t("Clear cache")}</span>
      <span class="val">${cacheBytes != null ? mb(cacheBytes) : ""}</span></button>
    <button class="li tap" onclick="clearOffline()">${sq("layers")}<span class="grow t">${t("Offline sources")}</span>
      <span class="val">${cacheBytes != null ? mb(offlineBytes) : ""}</span></button>
    <button class="li tap danger" onclick="confirmClearIpas()">${sq("ipa")}<span class="grow t">${t("Clear stored IPAs")}</span>
      <span class="val">${ipaBytes != null ? mb(ipaBytes) : ""}</span></button></div>`);
