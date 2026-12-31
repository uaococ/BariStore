"""Signing with a certificate of the user's own instead of an Apple ID
(Setting › Certificates, owner, 1.2.4-alpha.2): a .p12 (its
certificate and key) and the .mobileprovision made for it, usually an
enterprise (in-house) profile for every device and every App ID of the team
(`TEAM.*`). Nothing is asked of Apple: the profile gives the team, the
entitlements and how long the apps last, so there is nothing to refresh until
it expires. Several can be kept beside an Apple ID (1.4.0, issue 41), each in
~/Documents/.baristore/enterprise/<its serial>/, readable by this app only;
the install asks which signs when there is more than one way."""

import io
import os
import time
import zipfile

from . import crypto, der, state
from .log import line as log
from .sign import bundle, codesign, p12

DIR = "enterprise"     # where certificates are kept: the folder keeps its old name, so none is lost
FILES = ("cert.der", "key.der", "profile.mobileprovision")
CERT = FILES[0]
NO_SIGNER = "Sign in to Apple ID or add a certificate first."


class CertificateError(Exception):
    pass


class Profile:
    """A provisioning profile: made for a team, for an App ID (one, or a
    wildcard; `no_app_id` when it names none) and for certificates. An
    App ID."""

    def __init__(self, data, no_app_id=""):
        self.data = data
        self.plist = bundle.profile_plist(data)
        ents = self.plist.get("Entitlements")
        self.entitlements = dict(ents) if isinstance(ents, dict) else {}
        teams = self.plist.get("TeamIdentifier")
        self.team = teams[0] if isinstance(teams, list) and teams and isinstance(teams[0], str) else ""
        app_id = self.entitlements.get("application-identifier")
        prefix = self.team + "."
        self.app_id = app_id[len(prefix):] if isinstance(app_id, str) and app_id.startswith(prefix) else no_app_id
        self.name = self.plist.get("Name") if isinstance(self.plist.get("Name"), str) else self.app_id
        self.expires = der.unix(self.plist.get("ExpirationDate"))
        platforms = self.plist.get("Platform")
        platforms = platforms if isinstance(platforms, list) else []
        self.tv = "tvOS" in platforms and "iOS" not in platforms
        self.other_platform = bool(platforms) and "tvOS" not in platforms

    def covers(self, udid):
        """Whether it is for every device, or lists this one."""
        listed = self.plist.get("ProvisionedDevices")
        return self.plist.get("ProvisionsAllDevices") is True or isinstance(listed, list) and any(
            isinstance(d, str) and d.lower() == udid.lower() for d in listed)

    @property
    def kind(self):
        """The profile's kind, as Apple names it: Enterprise (every device), Ad Hoc (the
        devices listed), Development (get-task-allow), else App Store."""
        if self.plist.get("ProvisionsAllDevices") is True:
            return "Enterprise"
        if isinstance(self.plist.get("ProvisionedDevices"), list) and self.plist["ProvisionedDevices"]:
            return "Development" if self.entitlements.get("get-task-allow") is True else "Ad Hoc"
        return "Development" if self.entitlements.get("get-task-allow") is True else "App Store"


