<p align="center"><img src="baristore/logo.png" width="112" alt="BariStore"></p>

<h1 align="center">BariStore</h1>

<p align="center"><b>An app store for iPhone and iPad that needs no computer.</b><br>
Install, refresh and update sideloaded apps with a free Apple ID or a certificate.</p>

<p align="center">This is the <b>uaococ/BariStore</b> fork (based on BariStore 1.6.7). Its interface is in
Simplified Chinese, in black and white, with three tabs: <b>Source</b>, <b>Apps</b> and <b>Setting</b>.</p>

<p align="center"><a href="https://github.com/uaococ/BariStore">Repository</a> ·
<a href="#install">Install</a> ·
<a href="docs/shortcut.md">Shortcuts</a> ·
<a href="docs/how-it-works.md">How it works</a></p>

## Install

On an iPhone or iPad with iOS 27 or newer:

1. Get [a-Shell](https://apps.apple.com/app/id1473805438) or
   [a-Shell mini](https://apps.apple.com/app/id1543537943) from the App Store, and a loopback VPN:
   one that hands what BariStore sends back to this device.
2. Join Wi-Fi and connect the loopback VPN.
3. Paste this line into a-Shell:

   ```sh
   curl -fsSL https://raw.githubusercontent.com/uaococ/BariStore/main/docs/install.sh | sh
   ```

4. Type `baristore`. The store opens and guides you through the rest.

Coming from Open Minis or rootshell? [Switching to a-Shell](docs/switching.md).

## Use

| Command | |
|---|---|
| `baristore` | Opens the store. |
| `baristore refresh` | Refreshes all apps, without opening the store. |
| `baristore openjit APP` | Opens an app with JIT (`APP`: its identifier, as Apps shows it). |
| `baristore openjit lc APP` | Opens an app inside LiveContainer with JIT (`APP`: its identifier, as the In LiveContainer list shows it). |
| `baristore update` | Updates BariStore from this fork. |
| `baristore log` | Prints the log, to share when something goes wrong. |

Keep a-Shell open while BariStore works: iOS stops it in the background.
[Shortcuts](docs/shortcut.md) make it one tap: BariStore on the Home Screen, Refresh all (every day by itself, if
you like) and Open an app with JIT.

## What it does

- **No computer, no second device:** pairing, signing and installing happen on the iPhone or iPad itself.
  BariStore can also pair with other devices on the same Wi-Fi (Setting › Other devices) and install on them.
- **All 3 app slots stay yours:** BariStore runs inside a-Shell or a-Shell mini.
- **Three tabs:** Source lists every app from your sources in the sources' own order, with search and
  Add IPA; Apps lists what is installed, grouped by how it was signed (Apple ID, certificate, or its own
  signature); Setting holds sources, modules, pairing and loopback, other devices, certificates, install
  options, JIT scripts, appearance, Shortcuts, storage and Check for updates. There is no news,
  categories or recommendations page, and no Help, Support or About page.
- **Refresh in seconds:** only the profiles are renewed, nothing is signed or sent again. A refresh never changes
  an app's version; its one-line answer says how long the apps last. Refresh all sits on the Apple ID
  group in Apps and refreshes that group; pulling Apps down checks for updates, and pulling Source down
  refreshes the sources.
- **Finished, said at the top:** a plain success or failure is a short toast at the top of the page with a
  tap of feedback, not a dialog to dismiss; an install's progress shows in the button that was tapped.
- **Off Wi-Fi too:** on mobile data BariStore talks to Apple and downloads there, then asks for Airplane Mode for
  the step on the device; JIT works in Airplane Mode as it is. Every task can be cancelled.
- **Swipe like iOS:** back from anywhere on a page; at a tab's home the screen's left edge asks whether to quit.
  Quitting is that swipe; there is no Quit or Reset row in Setting.
- **JIT with one tap** for emulators and other JIT apps, inside LiveContainer too: tapping LiveContainer's
  row in Apps opens its apps with their updates, and opens one with JIT at once.
- **JIT scripts:** each app gets the script it needs, as StikDebug's; import your own .js in Setting › JIT scripts.
- **Sources and updates:** the default source is
  [uaococ/source](https://raw.githubusercontent.com/uaococ/source/main/apps.json); add your own AltSources,
  any IPA from Files or a link, beta tracks per app. Import up to 500 sources at once (a TXT or JSON list),
  export them, drag them into your order, turn one off without removing it. A source's news and
  featured-apps list are ignored.
- **Links:** an `ashell://` link opens a source, an app, an IPA or a certificate in BariStore; make one on the
  [link page](https://github.com/uaococ/BariStore/blob/main/docs/links.html).
- **One Bundle ID rule:** the install page's Change Bundle ID is the only identifier option, for either
  signing. Left empty, a certificate installs the app's own identifier and an Apple ID installs it with
  the team appended; typed, a certificate takes it exactly as typed and an Apple ID appends the team.
  An identifier another app on the device already has is refused before signing. Rename, a custom icon,
  Increased Memory Limit and one App ID for an app and its extensions are on the same page.
- **Remove extensions and Remove Watch App are two switches** (Setting › Install options, and per install):
  removing extensions drops the app's extensions; removing the Watch App drops only the watch app.
  Extensions that are kept lose a watch Siri extension that does not match them.
- **LiveContainer:** send an app or an IPA straight into it; LiveContainer2 and LiveContainer3 run more apps at
  once.
- **iPhone and iPad with one Apple ID:** export the certificate on one (a .bscert, which AirDrop hands to Files, not
  to Settings), import it on the other.
- **Certificates:** sign with a .p12 and its profile, beside your Apple ID or instead of it. The install
  page has one button per way — Install with certificate, Install with Apple ID, LiveContainer — and
  tapping one starts at once; only several certificates ask which of them signs. Profiles of your own
  can sign an app's extensions.
- **Works with the other tools:** SideStore, AltStore, LiveContainer and StikDebug get the pairing file or the
  certificate.
- **[Modules](docs/modules/README.md):** add sources, installation options and Shortcuts in
  Setting › Modules, including modules that change an IPA before it is signed and modules that install
  an app with its own signature kept. Browse [Community Modules](https://github.com/barismd/BariStore-Modules)
  or import a .bsm file.
  [Review module permissions and file transfers](docs/modules/README.md#before-you-install) before installing.
  Run `baristore --safe-mode` to pause all modules and keep their settings.
- **Simplified Chinese only:** the page and the commands always speak Simplified Chinese; there is no
  language setting and no proxy setting.

More: [BariStore Shortcuts](docs/shortcut.md) · [How it works](docs/how-it-works.md) ·
[Pairing in a-Shell](docs/pairing.md) · [About users on Minis & rootshell](docs/switching.md)

MIT licence ([LICENSE](LICENSE)). Not affiliated with Apple.
