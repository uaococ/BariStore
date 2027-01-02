"use strict";
// ---------------------------------------------------------------- setting
function confirmCertificateRemove(serial) {
  ask({ title: "Remove the certificate?", message: "BariStore forgets it. Apps it signed stay until its profile expires.",
    ok: "Remove", danger: true, run: async () => {
      const r = await actShown("certificate_remove", { serial });
      if (r.ok) toast(t("Certificate removed."));
    } });
}
const THEMES = { system: "System", light: "Light", dark: "Dark" };
/** Setting's check-for-updates row (owner, 2026-12-24): tapping the row only checks
 *  again; a newer build shows an Update pill at its right, and only that pill installs.
 *  Pulling Setting down checks too. Progress shows in the row itself. The state is
 *  BariStore's alone (`S.self`, app.py; ucoooa, 2026-12-27): the page only draws it.
 *  `selfAsked` covers the tap's own instant, before BariStore's state comes back,
 *  as the other asked flags do; it is never a second state.
 *  "Up to date" is not a standing label (ucoooa, 2026-12-30): it shows for three
 *  seconds after a check the user asked for (the row tapped, or Setting pulled
 *  down; both are checkSelf) finds nothing newer, then the row is plain again.
 *  Entering Setting, and the checks BariStore runs by itself, never show it.
 *  `selfLatestUntil` is that showing's deadline and `selfLatestTimer` redraws
 *  the row as it passes; a fresh check replaces both, never stacks them. */
