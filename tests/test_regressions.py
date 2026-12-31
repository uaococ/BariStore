"""Regression checks for catalog changes, interrupted writes and report previews."""

import os
from pathlib import Path
import shutil
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers
from baristore import app, doctor, install, lcapps, state, store, validate, web

URL = "https://source.example/apps"


def source(name="A", url=URL):
    v = dict(version="2.0.0", downloadURL=url + "/app.ipa")
    a = dict(name=name, bundleIdentifier="example.app", versions=[v])
    apps = store.parse_source({"apps": [a]}, store.source(url, name))[1]
    return dict(url=url, name=name, identifier=name, apps=apps, at=100)


class Changes(unittest.TestCase):
    def setUp(self):
        folder = helpers.scratch()
        self.addCleanup(shutil.rmtree, folder)
        env = patch.dict(os.environ, BARISTORE_HOME=folder)
        env.start()
        self.addCleanup(env.stop)
        store.save_sources([])
        self.app = app.App(reading=True)

    def test_missing_apps_are_visible_without_becoming_refresh_targets(self):
        team = "TESTTEAM01"
        from baristore import accounts
        from baristore.apple import gsa
        ident = accounts.new("")
        gsa.Account(email="me@example.com", ident=ident).save()
        state.write_private(state.mine("team", ident), team + "\nMe\nfree")
        lc = install.Installed(bundle_id="com.kdt.livecontainer." + team, name="LiveContainer")
        install.save_installed([lc])
        games = [dict(bundle_id="org.nxnative.%s.%s" % (n, team), name="Pokémon Legends: " + name)
                 for n, name in enumerate(["Arceus", "Z-A"])]
        apps = games + [dict(bundle_id=lc.bundle_id, name=lc.name), dict(bundle_id="other.app", name="Other")]
        self.app.i["device_apps"] = apps  # saved list before the first device check
        self.assertEqual(self.app.snapshot()["other_apps"], [])
        self.app.device_apps_seen(apps + games, self.app.quiet())
        snap = self.app.snapshot()
        self.assertEqual(snap.get("other_apps", []), games)
        self.assertEqual([e["bundle_id"] for e in snap["installed"]], [lc.bundle_id])
        self.app.i["app_ids"] = {"a" * 16: {"list": [dict(identifier="other.app", app="Other"),
                                                     dict(identifier="not.installed", app="")]}}
        self.assertEqual(self.app.snapshot()["other_apps"], games + apps[-1:])
        self.app.i["app_ids"] = {}
        self.app.device_apps_seen(apps[2:], self.app.quiet())
        self.assertEqual(self.app.snapshot()["other_apps"], [])

    def test_a_lost_reply_is_checked_on_the_device(self):
        """A new app, an update and a reinstall of the same build alike (issues 87 and 94): once iOS has put it there
        it is recorded; one that did not come fails, and nothing is ever sent twice."""
        from unittest.mock import Mock
        from baristore.device import services
        from baristore.device.tcp import TcpError
        bid = "org.nxnative.game.TESTTEAM01"
        entry = install.Installed(bundle_id=bid, name="Game", ipa_version="1", ipa_build="2")
        prepared = Mock(path=state.path("test.ipa"), size=100, main_id=bid)
        shell = dict(CFBundleIdentifier="a.shell", Path="/A")
        found = lambda path, build="2": dict(CFBundleIdentifier=bid, CFBundleVersion=build, Path=path,
                                             CFBundleShortVersionString="1", ProfileValidated=True)
        lost = TcpError("the tunnel closed")
        for name, new, answers, came in (
                ("new, once iOS is done", True, [[shell], lost, [shell], [shell, found("/1")]], True),
                ("update", False, [[shell, found("/1", "1")], [shell, found("/1", "1")], [shell, found("/2")]], True),
                ("the same build again", False, [[shell, found("/1")], [shell, found("/2")]], True),
                ("the same build never came", False, [[shell, found("/1")]] + [[shell, found("/1")]] * 9, False),
                ("no list before", False, [lost, [shell, found("/2")]], False)):
            with self.subTest(name), patch.object(app, "CONFIRM_EVERY", 0.01), patch.object(app, "CONFIRM_FOR", 0.05), \
                    patch.object(services, "install", side_effect=services.InstallUnconfirmed()) as send, \
                    patch.object(services, "clear_staging") as clear, \
                    patch.object(self.app, "device", return_value=object()), \
                    patch.object(services, "installed_apps", side_effect=answers + [answers[-1]] * 99):
                install.save_installed([])
                ready = app.Ready(entry, prepared, install.Options(), new, None)
                job = app.Job(object(), None, None, "", "")
                if came:
                    self.app._put(job, ready)
                    clear.assert_called_once()
                else:
                    with self.assertRaises(services.InstallUnconfirmed):
                        self.app._put(job, ready)
                send.assert_called_once()
                self.assertEqual([e.bundle_id for e in install.installed()], [bid] if came else [])

    def test_another_tools_refresh_is_seen(self):
        """iLoader X or SideStore renewed an app's profiles (issue 89): Apps shows until when they last now. One of
        another certificate or an older one changes nothing; the date shown is the app's own profile's (issue 116)."""
        import datetime
        import plistlib
        from baristore import der
        from baristore.device import services
        (ident, _, _), (other, _, _) = helpers.identity(), helpers.identity()
        serial = der.read(der.cert_info(ident.leaf).serial)[0].content.hex().upper().lstrip("0")

        def profile(app_id, day, cert=ident.leaf):
            return b"\x30\x80" + plistlib.dumps({
                "DeveloperCertificates": [cert], "Entitlements": {"application-identifier": "TEAM." + app_id},
                "ExpirationDate": datetime.datetime.fromtimestamp(day * 86400, datetime.timezone.utc)
                .replace(tzinfo=None)}) + b"\0\0"

        entry = lambda bid, **kw: install.Installed(bundle_id=bid, name=bid, team="TEAM", cert_serial=serial,
                                                    expires=6 * 86400, **kw)
        install.save_installed([
            entry("lc", options=install.Options(main_profile=True), ids={"a": "lc", "b": "lc.share"}),
            entry("two", ids={"a": "two", "b": "two.widget"}), entry("half", ids={"a": "half", "b": "half.widget"}),
            entry("old"), entry("theirs")])
        profiles = [b"junk", profile("lc", 5), profile("lc", 8), profile("two", 9), profile("two.widget", 8),
                    profile("half", 9), profile("old", 3), profile("theirs", 9, other.leaf)]
        with patch.object(self.app, "device", return_value=object()), \
                patch.object(services, "installed_apps", return_value=[
                    dict(CFBundleIdentifier=e.bundle_id) for e in install.installed()]), \
                patch.object(services, "installed_profiles", return_value=profiles) as listed:
            self.app.load_device_apps()
            days = {e.bundle_id: e.expires // 86400 for e in install.installed()}
            self.assertEqual(days, {"lc": 8, "two": 9, "half": 9, "old": 6, "theirs": 6})
            listed.side_effect = services.ServiceError("no")
            self.app.load_device_apps()

    def test_lc_link_is_not_an_installation(self):
        raw = "livecontainer://livecontainer-launch?bundle-name=Demo +.app&container-folder-name=Work"
        self.assertTrue(web.action(self.app, dict(action="lc_link_add", url=raw, label="Demo"), None)["ok"])
        snapshot = self.app.snapshot()
        link, = snapshot["lc_links"]
        self.assertEqual(set(link), {"id", "name"})
        self.assertEqual(link["name"], "Demo")
        self.assertIsNone(snapshot["lc_apps"])
        with patch.object(self.app, "open_app", return_value=True) as launch:
            self.assertTrue(web.action(self.app, dict(action="lc_link_open", id=link["id"]), None)["ok"])
            launch.assert_called_once_with(raw.replace(" +", "%20%2B"))
            self.assertTrue(web.action(self.app, dict(action="lc_link_remove", id=link["id"]), None)["ok"])
            self.assertFalse(web.action(self.app, dict(action="lc_link_open", id=link["id"]), None)["ok"])
            launch.assert_called_once()
        self.assertEqual(lcapps.bookmarks(), [])

    def test_lc_link_containers_deduplication(self):
        base = "livecontainer://livecontainer-launch?bundle-name=A.app"
        lcapps.add_bookmark(base, "")
        self.assertEqual(lcapps.bookmarks()[0]["name"], "A")
        lcapps.add_bookmark(base, "Personal")
        lcapps.add_bookmark(base.replace("=A", "=%41"), "")
        lcapps.add_bookmark(base + "&container-folder-name=2", "Work")
        self.assertCountEqual([i["name"] for i in lcapps.bookmarks()], ["Personal", "Work"])

    def test_lc_link_rejects_unrelated_actions_and_paths(self):
        prefix = "livecontainer://livecontainer-launch?bundle-name="
        for url in ["", "https://example.org", "livecontainer://install?bundle-name=A.app",
                    prefix + "Demo", prefix + "A.app&jit=true", prefix + "A.app&open-url=example",
                    prefix + "A.app&bundle-name=B.app", prefix + "A.app#x", prefix + "%FF.app",
                    prefix + "../A.app", prefix + "%2Ftmp.app", prefix + "A.app&container-folder-name=..",
                    prefix + "A.app&container-folder-name=%252f", prefix + "A.app%26x.app"]:
            with self.subTest(url=url):
                self.assertFalse(web.action(self.app, dict(action="lc_link_add", url=url), None)["ok"])
        self.assertEqual(lcapps.bookmarks(), [])

    def test_lc_link_rechecked_at_launch(self):
        link = "livecontainer://livecontainer-launch?bundle-name=A.app"
        lcapps.add_bookmark(link, "")
        key = lcapps.bookmarks()[0]["id"]
        path = Path(state.path("lc-links.json"))
        path.write_text(path.read_text().replace("A.app", "B.app"))
        with self.assertRaises(ValueError):
            lcapps.bookmark_url(key)
        path.write_text('{"%s":null}' % key)
        lcapps.add_bookmark(link, "Demo")
        self.assertEqual(lcapps.bookmark_url(key), link)

    def test_offer_replaced_at_same_index(self):
        store.add(URL, read=source())
        store.add(URL + "B", read=source("B", URL + "B"))
        self.app.sources_changed()
        token = self.app.catalog()["apps"][0]["versions"][0]["offer"]
        store.set_off(URL, True)
        self.app.sources_changed()
        with self.assertRaises(app.TaskError):
            self.app.selected("example.app", 0, token)

    def test_change_during_download(self):
        store.add(URL, read=source())
        self.app.sources_changed()
        entry = install.Installed(name="A", bundle_id="example.app.team", original_id="example.app",
                                  version="1.0.0", store_key="example.app", origin=URL)
        install.save_installed([entry])
        token = self.app.updates()[0]["offer"]

        def change(v):
            self.app.i["catalog"][0]["versions"][0]["url"] += "?other"
            return "test.ipa"

        with patch.object(self.app, "fetch", change), patch.object(self.app, "sign_and_install") as sign:
            with self.assertRaises(app.TaskError):
                self.app.update_one(None, entry.bundle_id, expected=token)
            sign.assert_not_called()
        self.assertEqual(install.installed()[0].version, "1.0.0")

    def test_stale_refresh(self):
        store.add(URL, read=source())

        def replace(url, client):
            store.remove(url)
            store.add(url, read=source("B"))
            return source()

        with patch.object(store, "read_source", replace):
            self.assertEqual(store.refresh().listed[0]["name"], "B")
        self.assertEqual(store.kept(URL)["name"], "B")

    def test_clear_during_refresh(self):
        store.add(URL, read=source())

        def clear(url, client):
            self.app.clear_offline()
            return source()

        with patch.object(store, "read_source", clear):
            self.assertIsNone(store.refresh())
        self.assertIsNone(store.kept(URL))
        self.assertEqual(store.sources()[0]["url"], URL)
        self.assertEqual(self.app.catalog()["apps"], [])

    def test_disk_full(self):
        save = state.write_private

        def full(target, value):
            if target.endswith("sources.json"):
                raise OSError("disk full")
            save(target, value)

        with patch.object(state, "write_private", full):
            with self.assertRaises(store.SourceError):
                store.add(URL, read=source())
        self.assertFalse(store.sources())
        self.assertIsNone(store.kept(URL))

    def test_retry_record_only(self):
        entry = install.Installed(bundle_id="example.app", name="A")
        with patch.object(install.services, "install") as send:
            with patch.object(state, "write_private", side_effect=OSError("disk full")):
                with self.assertRaises(install.RegistryError):
                    install.install_signed(None, state.path("test.ipa"), entry, None)
            self.app.pending_records[entry.bundle_id] = (entry, None)
            self.app.save_records()
            send.assert_called_once()
        self.assertEqual(install.installed()[0].name, "A")
        self.assertFalse(self.app.pending_records)

    def test_cache_identity(self):
        v = source()["apps"][0]["versions"][0]
        self.assertNotEqual(store.cache_path(v), store.cache_path(dict(v, sha256="1" * 64)))

    def test_signature_refresh_wrong_build(self):
        path = state.path("test.ipa")
        Path(path).touch()
        entry = install.Installed(ipa_path=path, ipa_version="1", ipa_build="2", original_id="example.app")
        with patch.object(app.bundle, "peek") as peek, patch.object(self.app, "sign_and_install") as sign:
            peek.return_value.id = entry.original_id
            peek.return_value.version = "1"
            peek.return_value.build = "3"
            with self.assertRaises(app.TaskError):
                self.app.resign(app.Job(None, None, None, "", ""), entry)
            sign.assert_not_called()

    def test_a_version_another_tool_installed_is_not_replaced(self):
        entry = install.Installed(bundle_id="a.T", ipa_path=__file__, ipa_version="1.0", ipa_build="1", original_id="a")
        for there, kept in (("2.0", False), ("1.0", True), ("0.9", True), ("", True)):
            job = app.Job(object(), None, None, "", "")
            with patch.object(app.services, "installed_apps", return_value=[
                    {"CFBundleIdentifier": "a.T", "CFBundleShortVersionString": there}]), \
                    patch.object(app.bundle, "peek", return_value=Mock(id="a", version="1.0", build="1")), \
                    patch.object(self.app, "sign_and_install", return_value="signed") as sign:
                if kept:
                    self.assertEqual(self.app.resign(job, entry), "signed")
                else:
                    with self.assertRaisesRegex(app.TaskError, "outside BariStore"):
                        self.app.resign(job, entry)
                    sign.assert_not_called()

    def test_a_new_tunnel_before_an_install_when_the_first_is_gone(self):
        from baristore.device.tcp import TcpError
        dead, new, sent = object(), object(), []

        def apps(session):
            if session is dead:
                raise TcpError("the tunnel closed: the connection closed")
            return []
        entry = install.Installed(bundle_id="a.T", name="A", original_id="a")
        prepared = Mock(path="x", size=1, main_id="a.T")
        self.app.i["task"] = {"done": False, "step": "", "progress": None, "note": ""}
        job = app.Job(dead, None, Mock(), "", "")
        with patch.object(app.services, "installed_apps", apps), patch.object(self.app, "device", return_value=new), \
                patch.object(app.install, "install_signed", lambda session, *a: sent.append(session)):
            self.app._put(job, app.Ready(entry, prepared, install.Options(), True, ""))
            self.app._put(job, app.Ready(entry, prepared, install.Options(), True, ""))
        self.assertEqual(sent, [new, new])

    def test_every_ask_opens_its_own_session(self):
        # No reuse (ucoooa, 2026-12-25): even while a task runs, an
        # ask opens a new session of its own, never the task's.
        made = [Mock(kind="remote", udid="u", properties={}) for _ in range(2)]
        self.app.check_route = lambda *a, **k: None
        with patch.object(app.flow, "load_classic_record", return_value=None), \
                patch.object(app.flow, "load_record", return_value=object()), \
                patch.object(app.session_mod, "override_endpoint", return_value=None), \
                patch.object(app.session_mod, "searching", return_value=None), \
                patch.object(app.services, "developer_mode", return_value=True), \
                patch.object(self.app, "_open_session", side_effect=made), self.app.busy_lock:
            self.assertIs(self.app.device(wait=False), made[0])
            self.assertIs(self.app.device(wait=False), made[1])
        self.app._close_open_sessions()
        for session in made:
            session.close.assert_called_once()

    def test_a_list_read_before_an_install_ended_forgets_nothing(self):
        install.save_installed([install.Installed(bundle_id="old", name="Old")])
        done, ended = threading.Event(), threading.Event()

        def job(a):
            install.save_installed(install.installed() + [install.Installed(bundle_id="new", name="New")])
            done.set()
            return "New is installed."

        def listed(session):
            # iOS answers, then the install starts and ends before the answer is handled.
            self.assertTrue(self.app.spawn("Installing", None, job))
            done.wait(5)
            while self.app.busy():
                ended.wait(0.01)
            return [{"CFBundleIdentifier": "old"}]
        with patch.object(self.app, "device", return_value=object()), patch.object(app.services, "installed_apps", listed):
            self.app.load_device_apps()
        self.assertEqual([e.bundle_id for e in install.installed()], ["old", "new"])

    def test_a_late_tunnel_is_closed(self):
        go, closed = threading.Event(), threading.Event()
        with self.assertRaisesRegex(app.TaskError, "slow"):
            app._bounded(lambda: go.wait(5) and "tunnel", 0.05, "slow", lambda late: late == "tunnel" and closed.set())
        go.set()
        self.assertTrue(closed.wait(5))

    def test_a_dropped_connection_is_said_in_words(self):
        from baristore.device.tcp import TcpError

        def job(a):
            raise TcpError("the device closed the connection")
        self.app.spawn("Deleting", None, job)
        while self.app.busy() or not self.app.i["task"]:
            time.sleep(0.01)
        self.assertEqual(self.app.i["task"]["error"], app.session_mod.NO_ANSWER)

    def test_update_all_goes_on_after_a_new_sign_in(self):
        listed = [dict(bundle_id=i, name=i, offer="o" + i) for i in ("a", "b")]
        install.save_installed([install.Installed(bundle_id=i, name=i) for i in ("a", "b")])
        asked, updated = [], []

        def update_one(job, bundle_id, expected=None, later=False):
            if bundle_id == "b" and not asked:
                ended = app.gsa.SessionEnded("Apple ended the saved sign-in.")
                ended.ident = "a" * 16       # as App.apple/Portal mark whose sign-in ended
                raise ended
            updated.append(bundle_id)
            listed[:] = [u for u in listed if u["bundle_id"] != bundle_id]
        self.app.updates = lambda *a: list(listed)
        self.app.jobs = lambda download=False: ((lambda e: Mock(cellular=False, later=False)), {})
        self.app.update_one, self.app.sign_in_again = update_one, lambda ident, renew: asked.append(1)
        self.app.i["task"] = {"done": False, "title": ""}
        self.assertEqual(self.app.run_job(lambda a: a.update_all({"a": "oa", "b": "ob"})), "1 app updated.")
        self.assertEqual((asked, updated), ([1], ["a", "b"]))
        with self.assertRaisesRegex(app.TaskError, "no longer offered"):
            listed[:] = [dict(bundle_id="c", name="c", offer="new")]
            self.app.update_all({"c": "old"})

    def test_a_command_reads_the_answer_of_a_task_closed_on_the_page(self):
        from baristore import main
        self.app.i["task"] = dict(done=True, started_ms=int(time.time() * 1000) + 5, error="", step="Done well.",
                                  title="Refreshed", progress=None)
        self.app.dismiss_task()
        store_ = Mock()
        store_.ask.side_effect = lambda path, *a, **kw: {"ok": True} if path == "api/action" else self.app.snapshot()
        said = []
        with patch.object(main, "say", said.append), patch.object(main, "progress"):
            self.assertEqual(main.follow_there(store_, {}, "Couldn't refresh the apps"), 0)
            self.assertEqual(said, ["Done well."])
            # Gone without a trace, or another task in its place: it ends too.
            now = int(time.time() * 1000) + 1000
            shown = iter([dict(task=dict(done=False, started_ms=now, step="", title="", progress=None)),
                          dict(task=dict(done=False, started_ms=now + 9, step="", title="", progress=None))])
            store_.ask.side_effect = lambda path, *a, **kw: {"ok": True} if path == "api/action" else next(shown)
            self.assertEqual(main.follow_there(store_, {}, "Couldn't refresh the apps"), 1)

    def test_kept_ipas_follow_the_apps_folder(self):
        os.makedirs(state.path("ipas"))
        Path(state.path("ipas"), "a.ipa").touch()
        gone = "/private/var/mobile/Containers/Data/Application/OLD/Documents/.baristore/ipas/"
        install.save_installed([install.Installed(bundle_id="a", ipa_path=gone + "a.ipa"),
                                install.Installed(bundle_id="b", ipa_path=gone + "b.ipa")])
        self.assertEqual([e.ipa_path for e in install.installed()], [gone + "a.ipa", gone + "b.ipa"])  # no guessing (ucoooa, 2026-12-27)

    def test_forgotten_names_leave_the_log(self):
        from baristore import log
        self.app.i["setup"].update(device_name="Jane's phone", udid="00008101-ABC")
        from baristore import accounts as accounts_mod
        from baristore.apple import gsa as gsa_mod
        ident = accounts_mod.new("")
        gsa_mod.Account(email="jane@example.com", first_name="Jane", last_name="Doe", ident=ident).save()
        state.write_private(state.mine("team", ident), "SECRETTEAM\nJane Doe\nfree")
        log.rewrite(str)        # the file another test's folder had is let go of
        log.line("signed com.a.SECRETTEAM for Jane Doe on Jane's phone")
        self.app.sign_out(ident)
        log.line("after")
        text = state.read_text("baristore.log")
        self.assertIn("signed com.a.[hidden] for [hidden] on [hidden]", text)
        self.assertNotIn("SECRETTEAM", text + "".join(log.recent()))
        self.assertIn("after", text)

    def test_livecontainer_variants(self):
        for name in ("A", "Enhanced"):
            store.add(URL + name, read=source(name, URL + name))
        self.app.sources_changed()
        d = {"lc": {"apps": [{"bundle_id": "example.app", "version": "1"}]}}
        choices = lcapps.with_updates(d, self.app.catalog()["apps"])["lc"]["apps"][0]["update"]["choices"]
        self.assertEqual({v["name"] for v in choices}, {"A", "Enhanced"})
        self.assertEqual(len({v["offer"] for v in choices}), 2)

    def test_version_precedence(self):
        versions = ["1.0.0-alpha", "1.0.0-alpha.2", "1.0.0-alpha.10", "1.0.0-rc.1", "1.0.0"]
        for a, b in zip(versions, versions[1:]):
            self.assertTrue(store.newer({"version": b}, a))
            self.assertFalse(store.newer({"version": a}, b))
        self.assertFalse(store.newer({"version": "1.0.0+4"}, "1.0.0"))

    def test_time_zones(self):
        self.assertGreater(store._when("2026-12-15T22:30:00Z"),
                           store._when("2026-12-16T01:00:00+03:00"))

    def test_package(self):
        package = os.path.join(helpers.ROOT, "baristore")
        validate.check(package)
        exists = os.path.isfile
        with patch.object(os.path, "isfile", lambda p: not p.endswith("/page/store.js") and exists(p)):
            with self.assertRaises(ValueError):
                validate.check(package)

    def test_public_log_text(self):
        text = doctor.public(self.app, "https://user:pass@host.example/secret/data?x=1")
        self.assertEqual(text, "https://host.example/…")

    def test_source_pages_slimmed(self):
        page = Path(helpers.ROOT, "baristore", "page")
        sources = (page / "sources.js").read_text()
        nav = (page / "nav.js").read_text()
        base = (page / "base.css").read_text()
        for gone in ("srcimport", "exportSources", "sourcesIn", "Remove source"):
            self.assertNotIn(gone, sources + nav)
        self.assertIn("srcMiddle(s.url)", sources)
        self.assertIn("copyText(this.dataset.url)", sources)
        self.assertNotIn(".rowacts { position: absolute; inset: 0; display: flex; justify-content: flex-end; background:", base)
        self.assertIn(".swipe.full .rowacts .del { flex: 1;", base)

    def test_certificates_page_cards_and_no_suggested(self):
        page = Path(helpers.ROOT, "baristore", "page")
        options = (page / "setting.js").read_text()
        sources = (page / "sources.js").read_text()
        nav = (page / "nav.js").read_text()
        base = (page / "base.css").read_text()
        self.assertNotIn("VIEWS.certificate =", options)
        self.assertNotIn("Suggested", sources)
        self.assertNotIn("suggested", sources)
        self.assertIn('pageHtml(t("Certificates")', options)
        self.assertIn('class="circ addplus" onclick="push({kind:\'certificate_add\'})"', options)
        self.assertIn('confirmCertificateRemove(this.dataset.serial)', options)
        self.assertEqual(options.count("copyLine(t("), 5)  # serial first (ucoooa, 2026-12-26)
        self.assertIn(".rowacts { position: absolute; inset: -1px 0;", base)
        self.assertIn(".card > .swipe:only-child { border-radius: 20px; }", base)
        self.assertNotIn("inset: 1px 0", base)
        self.assertIn(".swipe > .slide {", base)
        self.assertNotIn('certificate: ["serial"]', nav)

    def test_file_access_option(self):
        from baristore import install
        import plistlib, tempfile
        page = Path(helpers.ROOT, "baristore", "page")
        store_js = (page / "store.js").read_text()
        options_js = (page / "setting.js").read_text()
        self.assertLess(store_js.index('opt:file_access'), store_js.index('opt:remove_extensions'))
        self.assertLess(options_js.index('"file_access"'), options_js.index('"remove_extensions"'))
        self.assertLess(store_js.index('t("Rename App")'), store_js.index('t("Change Bundle ID")'))
        # Rename shows the current name on the second line, like Change Bundle ID (ucoooa, 2027-01-01).
        self.assertIn('<div class="muted small ell" dir="auto">${esc(o.rename || app.name)}</div>', store_js)
        self.assertNotIn('navRow("renameApp()"', store_js)
        self.assertFalse(install.Options.of({}).file_access is not None)
        self.assertFalse(install.Options(file_access=False).json()["file_access"])
        for chosen, brought, want in ((True, False, True), (False, True, None), (None, True, True)):
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "a.ipa")
                info = {"CFBundleIdentifier": "com.example.a", "CFBundleExecutable": "A",
                        "CFBundleName": "A", "CFBundlePackageType": "APPL"}
                if brought:
                    info["UIFileSharingEnabled"] = True
                    info["LSSupportsOpeningDocumentsInPlace"] = True
                    # The document browser key shows the folder too.
                    info["UISupportsDocumentBrowser"] = True
                helpers.make_ipa(path, [("Payload/A.app/Info.plist", plistlib.dumps(info), 0o644),
                                        ("Payload/A.app/A", b"\xcf\xfa\xed\xfe" + b"\0" * 64, 0o755)])
                ipa, main = install.read_ipa(path, install.Options(file_access=chosen), "TEAM",
                                             lambda *_: None, lambda *_: None)
                self.assertEqual(main.info.get("UIFileSharingEnabled"), want)
                self.assertEqual(main.info.get("LSSupportsOpeningDocumentsInPlace"), want)
                if chosen is None:
                    self.assertTrue(main.info["UISupportsDocumentBrowser"])
                else:
                    self.assertNotIn("UISupportsDocumentBrowser", main.info)


if __name__ == "__main__":
    unittest.main()