class Added(Profile):
    """The certificate, its key and its own profile (`TEAM.*` when it names
    no one App ID); `name` is the certificate's."""

    def __init__(self, cert_der, key, profile):
        super().__init__(profile, "*")
        self.cert_der, self.key = cert_der, key
        self.team_name = self.plist.get("TeamName") if isinstance(self.plist.get("TeamName"), str) else self.team
        self.info = der.cert_info(cert_der)
        self.name = der.name_value(self.info.subject, "2.5.4.3") or "certificate"
        self.serial = self.info.serial.hex()
        self.tv_profiles = []       # tvOS profiles kept with it (`for_tv`), the widest App ID first

    def one_app(self):
        """A profile for one App ID (not `TEAM.*` or `TEAM.prefix.*`): every
        app is signed with that App ID's application-identifier, as Feather
        and zsign sign, each under an identifier of its own (iOS tells apps
        apart by CFBundleIdentifier, so they stay side by side)."""
        return not self.app_id.endswith("*")

    def for_tv(self, udid):
        """This certificate as it signs for the Apple TV `udid`: with the
        tvOS profile that covers it. Every bundle takes that one profile
        here (extension profiles are gone), so the widest App ID wins:
        `*`, then a prefix, then one app. Else its own profile, where
        that may cover it (issue 129)."""
        fit = [p for p in self.tv_profiles if p.covers(udid) and not 0 < p.expires < time.time()]
        if fit:
            return Added(self.cert_der, self.key, fit[0].data)
        if self.other_platform or not self.covers(udid):
            raise CertificateError("This certificate has no profile for this Apple TV.")
        return self

    def until(self, main, ids):
        """When an app signed now, `main` with the identifiers `ids` of its
        bundles, would end (0: no end)."""
        ends = [x for x in (self.expires, self.info.not_after) if x]
        return min(ends) if self.expires and ends else 0

    def json(self):
        ends = [x for x in (self.expires, self.info.not_after) if x]
        return {"memory": self.entitlements.get("com.apple.developer.kernel.increased-memory-limit") is True, "serial": self.serial, "name": self.name, "team": self.team, "team_name": self.team_name, "app_id": self.app_id, "type": self.kind,
                # The first of them to end: the certificate or its profile.
                "expires": min(ends) if self.expires and ends else 0,
                "tv_profiles": [{"app_id": p.app_id, "name": p.name, "expires": p.expires} for p in self.tv_profiles]}



def _read(folder):
    kept = []
    for name in FILES:
        with open(os.path.join(folder, name), "rb") as f:
            kept.append(f.read())
    cert, key, profile = kept
    ent = Added(cert, crypto.rsa_from_der(key), profile)
    tv_dir = os.path.join(folder, "tv")
    try:
        names = os.listdir(tv_dir)
    except OSError:
        names = []
    for name in names:
        try:
            with open(os.path.join(tv_dir, name), "rb") as f:
                ent.tv_profiles.append(Profile(f.read()))
        except (OSError, bundle.BundleError):
            continue
    ent.tv_profiles.sort(key=lambda p: (not p.app_id.endswith("*"), len(p.app_id)))
    return ent



def load_all():
    """The certificates the user added, the first added first."""
    root = state.path(DIR)
    try:
        names = os.listdir(root)
    except OSError:
        return []
    found = []
    for name in names:
        folder = os.path.join(root, name)
        try:
            found.append((os.stat(os.path.join(folder, CERT)).st_mtime, name, _read(folder)))
        except (OSError, ValueError, bundle.BundleError):
            continue
    return [e for _, _, e in sorted(found, key=lambda x: x[:2])]


def load(serial):
    """The certificate with this serial, or None."""
    return next((e for e in load_all() if e.serial == serial), None)


def checked_file(kind, data):
    """A file picked for a certificate, looked at before any password is
    asked (E10): a .p12 ("p12") or a provisioning profile ("profile")."""
    if kind == "p12":
        if not p12.is_p12(data):
            raise CertificateError("The certificate's file is not a .p12.")
        return
    try:
        plist = bundle.profile_plist(data)
    except bundle.BundleError:
        plist = None
    if not plist or not isinstance(plist.get("TeamIdentifier"), list):
        raise CertificateError("The profile's file is not a provisioning profile.")


def unpack_archive(data):
    """A .zip holding one .p12 and one .mobileprovision (owner, 2026-12-25):
    (p12 name, p12, profile name, profile), each checked as picked files are.
    Anything else in the archive is ignored; missing or doubled pieces are said."""
    try:
        pack = zipfile.ZipFile(io.BytesIO(data))
        names = [n for n in pack.namelist()
                 if not n.endswith("/") and not n.startswith("__MACOSX/")]
    except (zipfile.BadZipFile, OSError):
        raise CertificateError("That file is not a .zip archive.")
    found = {}
    for kind, suffix in (("p12", ".p12"), ("profile", ".mobileprovision")):
        hits = [n for n in names if n.lower().endswith(suffix)]
        if not hits:
            raise CertificateError("The archive has no %s." % suffix)
        if len(hits) > 1:
            raise CertificateError("The archive has more than one %s." % suffix)
        found[kind] = hits[0]
    try:
        p12_data = pack.read(found["p12"])
        profile = pack.read(found["profile"])
    except (KeyError, OSError, RuntimeError, zipfile.BadZipFile):
        raise CertificateError("That file is not a .zip archive.")
    checked_file("p12", p12_data)
    checked_file("profile", profile)
    base = lambda n: n.rsplit("/", 1)[-1]
    return base(found["p12"]), p12_data, base(found["profile"]), profile


