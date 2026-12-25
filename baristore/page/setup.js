"use strict";
// ---------------------------------------------------------------- setup
/** Setup: one step at a time, each a screen of its own. Its first step goes on by itself once the connection answers. */
/** The device's iOS, when BariStore could read it: below 27 its RemotePairing cannot pair with BariStore. */
function oldIos() {
  const major = parseInt(String(S.ios || ""), 10);
  return major > 0 && major < 27 ? S.ios : "";
}
/** Setup's connection check: its last answer, and whether one runs (one at a time; a failing one takes under 2 s). */
let vpnMessage = "", checking = false;
async function check(tapped) {
  if (checking) return;
  checking = true;
  if (tapped) render();
  try { const r = await act("check"); vpnMessage = r.ok ? "" : r.message; }
  finally { checking = false; render(); }
}
function login() {
  const email = $("#email").value.trim(), password = $("#password").value;
  if (!email || !password) { toast("Enter your Apple ID email and password.", true); return; }
  letFocusGo();
  actShown("login", { email, password });
}
/** Where setup is: 1 the connection, 2 pairing, 3 the Apple ID (also asked for from Setting beside enterprise
 *  certificates: `signingIn`); 4 is nothing left to ask, and the store opens by itself (no completion
 *  page, owner, 2026-12-24). */
let signingIn = false;
function setupStep() {
  const st = S.setup;
  return !(st.paired || st.classic_paired) ? (st.vpn === true ? 2 : 1) : !st.signed_in && (signingIn || !st.enterprise.length) ? 3 : 4;
}
function signIn() {
  signingIn = true;
  act("settings", { settings: { setup_done: false } });
}
function setupDone() {
  signingIn = false;
  act("settings", { settings: { setup_done: true } });
}
VIEWS.setup = () => {
  const st = S.setup, step = setupStep(), old = oldIos();
  const dots = [1, 2, 3].map((n) => `<i class="${n < step ? "done" : n === step ? "on" : ""}"></i>`).join("");
  const top = `<div class="top"><img src="logo.png" alt=""><b>BariStore</b>${old ? "" : `<div class="steps" aria-label="${t("Step {0} of {1}", step, 3)}">${dots}</div>`}</div>`;
  if (old) {
    return `<div class="setup">${top}<div style="margin-top:12vh">${sq("warn")}</div>
      <h1>${t("BariStore needs iOS 27")}</h1>
      <p class="lead">${t("This device has iOS {0}. BariStore pairs with iOS 27 and later: update the device in {1}, then type <b>baristore</b> in {2} again.",
        esc(old), t("Settings › General › Software Update"), APP)}</p>
      </div>`;
  }
  let body = "";
  if (step === 1) {
    // What the check said: off Wi-Fi it says only that; on Wi-Fi, whether the loopback VPN answers.
    const offWifi = vpnMessage.startsWith("Not on Wi-Fi"), noVpn = vpnMessage.startsWith("The loopback VPN is not");
    const state = (ok) => ok == null ? `<span class="muted small">${t("Checking…")}</span>`
      : ok ? `<span class="small good b">${t("Connected")}</span>` : `<span class="small bad b">${t("Not connected")}</span>`;
    const known = !!vpnMessage;
    body = `<h1>${t("Wi-Fi and a loopback VPN")}</h1>
      <p class="lead">${t("Join <b>Wi-Fi</b> and connect a <b>loopback VPN</b>. BariStore continues by itself.")}</p>
      <div class="card" style="margin-top:22px"><div class="li status">${sq("wifi")}<div class="grow">${t("Wi-Fi")}</div>
          ${state(offWifi ? false : noVpn ? true : null)}</div>
        <div class="li status">${sq("shield")}<div class="grow">${t("Loopback VPN")}</div>${offWifi ? "" : state(noVpn ? false : null)}</div>
        </div>
      ${known && !offWifi && !noVpn ? `<div class="notice bad">${esc(tr(vpnMessage))}</div>` : ""}
      <div class="wait" style="margin-top:18px"><span class="dot"></span>${t("BariStore checks every few seconds.")}</div>
      <div class="end"><button class="btn sec" onclick="check(true)" ${checking ? "disabled" : ""}>${checking ? t("Checking…") : t("Check again")}</button>
        
        <button class="textbtn" onclick="importPairing('classic')">${t("Import a classic pairing file")}</button>
        <button class="textbtn" onclick="openSwitchIn()">${t("Switching from another version?")}</button></div>`;
  } else if (step === 2) {
    body = `<h1>${t("Pair this device")}</h1>
      <p class="lead">${t("Enable Developer Mode in {0}. After a restart, run <b>baristore</b> in {1} and pair again.", t("Settings › Privacy & Security › Developer Mode"), APP)}</p>
      <details><summary>${t("Developer Mode missing?")}</summary>
        <p>${t("Start pairing to reveal it. The floating window shows the code.")} ${t("If the floating window pauses, tap its play button.")}</p></details>
      ${settingsDrawing()}
      <div class="end"><button class="textbtn later" onclick="setupDone()">${t("Pair later")}</button>
        <button class="textbtn" onclick="importPairing('classic')">${t("Import a classic pairing file")}</button>
        <button class="btn" onclick="startPairing()">${ic("link")}${t("Start pairing")}</button></div>`;
  } else if (step === 3) {
    body = `<h1>${t("Apple ID")}</h1>
      <p class="lead">${t("Sign in with your Apple ID. A free one is enough.")}</p>
      ${st.devmode === false ? `<div class="notice">${t("Developer Mode is off: turn it on in {0} (the device restarts).", t("Settings › Privacy & Security › Developer Mode"))}</div>` : ""}
      <div class="card" style="margin-top:20px">
        <input class="field" id="email" type="email" autocomplete="username" autocapitalize="none" spellcheck="false" placeholder="${t("Apple ID email")}" value="${esc(st.email)}">
        <input class="field" id="password" type="password" autocomplete="current-password" placeholder="${t("Password")}"
          onkeydown="if(event.key==='Enter')login()"></div>
      <div class="foot" style="padding-left:16px;padding-right:16px">${t("Your password stays on this device and is never saved.")}</div>
      <div class="card" style="margin-top:20px">${navRow("push({kind:'anisette'})", sq("server"), t("Anisette server"),
        S.settings.anisette ? t("Manual") : t("Automatic"))}</div>
      <div class="end"><button class="btn" onclick="login()">${t("Sign in")}</button>
        ${st.enterprise.length ? `<button class="textbtn" onclick="setupDone()">${t("Not now")}</button>`
          : `<button class="textbtn" onclick="push({kind:'enterprise'})">${t("Use a certificate instead")}</button>${again}`}</div>`;
  } else {
    // Nothing left to ask (paired, and signed in or a certificate in):
    // no completion page, the store opens by itself.
    setupDone();
    return "";
  }
  return `<div class="setup">${top}${body}</div>`;
};

