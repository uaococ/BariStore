"""Signing with an enterprise certificate (no Apple ID): the .p12 and its
profile are checked (password, the profile names the certificate, not
expired, this device), kept, and an app with an extension is signed with the
profile's entitlements under BariStore's identifiers. A profile for one App
ID signs every app with that App ID's application-identifier, each under an
identifier of its own, so they stay side by side as with Feather (1.3.1 and
1.3.2 gave each app the App ID itself: every install replaced the last app).
An app signed by another team is installed anew beside its old copy.

    python3 -I tests/test_enterprise.py"""

import datetime
import os
import plistlib
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402
from baristore import app as app_mod, crypto, enterprise, install  # noqa: E402
from baristore.device import services  # noqa: E402
from baristore.sign import bundle, p12  # noqa: E402

UDID = "00008110-000A1B2C3D4E5F60"


def profile(cert, **change):
    d = {"TeamIdentifier": ["ENTTEAM123"], "TeamName": "Example Corp", "ProvisionsAllDevices": True,
         "DeveloperCertificates": [cert], "ExpirationDate": datetime.datetime.now(datetime.timezone.utc)
         + datetime.timedelta(days=300),
         "Entitlements": {"application-identifier": "ENTTEAM123.*", "keychain-access-groups": ["ENTTEAM123.*"],
                          "get-task-allow": False, "com.apple.developer.team-identifier": "ENTTEAM123"}}
    d.update(change)
    # A .mobileprovision is CMS around this plist; BariStore reads the plist from inside.
    return b"\x30\x80" + plistlib.dumps(d) + b"\x00\x00"


