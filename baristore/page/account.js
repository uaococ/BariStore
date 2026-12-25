"use strict";
// ---------------------------------------------------------------- account
/** The device's iOS, when BariStore could read it: below 27 its RemotePairing cannot pair with BariStore,
 *  so the whole store is held by the blocked page (nav.js render). */
function oldIos() {
  const major = parseInt(String(S.ios || ""), 10);
  return major > 0 && major < 27 ? S.ios : "";
}
function blockedHtml() {
  const old = oldIos();
  return `<div class="blocked"><div class="top"><img src="logo.png" alt=""><b>BariStore</b></div>
    <div style="margin-top:12vh">${sq("warn")}</div>
    <h1>${t("BariStore needs iOS 27")}</h1>
    <p class="lead">${t("This device has iOS {0}. BariStore pairs with iOS 27 and later: update the device in {1}, then type <b>baristore</b> in {2} again.",
      esc(old), t("Settings › General › Software Update"), APP)}</p></div>`;
}
/** Asked once BariStore is up: whether the device answers (its apps are read then). */
async function checkConnection() {
  try { await act("check"); } catch (e) {}
  render();
}
function login() {
  const email = $("#email").value.trim(), password = $("#password").value;
  if (!email || !password) { toast("Enter your Apple ID email and password.", true); return; }
  letFocusGo();
  actShown("login", { email, password });
}
/** The Anisette server row, the one way it is shown (ucoooa, 2026-12-26): the
 *  chosen server's own address, or Automatic when none is chosen. */
function anisetteRow() {
  const chosen = S.settings.anisette || "";
  return navRow("push({kind:'anisette'})", sq("server"), t("Anisette server"),
    esc(chosen ? chosen.replace(/^https?:\/\//, "") : t("Automatic")));
}
function confirmSignOut() {
  ask({ title: "Sign out?", message: "BariStore forgets this Apple ID session. Installed apps stay.", ok: "Sign out", danger: true,
    run: () => act("sign_out") });
}
/** Setting › Apple ID, the one account page (ucoooa, 2026-12-26: no page
 *  between Setting and the sign-in form): signed out, the form itself;
 *  signed in, the account, its App IDs and certificates, sign in again and
 *  sign out. The Anisette server row is on it either way. Both fields are
 *  type text with the email keyboard, the password masked by CSS instead of
 *  type password: the secure keyboard differs from the email one, and
 *  switching between two keyboards jumped the page and left the caret in
 *  the wrong place on the device (ucoooa, 2026-12-26). */
VIEWS.account = () => {
  const st = S.setup;
  if (st.signed_in) return pageHtml(t("Apple ID"), `<div class="card"><div class="li"><div class="grow"><div class="ell b" dir="auto">${esc(st.name || st.email)}</div><div class="muted small ell" dir="auto">${esc(st.name ? st.email : st.team_name || st.team)}</div></div></div></div>
    <div class="card ics" style="margin-top:22px">${navRow("push({kind:'appids'})", sq("idc"), t("App IDs"),
      S.app_ids?.list && S.app_ids.free ? t("{0} of {1} left", S.app_ids.left, S.app_ids.max) : "")}${navRow("push({kind:'certs'})", sq("cert"), t("Apple certificates"))}${anisetteRow()}</div>
    <div class="card" style="margin-top:22px"><button class="li tap" onclick="actShown('reauthenticate')"><span class="grow t center">${t("Sign in again")}</span></button>
      <button class="li tap danger" onclick="confirmSignOut()"><span class="grow t center">${t("Sign out")}</span></button></div>`);
  return pageHtml(t("Apple ID"), `<p class="foot" style="padding-top:0">${t("Sign in with your Apple ID. A free one is enough.")}</p>
    ${st.devmode === false ? `<div class="notice">${t("Developer Mode is off: turn it on in {0} (the device restarts).", t("Settings › Privacy & Security › Developer Mode"))}</div>` : ""}
    <div class="card" style="margin-top:20px">
      <input class="field" id="email" type="text" inputmode="email" autocomplete="username" autocapitalize="none" autocorrect="off" spellcheck="false" placeholder="${t("Apple ID email")}" value="${esc(st.email)}">
      <input class="field masked" id="password" type="text" inputmode="email" autocomplete="current-password" autocapitalize="none" autocorrect="off" spellcheck="false" placeholder="${t("Password")}"
        onkeydown="if(event.key==='Enter')login()"></div>
    <div class="foot" style="padding-left:16px;padding-right:16px">${t("Your password stays on this device and is never saved.")}</div>
    <div class="card ics" style="margin-top:20px">${anisetteRow()}</div>
    <div class="btns"><button class="btn" onclick="login()">${t("Sign in")}</button></div>`);
};

// ---------------------------------------------------------------- the anisette server (Setting)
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
      ${lab(t("Add your own"))}<div class="card"><input class="field" id="anisette" type="text" inputmode="email" autocapitalize="none" autocorrect="off" spellcheck="false"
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

// ---------------------------------------------------------------- an enterprise certificate (Setting)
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
    <div class="card" style="margin-top:12px"><input class="field" id="entpass" type="text" inputmode="email" autocapitalize="none" autocorrect="off" spellcheck="false"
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
