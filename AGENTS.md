# AGENTS.md: BariStore (a-Shell)

## Goal

BariStore is an app store for iPhone and iPad that pairs with the device, signs apps with a free Apple ID (or a
certificate) and installs them, with no computer. This is the **uaococ/BariStore fork**, based on BariStore
1.7.1 (selected parts; ucoooa, 2026-12-27): black-and-white, Simplified Chinese only, three tabs (**Source**, **Apps**, **Setting**), no
preloaded source (ucoooa, 2026-12-26), and no workflow running for it. It runs in **a-Shell** or **a-Shell mini**
(holzschu/a-shell, App Store) since 1.3.0. How it works:
`docs/how-it-works.md`; pairing: `docs/pairing.md`; Shortcuts: `docs/shortcut.md`.
There is no setup wizard and no transfer from another version (ucoooa, 2026-12-26).

## Rules

- This file is what an agent must know of this fork. Work locally; look at what changed meanwhile before
  editing, and push only when ucoooa says so. ucoooa writes Simplified Chinese; code, comments and commits
  are English, the page and its answers Simplified Chinese.
- Every test passes on Linux, with a-Shell's `cryptography` 3.4.8 too:
  `for t in tests/test_*.py; do python3 -I "$t"; done`, as the tests are run here (each file puts `tests/` on its path
  and imports `helpers`; `python3 -m unittest discover -s tests` does not show a file that misses it); Debian:
  `python3-cryptography python3-pil`, and `libjavascriptcoregtk-4.1-0` for the imported JIT scripts,
  whose tests skip without it. They open sockets on 127.0.0.1. No test may depend on timing it does not wait
  for. Optional peers: `ORACLE=<binary>` checks SRP, SipHash and OPACK against the Rust build's code
  (`mkdir -p tests/peers/oracle/main-src && for f in srp.rs siphash.rs pairing/opack.rs; do git show v1.2.4:src/$f > tests/peers/oracle/main-src/$(basename $f); done && (cd tests/peers/oracle && cargo build --release)`),
  `SMOLPEER=<binary>` (`tests/peers/smolpeer`) runs the TCP stack against smoltcp, `BARISTORE_RUST=<binary>`
  compares signatures with rootshell's, `SWITCH_FILE=… SWITCH_PASSWORD=…` opens a real switch file.