class Enterprise(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ident, _, _ = helpers.identity()
        cls.cert, cls.key = ident.leaf, ident.key
        cls.p12 = p12.pkcs12(cls.cert, cls.key, "secret", "Test")

    def tearDown(self):
        enterprise.forget()

    def test_refused(self):
        other, _, _ = helpers.identity()
        cases = [("wrong", profile(self.cert), "Wrong password for the .p12"),
                 ("secret", profile(other.leaf), "not made for this certificate"),
                 ("secret", profile(self.cert, ExpirationDate=datetime.datetime(2020, 1, 1)), "expired"),
                 ("secret", profile(self.cert, ProvisionsAllDevices=False, ProvisionedDevices=["other"]),
                  "does not include this device"),
                 ("secret", b"not a profile", "not a provisioning profile")]
        for password, prof, words in cases:
            with self.assertRaises(enterprise.EnterpriseError) as e:
                enterprise.save(self.p12, password, prof, UDID)
            self.assertIn(words, str(e.exception))
        self.assertEqual(enterprise.load_all(), [])
        # A profile that lists this device is fine.
        enterprise.save(self.p12, "secret", profile(self.cert, ProvisionsAllDevices=False,
                                                    ProvisionedDevices=[UDID]), UDID)

    def test_several(self):
        """Several certificates side by side (issue 41), the first added first; one forgotten leaves the others.
        1.3.x's one certificate, kept in enterprise/ itself, is taken into a folder of its own."""
        other, _, _ = helpers.identity()
        first = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        second = enterprise.save(p12.pkcs12(other.leaf, other.key, "pw", "Other"), "pw",
                                 profile(other.leaf, TeamName="Other Corp"), UDID)
        self.assertEqual([e.serial for e in enterprise.load_all()], [first.serial, second.serial])
        self.assertEqual(enterprise.load(second.serial).team_name, "Other Corp")
        enterprise.forget(first.serial)
        self.assertEqual([e.serial for e in enterprise.load_all()], [second.serial])
        enterprise.forget()
        root = os.path.join(helpers.os.environ["BARISTORE_HOME"], "enterprise")
        os.makedirs(root, exist_ok=True)
        for name, data in (("cert.der", self.cert), ("key.der", crypto.rsa_to_der(self.key)),
                           ("profile.mobileprovision", profile(self.cert))):
            with open(os.path.join(root, name), "wb") as f:
                f.write(data)
        self.assertEqual([e.serial for e in enterprise.load_all()], [first.serial])
        self.assertFalse(os.path.exists(os.path.join(root, "cert.der")))

    def test_signer(self):
        """What signs an installed app again, by the record's mark alone (ucoooa, 2026-12-26): a certificate
        app's own certificate, an Apple ID app's the Apple ID when one is signed in, else the first
        certificate for the update entries. No mark is a certificate app."""
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        store = app_mod.App()
        by_cert = install.Installed(original_id="com.a", name="A", version="1", ipa_path="x", cert_serial=ent.serial)
        by_apple = install.Installed(original_id="com.b", name="B", version="1", ipa_path="x", cert_serial="0a0b", signed_by_id=True)
        store.i["setup"]["signed_in"] = True
        certs = enterprise.load_all()
        self.assertEqual((store.signer_of(by_cert, certs), store.signer_of(by_apple, certs)), (ent.serial, "apple"))
        store.i["setup"]["signed_in"] = False
        self.assertEqual(store.signer_of(by_apple, certs), "")
        self.assertEqual([c["serial"] for c in store.snapshot()["setup"]["enterprise"]], [ent.serial])
        store.stop_enterprise(ent.serial)
        self.assertEqual((enterprise.load_all(), store.i["setup"]["enterprise"]), ([], []))

    def test_refresh_no_fallback(self):
        """A refresh answers to the signer that signed the app alone (ucoooa, 2026-12-26): certificate
        deleted or expired, signed out, another account -- said at once, no other signer called."""
        import time as time_mod
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        store = app_mod.App()
        called = []
        store.job = lambda signer="": called.append(signer)
        cert_app = install.Installed(bundle_id="com.a", name="A", cert_serial=ent.serial)
        apple_app = install.Installed(bundle_id="com.b", name="B", cert_serial="0a0b", signed_by_id=True, team="TEAM1")
        unmarked = install.Installed(bundle_id="com.c", name="C", cert_serial="0c0d")
        store.i["setup"].update(signed_in=True, team="TEAM1")
        # Unmarked is a certificate app; its certificate is not kept.
        with self.assertRaisesRegex(app_mod.TaskError, "Certificate deleted"):
            store.refresh([unmarked])
        # Signed out, then another account: the Apple ID app is not handed to a certificate.
        store.i["setup"]["signed_in"] = False
        with self.assertRaisesRegex(app_mod.TaskError, "Not signed in to Apple ID"):
            store.refresh([apple_app])
        store.i["setup"].update(signed_in=True, team="TEAM2")
        with self.assertRaisesRegex(app_mod.TaskError, "Apple ID changed"):
            store.refresh([apple_app])
        # Expired: the certificate's end is past.
        saved_until = enterprise.Enterprise.until
        enterprise.Enterprise.until = lambda self, main, ids: int(time_mod.time()) - 1
        try:
            with self.assertRaisesRegex(app_mod.TaskError, "Certificate expired"):
                store.refresh([cert_app])
        finally:
            enterprise.Enterprise.until = saved_until
        enterprise.forget(ent.serial)
        with self.assertRaisesRegex(app_mod.TaskError, "Certificate deleted"):
            store.refresh([cert_app])
        # Refresh all says the same two, as a single pill does (ucoooa, 2026-12-26).
        install.save_installed([apple_app])
        store.i["setup"]["signed_in"] = False
        with self.assertRaisesRegex(app_mod.TaskError, "Not signed in to Apple ID"):
            store.refresh_all()
        store.i["setup"].update(signed_in=True, team="TEAM2")
        with self.assertRaisesRegex(app_mod.TaskError, "Apple ID changed"):
            store.refresh_all()
        install.save_installed([])
        self.assertEqual(called, [], "no signer is ever called in another's place")
        # Opening writes nothing: a snapshot leaves the records file as it was.
        install.save_installed([unmarked])
        before = open(install.registry_path(), "rb").read()
        store.snapshot()
        self.assertEqual(open(install.registry_path(), "rb").read(), before)
        install.save_installed([])

    def test_kept_and_signs(self):
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        again = enterprise.load(ent.serial)
        self.assertEqual((again.team, again.team_name, again.app_id), ("ENTTEAM123", "Example Corp", "*"))
        self.assertGreater(again.json()["expires"], 0)
        self.assertEqual(oct(os.stat(os.path.join(helpers.os.environ["BARISTORE_HOME"], "enterprise", ent.serial,
                                                  "key.der")).st_mode & 0o777), "0o600")
        info = lambda id_, exe: plistlib.dumps({"CFBundleIdentifier": id_, "CFBundleExecutable": exe,
                                                "CFBundleShortVersionString": "1.0"})
        src = os.path.join(helpers.scratch("ent"), "a.ipa")
        # Its code asks for JIT as StikDebug's universal.js answers (brk #0xf00d); a brk #0x69's bytes off an
        # instruction's boundary are no request.
        code = bytearray(helpers.macho(0x8000))
        code[0x2000:0x2004] = b"\xa0\x01\x3e\xd4"
        code[0x3001:0x3005] = b"\x20\x0d\x20\xd4"
        helpers.make_ipa(src, [("Payload/A.app/Info.plist", info("com.a", "A"), 0o644),
                               ("Payload/A.app/A", bytes(code), 0o755),
                               ("Payload/A.app/PlugIns/W.appex/Info.plist", info("com.a.widget", "W"), 0o644),
                               ("Payload/A.app/PlugIns/W.appex/W", helpers.macho(0x8000), 0o755)])
        prepared = enterprise.prepare_and_sign(again, src, install.Options(False, False, ""), None,
                                               lambda s: None, lambda s, p: None)
        self.assertEqual(prepared.main_id, "com.a")
        self.assertEqual(prepared.ids["Payload/A.app/PlugIns/W.appex"], "com.a.widget")
        self.assertEqual(prepared.cert_serial, ent.serial)
        self.assertEqual(prepared.requests, ["universal"])
        with zipfile.ZipFile(prepared.path) as z:
            self.assertIsNone(z.testzip())
            self.assertIn("Payload/A.app/embedded.mobileprovision", z.namelist())
            plist = plistlib.loads(z.read("Payload/A.app/PlugIns/W.appex/Info.plist"))
            self.assertEqual(plist["CFBundleIdentifier"], "com.a.widget")
            binary = z.read("Payload/A.app/A")
        ents = helpers.blob_at(binary, 5)
        self.assertIn(b"ENTTEAM123.com.a", ents)
        self.assertIn(b"keychain-access-groups", ents)

    def test_requests_read_from_a_kept_ipa(self):
        # Apps 1.3.2 signed: their code is read from the IPA BariStore kept, thin or fat (its 64-bit slice).
        code = bytearray(helpers.macho(0x8000))
        code[0x5000:0x5004] = b"\x20\x0d\x20\xd4"
        info = plistlib.dumps({"CFBundleIdentifier": "com.a", "CFBundleExecutable": "A"})
        for binary, found in ((bytes(code), {"legacy"}), (helpers.fat(bytes(code)), {"legacy"}),
                              (helpers.fat(helpers.armv7(), bytes(code)), {"legacy"}),
                              (helpers.macho(0x8000), set())):
            src = os.path.join(helpers.scratch("ent-read"), "a.ipa")
            helpers.make_ipa(src, [("Payload/A.app/Info.plist", info, 0o644), ("Payload/A.app/A", binary, 0o755)])
            self.assertEqual(bundle.jit_requests(src), found)

    def test_one_app_id_profile(self):
        ent = enterprise.save(self.p12, "secret", profile(self.cert, Entitlements={
            "application-identifier": "ENTTEAM123.com.example.one"}), UDID)
        self.assertEqual(ent.app_id, "com.example.one")
        info = lambda id_, exe: plistlib.dumps({"CFBundleIdentifier": id_, "CFBundleExecutable": exe})
        src = os.path.join(helpers.scratch("ent1"), "a.ipa")
        helpers.make_ipa(src, [("Payload/A.app/Info.plist", info("com.a", "A"), 0o644),
                               ("Payload/A.app/A", helpers.macho(0x8000), 0o755),
                               ("Payload/A.app/PlugIns/W.appex/Info.plist", info("com.a.widget", "W"), 0o644),
                               ("Payload/A.app/PlugIns/W.appex/W", helpers.macho(0x8000), 0o755)])
        prepared = enterprise.prepare_and_sign(ent, src, install.Options(False, False, ""), None,
                                               lambda s: None, lambda s, p: None)
        self.assertEqual(prepared.main_id, "com.a")
        self.assertEqual(prepared.ids["Payload/A.app/PlugIns/W.appex"], "com.a.widget")
        self.assertEqual(bundle.peek(prepared.path).id, "com.a")
        # Every bundle, the extension too, with the profile in it and its App ID, as Feather and zsign sign.
        with zipfile.ZipFile(prepared.path) as z:
            for d, exe in (("Payload/A.app/", "A"), ("Payload/A.app/PlugIns/W.appex/", "W")):
                self.assertIn(d + "embedded.mobileprovision", z.namelist())
                ents = helpers.blob_at(z.read(d + exe), 5)
                self.assertIn(b"ENTTEAM123.com.example.one", ents)
                self.assertNotIn(b"ENTTEAM123.com.a", ents)
        # Removing them stays the user's choice.
        bare = enterprise.prepare_and_sign(ent, src, install.Options(True, False, ""), None,
                                           lambda s: None, lambda s, p: None)
        with zipfile.ZipFile(bare.path) as z:
            self.assertFalse(any("PlugIns" in n for n in z.namelist()))
        # An app 1.3.2 installed under the App ID itself keeps it (the same application-identifier).
        again = enterprise.prepare_and_sign(ent, src, install.Options(False, False, ""),
                                            ("com.example.one", {"Payload/A.app": "com.example.one"}),
                                            lambda s: None, lambda s, p: None)
        self.assertEqual(again.main_id, "com.example.one")

    def test_the_profile_kind(self):
        """Enterprise, Ad Hoc, Development or App Store, from the profile itself."""
        kind = lambda **change: enterprise.Profile(profile(self.cert, **change)).kind
        self.assertEqual(kind(), "Enterprise")
        self.assertEqual(kind(ProvisionsAllDevices=False, ProvisionedDevices=[UDID]), "Ad Hoc")
        self.assertEqual(kind(ProvisionsAllDevices=False, ProvisionedDevices=[UDID],
                              Entitlements={"application-identifier": "ENTTEAM123.*",
                                            "get-task-allow": True}), "Development")
        self.assertEqual(kind(ProvisionsAllDevices=False), "App Store")

    def test_prefix_profile(self):
        # Nothing is made up to fit the prefix: the app's own identifier is
        # outside it, and that is said; a typed one under it signs.
        ent = enterprise.save(self.p12, "secret", profile(self.cert, Entitlements={
            "application-identifier": "ENTTEAM123.com.example.*"}), UDID)
        self.assertFalse(ent.one_app())
        with self.assertRaises(enterprise.EnterpriseError):
            enterprise.prepare_and_sign(ent, app_ipa("com.a", "A"), install.Options(False, False, ""), None,
                                        lambda s: None, lambda s, p: None)
        prepared = enterprise.prepare_and_sign(ent, app_ipa("com.a", "A"),
                                               install.Options(custom_bundle_id="com.example.a"), None,
                                               lambda s: None, lambda s, p: None)
        self.assertEqual(prepared.main_id, "com.example.a")

    def test_one_app_id_profile_installs_side_by_side(self):
        device = {}                      # identifier -> name: iOS keeps one app per identifier
        real = services.install, services.installed_apps
        self.addCleanup(lambda: (setattr(services, "install", real[0]), setattr(services, "installed_apps", real[1]),
                                 install.save_installed([])))
        services.install = lambda session, path, status, licence=None: device.__setitem__(bundle.peek(path).id,
                                                                            bundle.peek(path).name)
        services.installed_apps = lambda session: [{"CFBundleIdentifier": k, "CFBundleName": v}
                                                   for k, v in device.items()]
        store, asked = app_mod.App(), []
        store.device = lambda *a, **k: None
        store.i["device_apps"] = []
        store.ask = lambda kind, title, message, options: asked.append((title, message))

        def job():
            ent = enterprise.load_all()[0]
            j = app_mod.Job(None, None, None, UDID, "device", ent)
            j.team = type("Team", (), {"id": ent.team, "name": ent.team_name})()
            return j

        def put(id_, name, j=None):
            entry = next((e for e in install.installed() if e.original_id == id_), None) or \
                install.Installed(original_id=id_, name=name, version="1.0", ipa_path="x")
            return store.sign_and_install(j or job(), app_ipa(id_, name), install.Options(False, False, ""), entry)

        enterprise.save(self.p12, "secret", profile(self.cert, Entitlements={
            "application-identifier": "ENTTEAM123.app.one"}), UDID)
        self.assertNotIn("First trust", put("com.a", "A"),
                         "a certificate's first install says no trusting step (owner, 2026-12-23)")
        self.assertFalse(store.task_hold, "and its done square dismisses itself")
        done = put("com.b", "B")
        self.assertNotIn("First trust", done)
        put("com.b", "B")                # the same app again: the same identifier
        self.assertEqual(asked, [])
        self.assertEqual(device, {"com.a": "A", "com.b": "B"})
        self.assertEqual(sorted((x.name, x.bundle_id) for x in install.installed()),
                         [("A", "com.a"), ("B", "com.b")])
        # An app an Apple ID signed (another team): iOS would refuse it under that identifier with another
        # application-identifier, so it is installed anew and its old copy is to be deleted.
        old = install.Installed(original_id="com.c", name="C", version="1.0", ipa_path="x",
                                bundle_id="com.c.APPLETEAM1", team="APPLETEAM1", ids={"Payload/C.app": "com.c.APPLETEAM1"})
        install.save_installed(install.installed() + [old])
        device["com.c.APPLETEAM1"] = "C"
        j = job()
        self.assertIn("Delete its old copy.", put("com.c", "C", j))
        self.assertEqual(j.moved, ["C"])
        self.assertEqual(device["com.c"], "C")
        self.assertEqual(sorted(x.bundle_id for x in install.installed()),
                         ["com.a", "com.b", "com.c"])


class Certificates(unittest.TestCase):
    """The one Bundle ID rule for a certificate (the app's own, or the typed
    one exactly), extension profiles (feature 12), a certificate's files
    looked at before the password (E10)."""

    @classmethod
    def setUpClass(cls):
        ident, _, _ = helpers.identity()
        cls.cert, cls.key = ident.leaf, ident.key
        cls.p12 = p12.pkcs12(cls.cert, cls.key, "secret", "Test")

    def tearDown(self):
        enterprise.forget()

    def sign(self, ent, opts, previous=None):
        info = lambda id_, exe: plistlib.dumps({"CFBundleIdentifier": id_, "CFBundleExecutable": exe})
        src = os.path.join(helpers.scratch("keep"), "a.ipa")
        helpers.make_ipa(src, [("Payload/A.app/Info.plist", info("com.a", "A"), 0o644),
                               ("Payload/A.app/A", helpers.macho(0x8000), 0o755),
                               ("Payload/A.app/PlugIns/W.appex/Info.plist", info("com.a.widget", "W"), 0o644),
                               ("Payload/A.app/PlugIns/W.appex/W", helpers.macho(0x8000), 0o755)])
        return enterprise.prepare_and_sign(ent, src, opts, previous, lambda s: None, lambda s, p: None)

    def test_the_original_identifier_kept(self):
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        prepared = self.sign(ent, install.Options())
        self.assertEqual((prepared.main_id, prepared.ids["Payload/A.app/PlugIns/W.appex"]), ("com.a", "com.a.widget"))
        with zipfile.ZipFile(prepared.path) as z:
            self.assertIn(b"ENTTEAM123.com.a", helpers.blob_at(z.read("Payload/A.app/A"), 5))
        # An app installed before under BariStore's identifier keeps it on an update.
        self.assertEqual(self.sign(ent, install.Options(), ("com.a.ENTTEAM123", {"Payload/A.app": "com.a.ENTTEAM123"})).main_id,
                         "com.a.ENTTEAM123")
        # An older record's keep_id is read and ignored, and not written back.
        self.assertNotIn("keep_id", install.Options.of({"keep_id": True}).json())
        # Two switches (owner, 2026-12-24): an old record's one switch read as both, then kept apart.
        old = install.Options.of({"remove_extensions": True})
        self.assertEqual((old.remove_extensions, old.remove_watch), (True, True))
        apart = install.Options(remove_extensions=True, remove_watch=False)
        self.assertEqual(install.Options.of(apart.json()).remove_watch, False)
        # A profile for a prefix the app is not under: said, nothing made up.
        enterprise.forget()
        ent = enterprise.save(self.p12, "secret", profile(self.cert, Entitlements={
            "application-identifier": "ENTTEAM123.com.example.*"}), UDID)
        with self.assertRaises(enterprise.EnterpriseError):
            self.sign(ent, install.Options())

    def test_a_typed_bundle_id(self):
        # Exactly as typed, nothing appended; the extension follows it. An
        # update keeps the identifier the copy has, typed or not.
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        opts = install.Options(custom_bundle_id="org.example.mine")
        self.assertEqual(self.sign(ent, opts, ("com.a.ENTTEAM123", {"Payload/A.app": "com.a.ENTTEAM123"})).main_id,
                         "com.a.ENTTEAM123")
        prepared = self.sign(ent, opts)
        self.assertEqual((prepared.main_id, prepared.ids["Payload/A.app/PlugIns/W.appex"]),
                         ("org.example.mine", "org.example.mine.widget"))
        with zipfile.ZipFile(prepared.path) as z:
            self.assertIn(b"ENTTEAM123.org.example.mine", helpers.blob_at(z.read("Payload/A.app/A"), 5))
        self.assertEqual(install.Options.of(opts.json()).custom_bundle_id, "org.example.mine")
        self.assertEqual(install.Options.of({}).custom_bundle_id, "")
        entry = install.Installed(bundle_id="org.example.mine", options=opts)
        self.assertEqual(entry.signing_options().custom_bundle_id, "org.example.mine")
        for bad in ("mine", ".org.example", "org..example", "org.example.", "org.ex ample"):
            with self.assertRaises(install.InstallError):
                self.sign(ent, install.Options(custom_bundle_id=bad))
        # A prefix profile: under its prefix it signs, outside it is said.
        enterprise.forget()
        ent = enterprise.save(self.p12, "secret", profile(self.cert, Entitlements={
            "application-identifier": "ENTTEAM123.com.example.*"}), UDID)
        self.assertEqual(self.sign(ent, install.Options(custom_bundle_id="com.example.mine")).main_id,
                         "com.example.mine")
        with self.assertRaises(enterprise.EnterpriseError) as e:
            self.sign(ent, install.Options(custom_bundle_id="org.example.mine"))
        self.assertIn("only allows Bundle IDs starting with com.example.", str(e.exception))
        # A profile for one App ID: the typed identifier, its application-identifier.
        enterprise.forget()
        ent = enterprise.save(self.p12, "secret", profile(self.cert, Entitlements={
            "application-identifier": "ENTTEAM123.app.one"}), UDID)
        prepared = self.sign(ent, install.Options(custom_bundle_id="org.example.mine"))
        self.assertEqual(prepared.main_id, "org.example.mine")
        with zipfile.ZipFile(prepared.path) as z:
            self.assertIn(b"ENTTEAM123.app.one", helpers.blob_at(z.read("Payload/A.app/A"), 5))

    def test_installs_over_another_tools_copy(self):
        # Owner, 2026-12-25: an app another tool installed under the same
        # identifier (same certificate) is installed over, not refused, and
        # BariStore records it as its own.
        real = services.install, services.installed_apps
        self.addCleanup(lambda: (setattr(services, "install", real[0]), setattr(services, "installed_apps", real[1]),
                                 install.save_installed([])))
        installed = []
        services.install = lambda session, path, status, licence=None: installed.append(bundle.peek(path).id)
        services.installed_apps = lambda session: [{"CFBundleIdentifier": "com.a", "CFBundleName": "A"}]
        store = app_mod.App()
        store.device = lambda *a, **k: None
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        j = app_mod.Job(None, None, None, UDID, "device", ent)
        j.team = type("Team", (), {"id": ent.team, "name": ent.team_name})()
        entry = install.Installed(original_id="com.a", name="A", version="1.0", ipa_path="x")
        store.sign_and_install(j, app_ipa("com.a", "A"), install.Options(), entry)
        self.assertEqual(installed, ["com.a"])
        self.assertEqual(entry.bundle_id, "com.a")
        # A typed identifier still installs beside it, exactly as typed.
        entry2 = install.Installed(original_id="com.a", name="A", version="1.0", ipa_path="x")
        store.sign_and_install(j, app_ipa("com.a", "A"), install.Options(custom_bundle_id="org.example.a"), entry2)
        self.assertEqual(installed, ["com.a", "org.example.a"])

    def test_another_teams_copy_is_said(self):
        # iOS refusing another team's copy: the clear message, for a
        # certificate and for an Apple ID alike; other refusals untouched.
        store = app_mod.App.__new__(app_mod.App)
        entry = install.Installed(original_id="com.a", bundle_id="com.a.TEAM123456", name="A")
        refused = services.ServiceError("install failed: MismatchedApplicationIdentifierEntitlement")
        for enterprise_job in (object(), None):
            job = app_mod.Job(None, None, None, UDID, "device", enterprise_job)
            with self.assertRaises(app_mod.TaskError) as e:
                store.taken_refused(job, refused, install.Options(), entry, True)
            self.assertIn("A is already on this device under the Bundle ID com.a.TEAM123456, "
                          "signed by another team", str(e.exception))
        job = app_mod.Job(None, None, None, UDID, "device", None)
        store.taken_refused(job, services.ServiceError("install failed: DeviceLocked"),
                            install.Options(), entry, True)   # not converted: no raise
        store.taken_refused(job, refused, install.Options(copy="LiveContainer2"), entry, True)
        store.taken_refused(job, refused, install.Options(), entry, False)   # an update, not new

    def test_extension_profiles(self):
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        soon = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=12)     # before the certificate

        def ext(app_id, **change):
            return profile(self.cert, Name="Ext " + app_id, ExpirationDate=soon, Entitlements={
                "application-identifier": "ENTTEAM123." + app_id, "com.apple.security.application-groups": ["group.x"],
                "com.apple.developer.team-identifier": "ENTTEAM123"}, **change)

        other, _, _ = helpers.identity()
        for data, words in ((ext("com.a.widget", TeamIdentifier=["OTHER12345"]), "another team"),
                            (profile(other.leaf), "not made for this certificate"),
                            (ext("com.a.widget", ProvisionsAllDevices=False, ProvisionedDevices=["x"]), "this device"),
                            (b"\x89PNG", "not a provisioning profile")):
            with self.assertRaises(enterprise.EnterpriseError) as e:
                enterprise.add_extension_profile(ent.serial, data, UDID)
            self.assertIn(words, str(e.exception))
        enterprise.add_extension_profile(ent.serial, ext("com.a.*"), UDID)
        enterprise.add_extension_profile(ent.serial, ext("com.a.widget"), UDID)
        enterprise.add_extension_profile(ent.serial, ext("com.a.widget"), UDID)        # in place of the same
        again = enterprise.load(ent.serial)
        self.assertEqual([p.app_id for p in again.extensions], ["com.a.widget", "com.a.*"])
        self.assertEqual(again.for_extension("com.a.widget").app_id, "com.a.widget")
        self.assertEqual(again.for_extension("com.a.other").app_id, "com.a.*")
        self.assertIsNone(again.for_extension("org.b.widget"))
        listed = again.json()
        self.assertEqual(listed["expires"], int(soon.timestamp()))          # the first to end
        self.assertEqual([x["app_id"] for x in listed["extensions"]], ["com.a.widget", "com.a.*"])
        # Kept: the extension signed with its own (its entitlements, its profile), the app with the certificate's.
        prepared = self.sign(again, install.Options())
        self.assertEqual(prepared.expires, int(soon.timestamp()))
        with zipfile.ZipFile(prepared.path) as z:
            w = helpers.blob_at(z.read("Payload/A.app/PlugIns/W.appex/W"), 5)
            a = helpers.blob_at(z.read("Payload/A.app/A"), 5)
            self.assertIn(b"group.x", w)
            self.assertNotIn(b"group.x", a)
            self.assertIn(b"Ext com.a.widget", z.read("Payload/A.app/PlugIns/W.appex/embedded.mobileprovision"))
            self.assertNotIn(b"Ext ", z.read("Payload/A.app/embedded.mobileprovision"))
        # A typed identifier (com.a.ENTTEAM123.widget): the wildcard's, not com.a.widget's.
        prepared = self.sign(again, install.Options(custom_bundle_id="com.a.ENTTEAM123"))
        with zipfile.ZipFile(prepared.path) as z:
            self.assertIn(b"Ext com.a.*", z.read("Payload/A.app/PlugIns/W.appex/embedded.mobileprovision"))
        enterprise.remove_extension_profile(ent.serial, "com.a.widget")
        self.assertEqual([p.app_id for p in enterprise.load(ent.serial).extensions], ["com.a.*"])

    def test_files_looked_at_before_the_password(self):
        enterprise.checked_file("p12", self.p12)
        enterprise.checked_file("profile", profile(self.cert))
        with open(os.path.join(helpers.ROOT, "baristore", "icon.png"), "rb") as f:
            png = f.read()
        for kind, data, words in (("p12", png, "not a .p12"), ("p12", b"", "not a .p12"),
                                  ("profile", png, "not a provisioning profile"),
                                  ("profile", b"\x30\x80" + plistlib.dumps({"Name": "x"}), "not a provisioning profile")):
            with self.assertRaises(enterprise.EnterpriseError) as e:
                enterprise.checked_file(kind, data)
            self.assertIn(words, str(e.exception))
        # Saving says so before it tries the password.
        with self.assertRaises(enterprise.EnterpriseError) as e:
            enterprise.save(png, "wrong", profile(self.cert), UDID)
        self.assertEqual(str(e.exception), "The certificate's file is not a .p12.")

    def test_certificate_archive(self):
        import io
        def pack(files):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as z:
                for name, data in files:
                    z.writestr(name, data)
            return out.getvalue()
        good = pack([("cert/a.p12", self.p12), ("cert/b.mobileprovision", profile(self.cert)),
                     ("notes.txt", b"hi"), ("__MACOSX/._a.p12", b"x")])
        self.assertEqual(enterprise.unpack_archive(good),
                         ("a.p12", self.p12, "b.mobileprovision", profile(self.cert)))
        for files, words in (([("a.p12", self.p12)], "no .mobileprovision"),
                             ([("b.mobileprovision", profile(self.cert))], "no .p12"),
                             ([("a.p12", self.p12), ("c.p12", self.p12),
                               ("b.mobileprovision", profile(self.cert))], "more than one .p12")):
            with self.assertRaises(enterprise.EnterpriseError) as e:
                enterprise.unpack_archive(pack(files))
            self.assertIn(words, str(e.exception))
        with self.assertRaises(enterprise.EnterpriseError):
            enterprise.unpack_archive(b"not a zip")


def app_ipa(id_, name):
    src = os.path.join(helpers.scratch("ent-" + name), name + ".ipa")
    info = plistlib.dumps({"CFBundleIdentifier": id_, "CFBundleExecutable": name, "CFBundleName": name,
                           "CFBundleShortVersionString": "1.0"})
    helpers.make_ipa(src, [("Payload/%s.app/Info.plist" % name, info, 0o644),
                           ("Payload/%s.app/%s" % (name, name), helpers.macho(0x8000), 0o755)])
    return src


if __name__ == "__main__":
    unittest.main()
