"""`baristore log`: one block of plain text to paste when something fails,
with the recent log; checks add network, tunnel and Anisette checks. Made
public by `public` (the log is posted in issues): no password, token, key
or pairing record, no Apple ID, name, team, device name or UDID,
certificate name, email address, URL user, query or fragment, home or
app-container path; a public Wi-Fi or VPN address cut short."""

import os
import platform
import sys
import re
import time
import urllib.parse

from . import VERSION, accounts, ashell, devices, certificates, install, state, store
from . import log as log_mod
from .apple import anisette, gsa
from .device import services, session
from .pairing import flow, netinfo


def reach(url):
    started = time.monotonic()
    try:
        r = store.client().get(url, timeout=12)
        r.read()
        return "HTTP %d in %d ms" % (r.status, (time.monotonic() - started) * 1000)
    except Exception as e:
        return "failed: %s" % e


def dns(name="github.com"):
    """Whether names are found now (issue 60): a-Shell's own lookup, in 5 s."""
    import socket
    import threading
    got = []

    def look():
        try:
            got.append("works (%s: %d addresses)" % (name, len({a[4][0] for a in socket.getaddrinfo(name, 443)})))
        except OSError as e:
            got.append("FAILS (%s: %s)" % (name, e))
    t = threading.Thread(target=look, daemon=True, name="dns")
    t.start()
    t.join(5)
    return got[0] if got else "no answer in 5 s (%s)" % name


def _versions():
    out = []
    for name in ("cryptography", "PIL"):
        try:
            module = __import__(name)
            out.append("%s %s" % (name, getattr(module, "__version__", "?")))
        except ImportError:
            # a-Shell mini has no Pillow: png.py reads the pictures BariStore must read.
            out.append("%s %s" % (name, "none (png.py)" if name == "PIL" else "MISSING"))
    return ", ".join(out)


def report(app, checks):
    return public(app, _report(app, checks))