let selfAsked = "";   // "checking" | "updating", only until BariStore's state says so
let selfLatestUntil = 0;
let selfLatestTimer = null;
function showSelfLatest() {
  clearTimeout(selfLatestTimer);
  selfLatestUntil = Date.now() + 3000;
  selfLatestTimer = setTimeout(() => {
    selfLatestUntil = 0;
    selfLatestTimer = null;
    // Only Setting's own page draws the label. Elsewhere the deadline passing
    // changes nothing on screen, and that page redraws fresh when entered.
    if (tab === "setting" && cur().kind === "home") render();
  }, 3000);
}
function hideSelfLatest() {
  clearTimeout(selfLatestTimer);
  selfLatestTimer = null;
  selfLatestUntil = 0;
}
async function checkSelf() {
  if (selfAsked || ["checking", "updating"].includes(S.self?.state)) return;
  haptic();
  selfAsked = "checking";
  render();
  const r = await act("check_self_update", { show: true });
  selfAsked = "";
  if (r.ok && S.self?.state === "latest") showSelfLatest(); else hideSelfLatest();
  render();
}
async function updateSelf() {
  if (selfAsked || S.self?.state === "updating") return;
  haptic();
  // At once, in the row: the tap used to change nothing until the restart
  // (owner, 2026-12-24), the task's first poll coming after the download.
  selfAsked = "updating";
  render();
  const r = await act("update");
  if (!r.ok) {
    // Busy with another task is not a failed update (ucoooa, 2026-12-27):
    // BariStore's state never moved, so the row goes back as it was.
    selfAsked = "";
    toast(r.message, true);
    render();
  }
}
function selfUpdateRow() {
  const self = S.self || { state: "unknown", version: "" };
  const icon = sq("refresh");
  const title = `<span class="grow t ell selftitle">${t("Check for updates")}</span>`;
  // BariStore's state has caught up with the tap (or the update ended):
  // the asked flag's work is done.
  if (selfAsked === "updating" && (self.state === "updating" || ["error", "latest", "updated"].includes(self.state)
      || (S.task?.done && S.task.action === "update"))) selfAsked = "";
  if (self.state === "updating" || selfAsked === "updating") {
    const pct = S.task?.action === "update" && !S.task.done ? S.task.pct : 0;
    return `<button class="li tap" disabled>${icon}
      <span class="grow t ell">${t("Updating BariStore")}</span><span class="get upd busy"><span class="fillbar" data-key="fill" style="width:${pct || 0}%"></span><span class="capspin"></span></span></button>`;
  }
  if (self.state === "checking" || selfAsked === "checking")
    return `<button class="li tap" disabled>${icon}${title}<span class="val selfval selfupdline"><span class="capspin"></span><span>${t("Checking…")}</span></span></button>`;
  const updBtn = `<button class="get upd" onclick="event.stopPropagation();updateSelf()">${t("Update")}</button>`;
  const newTitle = self.version ? `<span class="grow t ell selfnewtitle">${t("New version found: {0}", ver(self.version))}</span>` : "";
  if (self.state === "error" && self.kind === "update")
    return `<div class="li tap" onclick="checkSelf()">${icon}<span class="grow t ell selfbadtitle">${t("Update failed")}</span>
      <button class="get selfretry" onclick="event.stopPropagation();updateSelf()">${t("Try again")}</button></div>`;
  if (self.state === "error" && self.version)
    return `<div class="li tap selfnew" onclick="checkSelf()">${icon}${newTitle}${updBtn}</div>`;
  if (self.state === "error")
    return `<div class="li tap" onclick="checkSelf()">${icon}<span class="grow t ell selfbadtitle">${esc(tr(self.message || ""))}</span>
      <button class="get selfretry" onclick="event.stopPropagation();checkSelf()">${t("Try again")}</button></div>`;
  if (self.state === "available")
    return `<div class="li tap selfnew" onclick="checkSelf()">${icon}${newTitle}${updBtn}</div>`;
  if (self.state === "updated" || (self.state === "latest" && Date.now() < selfLatestUntil))
    return `<button class="li tap" onclick="checkSelf()">${icon}${title}
      <span class="val selfval goodval">${t("Up to date")}</span></button>`;
  return `<button class="li tap" onclick="checkSelf()">${icon}${title}</button>`;
}
VIEWS.home_setting = () => {
  const st = S.setup, set = S.settings;
  // This device's identifier (its UDID) as its own card at the top (ucoooa, 2026-12-30):
  // the whole card copies it on a tap anywhere, with no Copy pill (ucoooa, 2026-12-30,
  // replacing the pill-only copying of earlier the same day), and answers with the list
  // rows' press animation (tap). Before pairing has read one there is nothing to copy,
  // so the card takes no tap and has no press animation either.
  const device = st.udid
    ? `<button class="li tap" data-v="${esc(st.udid)}" onclick="copyValue(this.dataset.v)">${sq("phone")}
        <div class="grow"><div>${t("Device identifier (UDID)")}</div>
        <div class="muted small vers" dir="ltr">${esc(st.udid)}</div></div></button>`
    : `<div class="li">${sq("phone")}
        <div class="grow"><div>${t("Device identifier (UDID)")}</div>
        <div class="muted small">${t("Read automatically once paired")}</div></div></div>`;
  // Apple ID and Certificates are the first group, apart from the rest (ucoooa, 2026-12-27):
  // no account is shown here, only how many are signed in.
  return `<div class="large"><h1>Setting</h1></div>
    <div class="card ics" style="margin-top:6px">${device}</div>
    <div class="card ics">
      ${navRow("push({kind:'account'})", sq("person"), t("Apple ID"), (S.accounts || []).length || "")}
      ${navRow("push({kind:'certificates'})", sq("cert"), t("Certificates"), st.certificates.length || "")}</div>
    <div class="card ics">
      ${navRow("push({kind:'sources'})", sq("layers"), t("Sources"), C.sources.filter((s) => !s.off).length)}
      ${navRow("push({kind:'pairing'})", sq("link"), t("Pairing and loopback"))}
      ${navRow("push({kind:'install'})", sq("sliders"), t("Install options"))}
      ${navRow("push({kind:'modules'})", sq("puzzle"), t("Modules"), activeModules().length || "")}
      ${navRow("push({kind:'scripts'})", sq("code"), t("JIT scripts"), (S.scripts || []).length || "")}
      ${navRow("push({kind:'devices'})", sq("phone"), t("Other devices"), ownDevices().length || "")}</div>
    <div class="card ics">
      ${navRow("push({kind:'appearance'})", sq("moon"), t("Appearance"), t(THEMES[set.theme || "system"]))}
      ${navRow("push({kind:'shortcuts'})", sq("cmd"), t("Shortcuts"))}</div>
    <div class="card ics">
      ${navRow("push({kind:'storage'})", sq("box"), t("Storage"), cacheBytes != null ? mb(cacheBytes + ipaBytes + offlineBytes) : "")}
      ${selfUpdateRow()}</div>
    <div class="foot verfoot">BariStore ${ver(S.version)}</div>`;
};
/** Setting › Certificates (owner, 2026-12-25): the + at the top right adds one (Source's own +);
 *  each certificate is one large card of its six facts, swiped whole to remove it. No list page,
 *  no detail page, no extension-profile or remove buttons. */