// ---------------------------------------------------------------- the anisette server (setup and Setting)
OPEN.anisette = (p) => Object.assign(p, { mode: S.settings.anisette ? "select" : "auto", adding: "", http: false, busy: "", error: "", errorAt: "" });
/** The user's own servers (and one chosen before BariStore kept a list of them). */
function anisetteAdded() {
  const chosen = S.settings.anisette || "", list = (S.settings.anisette_servers || []).filter((u) => !S.anisette_defaults.includes(u));
  if (chosen && !(S.anisette_defaults || []).includes(chosen) && !list.includes(chosen)) list.push(chosen);
  return list;
}
VIEWS.anisette = (p) => {
  const chosen = S.settings.anisette || "", select = p.mode === "select";
  const error = (at) => p.error && p.errorAt === at ? `<div class="notice bad">${esc(tr(p.error))}</div>` : "";
  const row = (url, own) => {
    const http = url.startsWith("http://");
    const note = p.busy === url ? t("Checking the server…") : http && own ? t("Added by you · not secure (HTTP)") : "";
    return `<div class="li tap endpoint"><button class="rowopen" aria-pressed="${chosen === url}" data-url="${esc(url)}" onclick="chooseAnisette(this.dataset.url)">
      <div class="grow"><div class="ell">${esc(url.replace(/^https?:\/\//, ""))}</div><div class="small ${http && own ? "warn" : "muted"}">${note}</div></div></button>
      ${own ? `<button class="get" data-url="${esc(url)}" onclick="event.stopPropagation();removeAnisette(this.dataset.url)">${t("Remove")}</button>` : ""}
      ${chosen === url ? ic("check", "check") : ""}</div>`;
  };
  const added = anisetteAdded();
  const key = select ? "fallback_manual" : "fallback_auto";
  return pageHtml(t("Anisette server"), `<p class="foot" style="padding-top:0">${t("Anisette provides device data for sign-in. Your Apple ID and password are not sent to the server.")}</p>
    <div class="seg" style="margin-top:14px"><button class="${select ? "" : "on"}" onclick="anisetteMode('auto')">${t("Automatic")}</button>
      <button class="${select ? "on" : ""}" onclick="anisetteMode('select')">${t("Manual")}</button></div>
    <div class="card" style="margin-top:14px">${toggleRow(key, t("Try other servers"),
      t("If this server fails, other listed servers may receive your Anisette device data."),
      select ? S.settings.fallback_manual === true : S.settings.fallback_auto !== false, !!p.busy)}</div>
    ${!select ? error("mode") : `
      ${chosen ? "" : foot(t("Pick one. Until then BariStore stays on Automatic."))}
      ${lab(t("Servers"))}<div class="card">${(S.anisette_defaults || []).map((u) => row(u, false)).join("")}</div>
      ${added.length ? `${lab(t("Other servers"))}<div class="card">${added.map((u) => row(u, true)).join("")}</div>` : ""}
      ${error("pick")}
      ${lab(t("Add your own"))}<div class="card"><input class="field" id="anisette" type="url" autocapitalize="none" spellcheck="false"
        placeholder="https://ani.example.com" value="${esc(p.adding)}" oninput="cur().adding=this.value"></div>
      ${p.http ? `<div class="notice">${t("This address uses HTTP, which is not secure: anyone on the network can read and change what the server sends. Use https:// if the server offers it.")}</div>
        <div class="btns"><button class="btn bad" onclick="addAnisette(true)">${t("Add anyway")}</button></div>` : ""}
      ${error("add")}
      <div class="btns"><button class="btn sec" ${p.busy ? "disabled" : ""} onclick="addAnisette(false)">${p.busy === "add" ? t("Checking the server…") : t("Add server")}</button></div>`}`);
};
/** Automatic is saved at once; Manual shows the servers, and the setting changes with the first pick. */
async function anisetteMode(mode) {
  const p = cur();
  const changed = p.mode !== mode;
  p.mode = mode; p.error = "";
  render();
  if (changed) revealSection(mode === "select" ? $(".seg ~ .card") : $(".seg")?.nextElementSibling);
  if (mode !== "auto" || !S.settings.anisette) return;
  const r = await act("anisette", { url: "" });
  if (r.ok) toast(r.message); else { p.error = r.message; p.errorAt = "mode"; render(); }
}
async function chooseAnisette(url) {
  const p = cur();
  if (p.busy || url === S.settings.anisette) return;
  p.busy = url; p.error = ""; render();
  const r = await act("anisette", { url });
  p.busy = "";
  if (r.ok) toast(r.message); else { p.error = r.message; p.errorAt = "pick"; }
  render();
}
/** A server of the user's own: checked, kept and chosen. Plain HTTP only after a warning. */
async function addAnisette(anyway) {
  const p = cur();
  letFocusGo();
  const url = (p.adding || "").trim();
  p.adding = url; p.error = "";
  if (!/^https?:\/\/[^\s\/]+/i.test(url)) {
    p.http = false; p.error = "Enter the server's address, starting with https://"; p.errorAt = "add"; render(); return;
  }
  if (/^http:\/\//i.test(url) && !anyway) { p.http = true; render(); return; }
  p.http = false; p.busy = "add"; render();
  const r = await act("anisette_add", { url });
  p.busy = "";
  if (r.ok) { p.adding = ""; toast(r.message); } else { p.error = r.message; p.errorAt = "add"; }
  render();
}
function removeAnisette(url) {
  if (cur().busy) return;
  act("anisette_remove", { url });
}

// ---------------------------------------------------------------- an enterprise certificate (setup and Setting)
/** Its .p12 (and password) and its .mobileprovision. Nothing goes to Apple. */
OPEN.enterprise = (p) => Object.assign(p, { archiveName: "", p12: "", p12Name: "", profile: "", profileName: "", pass: "", ...p });
VIEWS.enterprise = (p) => {
  const file = (key, label, accept, icon) => `<button class="li tap" onclick="pickCertificateFile('${key}', '${accept}')">
      ${icon}<div class="grow"><div>${label}</div><div class="muted small ell">${esc(p[key + "Name"] || t("Not chosen"))}</div></div>
      ${p[key] || p[key + "Name"] && key === "archive" ? ic("check", "check") : `<span class="get">${t("Choose")}</span>`}</button>`;
  return pageHtml(t("Add a certificate"), `<p class="foot" style="padding-top:0">${t("Sign apps with a certificate you have (a .p12 and the .mobileprovision made for it), beside or instead of an Apple ID: Install asks which signs. Nothing is sent to Apple. Apps last as long as the profile; JIT needs an Apple ID's certificate.")}</p>
    <div class="card ics" style="margin-top:16px">${file("archive", t("Archive (.zip)"), ".zip,application/zip", sq("box"))}
      ${file("p12", t("Certificate (.p12)"), ".p12,application/x-pkcs12", sq("cert"))}
      ${file("profile", t("Profile (.mobileprovision)"), ".mobileprovision", sq("idc"))}</div>
    <div class="card" style="margin-top:12px"><input class="field" id="entpass" type="text" autocapitalize="none" autocorrect="off" spellcheck="false"
      placeholder="${t("The .p12's password")}" oninput="cur().pass = this.value"></div>
    <div class="btns"><button class="btn" onclick="useEnterprise()">${t("Add")}</button></div>`);
};
/** A certificate's file, looked at as it is picked: an image or another file is said so before any password (E10). */
function pickCertificateFile(key, accept) {
  pickFile(accept, async (name, data) => {
    const r = key === "archive" ? await act("certificate_archive", { data })
      : await act("certificate_file", { kind: key, data });
    if (!r.ok) { toast(r.message, true); return; }
    const q = cur();
    if (q.kind !== "enterprise") return;
    if (key === "archive") {
      q.archiveName = name;
      q.p12 = r.p12; q.p12Name = r.p12_name;
      q.profile = r.profile; q.profileName = r.profile_name;
    } else {
      q[key + "Name"] = name;
      q[key] = data;
    }
    render();
  });
}
async function useEnterprise() {
  const p = cur();
  if (!p.p12 || !p.profile) { toast("Choose the .p12 and the profile.", true); return; }
  const r = await act("enterprise", { p12: p.p12, password: p.pass || "", profile: p.profile });
  if (!r.ok) { toast(r.message, true); return; }
  goBack();
  toast(r.message);
}

// ---------------------------------------------------------------- switching from Open Minis or rootshell
// Their last builds (1.1.3, 1.2.4) make one file of everything they keep, locked with a password the user chose
// (Setting › Switch to a-Shell); here it is taken in place of setup (switch.py). The file comes from a-Shell's folder
// in Files (found by BariStore), from the file picker, or pasted (their page can copy it when no share sheet opens).
function openSwitchIn() { push({ kind: "switchin" }); }
OPEN.switchin = (p) => {
  Object.assign(p, { files: null, text: "", name: "", path: "", pw: "", paste: false, busy: false, show: false });
  act("switch_files").then((r) => {
    p.files = r.ok ? r.files : [];
    if (!p.text && !p.path && p.files.length) { p.path = p.files[0].path; p.name = p.files[0].name; }
    render();
  });
};
VIEWS.switchin = (p) => {
  const when = (ts) => new Date(ts * 1000).toLocaleString(locale(), { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const found = (p.files || []).map((f) => `<button class="li tap" data-path="${esc(f.path)}" data-name="${esc(f.name)}" onclick="useFoundSwitch(this.dataset.path, this.dataset.name)">
      ${sq("box")}<div class="grow"><div class="ell">${esc(f.name)}</div><div class="muted small">${esc(f.where)} · ${esc(when(f.made))}</div></div>
      ${p.path === f.path ? ic("check", "check") : ""}</button>`).join("");
  const chosen = p.path ? "" : p.text ? `<div class="notice">${esc(p.name || t("Pasted"))}: <span dir="ltr">${Math.ceil(p.text.length / 1000)} KB</span></div>` : "";
  return pageHtml(t("Switching to {0}", APP), `<p class="foot" style="padding-top:0">${t("From BariStore on Open Minis or rootshell: there, <b>Setting › Switch to a-Shell</b> makes one file of everything (Apple ID session, certificate, pairing, apps, sources). Take it here with its password: no setup, no pairing, no sign-in.")}</p>
    ${lab(t("The file"))}
    ${p.files === null ? `<div class="card"><div class="empty">${t("Looking in {0}'s folder…", APP)}</div></div>`
      : found ? `<div class="card ics">${found}</div>` : foot(t("No switch file in {0}'s folder (On My iPhone › {0}).", APP))}
    <div class="btns" style="flex-direction:row"><button class="btn sec" onclick="chooseSwitchFile()">${t("Choose the file")}</button>
      <button class="btn sec" onclick="pasteSwitch()">${t("Paste it")}</button></div>
    ${p.paste ? `<div class="card" style="margin-top:12px"><textarea id="swtext" class="field" style="min-height:110px" placeholder="${t("Paste the copied file here")}"
      oninput="const q = cur(); q.text = this.value; q.path = ''; q.name = ''"></textarea></div>` : ""}
    ${chosen}
    ${lab(t("Password"))}
    <div class="card"><input class="field" id="swpw" type="${p.show ? "text" : "password"}" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false"
      placeholder="${t("The file's password")}" oninput="cur().pw = this.value">
      ${toggleRow("page:show", t("Show the password"), "", p.show)}</div>
    ${foot(t("BariStore here then goes on where the other one was. Delete the file once it works."))}
    <div class="btns"><button class="btn" onclick="switchIn()" ${p.busy ? "disabled" : ""}>${p.busy ? t("Switching…") : t("Switch")}</button></div>`);
};
function useFoundSwitch(path, name) { Object.assign(cur(), { path, name, text: "", paste: false }); render(); }
function chooseSwitchFile() {
  pickFile("", (file) => {
    if (file.size > 32 << 20) { toast("That is not a switch file: it is too big.", true); return; }
    const reader = new FileReader();
    reader.onload = () => {
      const p = cur();
      if (p.kind !== "switchin") return;
      Object.assign(p, { text: String(reader.result), name: file.name, path: "", paste: false });
      render();
    };
    reader.onerror = () => toast("That file cannot be read.", true);
    reader.readAsText(file);
  }, "file");
}
function pasteSwitch() { Object.assign(cur(), { paste: true, path: "" }); render(); setTimeout(() => $("#swtext")?.focus(), 60); }
async function switchIn() {
  const p = cur();
  if (p.busy) return;
  if (!p.path && !p.text.trim()) { toast("Choose the switch file first.", true); return; }
  if (!p.pw) { toast("Type the file's password.", true); return; }
  p.busy = true;
  render();
  let r;
  try {
    const res = await timed(T + "/api/switch", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: p.path ? "" : p.text.trim(), path: p.path, password: p.pw.normalize("NFC") }) }, 120000);
    r = await res.json();
  } catch (e) {
    r = { ok: false, message: notAnswering() };
  }
  p.busy = false;
  if (!r.ok) { render(); toast(r.message, true); return; }
  document.querySelectorAll(".toast").forEach((el) => el.remove());
  stacks.setup = [{ kind: "setup" }];
  tab = "featured";
  await poll();
  render();
  switched(r);
  // The sources that came with it.
  act("catalog_refresh").then(() => setTimeout(loadCatalog, 800));
}
/** What came with the switch file. */
function switched(r) {
  // switch.summary's parts: "paired with …", "signed in as …", "3 apps".
  const what = String(r.what || "").split(", ").map((part) => {
    const n = /^(\d+) apps?$/.exec(part);
    return n ? plural(+n[1], "app") : tr(part);
  }).join(t(", "));
  inform({ title: t("Welcome to {0}", APP), ok: r.done ? t("Open the store") : t("OK"),
    html: `<p>${t("Everything from BariStore on {0} is here: {1}.", esc(tr(r.origin)), esc(what))}</p>
      <p class="muted">${r.deleted ? t("The switch file was deleted: nothing needs it any more.") : t("Delete the switch file in the Files app now: nothing needs it any more.")}</p>
      <p class="muted">${t("From now on use this BariStore: it keeps your apps signed. The old one can be deleted.")}</p>
      ${r.done ? "" : `<p class="warn">${t("Finish setup on this page: the file did not hold everything.")}</p>`}` });
}
