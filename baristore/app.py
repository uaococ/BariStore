"""The running store: state the page shows, the one task that runs at a
time, and questions to the user. Device sessions are never kept: each
check and each operation opens its own and closes it when done
(ucoooa, 2026-12-25)."""

import base64
import json
import os
import re
import threading
import time
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from . import VERSION, accounts, ashell, devices, certificates, held, home, http, install, lcapps, libraries, links, state, store, texts
from .apple import anisette, gsa, portal as portal_mod
from .device import classic as classic_mod, jit, jsjit, rppairing, services, session as session_mod
from .device.tcp import TcpError
from .device.xpc import XpcError
from .install import Installed
from .log import line as log
from .pairing import flow, netinfo
from .sign import bundle, p12

DEVMODE_OFF = "Developer Mode is off. Turn it on in Settings › Privacy & Security, then try again."
CANCELLED = "Cancelled."
# Off Wi-Fi on mobile data (S27): Apple and downloads there, the device in Airplane Mode, each wait one the user acts on.
WAIT_ON = "Turn on Airplane Mode."
WAIT_OFF = "Turn off Airplane Mode."
WAIT_VPN = "Connect the loopback VPN."
NOT_REACHABLE = "Not reachable yet."
AIRPLANE_OFF = "You can turn off Airplane Mode now."
PAIR_WIFI = "Pairing needs Wi-Fi. Join Wi-Fi and try again."
MOBILE_KEPT = 600       # seconds a mobile-data task is remembered for a follow-up
# An install whose answer was lost: how long the device is asked whether the app came, and how often. iOS unpacks and
# checks at least CONFIRM_RATE bytes a second.
CONFIRM_FOR, CONFIRM_RATE, CONFIRM_EVERY = 30, 20e6, 3
WAIT_POLL = 1.0         # seconds between looks at the network in a wait
CLASSIC_VERIFY_FOR = 12  # seconds the classic pairing check may take in all (ucoooa, 2026-12-25)
VPN_BACK = 15           # seconds the loopback VPN is waited for silently after Airplane Mode changes
SAFARI_WAIT = 15        # seconds the browser has to ask for a Home Screen profile (home.py); a-Shell is held no longer
SAFARI_AGAIN = 3        # seconds it is still served once sent (the browser may ask twice), a-Shell held as long
# A refresh never changes an app's version (issue 56, the owner's S23).
NOT_LISTED = "The installed version is no longer in its source: update it."
UPDATED_ELSEWHERE = "It was updated outside BariStore. Refresh it there."
MISSING_IPA = "The IPA this app was installed from is gone. Add it again with Add IPA."
MODULE_IPA = "The IPA its modules changed is gone: install it again."
ON_WIFI = "Apple cannot be reached in Airplane Mode: refresh it on Wi-Fi."
# iOS refusing a fourth free-profile app, said short (ucoooa, 2026-12-26).
FREE_FULL = "Already 3 apps installed."


def full_refused(error):
    """iOS refusing a fourth free-profile app, said short (ucoooa,
    2026-12-26), not in its own long words; any other error stands."""
    if "maximum number of installed apps" in str(error).lower():
        raise TaskError(FREE_FULL)


def staged_refused(error, name):
    """The staged swap refused twice (install.STAGED_REFUSED, retried once
    there): said short, naming the app to close (ucoooa, 2026-12-28); any
    other error stands."""
    if install.STAGED_REFUSED in str(error):
        raise TaskError("Close %s and try again." % name)


# The certificate's exports: a .p12, and the same file as .bscert for BariStore on another device (iOS takes a .p12
# sent by AirDrop for a profile to install).
EXPORTS = ("BariStore-Certificate.p12", "BariStore-Certificate.bscert")


def pairing_states(wifi, looped, has_record, verify, has_classic=False, classic_verify=None,
                   channel=None):
    """The Pairing page's capsules, iPadn's semantics (owner, 2026-12-24):
    each pairing file imported or not, the credential's verdict
    (verified only when a check really passed; imported but untested
    when no channel answered; failed when a channel answered and the
    pairing was refused), and the local channel itself (Wi-Fi direct,
    hotspot direct, loopback, or not connected)."""
    if channel is None:
        channel = "loopback" if looped else "disconnected"
    loopback = "connected" if looped and wifi is not False else "no_wifi" if looped else "disconnected"
    if not has_record and not has_classic:
        credential = "none"
    elif verify == "ok" or classic_verify == "ok":
        credential = "verified"
    elif verify == "failed" or classic_verify == "failed":
        credential = "failed"
    else:
        credential = "unverified"
    classic = ("none" if not has_classic else "verified" if classic_verify == "ok"
               else "failed" if classic_verify == "failed"
               else "no_direct" if classic_verify == "no_direct" else "unverified")
    remote = ("none" if not has_record else "verified" if verify == "ok"
              else "failed" if verify == "failed"
              else "needs_loopback" if not looped else "unverified")
    return {"credential": credential, "channel": channel, "classic": classic,
            "remote": remote, "loopback": loopback}


class TaskError(Exception):
    """A task's end, in words for the page."""


class Cancelled(TaskError):
    """The page's Cancel, heard at the task's next step (check_cancel)."""
    def __init__(self, text=""):
        super().__init__(text or CANCELLED)


class Summary(TaskError):
    """An end that says all of it: a command says it alone, without the
    task's title before it (a refresh's line, S31)."""


class Report:
    """What a refresh did to each app, for its one line (S31): the apps
    refreshed (`ok`: their identifiers), those a certificate signed, which
    need none (`kept`, counted apart: owner), those signed again and why,
    those not refreshed and why, those the device no longer has; what it adds
    (LiveContainer's certificate, old copies to delete). `apps()`: what is
    installed where it refreshed."""
    def __init__(self, apps=install.installed):
        self.apps = apps
        self.ok, self.kept, self.again, self.failed, self.gone, self.notes, self.jobs = [], [], [], [], [], [], []
        self.cancelled = False

    def done(self, e, again=""):
        self.ok.append(e.bundle_id)
        if again:
            self.again.append((e.name, again))

    def left(self, entries, why):
        self.failed += [(e.name, why) for e in entries if e.bundle_id not in self.ok + self.kept]

    def line(self):
        """The line in Simplified Chinese: each part translated, then put
        together (a reason in brackets could not be told from a name by
        matching the whole)."""
        say = texts.say

        def grouped(pairs):
            out = []
            for name, why in pairs:
                if isinstance(why, tuple):
                    why = texts.clauses(texts.tr(why[0]), texts.tr(why[1]))
                else:
                    why = texts.tr(why)
                at = next((g for g in out if g[1] == why), None)
                if at is None:
                    out.append(([name], why))
                elif name not in at[0]:
                    at[0].append(name)
            return texts.listed(out)

        parts = []
        n = len(self.ok)
        if n:
            parts.append(say("1 app refreshed.") if n == 1 else say("{0} apps refreshed.", n))
        until = min((e.expires for e in self.apps() if e.bundle_id in self.ok and e.expires > 0), default=0)
        if until:
            days = (max(until - int(time.time()), 0) + 43200) // 86400
            valid = say("Valid for less than a day.") if days == 0 else say("Valid for 1 day.") if days == 1 \
                else say("Valid for {0} days.", days)
            parts[-1] = texts.clauses(parts[-1], valid)
        if self.kept:
            k = len(self.kept)
            parts.append(say("1 app with a certificate needs no refresh.") if k == 1 else
                         say("{0} apps with a certificate need no refresh.", k))
        if self.again:
            parts.append(say("Signed again: {0}.", grouped(self.again)))
        if self.failed:
            parts.append(say("Not refreshed: {0}.", grouped(self.failed)))
        if self.gone:
            names = texts.listed([(self.gone, "")])
            parts.append(say("{0} is no longer on this device: BariStore forgot it." if len(self.gone) == 1 else
                             "{0} are no longer on this device: BariStore forgot them.", names))
        parts += [texts.tr(x) for x in self.notes if x]
        return self._line(parts)

    def short_line(self, total):
        """The toast's line (owner, 2026-12-23): short; counts when several
        apps went, the reason kept when one app failed alone."""
        done = len(self.ok) + len(self.kept)
        if self.failed and total > 1:
            return texts.say("{0} refreshed, {1} failed.", done, len(self.failed))
        if self.failed:
            return self.line()
        if total <= 1:
            return texts.say("Refreshed.") if done else texts.say("No apps to refresh.")
        return texts.say("{0} apps refreshed.", done)

    def _line(self, parts):
        if not parts:
            parts.append(texts.say("No apps to refresh."))
        return "".join(p.strip() for p in parts)


def _bounded(f, secs, why, late=None):
    """f() on a thread of its own, at most `secs` seconds: after a-Shell was
    in the background, a tunnel iOS took away may never answer. `late` gets
    what f() gave once nobody waited for it."""
    out, lock = {}, threading.Lock()

    def run():
        try:
            value = f()
        except BaseException as e:
            out["error"] = e
            return
        with lock:
            out["value"] = value
            gone = "gone" in out
        if gone and late:
            late(value)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(secs)
    with lock:
        if t.is_alive() and "value" not in out:
            out["gone"] = True
            raise TaskError(why)
    if "error" in out:
        raise out["error"]
    return out.get("value")


def said(e):
    """An error as the page says it: a connection the device ended has only a
    protocol's words, which the log has."""
    if isinstance(e, (TcpError, XpcError)):
        log("device: %s" % e)
        return session_mod.NO_ANSWER
    return str(e) or type(e).__name__


def _boot_id():
    return "%s-%d" % (os.urandom(4).hex(), int(time.time() * 1000))


BOOT = _boot_id()


def _text(v):
    return v if isinstance(v, str) else ""


# A task's title as it runs, once done and once failed (owner, 1.4.0-alpha.1: "Installing LiveContainer" stayed over
# "LocalDevVPN is not connected"): short, and what happened. The page puts them through its catalogs.
ENDS = (
    ("Pairing", "Paired", "Couldn't pair"),
    ("Pairing file", "Pairing file sent", "Couldn't send the pairing file"),
    ("Signing in", "Signed in", "Couldn't sign in"),
    ("Installing %s", "%s installed", "Couldn't install %s"),
    ("%s to LiveContainer", "%s sent to LiveContainer", "Couldn't send %s to LiveContainer"),
    ("Signing %s again", "%s signed again", "Couldn't sign %s again"),
    ("Refreshing all apps", "Apps refreshed", "Couldn't refresh the apps"),
    ("Refreshing %s", "%s refreshed", "Couldn't refresh %s"),
    ("Deleting %s", "%s deleted", "Couldn't delete %s"),
    ("JIT for %s", "JIT enabled for %s", "Couldn't enable JIT for %s"),
    ("Updating apps", "Apps updated", "Couldn't update the apps"),
    ("Updating BariStore", "BariStore updated", "Couldn't update BariStore"),
    ("Updating %s", "%s updated", "Couldn't update %s"),
    ("Revoking a certificate", "Certificate revoked", "Couldn't revoke the certificate"),
    ("Exporting the certificate", "Certificate exported", "Couldn't export the certificate"),
    ("Importing a certificate", "Certificate imported", "Couldn't import the certificate"),
    ("Certificate for LiveContainer", "Certificate sent to LiveContainer", "Couldn't send the certificate to LiveContainer"),
    ("Adding sources", "Sources added", "Couldn't add the sources"),
    ("Downloading the IPA", "IPA downloaded", "Couldn't download the IPA"),
    ("Running %s", "%s finished", "Couldn't run %s"),
    ("Adding %s to the Home Screen", "Profile for %s downloaded", "Couldn't add %s to the Home Screen"),
)


def ended(title, ok):
    """The title of a task called `title` that ended (`ok`: done, else failed)."""
    for running, done, failed in ENDS:
        head, _, tail = running.partition("%s")
        if running == title or "%s" in running and len(title) > len(running) - 2 \
                and title.startswith(head) and title.endswith(tail):
            return (done if ok else failed).replace("%s", title[len(head):len(title) - len(tail)])
    return title


def boot_id():
    """Changes when the store starts again: the page reloads itself then."""
    return BOOT


# A plain end is said at the top of the page (a toast, owner, 2026-12-23), not in the done square:
# these tasks' success, and a refresh's or a delete's failure too. An end that says more -- a next
# step, a share, or a note held by hold_done -- stays in the square until Done is tapped
# (owner, 2026-12-23: pairing, signing in and BariStore's own update are toasts too, and an
# install's or update's failure is a toast too, its reason alone: no Try again
# in a toast, ucoooa, 2026-12-26).
TOAST_OK = frozenset(("install", "install_local", "update_app", "update_all", "refresh",
                      "refresh_all", "sign_again", "app_options", "delete", "lc_install",
                      "lc_install_local", "sources_import", "import_certificate",
                      "revoke_certificate", "place_pairing", "lc_certificate", "add_home",
                      "update", "jit", "ipa_fetch", "save_records", "modules", "pair",
                      "login", "reauthenticate"))
TOAST_FAIL = frozenset(("refresh", "refresh_all", "delete", "install", "install_local",
                        "update_app", "update_all", "update"))

# How a task shows is decided here alone (ucoooa, 2026-12-27): the page only
# draws what `show` says. Running: in place (a pill, an install button,
# Setting's update row), the top capsule, or the pairing square. Done: a
# toast at the top, the done square, or nothing (the user's own Cancel,
# dismissed as it ends). A task that leaves its page shows nowhere else
# (ucoooa, 2026-12-27: no capsule for it).
PLACE_ACTIONS = frozenset(("refresh", "refresh_all", "install", "install_local", "update_app",
                           "lc_install", "lc_install_local", "update"))


def presentation(task, pairing_waiting=False):
    """How `task` shows now: "place", "capsule", "pairing", "toast",
    "square" or "dismiss"."""
    if not task:
        return ""
    if task.get("done"):
        if task.get("silent"):
            return "dismiss"
        return "toast" if task.get("toast") else "square"
    if task.get("action") == "pair" or pairing_waiting:
        return "pairing"
    return "place" if task.get("action") in PLACE_ACTIONS else "capsule"


# The stages a task's step belongs to, for its whole progress: the first
# pattern that matches the step's words.
STAGES = (
    ("download", r"Downloading .* of .* MB|Downloaded "),
    ("download_start", r"Downloading"),
    ("read", r"Reading the app"),
    ("appid", r"Creating an App ID"),
    ("profile", r"Getting the profiles?\b"),
    ("sign", r"Signing"),
    ("pack", r"Packing"),
    ("send", r"Sending"),
    ("sys_prepare", r"Preparing"),
    ("sys_unpack", r"Unpacking"),
    ("sys_verify", r"Verifying"),
    ("sys_register", r"Registering"),
    ("sys_finish", r"Finishing"),
    ("sys_install", r"Installing \d+%"),
    ("wait_ios", r"Waiting for iOS"),
    ("check_install", r"Checking installation"),
    ("give", r"Giving"),
    ("check_app", r"Checking the app"),
    ("lc_open", r"Opening LiveContainer|Checking LiveContainer's sources"),
    ("lc_wait", r"Waiting for LiveContainer"),
    ("lc_receive", r"LiveContainer is receiving"),
    ("connect", r"Connecting|Checking"),
)


def stage_of(step):
    for stage, pattern in STAGES:
        if re.match(pattern, step or ""):
            return stage
    return ""


def overall_pct(action, step, progress, seen=0, stages=()):
    """A task's whole progress, 0-99, from its stage and that stage's own
    percent (the download's, the signing's, iOS's): each stage owns a
    stretch, so a pill's or a button's fill only ever moves forward within
    one app (`seen`, reset when refresh all moves to the next app). The
    stretches follow the way this install actually goes (`stages`, the
    stages already seen for this app): a local IPA has no download to
    jump over, a certificate no App ID or profile, an as-signed app only
    its check, the sending and iOS's install -- each way's stages share
    the whole bar between them (ucoooa, 2026-12-28). A stage with no
    percent of its own sits at its stretch's start. The backend reports
    it (ucoooa, 2026-12-27); the page does not guess it from the step's
    words."""
    step = step or ""
    p = progress

    def in_stage(lo, hi):
        return lo if p is None else lo + (hi - lo) * min(100, max(0, p)) / 100

    if action == "update":
        # BariStore's own update: the download is nearly the whole job, so
        # its real percent owns 8-90 and unpacking/replacing sits at 95.
        if step.startswith("Downloading BariStore"):
            raw = in_stage(8, 90)
        elif step.startswith("Installing BariStore"):
            raw = 95
        else:
            raw = 4     # Asking for the newest build
        return max(seen, min(99, round(raw)))
    # A quick refresh reports its stage percent (25/50/75/100, four even
    # stages): used as it is. A full refresh's own stages below keep theirs.
    if (action or "").startswith("refresh") and p is not None and re.match(
            r"Checking the certificate|Getting \d+ new profiles?|Installing the new profiles", step):
        return max(seen, min(99, round(p)))

    stage = stage_of(step)
    had = set(stages) | {stage}
    downloaded = "download" in had
    apple = bool(had & {"appid", "profile"})
    own = "check_app" in had
    # iOS's own install, in small steps as its words change; waiting for
    # it holds the step already reached instead of jumping to the end.
    sys_lo = 78 if own else 80
    spans = {
        "connect": (5, 5),
        "download": (8, 35),
        "download_start": (8, 8),
        "read": (37, 43) if downloaded else (8, 30),
        "appid": (43, 45) if downloaded else (32, 36),
        "profile": (45, 47) if downloaded else (36, 40),
        "sign": (47, 62) if apple and downloaded else (42, 62) if apple
                else (45, 62) if downloaded else (32, 62),
        "pack": (64, 64),
        "send": (50, 75) if own and downloaded else (45, 75) if own else (66, 78),
        "sys_prepare": (sys_lo + 2, sys_lo + 2),
        "sys_unpack": (sys_lo + 6, sys_lo + 6),
        "sys_verify": (sys_lo + 10, sys_lo + 10),
        "sys_register": (sys_lo + 13, sys_lo + 13),
        "sys_finish": (96, 96),
        "sys_install": (sys_lo, 97),
        "wait_ios": (max(seen, sys_lo), max(seen, sys_lo)),
        "check_install": (97, 97),
        "give": (97, 97),
        "check_app": (37, 45) if downloaded else (8, 40),
        "lc_open": (10, 10),
        "lc_wait": (12, 12),
        "lc_receive": (15, 95),
    }
    if stage in spans:
        raw = in_stage(*spans[stage])
    elif p is not None:
        raw = in_stage(10, 95)
    else:
        raw = seen or 4
    return max(seen, min(99, round(raw)))


# The step in few words, for inside an install button: the stage, no numbers.
SHORT_STEPS = (
    (r"Downloading|Downloaded", "Downloading the IPA"),
    (r"Reading the app", "Reading the app"),
    (r"Signing", "Signing"),
    (r"Packing", "Packing the app"),
    (r"Sending", "Sending"),
    (r"Waiting for iOS", "Waiting for iOS to install the app"),
    (r"Checking installation", "Checking installation"),
    (r"Connecting", "Connecting"),
    (r"Checking", "Checking…"),
)


def short_step(step):
    """The step's short form (an English key the page translates), or the
    step itself."""
    for pattern, text in SHORT_STEPS:
        if re.match(pattern, step or ""):
            return text
    return step or "Working…"


class Job:
    """One install, update or refresh task: the device, the Apple ID, its
    team, and what Apple said once for all of the task's apps. `first`: the
    task installed the first app (iOS opens BariStore's apps only once the
    user trusts the Apple ID); `signed`: the apps it signed and installed;
    `moved`: those installed anew beside their copy signed by another team."""

    def __init__(self, session, apple, team, udid, device_name, certificate=None, reach=None, other=None,
                 ident="", vpn=False):
        self.other = other          # one of a module's devices (devices.Device), not this one
        self.ident = ident          # the Apple ID signing it, by folder id; "" for a certificate
        self._session, self.apple, self.team, self.udid, self.device_name = session, apple, team, udid, device_name
        self.certificate = certificate        # signing with the user's own certificate: no Apple ID
        # No device yet where it is reached later: on mobile data in Airplane Mode (S27, App.airplane), or
        # without the loopback VPN after the download and signing (issue 131, App.after_vpn). Wi-Fi direct
        # never waits: it needs no VPN.
        self.reach, self.vpn = reach, vpn
        self.shared = [None]
        self.versions = None    # the device's apps' versions, by identifier (App.resign)
        self.first = False
        self.signed = []
        self.moved = []

    @property
    def later(self):
        return self.reach is not None

    @property
    def cellular(self):
        return self.later and not self.vpn

    @property
    def session(self):
        if self._session is None and self.reach is not None:
            self._session = self.reach()
        return self._session

    def device_ids(self, saved):
        """What install.shared asks the device's apps from: its session, or
        on mobile data the list last read (`saved`), the device not yet
        reached."""
        return self._session if self._session is not None or not self.later else \
            [d["bundle_id"] for d in saved or [] if d.get("bundle_id")]


class Ready:
    """An app signed and not installed yet (sign_and_install `later`): a task
    signs all its apps while Apple can be reached, then installs them where
    the device is reached later (mobile data, or no loopback VPN yet)."""

    def __init__(self, entry, prepared, opts, new, moved):
        self.entry, self.prepared, self.opts, self.new, self.moved = entry, prepared, opts, new, moved
        self.after = []         # what follows its install (update_one: the old IPA deleted)