def _fits(plist, cert, expires, udid):
    """A profile made for `cert`, not expired, covering this device."""
    listed = plist.get("DeveloperCertificates")
    if not isinstance(listed, list) or not any(bytes(c) == cert for c in listed if isinstance(c, (bytes, bytearray))):
        raise CertificateError("The profile was not made for this certificate.")
    if expires and expires < time.time():
        raise CertificateError("The profile has expired.")
    devices = plist.get("ProvisionedDevices")
    if plist.get("ProvisionsAllDevices") is not True and not (isinstance(devices, list) and udid in devices):
        raise CertificateError("The profile does not include this device.")


def save(p12_data, password, profile, udid):
    """Checks the .p12 and the profile belong together, are not expired and
    cover this device, then keeps them; the Enterprise."""
    checked_file("p12", p12_data)
    checked_file("profile", profile)
    try:
        cert, key = p12.open_p12(p12_data, password)
    except p12.P12Error as e:
        raise CertificateError(str(e))
    try:
        ent = Added(cert, key, profile)
    except (ValueError, bundle.BundleError) as e:
        raise CertificateError("That is not a provisioning profile (%s)." % e)
    if ent.info.not_after and ent.info.not_after < time.time():
        raise CertificateError("The certificate has expired.")
    _fits(ent.plist, cert, ent.expires, udid)
    if ent.tv:
        raise CertificateError("This profile is for an Apple TV. Add this device's first.")
    if not ent.team:
        raise CertificateError("The profile names no team.")
    folder = os.path.join(state.path(DIR), ent.serial)
    os.makedirs(folder, exist_ok=True)
    for name, data in zip(FILES, (cert, crypto.rsa_to_der(key), profile)):
        state.write_private(os.path.join(folder, name), data)
    log("certificate: a certificate added, for %s" % ("one App ID" if ent.one_app() else "any App ID"))
    return ent



def add_tv_profile(serial, data, tvs=()):
    """A tvOS profile kept with its certificate (issue 129), in place of
    one for the same App ID; the Profile. `tvs`: the Apple TVs paired
    here, which it must cover one of where any is known."""
    ent = load(serial)
    if ent is None:
        raise CertificateError("That certificate is no longer in BariStore.")
    checked_file("profile", data)
    try:
        p = Profile(data)
    except (ValueError, bundle.BundleError) as e:
        raise CertificateError("That is not a provisioning profile (%s)." % e)
    if not p.tv:
        raise CertificateError("That profile is not for an Apple TV.")
    if p.team != ent.team or not p.app_id:
        raise CertificateError("The profile is for another team.")
    listed = p.plist.get("DeveloperCertificates")
    if not isinstance(listed, list) or not any(bytes(c) == ent.cert_der for c in listed if isinstance(c, (bytes, bytearray))):
        raise CertificateError("The profile was not made for this certificate.")
    if p.expires and p.expires < time.time():
        raise CertificateError("The profile has expired.")
    if tvs and not any(p.covers(u) for u in tvs):
        raise CertificateError("The profile does not include your Apple TV.")
    folder = os.path.join(state.path(DIR), serial, "tv")
    os.makedirs(folder, exist_ok=True)
    state.write_private(os.path.join(folder, p.app_id.replace("/", "_") + ".mobileprovision"), data)
    log("certificate: a tvOS profile for %s added" % p.app_id)
    return p


def remove_tv_profile(serial, app_id):
    try:
        os.remove(os.path.join(state.path(DIR), serial, "tv", app_id.replace("/", "_") + ".mobileprovision"))
    except OSError:
        pass