VIEWS.certificates = () => {
  const line = (k, v) => `<div class="li"><span class="grow t">${k}</span><span class="val ell" dir="auto">${esc(v)}</span></div>`;
  const copyLine = (k, v, shown = v) => `<button class="li tap copyline" data-v="${esc(v)}" onclick="copyValue(this.dataset.v)"><span class="t copyk">${k}</span>
      <span class="val" dir="auto">${esc(shown)}</span></button>`;
  const middle = (v) => v.length <= 24 ? v : v.slice(0, 12) + "…" + v.slice(-11);
  const cards = S.setup.certificates.map((c) => `<div class="card"><div class="swipe${openSwipe === c.serial ? " open" : ""}" data-url="${esc(c.serial)}" style="--aw:88px">
    <div class="rowacts"><button class="del" tabindex="-1" aria-label="${t("Remove")}" data-serial="${esc(c.serial)}" onclick="confirmCertificateRemove(this.dataset.serial)"><span>${t("Remove")}</span></button></div>
    <div class="slide">${copyLine(t("Serial"), c.serial, middle(c.serial))}${copyLine(t("Bundle ID"), c.app_id)}${copyLine(t("Team ID"), c.team)}
      ${copyLine(t("Team"), c.team_name)}${copyLine(t("Type"), c.type || "")}
      ${line(t("Until"), dateText(c.expires, true))}
      ${(c.tv_profiles || []).map((x) => `<div class="li"><div class="grow"><div class="ell" dir="ltr">${esc(x.app_id)}</div>
        <div class="muted small ell" dir="auto">Apple TV · ${esc(x.name)} · ${esc(t("until {0}", dateText(x.expires, true)))}</div></div>
        <button class="get" data-serial="${esc(c.serial)}" data-id="${esc(x.app_id)}" onclick="removeTvProfile(this.dataset.serial, this.dataset.id)">${t("Remove")}</button></div>`).join("")}
      </div></div></div>`).join("");
  const plus = `<button class="circ addplus" onclick="push({kind:'certificate_add'})" aria-label="${t("Add a certificate")}">${ic("plus")}</button>`;
  return pageHtml(t("Certificates"), `${cards}
    ${foot(t("Sign apps with a certificate you have, beside or instead of an Apple ID. Install asks which signs."))}`, plus);
};
function removeTvProfile(serial, appId) {
  ask({ title: t("Remove the profile for {0}?", appId),
    message: "Apps on an Apple TV cannot be signed with this certificate without one.",
    ok: "Remove", danger: true, run: () => actShown("tv_profile", { serial, remove: appId }) });
}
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
      ? t("Direct connection over Wi-Fi or Personal Hotspot is ready. Pair remotely on this device too for the loopback when neither is there.")
      : t("Direct connection needs a classic pairing file exported once over USB from a computer. Pairing remotely on this device makes the remote pairing, for the loopback only. Both can stay."))}
    ${st.devmode === false ? `<div class="notice">${t("Developer Mode is off: turn it on in {0} (the device restarts).", t("Settings › Privacy & Security › Developer Mode"))}</div>` : ""}
    <div class="card ics" style="margin-top:22px">
      ${st.paired ? `<button class="li tap act" onclick="exportPairing()">${sq("share")}<span class="grow t">${t("Export remote pairing file")}</span></button>` : ""}
      <button class="li tap act" onclick="startPairing()">${sq("refresh")}<span class="grow t">${t(st.paired ? "Redo remote pairing" : "Pair remotely on this device")}</span></button></div>
    <div class="card ics" style="margin-top:22px">${navRow("push({kind:'endpoint'})", sq("globe"), t("Remote endpoint"),
      S.settings.endpoint ? `<bdi dir="ltr">${esc(S.settings.endpoint)}</bdi>` : t("Off"))}</div>`);
};
/** A reflector on another machine in place of the loopback VPN (official issue 179): kept once the device is
 *  reached through it. Set, every device connection goes through it and never falls back to the loopback;
 *  removed, the loopback is used again. */
VIEWS.endpoint = (p) => {
  const now = S.settings.endpoint, busy = p.busy ? "disabled" : "";
  const error = p.error ? `<div class="notice bad">${esc(tr(p.error))}</div>` : "";
  const about = foot(t("For a loopback that runs on another machine, such as a router or a server reached over a VPN. It has to hand back every TCP port to this device, not one alone. The device still needs Wi-Fi."));
  if (now) return pageHtml(t("Remote endpoint"), `<div class="card ics"><div class="li">${sq("globe")}
      <div class="grow ell"><bdi dir="ltr">${esc(now)}</bdi></div>
      <button class="get iconbtn danger" aria-label="${t("Remove")}" ${busy} onclick="setEndpoint('')">${ic("trash")}</button></div></div>${about}${error}`);
  return pageHtml(t("Remote endpoint"), `<div class="card"><input class="field" id="endpoint" autocapitalize="none" autocorrect="off" spellcheck="false"
      inputmode="email" dir="ltr" placeholder="100.64.0.5:49152" aria-label="${t("Remote endpoint")}" ${busy} value="${esc(p.address || "")}"
      oninput="cur().address = this.value" onkeydown="if(event.key==='Enter')setEndpoint(this.value)"></div>
    ${foot(t("The port is optional: BariStore finds it."))}${about}${error}
    <div class="btns"><button class="btn" ${busy} onclick="setEndpoint($('#endpoint').value)">${p.busy ? t("Checking…") : t("Connect")}</button></div>`);
};
async function setEndpoint(address) {
  const p = cur();
  if (p.busy) return;
  letFocusGo();
  p.busy = true;
  p.error = "";
  render();
  const r = await act("endpoint", { address });
  p.busy = false;
  if (r.ok) p.address = "";
  else p.error = r.message;
  if (r.message && (r.ok || cur() !== p)) toast(r.message, !r.ok);
  render();
}
function removePairing(kind) {
  ask({ title: kind === "classic" ? t("Remove the classic pairing?") : t("Remove the remote pairing?"),
    message: kind === "classic"
      ? "The direct connection stops until the file is imported again. The remote pairing stays."
      : "The loopback stops until this device is paired remotely again. The classic pairing stays.",
    ok: "Remove", danger: true, run: async () => {
      const r = await act("remove_pairing", { kind });
      if (!r.ok) { toast(r.message, true); return; }
      toast(r.message);
      if (cur().kind === "pairing") OPEN.pairing(cur());
      render();
    } });
}
function importPairing(kind) {
  pickFile(".plist,.json,application/octet-stream", async (name, data) => {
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
    ${toggleRow("file_access", t("File access"), t("Shows in Files"), set.file_access, false, sq("folder"))}
    ${toggleRow("remove_extensions", t("Remove extensions"), t("Widgets and share extensions will be removed"), set.remove_extensions, false, sq("puzzle"))}
    ${toggleRow("remove_watch", t("Remove Watch App"), t("The Watch app will be removed"), set.remove_watch, false, sq("watch"))}
    ${!S.setup.signed_in ? "" : toggleRow("install_main_profile", t("Use main profile"), t("Extensions share the main profile to save App IDs"), mainProfileOn(), false, sq("idc"))}
    ${toggleRow("increased_memory", t("Raise memory limit"), t("More memory for emulators and LiveContainer"), set.increased_memory, false, sq("cpu"))}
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
  const apps = (S.installed || []).slice().sort(byName).map((a) => ({ id: a.bundle_id, name: a.name }));
  const inLc = lcApps().map((a) => ({ id: "lc " + a.bundle_id, name: a.name }));
  const pick = [...apps, ...inLc].find((a) => a.id === p.app) || apps[0] || inLc[0];
  const opts = (list) => list.map((a) => `<option value="${esc(a.id)}"${a === pick ? " selected" : ""}>${esc(a.name)}</option>`).join("");
  const jit = pick ? `${vpn()}${run("baristore openjit " + pick.id, "Yes")}`
    : `<li class="plain"><div class="muted small">${t("Install an app first.")}</div></li>`;
  const picker = pick ? `<select class="pick" onchange="cur().app=this.value;render()" aria-label="${t("App")}">${opts(apps)}
    ${inLc.length ? `<optgroup label="${t("In LiveContainer")}">${opts(inLc)}</optgroup>` : ""}</select>${profile(pick.id)}` : "";
  return pageHtml(t("Shortcuts"), `<p class="foot" style="padding-top:0">${t("These are guides, not settings: nothing here turns on by itself. Make each one in the Shortcuts app.")}</p><div class="sclist">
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
  act("kept_certificates", { id: p.account || "" }).then((r) => { if (r.ok && r.list && !p.fresh) { p.list = r.list; p.at = r.at; render(); } });
  act("certificates", { id: p.account || "" }).then((r) => { if (r.ok) Object.assign(p, { list: r.list, at: 0, fresh: true }); else { p.error = signInError(r); p.signin = !!r.signin; } render(); });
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
      <button class="li tap act" onclick="actShown('export_certificate',{bscert:true,id:cur().account||''})">${sq("share")}<span class="grow t">${t("Export to BariStore on another device")}</span></button>
      <button class="li tap act" onclick="actShown('export_certificate',{id:cur().account||''})">${sq("share")}<span class="grow t">${t("Export BariStore's certificate")}</span></button>
      <button class="li tap act" onclick="pickP12()">${sq("plus")}<span class="grow t">${t("Import a certificate")}</span></button></div>`);
};
/** Import: a .bscert or .p12 exported by BariStore on another device, and its password. Any file can be picked (iOS
 *  may not offer one whose kind it does not know): the store checks it. */
function pickP12() {
  pickFile(".p12,.bscert,application/octet-stream", (name, base64) => {
    let password = "";
    ask({ title: t("Import a certificate"), ok: t("Import"),
      html: `<p class="ell b">${esc(name)}</p><p class="muted">${t("The password BariStore showed when it exported the file.")}</p>
        <input class="field" id="p12pass" type="text" inputmode="email" autocapitalize="none" autocorrect="off" spellcheck="false" placeholder="${t("Password")}">`,
      check: () => { password = ($("#p12pass")?.value || "").trim(); if (!password) toast("Enter the file's password.", true); return !!password; },
      run: () => actShown("import_certificate", { base64, password, id: cur().account || "" }) });
  });
}
function revokeCert(serial, name) {
  ask({ title: t("Revoke {0}?", name), message: t("Apps signed with it stop opening until they are installed again."), ok: t("Revoke"), danger: true,
    run: () => actShown("revoke_certificate", { serial, id: cur().account || "" }) });
}

// ---------------------------------------------------------------- storage
let cacheBytes = null, ipaBytes = null, offlineBytes = 0;
const mb = (bytes) => `<span dir="ltr">${(bytes / 1e6).toFixed(1)} MB</span>`;
async function loadCacheSize() { const r = await act("cache_size"); if (r.ok) { cacheBytes = r.cache; ipaBytes = r.ipas; offlineBytes = r.offline || 0; render(); } }
OPEN.storage = () => loadCacheSize();
async function clearFiles(action) { const r = await act(action); toast(r.message, !r.ok); loadCatalog(); loadCacheSize(); }
/** Clear cache keeps installed apps' icons and the IPAs they are signed from; Clear stored IPAs deletes only those. */
function confirmClearCache() {
  ask({ title: t("Clear the cache?"), message: t("Deletes pictures (installed apps' icons stay), the copy of the catalog and downloads no installed app needs. Installed apps and their stored IPAs stay."),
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