class App:
    def __init__(self, reading=False):
        """`reading`: only to read (`baristore log`): nothing is changed, no task found stopped, no file removed."""
        self.lock = threading.RLock()
        from .modules import Manager
        self.modules = Manager()
        self.busy_lock = threading.Lock()
        self.pairing_flights = {}
        self.pairing_flights_lock = threading.Lock()
        self.apple_lock = threading.Lock()
        # The session ledger: session -> owner page. A session is
        # registered when opened and removed the moment it closes,
        # so the ledger only ever holds sessions truly alive; it
        # never hands one out again (no reuse, ucoooa, 2026-12-25).
        self.open_sessions = {}
        self.open_sessions_lock = threading.Lock()
        self._session_owner = threading.local()   # the current page: a task's own, else the thread's
        self.facts = None           # the device's model and iOS (RSD's ProductType, OSVersion), once connected
        self.apple_pairs = {}       # {an Apple ID here (accounts.py): its GrandSlam and account}
        self.answers = {}
        self.on_updated = None      # set by main: the store starts again into a new build
        self.ending = {}            # {token: the run of a module's program} that is over, until its worker heard so
        self.page_stuck = lambda: None      # ends the page's process (Web.end_page): a module's program does not stop
        self.hidden_at = 0.0        # when the page last went hidden (wall time): another app came in front
        self.cancelled = threading.Event()      # the page's Cancel, for the task that waits (pairing, LiveContainer)
        self.catalog_at = time.time()           # when the catalog was last read (refresh_old_catalog)
        self.refresh_again = False              # the list changed while a refresh ran: one more after it
        self.built_gen = self.listed_gen = 0    # the list's `gen` of the catalog shown, of the list shown
        self.refreshed = threading.Event()      # no refresh runs
        self.refreshed.set()
        self.task_request = {}
        self.uncancellable = False      # iOS installs what it was sent: Cancel waits for it (check_cancel)
        self.on_mobile_data = None      # off Wi-Fi on mobile data (mobile_data); None: not decided
        self.mobile_until = 0.0         # until when (monotonic) a follow-up takes that answer as given
        self.checked = threading.Event()        # the page's Check: a wait the user acts on looks at once
        self.cert_kept = None           # (team id, certificate) Apple gave this run, which an install verified
        self.read_once = threading.Event()      # the sources were read since the start (a link's app waits: E5)
        self.link_seq = 0
        self.tasks = 0                          # how many have started (quiet)
        self.task_hold = False                  # the running task's end says more than that it worked
        self._stages = set()                    # the stages this app's task has been through (overall_pct)
        self.pending_records = {}
        self.program = None             # the module's program at work (programs.run)
        self.i = self._fresh_inner()
        if not reading:
            task = stopped_task()
            if task:
                self.i["task"] = task
            prune_files()

    @staticmethod
    def require_account(ident):
        """The signed-in Apple ID `ident` a page or task named. Accounts are
        equals and none is current (ucoooa, 2026-12-27): work names its
        account by folder id, and an unknown one is said, never replaced
        by another."""
        known = accounts.known(ident)
        if known is None:
            raise TaskError("Not signed in.")
        return known

    @staticmethod
    def account_of(entry):
        """The folder id of the Apple ID whose team signed `entry`, or ""
        when that account is no longer here: refresh_check has already
        said so, and no other account takes its place."""
        ours = [k.id for k in accounts.listed() if entry.team and k.team[0] == entry.team]
        return ours[0] if ours else ""

    @staticmethod
    def install_account(signer, account):
        """The Apple ID an install is signed with, picked at install time
        (ucoooa, 2026-12-27): its folder id for "apple", "" for a
        certificate, which picks no account."""
        if signer != "apple":
            return ""
        App.require_account(account)
        return account

    def _fresh_inner(self):
        i = {"setup": {"vpn": None, "paired": False, "devmode": None, "signed_in": False, "udid": "", "device_name": "", "classic_paired": False},
             "task": None, "dismissed": None, "question": None, "next_id": 0, "pairing_code": "", "pairing_waiting": False,
             "catalog": store.cached_catalog(), "sources": store.sources(), "refreshing": False,
             "device_apps": saved_device_apps(), "device_checked": False, "app_ids": {},
             # BariStore's own update, in one place (ucoooa, 2026-12-27): state unknown, checking,
             # latest, available, updating, updated or error; version the newer or updated build;
             # kind check or update when state is error. The page only draws it.
             "self": {"state": "unknown", "version": "", "message": "", "kind": ""},
             "lc_apps": lcapps.saved(), "imported": None, "catalog_rev": 0,
             "link": None, "added": None, "program": None}
        record = flow.load_record()
        if record:
            i["setup"].update(paired=True, udid=record.peer.udid, device_name=record.peer.name)
        classic, classic_present, _ = flow.classic_record_status()
        if classic_present:
            # Present even when it fails validation: the row shows
            # failed with Remove, never as if no file was imported.
            i["setup"].update(classic_paired=True)
        if classic and classic.udid and not i["setup"]["udid"]:
            i["setup"]["udid"] = classic.udid
        i["setup"]["signed_in"] = bool(accounts.listed())
        i["setup"]["certificates"] = [e.json() for e in certificates.load_all()]
        self.index_catalog(i["catalog"])
        return i

    def index_catalog(self, catalog):
        self.indexed = catalog
        self.by_key, self.by_id = {}, {}
        for a in catalog:
            self.by_key.setdefault(a["key"], a)
            self.by_id.setdefault(a.get("bundle_id"), []).append(a)
            for v in a.get("versions", ()):
                v["offer"] = store.offer_id(a["key"], v)

    # --- what the page shows ----------------------------------------------------------------

    def snapshot(self):
        from . import icons
        installed = install.installed()
        updates = self.updates(installed)
        entries = []
        for e in installed:
            d = e.json()
            # The shelf alone tells them apart (install.shelf): a
            # certificate's app by its serial, the others by no serial.
            d["signer"] = e.cert_serial if install.shelf(e) == "certificate" else ""
            d["icon_url"] = e.shown_icon()
            d["ipa"] = os.path.isfile(e.ipa_path)
            d["jit_auto"] = jit.choose(e.name, e.bundle_id, e.jit_requests, self.facts, read=e.jit_read)
            entries.append(d)
        settings = state.settings()
        known = accounts.listed()
        counts = {}
        for e in installed:
            if install.shelf(e) == "apple":
                counts[e.team] = counts.get(e.team, 0) + 1
        with self.lock:
            i = self.i
            # A device match alone gives us no signing record or IPA for a refresh (#87).
            other = []
            teams = [k.team[0] for k in known]
            if i["device_checked"] and teams:
                seen = {e.bundle_id for e in installed}
                ids = {a["identifier"] for kept in i["app_ids"].values() for a in kept.get("list", []) if a.get("app")}
                for d in i["device_apps"]:
                    bid = d["bundle_id"]
                    if bid and bid not in seen and (any(bid.endswith("." + team) for team in teams) or bid in ids):
                        other.append(d)
                        seen.add(bid)
            return {"version": VERSION, "app_name": ashell.app_name(),
                    "ios": ashell.ios_version(),
                    "boot": boot_id(), "pictures": icons.changes(), "modules_rev": self.modules.rev, "setup": {**i["setup"], "signed_in": bool(known)},
                    "task": self._shown_task(i), "dismissed": i["dismissed"],
                    "question": i["question"], "pairing_code": i["pairing_code"],
                    "pairing_waiting": i["pairing_waiting"], "settings": settings, "installed": entries, "other_apps": other,
                    "updates": updates,
                    "accounts": [{"id": k.id, "email": k.account.email, "name": k.account.name(), "team": k.team[0],
                                  "team_name": k.team[1] if len(k.team) > 1 else "",
                                  "free": True if len(k.team) > 2 and k.team[2] == "free" else False if len(k.team) > 2 and k.team[2] == "paid" else None,
                                  "apps": counts.get(k.team[0], 0), "app_ids": accounts.app_ids(k.id)}
                                 for k in known], "device_apps": i["device_apps"], "app_ids": i["app_ids"],
                    "lc_links": lcapps.bookmarks(),
                    "lc_apps": lcapps.with_updates(i["lc_apps"], i["catalog"]), "scripts": jsjit.listed(),
                    "self": dict(i["self"]),
                    "anisette_defaults": anisette.servers(),
                    # The catalog's own answer changed (the page asks for it again), or is being read.
                    "catalog_rev": i["catalog_rev"], "refreshing": i["refreshing"],
                    # A link to show (links.py): what it opens, once made ready.
                    "link": {k: v for k, v in i["link"].items() if k != "read"} if i["link"] else None,
                    # An IPA Add IPA downloaded from a link, for its page (feature 8).
                    "added": i["added"],
                    # A module's program the page is to run for the task (programs.py), by its token.
                    "program": i["program"], "devices": devices.listed(self.modules.rev)}

    def catalog(self):
        with self.lock:
            return {"apps": self.i["catalog"], "sources": self.i["sources"],
                    "refreshing": self.i["refreshing"],
                    "offline": store.offline(),
                    "imported": self.i["imported"], "rev": self.i["catalog_rev"]}

    def _shown_task(self, i):
        """The task as the page draws it: a copy carrying how it shows
        (`show`), its whole progress (`pct`) and its step in few words
        (`short`), all decided here."""
        task = i["task"]
        if task is None:
            return None
        shown = dict(task)
        shown["show"] = presentation(task, i["pairing_waiting"])
        shown["short"] = short_step(task.get("step"))
        # The Picture in Picture a running task wants, if any.
        shown["pip"] = {"pair": "pair", "lc_install_local": "lc"}.get(task.get("action"), "")
        return shown

    def _task(self):
        if self.i["task"] is None:
            self.i["task"] = {"title": "", "step": "", "progress": None, "pct": 0, "error": "", "done": False,
                              "retry": None, "next": None, "toast": False}
        return self.i["task"]

    def step(self, text, cancel=True):
        """What the task does now; Cancel is heard here (`cancel`)."""
        if cancel:
            self.check_cancel()
        log("task: %s" % text)
        with self.lock:
            t = self._task()
            t["step"], t["progress"] = text, None
            t["pct"] = overall_pct(t.get("action"), text, None, t.get("pct", 0), self._stages)
            self._stages.add(stage_of(text))

    def progress(self, text, pct):
        self.check_cancel()
        with self.lock:
            t = self._task()
            t["step"] = text
            t["progress"] = max(0, min(int(pct), 100)) if pct is not None else None
            t["pct"] = overall_pct(t.get("action"), text, t["progress"], t.get("pct", 0), self._stages)
            self._stages.add(stage_of(text))

    def check_cancel(self):
        """Cancel (feature 17) stops a task at its next step or piece, but
        not while iOS installs what it was sent (`uncancellable`): that ends
        first, and the square says how."""
        if self._cancelling() and not self.uncancellable:
            raise Cancelled()

    def _cancelling(self):
        return self.cancelled.is_set() and threading.current_thread().name == "task"

    def ask(self, kind, title, message, options=()):
        """Shows a question on the page and waits for the answer (None:
        cancelled, also when Cancel came first: cancel_task answers the
        questions it finds)."""
        event = threading.Event()
        with self.lock:
            self.i["next_id"] += 1
            qid = self.i["next_id"]
            self.answers[qid] = [event, None]
            self.i["question"] = {"id": qid, "kind": kind, "title": title, "message": message,
                                  "options": list(options)}
            if self._cancelling():
                event.set()
        event.wait()
        with self.lock:
            answer = self.answers.pop(qid)[1]
            if self.i["question"] and self.i["question"]["id"] == qid:
                self.i["question"] = None
        return answer

    def answer(self, qid, value):
        with self.lock:
            slot = self.answers.get(qid)
            if slot:
                slot[1] = value
                slot[0].set()

    def spawn(self, title, retry, job, renew=True):
        """Runs `job(app)` as the one task, on a thread of its own: its
        message ends the task, its error too (with why when iOS stopped
        a-Shell meanwhile). `renew`: once more after a new sign-in when
        Apple ended the saved one (`run_job`)."""
        if not self.busy_lock.acquire(blocking=False):
            log("task: %s refused: another task is running" % title)
            return False
        self.tasks += 1

        def run():
            owner = object()        # this task's page in the ledger
            self._session_owner.page = owner
            started = time.time()
            self.cancelled.clear()
            remembered = time.monotonic() < self.mobile_until and self.page_task(retry) and \
                netinfo.wifi_joined() is False and \
                not (flow.load_classic_record() and netinfo.direct_candidates())
            try:
                with self.lock:
                    # "action": what the page asked for (its Picture in Picture follows pair and lc_install_local);
                    # "app": the app it is about, whose icon the page shows with the task.
                    asked = retry if isinstance(retry, dict) else {}
                    self.task_request = dict(asked)     # what a follow-up sends again; not shown
                    self.on_mobile_data = True if remembered else None
                    self.checked.clear()
                    self.task_hold = False
                    self._stages = set()
                    self.i["task"] = {"title": title, "step": "", "progress": None, "pct": 4, "error": "", "done": False,
                                      "started_ms": int(time.time() * 1000), "toast": False,
                                      "retry": None, "next": None, "action": _text(asked.get("action")),
                                      "signer": _text(asked.get("signer")),
                                      "app": _text(asked.get("bundle_id")) or _text(asked.get("key"))}
                mark_task(title, retry)
                log("task: start %s" % title)
                summary = False
                silent = False
                try:
                    result, error = (self.run_job(job) if renew else job(self)), None
                except Summary as e:
                    result, error, summary = None, str(e), True
                except (Cancelled, gsa.Cancelled) as e:
                    # The user's own Cancel is no failure (owner, 2026-12-24): the task ends
                    # silently, no square and no toast; its words stay for a command's answer.
                    result, error, silent = said(e) or CANCELLED, None, True
                except (TaskError, gsa.LoginError, portal_mod.PortalError, install.InstallError,
                        session_mod.OpenError, bundle.BundleError, p12.P12Error, jit.JitError,
                        services.ServiceError, XpcError, http.HttpError, RuntimeError, ValueError, OSError,
                        TimeoutError) as e:
                    result, error = None, said(e)
                    if error == flow.CANCELLED or error.startswith(("Cancelled.", "Cancelled:")):
                        # A cancel said as another error (pairing, a device, a module): silent too.
                        result, error, silent = error, None, True
                except Exception as e:
                    log("task: %s crashed:\n%s" % (title, traceback.format_exc()))
                    result, error = None, "BariStore failed: %s" % e
                mark_task(None, None)
                # Before the next task can start: IPAs this one left unneeded.
                prune_files()
                hold = held.last()
                hold = hold if hold and hold.at > started else None
                if self.on_mobile_data:
                    self.mobile_until = time.monotonic() + MOBILE_KEPT
                if self.on_mobile_data and netinfo.wifi_joined() is False and netinfo.cellular_up() is False:
                    if error is None:
                        result = ("%s %s" % (result or "", AIRPLANE_OFF)).strip()
                        self.task_hold = True       # turning Airplane Mode off is the user's to do
                    else:
                        error = "%s %s" % (error, AIRPLANE_OFF)
                with self.lock:
                    t = self._task()
                    t["done"], t["progress"] = True, None
                    t["title"] = title if silent else ended(title, error is None)
                    t["silent"] = silent
                    t["toast"] = silent or not t.get("next") and not self.task_hold and (
                        t.get("action") in TOAST_OK if error is None
                        else t.get("action") in TOAST_FAIL)
                    if error is None:
                        log("task: done %s: %s" % (title, result))
                        t["step"] = result
                    else:
                        # Where it stopped too (issue 56: a refresh on the locked screen).
                        log("task: failed %s at \"%s\": %s" % (title, t["step"], error))
                        t["summary"] = summary
                        if hold:
                            error = "%s\n\niOS stopped a-Shell for %d s meanwhile. %s" % (error, hold.secs, held.WHY)
                        # A follow-up offered with the error stands for Try again.
                        again = retry
                        if self.pending_records:
                            again = {"action": "save_records"}
                        elif "This version is no longer offered." in error:
                            again = None
                        t["error"], t["retry"] = error, None if t.get("next") else again
            except Exception as e:      # after the job: the store is never left busy with a task that never ends
                log("task: %s crashed at its end:\n%s" % (title, traceback.format_exc()))
                with self.lock:
                    t = self._task()
                    t["done"], t["progress"], t["error"] = True, None, "BariStore failed: %s" % e
            finally:
                # No session outlives its task, ended, failed or
                # cancelled (ucoooa, 2026-12-25) — and only its own:
                # a page session open beside it stays open.
                self._close_open_sessions(owner=owner)
                self._session_owner.page = None
                self.busy_lock.release()

        threading.Thread(target=run, daemon=True, name="task").start()
        return True

    def run_job(self, job):
        """`job(self)`; when it failed as Apple ended the saved sign-in (a
        token it refused, or the developer services' 1100 that a step may
        have taken in) or no anisette server takes its identity (issues 82,
        83, 86; one that takes it may just not have answered: they are asked
        again before the password is), once more after `sign_in_again`
        (owner, 1.4.4: when Apple refuses in the end, sign-in is asked for).
        The account that ended is the one whose session Apple refused,
        named by its folder id; no account is current."""
        before = self._ended()
        try:
            return job(self)
        except Exception as e:
            ended = self._ended() - before
            if not isinstance(e, (gsa.SessionEnded, portal_mod.SessionEnded)) and not ended:
                raise
            ident = next(iter(ended), "") or getattr(e, "ident", "")
            if not ident:
                raise
            log("apple: the saved sign-in ended: %s" % e)
            self._close_open_sessions(owner=self._owner_page())
            self.sign_in_again(ident, renew=isinstance(e, gsa.SignInLost) or not isinstance(e, gsa.SessionEnded))
        return job(self)

    def _ended(self):
        """The folder ids whose saved session the developer services have
        refused, of the accounts with a session here."""
        return {ident for ident, pair in self.apple_pairs.items() if pair and pair[1].ended}

    def sign_in_again(self, ident, renew):
        """A new Xcode token from Apple with the saved session of `ident`
        (`renew`: the developer services refused the old one), else that
        Apple ID's password asked on the page and a sign-in again, the team
        kept. A command's question is cancelled: it says to open BariStore."""
        why, end = "Apple ended the saved sign-in of %s. Enter its password to sign in again.", \
            "Apple ended the saved sign-in. Sign in again in Setting."
        if renew:
            try:
                self.apple(ident)
                log("apple: Apple gave a new token for the saved sign-in")
                return
            except gsa.SessionEnded as e:
                log("apple: %s" % e)
                if isinstance(e, gsa.SignInLost):
                    why, end = "The saved sign-in of %s no longer works. Enter its password to sign in again.", str(e)
        known = accounts.known(ident)
        email = known.account.email if known else ""
        if not email:
            raise TaskError(end)
        password = self.ask("password", "Apple ID password", why % email)
        if not password:
            raise TaskError(end)
        self.login(ident, email, password, again=True)

    def cancel_task(self, wait=0.0):
        """Asks the running task to stop at its next step (a question it
        waits on is answered Cancel); waits up to `wait` seconds for it to
        end. Whether no task runs now."""
        self.cancelled.set()
        self.checked.set()
        with self.lock:
            if self.i["task"] and not self.i["task"]["done"] and self.busy():
                self.i["task"]["cancelling"] = True
            # A question asked after this is answered as it is asked (ask).
            waiting = list(self.answers)
        for qid in waiting:
            self.answer(qid, None)
        end = time.monotonic() + wait
        while self.busy():
            if time.monotonic() >= end:
                return False
            time.sleep(0.1)
        return True

    def busy(self):
        if self.busy_lock.acquire(blocking=False):
            self.busy_lock.release()
            return False
        return True

    def hold_done(self):
        """The done square stays until Done is tapped: its message says more than that it worked
        (a copy to delete, a limit not granted), so it is not said at the top instead."""
        self.task_hold = True

    def offer_next(self, nxt):
        """The button the done sheet shows after this task."""
        with self.lock:
            self._task()["next"] = nxt

    def dismiss_task(self):
        with self.lock:
            if self.i["task"] and self.i["task"]["done"]:
                # A command that follows it (main.follow_there) still reads its answer.
                self.i["dismissed"], self.i["task"] = self.i["task"], None

    # --- device ------------------------------------------------------------------------------

    def check_route(self, airplane=False, force=False, loopback=False):
        """Wi-Fi (or Airplane Mode, with `airplane`: JIT) and the loopback VPN,
        noted for the page. Direct classic needs neither VPN."""
        if not loopback and not airplane and not session_mod.remote() and flow.load_classic_record() and netinfo.direct_candidates():
            with self.lock:
                self.i["setup"]["vpn"] = True
            return
        why = session_mod.route(airplane, force)
        with self.lock:
            self.i["setup"]["vpn"] = why is None
        if why:
            raise TaskError(why)

    def _pairing_loopback(self):
        wifi = netinfo.wifi_joined()
        looped = bool(session_mod.override_endpoint()) or session_mod.looped(0.6)
        return wifi, looped

    def _flight(self, key, run):
        """One run of `run` at a time per key: a second ask while one
        runs waits for that one's answer instead of starting a
        duplicate beside it (ucoooa, 2026-12-24)."""
        flights = self.pairing_flights
        with self.pairing_flights_lock:
            flight = flights.get(key)
            if flight is None:
                flight = flights[key] = [threading.Event(), None, None]
                leader = True
            else:
                leader = False
        if not leader:
            flight[0].wait()
            if flight[2] is not None:
                raise flight[2]
            return flight[1]
        try:
            flight[1] = run()
            return flight[1]
        except BaseException as e:
            flight[2] = e
            raise
        finally:
            with self.pairing_flights_lock:
                flights.pop(key, None)
            flight[0].set()

    def pairing_check(self, part=""):
        """One check of a part at a time (see _flight). The page
        asks the direct part first, then the classic part; each
        takes the current direct candidates from the backend
        itself, nothing is handed through the page (ucoooa,
        2026-12-25)."""
        if part not in ("classic", "direct", "remote", "loopback"):
            return self._pairing_check(part)
        return dict(self._flight(part, lambda: self._pairing_check(part)))

    def _direct_probe(self):
        """The Wi-Fi/hotspot direct channel, probed for real every
        time (ucoooa, 2026-12-25): the first candidate that answers,
        the dial hung up as soon as it does."""
        candidates = netinfo.direct_candidates()
        found = {"channel": "disconnected", "host": None,
                 "candidates": bool(candidates)}
        for host, iface in candidates:
            if classic_mod.probe(host):
                found.update(channel="direct_hotspot" if iface == "bridge100"
                             else "direct_wifi", host=host)
                break
        log("pairing: direct check channel=%s direct=%s"
            % (found["channel"],
               ", ".join("%s %s" % (iface, netinfo.shown(host))
                         for host, iface in candidates) or "none"))
        return found

    def _pairing_check(self, part=""):
        """Setting › Pairing and loopback, entered: both pairings and
        both channels checked for real, once. The direct channel is
        probed first and lands on its own; the classic pairing then
        verifies on the backend's own current candidates. Remote and loopback run beside
        them, each result shown as it lands (ucoooa,
        2026-12-24/25); no part re-checks by itself. A task running
        keeps the device: a pairing is then unverified, never
        claimed checked. Nothing here blocks the page's other
        work."""
        if part == "loopback":
            wifi, looped = self._pairing_loopback()
            states = pairing_states(wifi, looped, False, None)
            return {"loopback": states["loopback"]}
        if part == "direct":
            # The channel alone, probed for real whether or not a
            # classic file is kept, so its capsule shows the true
            # state and lands as soon as the probe does.
            return self._direct_probe()
        if part == "remote":
            wifi, looped = self._pairing_loopback()
            record = flow.load_record()
            verify = None
            if record is not None and looped and wifi is not False and not self.busy():
                def check():
                    host, port = session_mod.endpoint()
                    control = rppairing.Control.open(host, port, record)
                    control.close()
                try:
                    _bounded(check, 12, "no answer")
                    verify = "ok"
                except rppairing.NotPaired:
                    verify = "failed"
                except Exception as e:
                    log("pairing: pair-verify did not answer: %s" % e)
            states = pairing_states(wifi, looped, record is not None, verify)
            return {"remote": states["remote"]}
        if part == "classic":
            classic, classic_present, classic_error = flow.classic_record_status()
            classic_verify = "failed" if classic_present and classic is None else None
            if classic_error:
                log("pairing: stored classic file refused: %s" % classic_error)
            if classic is not None:
                # Verified for real every time (ucoooa, 2026-12-25):
                # a session is built on the backend's own current
                # candidates and closed as soon as it has answered.
                # A channel that never answers leaves it
                # imported-but-untested, never failed; a task
                # running keeps the device.
                candidates = netinfo.direct_candidates()
                if not candidates:
                    classic_verify = "no_direct"
                elif not self.busy():
                    # Straight to a session on the backend's own
                    # candidates (ucoooa, 2026-12-25): building it
                    # dials plain twice itself, so no probe round
                    # before it. The whole check is capped at
                    # CLASSIC_VERIFY_FOR seconds, as the remote
                    # check is: past that it lands unverified, and
                    # a session that answers late is closed by the
                    # late callback, never kept. Unreachable leaves
                    # it unverified; refused by the device is failed.
                    deadline = time.monotonic() + CLASSIC_VERIFY_FOR
                    for host, _iface in candidates:
                        if self.busy():
                            break
                        left = deadline - time.monotonic()
                        if left <= 0:
                            break
                        def attempt(host=host):
                            session = classic_mod.ClassicSession(classic, host)
                            self._register_session(session)
                            try:
                                return self._note_session(session)
                            except BaseException:
                                self._close_session(session)
                                raise
                        session = None
                        try:
                            session = _bounded(attempt, left, "no answer",
                                               lambda late: self._close_session(late))
                            classic_verify = "ok"
                            break
                        except TaskError:
                            log("pairing: classic check did not answer in %ss"
                                % CLASSIC_VERIFY_FOR)
                            break
                        except Exception as e:
                            log("pairing: classic session refused: %s" % e)
                            if getattr(e, "refused", False):
                                classic_verify = "failed"
                                break
                        finally:
                            if session is not None:
                                self._close_session(session)
            states = pairing_states(True, False, False, None,
                                    classic_present, classic_verify)
            return {"classic": states["classic"],
                    "classic_error": classic_error}
        # No part asked: all of it, for anything but the page, in
        # the page's order: direct first, classic verified on the
        # backend's own candidates, remote and loopback beside them.
        answers, errors = {}, {}
        def ask(name):
            try:
                answers[name] = self.pairing_check(name)
            except BaseException as e:
                errors[name] = e
        threads = [threading.Thread(target=ask, args=(name,))
                   for name in ("remote", "loopback")]
        for t in threads:
            t.start()
        ask("direct")
        ask("classic")
        for t in threads:
            t.join()
        if errors:
            raise next(iter(errors.values()))
        wifi, looped = self._pairing_loopback()
        record = flow.load_record()
        has_classic = flow.classic_record_status()[1]
        channel = answers["direct"]["channel"]
        if channel == "disconnected" and looped:
            channel = "loopback"
        verify = "ok" if answers["remote"]["remote"] == "verified" else \
            "failed" if answers["remote"]["remote"] == "failed" else None
        classic_verify = "ok" if answers["classic"]["classic"] == "verified" else \
            "failed" if answers["classic"]["classic"] == "failed" else \
            "no_direct" if answers["classic"]["classic"] == "no_direct" else None
        return pairing_states(wifi, looped, record is not None, verify,
                              has_classic, classic_verify, channel)

    @staticmethod
    def page_task(asked):
        """Whether `asked` (a task's request) is one the page started and may
        wait for the user: a Shortcut's command and another endpoint than the
        loopback VPN's ask for Wi-Fi."""
        return bool(isinstance(asked, dict) and asked.get("action") and not asked.get("command")
                    and not session_mod.override_endpoint() and not session_mod.remote())

    def mobile_data(self, near=False):
        """Off Wi-Fi, mobile data is simply used (ucoooa, 2026-12-24: no
        question): Apple and downloads there. With a classic pairing and
        a Wi-Fi/hotspot address the device is reached direct at once, as
        iPadn does on Personal Hotspot, and nothing waits for Airplane
        Mode. Without direct, the device's step is in Airplane Mode,
        where the loopback VPN still carries it. A task that needs only
        the device (`near`: JIT, deleting) in Airplane Mode needs nothing:
        the device is reached as it is, and no internet is asked for."""
        if self.on_mobile_data is not None:
            return self.on_mobile_data
        if not near and flow.load_classic_record() and netinfo.direct_candidates():
            return False
        if netinfo.wifi_joined() is not False:
            return False
        if near and netinfo.cellular_up() is False:
            return False
        log("network: off Wi-Fi: the task goes on on mobile data")
        self.on_mobile_data = True
        return True

    def wait_for(self, kind, step, ready, note=""):
        """A wait the user acts on (`kind`: airplane_on, airplane_off, vpn; the
        page shows `step` with Check): until `ready()` (looked at every
        WAIT_POLL seconds) or the page's Check, which says True. Cancel is
        heard."""
        self.step(step)
        self.checked.clear()        # a Check tapped twice before is not this wait's
        with self.lock:
            t = self._task()
            t["wait"], t["note"] = kind, note
        try:
            while True:
                self.check_cancel()
                if ready():
                    return False
                if self.checked.wait(WAIT_POLL):
                    self.checked.clear()
                    self.check_cancel()
                    log("network: Check: %s" % kind)
                    return True
        finally:
            with self.lock:
                t = self.i["task"]
                if t:
                    t["wait"], t["note"] = "", ""

    def wait_check(self):
        """The page's Check: the wait the task is in looks at once."""
        self.checked.set()

    def online(self, need=False):
        """Before a step that needs the internet, on a task that went on off
        Wi-Fi (`need`: a JIT task off Wi-Fi that needs Apple): Airplane Mode
        off, asked for and waited for, the device's session dropped (it does
        not last it). Whether it was."""
        if not (self.on_mobile_data or need) or threading.current_thread().name != "task" or \
                not self.page_task(self.task_request):
            return False
        if netinfo.wifi_joined() is not False or netinfo.cellular_up() is not False:
            return False
        self.on_mobile_data = True
        self._close_open_sessions(owner=self._owner_page())
        forced = self.wait_for("airplane_off", WAIT_OFF,
                               lambda: netinfo.cellular_up() is True or bool(netinfo.wifi_joined()))
        log("network: Airplane Mode is off: the internet")
        if not forced:
            self.interruptible_sleep(2)     # the data connection, a moment after the radio
        return True

    def interruptible_sleep(self, secs):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            self.check_cancel()
            time.sleep(min(0.25, max(end - time.monotonic(), 0)))

    def airplane(self, again=False, loopback=False):
        """The device on mobile data (S27): Airplane Mode asked for and
        waited for (Wi-Fi joined meanwhile will do; the page's Check says it
        is on), the loopback VPN waited for (it reconnects), then reached. The
        VPN is asked for before Airplane Mode, not found missing after it,
        unless `again`: Airplane Mode went off for Apple a moment ago (the disk
        image), so the VPN is reconnecting, not missing. A Check whose device
        cannot be reached stays in the wait with a line saying so."""
        if not again and not session_mod.looped(0.6):
            self.wait_vpn()
        note = ""
        while True:
            forced = self.wait_for("airplane_on", WAIT_ON,
                                   lambda: bool(netinfo.wifi_joined()) or netinfo.cellular_up() is False, note)
            log("network: Airplane Mode is on (or Wi-Fi joined): the device's step")
            self.vpn_back()
            self.check_cancel()
            # A radio transition can reverse while the VPN reconnects.
            # Wait for the requested route instead of starting a long search.
            if not forced and netinfo.wifi_joined() is False and netinfo.cellular_up() is True:
                log("network: mobile data returned while waiting for VPN")
                continue
            try:
                return self.device(airplane=True, force=forced, loopback=loopback)
            except (TaskError, session_mod.OpenError, OSError, TimeoutError) as e:
                if not forced:
                    raise
                log("network: the device did not answer after Check: %s" % e)
                note = NOT_REACHABLE

    def vpn_back(self):
        """The loopback VPN reconnects after Airplane Mode changes: waited for
        silently, then as a wait of its own until it answers (Check asks at
        once)."""
        end = time.monotonic() + VPN_BACK
        while not session_mod.looped(0.6):
            if time.monotonic() >= end:
                break
            self.check_cancel()
            time.sleep(0.3)
        else:
            return
        log("network: the loopback VPN is not back after %d s" % VPN_BACK)
        self.wait_vpn()

    def wait_vpn(self):
        """The loopback VPN waited for as a wait of its own (the page shows it
        with Check) until it answers; Cancel is heard."""
        while not session_mod.looped(0.6):
            self.wait_for("vpn", WAIT_VPN, lambda: session_mod.looped(0.6))

    def without_vpn(self):
        """Whether an install may download and sign first and ask for the
        loopback VPN only to send (issue 131): the device and Developer
        Mode known, a page task, a pairing record kept, no Wi-Fi direct
        route (that needs no VPN and is never made to wait), and the
        loopback route saying the VPN is missing."""
        with self.lock:
            known = bool(self.i["setup"]["udid"]) and self.i["setup"]["devmode"] is not False
        if not known or not self.page_task(self.task_request) or not flow.load_record():
            return False
        if not session_mod.remote() and flow.load_classic_record() and netinfo.direct_candidates():
            return False
        if session_mod.route() != session_mod.NO_VPN:
            return False
        log("network: no loopback VPN: download and sign first, ask for it to send")
        return True

    def after_vpn(self):
        """The device once the loopback VPN is on (issue 131)."""
        self.wait_vpn()
        s = self.device()
        with self.lock:
            if self.i["setup"]["devmode"] is False:
                raise TaskError(DEVMODE_OFF)
        return s

    def device(self, wait=True, airplane=False, force=False, loopback=False):
        """A new session, every ask (ucoooa, 2026-12-25): classic
        direct first when a classic pairing file and a Wi-Fi/hotspot
        address are there, else the loopback tunnel. `loopback`
        (JIT, pairing) never uses direct. The caller owns it and
        closes it when done; a task's sessions are all closed when
        the task ends, however it ends."""
        classic = None if loopback or airplane or session_mod.override_endpoint() or session_mod.remote() else flow.load_classic_record()
        candidates = netinfo.direct_candidates() if classic else []
        if not (classic and candidates):
            self.check_route(airplane, force, loopback=True)
        pct = session_mod.searching()
        if not wait and pct is not None:
            raise TaskError(session_mod.SEARCHING % pct)
        direct_error = None
        # Every operation re-routes (no cooldown, ucoooa
        # 2026-12-24): direct first, one layer of dial retries
        # inside the session, and only then the loopback below
        # (or the failure itself).
        for host, iface in candidates:
            try:
                return self._note_session(
                    classic_mod.ClassicSession(classic, host))
            except Exception as e:
                direct_error = e
                log("device: direct failed: %s" % e)
        record = flow.load_record()
        if record is None:
            if classic and not candidates:
                raise TaskError("Join Wi-Fi or turn on Personal Hotspot for the direct connection.")
            if direct_error is not None:
                raise TaskError("The direct connection failed. Import the classic pairing file again, or pair in Setting.")
            raise TaskError("This device is not paired yet.")
        if classic and candidates:
            try:
                self.check_route(airplane, force, loopback=True)
            except TaskError:
                # The loopback is off: direct was the only route
                # and it already failed above, so it is reported
                # as itself, never as the loopback.
                raise TaskError("The direct connection failed. Import the classic pairing file again, or pair in Setting.")
        return self._note_session(self._open_session(record, wait))

    def _owner_page(self):
        """The ledger page sessions opened here belong to: the
        running task's own page, a dedicated page (JIT serving),
        else this thread's."""
        page = getattr(self._session_owner, "page", None)
        return page if page is not None else threading.get_ident()

    def _register_session(self, s, owner=None):
        """A session just opened, written in the ledger under its
        owner's page before anything else is asked of it, so no
        cleanup can miss it. Never handed out again."""
        with self.open_sessions_lock:
            self.open_sessions[s] = self._owner_page() if owner is None else owner
        return s

    def _note_session(self, s):
        """A session just opened: registered first, then what it
        says about the device is noted."""
        self._register_session(s)
        try:
            dm = services.developer_mode(s)
        except Exception:
            dm = None
        with self.lock:
            self.i["setup"]["devmode"] = dm
            if s.udid:
                self.i["setup"]["udid"] = s.udid
            name = s.properties.get("DeviceName")
            if isinstance(name, str) and name:
                self.i["setup"]["device_name"] = name
        self.facts = {k: s.properties.get(k) for k in ("ProductType", "OSVersion")}
        return s

    @staticmethod
    def _close_quietly(s):
        """A session closed, its close failing never reported as
        the caller's failure nor stopping the cleanup beside it
        (ucoooa, 2026-12-25)."""
        try:
            s.close()
        except Exception as e:
            log("device: closing a session failed: %s" % e)

    def _close_session(self, s):
        """One session closed now and its ledger record removed
        with it, as one act: closing twice is a no-op the second
        time, and the ledger never keeps a zombie record."""
        if s is None:
            return
        with self.open_sessions_lock:
            known = self.open_sessions.pop(s, None) is not None
        if known:
            self._close_quietly(s)

    def _close_open_sessions(self, kind=None, owner=None):
        """Sessions still open closed and their records cleared:
        one owner's page alone (a task's end), one kind alone (a
        pairing file gone), or the whole ledger (quitting)."""
        with self.open_sessions_lock:
            opened = [s for s, page in self.open_sessions.items()
                      if (owner is None or page is owner or page == owner)
                      and (kind is None or getattr(s, "kind", "remote") == kind)]
            for s in opened:
                del self.open_sessions[s]
        for s in opened:
            self._close_quietly(s)

    def _open_session(self, record, wait=True):
        def searching(pct):
            self.check_cancel()
            with self.lock:
                t = self.i["task"]
                if t and not t["done"]:
                    t["step"], t["progress"] = session_mod.SEARCHING % pct, pct
        where = session_mod.endpoint(searching, wait)
        elsewhere = session_mod.remote() is not None
        return _bounded(lambda: session_mod.Session(record, where, elsewhere=elsewhere), 45, session_mod.NO_ANSWER,
                        lambda late: late.close())

    def _direct_failed(self, session, error):
        """A classic session's service work failed (connection closed
        and kin): closed now; the next device() re-routes from
        scratch, direct first, then the loopback. True when it
        was the direct session."""
        if getattr(session, "kind", None) != "classic":
            return False
        log("device: direct service failed (%s)" % error)
        self._close_session(session)
        return True

    def pair(self):
        # The device takes the announcement on Wi-Fi alone (docs/pairing.md § 4): no mobile data option here.
        if not session_mod.override_endpoint() and netinfo.wifi_joined() is False:
            raise TaskError(PAIR_WIFI)
        # Pairing itself would work without the loopback VPN, but nothing after it would.
        self.step("Checking Wi-Fi and the loopback VPN")
        self.check_route(loopback=True)
        self.hide_names()
        record = self.pair_here()
        self._close_open_sessions(owner=self._owner_page())
        with self.lock:
            self.i["setup"].update(paired=True, udid=record.peer.udid, device_name=record.peer.name)
        # Prove the new record works and learn Developer Mode's state now. Just after pairing the device may not
        # take the new record at once (the owner, on a device restored from another: "paired, but" it worked
        # right after): tried three times before it says so.
        self.step("Checking the connection")
        for wait in (2, 4, None):
            try:
                self._close_session(self.device())
                return "Paired."
            except Exception as e:
                log("pair: paired, but the connection failed: %s" % e)
                if wait is None:
                    return "Paired with %s, but not connected yet. %s" % (record.peer.name, e)
            for _ in range(wait * 4):
                self.check_cancel()
                time.sleep(0.25)

    def pair_here(self, keep=None):
        """BariStore shown on the Developer Mode page of a device's Settings (this one's, or another iPhone's or iPad's
        on the same Wi-Fi) until it pairs: its record, stored by `keep`."""
        def on_event(kind, value):
            if kind == "waiting":
                with self.lock:
                    # A connection that ended took its code with it.
                    self.i["pairing_code"], self.i["pairing_waiting"] = "", True
                self.step("Waiting for Settings")
            elif kind == "suspended" and not self.i["pairing_code"]:
                self.step("iOS paused BariStore. Open Settings again.")
            elif kind == "code":
                code, attempt = value
                with self.lock:
                    self.i["pairing_code"] = code
                if keep:
                    self.step("Type the code on the other device")
                else:
                    self.step("Type the code in Settings (it shows in the Picture in Picture too)" if attempt == 1
                              else "Type the new code in Settings (it shows in the Picture in Picture too)")
            elif kind == "wrong":
                with self.lock:
                    self.i["pairing_code"] = ""
                self.step("Wrong code. Tap Pair with BariStore again: a new code comes (%d tries left)." % value)
            elif kind == "paired":
                self.step("Paired with %s" % value)

        try:
            return flow.run(on_event, self.cancelled, keep)
        except flow.Failed as e:
            raise TaskError(str(e))
        finally:
            with self.lock:
                self.i["pairing_code"], self.i["pairing_waiting"] = "", False


    # --- Apple ----------------------------------------------------------------------------------

    def apple(self, ident):
        """The session of the Apple ID `ident`: the one here while its token
        is fresh, else the saved one with a new token (one the developer
        services refused is renewed). gsa.SessionEnded when Apple refuses
        it (`run_job` asks for a sign-in then). A task that went on off
        Wi-Fi waits for the internet first (`online`)."""
        self.require_account(ident)
        self.online()
        with self.apple_lock:
            pair = self.apple_pairs.get(ident)
            if pair and pair[1].token_fresh() and not pair[1].ended:
                return pair
            if pair and pair[1].ended:
                pair[1].xcode_expiry_ms = 0
                try:
                    pair[1].save()
                except OSError:
                    pass
            try:
                pair = gsa.resume(ident)
                self.apple_pairs[ident] = pair
                return pair
            except gsa.SessionEnded as e:
                self.apple_pairs[ident] = None
                e.ident = ident     # whose sign-in ended, for run_job
                raise
            except Exception as e:
                # A network failure must not sign anyone out: the page keeps
                # the account and says what failed.
                log("apple: saved session unusable: %s" % e)
                if anisette.in_words(e):
                    raise TaskError(str(e)) from e
                raise TaskError("Couldn't check the saved sign-in (%s). Try again." % e)

    def reauthenticate(self, ident):
        """The Apple ID `ident` signed in again, its team kept."""
        known = self.require_account(ident)
        password = self.ask("password", "Apple ID password", known.account.email)
        if not password:
            raise Cancelled()
        return self.login(ident, known.account.email, password, again=True, keep_team=True)

    def add_account(self, email, password):
        """One more Apple ID beside those here. One that is here already is
        signed in again, as itself. A new one's folder is made first and
        the sign-in names it throughout; a sign-in that does not end well
        forgets that folder and leaves every other account as it was."""
        email = email.strip()
        here = next((k for k in accounts.listed() if k.account.email.lower() == email.lower()), None)
        if here:
            return self.login(here.id, email, password, again=True)
        # Its anisette identities start as a copy of an account already
        # here: Apple took those already, and a new identity is often
        # refused (accounts.new).
        known = accounts.listed()
        ident = accounts.new(known[0].id if known else "")
        try:
            return self.login(ident, email, password)
        except BaseException:
            accounts.forget(ident)
            raise

    def login(self, ident, email, password, again=False, keep_team=False):
        """Renewals prefer the existing team. Manual renewal must keep it."""
        def ask(prompt):
            # Each other way as "answer<TAB>label" (the page shows a button for each).
            return self.ask("code", "Verification code", prompt.message,
                            ["%s\t%s" % (v, label) for v, label in prompt.options])

        if keep_team:
            self.online(need=True)
        else:
            self.online()
        self.step("Signing in to Apple")
        gs, account = gsa.login(ident, email.strip(), password, ask, self.step)
        self.step("Loading your team")
        teams = portal_mod.Portal(gs, account).teams()
        if not teams:
            raise TaskError("This Apple ID has no developer team")
        kept = ""
        if again:
            known = accounts.known(ident)
            kept = known.team[0] if known else ""
        team = next((t for t in teams if t.id == kept), None)
        if keep_team and kept and team is None:
            raise TaskError("Apple did not return the current developer team. Your session was not replaced.")
        team = team or teams[0]
        if len(teams) > 1 and team.id != kept:
            labels = ["%s (%s)" % (t.name, "free" if t.free else t.kind) for t in teams]
            pick = self.ask("choice", "Team", "Which team signs your apps?", labels)
            if pick not in labels:
                raise Cancelled()
            team = teams[labels.index(pick)]
        if keep_team:
            self.check_cancel()
        self.hide_names()
        try:
            account.save()
        except OSError as e:
            log("apple: the session could not be saved: %s" % e)
            raise TaskError("Signed in, but the session could not be saved (is the device full?).")
        gsa._save_route(ident, *gs.route)
        save_team(ident, team)
        with self.lock:
            self.i["app_ids"].pop(ident, None)
            self.i["setup"]["signed_in"] = True
        with self.apple_lock:
            self.apple_pairs[ident] = (gs, account)
        return "Signed in."

    # --- store ------------------------------------------------------------------------------------

    CATALOG_AGE = 3600      # the page coming in front refreshes a catalog older than this (seconds)

    def refresh_catalog(self):
        threading.Thread(target=self.refresh_catalog_now, daemon=True, name="catalog").start()

    def refresh_old_catalog(self):
        """The page came in front: a catalog last read over an hour ago is read
        again (BariStore can run for days; M7: no other refresh at the start)."""
        with self.lock:
            old = not self.i["refreshing"] and time.time() - self.catalog_at > self.CATALOG_AGE
        if old:
            log("store: the catalog is over an hour old: refreshing it")
            self.refresh_catalog()

    def refresh_catalog_now(self):
        """Reads every source that is on again, then makes every app's icon
        ready. One refresh at a time: asked while one runs, one more runs
        after it (the list may have changed meanwhile), and this call waits
        for that one (M1)."""
        with self.lock:
            if self.i["refreshing"]:
                self.refresh_again = True
                waiting = True
            else:
                self.i["refreshing"], waiting = True, False
                self.refreshed.clear()
        if waiting:
            self.refreshed.wait(180)
            return
        try:
            while True:
                with self.lock:
                    self.refresh_again = False
                try:
                    self.show_built(store.refresh())
                    if store.offline():
                        from . import doctor
                        # Issue 60: what the network is when no source's address is found.
                        log("store: no source's address could be found: %s; DNS %s" % (
                            "; ".join("%s %s" % kv for kv in netinfo.summary()), doctor.dns()))
                except Exception as e:
                    log("store: the refresh failed: %r" % e)
                    break
                with self.lock:
                    self.catalog_at = time.time()
                    if not self.refresh_again:
                        break
                log("store: the list changed during the refresh: once more")
        finally:
            with self.lock:
                self.i["refreshing"] = False
            self.refreshed.set()
            self.read_once.set()
        if not self.busy():
            prune_files()
        self._pictures()

    def _pictures(self):
        """Pictures no app or source shows now go; every app's icon made ready."""
        from . import icons, modules
        with self.lock:
            catalog, listed = self.i["catalog"], self.i["sources"]
        keep = [a.get("icon", "") for a in catalog]
        keep += [s.get("icon", "") for s in listed]
        keep += [f["icon"] for a in catalog for f in (a.get("by_source") or {}).values() if f.get("icon")]
        keep += [u for e in install.installed() for u in (e.shown_icon(), e.icon_url)]
        keep += [a["icon"] for a in lcapps.saved_apps()]
        keep += [a["icon"] for a in modules.on_offer().values()]
        protect = installed_icons()

        def pictures():
            icons.prune(keep, protect)
            icons.prefetch(keep, icons.ICON)

        threading.Thread(target=pictures, daemon=True, name="icons").start()

    def sources_changed(self):
        """The catalog again from what each source gave last (no fetch), after
        the list changed: a source added, removed, turned off or on."""
        self.show_built(store.build())

    def show_built(self, built):
        """A catalog built, shown unless one of a newer list already is (two
        threads may build at once: a refresh ending as a source is added)."""
        if built is None:
            return
        with self.lock:
            if built.gen >= self.listed_gen:
                self.i["sources"], self.listed_gen = built.listed, built.gen
            if built.gen >= self.built_gen:
                self.index_catalog(built.catalog)
                self.i["catalog"], self.built_gen = built.catalog, built.gen
            self.i["catalog_rev"] += 1

    def refresh_sources(self):
        """Source pulled down (owner, 2026-12-23): every source again, alone."""
        self.refresh_catalog_now()
        with self.lock:
            enabled = [s for s in self.i["sources"] if not s["off"]]
            if enabled and all(s.get("error") for s in enabled):
                raise TaskError("Could not load sources.")

    def check_updates(self):
        """Apps pulled down: every source again, whether a newer BariStore
        is published, and the device's own app list reconciled (owner,
        2026-12-24: an app deleted on the Home Screen is forgotten here too,
        not only at a refresh). The device part is silent when it cannot be
        asked: no pairing, no loopback, no Wi-Fi or a task running."""
        # The sources failing never skips the rest (ucoooa, 2026-12-27):
        # BariStore's own update and the device's list are still checked,
        # then the sources' failure is said.
        failed = None
        try:
            self.refresh_sources()
        except TaskError as e:
            failed = e
        self.check_self_update()
        self.reconcile_device_apps()
        if failed:
            raise failed

    def reconcile_device_apps(self):
        if self.busy() or (flow.load_record() is None and flow.load_classic_record() is None):
            return
        direct = flow.load_classic_record() and netinfo.direct_candidates()
        if not direct:
            if not (session_mod.override_endpoint() or session_mod.looped(0.6)):
                return
            if netinfo.wifi_joined() is False:
                return
        try:
            _bounded(self.load_device_apps, 20, "no answer")
        except Exception as e:
            log("apps: pull-down reconcile skipped: %s" % e)

    def _version(self, key, index):
        with self.lock:
            if isinstance(key, str) and key.startswith("module:"):
                from . import modules
                a = modules.offered(key)
            else:
                a = next((a for a in self.i["catalog"] if a["key"] == key), None)
            if a is None:
                raise TaskError("This app is no longer in the store.")
            if not 0 <= index < len(a["versions"]):
                raise TaskError("This version is no longer offered.")
            return a, dict(a["versions"][index])

    def selected(self, key, index, expected):
        app, v = self._version(key, index)
        if expected is not None and (not expected or store.offer_id(key, v) != expected):
            raise TaskError("This version is no longer offered.")
        return app, v

    def ipa_info(self, key, index, expected=None):
        """For the install sheet's App ID choice: how many extensions a store
        app has, and how many of them Remove extensions takes out."""
        _, v = self.selected(key, index, expected)
        if v.get("account"):
            raise TaskError("Sign in to download this app.")
        if v.get("copy"):
            return {"extensions": 0, "removable": 0}       # a LiveContainer copy has none
        extensions, removable = bundle.extension_counts(store.ipa_names(v))
        return {"extensions": extensions, "removable": removable}

    def set_endpoint(self, address):
        """Setting › Pairing and loopback › Remote endpoint: kept once the device is
        reached through it (before pairing: its pairing service); "" goes back to
        the loopback VPN."""
        address = address.strip()
        if address:
            try:
                host, port = session_mod.remote_address(address)
            except ValueError:
                raise TaskError("Enter an IPv4 address or a name, such as 100.64.0.5 or 100.64.0.5:49152.")
            if self.busy():
                raise TaskError("BariStore is busy with another task: try again once it ends.")
            try:
                _bounded(lambda: session_mod.try_remote(host, port, flow.load_record()), 45, session_mod.NO_ENDPOINT)
            except session_mod.OpenError as e:
                raise TaskError(str(e))
            log("device: a remote endpoint in place of the loopback VPN")
        self._close_open_sessions()
        state.save_settings({"endpoint": address})
        return "The remote endpoint is connected." if address else ""

    def set_anisette(self, url):
        """Setting › Anisette server: "" for automatic, else one of
        BariStore's servers or one the user added, which must answer as an
        anisette v3 server (asked first)."""
        url = url.strip().rstrip("/")
        if not url:
            state.save_settings({"anisette": ""})
            return "Automatic"
        if url not in anisette.servers() and url not in anisette.added():
            raise TaskError("Add the server first.")
        return self._choose_anisette(url)

    def add_anisette(self, url):
        """Setting › Anisette server › Add: a server of the user's own (http://
        too, after the page's warning), checked, kept in the list and chosen."""
        url = url.strip().rstrip("/")
        host = url.removeprefix("https://") if url.startswith("https://") else \
            url.removeprefix("http://") if url.startswith("http://") else ""
        if not host or any(c.isspace() for c in host):
            raise TaskError("Enter the server's address, starting with https://")
        message = self._choose_anisette(url)
        listed = anisette.added()
        if url not in anisette.servers() and url not in listed:
            state.save_settings({"anisette_servers": listed + [url]})
        return message

    def remove_anisette(self, url):
        state.save_settings({"anisette_servers": [s for s in anisette.added() if s != url]})
        if anisette.chosen() == url:
            state.save_settings({"anisette": ""})

    def _choose_anisette(self, url):
        try:
            info = anisette.advertised(gsa.http_client(), url)
        except RuntimeError as e:
            log("anisette: %s could not be chosen: %s" % (url, e))
            raise TaskError(("%s did not answer. Try again." if isinstance(e, anisette.Unanswered)
                             else "%s cannot be used as an anisette server.") % url)
        state.save_settings({"anisette": url})
        log("anisette: chosen %s (%s)" % (url, info["client_info"]))
        return "Saved."

    def add_source(self, url):
        """A source added once it was read (M2, E9): its name."""
        try:
            s = store.add(url)
        except store.SourceError as e:
            raise TaskError(str(e))
        self.sources_changed()
        return s["name"]

    def remove_source(self, url):
        store.remove(url)
        self.sources_changed()

    def source_off(self, url, off):
        """A source turned off (kept, not read, its apps not shown) or on
        again (read at once)."""
        read = None
        if not off and store.kept(url) is None:
            try:
                read = store.read_source(url)
            except store.SourceError as e:
                raise TaskError(str(e)) from e
        try:
            store.set_off(url, off, read)
        except store.SourceError as e:
            raise TaskError(str(e))
        self.sources_changed()

    def order_sources(self, urls):
        store.order(urls)
        listed, gen = store.current()
        with self.lock:
            if gen >= self.listed_gen:
                self.i["sources"], self.listed_gen = listed, gen
                self.i["catalog_rev"] += 1

    IMPORT_MOST = 500

    def import_sources(self, urls):
        """Sources > Import (E22, the owner's S13): each address read and
        added, eight at a time, those that cannot be read left out. The
        task's answer: how many were added, already there, could not be read;
        each that could not, and why, for the page (`imported`)."""
        urls = list(dict.fromkeys(u.strip() for u in urls if isinstance(u, str) and u.strip()))
        if not urls:
            raise TaskError("No source addresses to import.")
        if len(urls) > self.IMPORT_MOST:
            raise TaskError("Up to %d sources can be imported at a time." % self.IMPORT_MOST)
        added, already, failed = [], [], []
        known = {store.address(u) for s in store.sources() for u in [s["url"]] + s["also"]}
        c = store.client()

        def one(url):
            if self.cancelled.is_set():
                return None
            if not url.startswith("https://") or any(ch.isspace() for ch in url):
                return "The address must start with https://"
            if store.address(url) in known:
                return False
            try:
                return store.read_source(url, c)
            except store.SourceError as e:
                return str(e)

        self.step("Adding sources: 0 of %d" % len(urls))
        with ThreadPoolExecutor(8) as pool:
            for start in range(0, len(urls), 24):
                group = urls[start:start + 24]
                reads = []
                for url, result in zip(group, pool.map(one, group)):
                    if result is False:
                        already.append({"url": url})
                    elif isinstance(result, str):
                        failed.append({"url": url, "why": result})
                    elif result is not None:
                        reads.append(result)
                try:
                    names, dup = store.import_batch(reads)
                    added.extend(names)
                    already.extend(dup)
                except store.SourceError as e:
                    failed.extend({"url": r["url"], "why": str(e)} for r in reads)
                if self.cancelled.is_set():
                    break
                n = start + len(group)
                self.progress("Adding sources: %d of %d" % (n, len(urls)), n * 100 / len(urls))
        self.sources_changed()
        with self.lock:
            self.i["imported"] = {"added": added, "already": [x["url"] for x in already], "failed": failed,
                                  "at": time.time()}
            self.i["catalog_rev"] += 1
        log("store: imported %d of %d sources (%d there, %d not read)" % (len(added), len(urls), len(already),
                                                                         len(failed)))
        if self.cancelled.is_set():
            raise Cancelled("Cancelled. %s" % self.import_summary(added))
        return self.import_summary(added)

    @staticmethod
    def import_summary(added):
        return "Added %d sources." % len(added)

    # --- links (links.py) ----------------------------------------------------------------------------

    def open_link(self, link, window=""):
        """A link to show on the page of `window` (an iPad's other window; ""
        BariStore's own), made ready in the background: a source read (and
        named as it names itself), an app found, a certificate's files
        downloaded and checked (E5, E9, E10, E13). Its id."""
        with self.lock:
            self.link_seq += 1
            link = {"id": self.link_seq, "window": window, "kind": link.get("kind", ""),
                    "parts": list(link.get("parts", [])), "error": link.get("error", ""), "step": "reading"}
            self.i["link"] = link
        log("links: %s %s%s" % (link["kind"] or "a broken link", "" if link["kind"] in ("action", "module") else " ".join(link["parts"])[:300],
                                " (window %s)" % window if window else ""))
        threading.Thread(target=self._ready_link, args=(link["id"],), daemon=True, name="link").start()
        return link["id"]

    def _ready_link(self, n):
        with self.lock:
            link = dict(self.i["link"]) if self.i["link"] and self.i["link"]["id"] == n else None
        if link is None:
            return
        try:
            got = {} if link["error"] else self._resolve_link(link)
        except (TaskError, store.SourceError, links.LinkError) as e:
            got = {"error": str(e)}
        except Exception:
            log("links: %s:\n%s" % (link["kind"], traceback.format_exc()))
            got = {"error": "BariStore ran into an error."}
        with self.lock:
            if self.i["link"] and self.i["link"]["id"] == n:
                self.i["link"] = dict(self.i["link"], step="ready", **got)
        log("links: %s ready%s" % (link["kind"], ": " + got["error"] if got.get("error") else ""))

    def _catalog_app(self, bundle_id, source_url="", name=""):
        """The catalog's entry and version a link to `bundle_id` opens (with
        `source_url`, among that source's; with `name`, that app's). Apps
        that share the identifier (LiveContainer and LiveContainer +
        SideStore, Nuvio and Nuvio Enhanced) or sources that list it are not
        guessed between (owner): `choices` names each app with its source,
        the shortest name first, then the user's order of sources. Waits for
        the sources once when it is not there yet (E5)."""
        for attempt in (0, 1):
            with self.lock:
                order = {s["url"]: k for k, s in enumerate(self.i["sources"])}
                names = {s["url"]: s["name"] for s in self.i["sources"]}
                found = []
                for a in self.i["catalog"]:
                    if a.get("bundle_id") != bundle_id:
                        continue
                    for k, v in enumerate(a["versions"]):
                        app = v.get("app_name") or a["name"]
                        if (not source_url or v.get("source_url") == source_url) and (not name or app == name):
                            found.append((len(app), order.get(v.get("source_url"), len(order)), k, app, a["key"],
                                          v.get("source_url", ""), store.offer_id(a["key"], v)))
                waiting = not found and (self.i["refreshing"] or not self.read_once.is_set())
            if found or attempt or not waiting:
                break
            self.read_once.wait(120)
            self.refreshed.wait(120)
        if not found:
            return None
        choices, seen = [], set()
        for _, _, index, app, key, url, token in sorted(found):
            if (app, url) not in seen:          # one row for each app of each source (its first version)
                seen.add((app, url))
                choices.append({"key": key, "app": app, "version": index, "source": names.get(url, url), "offer": token})
        got = {k: choices[0][k] for k in ("key", "app", "version", "offer")}
        return dict(got, choices=choices) if len(choices) > 1 else got

    def _resolve_link(self, link):
        kind, parts = link["kind"], link["parts"]
        if kind in ("module", "action"):
            return {"steps": links.steps(kind, parts)}
        if kind == "app":
            got = self._catalog_app(parts[0])
            if got is None:
                raise TaskError("None of your sources has this app: %s." % parts[0])
            return got
        if kind == "ipa":
            return {"url": parts[0]}
        if kind in ("jit", "lcjit"):
            # A Home Screen icon (home.py): no question, tapping it is the ask; the page starts the JIT task.
            if kind == "lcjit":
                a = saved_lc_app(parts[0])
                if a is None:
                    raise TaskError("LiveContainer does not have %s, or hides or locks it." % parts[0])
                return {"bundle_id": a["bundle_id"], "name": a["name"]}
            e = installed_app(parts[0])
            if e is None:
                raise TaskError("BariStore did not install %s." % parts[0])
            return {"bundle_id": e.bundle_id, "name": e.name}
        if kind == "certificate":
            return self._link_certificate(parts[0], parts[1])
        url = parts[0]
        have = store.listed_as(store.sources(), url)
        if have is not None:
            if kind == "source":
                return {"have": have["url"], "name": have["name"]}
            got = self._catalog_app(parts[1], have["url"])
            if got is None:
                raise TaskError("%s does not offer this app: %s." % (have["name"], parts[1]))
            return dict(got, have=have["url"], name=have["name"])
        try:
            read = store.read_source(url)
        except store.SourceError as e:
            raise TaskError("The source could not be read. %s" % e)
        same = next((s for s in store.sources() if read["identifier"] and s["identifier"] == read["identifier"]), None)
        if same is not None:
            return self._resolve_link(dict(link, parts=[same["url"]] + parts[1:]))
        got = {"name": read["name"], "apps": len(read["apps"]), "url": url}
        if kind == "sourceapp":
            kept = {}
            for a in read["apps"]:
                kept.setdefault(a["key"], a)        # as the catalog keeps them: the first of a key
            apps = sorted({(len(a["name"]), a["name"]) for a in kept.values() if a.get("bundle_id") == parts[1]})
            if not apps:
                raise TaskError("%s does not offer this app: %s." % (read["name"], parts[1]))
            got["app"] = apps[0][1]
            if len(apps) > 1:
                got["names"] = [n for _, n in apps]       # the question asks which opens (owner)
        with self.lock:
            if self.i["link"] and self.i["link"]["id"] == link["id"]:
                self.i["link"]["read"] = read        # added from it, not read twice
        return got

    LINK_FILE_MOST = 1 << 20

    def _link_certificate(self, p12_url, profile_url):
        """A certificate's two files, downloaded and checked before any
        password is asked (E10): a .p12 and a provisioning profile."""
        def fetch(url, failed, too_big):
            try:
                r = store.get(store.client(), url, "*/*")
                if not r.ok:
                    r.close()
                    raise TaskError("%s It answered HTTP %d." % (failed, r.status))
                parts, size = [], 0
                while size <= self.LINK_FILE_MOST:
                    piece = r.chunk()
                    if not piece:
                        return b"".join(parts)
                    parts.append(piece)
                    size += len(piece)
                r.close()
            except http.HttpError as e:
                log("links: %s: %s" % (url, e))
                raise TaskError("%s %s" % (failed, store.why(e)))
            raise TaskError(too_big)

        p12_data = fetch(p12_url, "The certificate could not be downloaded.",
                         "The certificate's file is too big to be a .p12.")
        if not p12.is_p12(p12_data):
            raise TaskError("The certificate's file is not a .p12.")
        profile = fetch(profile_url, "The profile could not be downloaded.",
                        "The profile's file is too big to be a provisioning profile.")
        try:
            plist = bundle.profile_plist(profile)
        except bundle.BundleError:
            plist = None
        if not plist or not isinstance(plist.get("TeamIdentifier"), list):
            raise TaskError("The profile's file is not a provisioning profile.")
        team = plist.get("TeamName") if isinstance(plist.get("TeamName"), str) else ""

        def name(url):
            return urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])[:80]
        return {"p12": base64.b64encode(p12_data).decode(), "profile": base64.b64encode(profile).decode(),
                "team": team, "p12_name": name(p12_url), "profile_name": name(profile_url)}

    def link_add(self, n, app=""):
        """A link's source added, as it was read for the question (E9): its
        name, and the app a source + app link opens in it (`app`: the one
        chosen of those that share the identifier)."""
        with self.lock:
            link = self.i["link"] if self.i["link"] and self.i["link"]["id"] == n else None
            read = link.get("read") if link else None
        if link is None or link["kind"] not in ("source", "sourceapp") or link.get("step") != "ready":
            raise TaskError("This link is no longer open.")
        try:
            s = store.add(link["parts"][0], read=read)
        except store.SourceError as e:
            raise TaskError(str(e))
        self.sources_changed()
        got = self._catalog_app(link["parts"][1], s["url"], app) if link["kind"] == "sourceapp" else None
        got = {k: got[k] for k in ("key", "app", "version", "offer")} if got else {}
        return {"ok": True, "message": s["name"], "url": s["url"], **got}

    def link_done(self, n):
        with self.lock:
            if self.i["link"] and self.i["link"]["id"] == n:
                self.i["link"] = None

    def team(self, ident):
        """The team of the Apple ID `ident`, as its folder keeps it."""
        known = self.require_account(ident)
        lines = known.team
        return portal_mod.Team(lines[0], lines[1] if len(lines) > 1 else "", "",
                               lines[2] == "free" if len(lines) > 2 else None)

    def team_checked(self, ident, apple):
        """The team of `ident`, with whether it is a free one: asked from
        Apple once for a sign-in from before BariStore kept it (free when
        Apple does not say)."""
        team = self.team(ident)
        if team.free is not None:
            return team
        try:
            teams = portal_mod.Portal(apple[0], apple[1]).teams()
            found = next((t for t in teams if t.id == team.id), None)
            team.free = found.free if found else True
            save_team(ident, team)
            log("apple: the team is %s" % ("a free one" if team.free else "a paid one"))
        except (portal_mod.HeadersUnavailable, portal_mod.SessionEnded):
            raise
        except portal_mod.PortalError as e:
            log("apple: whether the team is free is unknown (%s)" % e)
        return team

    def job(self, signer="", account="", other=None, session=None, download=False):
        """The start of an install, update or refresh: the device (with
        Developer Mode on) and what signs: the added certificate whose
        serial `signer` is, or the Apple ID `account` picked for it
        ("apple"; accounts are equals, so an Apple ID install always
        names its account). With neither named there is no signer to
        guess at, and it is said so. `other`: one of a module's
        devices, and its open `session`."""
        ident = self.install_account(signer, account)
        if other is not None:
            if signer == "none":
                return Job(session, None, portal_mod.Team("", "", "", False), session.udid, other.name, other=other)
            if ident:
                self.step("Checking your Apple ID")
                apple = self.apple(ident)
                return Job(session, apple, self.team_checked(ident, apple), session.udid, other.name,
                           other=other, ident=ident)
            ent = next((c for c in certificates.load_all() if c.serial == signer), None) if signer else None
            if ent is None:
                raise TaskError("That certificate is no longer in BariStore." if signer
                                else certificates.NO_SIGNER)
            if other.tv:
                try:
                    ent = ent.for_tv(session.udid)
                except certificates.CertificateError as e:
                    raise TaskError(str(e))
            return Job(session, None, portal_mod.Team(ent.team, ent.team_name, "certificate", False), session.udid,
                       other.name, ent, other=other)
        self.step("Connecting")
        # A module's app that is installed as it is signed ("none") needs the device alone.
        # Off Wi-Fi on mobile data (S27): the device only at its step, in Airplane Mode. Without the
        # loopback VPN, an install (`download`) downloads and signs first (issue 131); the named
        # account or certificate signs either way, nothing is guessed.
        cellular = self.mobile_data()
        vpn = download and not cellular and self.without_vpn()
        s = None if cellular or vpn else self.device()
        reach = None if s else self.after_vpn if vpn else self.airplane
        with self.lock:
            if self.i["setup"]["devmode"] is False:
                raise TaskError(DEVMODE_OFF)
        if signer == "none":
            udid, name = self.device_ids(s)
            return Job(s, None, portal_mod.Team("", "", "", False), udid, name or "iOS device", reach=reach, vpn=vpn)
        if not ident:
            ent = next((c for c in certificates.load_all() if c.serial == signer), None) if signer else None
            if ent is not None:
                return self.certificate_job(s, ent, reach, vpn)
            raise TaskError("That certificate is no longer in BariStore." if signer
                            else certificates.NO_SIGNER)
        self.step("Checking your Apple ID")
        apple = self.apple(ident)
        team = self.team_checked(ident, apple)
        udid, name = self.device_ids(s)
        if not udid:
            raise TaskError("This device's UDID is unknown. Pair again (Setting › Pairing).")
        return Job(s, apple, team, udid, name or "iOS device", reach=reach, ident=ident, vpn=vpn)

    def device_ids(self, s):
        """The device's (UDID, name): the live session `s`'s, else what was kept."""
        with self.lock:
            return (s.udid if s else "") or self.i["setup"]["udid"], self.i["setup"]["device_name"]

    def signed_in(self):
        """Whether any Apple ID is signed in here."""
        return bool(accounts.listed())

    def signer_of(self, entry):
        """What signs an installed app again (install.signer): its own
        signer alone, never another in its place."""
        return install.signer(entry)

    def jobs(self, download=False):
        """A job for each signer a task meets, made once."""
        made = {}

        def of(entry):
            # An update or signing again answers to the signer that signed
            # the app alone, as a refresh does (ucoooa, 2026-12-27): signed
            # out, another account, a deleted or expired certificate is
            # said at once, never another signer in its place.
            why = self.refresh_check([entry]).get(entry.bundle_id)
            if why:
                raise TaskError(why)
            signer = self.signer_of(entry)
            account = self.account_of(entry) if signer == "apple" else ""
            key = signer, account
            if key not in made:
                made[key] = self.job(signer, account, download=download)
            return made[key]
        return of, made

    def certificate_job(self, s, ent, reach=None, vpn=False):
        udid, name = self.device_ids(s)
        return Job(s, None, portal_mod.Team(ent.team, ent.team_name, "certificate", False), udid, name or "iOS device",
                   ent, reach, vpn=vpn)

    def downloading(self):
        """A download's progress, as the task sheet shows it."""
        def show(done, total):
            known = total and total >= done
            pct = done * 100 // total if known else None
            def mb(n):
                return ("%.2f" % (n / 1000000)).rstrip("0").rstrip(".")
            text = "Downloading %s of %s MB" % (mb(done), mb(total)) if known else "Downloaded %s MB" % mb(done)
            self.progress(text, pct)
        return show

    def fetch(self, v):
        """A version's IPA downloaded (the internet first: `online`)."""
        self.online()
        return store.download(v, self.downloading())

    def asker(self):
        """Questions from install.py, shown as the page's choice sheet."""
        return lambda title, message, options: self.ask("choice", title, message, options)

    @staticmethod
    def portal(job):
        return portal_mod.Portal(job.apple[0], job.apple[1], bool(job.other and job.other.tv))

    def ensure_shared(self, job):
        """What Apple says once for every app of the task (install.Shared)."""
        if job.shared[0] is None:
            try:
                job.shared[0] = install.shared(self.portal(job), job.team.id, job.udid,
                                               job.device_name, job.device_ids(self.i["device_apps"]), self.asker())
            except Exception as e:
                # Only the device branch failing means the direct session
                # is dead. An Apple/network failure (the 5G side, on
                # Personal Hotspot) must not drop the session and redo
                # the whole batch of Apple requests a second time.
                if job.other or not isinstance(e, install.DeviceAppsError) or \
                        not self._direct_failed(job._session, e):
                    raise
                job._session = self.device()
                job.shared[0] = install.shared(self.portal(job), job.team.id, job.udid,
                                               job.device_name, job.device_ids(self.i["device_apps"]), self.asker())
            # What the install verified: LiveContainer's certificate right after needs no Apple (`signing_cert`).
            if job.certificate is None and not job.other:
                self.cert_kept = (job.team.id, job.shared[0].cert)

    def install_version(self, key, index, opts, signer="", expected=None, review=None, account=""):
        from . import modules
        account = self.install_account(signer, account)
        entry, v = self.selected(key, index, expected)
        if v.get("platform") == "tv":
            raise TaskError(install.FOR_TV)
        origin = entry["key"] if entry.get("module") else ""
        plan = modules.approved(self.modules, review, entry["bundle_id"], origin)
        v = modules.release_of(plan, v)
        job = self.job("none" if plan and plan["changes"].get("keep_signature") else signer, account, download=True)
        started = time.monotonic()
        if entry.get("module") and v.get("account"):
            self.online()
            ipa_path = modules.private_download(self, key, v)
        else:
            ipa_path = self.fetch(v)
        self.selected(key, index, expected)
        log("install: downloaded in %.1f s" % (time.monotonic() - started))
        if entry.get("module") or plan:
            # Modules know the app by its identifier: the one its source names must be the one that came.
            original = bundle.peek(ipa_path).id
            if not v.get("copy") and not modules.same(original, entry["bundle_id"]):
                raise TaskError("The IPA is another app: %s." % original)
        e = Installed(original_id=entry["bundle_id"], name=v.get("app_name") or entry["name"], version=v["version"],
                      source_url="" if entry.get("module") and v.get("sha256") else v["url"],
                      ipa_path=ipa_path, icon_url=entry["icon"], store_key=entry["key"], origin=v["source_url"],
                      channel=v["channel"], version_date=v.get("date", ""))
        opts = opts.but(copy=v.get("copy") or "")
        opts = self.with_modules(plan, e, opts)
        done = self.sign_and_install(job, e.ipa_path, opts, e)
        return done + self.finish(job)

    def with_modules(self, plan, entry, opts):
        """What the modules of `plan` change of the app `entry` is about to be: its IPA is the changed one from here.
        Returns the options it is signed with."""
        from . import modules
        if not plan:
            entry.modules = {}
            return opts
        came = entry.ipa_path
        entry.ipa_path, opts = modules.process(self, plan, came, opts)
        entry.modules = modules.remembered(plan, entry.ipa_path != came)
        return opts

    def _received(self, path):
        if os.path.dirname(os.path.abspath(path)) != os.path.abspath(state.path("ipas")):
            raise TaskError("That file is not one BariStore received.")

    def fetch_ipa(self, url):
        """Add IPA from an address (feature 8, a link's `ipa`): downloaded
        into ipas/ as the page's upload is, a piece at a time, Cancel heard
        between pieces; then the app inside is read for its page, which shows
        it before anything is installed."""
        from . import icons
        self.online()
        self.step("Downloading the IPA")
        d = state.path("ipas")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "added-%s.ipa" % os.urandom(6).hex())
        show, done = self.downloading(), 0
        try:
            try:
                r = store.get(store.client(url), url, "*/*")
                if not r.ok:
                    r.close()
                    raise TaskError("It answered HTTP %d." % r.status)
                total = r.content_length() or 0
                with open(path, "wb", buffering=1 << 20) as f:
                    while True:
                        if self.cancelled.is_set():
                            r.close()
                            raise Cancelled()
                        piece = r.chunk()
                        if not piece:
                            break
                        try:
                            f.write(piece)
                        except OSError:
                            r.close()
                            raise TaskError("Cannot save the file (is the device full?).")
                        done += len(piece)
                        show(done, total)
            except http.HttpError as e:
                log("add ipa: %s: %s" % (url, e))
                raise TaskError(store.why(e))
            if total and done != total:
                raise TaskError("The download broke off (%d of %d MB)." % (done // 1000000, total // 1000000))
            info = bundle.peek(path)
        except BaseException:
            try:
                os.remove(path)
            except OSError:
                pass
            raise
        log("add ipa: %s %s from %s (%d MB)" % (info.id, info.version, url, done // 1000000))
        with self.lock:
            n = (self.i["added"] or {}).get("id", 0) + 1
            self.i["added"] = {"id": n, "path": path, "url": url, "name": info.name, "bundle_id": info.id,
                               "version": info.version, "size": done, "icon_url": icons.ipa_icon_url(path),
                               "info": {"extensions": info.extensions, "removable": info.removable}}
        return "%s %s" % (info.name, info.version)

    def install_local(self, path, opts, signer="", url="", review=None, account=""):
        """Installs an IPA the user picked (sent by the page into ipas/), or
        downloaded from `url` (kept: a refresh after its file was cleared
        downloads it again)."""
        from . import icons
        account = self.install_account(signer, account)
        self._received(path)
        from . import modules
        info = bundle.peek(path)
        plan = modules.approved(self.modules, review, info.id)
        job = self.job("none" if plan and plan["changes"].get("keep_signature") else signer, account, download=True)
        e = Installed(original_id=info.id, name=info.name, version=info.version, ipa_path=path,
                      icon_url=icons.ipa_icon_url(path), source_url=url)
        opts = self.with_modules(plan, e, opts)
        done = self.sign_and_install(job, e.ipa_path, opts, e)
        return done + self.finish(job)

    def sign_and_install(self, job, ipa, opts, entry, later=False):
        """Signs and installs `ipa` as `entry`. When iOS refuses an app whose
        extensions were signed with its profile (Use main profile), the user
        picks another way (`main_profile_refused`), and the next try keeps
        the App ID and the identifiers the refused one had. `later`: signed
        only, its Ready for install_ready (on mobile data, S27). A new app
        whose identifier an app installed by another tool already has is
        installed over it (owner, 2026-12-25): same team, iOS replaces it
        and keeps its data, and BariStore records it as its own; another
        team, iOS refuses and `taken_refused` says so."""
        new = not entry.bundle_id
        if later:
            return self.held(self._prepare(job, ipa, opts, entry, new))
        try:
            return self._put(job, self._prepare(job, ipa, opts, entry, new))
        except services.ServiceError as e:
            full_refused(e)
            staged_refused(e, entry.name)
            self.taken_refused(job, e, opts, entry, new)
            # Its App IDs and profiles again, from Apple: Airplane Mode keeps it from there.
            other = None if job.cellular else self.main_profile_refused(job, e, opts, entry)
            if other is None:
                raise
            return self._put(job, self._prepare(job, ipa, other, entry, new))

    def install_ready(self, job, ready):
        """The install of an app signed earlier (sign_and_install `later`)."""
        try:
            return self._put(job, ready)
        except services.ServiceError as e:
            full_refused(e)
            staged_refused(e, ready.entry.name)
            self.taken_refused(job, e, ready.opts, ready.entry, ready.new)
            raise

    def taken_refused(self, job, error, opts, entry, new):
        """iOS refused an app under an identifier another app on the device
        already has, signed by another team: said so, with the way out
        (type another in Change Bundle ID); no identifier is made up. Either
        signing: `entry.bundle_id` is the identifier it was signed under
        (a certificate's as typed, an Apple ID's with the team appended),
        set by `_prepare` before the device is asked."""
        if new and not opts.copy and not opts.keep_signature \
                and "applicationidentifier" in str(error).lower().replace(" ", "").replace("-", ""):
            raise TaskError("%s is already on this device under the Bundle ID %s, signed by another team: "
                            "iOS does not let another copy take its place. Type another in Change Bundle ID."
                            % (entry.name, entry.bundle_id or entry.original_id))

    def main_profile_refused(self, job, error, opts, entry):
        """How to install an app iOS refused with its extensions on its
        profile, for what that can cause (their signature, entitlements,
        identifiers or profile): an App ID for each extension, or without
        them; None: the refusal stands (Cancel, no page to ask on, or a
        refusal of another kind)."""
        why = str(error)
        extensions = [i for i in entry.ids.values() if i != entry.bundle_id]
        if job.certificate is not None or not opts.main_profile or not extensions or \
                not why.startswith("install failed:") or \
                not any(w in why.lower() for w in SIGNING_WORDS):
            return None
        log("install: iOS refused %s with its extensions on the main profile: %s" % (entry.name, why))
        sh = job.shared[0]
        more = sum(1 for i in extensions if not any(a.identifier == i for a in (sh.app_ids if sh else [])))
        each = "An App ID for each extension (%d more)" % more if more else "An App ID for each extension"
        without = "Install without extensions"
        options = [each] + ([] if opts.remove_extensions else [without]) + ["Cancel"]
        pick = self.ask("choice", "Main profile refused",
                        "iOS refused %s with its extensions on the main profile." % entry.name, options)
        if pick == each:
            return opts.but(main_profile=False)
        if pick == without:
            return opts.but(remove_extensions=True, main_profile=False)
        return None

    def _authorize_handoff(self, entry):
        def approve(kind, bid, serial):
            title = "Send the pairing file?" if kind == "pairing" else "Send the signing key and certificate?"
            if self.ask("choice", title, "%s (%s)" % (entry.name, bid), ["Share", "Cancel"]) != "Share":
                raise Cancelled()
        return approve

    def _prepare(self, job, ipa, opts, entry, new):
        """Everything before the device: App IDs, profiles, the signing."""
        if opts.effects:
            from . import modules
            came = ipa
            ipa, opts = modules.settle(ipa, opts, bundle.peek(ipa).id)
            entry.ipa_path = ipa
            if ipa != came:
                entry.modules = {"changed": True}
        facts = job.session.properties if job.other else self.facts or {"OSVersion": ashell.ios_version()}
        install.fits(ipa, facts, bool(job.other and job.other.tv))
        previous = (entry.bundle_id, dict(entry.ids)) if entry.bundle_id else None
        moved = None
        if previous and entry.team != job.team.id and (entry.team or job.certificate is not None):
            # Signed by another team (an Apple ID's, or a certificate's): iOS refuses an app under the same
            # identifier with another application-identifier, so it is installed anew beside that copy.
            moved, previous = entry.bundle_id, None
        authorize = self._authorize_handoff(entry)
        if opts.keep_signature:
            self.step("Checking the app")
            prepared = install.as_signed(ipa, job.udid)
        elif job.certificate is not None:
            if opts.increased_memory and job.certificate.entitlements.get(install.INCREASED_MEMORY) is not True:
                raise TaskError("This profile does not allow Increased Memory Limit.")
            with libraries.in_app(ipa, opts.libraries) as whole:
                prepared = certificates.prepare_and_sign(job.certificate, whole, opts, previous, self.step, self.progress)
        else:
            ctx = install.Context(job.apple[0], job.apple[1], job.team, job.udid, job.device_name,
                                  job.device_ids(self.i["device_apps"]), self.asker(), previous,
                                  bool(job.other and job.other.tv))
            ctx.authorize = authorize
            with libraries.in_app(ipa, opts.libraries) as whole:
                prepared = install.prepare_and_sign(ctx, job.shared, whole, opts, self.step, self.progress)
        if install.reads_pairing_file(prepared.kind) and flow.load_record() and not job.other:
            authorize("pairing", prepared.main_id, prepared.cert_serial)
        if not entry.version:
            entry.version = prepared.version
        got = bundle.peek(ipa)
        entry.ipa_version, entry.ipa_build, entry.ipa_id = got.version, got.build, got.id
        entry.bundle_id, entry.kind, entry.cert_serial = prepared.main_id, prepared.kind, prepared.cert_serial
        entry.ids, entry.increased_memory = prepared.ids, prepared.increased_memory
        entry.profile_groups = getattr(prepared, "profile_groups", {})
        entry.jit_requests, entry.jit_read = prepared.requests, True
        if opts.rename:
            entry.name = opts.rename
        entry.team, entry.expires, entry.custom_icon, entry.options = job.team.id, prepared.expires, opts.icon, opts
        entry.signed_by_id = job.certificate is None and not opts.keep_signature
        entry.lc_scheme = install.takes_certificate(prepared.kind) and not opts.keep_signature
        return Ready(entry, prepared, opts, new, moved)

    def held(self, ready):
        """A Ready kept while others are signed: its signed IPA in a file of
        its own (the next signing writes signed.ipa again)."""
        path = install.signed_path()[:-len(".ipa")] + "-%s.ipa" % os.urandom(4).hex()
        os.replace(ready.prepared.path, path)
        ready.prepared.path = path
        return ready

    def _put(self, job, ready):
        """The app signed (`ready`) sent to the device and installed."""
        entry, prepared, opts, new, moved = ready.entry, ready.prepared, ready.opts, ready.new, ready.moved
        started = time.monotonic()

        submitted = False
        finished = threading.Event()

        def watch_radio():
            # Keep receiving installation_proxy replies even if iOS needs
            # connectivity to finish and sends no further progress.
            while not finished.is_set():
                online = netinfo.cellular_up() is True or bool(netinfo.wifi_joined())
                with self.lock:
                    if finished.is_set():
                        return
                    self._task()["note"] = "" if online else WAIT_OFF
                if online or finished.wait(WAIT_POLL):
                    return

        def end_prompt():
            with self.lock:
                finished.set()
                self._task()["note"] = ""

        def status(stage, pct):
            nonlocal submitted
            # The first Installing callback follows the Install command.
            # Switching at Sending 100% would interrupt the service open.
            if job.cellular and stage == "Installing" and not submitted:
                submitted = True
                try:
                    threading.Thread(target=watch_radio, daemon=True, name="install-radio").start()
                except RuntimeError:
                    with self.lock:
                        self._task()["note"] = WAIT_OFF
            if stage == "Sending":
                text = "Sending %d%%" % pct
            elif stage == "Preparing":
                text = "Preparing installation"
            elif stage == "Finishing":
                text = "Finishing installation"
            elif stage == "Extracting":
                text = "Unpacking the app"
            elif stage == "Verifying":
                text = "Verifying the app"
            elif stage == "Registering":
                text = "Registering the app"
            elif pct is not None:
                text = "Installing %d%%" % pct
            else:
                text = "Waiting for iOS to install the app"
            self.progress(text, pct)

        if job._session is None and not job.other and not job.later:
            job._session = self.device()
        session = job.session       # on mobile data: Airplane Mode first (S27), Cancel heard meanwhile
        self.check_cancel()
        before = None
        for last in (False, True):
            try:
                before = _bounded(lambda: services.installed_apps(session), 8, "no app list")
                # The upload's service too, before anything is sent: a
                # direct session that lists apps but whose AFC closes
                # falls back here, not mid-upload with the IPA gone.
                _bounded(lambda: services.Afc.open(session).close(), 8, "no AFC")
                break
            except Exception as error:
                log("install: no pre-install list: %s" % error)
                if not job.other:
                    self._direct_failed(session, error)
            if not last:
                # The tunnel may have gone while the app was signed; nothing was sent yet.
                # The failed direct session was dropped above; this
                # reopening re-routes, direct first.
                if getattr(session, "kind", None) != "classic":
                    self._close_session(session)
                session = job._session = self.device(airplane=job.cellular)
        self.check_cancel()
        self.uncancellable = True
        # From here the app is iOS's: Cancel waits for its end (the pairing file too).
        try:
            try:
                def confirm():
                    nonlocal session
                    # A reset may have taken the entire tunnel down: it is
                    # opened again, and only browsed. Never replay an Install.
                    # iOS goes on by itself meanwhile, longer with a big app.
                    if submitted:
                        end_prompt()
                    self.step("Checking installation", cancel=False)
                    self._close_session(session)
                    session = job._session = None
                    end = time.monotonic() + CONFIRM_FOR + prepared.size / CONFIRM_RATE
                    done = False
                    while not done:
                        try:
                            session = job._session = self.device(airplane=job.cellular)
                            done = install.landed(entry, before, _bounded(
                                lambda: services.installed_apps(session), 12, "no app list"))
                        except Exception as error:
                            log("install: could not check the app: %s" % error)
                            if job.other or not self._direct_failed(session, error):
                                self._close_session(session)
                            session = job._session = None
                        if not done:
                            if time.monotonic() >= end:
                                break
                            if session is not None:
                                self._close_session(session)
                                session = job._session = None
                            time.sleep(CONFIRM_EVERY)
                    services.clear_staging(session)
                    return done

                try:
                    install.install_signed(session, prepared.path, entry, status, confirm if before else None)
                finally:
                    if submitted:
                        end_prompt()
                        # Recheck the route before another IPA in this
                        # batch: this session is closed, the next app
                        # opens its own.
                        if not job.other:
                            self._close_session(session)
                        job._session = None
            except install.RegistryError:
                self.pending_records[entry.bundle_id] = (entry, moved)
                raise
            self.pending_records.pop(entry.bundle_id, None)
            if not job.other:
                try:
                    self.places_seen(_bounded(lambda: services.installed_apps(session), 8, "no app list"))
                except Exception as e:
                    log("install: where it is could not be read: %s" % e)
            log("install: sent and installed %d MB in %.1f s" % (prepared.size // 1000000,
                                                                     time.monotonic() - started))
            if moved:
                log("install: %s is %s now; %s, signed by another team, stays until it expires" % (
                    entry.name, entry.bundle_id, moved))
                try:
                    install.save_installed([e for e in install.installed() if e.bundle_id != moved])
                except install.InstallError:
                    self.pending_records[entry.bundle_id] = (entry, moved)
                    raise
                job.moved.append(entry.name)
            record = flow.load_record()
            if record and install.reads_pairing_file(entry.kind):
                self.step("Giving the app the pairing file")
                try:
                    install.place_pairing_file(session, prepared.main_id, entry.kind, record)
                except Exception as e:
                    log("install: pairing file not placed: %s" % e)
            with self.lock:
                self.i["app_ids"] = {}
            # A new app and no other: the user has not trusted the Apple ID yet (one that replaced another
            # under its App ID keeps that one's trust).
            first = new and len(install.installed()) <= 1
            job.first = job.first or first
            job.signed.append(entry.bundle_id)
            memory = " Apple did not add Increased Memory Limit to its profile." \
                if opts.increased_memory and not prepared.increased_memory else ""
            # A certificate's apps need no trusting step said (owner, 2026-12-23); the Apple ID's
            # first install still says it, in the toast at the top either way. An app installed as
            # it came signed needs no trusting either.
            trust = " First trust your Apple ID in Settings › General › VPN & Device Management." \
                if first and not job.certificate and not opts.keep_signature else ""
            old = " Delete its old copy." if moved else ""
            if old or memory:
                self.hold_done()
            for then in ready.after:
                then()
            return "Installed %s.%s%s%s" % (entry.name, old, memory, trust)
        finally:
            self.uncancellable = False

    def save_records(self):
        if not self.pending_records:
            return ""
        replaced = set(self.pending_records) | {old for _, old in self.pending_records.values() if old}
        kept = [e for e in install.installed() if e.bundle_id not in replaced]
        install.save_installed(kept + [entry for entry, _ in self.pending_records.values()])
        self.pending_records.clear()
        with self.lock:
            self.i["app_ids"] = {}
        return "Done"

    def finish(self, job):
        """The end of an install, update or refresh: LiveContainer, signed by
        this task with a certificate it was not given yet, is offered that
        one for its JIT-less mode by a button, and nothing else. What the
        done message adds."""
        sh = job.shared[0]
        if sh is None:
            return ""
        cert = sh.cert
        lc = next((e for e in install.installed() if e.bundle_id in job.signed and install.takes_certificate(e.kind)
                   and e.cert_serial == cert.serial and e.lc_cert != cert.serial), None)
        if lc is None:
            return ""
        # Only the button (owner, 2026-12-24): nothing opens by itself and
        # no other square follows; the tap gives the certificate, and that
        # ends in a toast. The first install's trust step is already in
        # the done message before this.
        self.hold_done()
        self.offer_next({"label": "Give LiveContainer the certificate", "action": "lc_certificate",
                         "bundle_id": lc.bundle_id, "name": lc.name})
        return " Then give %s the certificate: it opens and stores it for its JIT-less mode." % lc.name

    def refresh_app(self, bundle_id):
        e = next((x for x in install.installed() if x.bundle_id == bundle_id), None)
        if e is None:
            raise TaskError("BariStore did not install this app.")
        return self.refresh([e])

    def refresh_all(self):
        # Only the Apple ID's apps (owner, 2026-12-24), by the record's
        # mark alone: a certificate's need no refresh, so they are not
        # waited on, dimmed or counted. A tap on a certificate app's own
        # pill still refreshes it (refresh). In the order Apps shows them
        # (owner, 2026-12-26): LiveContainer first, then by name; the
        # records themselves keep their order.
        entries = [e for e in install.installed() if install.shelf(e) == "apple"]
        # In the order Apps shows them: one card per Apple ID in the
        # accounts' own order (an app whose account is signed out after
        # them), LiveContainer first in its card, then by name.
        order = {k.team[0]: n for n, k in enumerate(accounts.listed())}
        entries.sort(key=lambda e: (order.get(e.team, len(order)), install.sort_key(e)))
        if not entries:
            return texts.say("No apps to refresh.")
        return self.refresh(entries)

    def refresh_mark(self, entries, state, turn=None):
        """Each app's own refresh state for its pill (owner, 2026-12-23):
        waiting, busy (with when it started, for the fill), done, failed.
        A group marked busy together shares the one fill (ucoooa,
        2026-12-29): a quick refresh installs the whole group's profiles
        in one pass, so its pills turn together and finish together; an
        app signed again is marked busy alone, in its own turn."""
        with self.lock:
            t = self._task()
            apps = t.setdefault("apps", {})
            for e in entries:
                apps[e.bundle_id] = state
            if state == "busy" and entries:
                # One turn, one fill: the group together, or one app
                # signed again alone. The same turn marked again (the
                # quick ones after the check) keeps its fill.
                key = turn or entries[0].bundle_id
                if t.get("current") != key:
                    t["pct"] = 0    # the next turn's fill starts again
                    self._stages = set()
                    t["current"] = key
                    t["app_started_ms"] = int(time.time() * 1000)
            elif state in ("done", "failed"):
                t["current"] = None

    def refresh_check(self, entries, certs=None):
        """Why each app cannot be refreshed by the signer that signed it
        alone (ucoooa, 2026-12-26), by its shelf (install.shelf): a
        certificate app's certificate deleted or expired, an Apple ID
        app signed out or under another account. {bundle_id: why} for
        those that cannot; the others are not in it, and one that cannot
        never stops the rest (ucoooa, 2026-12-27). The other devices'
        refresh (devices.refresh) and an update or signing again
        (jobs) check the same way."""
        certs = certificates.load_all() if certs is None else certs
        teams = {k.team[0] for k in accounts.listed()}
        bad = {}
        for e in entries:
            shelf = install.shelf(e)
            if shelf == "signed":
                continue
            why = ""
            if shelf == "certificate":
                cert = next((c for c in certs if c.serial == e.cert_serial), None)
                if cert is None:
                    why = "Certificate deleted."
                else:
                    ends = cert.until(e.bundle_id, e.ids.values()) or cert.info.not_after
                    if ends and ends <= time.time():
                        why = "Certificate expired."
            elif not teams:
                why = "Not signed in to Apple ID."
            elif e.team and e.team not in teams:
                # Its account is gone (signed out): one still here is
                # switched to and refreshes it (account_of).
                why = "Apple ID changed."
            if why:
                bad[e.bundle_id] = why
        return bad

    def refresh(self, entries):
        """Each app with what signed it (signer_of): the Apple ID's apps by
        refresh_apple, the certificates' by refresh_certificate; a signer that
        cannot be reached, or no longer answers for an app, leaves that app
        as it is and the others go on. One line for all, in the page's
        language (S31): a Shortcut shows it, nothing before it (Summary)."""
        report, certs, groups = Report(), certificates.load_all(), {}
        self.refresh_mark(entries, "waiting")
        bad = self.refresh_check(entries, certs)
        for e in entries:
            if e.bundle_id in bad:
                report.failed.append((e.name, bad[e.bundle_id]))
                self.refresh_mark([e], "failed")
            else:
                groups.setdefault((self.signer_of(e), self.account_of(e) if self.signer_of(e) == "apple" else None), []).append(e)
        for (signer, account), group in groups.items():
            if report.cancelled:
                report.left(group, CANCELLED)
                self.refresh_mark(group, "failed")
                continue
            if signer == "none":
                continue        # as they came signed: nothing of BariStore's to renew
            self.refresh_mark(group, "busy", turn="group")   # checked and fetched together
            try:
                job = self.job(signer, account or "")
                report.jobs.append(job)
                if job.certificate is not None:
                    self.refresh_certificate(job, group, report)
                else:
                    self.refresh_apple(job, group, report)
            except Cancelled:
                report.cancelled = True
                report.left(group, CANCELLED)
                self.refresh_mark(group, "failed")
            except (gsa.SessionEnded, portal_mod.SessionEnded):
                raise
            except Exception as e:
                log("refresh: %s: %s: %s" % (", ".join(x.name for x in group), type(e).__name__, e))
                report.left(group, str(e) or type(e).__name__)
                self.refresh_mark([e for e in group if e.bundle_id not in report.ok + report.kept], "failed")
        for job in report.jobs:
            if report.cancelled:
                break
            try:
                report.notes.append(self.finish(job))
            except Cancelled:
                report.cancelled = True
        log("refresh: %s" % report.line())
        if report.failed:
            # One app alone: its own words, as the pill's tap has always said.
            if len(entries) == 1 and len(report.failed) == 1:
                raise TaskError(report.failed[0][1])
            raise Summary(report.short_line(len(entries)))
        return report.short_line(len(entries))

    def refresh_apple(self, job, entries, report):
        """Asks Apple once for what every app needs; apps deleted on the device
        are forgotten (never installed again, their App IDs left to expire).
        Every app that can takes the quick refresh, all in one pass (new
        profiles, nothing signed or sent); the others are signed and
        installed again, one after another, with what Apple already said,
        and the answer says why (issue 56). On mobile data (S27) all that
        needs Apple comes first, then the device's part, in Airplane Mode."""
        started = time.monotonic()
        self.progress("Checking the certificate, App IDs and apps", 25)
        self.ensure_shared(job)
        log("refresh: certificate, App IDs and apps in %.1f s (session %s %s)"
            % (time.monotonic() - started, getattr(job._session, "kind", "?"),
               getattr(job._session, "host", "")))
        sh = job.shared[0]
        # On mobile data the device's list is the one last read: no app is forgotten by it.
        gone = [] if job.cellular else self.forget_missing(sh.on_device)
        report.gone += [g.name for g in gone]
        gone_ids = {g.bundle_id for g in gone}
        entries = [e for e in entries if e.bundle_id not in gone_ids]
        fetched = install.fetch_profiles(self.portal(job), job.team.id, entries, sh,
                                         lambda text: self.progress(text, 50))
        log("refresh: profiles fetched in %.1f s" % (time.monotonic() - started))
        slow = [(e, plan) for e, plan in zip(entries, fetched[1]) if not isinstance(plan, list)]
        for e, plan in slow:
            log("refresh: %s: no quick refresh (%s): signed again" % (e.name, plan[0]))
        quick = [e for e in entries if not any(x is e for x, _ in slow)]
        if job.cellular:
            # Signed again first, while Apple can be reached: those pills
            # take their own turns, the quick ones wait for the device part.
            self.refresh_mark(quick, "waiting")
        readies = self.sign_all(job, [(e, plan[1]) for e, plan in slow], report) if job.cellular else []
        if report.cancelled:
            report.left(entries, CANCELLED)
            return
        # The quick ones go in one pass, their pills together; the ones
        # signed again wait for their own turns after.
        self.refresh_mark([e for e, _ in slow], "waiting")
        self.refresh_mark(quick, "busy", turn="group")
        asked = []

        def profile_device():
            if asked and not job.other and self._direct_failed(job._session, "profile install failed"):
                job._session = self.device()
            asked.append(True)
            return job.session

        results = install.install_profiles(profile_device, fetched, lambda text: self.progress(text, 75), job.team.id,
                                          entries, not job.cellular)
        saved, more, done = install.installed(), [], []
        for e, r in zip(entries, results):
            if r[0] == "ok":
                log("refresh: %s: new profiles installed, nothing signed again" % e.name)
                for s in saved:
                    if s.bundle_id == e.bundle_id:
                        s.expires, s.cert_serial = r[1], r[2]
                report.done(e)
                done.append(e)
            elif not any(x is e for x, _ in slow):
                log("refresh: %s: its new profiles were not installed (%s): signed again" % (e.name, r[1]))
                more.append((e, r[2]))
        # Saved before the pills say done, so the new days and the done
        # state reach the page together, the whole group at once.
        install.save_installed(saved)
        if done:
            self.progress("Installing the new profiles", 100)
            self.refresh_mark(done, "done")
        self.refresh_mark([e for e, _ in more], "waiting")
        log("refresh: %d app(s) by new profiles in %.1f s" % (len(report.ok), time.monotonic() - started))
        if job.cellular:
            # Apple is out of reach in Airplane Mode: these wait for Wi-Fi.
            report.failed += [(e.name, ON_WIFI) for e, _ in more]
            self.refresh_mark([e for e, _ in more], "failed")
            self.install_all(job, readies, report)
        else:
            self.resign_all(job, [(e, plan[1]) for e, plan in slow] + more, report)

    def refresh_certificate(self, job, entries, report):
        """With an added certificate there is no profile to renew: apps
        signed with another certificate (an Apple ID's, when no one is
        signed in now) are signed again with it; the others last as long as
        its profile. One deleted on the device is forgotten, not installed
        again."""
        others, kept = [], []
        for e in entries:
            if e.cert_serial == job.certificate.serial:
                # Its profile was renewed since: signed again with the new one.
                if 0 < e.expires < job.certificate.until(e.bundle_id, e.ids.values()) - 3600:
                    others.append((e, install.PROFILE_RENEWED))
                else:
                    kept.append(e)
            else:
                others.append((e, install.ANOTHER_CERTIFICATE))
        # Kept as they are, together; the ones signed again wait their turns.
        self.refresh_mark([e for e, _ in others], "waiting")
        for e in kept:
            report.kept.append(e.bundle_id)
        self.refresh_mark(kept, "done")
        there = self.versions_there(job) if others and not job.cellular else {}
        if there:
            asked = {e.bundle_id for e, _ in others}
            # The records of these alone: the other signers' apps are looked at with their own.
            report.gone += [g.name for g in self.forget_missing(
                set(there) | {e.bundle_id for e in install.installed()} - asked)]
            others = [(e, why) for e, why in others if e.bundle_id in there]
        self.resign_all(job, others, report)
        if job.moved:
            report.notes.append(("Delete the old copy of %s." if len(job.moved) == 1 else
                                 "Delete the old copies of %s.") % ", ".join(job.moved))

    def resign_all(self, job, apps, report):
        """The apps a refresh signs again (each with why), one after another;
        on mobile data all signed first, then installed (S27). Cancel stops
        before the next."""
        if job.cellular:
            self.install_all(job, self.sign_all(job, apps, report), report)
            return
        for n, (e, why) in enumerate(apps):
            self.title_of(n, len(apps), "Signing again: %d of %d")
            self.refresh_mark([e], "busy")
            try:
                self.resign(job, e)
                report.done(e, why)
                self.refresh_mark([e], "done")
            except Cancelled:
                report.cancelled = True
                report.left([x for x, _ in apps[n:]], CANCELLED)
                self.refresh_mark([x for x, _ in apps[n:]], "failed")
                return
            except Exception as err:
                self.failed_app(report, e, err, why)
                self.refresh_mark([e], "failed")

    def sign_all(self, job, apps, report):
        """On mobile data: each app signed (its IPA downloaded again if it
        was cleared) while Apple can be reached; their Readies, with why."""
        out = []
        for n, (e, why) in enumerate(apps):
            self.title_of(n, len(apps), "Signing again: %d of %d")
            self.refresh_mark([e], "busy")
            try:
                out.append((e, why, self.resign(job, e, later=True)))
            except Cancelled:
                report.cancelled = True
                report.left([x for x, _ in apps[n:]], CANCELLED)
                self.refresh_mark([x for x, _ in apps[n:]], "failed")
                break
            except Exception as err:
                self.failed_app(report, e, err, why)
                self.refresh_mark([e], "failed")
        return [] if report.cancelled else out

    def install_all(self, job, readies, report):
        """The apps sign_all signed, installed one after another."""
        for n, (e, why, ready) in enumerate(readies):
            self.refresh_mark([e], "busy")
            try:
                self.install_ready(job, ready)
                report.done(e, why)
                self.refresh_mark([e], "done")
            except Cancelled:
                report.cancelled = True
                report.left([x for x, _, _ in readies[n:]], CANCELLED)
                self.refresh_mark([x for x, _, _ in readies[n:]], "failed")
                return
            except Exception as err:
                self.failed_app(report, e, err, why)
                self.refresh_mark([e], "failed")

    def title_of(self, n, count, title):
        if count > 1:
            with self.lock:
                self._task()["title"] = title % (n + 1, count)

    def failed_app(self, report, e, err, why):
        with self.lock:
            at = self._task()["step"]
        log("refresh: %s: %s at \"%s\": %s" % (e.name, type(err).__name__, at, err))
        message = said(err)
        # A missing local file only matters after the profile-only path failed.
        report.failed.append((e.name, (why, message) if why and message == MISSING_IPA else message))

    def forget_missing(self, on_device):
        """Records of apps the device no longer has (deleted on its Home
        Screen): BariStore forgets them, as AltStore does, so no refresh
        installs them again or registers their App IDs again."""
        # A device always lists apps (a-Shell, for one): an empty list is no answer.
        if not on_device:
            return []
        entries = install.installed()
        kept = [e for e in entries if e.bundle_id in on_device]
        gone = [e for e in entries if e.bundle_id not in on_device]
        if gone:
            for g in gone:
                log("apps: %s (%s) is no longer on the device; BariStore forgets it" % (g.name, g.bundle_id))
            install.save_installed(kept)
            with self.lock:
                self.i["app_ids"] = {}
        return gone

    def versions_there(self, job):
        """The versions of the device's apps by identifier, read once a job;
        none when it does not say."""
        if job.versions is None:
            try:
                job.versions = {d["bundle_id"]: d["version"] for d in (
                    self.i["device_apps"] if job.cellular else device_list(services.installed_apps(job.session)))}
            except Exception as e:
                log("apps: the versions on the device are unknown: %s" % e)
                job.versions = {}
        return job.versions

    def resign(self, job, entry, later=False):
        """The full refresh: signed and installed again from its stored IPA,
        with its options; that IPA cleared, its version downloaded again
        (same_version). `later`: signed only (sign_all)."""
        there = self.versions_there(job).get(entry.bundle_id)
        if there and entry.ipa_version and store.newer({"version": there}, entry.ipa_version):
            raise TaskError(UPDATED_ELSEWHERE)
        if not os.path.isfile(entry.ipa_path):
            if entry.modules.get("changed"):
                raise TaskError(MODULE_IPA)
            entry.ipa_path = self.same_version(entry)
        elif entry.ipa_version:
            got = bundle.peek(entry.ipa_path)
            if (got.version, got.build) != (entry.ipa_version, entry.ipa_build) or (
                    got.id != (entry.ipa_id or entry.original_id) and not entry.options.copy):
                raise TaskError(NOT_LISTED)
        return self.sign_and_install(job, entry.ipa_path, entry.signing_options(), entry, later)

    def same_version(self, e):
        """A refresh never changes an app's version (issue 56): its stored
        IPA cleared, the version installed is downloaded again, as a source
        lists it now (where it came from first), else from the address it
        came from; what came is read and must be that version (an address
        such as "latest" gives the newest). Else the app is left as it is
        and the answer says to update it (S23)."""
        listed = self.listed_same(e)
        if listed is None and not e.source_url:
            raise TaskError(MISSING_IPA)
        v = listed or {"source": "", "source_url": "", "channel": "", "version": e.version, "date": "",
                       "url": e.source_url, "size": 0, "sha256": "", "min_os": "", "notes": "", "warning": ""}
        log("refresh: %s: its stored IPA was cleared: %s %s again from %s" % (
            e.name, e.ipa_version or e.version, "as listed" if listed else "from where it came", v["url"]))
        try:
            path = self.fetch(v)
        except RuntimeError as err:
            if listed:
                raise
            log("refresh: %s: %s" % (e.name, err))
            raise TaskError(NOT_LISTED)
        try:
            got = bundle.peek(path)
        except bundle.BundleError as err:
            got = None
            log("refresh: %s: %s" % (e.name, err))
        same = got is not None and got.id == (e.ipa_id or e.original_id) and (
            (got.version, got.build) == (e.ipa_version, e.ipa_build) if e.ipa_version else
            store.same_version(got.version, got.build, e.version))
        if not same:
            log("refresh: %s: that is %s, not the version installed (%s): not signed" % (
                e.name, "%s %s (%s)" % (got.id, got.version, got.build) if got else "no IPA",
                "%s (%s)" % (e.ipa_version, e.ipa_build) if e.ipa_version else e.version))
            if path not in stored_ipas():
                try:
                    os.remove(path)
                except OSError:
                    pass
            raise TaskError(NOT_LISTED)
        return path

    def listed_same(self, e):
        """The version `e` has, as the catalog lists it now: from the source
        and channel it came from first, else from any that lists its app."""
        with self.lock:
            origin = self.origin(e)
            found = []
            for a in self.i["catalog"]:
                if a["key"] != e.store_key:
                    continue
                for v in a["versions"]:
                    if v["version"] == e.version and v["url"]:
                        found.append((v["source_url"] != origin, v["channel"] != e.channel, len(found), dict(v)))
        return min(found)[3] if found else None

    def origin(self, e):
        """The address of the source an installed app came from, as the list
        has it now (one found to be another's is kept as that one's)."""
        same = store.listed_as(self.i["sources"], e.origin) if e.origin else None
        return same["url"] if same else e.origin

    def offer(self, e):
        """The catalog's offer for an installed app: the same app from the
        same source and channel, by its store key alone."""
        with self.lock:
            origin = self.origin(e)
            if self.indexed is not self.i["catalog"]:
                self.index_catalog(self.i["catalog"])
            if e.store_key.startswith("module:"):
                from . import modules
                matches = [modules.on_offer().get(e.store_key)]
            else:
                matches = [self.by_key.get(e.store_key)] if e.store_key else []
            for a in matches:
                if not a or a["key"] != e.store_key:
                    continue
                at = next((n for n, v in enumerate(a["versions"])
                           if v["source_url"] == origin and v["channel"] == e.channel), None)
                if at is not None:
                    return a["key"], at, dict(a["versions"][at])
        return None

    def updates(self, entries=None):
        """Installed apps whose source offers a newer version (store.newer)."""
        out = []
        for e in entries if entries is not None else install.installed():
            o = self.offer(e)
            if o and o[2]["version"] and store.newer(o[2], e.version, e.version_date):
                out.append({"bundle_id": e.bundle_id, "name": e.name, "icon_url": e.shown_icon(), "from": e.version,
                            "to": o[2]["version"], "offer": store.offer_id(o[0], o[2])})
        return out

    def update_app(self, bundle_id, expected=None):
        """Installs the newer version over the app, keeping its App IDs,
        options and what signed it."""
        e = next((x for x in install.installed() if x.bundle_id == bundle_id), None)
        if e is None:
            raise TaskError("BariStore did not install this app.")
        job = self.jobs(download=True)[0](e)
        done = self.update_one(job, bundle_id, expected=expected)
        return done + self.finish(job)

    def update_one(self, job, bundle_id, later=False, expected=None):
        """The newer version over the app, the message for the page; `later`:
        signed only, and its Ready returned (update_all on mobile data, S27). Its old IPA goes once the new one
        is installed (feature 20: an update that fails leaves the app as it
        was, its IPA too)."""
        entries = install.installed()
        e = next((x for x in entries if x.bundle_id == bundle_id), None)
        if e is None:
            raise TaskError("BariStore did not install this app.")
        o = self.offer(e)
        if o is None:
            raise TaskError("Its source no longer offers it.")
        v = o[2]
        token = store.offer_id(o[0], v)
        if (expected is not None and token != expected) or not v.get("version") or not store.newer(
                v, e.version, e.version_date):
            raise TaskError("This version is no longer offered.")
        from . import modules
        plan = modules.again(self.modules, e)
        path = modules.private_download(self, o[0], v) if v.get("account") else self.fetch(v)
        current = self.offer(e)
        if current is None or store.offer_id(current[0], current[2]) != token:
            raise TaskError("This version is no longer offered.")
        old, e.ipa_path = e.ipa_path, path
        e.version, e.source_url, e.version_date = v["version"], v["url"], v.get("date", "")
        opts = self.with_modules(plan, e, e.signing_options()) if plan else e.signing_options()

        def drop_old():
            if old != path and old not in stored_ipas():
                try:
                    os.remove(old)
                except OSError:
                    pass
        if later:
            ready = self.sign_and_install(job, e.ipa_path, opts, e, later=True)
            ready.after.append(drop_old)
            return ready
        self.sign_and_install(job, e.ipa_path, opts, e)
        drop_old()
        return "Updated %s." % e.name

    def update_all(self, expected=None):
        """Every update in one task: the device, the Apple ID and what Apple
        says for all of them are asked for once. On mobile data (S27) every
        app is downloaded and signed first, then all are installed."""
        listed = self.updates()
        # Those already updated are not listed again (run_job: once more after a new sign-in).
        if expected is not None and any(expected.get(u["bundle_id"]) != u["offer"] for u in listed):
            raise TaskError("This version is no longer offered.")
        if not listed:
            return "No updates."
        of, made = self.jobs(download=True)
        failed, readies = [], []
        for n, u in enumerate(listed):
            self.title_of(n, len(listed), "Updating %d of %d")
            try:
                e = next((x for x in install.installed() if x.bundle_id == u["bundle_id"]), None)
                if e is None:
                    raise TaskError("BariStore did not install this app.")
                job = of(e)
                if job.later:
                    readies.append((u, job, self.update_one(job, u["bundle_id"], later=True, expected=u["offer"])))
                else:
                    self.update_one(job, u["bundle_id"], expected=u["offer"])
            except Cancelled:
                # What was signed and not installed is not updated: counted with the rest.
                failed += ["%s: %s" % (x[0]["name"], CANCELLED) for x in readies]
                failed += ["%s: %s" % (x["name"], CANCELLED) for x in listed[n:]]
                readies = []
                break
            except (gsa.SessionEnded, portal_mod.SessionEnded):
                raise       # the password is asked for, then all this once more (run_job)
            except Exception as err:
                log("update: %s: %s" % (u["name"], err))
                failed.append("%s: %s" % (u["name"], said(err)))
        for n, (u, job, ready) in enumerate(readies):
            try:
                self.install_ready(job, ready)
            except Cancelled:
                failed += ["%s: %s" % (x[0]["name"], CANCELLED) for x in readies[n:]]
                break
            except Exception as err:
                log("update: %s: %s" % (u["name"], err))
                failed.append("%s: %s" % (u["name"], said(err)))
        lc = "".join(self.finish(job) for job in made.values())
        done = len(listed) - len(failed)
        updated = ("1 app updated." if done == 1 else "%d apps updated." % done) if done else ""
        if failed:
            raise TaskError("\n".join(([updated] if updated else []) + failed) + lc)
        return updated + lc

    def set_app_options(self, bundle_id, icon):
        """Apps › an app › Change icon, kept in its options (every
        later signing applies it). Whether BariStore
        still has its IPA to sign it again now; nothing is downloaded for
        this."""
        from . import icons
        entries = install.installed()
        e = next((x for x in entries if x.bundle_id == bundle_id), None)
        if e is None:
            raise TaskError("BariStore did not install this app.")
        if e.options.keep_signature:
            raise TaskError("An app installed as it is signed cannot be changed.")
        if icon is not None:
            if icon and icons.custom_icon(icon) is None:
                raise TaskError("The icon you chose is gone: choose it again.")
            e.options.icon = icon
        install.save_installed(entries)
        return os.path.isfile(e.ipa_path)

    def sign_again(self, bundle_id):
        """Signs an app again from the IPA BariStore still has, with its
        options, and installs it over itself: its data and App IDs stay."""
        e = next((x for x in install.installed() if x.bundle_id == bundle_id), None)
        if e is None:
            raise TaskError("BariStore did not install this app.")
        if not os.path.isfile(e.ipa_path):
            raise TaskError("BariStore no longer has this app's IPA. The change is kept for its next update.")
        job = self.jobs()[0](e)
        done = self.resign(job, e)
        return done + self.finish(job)

    # --- LiveContainer -------------------------------------------------------------------------

    def open_app(self, url):
        """Hands an app's URL to iOS (a-Shell's `openurl`): whether it opened."""
        opened = ashell.open_url(url, lambda: self.hidden_at)
        log("open: %s %s" % (url.split("?")[0], "opened" if opened else "not opened"))
        return opened

    def lc_entry(self, bundle_id):
        """The LiveContainer copy `bundle_id` names, as BariStore installed
        it; every LiveContainer task names its copy (ucoooa, 2026-12-28)."""
        e = next((x for x in install.installed()
                  if x.bundle_id == bundle_id and install.takes_certificate(x.kind)), None)
        if e is None:
            raise TaskError("LiveContainer is not on this device")
        return e

    def lc_open_scheme(self, e):
        """Copy `e`'s own scheme, or said plainly: a copy signed before it
        had one cannot be opened alone, and the plain livecontainer://
        would open whichever copy iOS picks. Reinstalling or updating the
        copy whole signs it with the scheme; a quick refresh only replaces
        profiles and cannot add it."""
        if not e.lc_scheme:
            raise TaskError("Reinstall or update this LiveContainer first, then try again.")
        return install.lc_scheme(e.team)

    def give_certificate(self, cert, e):
        """LiveContainer's certificate import with the certificate copy `e`
        was signed with (a .p12 with a new password), opened by `e`'s own
        scheme so this copy alone stores it. Only
        `e`'s record remembers that it has it."""
        password = install.p12_password()
        data = p12.pkcs12(cert.der, cert.key, password, "BariStore")
        url = install.livecontainer_certificate_url(data, password, self.lc_open_scheme(e))
        self.open_livecontainer(e, url)
        entries = install.installed()
        for x in entries:
            if x.bundle_id == e.bundle_id:
                x.lc_cert = cert.serial
        install.save_installed(entries)
        log("livecontainer: given certificate …%s" % cert.serial[-6:])

    def open_livecontainer(self, e, url):
        """Opens copy `e` by its own scheme. The device is asked first
        whether this copy is there declaring the scheme; proved, the
        sending is trusted and the page-hidden signal is not waited on --
        it can be lost on the switch, and a certificate that had in fact
        been stored was reported as not sent (ucoooa, 2026-12-28). The
        device saying the copy or the scheme is not there is the plain
        error; the device not being reachable at all falls back to the
        old judgement (open_app), never to trusting blindly."""
        scheme = url.split(":", 1)[0].lower()
        try:
            s = self.device()
            try:
                there = next((a for a in services.installed_apps(s, "CFBundleURLTypes")
                              if a.get("CFBundleIdentifier") == e.bundle_id), None)
            finally:
                self._close_session(s)
        except Exception as err:
            log("livecontainer: cannot ask the device (%s); opening %s by the old judgement" % (err, scheme))
            if not self.open_app(url):
                raise TaskError("LiveContainer did not open. Is it installed and trusted (Settings › General › VPN & Device "
                                "Management)?")
            return
        declared = [x for t in (there or {}).get("CFBundleURLTypes") or [] if isinstance(t, dict)
                    for x in t.get("CFBundleURLSchemes") or [] if isinstance(x, str)]
        if there is None or scheme not in [x.lower() for x in declared]:
            raise TaskError("LiveContainer did not open. Is it installed and trusted (Settings › General › VPN & Device "
                            "Management)?")
        if not ashell.send_url(url):
            raise TaskError("LiveContainer did not open. Is it installed and trusted (Settings › General › VPN & Device "
                            "Management)?")
        log("open: %s opened (proved on the device)" % url.split("?")[0])

    def lc_install(self, key, index, expected=None, review=None, lc=""):
        """Install to LiveContainer, for an app from a source. An app from one
        of the user's AltSources goes through LiveContainer's own Sources:
        when LiveContainer does not list that source yet, it gets it
        (livecontainer://source?url=) and shows its apps, this one installed
        from there with a tap. Otherwise LiveContainer downloads the IPA
        itself (livecontainer://install?url=). iOS lets an app open only one
        other app at a time, so both cannot be sent. `lc` names the copy it
        goes to, opened by its own scheme (ucoooa, 2026-12-28)."""
        e = self.lc_entry(lc)
        scheme = self.lc_open_scheme(e)
        app, v = self.selected(key, index, expected)
        if v.get("account"):
            raise TaskError("Private downloads cannot be shared.")
        if v.get("platform") == "tv":
            raise TaskError(install.FOR_TV)
        from . import modules
        plan = modules.approved(self.modules, review, app["bundle_id"], key if app.get("module") else "")
        if plan:
            # LiveContainer gets the changed IPA from BariStore: the one its source has is not it.
            return self.lc_send(modules.for_elsewhere(self, plan, self.fetch(modules.release_of(plan, v))), e)
        source = next((s for s in store.sources() if s["url"] == v["source_url"]), None)
        listed = None
        if source:
            # Read on the device, which needs the loopback VPN (and Wi-Fi): without them LiveContainer still downloads
            # the app itself (owner, 1.3.6: Install to LiveContainer did nothing off Wi-Fi, as the device's
            # "Not on Wi-Fi" ended the task).
            self.step("Checking LiveContainer's sources")
            try:
                listed = self.lc_sources(e.bundle_id)
            except Exception as err:
                log("livecontainer: its sources cannot be read (%s); installing %s directly" % (err, app["name"]))
        self.selected(key, index, expected)
        if listed is not None and not any(u.rstrip("/") == source["url"].rstrip("/") for u in listed):
            self.step("Opening LiveContainer")
            self.open_livecontainer(e, "%s://source?url=%s" % (scheme, urllib.parse.quote(source["url"], safe="")))
            return "LiveContainer has %s in its Sources now and shows its apps: tap %s there to install it." % (
                source["name"], app["name"])
        self.step("Opening LiveContainer")
        self.open_livecontainer(e, "%s://install?url=%s" % (scheme, urllib.parse.quote(v["url"], safe="")))
        return "Installing in LiveContainer."

    def lc_sources(self, bundle_id):
        """The AltSources the copy `bundle_id` lists (LCAltStoreSourceURLs in
        its preferences, read through house_arrest: a development-signed
        app's container)."""
        import plistlib
        s = self.device()
        try:
            afc = services.app_container(s, bundle_id, False)
            try:
                try:
                    prefs = afc.read_file("/Library/Preferences/%s.plist" % bundle_id, 4 << 20)
                except services.ServiceError:
                    prefs = b""
            finally:
                afc.close()
        finally:
            self._close_session(s)
        if not prefs:
            return []
        d = plistlib.loads(prefs)
        listed = d.get("LCAltStoreSourceURLs") if isinstance(d, dict) else None
        return [u for u in listed if isinstance(u, str)] if isinstance(listed, list) else []

    def lc_install_local(self, path, review=None, lc=""):
        """Install to LiveContainer, for an added IPA: BariStore hands the file
        to LiveContainer from its own address (a path made for this one file)
        and stays until it was all sent: the page's Picture in Picture keeps
        a-Shell running behind LiveContainer meanwhile."""
        from . import modules
        e = self.lc_entry(lc)
        self.lc_open_scheme(e)
        self._received(path)
        install.fits(path, {})
        plan = modules.approved(self.modules, review, bundle.peek(path).id)
        return self.lc_send(modules.for_elsewhere(self, plan, path) if plan else path, e)

    def lc_send(self, path, e):
        from . import web
        info = bundle.peek(path)
        share = web.Share(path)
        try:
            self.step("Opening LiveContainer")
            self.open_livecontainer(e, "%s://install?url=%s" % (self.lc_open_scheme(e), urllib.parse.quote(share.url(), safe="")))
            self.step("Waiting for LiveContainer to ask for %s" % info.name)
            last_sent, last_at = 0, time.monotonic()
            while not share.done():
                time.sleep(0.5)
                if self.cancelled.is_set():
                    raise Cancelled()
                sent, size = share.sent(), share.size
                if sent != last_sent:
                    last_sent, last_at = sent, time.monotonic()
                    self.progress("LiveContainer is receiving %s: %d of %d MB" % (info.name, sent // 1000000,
                                                                                 size // 1000000),
                                  sent * 100 // max(size, 1))
                elif time.monotonic() - last_at > (120 if sent == 0 else 60):
                    raise TaskError("LiveContainer did not ask for the app. Open LiveContainer, then try again."
                                    if sent == 0 else "LiveContainer stopped receiving the app. Try again.")
        finally:
            share.close()
        log("livecontainer: %s sent (%d MB)" % (info.name, share.size // 1000000))
        return "Installing in LiveContainer."

    def home_target(self, spec):
        """What a Home Screen icon opens, from the Shortcuts page's choice ("" BariStore, "<bundle id>" an app of
        BariStore's, "lc <bundle id>" one in LiveContainer): checked here, the page's words are not trusted."""
        words = spec.split(" ")
        if spec == "":
            return home.Target("BariStore", ["baristore"], "baristore", "")
        lc = len(words) == 2 and words[0] == "lc"
        bundle_id = words[-1]
        if len(words) > 2 or len(words) == 2 and not lc or not links.ID.fullmatch(bundle_id):
            raise TaskError("BariStore did not install %s." % spec[:80])
        if lc:
            a = saved_lc_app(bundle_id)
            if a is None or not links.ID.fullmatch(a["bundle_id"]):
                raise TaskError("LiveContainer does not have %s, or hides or locks it." % bundle_id)
            return home.Target(a["name"], ["baristore", "open", "lcjit", a["bundle_id"]], "lcjit." + a["bundle_id"],
                               a.get("icon", ""))
        e = installed_app(bundle_id)
        if e is None or not links.ID.fullmatch(e.bundle_id):
            raise TaskError("BariStore did not install %s." % bundle_id)
        return home.Target(e.name, ["baristore", "open", "jit", e.bundle_id], "jit." + e.bundle_id, e.shown_icon())

    def add_home(self, target, keep_running):
        """A profile with a Web Clip for `target` (home.py), handed to the browser from BariStore's own address;
        BariStore stays until it was all sent (`keep_running`: a background task, as iOS suspends a-Shell behind
        the browser), and SAFARI_AGAIN seconds more (it may ask twice); SAFARI_WAIT at most, as iOS gives a task
        about 30 s. A profile a stopped a-Shell left is taken away the next time."""
        from . import web
        self.step("Making the profile")
        try:
            picture = home.icon(store.client(), target)
        except ValueError as e:
            log("home: no icon for %s (%s)" % (target.label, e))
            picture = None
        folder = state.path("profiles")
        os.makedirs(folder, exist_ok=True)
        with web.Share.lock:
            served = {s.path for s in web.Share.shares.values()}
        for name in os.listdir(folder):
            if os.path.join(folder, name) not in served:
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass
        path = os.path.join(folder, home.file_name(target.label))
        with open(path, "wb") as f:
            f.write(home.profile(target, picture))
        share = web.Share(path, home.KIND)
        end = keep_running(SAFARI_WAIT)

        def close():
            share.close()
            end()
            try:
                os.remove(path)
            except OSError:
                pass
        try:
            self.step("Opening Safari")
            if not self.open_app(share.url()):
                raise TaskError("The browser did not open.")
            self.step("Waiting for Safari")
            until = time.monotonic() + SAFARI_WAIT
            while not share.done():
                time.sleep(0.25)
                self.check_cancel()
                if time.monotonic() > until:
                    raise TaskError("The browser did not ask for the profile. Try again.")
        except BaseException:
            close()
            raise
        timer = threading.Timer(max(0.0, min(SAFARI_AGAIN, until - time.monotonic())), close)
        timer.daemon = True
        timer.start()
        log("home: the profile for %s was sent" % target.label)
        return "Downloaded. In Settings, tap Profile Downloaded, then Install."

    def lc_certificate(self, bundle_id):
        """LiveContainer stores the certificate (JIT-less mode) from its
        certificate URL, the way SideStore hands it over: the copy
        `bundle_id` names, with the certificate that signed it, opened by
        its own scheme (ucoooa, 2026-12-28)."""
        lc = self.lc_entry(bundle_id)
        self.lc_open_scheme(lc)
        if install.shelf(lc) == "certificate":
            # The certificate that signed it alone (ucoooa, 2026-12-27):
            # another in its place would be stored and never work.
            ent = certificates.load(lc.cert_serial)
            if ent is None:
                raise TaskError("Certificate deleted.")
            cert = portal_mod.DevCert(ent.cert_der, ent.key, ent.serial, "")
        else:
            cert = self.signing_cert(ident=self.account_of(lc))
        self.step("Opening LiveContainer")
        self.give_certificate(cert, lc)
        return "Sent."

    # --- Apple ID: App IDs, certificates ---------------------------------------------------------

    def check_self_update(self, shown=False):
        """The newer build the branch BariStore updates from holds, if any,
        into the one self-update state the page draws. `shown`: the user
        tapped Setting's row, so checking, latest and a failure show there;
        the page's own checks (entering Apps, pulling it down) only ever
        bring a newer build to notice, as before."""
        from . import update
        if shown:
            with self.lock:
                self.i["self"].update(state="checking", message="", kind="")
        try:
            newer = update.newer_available()
        except Exception as e:
            if shown:
                with self.lock:
                    self.i["self"].update(state="error", kind="check", message=said(e))
            raise
        with self.lock:
            self_state = self.i["self"]
            if newer:
                self_state.update(state="available", version=newer, message="", kind="")
            elif shown:
                self_state.update(state="latest", version="", message="", kind="")
            else:
                self_state["version"] = ""
                if self_state["state"] not in ("latest", "updated"):
                    self_state.update(state="unknown", message="", kind="")

    def load_app_ids(self, ident):
        """The App IDs of the Apple ID `ident`: each one's app, expiry, and
        how many a free team has left. Kept in that account's own place in
        the table, beside the other accounts' (ucoooa, 2026-12-27)."""
        self.require_account(ident)
        apple = self.apple(ident)
        team = self.team_checked(ident, apple)
        ids = portal_mod.Portal(apple[0], apple[1]).app_ids(team.id)
        # Which app holds each App ID: the apps on the device (any tool's),
        # else BariStore's own list when the device cannot be reached.
        apps = [(e.bundle_id, e.name) for e in install.installed()]
        s = None
        try:
            s, since = self.device(), self.quiet()
            on_device = device_list(services.installed_apps(s))
            apps = [(d["bundle_id"], d["name"]) for d in on_device if d["name"]]
            self.device_apps_seen(on_device, since)
        except Exception as e:
            log("apps: the device's apps are unknown (%s)" % e)
        finally:
            self._close_session(s)
        left = max(portal_mod.FREE_APP_IDS - len(ids), 0)
        # Kept in this account's folder, over the last answer: its card and
        # the install-time choice show it without asking Apple again.
        accounts.keep_app_ids(ident, left, portal_mod.FREE_APP_IDS, team.free)
        with self.lock:
            self.i["app_ids"][ident] = {"list": label_app_ids(ids, apps, install.installed(), team.id),
                                        "left": left, "max": portal_mod.FREE_APP_IDS, "free": team.free}

    def certificates(self, ident):
        """The development certificates of the Apple ID `ident`, as Apple
        lists them now; kept for `kept_certificates`."""
        self.require_account(ident)
        apple = self.apple(ident)
        found = [c.json() for c in portal_mod.Portal(apple[0], apple[1]).certificate_list(self.team(ident).id)]
        try:
            state.write_private(state.mine("certificates.json", ident),
                                json.dumps({"at": int(time.time()), "list": found}))
        except OSError:
            pass
        return found

    def kept_certificates(self, ident):
        """The list Apple gave `ident` last, and when ({"at", "list"}),
        shown at once while Apple is asked again and when it cannot be
        (owner, 1.4.0-alpha.4: the certificates could not be seen off
        Wi-Fi)."""
        self.require_account(ident)
        try:
            kept = json.loads(state.read_text(state.mine("certificates.json", ident)) or "{}")
            return kept if isinstance(kept, dict) and isinstance(kept.get("list"), list) else {}
        except ValueError:
            return {}

    def revoke_certificate(self, serial, ident):
        self.require_account(ident)
        apple = self.apple(ident)
        self.cert_kept = None
        self.step("Revoking the certificate")
        portal_mod.Portal(apple[0], apple[1]).revoke(self.team(ident).id, serial)
        log("certificates: revoked …%s" % serial[-6:])
        return "Certificate revoked."

    def signing_cert(self, serial="", ident=""):
        """The certificate BariStore signs with: the added certificate with
        this serial, else the Apple ID `ident`'s (made when there is
        none). With neither named there is no signer to guess at."""
        ent = next((c for c in certificates.load_all() if c.serial == serial), None) if serial else None
        if ent is not None:
            return portal_mod.DevCert(ent.cert_der, ent.key, ent.serial, "")
        if serial:
            raise TaskError("That certificate is no longer in BariStore.")
        if not ident:
            raise TaskError(certificates.NO_SIGNER)
        team = self.team(ident)
        kept = self.cert_kept
        if kept and kept[0] == team.id:
            log("certificate: the one the last install verified is used, no Apple")
            return kept[1]
        apple = self.apple(ident)
        self.step("Loading the signing certificate")
        cert = install.certificate(portal_mod.Portal(apple[0], apple[1]), team.id, self.asker())
        self.cert_kept = (team.id, cert)
        return cert

    def export_certificate(self, bscert, ident):
        """Setting › Apple ID › Certificates › Export: a .p12 with a new
        password (for LiveContainer's own import, or any other tool), shared
        from the page. `bscert`: the same file named .bscert, for BariStore on
        another device (owner, 1.4.3: a .p12 sent by AirDrop opens in
        Settings as a profile to install, not in BariStore)."""
        self.require_account(ident)
        cert = self.signing_cert(ident=ident)
        password = install.p12_password()
        data = p12.pkcs12(cert.der, cert.key, password, "BariStore")
        name, kind = (EXPORTS[1], "application/octet-stream") if bscert else (EXPORTS[0], "application/x-pkcs12")
        return {"name": name, "type": kind, "base64": base64.b64encode(data).decode(), "password": password}

    def import_certificate(self, p12_base64, password, ident):
        """Setting › Apple ID › Certificates › Import: a .p12 (or .bscert, the
        same file) exported where BariStore signs with it (another device with
        this Apple ID). Both sign with the same certificate then, and neither
        revokes the other's."""
        self.require_account(ident)
        try:
            data = base64.b64decode(p12_base64.strip(), validate=True)
        except ValueError:
            raise TaskError("That file is not a .p12.")
        cert, key = p12.open_p12(data, password)
        apple = self.apple(ident)
        self.cert_kept = None
        self.step("Checking the certificate with Apple")
        serial = portal_mod.Portal(apple[0], apple[1]).adopt(self.team(ident).id, cert, key)
        log("certificates: imported …%s; BariStore signs with it now" % serial[-6:])
        return ("BariStore signs with this certificate now, as the device it came from does, so neither revokes the "
                "other's. Apps installed here with another certificate are signed again at their next refresh.")

    # --- JIT, delete, pairing file ------------------------------------------------------------------

    def load_lc_apps(self, bundle_id):
        """The apps in the LiveContainer copy `bundle_id`, read on the device
        (lcapps.py); each copy's list is kept apart."""
        self.lc_entry(bundle_id)
        s = self.device()
        try:
            before = lcapps.saved_apps(bundle_id)
            afc = services.app_container(s, bundle_id, False)
            try:
                apps = lcapps.read(afc, before)
            finally:
                afc.close()
        finally:
            self._close_session(s)
        d = lcapps.save(bundle_id, apps)
        with self.lock:
            self.i["lc_apps"] = d

    def enable_jit(self, bundle_id, script=None):
        """JIT for an app BariStore installed: the developer disk image (once),
        then the app started under the debugger. `script`: the user's choice
        (Options of the app, `baristore openjit`), else saved for the app,
        else as StikDebug would (jit.choose)."""
        e = installed_app(bundle_id)
        if e is None:
            raise TaskError("BariStore did not install %s." % bundle_id)
        bundle_id = e.bundle_id
        chosen = script or state.settings()["jit_scripts"].get(bundle_id)
        s = self.jit_device()
        script = jit.choose(e.name, bundle_id, e.jit_requests, self.facts, chosen, e.jit_read)
        return self._start_jit(s, bundle_id, e.name, script)

    def enable_jit_lc(self, bundle_id, lc, script=None):
        """JIT for an app inside LiveContainer, in one tap (owner, 1.4.0-alpha.3):
        LiveContainer started under the debugger with the app as its `selected`
        one, as its own JIT launch does (lcapps.py), served as StikDebug serves
        it. `script`: the user's choice, else saved for the app ("lc:" and its
        identifier), else the script LiveContainer keeps for it (on a device
        with TXM, where LiveContainer hands it to StikDebug), else universal.js
        (LiveContainer's apps ask through its process)."""
        self.lc_entry(lc)
        s = self.jit_device()
        before = lcapps.saved_apps(lc)
        self.step("Reading LiveContainer")
        afc = services.app_container(s, lc, False)
        try:
            found = lcapps.find(afc, bundle_id, before)
            if found is not None:
                lcapps.give_container(afc, found[0]["folder"], found[0]["bundle_id"])
        finally:
            afc.close()
        if found is None:
            raise TaskError("LiveContainer does not have %s, or hides or locks it." % bundle_id)
        a, own_script = found
        chosen = script or state.settings()["jit_scripts"].get("lc:" + a["bundle_id"])
        if not chosen and own_script and (self.facts is None or jit.has_txm(self.facts)):
            return self._start_jit(s, lc, a["name"], jsjit.PREFIX, ["-selected", a["folder"]],
                                   ("LiveContainer's script for %s" % a["name"], own_script))
        script = jit.choose(a["name"], lc, [], self.facts, chosen)
        return self._start_jit(s, lc, a["name"], script, ["-selected", a["folder"]])

    def _start_jit(self, s, bundle_id, name, script, arguments=(), js=None):
        """The app started with `script` (an imported one read now; universal.js
        where scripts cannot run)."""
        if js is None and script.startswith(jsjit.PREFIX):
            js = (script[len(jsjit.PREFIX):], jsjit.source(script))
        if js is not None:
            if jsjit.usable():
                js = (js[0], js[1], self.facts is None or jit.has_txm(self.facts))
            else:
                log("jit: %s cannot run here: universal.js instead" % js[0])
                js, script = None, jit.UNIVERSAL_JS
        record = flow.load_record()
        page = object()     # JIT serving's own ledger page: a task's end never closes it
        def open_own():
            return self._register_session(self._open_session(record), owner=page)
        return jit.enable(s, open_own, bundle_id, name, self.step, script, arguments, js,
                          close_own=self._close_session)

    def jit_device(self):
        """The device, its developer disk image installed (asked once), for
        JIT: on Wi-Fi as 1.4.4 did, in Airplane Mode as it is, and off Wi-Fi
        on mobile data (the question asked once) in Airplane Mode, asked for
        (S27)."""
        off = self.mobile_data(near=True)
        if off and not jit.ddi_kept():
            self.ddi_download()
        s = self.jit_session()
        with self.lock:
            if self.i["setup"]["devmode"] is False:
                raise TaskError(DEVMODE_OFF)
        self.step("Checking the developer disk image")
        if jit.ddi_installed(s):
            return s
        if self.ddi_download():
            self._close_session(s)
            s = self.jit_session()      # Airplane Mode went off for the files: on again for the device
        self.ddi_install(s)
        # The debugger service appears with the image: ask RSD again.
        self._close_session(s)
        return self.jit_session()

    def jit_session(self):
        """The device for JIT: after Airplane Mode asked for (a task that went
        on off Wi-Fi), else as it is, on Wi-Fi or in Airplane Mode. A task the
        page started waits for the loopback VPN rather than fail (a
        Shortcut's command fails at once: NO_VPN)."""
        if self.on_mobile_data:
            return self.airplane(loopback=True)
        if threading.current_thread().name == "task" and self.page_task(self.task_request):
            self.wait_vpn()     # the page's button or a Home Screen icon: connect the loopback VPN, come back, it goes on
        return self.device(airplane=True, loopback=True)

    def ddi_download(self):
        """The disk image's files the first time, asked for (their size).
        Whether Airplane Mode went off for them (the device's session with it)."""
        if jit.ddi_kept():
            return False
        went = self.online(need=True)
        size = jit.ddi_download_size(store.client())
        if size <= 0:
            return went
        message = ("The first time, JIT needs Apple's developer disk image: about %d MB is downloaded once."
                   % ((size + 999999) // 1000000))
        if self.ask("choice", "Developer disk image", message, ["Download", "Cancel"]) != "Download":
            raise Cancelled("Cancelled: nothing was downloaded.")
        jit.ddi_files(store.client(), self.step)
        return went

    def ddi_install(self, s):
        """The disk image installed on the device's session `s`: with the
        ticket kept from Apple's last signing when it is for this nonce, this
        device and this image (the device may take it after a restart, with
        no Apple), else with a new one from Apple; off Wi-Fi that is Airplane
        Mode off for Apple and on again for the device."""
        identity, payloads = jit.ddi_files(store.client(), lambda m: None)
        self.step("Reading what Apple signs for this device")
        chip, nonce = jit.ddi_nonce(s, identity)
        kept = jit.kept_ticket(identity, chip, nonce)
        if kept is not None:
            self.step("Installing the developer disk image")
            try:
                jit.ddi_install(s, identity, payloads, kept[0])
                log("jit: disk image installed with the ticket kept since %s, no Apple" % kept[1])
                return
            except jit.JitError as e:
                log("jit: the device refused the kept ticket (%s): Apple signs again" % e)
                jit.forget_ticket()
        if netinfo.wifi_joined() is False:
            self.online(need=True)
        self.step("Asking Apple to sign the disk image for this device")
        ticket = jit.cryptex_ticket(store.client(), identity, chip, nonce)
        own = None
        if netinfo.wifi_joined() is False:
            own = s = self.airplane(again=True)
        try:
            self.step("Installing the developer disk image")
            jit.ddi_install(s, identity, payloads, ticket)
        finally:
            if own is not None:
                self._close_session(own)
        jit.keep_ticket(identity, chip, nonce, ticket)

    def places_seen(self, apps):
        """Where each installed app is on the device, kept in its record
        (`Installed.path`): a refresh tells another tool's reinstall from
        BariStore's own by it (issue 127). `apps`: installation_proxy's."""
        at = {a.get("CFBundleIdentifier"): a.get("Path") for a in apps if a.get("Path")}
        entries = install.installed()
        changed = [e for e in entries if at.get(e.bundle_id) and e.path != at[e.bundle_id]]
        if changed:
            for e in changed:
                e.path = at[e.bundle_id]
            try:
                install.save_installed(entries)
            except install.InstallError as e:
                log("apps: where they are could not be kept: %s" % e)

    def delete_app(self, bundle_id):
        """One session, one bounded wait, the record forgotten only once
        the device has answered (ucoooa, 2026-12-27): the step is said
        before the device is asked, Cancel is heard while it answers, and
        the device's list is read on the same session -- no second
        connection for the page to freeze behind."""
        self.step("Deleting")
        # Deleting needs only the device (issue 149): Wi-Fi direct as
        # always, on Wi-Fi as always; off Wi-Fi no internet is asked for,
        # the loopback carries it in Airplane Mode, as JIT goes.
        if flow.load_classic_record() and netinfo.direct_candidates():
            s = self.device()
        elif netinfo.wifi_joined() is not False:
            s = self.device()
        else:
            self.mobile_data(near=True)
            s = self.airplane(loopback=True) if self.on_mobile_data else self.device(airplane=True, loopback=True)
        try:
            try:
                services.uninstall(s, bundle_id, check=self.check_cancel)
            except Exception as e:
                # Already deleted on the Home Screen: the record goes too
                # (ucoooa, 2026-12-27), not a failure to tap again.
                if not any(w in str(e).lower() for w in
                           ("not installed", "no such", "does not exist", "not found", "unknown application")):
                    raise
                log("delete: %s is already gone from the device: its record is forgotten" % bundle_id)
            entries = install.installed()
            e = next((x for x in entries if x.bundle_id == bundle_id), None)
            install.save_installed([x for x in entries if x.bundle_id != bundle_id])
            if e and e.ipa_path not in stored_ipas():
                try:
                    os.remove(e.ipa_path)
                except OSError:
                    pass
            try:
                self.device_apps_seen(device_list(
                    services.installed_apps(s, check=self.check_cancel)), None)
            except Exception:
                pass
        finally:
            self._close_session(s)
        with self.lock:
            self.i["app_ids"] = {}
        return "Deleted."

    def quiet(self):
        """While no task runs, how many have run; None while one does."""
        return None if self.busy() else self.tasks

    def load_device_apps(self, s=None):
        own = s is None
        s, since = s or self.device(), self.quiet()
        try:
            listed = services.installed_apps(s)
            self.device_apps_seen(device_list(listed), since)
            if since is not None and since == self.quiet():
                self.places_seen(listed)
            if since is None or not install.installed():
                return
            # Another tool may have refreshed them since (issue 89).
            try:
                profiles = services.installed_profiles(s)
            except Exception as e:
                log("apps: the device's profiles could not be read: %s" % e)
                return
            entries = install.installed()
            newer = {e.bundle_id: e for e in install.renewed_elsewhere(entries, profiles)}
            if newer and since == self.quiet():
                log("apps: refreshed by another tool: %s" % ", ".join(e.name for e in newer.values()))
                at = {a.get("CFBundleIdentifier"): a.get("Path") for a in listed}
                for e in newer.values():
                    e.path = at.get(e.bundle_id) or e.path
                install.save_installed([newer.get(e.bundle_id, e) for e in entries])
        finally:
            if own:
                self._close_session(s)

    def device_apps_seen(self, listed, since):
        """The device's apps as the page gets them; BariStore's records of apps
        it no longer has are forgotten, unless a task ran `since` (quiet) they
        were asked for: an app installed meanwhile is not among them."""
        if since is not None and since == self.quiet():
            self.forget_missing([d["bundle_id"] for d in listed])
        with self.lock:
            self.i["device_apps"] = listed
            self.i["device_checked"] = True
        # Kept for the next start: off Wi-Fi the device cannot be asked, and the page offers Install to
        # LiveContainer only where LiveContainer is (it needs neither Wi-Fi nor the loopback VPN).
        try:
            state.write_private(state.path("device-apps.json"), json.dumps(listed))
        except OSError:
            pass

    def place_pairing(self, bundle_id):
        kind = next((e.kind for e in install.installed() if e.bundle_id == bundle_id), "")
        if not install.reads_pairing_file(kind):
            raise TaskError("This app does not read a pairing file.")
        s = self.device()
        try:
            record = flow.load_record()
            if record is None:
                raise TaskError("This device is not paired yet.")
            if not install.place_pairing_file(s, bundle_id, kind, record):
                raise TaskError("This app does not read a pairing file.")
        finally:
            self._close_session(s)
        return "Sent."

    def import_pairing(self, kind, data_base64):
        """Setting › Pairing › Import, either kind: the file is
        validated whole before anything is kept, so a refused file
        never replaces the record already there; the page re-checks
        as soon as the import lands."""
        from .pairing import identity
        if kind not in ("classic", "remote"):
            raise TaskError("Unknown pairing.")
        try:
            data = base64.b64decode(data_base64, validate=True)
        except ValueError:
            raise TaskError("The file was not received whole.")
        if kind == "classic":
            return self._import_classic_pairing(identity, data)
        return self._import_remote_pairing(identity, data)

    def _import_classic_pairing(self, identity, data):
        with self.lock:
            udid = self.i["setup"]["udid"]
        try:
            record = identity.ClassicPairingRecord.validate(data, udid)
        except identity.ClassicPairingError as e:
            raise TaskError(str(e))
        flow.save_classic_record(record)
        self._close_open_sessions(kind="classic")
        with self.lock:
            self.i["setup"]["classic_paired"] = True
            if record.udid and not self.i["setup"]["udid"]:
                self.i["setup"]["udid"] = record.udid
        return "Classic pairing imported. Direct connection is used first."

    def _import_remote_pairing(self, identity, data):
        try:
            record = identity.PairingRecord.validate(data)
        except identity.RemotePairingError as e:
            raise TaskError(str(e))
        flow.save_record(record)
        self._close_open_sessions(kind="remote")
        with self.lock:
            setup = self.i["setup"]
            setup["paired"] = True
            # An exported file carries no peer: what is already known
            # about this device stays known.
            if record.peer.udid:
                setup["udid"] = record.peer.udid
            if record.peer.name:
                setup["device_name"] = record.peer.name
        return "Remote pairing imported."

    def remove_pairing(self, kind):
        """Setting › Pairing: a pairing file removed, iPadn's row action.
        The other kind stays; its session goes with the file."""
        if kind not in ("classic", "remote"):
            raise TaskError("Unknown pairing.")
        path = flow.classic_record_path() if kind == "classic" else flow.record_path()
        try:
            os.remove(path)
        except OSError:
            pass
        self._close_open_sessions(kind=kind)
        with self.lock:
            self.i["setup"]["classic_paired" if kind == "classic" else "paired"] = False
        return "Pairing removed."

    def export_pairing(self):
        """Setting › Pairing › Export: the page shares the file."""
        record = flow.load_record()
        if record is None:
            raise TaskError("This device is not paired yet.")
        return {"name": "BariStore-Pairing.plist", "type": "application/x-plist",
                "base64": base64.b64encode(record.remote_only_xml()).decode()}

    def save_export(self, name, data_base64):
        """A file the page could not hand over (no share sheet in a-Shell's web
        view): saved where the Files app shows it."""
        name = os.path.basename(name)
        if name not in ("BariStore-Pairing.plist",) + EXPORTS:
            raise TaskError("Not a file BariStore exports.")
        try:
            data = base64.b64decode(data_base64, validate=True)
        except ValueError:
            raise TaskError("The file was not received whole.")
        with open(os.path.join(state.exports(), name), "wb") as f:
            f.write(data)
        return "Saved."

    # --- Setting ------------------------------------------------------------------------------------

    def add_certificate(self, p12_base64, password, profile_base64):
        """Setup's "Use a certificate" and Setting › Signing ›
        Add a certificate: a .p12 and its profile, checked and kept beside
        the Apple ID and the other certificates."""
        with self.lock:
            udid = self.i["setup"]["udid"]
        if not udid:
            raise TaskError("Pair this device first.")
        try:
            certificates.save(base64.b64decode(p12_base64, validate=True), password,
                                  base64.b64decode(profile_base64, validate=True), udid)
        except ValueError:
            raise TaskError("The files were not received whole.")
        except certificates.CertificateError as e:
            raise TaskError(str(e))
        with self.lock:
            self.i["setup"]["certificates"] = [e.json() for e in certificates.load_all()]
        return "Certificate added."

    def certificate_file(self, kind, data_base64):
        """A file picked for a certificate, checked as it is picked (E10)."""
        try:
            certificates.checked_file(kind, base64.b64decode(data_base64, validate=True))
        except ValueError:
            raise TaskError("The file was not received whole.")
        except certificates.CertificateError as e:
            raise TaskError(str(e))

    def tv_profile(self, serial, profile_base64="", remove=""):
        """Setting › Certificates › a certificate's Apple TV profile added
        or taken away (issue 129)."""
        try:
            if remove:
                certificates.remove_tv_profile(serial, remove)
                done = "removed"
            else:
                done = certificates.add_tv_profile(
                    serial, base64.b64decode(profile_base64, validate=True),
                    [d.about["udid"] for d in devices.everyone() if d.tv and d.about.get("udid")]).app_id
        except ValueError:
            raise TaskError("The file was not received whole.")
        except certificates.CertificateError as e:
            raise TaskError(str(e))
        with self.lock:
            self.i["setup"]["certificates"] = [e.json() for e in certificates.load_all()]
        return done

    def certificate_archive(self, data_base64):
        """Add a certificate from a .zip: its one .p12 and one profile, handed
        back to fill the page's two rows; the password is still typed there."""
        try:
            p12_name, p12_data, profile_name, profile = certificates.unpack_archive(
                base64.b64decode(data_base64, validate=True))
        except ValueError:
            raise TaskError("The file was not received whole.")
        except certificates.CertificateError as e:
            raise TaskError(str(e))
        return {"p12": base64.b64encode(p12_data).decode(), "p12_name": p12_name,
                "profile": base64.b64encode(profile).decode(), "profile_name": profile_name}

    def remove_certificate(self, serial):
        """Forgets one certificate; the apps it signed stay until its profile
        expires (or are signed again by the Apple ID at a refresh)."""
        if serial:
            self.hide_names()
            certificates.forget(serial)
        with self.lock:
            self.i["setup"]["certificates"] = [e.json() for e in certificates.load_all()]

    def hide_names(self):
        from . import doctor
        doctor.hide_names(self)

    def sign_out(self, ident):
        """The Apple ID `ident`, with its whole folder and its place in the
        App ID table; the other accounts stay as they are."""
        self.hide_names()
        if ident in [k.id for k in accounts.listed()]:
            accounts.forget(ident)
        elif ident:
            for name in ("account.plist", "certificates.json", "team"):
                try:
                    os.remove(state.mine(name, ident))
                except OSError:
                    pass
        with self.apple_lock:
            self.apple_pairs.pop(ident, None)
        self.cert_kept = None
        with self.lock:
            self.i["setup"]["signed_in"] = bool(accounts.listed())
            self.i["app_ids"].pop(ident, None)

    def clear_offline(self):
        with self.lock:
            self.built_gen = self.listed_gen = store.clear_catalog()
            self.i.update(catalog=[], imported=None, sources=store.sources(), catalog_rev=self.i["catalog_rev"] + 1)
            self.index_catalog(self.i["catalog"])
            self.catalog_at = 0
            self.refresh_again = False
        return "Offline sources cleared."

    def clear_cache(self):
        """Setting › Clear cache: pictures but installed apps' icons (kept
        until the app is deleted: ucoooa, 2026-12-30), the catalog copy and
        the IPAs no installed app is signed from. The stored IPAs stay: they
        have a button of their own (owner, 1.1.1)."""
        from . import icons
        freed = icons.clear(installed_icons())
        for name in ("catalog.json",):
            try:
                freed += os.path.getsize(state.path(name))
                os.remove(state.path(name))
            except OSError:
                pass
        stored = stored_ipas()
        freed += remove_ipas(lambda p: p not in stored, self.busy())
        log("cache: cleared %d MB" % (freed // 1000000))
        return "Freed %d MB." % ((freed + 500000) // 1000000)

    def clear_ipas(self):
        """Setting › Clear stored IPAs: the IPA each installed app was signed
        from, added ones too. The apps stay; Increased Memory Limit or a new
        icon then waits for their next update, a new certificate downloads a
        store app again, and an added one must be added again."""
        stored = stored_ipas()
        freed = remove_ipas(lambda p: p in stored, self.busy())
        log("cache: stored IPAs cleared, %d MB" % (freed // 1000000))
        return "Freed %d MB." % ((freed + 500000) // 1000000)

    def cache_sizes(self):
        from . import icons
        stored = stored_ipas()
        cache, ipas = icons.clearable_size(installed_icons()), 0
        for name in ("catalog.json",):
            try:
                cache += os.path.getsize(state.path(name))
            except OSError:
                pass
        d = state.path("ipas")
        for name in os.listdir(d) if os.path.isdir(d) else []:
            p = os.path.join(d, name)
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            if p in stored:
                ipas += size
            else:
                cache += size
        return cache, ipas

    def update(self):
        """Setting › Check for updates: the newest build from the branch, then
        the store starts again into it at the same address (the page reloads
        by itself)."""
        from . import update
        with self.lock:
            self.i["self"].update(state="updating", message="", kind="")
        try:
            version = update.download_and_replace(self.step, self.progress)
        except (Cancelled, gsa.Cancelled):
            with self.lock:
                self_state = self.i["self"]
                self_state.update(state="available" if self_state["version"] else "unknown",
                                  message="", kind="")
            raise
        except Exception as e:
            with self.lock:
                self.i["self"].update(state="error", kind="update", message=said(e))
            raise
        if version is None:
            with self.lock:
                self.i["self"].update(state="latest", version="", message="", kind="")
            return "Already up to date."
        with self.lock:
            self.i["self"].update(state="updated", version=version, message="", kind="")

        def restart():
            time.sleep(1.5)     # time for the page to see the task's end
            log("update: %s is installed; starting it" % version)
            if self.on_updated:
                self.on_updated()

        threading.Thread(target=restart, daemon=True).start()
        return "Updated to %s." % version


def saved_device_apps():
    """The device's apps as last seen (device_apps_seen), until it is asked again."""
    try:
        with open(state.path("device-apps.json"), "rb") as f:
            listed = json.load(f)
    except (OSError, ValueError):
        return []
    return [d for d in listed if isinstance(d, dict) and isinstance(d.get("bundle_id"), str)] \
        if isinstance(listed, list) else []


def device_list(apps):
    """The device's apps as the page gets them (whoever installed them: the
    page finds LiveContainer among them)."""
    out = []
    for d in apps:
        t = lambda k: d.get(k) if isinstance(d.get(k), str) else ""
        out.append({"bundle_id": t("CFBundleIdentifier"), "name": t("CFBundleDisplayName") or t("CFBundleName"),
                    "version": t("CFBundleShortVersionString"), "signer": t("SignerIdentity")})
    return out


# What installd says when it refuses an app for its signature, entitlements, identifiers, profile or extensions
# (ApplicationVerificationFailed, MismatchedApplicationIdentifierEntitlement, …), in lower case.
SIGNING_WORDS = ("verif", "entitlement", "identifier", "profile", "signature", "plugin", "extension", "appex")


def label_app_ids(ids, apps, entries, team=""):
    """What Apps says about each App ID. An app installed under a typed
    identifier is named as the App ID, "used by" the app; its
    extensions' App IDs, made under that App ID, are named as the app,
    "created under" the App ID. A free App ID under another says which."""
    def holds(b, i):
        """App `b` holds App ID `i` when it is it or lies under it: an App Store app com.x.y does not hold
        BariStore's own App ID com.x.y.TEAM, nor one under it (issue 63)."""
        if i == b:
            return True
        rest = i[len(b) + 1:]
        return i.startswith(b + ".") and not (team and (rest == team or rest.startswith(team + ".")))

    def holder(i):
        matches = [(b, n) for b, n in apps if holds(b, i)]
        return max(matches, key=lambda m: len(m[0])) if matches else None

    def app_id_name(i):
        return next((a.name for a in ids if a.identifier == i), None)

    def typed(b, app_name):
        e = next((x for x in entries if x.bundle_id == b), None)
        if e is not None:
            return bool(e.original_id) and not b.startswith(e.original_id)
        n = app_id_name(b)
        return n is not None and n.lower() != portal_mod.clean_name(app_name).lower()

    out = []
    for a in ids:
        h = holder(a.identifier)
        if h and h[0] == a.identifier:
            title, note, app = (a.name, "used by %s" % h[1], h[1]) if typed(*h) else (h[1], "", h[1])
        elif h:
            parent = app_id_name(h[0]) if typed(*h) else None
            title, note, app = h[1], "created under the %s App ID" % parent if parent else "extension", h[1]
        else:
            parents = [p for p in ids if a.identifier.startswith(p.identifier + ".")]
            parent = max(parents, key=lambda p: len(p.identifier)) if parents else None
            title, note, app = a.name, "under %s" % parent.name if parent else "", ""
        out.append({"identifier": a.identifier, "name": a.name, "expires": a.expires, "app": app, "title": title,
                    "note": note})
    return out


def save_team(ident, team):
    """The team file of `ident`: id, name, and whether it is free
    ("free"/"paid")."""
    try:
        state.write_private(state.mine("team", ident), "%s\n%s\n%s" % (team.id, team.name, "free" if team.free else "paid"))
    except OSError:
        pass


def installed_app(bundle_id):
    """The installed app named by its identifier as installed (with the team)
    or as published, in any case."""
    entries = install.installed()
    want = bundle_id.strip().lower()
    return next((e for e in entries if e.bundle_id.lower() == want), None) or next(
        (e for e in entries if e.original_id.lower() == want), None)


def saved_lc_app(bundle_id):
    """The LiveContainer app BariStore last read with this identifier (any
    case), with the copy it was read in ("lc"), or None. The shortcuts name
    no copy, so the first copy holding it answers (unchanged)."""
    for lc, kept in (lcapps.saved() or {}).items():
        a = next((a for a in kept["apps"] if a["bundle_id"].lower() == bundle_id.lower()), None)
        if a is not None:
            return {**a, "lc": lc}
    return None


def mark_task(title, retry):
    """The running task, kept in a file while it runs: a store that stops
    during it (iOS ended a-Shell, its window was closed, Ctrl-C) leaves the
    file, and the next start says so."""
    path = state.path("task-running")
    try:
        if title is None:
            os.remove(path)
        else:
            state.write_private(path, json.dumps({"title": title, "retry": retry}))
    except OSError:
        pass


def stopped_task():
    """The task the last run stopped during, as a failed one (its sheet shows
    why, with Try again), instead of a page that reconnects to a store that
    knows of no task."""
    path = state.path("task-running")
    try:
        with open(path, "rb") as f:
            saved = json.load(f)
        os.remove(path)
    except (OSError, ValueError):
        return None
    title = saved.get("title") if isinstance(saved, dict) else None
    if not isinstance(title, str):
        return None
    log("task: %s did not finish: BariStore stopped during it" % title)
    return {"title": ended(title, False), "step": "", "progress": None, "done": True, "next": None,
            "toast": False,
            "error": "BariStore stopped before this was done. %s" % held.WHY,
            "retry": saved.get("retry")}


def prune_files():
    """Drops the IPAs no installed app needs and broken downloads, and the
    icons chosen for no installed app, and what a module's work on an app left
    where a-Shell was closed in the middle of it. Files from the last hour stay: an
    install sheet may be open for one, or a failed install be tried again. A
    signed IPA left by a task that stopped goes too. Run while no task is."""
    from . import icons
    classic_mod.prune_temps()
    signed = install.signed_path()
    try:
        held_ones = [n for n in os.listdir(os.path.dirname(signed)) if n.startswith("signed-") and n.endswith(".ipa")]
    except OSError:
        held_ones = []
    for path in [signed] + [os.path.join(os.path.dirname(signed), n) for n in held_ones]:
        try:
            os.remove(path)
        except OSError:
            pass
    entries = install.installed() + devices.all_apps()
    keep = {e.ipa_path for e in entries}
    keep |= {os.path.join(icons.custom_dir(), n) for e in entries for n in (e.options.icon, e.custom_icon) if n}
    keep |= {os.path.join(libraries.folder(), n) for e in entries for n in e.options.libraries}
    hour_ago = time.time() - 3600
    freed = 0
    for d in (state.path("ipas"), icons.custom_dir(), libraries.folder()):
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
            p = os.path.join(d, name)
            try:
                st = os.stat(p)
                if st.st_mtime > hour_ago or p in keep:
                    continue
                os.remove(p)
                freed += st.st_size
            except OSError:
                pass
    for name in os.listdir(state.home()) if os.path.isdir(state.home()) else ():
        p = state.path(name)
        if name.startswith("package-") and os.path.isdir(p) and os.stat(p).st_mtime < hour_ago:
            state.remove_tree(p)
    if freed:
        log("cache: %d MB of IPAs no app needs removed" % (freed // 1000000))


def stored_ipas():
    """The IPAs installed apps are signed from, those on a module's devices too."""
    return {e.ipa_path for e in install.installed() + devices.all_apps()}


def installed_icons():
    """Installed apps' icon addresses, this device's and the other devices':
    their cached pictures are kept until the app is deleted (ucoooa,
    2026-12-30), as a local IPA's icon cannot be made again once its stored
    IPA is cleared. Clear cache, the cache cap and the size Clear cache
    shows all take this one list."""
    return [u for e in install.installed() + devices.all_apps()
            for u in (e.shown_icon(), e.icon_url) if u]


def remove_ipas(which, busy):
    """Deletes the files in ipas/ that `which` picks; while a task runs, those
    of the last hour stay (it may be using one). The bytes freed."""
    hour_ago = time.time() - 3600
    freed = 0
    d = state.path("ipas")
    for name in os.listdir(d) if os.path.isdir(d) else []:
        p = os.path.join(d, name)
        try:
            st = os.stat(p)
            if not which(p) or (busy and st.st_mtime > hour_ago):
                continue
            os.remove(p)
            freed += st.st_size
        except OSError:
            pass
    return freed


def dir_size(d):
    try:
        return sum(os.path.getsize(os.path.join(d, n)) for n in os.listdir(d))
    except OSError:
        return 0
