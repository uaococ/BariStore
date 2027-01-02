# How BariStore works (a-Shell)

BariStore does on one iPhone or iPad what sideloading tools do from a computer: it pairs with the device, signs
apps with your Apple ID (or a certificate) and installs them. This is the uaococ/BariStore fork, based on
BariStore 1.7.1 (this fork adds its own build number): Simplified Chinese only, black and white, three tabs (Source, Apps, Setting), no
preloaded source, and no official workflows running for it. It runs in
[a-Shell](https://apps.apple.com/app/id1473805438)'s own Python 3.13. Pairing in detail:
[pairing.md](pairing.md); the Shortcuts: [shortcut.md](shortcut.md).

- [The pieces](#the-pieces)
- [Install and start](#install-and-start)
- [The store page](#the-store-page)
- [Behind other apps: Picture in Picture](#behind-other-apps-picture-in-picture)
- [Reaching the device: a loopback VPN](#reaching-the-device-a-loopback-vpn)
- [Pairing](#pairing)
- [A session with the device](#a-session-with-the-device)
- [Apple ID and certificates](#apple-id-and-certificates)
- [Installing an app](#installing-an-app)
- [Refreshing](#refreshing)
- [Sources, updates and other apps](#sources-updates-and-other-apps)
- [Links](#links)
- [JIT](#jit)
- [Where things are kept](#where-things-are-kept)
- [Safe by design](#safe-by-design)
- [Free Apple ID limits](#free-apple-id-limits)
- [Tests](#tests)

## The pieces

| Piece | What it is | What BariStore uses it for |
|---|---|---|
| a-Shell or a-Shell mini | A terminal app on the App Store (holzschu/a-shell), and its smaller build | Runs BariStore's Python, shows its page in a web view of BariStore's own, opens other apps' links |
| A classic pairing file | Lockdown certificates and IDs imported from a computer | Lets BariStore reach the device direct over Wi-Fi or Personal Hotspot, no loopback VPN |
| A loopback VPN | A VPN that hands `10.7.0.1` back to the device | Lets BariStore reach the device's own developer services when direct is not there; JIT always needs it |
| Apple's servers | Sign-in and developer services, as Xcode uses them | Certificates, App IDs and profiles for your apps |
| An anisette server | Device-identity data Apple's sign-in asks for | Signing in with your Apple ID |

a-Shell's Python has threads, every socket option, `http.server`, `ssl`, `cryptography` (3.4.8) and Pillow, and
it runs a-Shell's own commands for `subprocess` (`internalbrowser`, `openurl`, `isForeground`).
BariStore uses nothing else: no package is installed with pip. a-Shell's WebAssembly has no sockets, so the
Rust build cannot run there.

**a-Shell mini** is the same app without the big extras (TeX, Node, clang, the science packages). Read in
holzschu/a-shell (2026-12-01): the same code sets `TERM_PROGRAM=a-Shell` and runs `internalbrowser`, `openurl`,
`isForeground` and the Shortcuts' Execute Command; its Python is the same 3.13 with `cryptography`, but without
Pillow. There BariStore keeps pictures as they are, makes Apple's CgBI icons plain itself, and
reads and sizes the icon you choose with `png.py` (its own PNG code). It names the app as the device does
(`APPNAME`): "On My iPhone › a-Shell mini" in Files, for one.

## Install and start

```sh
curl -fsSL https://raw.githubusercontent.com/uaococ/BariStore/main/docs/install.sh | sh
```

`docs/install.sh` (the website serves it) downloads main's tarball, puts the `baristore` package in
`~/Documents/.baristore/app` (in one move: a failed download leaves the installed one as it was) and the
`baristore` command in `~/Documents/bin`, where a-Shell looks for commands; a file there that starts with
`#!/usr/bin/env python3` runs through Python. Then `baristore` opens the store. Outside a-Shell (Open Minis's and
rootshell's old install lines reach the same address) it installs nothing and says where BariStore went.

| Command | |
|---|---|
| `baristore` | the store (or, when one runs, its page) |
| `baristore refresh` | Refresh all, without the page (or in the running store); one line of answer |
| `baristore openjit APP [script]` | an app with JIT |
| `baristore openjit lc APP [script]` | an app inside LiveContainer with JIT |
| `baristore update` | the newest build |
| `baristore log` | the log and a short report |
| `baristore --version` | |

Before the first pairing the first start sends one mDNS question to this device's own Wi-Fi address, so iOS asks
for Local Network access while a-Shell is in front; refused, the terminal says where to allow it.

## The store page

`baristore` runs the store in its a-Shell window: a small HTTP server on a port of `127.0.0.1`, under an address
with a random key, shown in a web view of BariStore's own, over a-Shell's window (iPhone and iPad; untested on an iPad), which UIKit
sizes above the keyboard and turns with the device. a-Shell's own web view (`internalbrowser`, its navigator bar
hidden) shows it only where the own view cannot be presented. The page asks for the store's state about
once a second and sends what you tap as actions. Long work runs as the one task at a time, on a thread of its own;
an install's progress shows in the button that was tapped (the other buttons greyed; tapping it again
asks to cancel), other work in a square in the middle, and its questions (a code, a choice) in alerts; it keeps
answering meanwhile. A plain end — success, a refresh's or a delete's failure, pairing, signing in,
BariStore's own update — is a short toast at the top with a tap of feedback, not a dialog to dismiss; a
next step, a share and a held note keep the square. Every task has **Cancel**: the task stops at its next step, and what it already did stays
(an app that was being installed when Cancel came is installed to the end, as a half-sent install would be
worse).

- **Quit:** `quit` typed in its window, or a swipe to the right on the exit screen (below); `log` prints the log. An empty line does nothing: a Shortcut can send one
  after its command.
- **Typed again** (in another window, or from the Shortcut), `baristore` only shows the running store's page.
  `~/Documents/.baristore/running` says where it answers, and the next run answers there too: a page left open, or
  one a-Shell restores after iOS ended it, finds it again.
- **The listener is made again** when it stops answering (iOS takes a suspended app's sockets): the store asks its
  own address every 3 s, and two misses in a row make a new listener on the same port. A check that hung counts
  as a miss, not as a suspension. The page shows "Reconnecting…" meanwhile and goes on by itself.
- **After an update** the store starts again into the new build, in the same Python, at the same address
  (`launcher.py`): the page says "Updated to …" and reloads. If the new build cannot start, the log says why;
  typing `baristore` starts it.
- **Its look** is iOS's own, in black and white: grouped lists on a neutral grey, large titles, a tab bar
  that floats on a tab's home (a sidebar on an iPad) with the three tabs Source, Apps and Setting, pages
  that slide in. Source is one list of every app from the sources in their own order, under a search
  capsule and a + for adding an IPA; Apps groups the installed apps by how they were signed (Apple ID,
  Certificate, Its own signature); Setting holds sources, modules, pairing and loopback, other devices,
  certificates, install options, JIT scripts, appearance, Shortcuts, storage and Check for updates. There
  is no news, categories or recommendations page, no Help, Support or About page, no proxy setting and no
  language row: the page and the commands always speak Simplified Chinese. A tab tapped opens at its home.
  Nothing is blurred (WebKit draws a blur again at every frame). A press sinks what is tapped; the tab bar's
  lens can be held and slid to another tab. Setting › Appearance › Black background puts dark mode on pure
  black (OLED). The logo is a PNG (`logo.png`, 512 px); `icon.png` is the same without its rounded corners (iOS rounds it), the icon of a Home Screen Shortcut and of the profile's Web Clip.
- **Swipes.** On a page, a swipe toward the back from anywhere, the screen's edges too, goes back one page,
  however the page was opened (a tap, a link, a Shortcut), with the page under it drawn from the first frame
  (each page is a layer of its own, kept with its scroll). A finger a little off, up or down, does not move it.
  At a tab's home only a swipe from the back side's edge does something: the page's own code slides the store
  away to the exit screen ("Are you sure you want to quit BariStore?"); any other swipe there does nothing. On the exit
  screen, a red half-circle, Quit, at the screen's left edge (swipe to the right, or tap): BariStore quits and
  a-Shell's terminal comes back; a green one, Go back, at the right edge (swipe to the left from anywhere, the edge
  too, or tap): the store. Nothing moves while an alert, a menu, a question, a task's square, pairing is open. What moves sideways itself (a source's row, the tab bar, a slider) keeps its swipe. BariStore's
  Python runs inside a-Shell's process, so `bridge.py` presents the page's web view over a-Shell's window through the
  Objective-C runtime (ctypes, on the main thread), with WebKit's own swipes off (the edges are the page's). Only where
  that cannot be (no runtime, a failed step) the page is shown in a-Shell's browser: the bridge then hides its bar,
  clears its history before the page so that the exit screen is the first entry (whose edge swipe a-Shell takes to its
  terminal), and with it WebKit's swipe brings the exit screen at a tab's home. It puts all of it
  back when BariStore quits. What the page keeps for the session belongs to its run: BariStore started again
  opens at Source, never at an exit screen left from the run before.
- **Coming back is the same every time** (the one protection against a white page): a-Shell loads the page again
  each time it comes in front. The page paints its background first, then draws what it kept for the session
  (the tab, its pages, where each was scrolled, BariStore's last state and catalog) before it asks BariStore for
  anything; the store makes its listener again at once after a stop, and loads a page that asks nothing within
  1.5 s again.
- **The log** (`baristore log`) leaves out passwords, tokens, keys, the Apple ID, names, team, device's
  name and UDID, certificates, emails, URL queries and home paths.

## Behind other apps: Picture in Picture

iOS stops a-Shell seconds after it leaves the screen unless it plays something. Two tasks go on behind another
app: **pairing** (Settings is in front) and **Install to LiveContainer** of an IPA you added (LiveContainer
downloads it from BariStore). Their tap starts a Picture in Picture: a canvas drawn by the page, played as a muted
video. It keeps a-Shell running and shows how the task goes: where to go in Settings, the pairing code, "Paired";
LiveContainer receiving the app with a progress bar. It closes a few seconds after the task ends; Cancel ends the wait. No sound is played for them. WebKit pauses the video when a-Shell
leaves the front: a muted video may play again without a tap, and the page plays it again at once. When iOS closes
the Picture in Picture (back in a-Shell), the task's square offers **Show Picture in Picture** to start it again.
Serving an app's JIT on a device with TXM goes on behind that app too, after its task: silent audio keeps a-Shell
running then, with no Picture in Picture ([JIT](#jit)).

a-Shell's web view plays video only full screen on an iPhone, so Picture in Picture is asked for on the paused
video first and then it plays, both inside the tap ([pairing.md §9](pairing.md#9-picture-in-picture-and-keeping-a-shell-running)).

Every other task needs a-Shell in front. BariStore notices a stop afterwards (a one-second ticker whose second took
5 s or more): the log says so, and a task that failed meanwhile says why. A stop with no task cut short needs no
notice.

## Reaching the device: direct first, then a loopback VPN

With a classic pairing file imported, BariStore reaches the device direct first, as iPadn does: TCP to the
device's own Wi-Fi address (`en0`, up and running) or, with no Wi-Fi, its Personal Hotspot address
(`bridge100`, up) at port 62078, StartSession, TLS with the file's host certificate, a live heartbeat, then
each service at its own port. The plain dial is the only dial, on Wi-Fi and hotspot alike, dialled twice
waiting 3 s each — for the probe, the session and every service port alike, one layer of retries. Every
operation re-routes: direct
failing before any service work falls back to the loopback below when there is one, and otherwise reports
the direct failure itself. JIT's services are not reachable this way; JIT always uses the loopback. No
session is ever kept or reused (ucoooa, 2026-12-25): every check probes and verifies for real, every
operation opens its own session, and each is closed as soon as its work is done — a task's sessions all
close when the task ends, however it ends, heartbeat thread included. Within one task one session may
serve its apps; across tasks and checks nothing is left open.

Without a classic pairing file, an app cannot talk to its own device's developer services directly: they listen on the device's network side.
A loopback VPN hands every packet for `10.7.0.1` straight back to the device with source and destination swapped.
So a connection to `10.7.0.1` reaches the device's own services as if from another computer on the network.

LocalDevVPN did only this; it left the App Store on 2026-12-10 (who has it keeps it). Proxy apps do it with a rule
for `10.7.0.1`: a `loopback-address` that hands back TCP for it, or an IP rewrite that reflects every packet.

**The reflector need not run on the device.** What counts is that the packet itself comes back into iOS's own network
stack: sent to `10.7.0.1`, returned with source and destination swapped (or, as the device's pairing service
refuses its own address as a source, with the destination changed to the device's address and the source to
another one). A router can do that, and so can another machine behind a VPN that carries packets as they are, such as
Tailscale's or WireGuard's own app ([a GL.iNet router](https://github.com/PatrickPro/glinet-app-sidestore-loopback) and
[a small server](https://github.com/huchunju1/baristore-loopback) are such setups by others). A proxy app that ends the TCP
connection in a stack of its own and opens another one from there cannot: the device never sees the packet. Loon
does so with a remote node, and without its IP rewrite.

A reflector that answers at an address of its own, rather than at `10.7.0.1`, is named in **Setting › Pairing and
loopback › Remote endpoint**: an IPv4 address or a name, with the RemotePairing port if it is known. BariStore then
uses it in place of the loopback VPN (and of the direct connection), for the pairing service and for the tunnel.
Each session's tunnel has a port the device picks anew, so the endpoint must carry every TCP port unchanged: one
forwarded port is not enough. It is kept only once the device was reached through it. The device still needs Wi-Fi.

A VPN must not give the device `10.7.0.1` as its **own** address: what is sent there then never leaves the device, and
its services refuse it. LocalDevVPN's tunnel IP is `10.7.1.1`, its device IP `10.7.0.1`.

Before each connection BariStore checks both: Wi-Fi from one `getifaddrs` snapshot (`en0` up and running
with an IPv4 address; the same snapshot judges hotspot, VPN, cellular, broadcast and IPv6, interface state
included, so a stale address on a down interface counts for nothing), then, at once,
a datagram from a port of its own to that same port at `10.7.0.1` and a TCP connection to `10.7.0.1` on the port
of a listener of its own: either comes back only through a loopback VPN.

**Off Wi-Fi.** Mobile data is simply used; BariStore does not ask. With a classic pairing file and
Personal Hotspot on, the device is reached direct over the hotspot (`bridge100`), as iPadn does, while
Apple and downloads go on mobile data — no Airplane Mode, no loopback VPN. Without that direct channel,
on mobile data the VPN answers but the device takes no new connection; in Airplane Mode it does, and
Apple cannot be reached. Then BariStore does everything with Apple and the downloads on mobile data
(several apps are all signed first), asks you to **turn on Airplane Mode** for the step on the device
(the loopback VPN still carries it there), and waits for it (or for **Check**, if it is not noticed).
After the IPA transfer and the Install command, **turn off Airplane Mode** so iOS can finish online.
BariStore keeps listening for the result and checks the connection again before sending the next app. A
step that needs the internet again in Airplane Mode (a follow-up such as giving LiveContainer its
certificate, when Apple must be asked) asks you to **turn off Airplane Mode** first. JIT in Airplane
Mode asks nothing: the device is reached as it is. Pairing still needs Wi-Fi (pairing cannot work
without it: § Pairing).

## Pairing

a-Shell has no multicast entitlement. BariStore announces itself as a pairable host
(`_remotepairing-pairable-host._tcp`) with unicast datagrams to port 5353 of this device's own Wi-Fi address, the
Wi-Fi subnet's broadcast address and the Wi-Fi interface's IPv6 addresses, every second while Settings looks: mDNSResponder takes
them into its cache and Settings › Privacy & Security › Developer Mode lists **Pair with BariStore**. You tap it and
enter the passcode; the device connects, and BariStore makes a 6-digit code (shown in the Picture in Picture and on
the page). Both sides run SRP pair-setup with it and keep each other's Ed25519 keys. Three tries, each with a new
code. Everything about it: [pairing.md](pairing.md).

## A session with the device

Each time BariStore needs the device (install, refresh, the app list, JIT), it opens a session. With a
classic pairing file and a Wi-Fi or Personal Hotspot address, that is the direct lockdown session above and
the steps below are not taken. Otherwise:

1. **Pair-verify** with the RemotePairing service at `10.7.0.1`: usually port 49152; otherwise the port found last
   time, then the port the device's mDNSResponder gives for `_remotepairing._tcp` (as StikDebug finds it), then
   (on Wi-Fi only, where a closed port refuses at once) every other dynamic port, as fast as iOS answers (a minute
   or two; the task shows how far). Only an answer to the handshake counts: the loopback VPN hands a connection
   to 10.7.0.1:P back to the device's own port P, so a socket can reach itself. A knock nothing answers means
   the VPN is not carrying it and ends the search at once. Restarting the device gives the service 49152
   again.
2. **The tunnel:** the device opens a listener; BariStore connects and speaks TLS 1.2 with the pair-verify secret
   as its pre-shared key (its own TLS-PSK, `device/tls_psk.py`: Python's `ssl` has no PSK client), then the
   CDTunnel handshake. Inside the tunnel travel raw IPv6 packets.
3. **TCP inside the tunnel:** BariStore's own TCP stack (`device/tcp.py`, window scaling, retransmission) opens
   connections to the device's services through those packets.
4. **RemoteServiceDiscovery:** over RemoteXPC (XPC messages over HTTP/2) the device lists its services.
5. **Services:** AFC (files; the IPA to install, 1 MiB at a time), installation_proxy (installs, the app list),
   misagent (profiles), house_arrest (an app's folder: pairing files for other tools, LiveContainer's sources),
   lockdown (Developer Mode), CoreDevice's app service, debugserver and cryptexd (JIT).

No session is kept: checking and work each open their own, the classic heartbeat living only while its
session does (first answer within 3 s, thread joined on close), and every session is closed when its
work is done.

## Apple ID and certificates

- **Sign-in** with Apple's GrandSlam service: an SRP proof made from your password, so the password itself is never
  sent, then the two-factor code. The code goes to your Apple devices or a trusted number; the page offers every
  other way (each number texted or called, the devices, the same way again). An Apple ID with no second factor
  (`au=repair`) is signed in at once. Apple also asks for anisette data, the identity of the "computer" signing in,
  which an anisette server makes from a random identifier; it never sees your Apple ID.
- **Developer services**, the free provisioning Xcode uses: BariStore registers the device, gets a development
  certificate (the key is made on the device and never leaves it), registers App IDs and app groups, and gets
  provisioning profiles.
- A free Apple ID has room for one development certificate. To use BariStore on a second device with the same
  Apple ID, export the certificate there and import it here (Setting › Apple ID › Certificates). **Export to
  BariStore on another device** makes it a `.bscert`, the same file: sent by AirDrop, a `.p12` opens in Settings as
  a profile to install, a `.bscert` stays in Files.
- **A certificate instead** (Setting › Certificates, or a link): a .p12 and its
  .mobileprovision, an enterprise one or another.
  BariStore checks they belong together, are not expired and cover this device, then signs every app with that
  profile and its entitlements, asking Apple nothing (`certificates.py`). Each profile signs every app under
  its own identifier with the profile's application-identifier, as Feather and zsign do. Apps last as long
  as the profile; Refresh all only signs again apps that an Apple ID's certificate signed before: they are
  installed anew beside their old copy, which you delete.
  - **One Bundle ID rule**, for either signing: the install page's Change Bundle ID is the only identifier
    option (there is no keep-original switch and no App ID picker). Left empty, a certificate installs the
    app's own identifier — so its push notifications come — and an Apple ID installs it with the team
    appended. Typed, a certificate takes the identifier exactly as typed and an Apple ID appends the team.
    An identifier an app installed by another tool already has is installed over it: same team, iOS
    replaces it and keeps its data and BariStore records it as its own; another team, iOS refuses and
    that is said, with the way out (type another in Change Bundle ID). No other identifier is made up,
    and no App ID is taken over from another app. An update or refresh
    keeps the copy's identifier. The install page has one button per way — Install with certificate,
    Install with Apple ID, LiveContainer — and tapping one starts at once; there is no Sign with question,
    and only several certificates ask which of them signs.
  - **Extension profiles:** a certificate's page takes more profiles of the same team; an extension whose App ID
    one of them is for is signed with it, the others with the certificate's own profile.
  - **Remove extensions and Remove Watch App are two switches** (Setting › Install options, and per
    install): one drops `PlugIns/` and `Extensions/`, the other only the watch app. Extensions that are
    kept lose a watch Siri extension that does not match them. An old record without the Watch switch
    reads it as the extensions switch.

## Installing an app

1. **The IPA:** downloaded from its source, added from Files (the page sends it; BariStore writes it as it
   comes) or from an https:// link (downloaded first and shown before anything is installed), and kept in
   `~/Documents/.baristore/ipas`. A download is whole by its length, its published SHA-256 and the end of its zip.
2. **Apple, once per task:** the certificate, the device registration, the team's App IDs and the device's apps,
   asked at the same time.
3. **Reading:** the IPA stays in its file; BariStore reads its zip directory and each file of `Payload/` once (the
   app; an App Store IPA's metadata stays out, as other installers leave it).
4. **App IDs and profiles:** with **Use main profile** (on at first) one App ID for the app, whose profile also signs
   its extensions, each under its own identifier, as SideStore's "Keep App Extensions (Use Main Profile)" does;
   without it one App ID per app and per extension. Your team's identifier is appended; an App ID is reused when it
   exists, new when not; app groups and Increased Memory Limit when needed; then a profile for each. If iOS refuses
   the extensions on the app's profile, BariStore asks: an App ID for each, without extensions, or cancel.
5. **Signing,** deepest bundle first: identifiers, Info.plists and profiles; each binary's 16 KB pages hashed into a
   CodeDirectory, with requirements, entitlements and a CMS signature made with your certificate's key; each
   bundle's `_CodeSignature/CodeResources`. A binary goes straight from the original IPA into the signed one as it
   is signed, so a big app needs little memory.
6. **Packing:** changed files are compressed into the signed IPA; the others are copied over still compressed.
7. **Installing:** AFC sends it to the device and installation_proxy installs it over the app that was there, so its data stays.
8. **Afterwards:** SideStore, AltStore and StikDebug get the pairing file in their folder, and LiveContainer can get
   the certificate for its JIT-less mode.

## Refreshing

A free Apple ID's profiles last 7 days. **Refresh all** (at the Apple ID group in Apps, `baristore refresh`, or the Shortcut):

- An app signed with the certificate BariStore still has only needs new profiles: Apple makes them and misagent
  installs them. Nothing is downloaded, signed or sent, and it takes seconds.
- An app whose App ID expired, or that is signed with another certificate, is signed and installed again over
  itself from the kept IPA. Its data stays. A refresh never changes an app's version: an IPA that was cleared is
  downloaded again only when its source still lists the version installed, and the download is checked against
  the version and build the app was signed from (an address whose file changed, as a nightly's does, gives
  another version). When the version is gone, the app is left as it is and the answer says to update it.
- Apps deleted on the device are forgotten.
- The answer is one line, in Simplified Chinese, as a Shortcut shows it: "3 apps refreshed, valid for 6 days.
  Not refreshed: X (why)." Apps signed with a certificate need no refresh (they last as long as its profile) and
  are counted apart.

## Sources, updates and other apps

- **Sources** are AltStore-format JSON files, beta tracks included. No source is preloaded
  (ucoooa, 2026-12-26): a fresh install has none and the user adds their own; a list the user
  already has is never added to or taken from. There is no hourly-generated BariStore source. A source's news, featured-apps list and screenshots are ignored: Source is one
  list, every app in the sources' own order. Icons are made small (Pillow) and kept.
- **Setting › Sources:** add one (it is read first: one that does not answer or is no AltSource is not added),
  import up to 500 at once (pasted, or a TXT or JSON file; each read first), export them as a list, drag them into
  your order, and swipe one to turn it off (kept, not read, its apps hidden) or remove it. When a-Shell cannot reach the internet at all, Sources and Source say so
  once, instead of an error under every source. Pulling Source down at its top refreshes the sources.
- **Updates** compare each installed app with its source and its track: only a newer version is an update.
  Apps has no Updates row or page: pulling Apps down at its top checks the sources and BariStore's own
  build, an app with a newer version says Update in its pill, and a newer BariStore is updated from
  Setting › Check for updates. An installed app has no detail page: its row does nothing on a tap
  (LiveContainer's row opens its apps) and its long press is its menu.
- **The update's own check** compares resolved paths: on iOS `/var` is a link to `/private/var`, and 1.2.4-alpha.1
  and alpha.2 refused to update themselves because the command and `$HOME` spelt the same folder each their way.
- **BariStore updates itself** from uaococ/BariStore's main: it reads the version in `baristore/__init__.py`, downloads the
  branch's tarball, checks that it is that version and that every file compiles, and puts it in place of the
  installed one in one rename (the `baristore` command too). The running store then starts again into it.
- **LiveContainer2 and LiveContainer3** are LiveContainer's own copies, to run more apps at once. LiveContainer
  offers them only when SideStore or AltStore installed it, so BariStore makes them from LiveContainer.ipa as
  LiveContainer does: identifier `com.kdt.LiveContainerN`, its own URL scheme (`livecontainerN`, which the copies
  find each other by), the executable renamed with a new Mach-O UUID, the grey icon, its team in
  `PrimaryLiveContainerTeamId`, no extensions, SideStore frameworks or intents, and the app group of the
  LiveContainer installed (it must be installed first).
- **Modules** (Setting › Modules) can add sources, install options and Shortcuts, change an IPA before it
  is signed (`package.py`, `programs.py`), install an app with its own signature kept — its own group in
  Apps, not refreshed, no Apple ID needed — and add buttons to an app's long-press menu in Apps.
- **Other devices** (Setting › Other devices): BariStore pairs with another device on the same Wi-Fi (an
  iPhone, iPad or Apple TV) without a module, and installs on it from an app's page; a module's devices
  are asked once per module. Only a paired device on this Wi-Fi is reached.
- **LiveContainer:** an app is handed over with `livecontainer://` links, opened with a-Shell's `openurl`. That
  it opened, BariStore learns from the page: it tells BariStore when it goes hidden (a beacon), since a-Shell's
  `isForeground` cannot tell a command run from Python. An app
  from one of your sources goes through LiveContainer's own Sources (added there when it does not list that source
  yet); an IPA you added is served to LiveContainer from BariStore's port, at an address made for that one file,
  while the Picture in Picture keeps a-Shell running.

## Links

A link opens something in BariStore from Safari, Notes or a message. The website's [link page](links.html) makes
them; the form is

```
{ashell|ashellmini|ashellplus}://baristore%20open%20<kind>%20<part>[%20<part>]
{ashell|ashellmini|ashellplus}://baristore%20open%20<kind>.<base64url>[.<base64url>]
```

with the kinds `source` (an AltSource's address), `app` (an app's identifier, in any of your sources),
`sourceapp` (both), `ipa` (an IPA's address) and `certificate` (a .p12's address and its profile's). Addresses are
https:// only. a-Shell runs the link as the command `baristore open …` (`links.py`): with no store running, the
store opens on it; with one running, the command hands the link over and ends. Nothing is added or installed
from a link without a question that names it. When several apps share the link's identifier (LiveContainer and
LiveContainer + SideStore, Nuvio and Nuvio Enhanced) or several sources list it, the question names each app with
its source, and the one tapped opens.

On an iPhone a-Shell runs a link's command only after the command running in that window (BariStore itself).
While BariStore runs, the bridge takes the link from a-Shell's own handler (put back as BariStore quits), so the
link opens at once and no command is queued; without the bridge it opens once BariStore is quit. The commands of a
Home Screen profile (`baristore`, `baristore open jit|lcjit ID`) are taken the same way. On an iPad a link opens a new window: the store brings its own window in front, shows the link there and
closes the new one.

## JIT

1. The Developer Disk Image is installed as a cryptex (iOS 26.4 and later): downloaded once, personalised for the
   device by Apple's signing server (its nonce), installed by cryptexd. iOS forgets it at each restart. BariStore
   keeps Apple's ticket with the nonce, the device and the image it was made for, and installs the image again
   with it while they are the same, with no Apple (untested on device: whether the nonce stays across restarts;
   the log says which). Else Apple signs it anew: off Wi-Fi that is Airplane Mode off for Apple and on again.
2. CoreDevice's app service launches the app.
3. debugserver attaches. Without TXM (before iOS 26, and older devices on iOS 26) that is all JIT needs: it
   detaches at once and the app makes its pages itself. With TXM the app asks the debugger for every region of
   JIT memory, as it starts and later (a game it opens), and goes on only once it is answered: BariStore serves
   it as StikDebug's scripts do, on a thread and a tunnel of its own, and keeps
   a-Shell running behind the app with silent audio, mixed with the app's own sound, only while it serves. The
   task ends once the app runs; keep a-Shell open in the background until you are done with the app.
   - **universal**: `brk #0xf00d` with a command in x16 (1: make a region executable, writing a byte to each of
     its 16 KB pages through the debugger; 0: let go). Served until the app lets go or quits.
   - **legacy**: one `brk #0x69` region, then let go; **maciOS** three; **Geode** its own (copy, let go).
   - **attach only**: attached and detached at once.

   Every script answers both kinds of request (a legacy app inside LiveContainer, which is served universal; an
   app that asks the other way than its list says); any other stop goes back to the app as its signal. The
   script comes from StikDebug's lists (Henge, Husk, MeloNX, UTM, DolphiniOS, ARMSX2, Geode, maciOS, …); an app
   they do not name is served as the requests BariStore found in its code when it signed it. **LiveContainer
   gets universal**, since the apps it runs ask through its process. A LiveContainer app's page changes its script; `baristore openjit APP <script>` names one for an installed app.
   A script an app sends for StikDebug's script engine (`brk #0x68`) is logged, not run: no app is known to send
   one.
   - **Imported scripts** (Setting › JIT scripts): a .js made for StikDebug runs as StikDebug runs it, in
     JavaScriptCore (iOS's own, through ctypes), with the same functions: `get_pid`, `send_command` (the
     debugger's answer), `prepare_memory_region`, `hasTXM`, `resume_app`, `log`. It attaches by itself, as
     StikDebug's do; a script still running when the app quits is stopped, and an app it leaves attached is let
     go.
4. `baristore openjit APP` does the same from a Shortcut; with no store running, the command stays while it
   serves the app.
5. **An app inside LiveContainer** (tapping LiveContainer's row in Apps opens In LiveContainer; `baristore openjit lc APP`): LiveContainer's
   apps are read in its own Documents through house_arrest (`Applications/*.app`, their Info.plist and
   LCAppInfo.plist, the icon it keeps), each with the newest stable version your sources offer. JIT starts
   LiveContainer under the debugger with the launch argument `-selected` and the app's folder: `selected` is the
   setting LiveContainer reads at start to know which app to run (its own JIT launch saves it), and a launch
   argument comes first in what NSUserDefaults reads, so the app opens at once, with no LiveContainer screen in
   between. The script: yours for
   that app, else the one LiveContainer keeps for it (on a device with TXM), else universal. Its hidden and locked
   apps are left out (LiveContainer asks for Face ID first), and so are the apps it shares with LiveContainer2
   and 3: they are in its app group, which house_arrest does not open.

## Where things are kept

Everything stays in a-Shell's Documents folder, in `~/Documents/.baristore`, which the Files app does not show: the
pairing record, the Apple session, the signing key and certificate (or the added certificate and profile,
in `enterprise/`), the list of installed apps and their App IDs,
the sources, the settings, the kept IPAs, the picture cache, LiveContainer's apps as last read (`lc-apps.json`,
their icons in `lc-icons/`), your imported JIT scripts (`jit-scripts/`), the log, and BariStore itself (`app/`). The command
is `~/Documents/bin/baristore`. Files you export (the pairing file, the certificate) go to the share sheet, or, when
a-Shell's browser gives none, to `~/Documents/BariStore`, which Files shows under a-Shell. The first start takes
over the pairing made by the earlier a-Shell pairing tool (`~/Documents/BariStore/data/pairing.plist`).

## Safe by design

- **Your password never leaves your device** and is never saved: Apple's sign-in turns it into a one-time proof on
  the device.
- **No BariStore account is needed.** Optional providers handle sign-in on their own sites. The catalog stays public. BariStore can remember a limited download grant when you opt in. Disconnect provider clears the local grant.
- **The anisette server never sees your Apple ID.** Setting › Anisette server lets you pick one or add your own.
  Try other servers starts enabled in Automatic and disabled in Manual. Each mode remembers its own choice.
  When enabled, other listed servers can receive the random identifier and Anisette provisioning data.
  A metadata check cannot tell whether a server can use your saved identity. A failed check does not sign you out.
- **Modules request changes.** BariStore validates each supported change and signs the app. Review the publisher, permissions, build and any overrides. A signature identifies the signing key and does not guarantee a safe app. Unsigned packages require manual updates.
- **Choose recipients carefully.** Modules cannot read your Apple ID, signing keys or pairing file. Each module transfer requires approval. The recipient of a pairing file can access paired device services. A recipient with the exported certificate and its password can use the signing key. Revoking permission cannot recall files already sent.
- **Check install destinations.** Multiple apps can register the same URL scheme. Only send an IPA to an app you trust. See [module permissions](modules/README.md#before-you-install).
- **The page answers only on the device**, under an address with a random key that other apps cannot guess, and
  only to requests for `127.0.0.1` (no DNS rebinding).

## Free Apple ID limits

Apple's, not BariStore's: apps last **7 days** (Refresh all renews them), **3** apps at a time (BariStore itself
does not count; LiveContainer runs many apps inside one), **10** App IDs per 7 days (with Use main profile one per
app; without it each extension needs one too). A paid developer account has none of these limits, and BariStore
notices it.

## Tests

On Linux, with Python 3.13 and `cryptography` (any version from a-Shell's 3.4.8 on) and Pillow:

```sh
for t in tests/test_*.py; do python3 -I "$t"; done
```

Three independent implementations take part when they are built; without them those tests skip:

- `ORACLE`: the Rust build's own SRP, SipHash and OPACK (tag `v1.2.4`) (`tests/peers/oracle`; AGENTS.md says how to build it).
- `SMOLPEER`: smoltcp as the device's TCP (`tests/peers/smolpeer`, `cargo build --release`).
- `BARISTORE_RUST`: the Rust build's `baristore` (tag `v1.2.4`) built natively, to compare signatures page for page.

OpenSSL checks the TLS-PSK client, the PKCS#12 files, the CSR and the CMS signatures. A stand-in for the device's
RemotePairing service runs pair-verify, the tunnel and the first packet of a connection through it; a stand-in for
Settings pairs with the whole store task. The install line, the installed command, an update and the restart into
it run against local copies of the branch.