def _report(app, checks):
    out = ["BariStore %s %s" % (VERSION, "checks" if checks else "log")]
    add = lambda k, v: out.append("%-11s %s" % (k, v))
    add("a-Shell", "%s %s" % (os.environ.get("APPNAME", "no"), os.environ.get("APPVERSION", "")) if ashell.is_ashell()
        else "no (%s)" % platform.system())
    add("device", platform.machine())
    add("Python", "%s; %s" % (sys.version.split()[0], _versions()))
    add("home", state.home())
    info = netinfo.discover()
    wifi = info.get("wifi") or {}
    add("Wi-Fi", "%s on %s" % (netinfo.shown(wifi["addr"]), wifi.get("iface")) if wifi else "not joined")
    vpn = info.get("vpn")
    add("VPN", "%s on %s" % (netinfo.shown(vpn["addr"]), vpn["iface"]) if vpn else "no tunnel seen")
    for k, v in netinfo.summary():
        add(k, v)
    add("DNS", dns())
    elsewhere = session.remote()
    if elsewhere:
        host, port = elsewhere
        add("endpoint", "%s, %s" % (netinfo.shown(host) if host.replace(".", "").isdigit() else "a name",
                                    "port %d" % port if port else "no port given"))
    why = session.route()
    add("connection", "Wi-Fi and the %s" % ("remote endpoint" if elsewhere else "loopback VPN") if why is None else why)
    add("device port", "%s" % (session._saved_port() or "%d (none saved)" % session.PAIRING_PORT))
    if checks and why is None:
        try:
            host, port = session.endpoint()
            add("pairing svc", "%s:%d" % (netinfo.shown(host), port))
        except Exception as e:
            add("pairing svc", str(e))
    record = flow.load_record()
    if record:
        add("pairing", "yes, %s" % record.peer.model)
        if checks and why is None:
            s = None
            try:
                s = app.device()
                listed = getattr(s, "services", None)
                add("tunnel", "ok, %sDeveloper Mode %s" % (
                    "%d services, " % len(listed) if listed else "",
                    services.developer_mode(s)))
                add("iOS", s.properties.get("OSVersion", "?"))
            except Exception as e:
                add("tunnel", "FAILED: %s" % e)
            finally:
                app._close_session(s)
    else:
        add("pairing", "none yet")
    known = accounts.listed()
    if not known:
        add("Apple ID", "not signed in")
    for k in known:
        add("Apple ID", "signed in (token fresh: %s)" % k.account.token_fresh())
        add("team", "%s%s" % (k.team[0], " (%s)" % k.team[2] if len(k.team) > 2 else ""))
    if checks:
        chosen = anisette.chosen()
        if not chosen:
            anisette.refresh(failed=True)
        for server in anisette.routes():
            try:
                anisette.advertised(gsa.http_client(), server)
                add("anisette", "%-32s v3 OK" % server)
            except RuntimeError as e:
                add("anisette", str(e))
        add("github", reach("https://api.github.com/repos/SideStore/SideStore/releases?per_page=1"))
    entries = install.installed()
    add("installed", "%d app(s)" % len(entries))
    for e in entries:
        out.append("  %s %s (%d h left)" % (e.name, e.version, max(e.expires - int(time.time()), 0) // 3600))
    out.append("--- last log lines ---")
    out += state.read_text("baristore.log").splitlines()[-200:]
    return "\n".join(out)


GENERIC = {"iphone", "ipad", "ipod touch", "apple tv", "iphone or ipad"}


def private_words(app):
    """What a log must not show: the Apple ID, its owner's names and its
    team's, the remote endpoint, the device's name and UDID and those of the devices modules
    paired with (a name that is only its kind stays), the added
    certificates' names and teams."""
    words = []
    from . import accounts
    for k in accounts.listed():
        account = k.account
        words += [account.email, account.first_name, account.last_name] + k.team[:2]
        if account.first_name and account.last_name:
            words.append("%s %s" % (account.first_name, account.last_name))
    record = flow.load_record()
    if record:
        words += [record.peer.name, record.peer.udid]
    setup = app.i["setup"]
    words += [setup["device_name"], setup["udid"]]
    elsewhere = session.remote()
    if elsewhere and netinfo.shown(elsewhere[0]) != elsewhere[0]:       # a private address may be shown
        words.append(elsewhere[0])
    for d in devices.everyone():
        words += [d.name, d.about.get("udid")]
    try:
        for c in certificates.load_all():
            words += [c.name, c.team, c.team_name]
    except OSError:         # a 1.3.x certificate not moved: the log is still shown
        pass
    return sorted({w.strip() for w in words if isinstance(w, str) and w.strip()
                   and w.strip().lower() not in GENERIC | {"certificate"}}, key=len, reverse=True)


def hide_names(app):
    """Before an Apple ID, a certificate or a pairing is forgotten or
    replaced: what `public` hides by it is taken out of the log itself, which
    outlives it."""
    words = private_words(app)
    log_mod.rewrite(lambda text: redact(text, words))


def redact(text, words):
    """`words` taken out where they stand as words ("Dev" stays in
    "Developer"), whatever their case."""
    for w in words:
        text = re.sub(r"(?<!\w)%s(?!\w)" % re.escape(w), "[hidden]", text, flags=re.IGNORECASE)
    return text


def public(app, text):
    """`text` as it may be posted: the private words, emails, URLs' users,
    queries and fragments, and the home and app-container paths taken out."""
    def origin(match):
        try:
            parsed = urllib.parse.urlsplit(match.group())
            return parsed.scheme + "://" + (parsed.hostname or "[hidden]") + "/…"
        except ValueError:
            return "[hidden]"

    text = re.sub(r"""[a-zA-Z][\w+.-]*://[^\s"'<>]+""", origin, text)
    text = redact(text, private_words(app))
    text = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "[email]", text)
    text = re.sub(r"/(?:private/)?var/containers/Bundle/Application/[0-9A-Fa-f-]+", "<app>", text)
    home = os.path.expanduser("~")
    for h in sorted({home, os.path.realpath(home)}, key=len, reverse=True):
        if len(h) > 1:
            text = text.replace(h, "~")
    return text