- Check the page in Chromium after changing it (every page touched, light and dark, 390 px and an iPad's
  1180 px), and its motion in WebKit too, which Chromium does not show: `apt-get install
  webkit2gtk-driver xvfb`, then WebKitWebDriver drives `/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1/MiniBrowser`
  (`--automation`) under `xvfb-run`; count requestAnimationFrame frames (a tab's entrance: about 55 in 0.9 s).
  WebKit has no `Touch` constructor: a plain `Event` of a touch type with `touches` and `changedTouches` defined
  drives the swipes (it makes no pointer events: the Sources handle's drag is checked in Chromium). Check ten
  quick swipes, one held then let go, one caught as it slides, the exit screen (`history.back()` stands for
  WebKit's edge swipe), 1180 px and Reduce Motion (`gtk-enable-animations=0` in
  `$XDG_CONFIG_HOME/gtk-3.0/settings.ini`).
- No dead code, no extra files. Never commit secrets, pairing records, keys, profiles or IPAs.
- Bump `VERSION` in `baristore/__init__.py` on every functional change, in the fork's short form
  (official three parts plus build number, `1.7.1.1`; ucoooa, 2026-12-27 — the old date form is
  not read): the installed stores update to what main's `__init__.py` says.
- Say "untested on device" until ucoooa confirms. Device tests come in batches ucoooa runs; keep their
  effort low.
- Commits carry no agent as co-author and no chat or session links. Someone whose pull request was taken
  is credited.
- One branch matters here: `main` of uaococ/BariStore, which the install line and `baristore update` take.
  There is no test/alpha branch and no altsource branch in this fork, and no workflow runs for it
  (ucoooa, 2026-12-26: the release workflow is deleted; do not add one back).
  Push to main only when ucoooa says so.
- GitHub issues and pull requests: write there only when asked.

## Layout

`baristore/` the package: `command.py` (the `baristore` command, copied to `~/Documents/bin`), `launcher.py` (runs it
again into a new build), `main.py` (the commands, the window, `baristore open` for links), `app.py` (the store's state
and its tasks), `web.py` (the page's server, its watch, shares), `page/` (the page: `index.html`, `base.css`,
`screens.css` and classic scripts sharing one scope, loaded in order: `core.js`, `nav.js`, `dialogs.js`, `account.js`,
`store.js`, `sources.js`, `mine.js`, `setting.js`, `links.js`, `modules.js`, `boot.js`; no build step), `bridge.py`
(a-Shell's web view and windows, from inside its process), `links.py` (the `ashell://` links), `home.py` (Home Screen
profiles), `ashell.py` (a-Shell's commands), `held.py` (iOS stopping a-Shell), `awake.py` (silent audio while JIT is
served), `update.py`, `store.py` (sources, catalog, downloads), `install.py` (signing plans, the installed apps),
`certificates.py` (certificates), `modules.py`, `package.py`, `programs.py`, `devices.py`, `buttons.py` (§ Modules), `icons.py`,
`png.py` (PNGs without Pillow), `lcapps.py` (LiveContainer's apps), `doctor.py` (`baristore log`), `texts.py` (answers in
the page's language), `state.py`, `log.py`, `http.py`, `der.py`, `crypto.py`, `srp.py`; `apple/`
(anisette, GrandSlam, developer portal); `sign/` (code signature, bundles, zip, PKCS#12); `device/` (RemotePairing,
TLS-PSK, TCP, RemoteXPC, session, services, JIT, imported JIT scripts); `pairing/` (the pairable host, its ways, the
Pair flow, `netinfo.py`); `lang/` (Simplified Chinese only); `certs/`, `logo.png`, `icon.png`. `tests/` (Linux), `tests/peers/` (the Rust peers). `docs/`: `install.sh` and the guides
(`how-it-works.md`, `pairing.md`, `shortcut.md`, `modules/`, `icon.png`); the old website is deleted
(ucoooa, 2026-12-26). No workflow runs for this fork.

## Decisions

### Platform

- **Python** (a-Shell's 3.13): its only runtimes with sockets are Python and Node; its WebAssembly has none. Only
  the standard library, `cryptography` (3.4.8, no API newer) and Pillow, which a-Shell ships; nothing from pip.
  **a-Shell mini** has no Pillow: pictures are kept as they are and the page shrinks big ones once
  (`icons.keep_small`), CgBI icons are made plain (`icons.plain`), the user's icon goes through `png.py`. The page
  names the app as the device does (`ashell.app_name()`).
- **Installed with one line**: `curl -fsSL https://raw.githubusercontent.com/uaococ/BariStore/main/docs/install.sh | sh` (main's;
  `docs/install.sh`): the code in `~/Documents/.baristore/app`, the command in `~/Documents/bin/baristore`; no
  `cd`, `exit` or `python3 -c` in the script (§ a-Shell). It installs only where `TERM_PROGRAM` is `a-Shell`,
  else it says where BariStore went. It does not start the store: it says to type `baristore`.
- **No audio** but for JIT: pairing and Install to LiveContainer of an added IPA run behind another app with a Picture
  in Picture (a canvas played as a muted video, asked for inside the tap); serving JIT on a TXM device keeps a-Shell
  running with silent audio named "BariStore JIT", only while an app is served (`awake.py`), and, since 1.6.4, a
  pairing iOS suspended until it ends (issue 95). Every other task needs a-Shell in front; a stop is noticed and said
  (`held.py`).
- **Messages short and plain**: what happened and what to
  do; the log has the rest. A command's answer (`refresh`, `openjit`) is one plain line: a Shortcut shows it.
  The page and messages say "device", never "iPhone". What goes to the device is "Sending", never "Uploading".
- **Simplified Chinese only** (ucoooa, 2026-12-23): the page and the commands always speak Simplified
  Chinese; there is no language row and the device's language is not asked. The translation machinery stays
  dormant behind it: `baristore/lang/<code>.json`, keyed by the English text, `t()`, `plural()` and `tr()`
  for what BariStore says, `texts.py` the same for commands, and `tests/test_lang.py` checks the page, the
  task titles (`app.ENDS`) and every error a task raises. **Every message the page or a command shows is in
  Simplified Chinese, whole**: an error is made of whole sentences that are keys (`store.why`), never a
  lower-case English cause after a translated text; only Apple's, the device's and the protocols' own
  causes stay English, in parentheses. Names (BariStore, a-Shell, loopback VPN, LiveContainer, App ID,
  JIT scripts) stay English, and a version or an identifier keeps its own direction (`ver()`).

### The page

- **Drawn as iOS draws its apps** (1.4.0, "iOS Klasik"): grouped lists on grey, large titles, a floating tab bar
  (Source, Apps, Setting with a gear; on a tab's home only; 900 px and wider a sidebar), pages that
  slide in (nothing drawn again while one slides), alerts centred above the keyboard (one taller scrolls, never cut),
  the task as a square with the app's icon in a ring (its title says how it ended, `app.ENDS`). Black and
  white throughout (white cards and black text on a neutral light-grey page; the days-left green/amber/red,
  the switch green and the failure red stay), round cards with a hairline and **no blur and no blurred shadow anywhere** (WebKit paints them again at
  every frame: 1.3.6's stutter). Dark mode as the system's, a black option (OLED), on by default (1.5.1). Glyphs
  centred in their 24-unit box. While a field has the keyboard the tab bar is hidden (`typing`, told from the focused
  field at every change and redraw, E1).
- **Changed only where it differs** (`morph`): a redraw keeps nodes, pictures, scroll, focus and typed text, and a
  switch moves with its transition. Long lists show 30 rows, 30 more as scrolled (`batched`); pictures load as
  they come near; one that failed is not asked again for two minutes; a host that answered 429 waits.
- **Every press is felt** (`.press`, a sink and a bounce; switches spring; alerts pop over a dim). Reduce Motion
  makes it instant.
- **BariStore's own view** (1.5.1; smooth on ucoooa's iPhone, untested on iPad): a-Shell lays its
  browser out itself on an iPhone (a height at each keyboard note, never at a turn): the page jumped with the
  keyboard and kept its size after a turn. So the page is always in a web view of BariStore's, in a view controller
  presented full screen over a-Shell's root (`bridge.present`, public API, iPhone and iPad, no setting), pinned
  above the `keyboardLayoutGuide`; a-Shell's browsers that show the page are blanked. The page keeps out of the safe-area sides. a-Shell's browser (bar hidden, as 1.5.0) only where that cannot be (no runtime, a failed step).
  Presented at every start, an update too; closed with the terminal at every end, handed to the next build at an
  update. The tab bar is at `max(12px, inset - 20px)` (14 pt on a phone): low, not where a home swipe starts (no
  scroll edge behind it: alpha.7's showed nothing on the device). Nothing scrolls before
  the keyboard comes (ucoooa, 2026-12-26: the guessed pre-scroll bounced pages whose field was already in
  sight); once the view has shrunk over the keyboard, a field left out of sight is revealed smoothly
  (`nav.js`), and one already in sight is left alone.
- **Setting**: every row's icon a light-grey tile with a black glyph, the same on every page. Its rows:
  Apple ID (how many are signed in, no one of them shown) and Certificates in the first group, apart;
  Sources, Pairing and loopback, Install options, Modules, JIT scripts, Other devices;
  Appearance, Shortcuts; Storage, Check for updates; and the version centred at the bottom. Source's top:
  a full-round search capsule that filters as typed, and + to add an IPA (Sources is in Setting). No news,
  categories or recommendations anywhere.
- **Each page is a layer** (`.pg`) that scrolls in its own box, so the page under the one shown is drawn and a
  swipe back shows it from its first frame; a tap on a page's title scrolls it to the top (S8). The bar (‹, the
  title once scrolled) is drawn over the page (`#bar`, `fitBar`).

### Swipes, the exit screen and the one protection (1.5.0)

- **The bridge** (`bridge.py`, S1): Python runs inside a-Shell's process, so it reaches the WKWebView that shows the
  page through the Objective-C runtime (ctypes, UIKit and WebKit on the main thread, each call timed). iOS keeps
  libobjc in the shared cache: it is opened, never looked for as a file. In its fallback it hides a-Shell's navigator
  bar (S6), clears a-Shell's history entries before the page's as the page comes (WKBackForwardList's `_clear`, which
  keeps the current entry), turns WebKit's swipes off as it takes each web view (the edges are the page's), shows
  a-Shell's terminal on Quit (`hideWebView`), takes links on an iPhone (S28), and puts it all back when BariStore quits
  (a-Shell's link handler first). A step that fails undoes what was done; the page then goes on without it. Its own
  view is the exception that must outlive a build and never outlive BariStore (`stop`, `hand_over`).
- **The history** (ucoooa): two entries of the page's, the exit screen's and the
  store's over it, nothing more (pages are no entries). With the bridge's
  `_clear` the exit screen's is the first entry, whose left edge a-Shell takes to its terminal, and `makeEntries`
  draws nothing (the page's own swipe at a tab's home slides the store away, then goes back to it
  quietly: `exitByEdge`). Without it WebKit's swipe is on, with its stored
  picture of the exit screen, taken as the page comes anew.
- **Every swipe toward the back goes back one page** (S5) on a page over a tab's home, from anywhere, the screen's
  edges too (WebKit's are off), however the page was opened (a tap, a link, a Shortcut): the page's own
  code (`nav.js`). It is told sideways once the finger moved 16 px, twice as far sideways as up or down; let go,
  it goes back past half the way, or past a tenth of it let go fast (owner: too easy before). At a
  tab's home one from the back side's edge slides the store away to the exit screen, any other does
  nothing. What moves sideways itself keeps its swipe (a source's row, the tab
  bar, sliders, a row that scrolls sideways unless it is at its start); a source's handle drags only up or down.
  The finger moves a page frame by frame; the rest of the way, and a tap's push or back, is a Web Animation of
  its transform , caught by a touch where it
  is. Nothing moves while an alert, a menu, a question, a task's square, pairing is open.
- **The exit screen** (S2-S4, owners after alpha.1 and alpha.2): "Are you sure you want to quit BariStore?" with
  two half-circles at the screen's edges, red Quit at the left (an arrow pointing in), green Go back at the right,
  the screen's left and right, as a-Shell's swipe; the one a swipe goes toward grows with it.
  A swipe to the right (from the left edge: a-Shell's own pan), or a tap on Quit: BariStore quits whole (S3) and
  a-Shell's terminal comes back; hidden by a-Shell's own swipe, it quits too (`Web.quit_if_left`, told by the
  bridge, the web view out of its window, and by a request made while shown: the hidden page keeps polling, which
  kept alpha.2's command running; not for a reload or a-Shell going away). A swipe to the left from anywhere, the
  right edge too (the page's own: WebKit's forward swipe did nothing on the device), or Go back: the store. A
  task that runs is said ("The task will be cancelled.") and cancelled.
  entry. Without the bridge it says how to go back to the terminal.
- **The one protection** (E17; rewritten whole ucoooa, 2026-12-27): a-Shell reloads the page each time it
  comes in front (`reloadFromOrigin`) and has no handler for a web process iOS ended. The page paints its
  background first (`index.html`), then draws at once what it kept for the session (`sessionStorage`: the tab,
  its pages and their scroll, the exit screen, BariStore's last state and catalog; `KEPT` names what a page
  keeps, E12) before it asks anything; what is kept belongs to its run (`boot`): a new
  run at the same address opens at Source, and carries its shape (`KEPT_SHAPE` in boot.js): kept state or
  navigation of any other shape is dropped whole, never drawn -- bump the shape whenever a kept field is
  renamed or changes kind (1.7.1.2 renamed one under a kept copy: the first draw threw and every return was
  white). The page's life (poll, visibility, pagehide) is registered before the first draw, a first draw
  that throws drops what was kept and loads once more, and coming back in front redraws at once. `Web.watch`
  makes the listener again at once after a stop (M9) and loads a page that asks nothing again and again,
  with a growing wait, until it asks (M16).

### Tasks

- **One task at a time**, on a thread named "task" (`App.spawn`); a Shortcut's command takes the running store's
  page only while it is in front (`main.task_store`), else does the task itself. A command run by a Shortcut
  reports progress to Execute Long Command once a second (`main.Progress`).
- **How a task shows is the backend's alone** (ucoooa, 2026-12-27): `app.presentation` decides
  place/capsule/pairing/toast/square/dismiss, `app.overall_pct` the whole progress a fill shows,
  `app.short_step` the step in few words, and BariStore's own update state lives in one backend
  dict (`self`: unknown/checking/latest/available/updating/updated/error); the page only draws
  them, its asked flags covering a tap's instant alone. A task that leaves its page shows
  nowhere else (no capsule for it).
- **Every task has Cancel** (item 23): cooperative, at the next step (`App.check_cancel` in `step` and
  `progress`); the install itself is not cut (`uncancellable`); a question asked after Cancel answers None.
- **Refresh** never changes an app's version (issue 56, S23): the quick refresh renews profiles only; an app
  signed again uses its kept IPA, and one cleared is downloaded again only when its source still lists the
  version installed, checked against the version and build it was signed from (`ipa_version`, `ipa_build`);
  else it is not refreshed: "The installed version is no longer in its source: update it." Its answer is one
  line (S31): "3 apps refreshed, valid for 6 days. Not refreshed: X (why)." (`app.Report`, `texts.clauses`);
  a certificate's apps need no refresh and are counted apart (ucoooa). A refresh answers to the signer
  that signed the app alone, by the record's `signed_by_id` mark (no mark: a certificate's; no
  back-filling), on this device and the other devices alike (`app.refresh_check`): certificate deleted
  or expired, Apple ID signed out or changed, is said at once, never another signer in its place
  (ucoooa, 2026-12-26). A refresh that stops logs the step it
  stopped at.
- **Off Wi-Fi** (S27; ucoooa, 2026-12-24): no question — mobile data is simply used (`App.mobile_data`).
  With a classic pairing and a Wi-Fi/Personal Hotspot address (`netinfo.direct_candidates`, getifaddrs
  alone as iPadn reads it, no ifconfig; Wi-Fi when joined, else Personal Hotspot's bridge100) the
  device is reached direct at once and Airplane Mode is never
  asked for; on Wi-Fi and Personal Hotspot alike the plain dial is the only dial, dialled twice
  waiting 3 s each (`device/classic.py`). Every
  operation re-routes with no direct cooldown: direct first (one layer of dial retries), then the loopback when
  there is one, else the direct failure itself is reported (ucoooa, 2026-12-24). Without direct, Apple and
  downloads go on mobile data, several apps are signed first (`Ready`), the device's step asks for the
  loopback VPN if it is off, then "Turn on Airplane Mode." (`App.airplane`), a step that needs the
  internet in Airplane Mode for "Turn off Airplane Mode." (`App.online`), and the answer says Airplane
  Mode can go off; that state is remembered for follow-ups for 10 minutes. Each wait (`App.wait_for`)
  pulses and has Check (the interfaces are not believed then), and waits for the loopback VPN, which
  reconnects after Airplane Mode changes. JIT in Airplane Mode asks nothing. The disk image's ticket
  from Apple is kept and used again while its nonce, device and image match (`jit.kept_ticket`); only
  without one, off Wi-Fi, Airplane Mode goes off for Apple and on again. LiveContainer's certificate is
  the one the run got from Apple (no Apple right after an install). Pairing still needs Wi-Fi
  (docs/pairing.md § 4).
- **No internet at all** (issue 60, S26): when every source's address cannot be found, Sources and Source say
  once "a-Shell cannot reach the internet. Check Wi-Fi and the VPN." (`store.offline`), and the log gets the
  interfaces, tunnels and a DNS check (`netinfo.summary`, `doctor.dns`).
- **Several Apple IDs** (ucoooa, 2026-12-27): every account in `accounts/<16 hex>/` (session, team, signing key, certificate list, anisette identities, its App IDs left as Apple last said), no old root format and no migration (sign in again); Setting › Apple ID shows one card per account, each with its own App IDs left (entering its App IDs page asks Apple again and overwrites the kept count); there is no current account -- none is selected, shown or kept in settings, a tap on an account does nothing, and each page or task works with the account it names; an install signed with an Apple ID asks which one when several are signed in (one alone installs at once), a refresh switches by itself to the account whose team signed the app (`accounts.py`, `App.account_of`), signed out is said, never another in its place.
- **The saved sign-in** (1.4.4): no password is kept; the session is the Xcode token, renewed with the anisette
  identity that signed in (another server gives its headers when its own does not answer). When Apple ends the
  session, or no server takes the identity (asked twice), the task asks for the password and runs once more.

### Sources, links, apps

- **Sources** (Setting › Sources): an address is read before it is added (one that does not answer or is no
  AltSource is not, E9), named as it names itself; one source is never listed twice (`store.address`, its
  `identifier`). Import up to 500 at once (pasted, TXT or JSON; "Add N sources?", read 8 at a time, those not read
  listed at the end: S13, E22), export, drag into order, swipe to turn off (kept, not read, apps hidden) or remove.
  Import and Export are two buttons with icons side by side (E4).
- **No preloaded source** (ucoooa, 2026-12-26): a fresh install has none, the user adds their own, and a
  list the user already has is never added to or taken from. uaococ/source
  (`https://raw.githubusercontent.com/uaococ/source/main/apps.json`) is known only as an installed app's
  origin and shown first when the user has added it; there is no hourly-generated BariStore source and
  no altsource branch. A
  source's `featuredApps` and `news` are ignored: Source is one list, every app in the sources' own
  order (ucoooa, 2026-12-23).
- **Apps** is grouped by how each app was signed: one card per Apple ID above, Certificate below, then Its own
  signature (a module's `keep_signature` installs, not refreshed); an empty group is not shown, each group
  is ordered by name alone (LiveContainer first in the Apple ID group), Refresh all sits at the title's
  right, refreshes the Apple ID groups alone, and goes in that shown order; no search box over
  Apps (ucoooa, 2027-01-01: the one added 2026-12-27 was of no use).
- **Updates**: only a newer version is an update (S16, `store.newer`). Apps has no Updates row or page
  (ucoooa, 2026-12-23): pulling it down at its top checks the sources and BariStore's own build, an app
  with a newer version says Update in its pill (else the pill is the days it has left, a tap refreshes),
  and a newer BariStore is said at the top, to update in Setting. A plain task end is likewise a toast
  at the top (`app.TOAST_OK`, pairing, signing in and BariStore's own update among them, and a
  refresh's and a delete's failure too); a next step, a share, a held note and an install's failure
  keep the done square.
  BariStore not answering is a capsule at the top (spinner, "Reconnecting…"; stopped for long,
  what to do and Try again), never a square over the page (ucoooa, 2026-12-24).
- **Links** (`links.py`, `links.js`): the form is: `{ashell|ashellmini|ashellplus}://baristore%20open%20<kind>%20<parts>` or `<kind>.<base64url>`,
  kinds `source`, `app`, `sourceapp`, `ipa`, `certificate`; https:// only. Nothing is added or installed without
  a question that names it; a link waits for the catalog before it asks (E5); apps that share the link's
  identifier, or sources that list it, are not guessed between: the question names each with its source
  (LiveContainer + SideStore, Nuvio Enhanced); errors show on the page, never in the terminal (E7). On an iPhone a link's command
  waits behind BariStore's, so the bridge replaces a-Shell's `scene:openURLContexts:` while BariStore runs: it takes
  a set of BariStore's links, or `baristore` alone (its Home Screen icon: the store is in front), to the store at
  once (no command queued) and hands anything else to a-Shell's own
  (S28). On an iPad a link opens a new window: the store brings its window in
  front and closes the new one when it can, else shows the link in the new one (S29).
- **Add IPA** from Files or from a link (downloaded first, then shown).
- **Certificates** (.p12 + .mobileprovision; named "certificates", not "enterprise"): beside an Apple ID or
  instead, several; the install page has a button per way (certificate, Apple ID, LiveContainer),
  and only several certificates ask which of them signs. Checked before any password (E10), from a link too. Each profile
  signs every app under its own identifier with the profile's application-identifier, as Feather and zsign do.
  **One Bundle ID rule** (ucoooa, 2026-12-23): Change Bundle ID on the install page, for either signing.
  Empty: a certificate installs the app's own identifier, the Apple ID it with the team appended. Typed:
  a certificate takes it exactly, the Apple ID with the team appended. An identifier another app on the
  device already has is refused before signing, with the way out said; no other identifier is made up,
  and no App ID is taken over from another app. An update or refresh keeps the copy's identifier.
  A certificate signs every bundle with its one profile (ucoooa, 2026-12-27: extension profiles are gone).
- **Use main profile** (issues 26-28): one App ID and profile for an app and its extensions; on at first for a
  free Apple ID, off for a paid one. A refusal by iOS asks: an App ID for each extension, without them, or Cancel.
- **LiveContainer**: an app or an added IPA sent with `livecontainer://`; LiveContainer2 and 3 made from its IPA
  as LiveContainer makes them (`bundle.livecontainer_copy`). Tapping LiveContainer's row in Apps opens **In LiveContainer**, which reads its apps through
  house_arrest, shows their updates, opens one with JIT (`-selected`).
- **JIT** as StikDebug (`device/jit.py`): without TXM attach and detach; with TXM the app is served by its
  script (universal, legacy, Geode, maciOS, or a .js imported in Setting › JIT scripts, run in JavaScriptCore
  through ctypes) until it lets go. `baristore openjit APP` and `baristore openjit lc APP` for Shortcuts.
- **No Help, Support or About page, no proxy, no language row** (ucoooa, 2026-12-23): Check for updates
  sits in Setting; Reset and Quit rows were removed (2026-12-24), quitting is the swipe. No Sign with
  question either: the install page's buttons are the choice, and an installed app has no detail page
  (its row does nothing on a tap; the long press is its menu).
  `baristore log` still prints the log; as shown it has no password, token or key; Apple ID, names, team,
  device's name and UDID, certificates, emails, URL queries and home paths are taken out (`doctor.public`).

### The loopback VPN and the Shortcuts

- **Any loopback VPN** that hands what is sent to 10.7.0.1 back to the device. No VPN app is named or
  offered (ucoooa, 2026-12-23): the guides say to join Wi-Fi and connect one, and
  Setting › Pairing and loopback checks both pairings (classic session, remote pair-verify) and both
  channels (Wi-Fi direct, loopback) for real once when the page is entered, each result shown as it
  lands (the three checks run side by side), and never re-checks by itself while open (ucoooa,
  2026-12-24); a channel row tapped checks again. The direct probe dials plain twice (3 s each),
  on Wi-Fi and Personal Hotspot alike.
- **Remote endpoint** (official 1.7.7 item 3, ucoooa 2027-01-02): Setting › Pairing and loopback's last row; a
  reflector on another machine (his router) in place of the loopback VPN. Tried before it is kept; set, every
  device connection goes through it (direct classic too is skipped) and never falls back; removed, the loopback
  again. Wi-Fi only, its dynamic ports are never searched.
- **Each anisette identity has a serial number of its own** (official 1.7.7 item 1, ucoooa 2027-01-02): the shared
  numbers (`anisette.SHARED`, both the all-zero one and 1.7.6.8's) are refused since 2027-01-01; a saved identity
  carrying one is renewed in place per account (`renew_serial`), nobody signs in again. BariStore's own app name
  stays; 1.7.6.8's isideload name is gone.
- **The Shortcuts** begin with iOS's **Set VPN: Connect, your loopback VPN** (no Wait: a task asks the loopback for up to
  5 s, `session.VPN_WAIT`). Refresh all is Execute Long Command `baristore refresh` and Show Notification; Open an
  app with JIT and the Home Screen one are Execute Command with Open the app: Yes. Setting › Shortcuts and the
  show them as buttons over cards that scroll sideways. **Add to Home Screen** (1.5.1, untested on device; those cards; the Shortcut's steps wait under "Show the Shortcut"; Refresh stays a Shortcut) is a profile
  with a Web Clip to `ashellplus://baristore` (mini: `ashellmini`; both take `ashell`) or the link `baristore open jit|lcjit ID`
  (JIT from the page at once; it waits for the loopback VPN, a command fails: NO_VPN), given to Safari from a share
  while a background task (`bridge.keep_running`) keeps a-Shell on. Full screen, as LiveContainer's: no Safari prompt.
  A JIT icon is the app's with a bolt in a white circle at its top right (`home.badge`).

## a-Shell (facts we rely on)

- No multicast entitlement, no NSBonjourServices; NSLocalNetworkUsageDescription; background audio. No
  notification API for scripts.
- `sh` without `-c` is dash; `sh -c` is ios_system's toy `sh` (no `$(…)`). ios_system joins a command's arguments
  and splits them again: no multi-line `python3 -c`. `tar` is bsdtar. A script piped to `sh` runs in the
  terminal's own shell (a `cd` stays).
- `$HOME` is read-only; Documents, Library and tmp are writable; `~/Documents/bin` is on PATH and a file there
  starting with `#!/usr/bin/env python3` runs through Python. `/var` is a link to `/private/var`: compare paths
  resolved.
- The page lives in a-Shell's own WKWebView ("a-Shell navigator", `internalbrowser URL`), which allows every
  navigation: other apps are opened with `openurl`. It sets `allowsBackForwardNavigationGestures`, adds a left
  edge pan that posts `hideWebView` only where the page cannot go back, reloads the page from its origin every
  time a-Shell comes in front, has no handler for an ended web process, and its navigation delegate no didFail
  (a failed reload leaves the old page). `showWebView` is one global; `hideWebView` hides every window's browser
  (M19). On an iPhone, `ashell://` links queue behind the window's running command (its scene delegate's
  `scene:openURLContexts:`); on an iPad they open a new window.
- `isForeground` from a Python thread always answers 0: after `openurl`, the page's beacon on going hidden says
  that the other app opened. Its web view drops requests it no longer needs: ignore BrokenPipeError and
  ConnectionResetError in the server. On an iPhone a video's `play()` opens the full-screen player unless Picture
  in Picture was asked for first.
- Shortcuts: Execute Command (a SiriKit intent, 10 s, launch included; with Open the app: No it runs while the
  device is locked, issue 33) and Execute Long Command (iOS 27, runs in a-Shell itself as long as it reports
  progress with `progress N/M text`).
- Never `shutil.rmtree` or `tempfile.TemporaryDirectory` in the running store: it hung the whole process on the
  device; `state.remove_tree` deletes name by name, and an update does not check the new build's files (ucoooa, 2026-12-24).
- Python 3.13 with every socket option, threads, `http.server`, `ssl`, `ctypes`. UDP to own addresses and the
  subnet broadcast goes; multicast and 255.255.255.255 sends fail; raw IP EPERM. A loopback VPN's utun reflects
  to 10.7.0.1; the device's RemotePairing answers there (usually port 49152, the first free dynamic port at boot)
  with `allowsPairSetup: false`, so the device must tap. A TCP connect through the reflection can reach itself:
  only the device's answer to the handshake counts. iOS answers a few hundred connections to closed ports a
  second: the port search sends at most 250 a second.
- Wi-Fi is `en0` up and running with a routable IPv4 address, Personal Hotspot is `bridge100` up, cellular
  is `pdp_ip` up with a usable address (`netinfo`, one `getifaddrs` snapshot for every network judgment;
  en2 and other `en` interfaces are not Wi-Fi and not direct candidates, ucoooa 2026-12-24); an up utun or
  ipsec interface with an address is a VPN's. Off Wi-Fi the device's lockdown takes no new connection on mobile
  data; it does in Airplane Mode.
- On an iPhone ContentView sets the browser's `frameHeight` at keyboard notes only; `sceneDidBecomeActive` gives the
  terminal the keyboard only if `presentedViewController == nil`.
- WebKit paints in tiles and may leave some unpainted back in front: nothing with a backdrop filter or a blurred
  shadow, and the page is repainted once on its return.

## Pairing (device-proven, iPhone 14, iOS 27.2.1, 2026-11-30)

`docs/pairing.md` explains it with the code; read it before touching `baristore/pairing/`. In short: a DNS-SD
announcement of `_remotepairing-pairable-host._tcp` is sent as unicast datagrams to port 5353 of the device's own
Wi-Fi addresses and the subnet's broadcast, every second while Settings' Developer Mode page is shown
(mDNSResponder takes it only while its own question is open); a new host identity per pairing, goodbyes at the
end and for leftovers at the next start. Pairing needs Wi-Fi and the loopback VPN. The first connection after
pairing is tried three times (a device restored from another one needs it).

## Modules (1.6.6, issue 102; untested on device)

- **The TCP stack answers keepalives** (issues 87, 94): iOS closed the install's connection after 31 s without one.
  An install whose answer was lost is looked for on the device (`install.landed`: build, and a new folder) before
  it is called failed; its IPA stays staged until then. RSD's heartbeat service closes at once: not used.
- **Profiles are read from the device** (issue 89): another tool's refresh changes the date Apps shows; an app
  another tool updated is not signed again from the older IPA.
- **No proxy, Simplified Chinese only** (ucoooa, 2026-12-23): no proxy setting or engine; the page and answers always speak Simplified Chinese, no language row.

`docs/modules/`: the authors' guide, keep it true. One way each:

- **What a module changes of an app** goes through `package.py`: the manifest's (`changes`) and its program's. A
  program with `runtime.access` works inside the task (`programs.py`), in a worker of the page with one door
  (`/api/program`); it has no network, path or key. Two modules at one file, key or option: refused (`Conflict`).
- **After a reload** the program starts anew; what was asked or done before is answered from the
  journal (`programs.ONCE`).
- **`handles`** leaves out BariStore's own step (rename, icon, extensions). Identifiers, signing and `install.fits`
  (Apple TV, iPad only, the system's version) are never a module's.
- **Its own apps** (`modules.own`): `appActions` are buttons in the app's long-press menu in Apps (no app page:
  ucoooa, 2026-12-24) that open the app by a scheme it declares or run the program (`buttons.py`; `documents`
  access: that app's alone, asked once). An option may be `required` there. Where a module that changes an app
  is not its only source, the page asks whose (`askWhere`).
- **`keep_signature`**: installed as it is signed, not refreshed, no Apple ID; its own shelf in Apps. App Store
  IPAs only with their own licence: no FairPlay circumvention, ever.
- **Other devices** (`devices.py`): BariStore's own are paired in Setting › Other devices, no module needed
  (ucoooa, 2026-12-24; `devices.OWN`, records under `devices/<id>/`); a module's are asked once per module,
  turned off in its settings. Only a paired device on this Wi-Fi (`netinfo.beside`) is reached; one that moved
  is looked for by mDNS and proves its identity first (an Apple TV's is unproven, the log says "its identity").
  An Apple TV takes a new pairing only after it refused pair-verify on the same connection (1.6.7). No polling.
  Their names and UDIDs stay out of the log.
- **Remove extensions and Remove Watch App are two switches** (ucoooa, 2026-12-24; official 1.6.5 made one):
  `remove_extensions` drops `PlugIns/` and `Extensions/`, `remove_watch` the watch app; an old record without
  `remove_watch` reads it as the extensions switch. Extensions kept: an unmatched watch Siri extension is
  dropped (`bundle.drop_unmatched_watch_siri`).
- A row's words wrap before they are cut (ucoooa, 2026-12-23): check long names at 320 px.
- **Classic direct first** (ucoooa, 2026-12-24, as iPadn): an imported classic pairing file
  (`classic-pairing.plist`) reaches lockdown at the Wi-Fi/hotspot address without the loopback VPN;
  failure before service work falls back to RemotePairing + loopback. JIT still needs the loopback.
- **No session reuse** (ucoooa, 2026-12-25): every check probes/verifies for real and every operation
  opens its own session, closed as soon as its work is done (a task's all close at its end, however it
  ends). The classic heartbeat lives only while its session does: first answer within 3 s, thread
  joined on close. The pairing page's backend takes its own current candidates; no host is handed
  through the page.
- `hideWebView` takes every window back to its terminal; accepted (S20, M19). No fullscreen API (S7).