def forget(serial=""):
    """One certificate (its serial), or every one."""
    state.remove_tree(os.path.join(state.path(DIR), serial) if serial else state.path(DIR))


def prepare_and_sign(ent, ipa_path, opts, previous, status, progress):
    """install.prepare_and_sign for the added certificate: the same
    reading and signing, every bundle with the one profile and its
    entitlements. A new app takes its own identifier, or the Bundle ID the
    user typed (`opts.custom_bundle_id`) exactly as typed; an app signed
    again keeps the identifier it has (`previous`, signed by this team: an
    app signed again by another team could not replace it, as its
    application-identifier would change). A LiveContainer copy keeps the
    identifier BariStore has always given copies. A `TEAM.prefix.*` profile
    only allows identifiers under its prefix, and that is said, never
    silently changed. A profile for a single App ID gives every bundle,
    extensions included, that App ID's application-identifier, as Feather
    and zsign sign."""
    from . import install
    prefix = "" if ent.one_app() else ent.app_id[:-1]
    if prefix and opts.custom_bundle_id and not previous and not opts.copy:
        # Said before the app is even read (official 1.7.6): the typed
        # Bundle ID is outside what this certificate's profile allows.
        # An app already installed keeps its identifier (`previous`): an
        # update or refresh is never stopped by this.
        typed = install.bundle_identifier(opts.custom_bundle_id)
        if not typed.startswith(prefix):
            raise CertificateError("This certificate only signs Bundle IDs that start with %s." % prefix)
    ipa, main = install.read_ipa(ipa_path, opts, ent.team, status, progress)
    apps = sorted((b for b in ipa.bundles() if b.kind != bundle.FRAMEWORK), key=lambda b: b.depth())
    kept = previous and (previous[1].get(main.dir) or previous[0])
    if kept:
        main_new = kept
    elif opts.copy:
        main_new = prefix + install.new_identifier(main.id, ent.team)
    elif opts.custom_bundle_id:
        main_new = install.bundle_identifier(opts.custom_bundle_id)
    else:
        main_new = main.id
    if prefix and not kept and not opts.copy and not main_new.startswith(prefix):
        raise CertificateError("This certificate only signs Bundle IDs that start with %s." % prefix)
    ids = install.identifiers(apps, main, main_new, previous[1] if previous else None)
    plan_bundles, ends = {}, [x for x in (ent.expires, ent.info.not_after) if x]
    for b in apps:
        # Every bundle with the certificate's one profile (ucoooa,
        # 2026-12-27: extension profiles of their own are gone).
        entitlements = dict(ent.entitlements)
        entitlements["application-identifier"] = "%s.%s" % (ent.team, ent.app_id if ent.one_app() else ids[b.dir])
        profile = ent.data
        entitlements["com.apple.developer.team-identifier"] = ent.team
        if b.dir == main.dir:
            install.wanted_entitlements(opts, entitlements)
        plan_bundles[b.dir] = bundle.Signing(ids[b.dir], profile, entitlements)
    try:
        chain = install.chain_for(ent.info)
    except install.InstallError:
        log("certificate: the certificate's issuer is no Apple CA BariStore knows; signing without a chain")
        chain = []
    plan = bundle.Plan(codesign.Identity(ent.cert_der, chain, ent.key, ent.team, ent.name), plan_bundles, {}, [])
    status("Signing")
    started = time.monotonic()
    kind = "" if opts.copy else install.kind_for(main.id, install.has_sidestore_framework(ipa))
    packing = bundle.sign(ipa, plan, install.signed_path(),
                          lambda n, t: progress("Signing %d%%" % (n * 100 // max(t, 1)), n * 100 // max(t, 1)))
    status("Packing the app")
    size = ipa.write(packing)
    log("install: signed with the added certificate and packed in %.1f s" % (time.monotonic() - started))
    memory = ent.entitlements.get(install.INCREASED_MEMORY) is True
    return install.Prepared(install.signed_path(), size, ids[main.dir], min(x for x in ends if x) if ent.expires else 0,
                            main.version, ids, memory, kind, ent.serial, packing.requests)
