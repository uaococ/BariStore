"""main 1.2.3's own unit tests for what the a-Shell build shares with it:
sources and the catalog, install's identifiers and LiveContainer's
certificate URL, Use main profile (one App ID for an app and its extensions,
against a portal played here), App ID labels, anisette claims, the developer
portal and its retries, the log's trim, the second factor's menu, the HTTP client.

    python3 -I tests/test_store.py"""

import base64
import datetime
import io
import json
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.parse
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402
from baristore import accounts, app as app_mod, crypto, http, install, log, state, store  # noqa: E402
from baristore.apple import anisette, gsa, portal  # noqa: E402

_Portal = portal.Portal      # MainProfile.setUp replaces portal.Portal with its fake
from baristore.device import services  # noqa: E402
from baristore.sign import bundle, codesign, p12  # noqa: E402

SRC = {"url": "https://s", "name": "S", "error": ""}


class Missing:
    """An answer of 404 (BariStore's own source, in tests about others)."""
    ok, status = False, 404

    def read(self):
        return b""


class Answer:
    """A source's answer."""
    ok, status = True, 200

    def __init__(self, doc):
        self.doc = doc

    def read(self):
        return b""

    def json(self):
        return self.doc


def clear_sources():
    """No list, no source read yet: as at a first start."""
    for name in ("sources.json", "catalog.json"):
        try:
            os.remove(store.state.path(name))
        except OSError:
            pass
    shutil.rmtree(store.state.path("sources"), ignore_errors=True)
    store._errors.clear()


class Fetches:
    """`store.get` played: `answer(url)` gives a doc (an Answer), raises, or
    gives None for a 404. Each address asked is kept."""
    def __init__(self, answer):
        self.answer, self.asked, self.lock = answer, [], threading.Lock()

    def __enter__(self):
        self.saved, store.get = store.get, self.get
        return self

    def __exit__(self, *exc):
        store.get = self.saved

    def get(self, c, url, accept):
        with self.lock:
            self.asked.append(url)
        doc = self.answer(url)
        return Missing() if doc is None else Answer(doc)


def doc(name, *apps, identifier=""):
    return {"name": name, "identifier": identifier, "apps": [
        {"bundleIdentifier": b, "name": b.split(".")[-1].title(), "downloadURL": "https://dl.example/%s.ipa" % b,
         "version": "1"} for b in apps]}


class Store(unittest.TestCase):
    def test_parses_versions_and_legacy(self):
        doc = {"name": "Demo", "apps": [
            {"name": "A", "bundleIdentifier": "a.b", "versions": [{"version": "2", "downloadURL": "https://x/a.ipa",
                                                                   "size": 5}]},
            {"name": "B", "bundleIdentifier": "c.d", "version": "1", "downloadURL": "https://x/b.ipa"},
            {"name": "C", "bundleIdentifier": ""}]}
        name, apps = store.parse_source(doc, SRC)
        self.assertEqual(name, "Demo")
        self.assertEqual(len(apps), 2)
        self.assertEqual(apps[0]["versions"][0]["version"], "2")
        self.assertEqual(apps[1]["versions"][0]["url"], "https://x/b.ipa")

    def test_beta_tracks(self):
        doc = {"apps": [{"name": "S", "bundleIdentifier": "s",
                         "versions": [{"version": "0.6.4", "downloadURL": "https://x/s.ipa"}],
                         "releaseChannels": [
                             {"track": "nightly", "releases": [{"version": "0.7.0-2", "downloadURL": "https://x/n.ipa"}]},
                             {"track": "Alpha", "releases": [{"version": "0.7.0-1", "downloadURL": "https://x/a.ipa"}]},
                             {"track": "stable", "releases": [{"version": "0.6.4", "downloadURL": "https://x/s.ipa"}]},
                             {"track": "empty", "releases": []}]},
                        {"name": "T", "bundleIdentifier": "t", "releaseChannels": [
                            {"track": "stable", "releases": [{"version": "1", "downloadURL": "https://x/t.ipa"}]}]}]}
        _, apps = store.parse_source(doc, SRC)
        self.assertEqual([(v["channel"], v["version"]) for v in apps[0]["versions"]],
                         [("", "0.6.4"), ("nightly", "0.7.0-2"), ("alpha", "0.7.0-1")])
        self.assertTrue(not apps[0]["versions"][0]["warning"] and apps[0]["versions"][1]["warning"])
        self.assertEqual(apps[1]["versions"][0]["channel"], "")

    def test_screenshots_are_ignored(self):
        doc = {"apps": [
            {"name": "A", "bundleIdentifier": "a", "downloadURL": "https://x/a.ipa",
             "screenshots": ["https://s/1.png", {"imageURL": "https://s/2.png", "width": 1, "height": 2}]},
            {"name": "B", "bundleIdentifier": "b", "downloadURL": "https://x/b.ipa",
             "screenshots": {"ipad": [{"imageURL": "https://s/pad.png"}], "iphone": ["https://s/phone.png"]}},
            {"name": "C", "bundleIdentifier": "c", "downloadURL": "https://x/c.ipa", "category": "Games",
             "screenshotURLs": ["https://s/old.png", "file:///etc/passwd"]}]}
        _, apps = store.parse_source(doc, SRC)
        self.assertTrue(all("screenshots" not in a for a in apps))
        self.assertNotIn("category", apps[2])

    def test_reads_the_zip_directory(self):
        # With a comment and without one (most IPAs: 1.3.3 found no end
        # record then, so the install sheet could not count extensions).
        for comment in (b"a comment", b""):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as z:
                for name in ("Payload/A.app/Info.plist", "Payload/A.app/A", "Payload/A.app/PlugIns/W.appex/Info.plist",
                             "Payload/A.app/PlugIns/W.appex/W", "Payload/A.app/Frameworks/F.framework/Info.plist",
                             "Payload/A.app/Watch/B.app/Info.plist"):
                    z.writestr(name, b"x")
                z.comment = comment
            data = out.getvalue()
            found = store.zip_directory(data)
            self.assertIsNotNone(found)
            at, size = found[-2], found[-1]
            names = store.directory_names(data[at:at + size])
            self.assertEqual(len(names), 6)
            self.assertEqual(bundle.extension_counts(names), (2, 2))
            if not comment:
                self.assertIsNone(store.zip_directory(data[:-1]))

    def test_a_lost_connection_is_tried_again(self):
        listener = socket.create_server(("127.0.0.1", 0))
        port = listener.getsockname()[1]

        def serve():
            first, _ = listener.accept()
            first.close()
            second, _ = listener.accept()
            second.recv(1024)
            second.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}")
            second.close()

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        started = time.monotonic()
        r = store.get(http.Client(timeout=10), "http://127.0.0.1:%d/apps.json" % port, "application/json")
        self.assertEqual(r.status, 200)
        r.close()
        self.assertGreaterEqual(time.monotonic() - started, 1)
        t.join(5)
        listener.close()
        # Nothing listening at all: an error with its cause, after the tries.
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            closed = s.getsockname()[1]
        with self.assertRaises(http.HttpError) as e:
            store.get(http.Client(timeout=10), "http://127.0.0.1:%d/" % closed, "application/json")
        self.assertIn("refused", str(e.exception))

    def test_downloads_are_checked_by_what_the_server_sent(self):
        """Issue #23: a source's `size` (160000000) was not the IPA's: it only
        shows progress. Content-Length, the SHA-256 and the zip's end decide."""
        import hashlib
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Payload/A.app/Info.plist", b"x" * 5000)
        ipa = buf.getvalue()
        listener = socket.create_server(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        pages = {b"/page": b"\n<!DOCTYPE html><html><title>Sign in</title></html>",
                 b"/quota": b"<html><head><title>Google Drive - Quota exceeded</title></head></html>"}

        def serve():
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                with conn:
                    path = conn.recv(4096).split(b" ")[1]
                    if path == b"/short.ipa":       # says more than it sends, then closes
                        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(ipa) + ipa[:3000])
                    elif path == b"/cut.ipa":       # no length: only the zip's end tells
                        conn.sendall(b"HTTP/1.0 200 OK\r\n\r\n" + ipa[:3000])
                    elif path in pages:             # a file host's page, HTTP 200 (official issue 177)
                        conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n" + pages[path])
                    else:
                        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
                                     % len(ipa) + ipa)

        threading.Thread(target=serve, daemon=True).start()
        old = dict(store._clients)
        store._clients[False] = http.Client(timeout=10, fresh=True)
        try:
            v = lambda name, **kw: {"url": "http://127.0.0.1:%d/%s" % (port, name), "version": "1", "date": name,
                                    "size": kw.get("size", 0), "sha256": kw.get("sha256", "")}
            seen = []
            path = store.download(v("a.ipa", size=160000000), lambda done, total: seen.append(total))
            with open(path, "rb") as f:
                self.assertEqual(f.read(), ipa)
            self.assertEqual(seen[-1], len(ipa))
            self.assertEqual(store.download(v("a.ipa", size=160000000), None), path)     # the checked copy again
            good = hashlib.sha256(ipa).hexdigest()
            self.assertTrue(store.download(v("b.ipa", sha256=good.upper()), lambda d, t: None))
            for name, words, kw in (("short.ipa", "broke off", {}), ("cut.ipa", "not a whole IPA", {}),
                                    ("c.ipa", "SHA-256", {"sha256": "00" * 32}),
                                    ("page", "a web page, not an IPA", {"sha256": "00" * 32}),
                                    ("quota", "Google Drive's download limit", {})):
                with self.assertRaisesRegex(RuntimeError, words):
                    store.download(v(name, **kw), lambda d, t: None)
                self.assertFalse(os.path.exists(store.cache_path(v(name, **kw))))
        finally:
            store._clients.clear()
            store._clients.update(old)
            helpers.stop(listener)

    def test_baristores_own_source(self):
        """uaococ's source (the default OWN) gives its apps as 1.4.2's picks
        were when it names them so: their keys, identifiers, copies, tracks
        and warnings."""
        def rel(version, url, **ours):
            v = {"version": version, "date": "2026-12-10", "downloadURL": url, "size": 7, "sha256": "ab"}
            return dict(v, baristore=ours) if ours else v

        stable = rel("3.8.0", "https://x/3.8.0/LiveContainer.ipa",
                     warning="The developers mark this build as outdated and recommend the nightly.")
        nightly = rel("nightly 2026-12-10", "https://x/nightly/LiveContainer.ipa",
                      warning="Nightly builds are pre-release and may be unstable.")
        side = rel("nightly 2026-12-10", "https://x/nightly/SideStore.ipa")
        doc = {"name": "uaococ", "featuredApps": ["com.kdt.livecontainer"], "apps": [
            {"name": "LiveContainer", "bundleIdentifier": "com.kdt.livecontainer", "versions": [stable],
             "releaseChannels": [{"track": "stable", "releases": [stable]}, {"track": "nightly", "releases": [nightly]}],
             "baristore": {"key": "com.kdt.livecontainer|LiveContainer.ipa"}},
            {"name": "LiveContainer + SideStore", "bundleIdentifier": "com.kdt.livecontainer.sidestore",
             "versions": [stable], "baristore": {"key": "com.kdt.livecontainer|LiveContainer+SideStore.ipa",
                                                 "bundleIdentifier": "com.kdt.livecontainer"}},
            {"name": "LiveContainer2", "bundleIdentifier": "com.kdt.LiveContainer2", "versions": [stable],
             "baristore": {"key": "com.kdt.LiveContainer2|LiveContainer.ipa", "copy": "LiveContainer2"}},
            # No stable release: its nightly is AltStore's version, and BariStore's nightly track.
            {"name": "SideStore", "bundleIdentifier": "com.SideStore.SideStore", "versions": [side],
             "releaseChannels": [{"track": "nightly", "releases": [side]}]}]}
        _, apps = store.parse_source(doc, store.source(store.OWN, "uaococ"))
        got = {a["key"]: a for a in apps}
        lc = got["com.kdt.livecontainer|LiveContainer.ipa"]
        self.assertNotIn("recommended", lc)
        self.assertEqual([(v["channel"], v["version"], v["warning"][:16], v["source"], v["source_url"]) for v in lc["versions"]],
                         [("", "3.8.0", "The developers m", "uaococ", store.OWN),
                          ("nightly", "nightly 2026-12-10", "Nightly builds a", "uaococ", store.OWN)])
        self.assertEqual(got["com.kdt.livecontainer|LiveContainer+SideStore.ipa"]["bundle_id"], "com.kdt.livecontainer")
        self.assertEqual({v["copy"] for v in got["com.kdt.LiveContainer2|LiveContainer.ipa"]["versions"]}, {"LiveContainer2"})
        self.assertEqual({v["copy"] for v in lc["versions"]}, {""})
        self.assertEqual([(v["channel"], v["warning"][:6]) for v in got["com.SideStore.SideStore"]["versions"]],
                         [("nightly", "A beta")])
        # Another source's `baristore` and featured apps mean nothing.
        _, theirs = store.parse_source(doc, SRC)
        self.assertEqual(sorted(a["key"] for a in theirs), ["com.SideStore.SideStore", "com.kdt.LiveContainer2",
                                                           "com.kdt.livecontainer", "com.kdt.livecontainer.sidestore"])
        self.assertFalse(any("recommended" in a for a in theirs))

    def test_installed_apps_follow_the_picks_to_baristores_source(self):
        entries = [install.Installed(bundle_id="com.kdt.livecontainer.T", store_key="com.kdt.livecontainer|LiveContainer.ipa",
                                     origin="https://github.com/LiveContainer/LiveContainer/releases", channel="stable"),
                   install.Installed(bundle_id="com.kdt.LiveContainer2.T", store_key="com.kdt.LiveContainer2|LiveContainer.ipa",
                                     origin="https://github.com/LiveContainer/LiveContainer/releases", channel="nightly"),
                   install.Installed(bundle_id="com.stremio.pal.T", store_key="com.stremio.pal",
                                     origin="https://gorlev.github.io/stremio-altstore/stremio-ios.json"),
                   install.Installed(bundle_id="com.x.T", store_key="com.x", origin="https://s", channel="stable")]
        install.save_installed(entries)
        try:
            # No origin migration (ucoooa, 2026-12-27): records read as written.
            self.assertEqual([(e.origin, e.channel) for e in install.installed()],
                             [(entries[0].origin, "stable"), (entries[1].origin, "nightly"),
                              (entries[2].origin, ""), ("https://s", "stable")])
        finally:
            os.remove(install.registry_path())


class Sources(unittest.TestCase):
    def setUp(self):
        clear_sources()

    def tearDown(self):
        clear_sources()

    def test_one_file_under_other_addresses(self):
        raw = "raw.githubusercontent.com/luqmanfadlli/nuviomobile-enhanced/enhanced/store.json"
        for url in ("https://github.com/luqmanfadlli/NuvioMobile-Enhanced/raw/refs/heads/enhanced/store.json",
                    "https://raw.githubusercontent.com/luqmanfadlli/NuvioMobile-Enhanced/refs/heads/enhanced/store.json",
                    "https://raw.githubusercontent.com/LuqmanFadlli/NuvioMobile-Enhanced/enhanced/store.json/",
                    "https://github.com/luqmanfadlli/NuvioMobile-Enhanced/blob/enhanced/store.json?raw=true",
                    " http://raw.githubusercontent.com/luqmanfadlli/NuvioMobile-Enhanced/enhanced/store.json"):
            self.assertEqual(store.address(url), raw, url)
        self.assertEqual(store.address("https://WWW.Example.com/Apps.json/"), "example.com/Apps.json")
        self.assertNotEqual(store.address("https://example.com/apps.json"), store.address("https://example.com/Apps.json"))
        self.assertNotEqual(store.address("https://example.com/a.json?v=1"), store.address("https://example.com/a.json"))

    def test_no_preloaded_sources_and_a_list_is_the_users(self):
        # No source is preloaded (ucoooa, 2026-12-26): a fresh install has
        # none, an empty list stays empty, and nothing joins or leaves a
        # list the user already has -- a retired address in it stays too.
        self.assertEqual(store.sources(), [])
        store.save_sources([])
        self.assertEqual(store.sources(), [])
        mine = [{"url": "https://community-apps.sidestore.io/sidecommunity.json", "name": "SideStore Community", "n": 0},
                {"url": "http://ios.armsx2.net/apps.json/", "name": "ARMSX2 iOS", "n": 1},
                {"url": store.RETIRED[0], "name": "Stremio", "n": 2},
                {"url": store.RETIRED[1], "name": "BariStore", "n": 3}]
        store.state.write_private(store.state.path("sources.json"), json.dumps(mine))
        self.assertEqual(store.OWN, "https://raw.githubusercontent.com/uaococ/source/main/apps.json")
        self.assertEqual([x["url"] for x in store.sources()], [x["url"] for x in mine])
        self.assertEqual([x["url"] for x in store.sources()], [x["url"] for x in mine])
        # Added by the user, uaococ's is its own again, listed first.
        with Fetches(lambda url: doc("Again")):
            store.add(store.OWN + "/")
        self.assertEqual([(x["url"], x.get("own")) for x in store.sources()][:2],
                         [(store.OWN + "/", True), (mine[0]["url"], None)])
        # Removed, it stays removed: nothing is put back.
        store.remove(store.OWN + "/")
        self.assertEqual([x["url"] for x in store.sources()], [x["url"] for x in mine])

    def test_one_identifier_is_one_source(self):
        docs = {
            "https://a.example/one.json": {"name": "One", "identifier": "com.one.source", "apps": [
                {"bundleIdentifier": "com.nuvio.media", "name": "Nuvio", "downloadURL": "https://a.example/n.ipa",
                 "version": "1"}]},
            "https://mirror.example/one.json": {"name": "One mirror", "identifier": "com.one.source", "apps": [
                {"bundleIdentifier": "com.nuvio.media", "name": "Nuvio", "downloadURL": "https://m.example/n.ipa",
                 "version": "1"}]},
            "https://b.example/two.json": {"name": "Two", "apps": [
                {"bundleIdentifier": "com.nuvio.media", "name": "Nuvio Enhanced",
                 "downloadURL": "https://b.example/e.ipa", "version": "2"}]},
        }

        with Fetches(docs.get):
            store.save_sources([store.source(u, u, n=k) for k, u in enumerate(docs)])
            catalog, listed, _ = store.refresh()
        self.assertEqual([s["url"] for s in listed], ["https://a.example/one.json", "https://b.example/two.json"])
        self.assertEqual(listed[0]["also"], ["https://mirror.example/one.json"])
        self.assertEqual([(v["source"], v.get("app_name")) for v in catalog[0]["versions"]],
                         [("One", None), ("Two", "Nuvio Enhanced")])
        again = store.sources()
        self.assertEqual(store.listed_as(again, "https://mirror.example/one.json/")["url"], "https://a.example/one.json")
        self.assertEqual(again[0]["identifier"], "com.one.source")

    def test_sources_that_do_not_answer_keep_their_cached_versions(self):
        def version(src, number):
            return {"source": src, "source_url": "https://%s.example/s.json" % src, "channel": "", "version": number,
                    "date": "", "url": "https://%s.example/%s.ipa" % (src, number), "size": 0, "sha256": "",
                    "min_os": "", "notes": "", "warning": ""}

        cached = [{"key": "com.x", "bundle_id": "com.x", "name": "X",
                   "versions": [version("a", "1"), version("b", "1"), version("c", "1")]}]
        store.state.write_private(store.state.path("catalog.json"), json.dumps(cached))

        def answer(url):
            if not url.startswith("https://c."):
                raise http.HttpError("timed out")
            return {"name": "c", "apps": [{"bundleIdentifier": "com.x", "name": "X", "version": "2",
                                           "downloadURL": "https://c.example/2.ipa"}]}

        with Fetches(answer):
            store.save_sources([store.source("https://%s.example/s.json" % n, n, n=k) for k, n in enumerate("abc")])
            catalog, listed, _ = store.refresh()
            # Both that did not answer keep theirs; the one that did has only its new one.
            self.assertEqual(sorted((v["source"], v["version"]) for v in catalog[0]["versions"]),
                             [("a", "1"), ("b", "1"), ("c", "2")])
            self.assertEqual([s["error"] for s in listed], ["It did not answer in time."] * 2 + [""])
            # And keep them at the next refresh too, when 1.4.4's catalog is long gone.
            catalog = store.refresh().catalog
        self.assertEqual(sorted((v["source"], v["version"]) for v in catalog[0]["versions"]),
                         [("a", "1"), ("b", "1"), ("c", "2")])

    def test_a_source_is_added_once_it_was_read(self):
        """M2, E9: an address that does not answer, or is no AltSource, is not
        added; why is said in a sentence the page translates."""
        def answer(url):
            if "slow" in url:
                raise http.HttpError("timed out")
            if "nowhere" in url:
                raise http.HttpError("DNS lookup failed for nowhere.example")
            if "page" in url:
                return {"html": True}
            if "gone" in url:
                return None
            return doc("Mine", "com.mine.app", identifier="com.mine.source")

        store.save_sources([])
        with Fetches(answer) as f:
            for url, why in (("http://a.example/s.json", "The address must start with https://"),
                             ("https://a.example/s .json", "The address must start with https://"),
                             ("https://slow.example/s.json", "It did not answer in time."),
                             ("https://nowhere.example/s.json", "Its address could not be found."),
                             ("https://page.example/", "It is not an AltSource."),
                             ("https://gone.example/s.json", "It answered HTTP 404.")):
                with self.assertRaises(store.SourceError, msg=url) as e:
                    store.add(url)
                self.assertEqual(str(e.exception), why)
            self.assertEqual(store.sources(), [])
            s = store.add(" https://mine.example/s.json ")
            self.assertEqual((s["url"], s["name"], s["identifier"]), ("https://mine.example/s.json", "Mine",
                                                                      "com.mine.source"))
            self.assertEqual([x["name"] for x in store.sources()], ["Mine"])
            # Its apps are there before any refresh.
            catalog = store.build().catalog
            self.assertEqual([a["bundle_id"] for a in catalog], ["com.mine.app"])
            asked = len(f.asked)
            for again in ("https://www.mine.example/s.json/", "https://mirror.example/s.json"):
                with self.assertRaises(store.SourceError) as e:
                    store.add(again)
                self.assertEqual(str(e.exception), "You have this source already: Mine.")
            # The same address is not even fetched; another with its identifier is.
            self.assertEqual(len(f.asked), asked + 1)

    def test_the_list_as_a_refresh_ends(self):
        """M1: a source added while a refresh runs stays, with its apps; one
        removed meanwhile does not come back."""
        go, waiting = threading.Event(), threading.Event()

        def answer(url):
            if "slow" in url:
                waiting.set()
                go.wait(10)
            return doc(url.split("//")[1].split(".")[0], "com.%s.app" % url.split("//")[1].split(".")[0])

        with Fetches(answer):
            store.save_sources([store.source("https://slow.example/s.json", "slow", n=0),
                                store.source("https://gone.example/s.json", "gone", n=1)])
            out = []
            t = threading.Thread(target=lambda: out.append(store.refresh()))
            t.start()
            self.assertTrue(waiting.wait(10))
            store.add("https://new.example/s.json")
            store.remove("https://gone.example/s.json")
            go.set()
            t.join(10)
        catalog, listed, _ = out[0]
        self.assertEqual([s["url"] for s in listed], ["https://slow.example/s.json", "https://new.example/s.json"])
        self.assertEqual([s["url"] for s in store.sources()], [s["url"] for s in listed])
        self.assertEqual(sorted(a["bundle_id"] for a in catalog), ["com.new.app", "com.slow.app"])
        self.assertEqual(sorted(os.listdir(store.state.path("sources"))),
                         sorted(os.path.basename(store._kept_path(s["url"])) for s in listed))

    def test_off_sources_are_kept_but_not_read_or_shown(self):
        with Fetches(lambda url: doc(url[8], "com.%s.app" % url[8])) as f:
            store.save_sources([store.source("https://%s.example/s.json" % n, n, n=k) for k, n in enumerate("ab")])
            store.refresh()
            off = store.set_off("https://b.example/s.json", True)
            self.assertTrue(off["off"])
            del f.asked[:]
            catalog, listed, _ = store.refresh()
            self.assertEqual(f.asked, ["https://a.example/s.json"])
        self.assertEqual([a["bundle_id"] for a in catalog], ["com.a.app"])
        self.assertEqual([(s["name"], s["off"]) for s in store.sources()], [("a", False), ("b", True)])
        store.set_off("https://b.example/s.json", False)
        catalog = store.build().catalog
        self.assertEqual([a["bundle_id"] for a in catalog], ["com.a.app", "com.b.app"])
        with self.assertRaises(store.SourceError):
            store.set_off("https://c.example/s.json", True)

    def test_a_drag_changes_only_the_order_shown(self):
        """The catalog keeps the details of the source added first (its order
        is not the one shown: a drag does not change an app's name)."""
        def answer(url):
            d = doc(url[8], "com.same.app")
            d["apps"][0]["name"] = "Named by " + url[8]
            return d

        with Fetches(answer):
            store.save_sources([store.source("https://%s.example/s.json" % n, n, n=k) for k, n in enumerate("ab")])
            store.refresh()
            store.order(["https://b.example/s.json", "https://a.example/s.json"])
            catalog, listed, _ = store.refresh()
        self.assertEqual([s["name"] for s in listed], ["b", "a"])
        self.assertEqual(catalog[0]["name"], "Named by a")
        # One a drag did not name keeps its place after those it did.
        store.order(["https://a.example/s.json"])
        self.assertEqual([s["name"] for s in store.sources()], ["a", "b"])

    def test_the_catalog_keeps_the_sources_order(self):
        """Featured's list: the sources in the order they were added, each
        source's apps in its own order; a duplicate keeps its first place
        and gains the other source's version (owner, 2026-12-23)."""
        def answer(url):
            if url.startswith("https://a."):
                return {"name": "a", "news": [{"title": "Ignored"}], "apps": [
                    {"bundleIdentifier": "com.z.app", "name": "Zed", "downloadURL": "https://a/z.ipa", "version": "1"},
                    {"bundleIdentifier": "com.a.app", "name": "Aye", "downloadURL": "https://a/a.ipa", "version": "1"}]}
            return {"name": "b", "apps": [
                {"bundleIdentifier": "com.m.app", "name": "Em", "downloadURL": "https://b/m.ipa", "version": "1"},
                {"bundleIdentifier": "com.z.app", "name": "Zed B", "downloadURL": "https://b/z.ipa", "version": "2"}]}

        with Fetches(answer):
            store.save_sources([store.source("https://%s.example/s.json" % n, n, n=k) for k, n in enumerate("ab")])
            catalog = store.refresh().catalog
        self.assertEqual([a["bundle_id"] for a in catalog], ["com.z.app", "com.a.app", "com.m.app"])
        self.assertEqual([v["source"] for v in catalog[0]["versions"]], ["a", "b"])

    def test_source_is_one_list_and_main_profile_always_shows(self):
        page = os.path.join(os.path.dirname(__file__), "..", "baristore", "page", "store.js")
        with open(page, encoding="utf-8") as f:
            src = f.read()
        home = src[src.index("VIEWS.home_source"):src.index("/** Search's status filter")]
        self.assertIn("batched(list, p, (a) => lockup(a))", src)   # homeResults, filtered in place
        self.assertIn("searchbox pill", home)
        # Every search box: the keyboard's Search key hides the keyboard
        # (official 1.7.6), filtering as typed unchanged.
        root = os.path.join(os.path.dirname(__file__), "..", "baristore", "page")
        boxes = 0
        for name in ("store.js", "mine.js", "sources.js"):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                boxes += f.read().count('enterkeyhint="search" onkeydown="if(event.key===\'Enter\')this.blur()"')
        self.assertEqual(boxes, 4)
        self.assertNotIn("isInstalled", home)          # installed apps stay in the list, checked
        options = src[src.index("function installOptionsHtml"):src.index("/** Change Bundle ID")]
        self.assertIn('toggleRow("opt:main_profile"', options)
        self.assertIn('info?.state !== "ok"', options)  # grey while loading, never withdrawn
        self.assertIn('t("This app has no extensions")', options)

    def test_the_head_names_the_version_and_size_whole(self):
        """No facts card (owner, 2026-12-23): the head's third line is the full
        version and the size with one decimal, a button into the version picker
        when there is a choice; an installed other version is named."""
        page = os.path.join(os.path.dirname(__file__), "..", "baristore", "page")
        with open(os.path.join(page, "store.js"), encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn('class="facts card"', src)
        self.assertIn('(bytes / 1e6).toFixed(1) + " MB"', src)   # never 0 MB
        meta = src[src.index("function versionMeta"):src.index("VIEWS.app")]
        self.assertIn('t("Installed {0}"', meta)
        self.assertIn("toggleSection(this,'versionsOpen')", meta)
        self.assertIn("meta: versionMeta(p, ipa.version, ipa.size)", src)  # local: no arrow
        with open(os.path.join(page, "screens.css"), encoding="utf-8") as f:
            self.assertIn(".dhead .vmeta { font-size: 13px;", f.read())
        with open(os.path.join(page, "core.js"), encoding="utf-8") as f:
            self.assertIn("const certName", f.read())   # no "iPhone Distribution: " shown
        with open(os.path.join(page, "setting.js"), encoding="utf-8") as f:
            options = f.read()
        # Bundle ID, Team ID, Team, Type (owner, 2026-12-23), no copy icon on any of them.
        self.assertIn('copyLine(t("Bundle ID"), c.app_id)}${copyLine(t("Team ID"), c.team)}', options)
        self.assertNotIn('ic("copy"', options)
        self.assertIn('copyLine(t("Type"), c.type || "")', options)
        self.assertIn('<span class="val ell" dir="auto">', options)   # one line, like Until

    def test_a_list_it_cannot_fully_read(self):
        """M11: what it cannot read in the list is left out, the rest kept."""
        store.state.write_private(store.state.path("sources.json"), json.dumps([
            {"url": "https://a.example/s.json", "name": "A", "n": 3, "off": "yes", "also": "x"},
            "https://b.example/s.json", {"url": 7}, {"url": "ftp://c.example/s.json"}, {"name": "D"},
            {"url": "https://e.example/s.json", "n": True}, {"url": "https://A.example/s.json/"}]))
        self.assertEqual([(s["url"], s["name"], s["n"], s["off"], s["also"]) for s in store.sources()],
                         [("https://a.example/s.json", "A", 3, False, []),
                          ("https://e.example/s.json", "e.example", 5, False, [])])
        # A list that cannot be read is no sources, never a preloaded set.
        store.state.write_private(store.state.path("sources.json"), "{not json")
        self.assertEqual(store.sources(), [])


class Install(unittest.TestCase):
    def test_livecontainer_url_round_trips(self):
        url = install.livecontainer_certificate_url(bytes([0xFB, 0xFF, 0xBF, 0x00, 0x3E]), "a b&c")
        self.assertEqual(url, "livecontainer://certificate?cert=%2B%2F%2B%2FAD4%3D&password=a%20b%26c")
        pw = install.p12_password()
        self.assertEqual(len(pw), 10)
        self.assertTrue(all(c.isascii() and c.isalnum() and c not in "lo01i" for c in pw))

    def test_livecontainer_url_carries_a_usable_p12(self):
        d = helpers.scratch("lc")
        key_path, cert_path = os.path.join(d, "k.pem"), os.path.join(d, "c.der")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj",
                        "/CN=Apple Development: Test/OU=TEAMID1234", "-days", "1", "-outform", "DER",
                        "-keyout", key_path, "-out", cert_path], check=True, capture_output=True)
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        with open(key_path, "rb") as f:
            key = load_pem_private_key(f.read(), None, crypto.BACKEND)
        with open(cert_path, "rb") as f:
            der = f.read()
        password = install.p12_password()
        data = p12.pkcs12(der, key, password, "BariStore")
        url = install.livecontainer_certificate_url(data, password)
        query = url[len("livecontainer://certificate?"):]
        field = lambda name: urllib.parse.unquote(next(kv[len(name) + 1:] for kv in query.split("&")
                                                     if kv.startswith(name + "=")))
        self.assertEqual(field("password"), password)
        self.assertEqual(base64.b64decode(field("cert")), data)
        path = os.path.join(d, "lc.p12")
        with open(path, "wb") as f:
            f.write(data)
        out = subprocess.run(["openssl", "pkcs12", "-in", path, "-passin", "pass:" + password, "-nodes"],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue("OU = TEAMID1234" in out.stdout or "OU=TEAMID1234" in out.stdout)

    def test_the_one_bundle_id_rule(self):
        # Empty: the app's own identifier, the team appended for the Apple ID.
        self.assertEqual(install.new_identifier("com.a.b", "T1"), "com.a.b.T1")
        self.assertEqual(install.new_identifier("com.a.b.T1", "T1"), "com.a.b.T1")
        # Typed: exactly as typed for a certificate; the team appended for
        # the Apple ID, never twice. No identifier is made up beyond that.
        self.assertEqual(install.bundle_identifier("org.example.mine"), "org.example.mine")
        self.assertEqual(install.custom_identifier("org.example.mine", "T1"), "org.example.mine.T1")
        self.assertEqual(install.custom_identifier("org.example.mine.T1", "T1"), "org.example.mine.T1")

    def test_custom_app_ids(self):
        self.assertEqual(install.custom_identifier(" com.me.app ", "T1"), "com.me.app.T1")
        self.assertEqual(install.custom_identifier("com.me.app.T1", "T1"), "com.me.app.T1")
        for bad in ("app", ".com.me", "com..me", "com.me.", "com.me/app", "com.me app", ""):
            with self.assertRaises(install.InstallError, msg=bad):
                install.custom_identifier(bad, "T1")

    def test_app_id_names(self):
        name = lambda main, ident=None: install.app_id_name("com.a.b", main, ident or main, "Delta", "T1")
        self.assertEqual(name("com.a.b.T1"), "Delta")
        self.assertEqual(name("com.a.b3.T1"), "XC com a b3")
        self.assertEqual(name("com.a.b.T1", "com.a.b.T1.widget"), "Delta")
        self.assertEqual(name("com.me.x.T1"), "XC com me x")
        self.assertEqual(name("com.a.bc.T1"), "XC com a bc")
        self.assertEqual(name("com.me.x.T1", "com.me.x.T1.widget"), "XC com me x widget")
        self.assertEqual(portal.clean_name(name("com.me-1.x.T1")), "XC com me 1 x")

    def test_copies_share_livecontainers_group(self):
        install.save_installed([])
        with self.assertRaises(install.InstallError):
            install.livecontainer_group("T1")
        install.save_installed([install.Installed(bundle_id="com.kdt.livecontainer.T1", kind=install.LIVECONTAINER)])
        self.assertEqual(install.livecontainer_group("T1"), "group.com.kdt.livecontainer.T1")
        self.assertEqual(install.groups_for("com.kdt.livecontainer", "T1", _NoSideStore()),
                         [install.livecontainer_group("T1")])
        install.save_installed([install.Installed(bundle_id="com.kdt.livecontainer.T1",
                                                  kind=install.LIVECONTAINER_SIDESTORE)])
        self.assertEqual(install.livecontainer_group("T1"), "group.com.SideStore.SideStore.T1")
        install.save_installed([])

    def test_each_livecontainer_copy_has_its_own_scheme(self):
        info = {"CFBundleURLTypes": [{"CFBundleURLName": "com.kdt.livecontainer.urlscheme",
                                      "CFBundleURLSchemes": ["livecontainer"]}]}
        got = install.with_lc_scheme(info, "TEAM1")
        self.assertEqual(got["CFBundleURLTypes"][0]["CFBundleURLSchemes"],
                         ["livecontainer", "livecontainer-team1"])
        self.assertEqual(install.with_lc_scheme(got, "TEAM1"), got)  # never twice
        self.assertEqual(info["CFBundleURLTypes"][0]["CFBundleURLSchemes"], ["livecontainer"])
        # Another team's copy does not answer for this team's group.
        install.save_installed([install.Installed(bundle_id="com.kdt.livecontainer.T2", team="T2",
                                                  kind=install.LIVECONTAINER)])
        with self.assertRaises(install.InstallError):
            install.livecontainer_group("T1")
        install.save_installed([])

    def test_livecontainer_apps_kept_per_copy(self):
        from baristore import lcapps
        app = lambda bid: {"bundle_id": bid, "folder": bid + ".app", "name": bid, "version": "1"}
        lcapps.save("lc.one", [app("a.one")])
        lcapps.save("lc.two", [app("a.two")])
        self.assertEqual([a["bundle_id"] for a in lcapps.saved_apps("lc.one")], ["a.one"])
        self.assertEqual([a["bundle_id"] for a in lcapps.saved_apps("lc.two")], ["a.two"])
        self.assertEqual(sorted(lcapps.with_updates(lcapps.saved(), [])), ["lc.one", "lc.two"])

    def test_kinds_of_old_entries(self):
        # No kind on the record is no kind (ucoooa, 2026-12-27: old-record guessing is gone);
        # LiveContainer is known by its identifier alone.
        e = install.Installed(bundle_id="com.kdt.livecontainer.T", original_id="com.kdt.livecontainer",
                              name="LiveContainer")
        self.assertEqual(e.kind, "")
        self.assertTrue(install.is_livecontainer(e))
        self.assertTrue(not install.reads_pairing_file(install.LIVECONTAINER)
                        and install.reads_pairing_file(install.LIVECONTAINER_SIDESTORE))


class FakePortal:
    """The developer portal's answers an install needs: App IDs it adds and
    each one's profile, with Increased Memory Limit once asked for."""

    def __init__(self, cert):
        self.cert, self.added, self.profiles, self.groups = cert, [], [], {}
        self.assigned, self.asked, self.taken, self.refuse = [], [], {}, set()
        self.capability_queries = 0

    def group_ids(self, team, groups):
        return {g: "grp-" + g for g in groups}

    def assign_groups(self, team, app, group_ids):
        group_ids = list(group_ids)
        self.assigned.append((app.identifier, group_ids))
        self.groups[app.identifier] = [g[4:] for g in group_ids]
        return True

    def add_app_id(self, team, identifier, name):
        self.added.append(identifier)
        return portal.AppId("id-" + identifier, identifier, name, {}, int(time.time()) + 7 * 86400)

    def capabilities(self, team):
        self.capability_queries += 1
        return {"com.apple.developer.healthkit": "HEALTHKIT",
                "com.apple.developer.homekit": "HOMEKIT",
                "com.apple.developer.associated-domains": "ASSOCIATED_DOMAINS",
                "com.apple.security.application-groups": "APP_GROUPS",
                install.INCREASED_MEMORY: "INCREASED_MEMORY_LIMIT",
                install.EXTENDED_ADDRESSING: "EXTENDED_VIRTUAL_ADDRESSING"}

    def add_capabilities(self, team, app, names):
        # Naming a few replaces the App ID's set, as Apple's PATCH can (issue 140).
        self.asked.append((app.identifier, list(names)))
        taken = [n for n in names if n not in self.refuse]
        self.taken[app.identifier] = set(taken)
        return taken

    def profile(self, team, app):
        self.profiles.append(app.identifier)
        ents = {"application-identifier": "%s.%s" % (team, app.identifier), "keychain-access-groups": [team + ".*"],
                "get-task-allow": True, "com.apple.developer.team-identifier": team}
        taken = self.taken.get(app.identifier, set())
        if "INCREASED_MEMORY_LIMIT" in taken:
            ents[install.INCREASED_MEMORY] = True
        if "HEALTHKIT" in taken:
            ents["com.apple.developer.healthkit"] = True
        if "HOMEKIT" in taken:
            ents["com.apple.developer.homekit"] = True
        if "ASSOCIATED_DOMAINS" in taken:
            ents["com.apple.developer.associated-domains"] = "*"
        if app.identifier in self.groups:
            ents[bundle.APP_GROUPS] = list(self.groups[app.identifier])
        d = {"AppIDName": app.name, "Entitlements": ents, "DeveloperCertificates": [self.cert],
             "ExpirationDate": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=7)}
        return b"\x30\x80" + plistlib.dumps(d) + b"\x00\x00"


class MainProfile(unittest.TestCase):
    """Use main profile (issues 26-28; SideStore's "Keep App Extensions (Use
    Main Profile)", AltSign's signing): the app's App ID alone is registered,
    and its profile signs every extension, each under its identifier, with
    the app's application-identifier."""
    TEAM = "TEAMID1234"
    MAIN, WIDGET, SHARE = "Payload/A.app", "Payload/A.app/PlugIns/W.appex", "Payload/A.app/PlugIns/S.appex"

    @classmethod
    def setUpClass(cls):
        ident, _, _ = helpers.identity()
        cls.cert = type("Cert", (), {"der": ident.leaf, "key": ident.key, "serial": "5E21A1", "machine_id": ""})()
        info = lambda id_, exe: plistlib.dumps({"CFBundleIdentifier": id_, "CFBundleExecutable": exe,
                                                "CFBundleShortVersionString": "1.0"})
        cls.ipa = os.path.join(helpers.scratch("main-profile"), "a.ipa")
        helpers.make_ipa(cls.ipa, [(cls.MAIN + "/Info.plist", info("com.a", "A"), 0o644),
                                   (cls.MAIN + "/A", helpers.macho(0x8000), 0o755),
                                   (cls.WIDGET + "/Info.plist", info("com.a.widget", "W"), 0o644),
                                   (cls.WIDGET + "/W", helpers.macho(0x8000), 0o755),
                                   (cls.SHARE + "/Info.plist", info("com.a.share", "S"), 0o644),
                                   (cls.SHARE + "/S", helpers.macho(0x8000), 0o755)])

    def setUp(self):
        self.portal = FakePortal(self.cert.der)
        saved = install.portal_mod.Portal, install.chain_for
        install.portal_mod.Portal = lambda gs, account, tv=False: self.portal
        install.chain_for = lambda leaf_info: []   # a self-signed certificate: no Apple chain
        self.addCleanup(lambda: (setattr(install.portal_mod, "Portal", saved[0]),
                                 setattr(install, "chain_for", saved[1])))

    def sign(self, opts, existing=(), on_device=(), previous=None):
        team = portal.Team(self.TEAM, "Team", "Individual", True)
        ctx = install.Context(None, None, team, "UDID", "Device", None, lambda *a: "Cancel", previous)
        holder = [install.Shared(self.cert, list(existing), list(on_device))]
        return install.prepare_and_sign(ctx, holder, self.ipa, opts, lambda s: None, lambda s, p: None)

    def test_an_app_keeps_its_own_groups(self):
        """An app that came signed with app groups gets all of them under
        this team (official 1.7.4), as AltStore and SideStore give them:
        iSH and LinPad find their container by the group in their own
        entitlements, and a second group left out has no container."""
        ident = helpers.identity()[0]
        came = lambda groups: codesign.sign_macho(helpers.macho(0x8000), codesign.Target(
            "x", {bundle.APP_GROUPS: groups}), ident)
        info = lambda id_, exe: plistlib.dumps({"CFBundleIdentifier": id_, "CFBundleExecutable": exe,
                                                "CFBundleShortVersionString": "1.0"})
        for groups, wanted in ((["group.com.valentinneagu.ish.arm64", "group.b", "group.b"],
                                ["group.com.valentinneagu.ish.arm64." + self.TEAM, "group.b." + self.TEAM]),
                               (["x", "group.b." + self.TEAM], ["group.b." + self.TEAM]), (["x", "group."], None)):
            self.portal = FakePortal(self.cert.der)
            d = helpers.scratch("groups")
            self.addCleanup(helpers.rmtree, d)
            self.ipa = os.path.join(d, "a.ipa")
            helpers.make_ipa(self.ipa, [(self.MAIN + "/Info.plist", info("com.a", "A"), 0o644),
                                        (self.MAIN + "/A", came(groups), 0o755),
                                        (self.WIDGET + "/Info.plist", info("com.a.widget", "W"), 0o644),
                                        (self.WIDGET + "/W", helpers.macho(0x8000), 0o755)])
            prepared = self.sign(install.Options())
            main = "com.a." + self.TEAM
            self.assertEqual(self.portal.groups, {main: wanted, main + ".widget": wanted} if wanted else {})
            if wanted:
                # One assign per App ID, all groups at once (assigning replaces).
                self.assertEqual(sorted(self.portal.assigned),
                                 sorted([(main, ["grp-" + g for g in wanted]),
                                         (main + ".widget", ["grp-" + g for g in wanted])]))
            with zipfile.ZipFile(prepared.path) as z:
                for d, exe in ((self.MAIN, "A"), (self.WIDGET, "W")):
                    ents = plistlib.loads(helpers.blob_at(z.read(d + "/" + exe), 5)[8:])
                    self.assertEqual(ents.get(bundle.APP_GROUPS), wanted, d)
                    self.assertEqual(plistlib.loads(z.read(d + "/Info.plist")).get("ALTAppGroups"), wanted, d)

    def health_ipa(self, signed=True):
        ident = helpers.identity()[0]
        info = lambda id_, exe, extra=None: plistlib.dumps(
            {"CFBundleIdentifier": id_, "CFBundleExecutable": exe, "CFBundleShortVersionString": "1.0",
             **(extra or {})})
        main_code = codesign.sign_macho(helpers.macho(0x8000), codesign.Target("x", {
            bundle.APP_GROUPS: ["group.com.a"],
            "com.apple.developer.healthkit": True,
            "com.apple.developer.associated-domains": ["applinks:example.com"]}), ident) if signed else helpers.macho(0x8000)
        extra = None if signed else {"NSHealthShareUsageDescription": "health"}
        d = helpers.scratch("health")
        self.addCleanup(helpers.rmtree, d)
        self.ipa = os.path.join(d, "a.ipa")
        helpers.make_ipa(self.ipa, [(self.MAIN + "/Info.plist", info("com.a", "A", extra), 0o644),
                                    (self.MAIN + "/A", main_code, 0o755),
                                    (self.WIDGET + "/Info.plist", info("com.a.widget", "W"), 0o644),
                                    (self.WIDGET + "/W", helpers.macho(0x8000), 0o755)])

    def test_an_app_keeps_the_capabilities_it_came_with(self):
        """Official 1.7.6 (issue 175), on our logic: the chosen account's team is
        asked once, memory and what the app came with go in one request per App
        ID, App Groups by their own way, and the signed package carries group,
        HealthKit and the app's own associated domains. An unsigned app says it
        in its Info.plist instead."""
        for signed in (True, False):
            self.portal = FakePortal(self.cert.der)
            self.health_ipa(signed)
            prepared = self.sign(install.Options(increased_memory=True))
            main = "com.a." + self.TEAM
            self.assertEqual(self.portal.capability_queries, 1)
            asked = dict(self.portal.asked)
            self.assertEqual(asked[main], [*portal.MEMORY, "ASSOCIATED_DOMAINS", "HEALTHKIT"] if signed
                             else [*portal.MEMORY, "HEALTHKIT"])
            self.assertNotIn(main + ".widget", asked)   # the extension came with none of its own
            with zipfile.ZipFile(prepared.path) as z:
                ents = plistlib.loads(helpers.blob_at(z.read(self.MAIN + "/A"), 5)[8:])
                wents = plistlib.loads(helpers.blob_at(z.read(self.WIDGET + "/W"), 5)[8:])
            self.assertEqual(ents.get(bundle.APP_GROUPS),
                             ["group.com.a." + self.TEAM] if signed else None)
            self.assertIs(ents.get("com.apple.developer.healthkit"), True)
            self.assertIs(ents.get(install.INCREASED_MEMORY), True)
            if signed:
                self.assertEqual(ents.get("com.apple.developer.associated-domains"), ["applinks:example.com"])
                self.assertNotIn("com.apple.developer.healthkit", wents)
                self.assertEqual(wents.get(bundle.APP_GROUPS), ["group.com.a." + self.TEAM])

    def test_a_refused_capability_does_not_stop_the_install(self):
        self.portal = FakePortal(self.cert.der)
        self.portal.refuse = {"HEALTHKIT", "EXTENDED_VIRTUAL_ADDRESSING"}
        self.health_ipa()
        prepared = self.sign(install.Options(increased_memory=True))
        self.assertTrue(prepared.increased_memory)
        with zipfile.ZipFile(prepared.path) as z:
            ents = plistlib.loads(helpers.blob_at(z.read(self.MAIN + "/A"), 5)[8:])
        self.assertNotIn("com.apple.developer.healthkit", ents)
        self.assertEqual(ents.get(bundle.APP_GROUPS), ["group.com.a." + self.TEAM])

    def test_an_ordinary_app_asks_apple_nothing(self):
        prepared = self.sign(install.Options())
        self.assertEqual((self.portal.capability_queries, self.portal.asked), (0, []))
        self.assertTrue(prepared.main_id)

    def test_refresh_restores_memory_without_stripping_capabilities_or_groups(self):
        """The quick refresh names memory with every capability the profile
        already carries in one request, and the groups with all of theirs:
        neither restoration takes the other off."""
        main = "com.a." + self.TEAM
        group = "group.com.a." + self.TEAM
        e = install.Installed(bundle_id=main, team=self.TEAM, cert_serial=self.cert.serial,
                              increased_memory=True, ids={self.MAIN: main},
                              profile_groups={main: [group]})
        self.portal.taken[main] = {"HEALTHKIT"}          # memory lost, HealthKit kept
        sh = install.Shared(self.cert, [portal.AppId("id", main, "A", {}, 1)], [main])
        cert, plans, profiles = install.fetch_profiles(self.portal, self.TEAM, [e], sh, lambda s: None)
        self.assertIsNotNone(profiles["id"][0], profiles["id"][1])
        self.assertEqual(self.portal.asked, [(main, [*portal.MEMORY, "HEALTHKIT"])])
        self.assertEqual(self.portal.groups.get(main), [group])
        p = bundle.profile_plist(profiles["id"][0][0])
        self.assertIs(p["Entitlements"].get(install.INCREASED_MEMORY), True)
        self.assertIs(p["Entitlements"].get("com.apple.developer.healthkit"), True)
        self.assertEqual(p["Entitlements"].get(bundle.APP_GROUPS), [group])

    def test_livecontainer_signed_with_its_scheme_and_group(self):
        # The finished IPA (ucoooa, 2026-12-28): the first scheme stays
        # livecontainer, this team's is appended, and the main app and its
        # extension both carry the same App Group entitlement.
        info = lambda id_, exe, extra=None: plistlib.dumps(
            {"CFBundleIdentifier": id_, "CFBundleExecutable": exe, "CFBundleShortVersionString": "1.0",
             **(extra or {})})
        d = helpers.scratch("lc-signed")
        self.addCleanup(helpers.rmtree, d)
        self.ipa = os.path.join(d, "lc.ipa")
        helpers.make_ipa(self.ipa, [
            (self.MAIN + "/Info.plist", info("com.kdt.livecontainer", "A",
             {"CFBundleURLTypes": [{"CFBundleURLSchemes": ["livecontainer"]}]}), 0o644),
            (self.MAIN + "/A", helpers.macho(0x8000), 0o755),
            (self.WIDGET + "/Info.plist", info("com.kdt.livecontainer.widget", "W"), 0o644),
            (self.WIDGET + "/W", helpers.macho(0x8000), 0o755)])
        prepared = self.sign(install.Options())
        group = "group.com.kdt.livecontainer." + self.TEAM
        with zipfile.ZipFile(prepared.path) as z:
            main_info = plistlib.loads(z.read(self.MAIN + "/Info.plist"))
            self.assertEqual(main_info["CFBundleURLTypes"][0]["CFBundleURLSchemes"],
                             ["livecontainer", "livecontainer-" + self.TEAM.lower()])
            for d, exe in ((self.MAIN, "A"), (self.WIDGET, "W")):
                ents = plistlib.loads(helpers.blob_at(z.read(d + "/" + exe), 5)[8:])
                self.assertEqual(ents.get(bundle.APP_GROUPS), [group], d)

    def test_one_app_id_signs_the_extensions(self):
        prepared = self.sign(install.Options(increased_memory=True, main_profile=True))
        main = "com.a." + self.TEAM
        self.assertEqual((self.portal.added, self.portal.profiles), ([main], [main]))
        self.assertEqual(prepared.ids, {self.MAIN: main, self.WIDGET: main + ".widget", self.SHARE: main + ".share"})
        self.assertTrue(prepared.increased_memory)
        with zipfile.ZipFile(prepared.path) as z:
            profile = z.read(self.MAIN + "/embedded.mobileprovision")
            for d, exe, ident in ((self.MAIN, "A", main), (self.WIDGET, "W", main + ".widget"),
                                  (self.SHARE, "S", main + ".share")):
                self.assertEqual(z.read(d + "/embedded.mobileprovision"), profile, d)
                self.assertEqual(plistlib.loads(z.read(d + "/Info.plist"))["CFBundleIdentifier"], ident)
                ents = plistlib.loads(helpers.blob_at(z.read(d + "/" + exe), 5)[8:])
                self.assertEqual(ents["application-identifier"], "%s.%s" % (self.TEAM, main), d)
                self.assertEqual(ents["com.apple.developer.team-identifier"], self.TEAM)
                # Increased Memory Limit is the app's: its extensions do not ask for it.
                self.assertEqual(install.INCREASED_MEMORY in ents, d == self.MAIN, d)

    def test_an_app_id_for_each_without_it(self):
        prepared = self.sign(install.Options())
        main = "com.a." + self.TEAM
        self.assertEqual(sorted(self.portal.added), sorted([main, main + ".widget", main + ".share"]))
        with zipfile.ZipFile(prepared.path) as z:
            ents = plistlib.loads(helpers.blob_at(z.read(self.WIDGET + "/W"), 5)[8:])
        self.assertEqual(ents["application-identifier"], "%s.%s.widget" % (self.TEAM, main))

    def test_a_free_team_with_one_app_id_left(self):
        nine = [portal.AppId("x%d" % n, "com.x%d.%s" % (n, self.TEAM), "X", {}, 1) for n in range(9)]
        apps = [a.identifier for a in nine]
        with self.assertRaises(install.InstallError) as e:
            self.sign(install.Options(), nine, apps)
        self.assertIn("this app needs 3, 1 of 10 are left", str(e.exception))
        self.assertTrue(str(e.exception).endswith(" Use main profile needs only one."))
        self.assertEqual(self.sign(install.Options(main_profile=True), nine, apps).main_id, "com.a." + self.TEAM)
        # A typed Bundle ID: the team appended, the extensions under it.
        prepared = self.sign(install.Options(main_profile=True, custom_bundle_id="org.example.mine"), nine, apps)
        self.assertEqual(prepared.main_id, "org.example.mine." + self.TEAM)
        self.assertEqual(prepared.ids[self.WIDGET], "org.example.mine." + self.TEAM + ".widget")
        # Its App ID already registered and the app gone: taken again, no
        # new one, and the one App ID left is not spent.
        mine = portal.AppId("mine", "org.example.mine." + self.TEAM, "Mine", {}, 1)
        self.portal = FakePortal(self.cert.der)
        prepared = self.sign(install.Options(main_profile=True, custom_bundle_id="org.example.mine"),
                             nine + [mine], apps)
        self.assertEqual(prepared.main_id, mine.identifier)
        self.assertEqual(self.portal.added, [])
        # The target identifier on the device under an app another tool
        # installed: signed over it, never renamed (owner, 2026-12-25).
        install.save_installed([])
        self.addCleanup(install.save_installed, [])
        self.assertEqual(self.sign(install.Options(main_profile=True), [],
                                   ["com.a." + self.TEAM]).main_id, "com.a." + self.TEAM)

    def test_kept_and_refreshed_with_the_one_profile(self):
        o = install.Options.of(install.Options(main_profile=True).json())
        self.assertTrue(o.main_profile)
        self.assertFalse(install.Options.of({"remove_extensions": False}).main_profile, "installed before 1.3.4")
        main = "com.a." + self.TEAM
        e = install.Installed(bundle_id=main, team=self.TEAM, cert_serial=self.cert.serial, options=o,
                              ids={self.MAIN: main, self.WIDGET: main + ".widget"})
        self.assertTrue(e.signing_options().main_profile)
        sent = []
        saved = services.install_profile
        services.install_profile = lambda session, profile: sent.append(profile)
        self.addCleanup(setattr, services, "install_profile", saved)
        sh = install.Shared(self.cert, [portal.AppId("id", main, "A", {}, 1)], [main])
        out = install.install_profiles(lambda: None, install.fetch_profiles(self.portal, self.TEAM, [e], sh, lambda s: None), lambda s: None, self.TEAM)
        self.assertEqual(out[0][0], "ok")
        self.assertEqual((self.portal.profiles, len(sent)), ([main], 1))
        # Without it each extension's App ID is wanted: one gone needs the full refresh.
        e.options = install.Options()
        self.assertEqual(install.install_profiles(lambda: None, install.fetch_profiles(self.portal, self.TEAM, [e], sh, lambda s: None), lambda s: None, self.TEAM)[0][0], "full")

    def test_refresh_shows_the_apps_own_profile_date(self):
        # An extension's profile ending sooner does not hold the app back (issue 116),
        # at the refresh itself as at renewed_elsewhere's check after it.
        main = "com.a." + self.TEAM
        e = install.Installed(bundle_id=main, team=self.TEAM, cert_serial=self.cert.serial,
                              ids={self.MAIN: main, self.WIDGET: main + ".widget"})
        apps = [portal.AppId("id-main", main, "A", {}, 1),
                portal.AppId("id-widget", main + ".widget", "W", {}, 1)]
        fetched = (self.cert, [apps], {"id-main": ((b"main", 2000000000), None),
                                       "id-widget": ((b"widget", 1000000000), None)})
        saved = services.install_profile
        services.install_profile = lambda session, profile: None
        self.addCleanup(setattr, services, "install_profile", saved)
        out = install.install_profiles(lambda: None, fetched, lambda s: None, self.TEAM, [e])
        self.assertEqual(out[0], ("ok", 2000000000, self.cert.serial))

    def test_refresh_restores_groups_in_one_assign(self):
        """Assigning replaces an App ID's groups (official 1.7.4): the
        missing ones and the ones the profile already has go in one call,
        not one by one taking each other's place."""
        main = "com.a." + self.TEAM
        groups = ["group.a." + self.TEAM, "group.b." + self.TEAM]
        e = install.Installed(bundle_id=main, team=self.TEAM, cert_serial=self.cert.serial,
                              ids={self.MAIN: main}, profile_groups={main: groups})
        self.portal.groups[main] = ["group.old." + self.TEAM]
        sh = install.Shared(self.cert, [portal.AppId("id", main, "A", {}, 1)], [main])
        fetched = install.fetch_profiles(self.portal, self.TEAM, [e], sh, lambda s: None)
        self.assertIsNone(fetched[2]["id"][1])
        self.assertEqual(self.portal.assigned,
                         [(main, ["grp-" + g for g in groups + ["group.old." + self.TEAM]])])
        self.assertEqual(self.portal.groups[main], groups + ["group.old." + self.TEAM])

    def test_portal_group_ids_skip_a_refused_group(self):
        p = _Portal.__new__(_Portal)
        calls = []
        def call(name, team, body=None):
            calls.append((name, body))
            if name == "listApplicationGroups":
                return {"applicationGroupList": [{"identifier": "group.have", "applicationGroup": "id-have"}]}
            if name == "addApplicationGroup" and body["identifier"] == "group.refused":
                raise portal.PortalError("refused")
            if name == "assignApplicationGroupToAppId":
                return {}
            return {"applicationGroup": {"applicationGroup": "id-" + body["identifier"]}}
        p.call = call
        self.assertEqual(p.group_ids("T", ["group.have", "group.new", "group.refused"]),
                         {"group.have": "id-have", "group.new": "id-group.new"})
        app = portal.AppId("app1", "com.a", "A", {"APG3427HIY": True}, 1)
        self.assertTrue(p.assign_groups("T", app, ["id-have", "id-group.new"]))
        self.assertEqual(calls[-1], ("assignApplicationGroupToAppId",
                                     {"appIdId": "app1", "applicationGroups": ["id-have", "id-group.new"]}))

    def test_expired_local_app_without_ipa(self):
        from unittest.mock import patch
        main = "com.a." + self.TEAM
        entry = install.Installed(bundle_id=main, team=self.TEAM, cert_serial=self.cert.serial,
                                  expires=1, ipa_path="", source_url="")
        sh = install.Shared(self.cert, [portal.AppId("id", main, "A", {}, 1)], [main])
        def refresh():
            fetched = install.fetch_profiles(self.portal, self.TEAM, [entry], sh, lambda s: None)
            return install.install_profiles(lambda: None, fetched, lambda s: None, self.TEAM)[0]
        with patch.object(services, "install_profile") as send:
            self.assertEqual(refresh()[0], "ok")
            send.assert_called_once()
            sh.app_ids.clear()
            self.assertEqual(refresh()[2], install.APP_ID_EXPIRED)
            with self.assertRaisesRegex(app_mod.TaskError, "Add IPA"):
                app_mod.App().resign(app_mod.Job(None, None, None, "", ""), entry)

    def test_restore_local_id_without_ipa(self):
        from unittest.mock import patch
        main = "com.local." + self.TEAM
        group = "group." + main
        entry = install.Installed(bundle_id=main, original_id="com.local", team=self.TEAM, name="A",
                                  expires=1, cert_serial=self.cert.serial, increased_memory=True,
                                  profile_groups={main: [group]})
        sh = install.Shared(self.cert, [], [main])
        def refresh():
            fetched = install.fetch_profiles(self.portal, self.TEAM, [entry], sh, lambda s: None)
            return install.install_profiles(lambda: None, fetched, lambda s: None, self.TEAM)[0]
        with patch.object(services, "install_profile") as send:
            self.assertEqual(refresh()[0], "ok")
            self.assertEqual(self.portal.added, [main])
            self.assertEqual(self.portal.groups, {main: [group]})
            self.assertIn("INCREASED_MEMORY_LIMIT", self.portal.taken[main])
            self.assertEqual(refresh()[0], "ok")
            self.assertEqual(self.portal.added, [main])
            sh.app_ids.clear()
            entry.cert_serial = "revoked"
            self.assertEqual(refresh()[2], install.ANOTHER_CERTIFICATE)
            self.assertEqual(send.call_count, 2)
            entry.cert_serial = self.cert.serial
            with patch.object(self.portal, "add_app_id", side_effect=portal.PortalError("limit")):
                self.assertEqual(refresh()[2], install.APP_ID_EXPIRED)
            self.assertEqual(send.call_count, 2)

    def test_asked_when_ios_refuses_it(self):
        main = "com.a." + self.TEAM
        entry = install.Installed(name="A", bundle_id=main, ids={self.MAIN: main, self.WIDGET: main + ".widget"})
        job = type("Job", (), {"certificate": None, "cellular": False, "shared": [install.Shared(self.cert, [], [])]})()
        asked = []

        def store(answer):
            def ask(kind, title, message, options):
                asked.append((title, message, options))
                return answer(options)
            return type("Store", (), {"ask": staticmethod(ask)})()

        refused = services.ServiceError("install failed: ApplicationVerificationFailed Failed to verify code "
                                        "signature of A.app/PlugIns/W.appex : 0xe8008016 (The executable was "
                                        "signed with invalid entitlements.)")
        mp = install.Options(increased_memory=True, main_profile=True)
        decide = lambda answer, error=refused, opts=mp: app_mod.App.main_profile_refused(
            store(answer), job, error, opts, entry)
        each = decide(lambda o: o[0])
        self.assertEqual(asked[-1], ("Main profile refused", "iOS refused A with its extensions on the main profile.",
                                     ["An App ID for each extension (1 more)", "Install without extensions",
                                      "Cancel"]))
        self.assertEqual((each.main_profile, each.remove_extensions, each.increased_memory), (False, False, True))
        bare = decide(lambda o: o[1])
        self.assertEqual((bare.main_profile, bare.remove_extensions), (False, True))
        self.assertIsNone(decide(lambda o: None), "no page: the refusal stands")
        self.assertIsNone(decide(lambda o: "Cancel"))
        n = len(asked)
        # Not asked: a refusal of another kind, an upload that failed, no main profile.
        self.assertIsNone(decide(lambda o: o[0], services.ServiceError("install failed: APIInternalError Failed to "
                                                                       "unarchive journal entry data")))
        self.assertIsNone(decide(lambda o: o[0], services.ServiceError("afc: write failed")))
        self.assertIsNone(decide(lambda o: o[0], refused, install.Options(main_profile=False)))
        self.assertEqual(len(asked), n)

        # The next try keeps the App ID and identifiers of the refused one, and a new app stays new.
        tries = []

        def prepare(job_, ipa, opts, e, new):
            tries.append((opts.main_profile, e.bundle_id, new))
            return len(tries)

        def put(job_, ready):
            if ready == 1:
                fresh.bundle_id, fresh.ids = main, {self.MAIN: main, self.WIDGET: main + ".widget"}
                raise refused
            return "A is installed."

        fresh = install.Installed(name="A")
        me = type("Store", (), {"_prepare": staticmethod(prepare), "_put": staticmethod(put),
                                "taken_refused": staticmethod(lambda *a: None), "main_profile_refused": staticmethod(
            lambda job_, error, opts, e: app_mod.App.main_profile_refused(store(lambda o: o[0]), job_, error, opts,
                                                                          e))})()
        self.assertEqual(app_mod.App.sign_and_install(me, job, self.ipa, mp, fresh),
                         "A is installed.")
        self.assertEqual(tries, [(True, "", True), (False, main, True)])

class _NoSideStore:
    """An IPA without SideStore's framework, for groups_for."""
    files = {}


class PairingStates(unittest.TestCase):
    """Options › Pairing and loopback: iPadn's capsules, from what was measured."""

    def test_states(self):
        states = app_mod.pairing_states
        self.assertEqual(states(True, True, True, "ok"),
                         {"credential": "verified", "channel": "loopback", "classic": "none",
                          "remote": "verified", "loopback": "connected"})
        self.assertEqual(states(True, False, True, None, True, "ok", "direct_wifi"),
                         {"credential": "verified", "channel": "direct_wifi", "classic": "verified",
                          "remote": "needs_loopback", "loopback": "disconnected"})
        self.assertEqual(states(True, False, True, None, True, "no_direct"),
                         {"credential": "unverified", "channel": "disconnected", "classic": "no_direct",
                          "remote": "needs_loopback", "loopback": "disconnected"})
        self.assertEqual(states(True, True, True, "failed"),
                         {"credential": "failed", "channel": "loopback", "classic": "none",
                          "remote": "failed", "loopback": "connected"})
        self.assertEqual(states(False, False, False, None),
                         {"credential": "none", "channel": "disconnected", "classic": "none",
                          "remote": "none", "loopback": "disconnected"})

    def test_capsule_words_and_width(self):
        page = os.path.join(os.path.dirname(__file__), "..", "baristore", "page")
        with open(os.path.join(page, "setting.js"), encoding="utf-8") as f:
            options = f.read()
        # Every capsule three words (ucoooa, 2026-12-25).
        for word in ('t("Checking")', 't("Paired")', 't("Not verified")',
                     't("Connected")', 't("Not connected")',
                     't("Wi-Fi direct channel")',
                     't("Local loopback channel")', 't("Remove")',
                     't("Import")', 't("Export remote pairing file")',
                     '"Redo remote pairing"', 't("Not paired")'):
            self.assertIn(word, options)
        for gone in ('t("Paired successfully")', 't("Imported, not verified")',
                     't("Not successfully paired")', 't("Pair")'):
            self.assertNotIn(gone, options)
        for gone in ('t("Imported")', 't("Pairing credential")', 't("Local channel")',
                     't("Export pairing file")', 't("Pair again")'):
            self.assertNotIn(gone, options[options.index("VIEWS.pairing"):
                                            options.index("function removePairing")])
        self.assertNotIn("device_name", options[options.index("VIEWS.pairing"):options.index("function importPairing")])
        # Checked once on entry, each part shown as it lands, and
        # never re-checked by itself while the page stays open.
        for part in ('part: "classic"', 'part: "direct"',
                     'part: "remote"', 'part: "loopback"'):
            self.assertIn(part, options)
        # Four parts, each landing on its own: the direct channel
        # never waits for the classic session (ucoooa, 2026-12-25),
        # and no counter tracks them for a queued re-check.
        self.assertNotIn("let left", options)
        self.assertNotIn("pairOpenedAt", options)
        # Classic pairing with its channel, remote with its own
        # (ucoooa, 2026-12-25): classic, direct, remote, loopback.
        view = options[options.index("VIEWS.pairing"):options.index("function removePairing")]
        order = [view.index(x) for x in ('pairingFileRow("classic"',
                 't("Wi-Fi direct channel")', 'pairingFileRow("remote"',
                 't("Local loopback channel")', 't("Export remote pairing file")')]
        self.assertEqual(order, sorted(order))
        self.assertEqual(view.count('<div class="card ics">'), 3)      # + the remote endpoint's (1.7.7.1)
        self.assertNotIn("90000", options)
        # Scheme 1 (ucoooa, 2026-12-25): the row's Import/Remove
        # button left of the capsule, capsule flush right; both
        # kinds import when no file is kept.
        row = options[options.index("function pairingFileRow"):
                      options.index("VIEWS.pairing")]
        self.assertLess(row.index('t("Remove")'), row.index("${stateChip(chip)}"))
        self.assertLess(row.index('t("Import")'), row.index("${stateChip(chip)}"))
        self.assertIn("importPairing('${kind}')", row)
        self.assertNotIn("startPairing", row)
        # Export goes straight to the share sheet, no dialog between
        # (ucoooa, 2026-12-25).
        export = options[options.index("async function exportPairing"):
                         options.index("VIEWS.install")]
        self.assertIn("shareFile(r.file)", export)
        self.assertNotIn("ask(", export)
        with open(os.path.join(page, "base.css"), encoding="utf-8") as f:
            css = f.read()
        self.assertIn(".statechip { display: inline-flex; align-items: center; justify-content: center;", css)
        self.assertIn("width: 56px", css)
        self.assertNotIn(".statechip.wide", css)
        # Capsules carry text only, no mark in any state (ucoooa,
        # 2026-12-25): no check, no warning, no checking spinner.
        chip = options[options.index("function stateChip"):
                       options.index("const PAIR_CHECKING")]
        self.assertNotIn("ic(", chip)
        self.assertNotIn("capspin", chip)
        self.assertIn('return `<span class="statechip ${kind}">${label}</span>`;', chip)
        self.assertNotIn(".statechip svg", css)
        self.assertNotIn(".statechip .capspin", css)
        # The other capsules audited the same day: JIT and the
        # LiveContainer update pill lost their icons, a disabled
        # source's enable pill and the stopped capsule say it in
        # words; progress spinners stay (they show work running).
        with open(os.path.join(page, "mine.js"), encoding="utf-8") as f:
            mine = f.read()
        self.assertNotIn('${ic("bolt")} JIT', mine)
        self.assertNotIn("iconbtn", mine)
        self.assertIn('onclick="event.stopPropagation();lcUpdate(this)">${t("Update")}</button>', mine)
        with open(os.path.join(page, "sources.js"), encoding="utf-8") as f:
            sources = f.read()
        self.assertIn('>${t("Enable")}</button>', sources)
        with open(os.path.join(page, "boot.js"), encoding="utf-8") as f:
            boot = f.read()
        self.assertNotIn('class="ok bad"', boot)
        # Certificate values right-aligned like Until's (ucoooa,
        # 2026-12-25): copyline's flex rule must outrank the generic
        # tap-row value rule, and a long value wraps, not ellipsises.
        self.assertIn(".li.tap.copyline > .val { flex: 1;", css)
        self.assertIn("text-align: end; overflow-wrap: anywhere;", css)
        cert = options[options.index("VIEWS.certificates"):options.index("async function copyValue")]
        self.assertEqual(cert.count("copyLine(t("), 5)
        self.assertIn('line(t("Until")', cert)
        self.assertNotIn('class="val ell" dir="auto">${esc(v)}</span></button>', cert)

    def test_app_bar_icon_name_no_install_capsule(self):
        # Detail top bar (ucoooa, 2026-12-25): icon and name centred
        # together once scrolled, no black install capsule on the
        # right in any state; installing stays in the head button.
        page = os.path.join(os.path.dirname(__file__), "..", "baristore", "page")
        def read(name):
            with open(os.path.join(page, name), encoding="utf-8") as fh:
                return fh.read()
        nav, store, mine, css = read("nav.js"), read("store.js"), read("mine.js"), read("base.css")
        self.assertIn('return `${iconHtml(app, "i30")}<span class="barname ell" dir="auto">${esc(name)}</span>`;', nav)
        self.assertIn(".nav .mid .barname { min-width: 0; }", css)
        bar = store[store.index("function appBar("):store.index("/** The head's third line")]
        self.assertIn("return navBar(appBarMid(app, name));", bar)
        self.assertNotIn("get fill", bar)
        self.assertNotIn("installBar", store)
        self.assertNotIn("installLabel", store)
        # Source detail and local IPA detail share the bar; the
        # LiveContainer app page names itself the same way.
        self.assertIn("appBar(a, v?.app_name || a.name)", store)
        self.assertIn("appBar(app, ipa.name)", store)
        self.assertIn("navBar(appBarMid(lcPic(a), a.name)", mine)
        # Progress and cancel stay in the head's Install button.
        self.assertIn('class="btn instbtn busy"', store)
        self.assertIn('onclick="cancelInstall()"', store)

    def test_add_ipa_menu_split(self):
        # The + menu splits file from link (ucoooa, 2026-12-25):
        # Add a file goes straight to the picker, Download from a
        # link opens a link-only page with no Choose-a-file row.
        page = os.path.join(os.path.dirname(__file__), "..", "baristore", "page")
        def read(name):
            with open(os.path.join(page, name), encoding="utf-8") as fh:
                return fh.read()
        store, nav = read("store.js"), read("nav.js")
        menu = store[store.index("function addIpaMenu"):store.index("VIEWS.addipa")]
        self.assertIn('run: () => pickIpa()', menu)
        self.assertIn('run: () => push({ kind: "addipa" })', menu)
        view = store[store.index("VIEWS.addipa"):store.index("async function fetchIpa")]
        self.assertIn('pageHtml(t("Download from a link")', view)
        self.assertIn('id="ipaurl"', view)
        self.assertIn('t("Download")', view)
        self.assertNotIn("pickIpa", view)
        self.assertNotIn('t("Choose a file")', view)
        self.assertNotIn('t("From a link")', view)
        self.assertIn('addipa: () => t("Download from a link")', nav)

class Labels(unittest.TestCase):
    def test_app_id_labels(self):
        ids = [portal.AppId(i, i, n, {}, 0) for i, n in (
            ("com.rileytestut.AltStore.T", "AltStore"), ("com.rileytestut.AltStore.T.Widget", "HuskWidget"),
            ("com.kdt.livecontainer.T", "LiveContainer"), ("com.kdt.livecontainer.T.Share", "LCShare"),
            ("com.SideStore.SideStore.T", "SideStore"), ("com.SideStore.SideStore.T.AltWidget", "AltWidget"))]
        apps = [("com.rileytestut.AltStore.T", "Husk"), ("com.kdt.livecontainer.T", "LiveContainer")]
        entries = [install.Installed(bundle_id="com.rileytestut.AltStore.T", original_id="com.leviidev.Husk")]
        rows = [(r["title"], r["note"], r["app"]) for r in app_mod.label_app_ids(ids, apps, entries)]
        self.assertEqual(rows, [("AltStore", "used by Husk", "Husk"),
                                ("Husk", "created under the AltStore App ID", "Husk"),
                                ("LiveContainer", "", "LiveContainer"),
                                ("LiveContainer", "extension", "LiveContainer"),
                                ("SideStore", "", ""),
                                ("AltWidget", "under SideStore", "")])


OLD_MAC = "<MacBookPro13,3> <Mac OS X;10.12.6;16G29> <com.apple.AuthKit/1 (com.apple.akd/1.0)>"


class Anisette(unittest.TestCase):
    def info(self, c, ua):
        return {"client_info": c, "user_agent": ua}

    def test_claims_on_a_macos_library_server(self):
        adv = self.info(OLD_MAC, "akd/1.0 CFNetwork/811.5.4 Darwin/16.7.0")
        self.assertEqual(anisette.claim_info(anisette.ADVERTISED, adv), adv)
        self.assertEqual(anisette.claim_info(anisette.CURRENT_MAC, adv)["client_info"],
                         anisette.CURRENT_MAC_CLIENT_INFO)
        for c in anisette.CLAIMS:
            self.assertIsNotNone(anisette.Anisette.for_claim("https://example.invalid", adv, c, "a" * 16))

    def test_a_windows_server_is_only_itself(self):
        adv = self.info("<PC> <Windows;6.2(0,0);9200> <com.apple.AuthKit/1 (com.apple.iTunes/12.12.4.1)>",
                        "akd/1.0 CFNetwork/808.1.4")
        self.assertIsNotNone(anisette.Anisette.for_claim("https://example.invalid", adv, anisette.ADVERTISED, "a" * 16))
        self.assertIsNone(anisette.Anisette.for_claim("https://example.invalid", adv, anisette.CURRENT_MAC, "a" * 16))

    def test_android_library_is_recognised(self):
        self.assertTrue(anisette.android_adi(self.info(
            "<MacBookPro13,2> <macOS;13.1;22C65> <com.apple.AuthKit/1 (com.apple.dt.Xcode/3594.4.19)>", "")))
        self.assertTrue(anisette.android_adi(self.info("<Pixel 6> <Android;12;0> <com.apple.AuthKit/1 (com.apple.akd/1.0)>", "")))
        self.assertFalse(anisette.android_adi(self.info(OLD_MAC, "")))

    def test_baristores_source_not_answering_keeps_the_picks(self):
        """Uaococ's source, added by the user, not answering: 1.4.2's picks,
        cached, stay, as that source's."""
        clear_sources()
        pick = {"source": "BariStore", "source_url": "https://github.com/LiveContainer/LiveContainer/releases",
                "channel": "stable", "version": "3.8.0", "date": "", "url": "https://x/LiveContainer.ipa", "size": 0,
                "sha256": "", "min_os": "", "notes": "", "warning": "", "copy": ""}
        store.state.write_private(store.state.path("catalog.json"), json.dumps([
            {"key": "com.kdt.livecontainer|LiveContainer.ipa", "bundle_id": "com.kdt.livecontainer",
             "name": "LiveContainer", "featured": True, "recommended": True, "versions": [pick]}]))

        def get(c, url, accept):
            raise http.HttpError("timed out")

        saved = store.get
        store.get = get
        try:
            store.save_sources([store.source(store.OWN, "uaococ")])
            catalog, listed, _ = store.refresh()
        finally:
            store.get = saved
            clear_sources()
        self.assertEqual([(a["key"], [v["source_url"] for v in a["versions"]]) for a in catalog],
                         [("com.kdt.livecontainer|LiveContainer.ipa", [store.OWN])])
        self.assertTrue(listed[0]["own"] and listed[0]["error"])



class Portal(unittest.TestCase):
    def test_csr_verifies_with_openssl(self):
        path = os.path.join(helpers.scratch("csr"), "csr.pem")
        with open(path, "w") as f:
            f.write(portal.build_csr(crypto.rsa_generate()))
        out = subprocess.run(["openssl", "req", "-in", path, "-noout", "-verify", "-subject"], capture_output=True,
                             text=True)
        text = out.stdout + out.stderr
        self.assertIn("verify OK", text)
        self.assertIn("BariStore", text)

    def test_free_and_paid_teams(self):
        team = lambda kind, ms: {"type": kind, "memberships": [{"name": n} for n in ms]}
        self.assertTrue(portal.is_free(team("Individual", ["Xcode Free Provisioning Program"])))
        self.assertTrue(portal.is_free(team("Individual", [])))
        self.assertFalse(portal.is_free(team("Individual", ["Apple Developer Program"])))
        self.assertFalse(portal.is_free(team("Individual", ["Apple Developer Program", "Xcode Free Provisioning Program"])))
        self.assertFalse(portal.is_free(team("Company/Organization", [])))

    def test_reads_are_asked_again(self):
        # Issue 29: what only reads is asked again when the network or
        # Apple's server fails; what changes something is not.
        answers, slept = [], []

        class Reply:
            def __init__(self, status, text):
                self.status, self.text = status, text

            def read(self):
                return self.text

        class Http:
            def post(self, url, headers, body):
                a = answers.pop(0)
                if isinstance(a, Exception):
                    raise a
                return a

        class Gs:
            http = Http()

            def portal_headers(self):
                return type("H", (), {"pairs": lambda self: []})()

            def base_headers(self, json):
                return {}

        account = type("A", (), {"xcode_token": "t", "adsid": "d"})()
        p = portal.Portal(Gs(), account)
        ok = Reply(200, plistlib.dumps({"resultCode": 0, "appIds": []}))
        saved = portal.time.sleep
        portal.time.sleep = slept.append
        try:
            answers[:] = [http.HttpError("timed out"), Reply(503, b"<html>"), ok]
            self.assertEqual(p.call("listAppIds", "T")["appIds"], [])
            self.assertEqual(slept, list(portal.RETRY_WAITS))
            answers[:] = [http.HttpError("timed out")] * 3
            with self.assertRaises(portal.PortalError):
                p.call("listTeams")
            answers[:] = [http.HttpError("timed out"), ok]
            with self.assertRaises(portal.PortalError):
                p.call("addAppId", "T")
            self.assertEqual(len(answers), 1)
        finally:
            portal.time.sleep = saved

    def test_an_apple_tv_is_asked_for_as_one(self):
        """What registers a device and makes a profile names tvOS; the list of devices holds every kind."""
        sent = {}

        class Gs:
            class http:
                def post(url, headers, body):
                    sent[url.split("/ios/")[1].split(".")[0]] = plistlib.loads(body).get("subPlatform")
                    return type("Reply", (), {"status": 200, "read": lambda _: plistlib.dumps(
                        {"resultCode": 0, "devices": [], "provisioningProfile": {"encodedProfile": b"p"}})})()

            def portal_headers(self):
                return type("H", (), {"pairs": lambda self: []})()

            def base_headers(self, json):
                return {}
        account = type("A", (), {"xcode_token": "t", "adsid": "d"})()
        for tv, said in ((True, "tvOS"), (False, None)):
            p = portal.Portal(Gs(), account, tv)
            p.ensure_device("T", "UDID", "Living Room")
            p.profile("T", portal.to_app_id({"appIdId": "1", "identifier": "a.b"}))
            self.assertEqual(sent, {"listDevices": None, "addDevice": said, "downloadTeamProvisioningProfile": said})

    def test_names_are_cleaned(self):
        self.assertEqual(portal.clean_name("LiveContainer+SideStore"), "LiveContainer SideStore")
        self.assertEqual(portal.clean_name("!!!"), "BariStore App")


class Small(unittest.TestCase):
    def test_long_logs_keep_their_last_lines(self):
        path = os.path.join(helpers.scratch("log"), "log.txt")
        text = "".join("line %d\n" % n for n in range(300000))
        with open(path, "w") as f:
            f.write(text)
        log.trim(path)
        with open(path) as f:
            kept = f.read()
        self.assertTrue(400000 < len(kept) <= log.TRIMMED)
        self.assertTrue(kept.startswith("line ") and kept.endswith("line 299999\n") and text.endswith(kept))

    def test_second_factor_ways(self):
        listed = {"trustedPhoneNumbers": [{"id": 3, "pushMode": "voice", "numberWithDialCode": "+90 (•••) •••-••12"},
                                          {"id": 2, "pushMode": "sms", "nonFTEU": True}],
                  "authenticationType": "hsa2"}
        ways = gsa.ways_of(listed)
        self.assertEqual(ways.numbers, [(3, "+90 (•••) •••-••12", True), (2, "your trusted number", False)])
        self.assertFalse(ways.no_devices)
        nothing = gsa.ways_of({"noTrustedDevices": True})
        self.assertEqual((nothing.numbers, nothing.no_devices), ([], True))
        menu = gsa.prompt(("phone", 2, False), ways, "That code was wrong. Try again.")
        self.assertEqual(menu.message, "That code was wrong. Try again. Enter the code Apple texted to your trusted number.")
        self.assertEqual([v for v, _ in menu.options], ["call:3", "text:2", "call:2", "devices", "again"])
        self.assertEqual(gsa.answer_of("call:3"), ("way", ("phone", 3, True)))
        self.assertEqual(gsa.answer_of("text:2"), ("way", ("phone", 2, False)))
        self.assertEqual(gsa.answer_of("devices"), ("way", gsa.DEVICES))
        self.assertEqual(gsa.answer_of("again"), ("again",))
        self.assertEqual(gsa.answer_of(" 123-456 "), ("code", "123456"))
        refused = {"serviceErrors": [{"code": "-28248", "title": "Verification Failed",
                                      "message": "Verification codes can't be sent to this phone number at this time."}]}
        self.assertEqual(gsa.service_error(refused), (
            "-28248", "Verification Failed: Verification codes can't be sent to this phone number at this time."))
        self.assertIsNone(gsa.service_error(None))

    def test_redirects_chunks_gzip_and_kept_connections(self):
        import gzip
        listener = socket.create_server(("127.0.0.1", 0))
        port = listener.getsockname()[1]

        def serve():
            for connections in (1, 2):
                conn, _ = listener.accept()
                threading.Thread(target=answer, args=(conn, connections), daemon=True).start()

        def answer(conn, connections):
            with conn:
                f = conn.makefile("rb")
                while True:
                    line = f.readline()
                    if not line:
                        break
                    path, length = line.split(b" ")[1].decode(), 0
                    while True:
                        h = f.readline()
                        if h == b"\r\n":
                            break
                        if h.lower().startswith(b"content-length:"):
                            length = int(h.split(b":")[1])
                    body = f.read(length)
                    if path == "/old":
                        conn.sendall(b"HTTP/1.1 302 Found\r\nLocation: /new\r\nContent-Length: 0\r\n\r\n")
                    elif path == "/new":
                        packed = gzip.compress(b"hello, unpacked")
                        a, b = packed[:len(packed) // 2], packed[len(packed) // 2:]
                        out = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nContent-Encoding: gzip\r\n\r\n"
                        for part in (a, b):
                            out += b"%x\r\n" % len(part) + part + b"\r\n"
                        conn.sendall(out + b"0\r\n\r\n")
                    else:
                        reply = b"%s %d %s" % (body, connections, path.encode())
                        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(reply) + reply)

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        c = http.Client(timeout=10)
        r = c.get("http://127.0.0.1:%d/old" % port)
        self.assertEqual((r.status, r.text()), (200, "hello, unpacked"))
        r = c.post("http://127.0.0.1:%d/echo" % port, body=b"posted")
        self.assertEqual(r.text(), "posted 1 /echo")        # still the first connection
        r = http.Client(timeout=10, fresh=True).get("http://127.0.0.1:%d/x" % port)
        self.assertEqual(r.text(), " 2 /x")
        helpers.done(c)
        t.join(5)
        listener.close()

    def test_a_kept_connection_the_server_dropped(self):
        # One the server (or the network) closed while it was idle is not
        # taken again: a new one is made at once (1.4.0-alpha.5).
        listener = socket.create_server(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        accepted, done = [], threading.Event()

        def serve():
            for n in (1, 2):
                conn, _ = listener.accept()
                accepted.append(n)
                with conn, conn.makefile("rb") as f:
                    while f.readline() not in (b"\r\n", b""):
                        pass
                    reply = b"%d" % n
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1\r\n\r\n" + reply)
                    if n == 2:
                        done.wait(5)

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        c = http.Client(timeout=10)
        self.assertEqual(c.get("http://127.0.0.1:%d/a" % port).text(), "1")
        for _ in range(50):
            if len(accepted) == 1 and http._dropped(c._idle[("http", "127.0.0.1", port)][0][0]):
                break
            time.sleep(0.05)
        self.assertTrue(http._dropped(c._idle[("http", "127.0.0.1", port)][0][0]))
        self.assertEqual(c.get("http://127.0.0.1:%d/b" % port).text(), "2")
        self.assertFalse(http._dropped(c._idle[("http", "127.0.0.1", port)][0][0]))
        helpers.done(c)
        done.set()
        t.join(5)
        listener.close()



class Http(unittest.TestCase):
    """What the client does with answers and proxies that are not as they should be."""

    def server(self, *answers):
        """Its port and the heads it is sent; each connection gets the next answer, then its end."""
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        heads = []

        def serve():
            for answer in answers:
                conn, _ = listener.accept()
                with conn, conn.makefile("rb") as f:
                    head = b""
                    while not head.endswith(b"\r\n\r\n"):
                        head += f.readline()
                    heads.append(head.decode())
                    conn.sendall(answer)
        threading.Thread(target=serve, daemon=True).start()
        return listener.getsockname()[1], heads

    def test_an_answer_cut_short_is_no_answer(self):
        import gzip
        # No more of an answer than asked for is unpacked, however small it was sent.
        bomb = gzip.compress(bytes(50 << 20))
        r = http.Response.__new__(http.Response)
        r.raw = type("Raw", (), {"read1": lambda s, n, d=io.BytesIO(bomb): d.read(n), "length": 0, "will_close": True,
                                 "close": lambda s: None})()
        r._conn, r._release, r._done, r._inflating = None, None, False, False
        r._inflate = zlib.decompressobj(47)
        self.assertLessEqual(len(r.read(3 << 20)), 4 << 20)
        whole = 0
        while piece := r.chunk():
            whole += len(piece)
        self.assertEqual(whole, 47 << 20)
        packed = gzip.compress(b"x" * 1000)
        cut = (b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nhalf",
               b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\n\r\n" + packed[:-9])
        port, _ = self.server(*cut, b"HTTP/1.1 200 OK\r\n\r\nwhole")
        c = http.Client(timeout=5)
        for _ in cut:
            with self.assertRaisesRegex(http.HttpError, "broke off"):
                c.get("http://127.0.0.1:%d/" % port).read()
        self.assertEqual(c.get("http://127.0.0.1:%d/" % port).read(), b"whole", "no length: the end is the end")

    def test_addresses(self):
        port, heads = self.server(
            b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n",
            b"HTTP/1.1 302 Found\r\nLocation: /\xc4\xb1 b\r\nContent-Length: 0\r\n\r\n",
            b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n",
            b"HTTP/1.1 302 Found\r\nLocation: https://host:99999/\r\nContent-Length: 0\r\n\r\n")
        c, at = http.Client(timeout=5, fresh=True), "http://127.0.0.1:%d" % port
        c.get(at + "/My App-ı%20.ipa?a=b&c").read()
        c.get(at + "/moved").read()
        self.assertEqual([h.split()[1] for h in heads], ["/My%20App-%C4%B1%20.ipa?a=b&c", "/moved", "/%C4%B1%20b"])
        for url in (at + "/bad", "https://host:99999/", "https://[bad", "https://host:8a/x"):
            with self.assertRaisesRegex(http.HttpError, "not a web address"):
                c.get(url)

    def test_public_address_fake_ip_dns(self):
        # A proxy tunnel's fake-IP DNS answers 198.18.0.0/15 for names on
        # the internet (owner, 2026-12-24: the community modules were
        # refused with "A module may only use addresses on the internet.").
        # That range alone is let through; the Wi-Fi's own still is not.
        from unittest.mock import patch
        def answers(*ips):
            return patch.object(http.socket, "getaddrinfo",
                                lambda *a, **k: [(2, 1, 6, "", (ip, 443)) for ip in ips])
        with answers("198.18.15.90"):
            self.assertEqual(http.public_address("raw.githubusercontent.com", 443), "198.18.15.90")
        with answers("192.168.1.1", "198.19.0.5"):
            self.assertEqual(http.public_address("example.com", 443), "198.19.0.5")
        for ips in (("192.168.1.1",), ("10.0.0.1",), ("127.0.0.1",), ("169.254.1.1",), ()):
            with answers(*ips), self.assertRaisesRegex(http.HttpError, "not on the internet"):
                http.public_address("example.com", 443)

    def test_one_bad_address_does_not_stop_the_others(self):
        from unittest.mock import patch
        self.addCleanup(store.save_sources, store.sources())
        store.save_sources([store.source("https://[bad/a.json", "Bad")])
        with patch.object(store, "client", lambda: http.Client(timeout=5)):
            store.refresh()
        self.assertEqual([s["error"] for s in store.with_errors(store.sources())], ["It could not be reached."])

    def test_a_code_apple_did_not_look_at(self):
        from unittest.mock import Mock, patch
        gs = Mock()
        for way, method, status, body, right in (
                (gsa.DEVICES, "get", 503, b"<html>", None), (("phone", 1, False), "post", 503, b"<html>", None),
                (("phone", 1, False), "post", 401, b"{}", False), (("phone", 1, False), "post", 200, b"{}", True)):
            getattr(gs.http, method).return_value = Mock(status=status, read=lambda body=body: body)
            with patch.object(gsa, "_second_factor_headers", return_value={}):
                if right is None:
                    with self.assertRaisesRegex(gsa.Other, "HTTP 503"):
                        gsa.check_code(gs, {}, way, "123456")
                else:
                    self.assertIs(gsa.check_code(gs, {}, way, "123456"), right)


class Newer(unittest.TestCase):
    # M4, the owner's S16: only a newer version is an update; by its numbers, else by the sources' dates.
    def test_numbers(self):
        v = lambda version, date="": {"version": version, "date": date}
        self.assertTrue(store.newer(v("1.10"), "1.9"))
        self.assertFalse(store.newer(v("1.9"), "1.10"))           # an older one is no update
        self.assertFalse(store.newer(v("1.2.0"), "1.2"))
        self.assertTrue(store.newer(v("2.0 (45)"), "1.9.9"))
        self.assertFalse(store.newer(v("1.0"), "1.0"))

    def test_dates_when_the_numbers_cannot_tell(self):
        v = lambda version, date="": {"version": version, "date": date}
        self.assertTrue(store.newer(v("1.2b", "2026-12-10"), "1.2", "2026-12-01"))
        self.assertFalse(store.newer(v("1.2b", "2026-11-10"), "1.2", "2026-12-01T10:00:00Z"))
        self.assertTrue(store.newer(v("nightly", "2026-12-10T10:00:00Z"), "nightly-old", "2026-12-09"))
        self.assertFalse(store.newer(v("1.2b"), "1.2", "2026-12-01"))     # no date: not told newer
        self.assertFalse(store.newer(v("1.2b", "2026-12-10"), "1.2"))
        self.assertFalse(store.newer(v("1.2b", "soon"), "1.2", "2026-12-01"))


class Defaults(unittest.TestCase):
    def tearDown(self):
        if os.path.exists(state.path("settings.json")):
            os.remove(state.path("settings.json"))

    def test_use_main_profile_as_the_team_is(self):
        # Feature 14: unset, the page puts it on for a free team, off for a paid one. 1.4.4's on was its
        # default (so a paid team's goes off); its off was the user's, and stays.
        for saved, now in (({"main_profile": True}, ""), ({"main_profile": False}, "off"), ({}, ""),
                           ({"main_profile": False, "install_main_profile": "on"}, "on")):
            state.write_private(state.path("settings.json"), json.dumps(saved))
            self.assertEqual(state.settings()["install_main_profile"], now, saved)
        self.assertNotIn("keep_id", state.settings())   # an older settings file's is ignored
        state.write_private(state.path("settings.json"),
                            json.dumps({"language": "en", "proxy": "http://x:1", "proxy_on": True, "theme": "dark"}))
        kept = state.settings()
        self.assertEqual(kept["theme"], "dark")
        for gone in ("language", "proxy", "proxy_on"):
            self.assertNotIn(gone, kept)   # removed in .13; an old file's are ignored

    def test_an_update_that_fails_keeps_its_ipa(self):
        # Feature 20: the old IPA goes once the new version is installed, not before.
        d = state.path("ipas")
        os.makedirs(d, exist_ok=True)
        old, new = os.path.join(d, "old.ipa"), os.path.join(d, "new.ipa")
        for path in (old, new):
            with open(path, "wb") as f:
                f.write(b"x")
        a = app_mod.App()
        install.save_installed([install.Installed(bundle_id="a.b.TEAM", original_id="a.b", name="A", version="1",
                                                  ipa_path=old)])
        a.offer = lambda e: ("a.b", 0, {"version": "2", "url": "https://x/a.ipa"})
        saved = store.download
        store.download = lambda v, progress: new
        self.addCleanup(lambda: (setattr(store, "download", saved), install.save_installed([])))

        def fails(job, ipa, opts, e):
            raise app_mod.TaskError("iOS refused it.")
        a.sign_and_install = fails
        with self.assertRaises(app_mod.TaskError):
            a.update_one(None, "a.b.TEAM")
        self.assertTrue(os.path.exists(old))
        self.assertEqual(install.installed()[0].ipa_path, old)

        def works(job, ipa, opts, e):
            install.save_installed([e])
        a.sign_and_install = works
        self.assertEqual(a.update_one(None, "a.b.TEAM"), "Updated A.")
        self.assertFalse(os.path.exists(old))
        self.assertEqual(install.installed()[0].ipa_path, new)


class Refreshes(unittest.TestCase):
    """A refresh's one line (S31), Cancel between its apps, and the version
    it never changes (issue 56)."""
    DAY = 86400

    def setUp(self):
        self.app = a = app_mod.App()
        now = int(time.time())
        cert = type("Cert", (), {"serial": "C1"})()
        self.job = app_mod.Job(None, (None, None), portal.Team("TEAM", "Me", "free", True), "udid", "iPhone")
        self.job.shared[0] = install.Shared(cert, [], ["a.TEAM", "b.TEAM", "c.TEAM"])
        a.job = lambda signer="", account="", download=False: self.job
        a.finish = lambda job: ""
        a.signer_of = lambda e: "apple"
        self.ident = accounts.new("")
        gsa.Account(email="me@example.com", ident=self.ident).save()
        state.write_private(state.mine("team", self.ident), "TEAM\nMe\nfree")
        a.i["setup"]["signed_in"] = True
        install.save_installed([install.Installed(bundle_id=i, original_id=i[:1], name=i[:1].upper(), version="1",
                                                  signed_by_id=True, team="TEAM",
                                                  expires=now + self.DAY // 2) for i in ("a.TEAM", "b.TEAM", "c.TEAM")])
        saved = install.fetch_profiles, install.install_profiles, store.download, portal.Portal
        portal.Portal = lambda *args: None
        plans = [[], ("its App ID b.TEAM expired and is registered again", install.APP_ID_EXPIRED),
                 ("it is signed with another certificate", install.ANOTHER_CERTIFICATE)]
        install.fetch_profiles = lambda portal_, team, entries, sh, status: (cert, plans[:len(entries)], {})
        install.install_profiles = lambda device, fetched, status, team, entries=(), again=True: [
            ("ok", now + 6 * self.DAY + 3600, "C1") if p == [] else ("full",) + p for p in fetched[1]]

        def restore():
            install.fetch_profiles, install.install_profiles, store.download, portal.Portal = saved
            install.save_installed([])
            accounts.forget(self.ident)
        self.addCleanup(restore)

    def resigned(self, fail=None):
        def resign(job, e):
            if e.name == fail:
                raise app_mod.TaskError(app_mod.NOT_LISTED)
            saved = install.installed()
            for x in saved:
                if x.bundle_id == e.bundle_id:
                    x.expires = int(time.time()) + 7 * self.DAY
            install.save_installed(saved)
        return resign

    def run_task(self, job):
        self.assertTrue(self.app.spawn("Refreshing all apps", None, job))
        for _ in range(200):
            task = self.app.snapshot()["task"]
            if task and task["done"]:
                return task
            time.sleep(0.05)
        self.fail("the task did not end")

    def test_refresh_check_answers_to_the_signer_alone(self):
        """The shared pre-check (this device and the other devices): by the
        record's mark alone, the four refusals, no other signer."""
        a = self.app
        cert_app = install.Installed(bundle_id="x", name="X", cert_serial="E1", signed_by_id=False)
        id_app = install.Installed(bundle_id="y", name="Y", signed_by_id=True, team="TEAM")
        self.assertEqual(a.refresh_check([cert_app], certs=[]), {"x": "Certificate deleted."})
        ent = type("Ent", (), {"serial": "E1", "until": lambda self, main, ids: 1,
                                "info": type("I", (), {"not_after": 1})()})()
        self.assertEqual(a.refresh_check([cert_app], certs=[ent]), {"x": "Certificate expired."})
        ent.until = lambda main, ids: int(time.time()) + 86400
        self.assertEqual(a.refresh_check([cert_app, id_app], certs=[ent]), {})   # both stand
        accounts.forget(self.ident)
        a.i["setup"].update(signed_in=False)
        self.assertEqual(a.refresh_check([id_app], certs=[ent]), {"y": "Not signed in to Apple ID."})
        self.ident = accounts.new("")
        gsa.Account(email="me@example.com", ident=self.ident).save()
        state.write_private(state.mine("team", self.ident), "OTHER\nMe\nfree")
        a.i["setup"]["signed_in"] = True
        self.assertEqual(a.refresh_check([id_app], certs=[ent]), {"y": "Apple ID changed."})

    def test_free_profile_full_said_short(self):
        """iOS refusing a fourth free-profile app: said short, any other
        error standing as it was."""
        with self.assertRaisesRegex(app_mod.TaskError, "Already 3 apps installed"):
            app_mod.full_refused(Exception("install failed: Maximum number of installed apps using a "
                                     "free developer profile has been reached"))
        app_mod.full_refused(Exception("install failed: something else"))

    def test_staged_swap_refused_said_short_with_the_name(self):
        from baristore import texts
        with self.assertRaisesRegex(app_mod.TaskError, "Close iPadn and try again"):
            app_mod.staged_refused(
                Exception("install failed: APIInternalError Failed to make staged background "
                          "update live for app identity: [app.local.iPadn.TEAM/x]"), "iPadn")
        self.assertEqual(texts.tr("Close iPadn and try again."), "关掉 iPadn 再试")
        app_mod.staged_refused(Exception("install failed: APIInternalError something else"), "iPadn")

    def test_refresh_all_in_the_order_shown(self):
        # Refresh all goes in the order Apps shows (owner, 2026-12-26):
        # LiveContainer first, then by name, whatever the records' order,
        # and the records keep that order.
        now = int(time.time())
        install.save_installed([install.Installed(bundle_id=b, original_id=o, name=n, version="1",
                                                  signed_by_id=True, team="TEAM", expires=now + self.DAY)
                                for b, o, n in (("w.TEAM", "w", "WQManager"),
                                                ("i.TEAM", "i", "iPadn"),
                                                ("lc.TEAM", "com.kdt.livecontainer", "LiveContainer"))])
        seen = []
        self.app.refresh = lambda entries: seen.extend(e.name for e in entries)
        self.app.refresh_all()
        self.assertEqual(seen, ["LiveContainer", "iPadn", "WQManager"])
        self.assertEqual([e.name for e in install.installed()],
                         ["WQManager", "iPadn", "LiveContainer"])

    def test_each_app_its_own_state(self):
        # Refresh all: the pill of the app going is busy, done ones done, the rest waiting.
        seen = {}
        def resign(job, e):
            seen[e.name] = dict(self.app.snapshot()["task"].get("apps") or {})
            return self.resigned()(job, e)
        self.app.resign = resign
        self.run_task(lambda a: a.refresh_all())
        self.assertEqual(seen["B"], {"a.TEAM": "done", "b.TEAM": "busy", "c.TEAM": "waiting"})
        self.assertEqual(seen["C"], {"a.TEAM": "done", "b.TEAM": "done", "c.TEAM": "busy"})

    def test_refresh_sources_only(self):
        # Source pulled down: the sources again, no self-update check; all failing is said.
        calls = []
        self.app.refresh_catalog_now = lambda: calls.append("catalog")
        self.app.check_self_update = lambda: calls.append("self")
        self.app.i["sources"] = [{"off": False, "error": ""}]
        self.app.refresh_sources()
        self.assertEqual(calls, ["catalog"])
        self.app.i["sources"] = [{"off": False, "error": "It could not be reached."}]
        with self.assertRaisesRegex(app_mod.TaskError, "Could not load sources"):
            self.app.refresh_sources()

    def test_one_line(self):
        from baristore import main
        self.app.resign = self.resigned("C")
        report = "已刷新 2 个，1 个失败。"
        with self.assertRaises(app_mod.Summary) as e:
            self.app.refresh_all()
        self.assertEqual(str(e.exception), report)
        task = self.run_task(lambda a: a.refresh_all())
        self.assertEqual((task["error"], task["summary"]), (report, True))
        out = io.StringIO()
        import contextlib
        with contextlib.redirect_stdout(out):
            self.assertFalse(main.ended(task, "Couldn't refresh the apps"))
        self.assertEqual(out.getvalue(), report + "\n", "a Shortcut gets the line alone")
        self.app.resign = self.resigned()
        task = self.run_task(lambda a: a.refresh_all())
        self.assertEqual((task["error"], task["step"]), ("", "已刷新 3 个 App。"))
        install.save_installed([])
        self.assertEqual(self.run_task(lambda a: a.refresh_all())["step"], "没有需要刷新的 App。")

    def test_missing_local_ipa_explains_why_it_was_needed(self):
        with self.assertRaises(app_mod.Summary) as error:
            self.app.refresh_all()
        line = str(error.exception)
        self.assertEqual(line, "已刷新 1 个，2 个失败。")

    def test_certificate_apps_apart(self):
        """Refresh all is the Apple ID's apps alone (owner, 2026-12-24): a
        certificate's are not refreshed, waited on or counted."""
        from baristore import main
        ends = [0]
        ent = type("Ent", (), {"serial": "E1", "until": lambda self, main, ids: ends[0]})()
        entries = install.installed()
        entries[1].cert_serial = entries[2].cert_serial = "E1"
        entries[1].signed_by_id = entries[2].signed_by_id = False
        install.save_installed(entries)
        self.app.signer_of = lambda e: "E1" if e.cert_serial == "E1" else "apple"
        saved_load = app_mod.certificates.load_all
        self.addCleanup(setattr, app_mod.certificates, "load_all", saved_load)
        app_mod.certificates.load_all = lambda: [ent]
        jobs = {"E1": app_mod.Job(None, (None, None), None, "udid", "iPhone", certificate=ent)}
        self.app.job = lambda signer="", account="", download=False: jobs.get(signer, self.job)
        task = self.run_task(lambda a: a.refresh_all())
        self.assertEqual(task["step"], "已刷新。")
        self.assertEqual(set(task.get("apps") or {}), {"a.TEAM"}, "no certificate pill is touched")
        # Its profile renewed for longer (the certificate added again): still
        # not Refresh all's business; its own pill (refresh) signs it again.
        ends[0], signed = int(time.time()) + 90 * self.DAY, []
        self.app.resign = lambda job, e: signed.append(e.bundle_id)
        self.assertEqual(self.run_task(lambda a: a.refresh_all())["step"], "已刷新。")
        self.assertEqual(signed, [])
        # One deleted on the device is forgotten, not installed again; another signer's record is not touched by it.
        signed.clear()
        saved_apps = app_mod.services.installed_apps
        self.addCleanup(setattr, app_mod.services, "installed_apps", saved_apps)
        app_mod.services.installed_apps = lambda session: [{"CFBundleIdentifier": "c.TEAM"}]
        jobs["E1"].versions, report = None, app_mod.Report()
        self.app.refresh_certificate(jobs["E1"], [e for e in install.installed() if e.cert_serial == "E1"], report)
        self.assertEqual((signed, report.gone), (["c.TEAM"], ["B"]))
        self.assertEqual([e.bundle_id for e in install.installed()], ["a.TEAM", "c.TEAM"])
        from baristore import texts
        self.assertEqual(texts.clauses("已刷新 1 个 App。", "有效期 1 天。"), "已刷新 1 个 App，有效期 1 天。")

    def test_cancel_between_apps(self):
        from baristore import main
        asked = []

        def resign(job, e):
            self.app.cancel_task()
            self.assertTrue(self.app.snapshot()["task"]["cancelling"])
            asked.append(self.app.ask("choice", "Asked after Cancel", "", ["Yes"]))     # answered at once
            self.app.step("Signing %s" % e.name)
        self.app.resign = resign
        task = self.run_task(lambda a: a.refresh_all())
        self.assertEqual(task["error"], "已刷新 1 个，2 个失败。")
        self.assertEqual(asked, [None])
        # iOS installing what it was sent: Cancel waits for its end.
        self.app.uncancellable = True
        self.app.cancelled.set()
        task = self.run_task(lambda a: (a.step("Installing 50%"), "installed")[1])
        self.assertEqual((task["error"], task["step"]), ("", "installed"))
        self.app.uncancellable = False
        self.app.cancelled.set()
        self.app.step("Not on the task's thread: no Cancel here")

    def ipa(self, version, build, identifier="a"):
        path = os.path.join(state.path("ipas"), "%s-%s-%s.zip" % (identifier, version, build))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        info = plistlib.dumps({"CFBundleIdentifier": identifier, "CFBundleShortVersionString": version,
                               "CFBundleVersion": build, "CFBundleExecutable": "A", "CFBundleName": "A"})
        helpers.make_ipa(path, [("Payload/A.app/Info.plist", info, 0o644), ("Payload/A.app/A", b"x", 0o755)])
        return path

    def test_the_installed_version_again(self):
        """Issue 56: the stored IPA cleared, a refresh downloads the version
        installed, never another (S23)."""
        got = []
        served = {}

        def download(v, progress):
            got.append(v["url"])
            if v["url"] not in served:
                raise RuntimeError("The IPA could not be downloaded. It answered HTTP 404.")
            path = os.path.join(state.path("ipas"), "dl-%d.ipa" % len(got))
            shutil.copy(served[v["url"]], path)
            return path
        store.download = download
        listed = lambda version, url: {"version": version, "url": url, "source_url": "https://s/x.json",
                                       "channel": "", "date": "", "size": 0, "sha256": ""}
        a = self.app
        a.i["catalog"] = [{"key": "a", "bundle_id": "a", "versions": [listed("2.0", "https://s/2.ipa"),
                                                                     listed("1.0", "https://s/1.ipa")]}]
        e = install.Installed(bundle_id="a.TEAM", original_id="a", name="A", version="1.0", store_key="a",
                              origin="https://s/x.json", source_url="https://s/latest.ipa", ipa_version="1.0",
                              ipa_build="10", ipa_path="/gone.ipa")
        served.update({"https://s/1.ipa": self.ipa("1.0", "10"), "https://s/2.ipa": self.ipa("2.0", "20"),
                       "https://s/latest.ipa": self.ipa("2.0", "20")})
        path = a.same_version(e)
        self.assertEqual((got[-1], bundle.peek(path).version), ("https://s/1.ipa", "1.0"))
        # Not listed now: where it came from, if that still gives it.
        a.i["catalog"][0]["versions"].pop()
        with self.assertRaises(app_mod.TaskError) as no:
            a.same_version(e)
        self.assertEqual((str(no.exception), got[-1]), (app_mod.NOT_LISTED, "https://s/latest.ipa"))
        self.assertEqual([n for n in os.listdir(state.path("ipas")) if n.startswith("dl-")], ["dl-1.ipa"],
                         "the other version is not kept")
        served["https://s/latest.ipa"] = self.ipa("1.0", "11")
        with self.assertRaises(app_mod.TaskError):
            a.same_version(e)                   # another build of 1.0
        served["https://s/latest.ipa"] = self.ipa("1.0", "10")
        self.assertEqual(bundle.peek(a.same_version(e)).build, "10")
        served["https://s/latest.ipa"] = self.ipa("1.0", "10", "b")
        with self.assertRaises(app_mod.TaskError):
            a.same_version(e)                   # another app
        del served["https://s/latest.ipa"]
        with self.assertRaises(app_mod.TaskError) as no:
            a.same_version(e)
        self.assertEqual(str(no.exception), app_mod.NOT_LISTED)
        # Signed by 1.4.4: the version its source listed.
        old = install.Installed(bundle_id="a.TEAM", original_id="a", name="A", version="1.0 (10)", store_key="a",
                                source_url="https://s/old.ipa", ipa_path="/gone.ipa")
        served["https://s/old.ipa"] = self.ipa("1.0", "10")
        self.assertTrue(a.same_version(old))
        # A file the user chose: nothing to download it from.
        e.source_url = ""
        with self.assertRaises(app_mod.TaskError) as no:
            a.same_version(e)
        self.assertIn("Add it again with Add IPA", str(no.exception))

    def test_same_version(self):
        self.assertTrue(store.same_version("1.2", "45", "1.2"))
        self.assertTrue(store.same_version("1.2", "45", "v1.2.0"))
        self.assertTrue(store.same_version("1.2.0", "45", "1.2.0 (45)"))
        self.assertFalse(store.same_version("1.3", "45", "1.2"))
        self.assertFalse(store.same_version("nightly", "", "1.2"))


class RemoteEndpoint(unittest.TestCase):
    def test_kept_once_the_device_is_reached(self):
        from unittest.mock import patch
        from baristore.device import session
        a, tried = app_mod.App(), []
        self.addCleanup(state.save_settings, {"endpoint": ""})

        def try_remote(host, port, record):
            tried.append((host, port))
            if host == "away":
                raise session.OpenError(session.ENDPOINT_TUNNEL)
        with patch.object(session, "try_remote", try_remote):
            for bad, words in (("not a host", "Enter an IPv4 address"), ("away", "every TCP port")):
                with self.assertRaisesRegex(app_mod.TaskError, words):
                    a.set_endpoint(bad)
                self.assertEqual(state.settings()["endpoint"], "")
            a.set_endpoint(" 100.64.0.5:50000 ")
            self.assertEqual(state.settings()["endpoint"], "100.64.0.5:50000")
            self.assertFalse(a.page_task({"action": "install"}))        # no wait for a VPN, no Airplane Mode
            a.set_endpoint("")
            self.assertTrue(a.page_task({"action": "install"}))
        self.assertEqual(tried, [("away", None), ("100.64.0.5", 50000)])


class NetCase(unittest.TestCase):
    """A store off Wi-Fi in a test: the network and the loopback VPN as the test sets them, the question answered as
    the test says, waits the test acts on."""

    def setUp(self):
        from baristore.device import jit, session
        from baristore.pairing import netinfo
        self.net = {"wifi": False, "cellular": True, "vpn": True}
        names = [(netinfo, "wifi_joined", lambda: self.net["wifi"]),
                 (netinfo, "cellular_up", lambda: self.net["cellular"]),
                 (session, "looped", lambda wait: self.net["vpn"]),
                 (app_mod, "WAIT_POLL", 0.01), (app_mod, "VPN_BACK", 0)]
        saved = [(o, n, getattr(o, n)) for o, n, _ in names]
        for o, n, v in names:
            setattr(o, n, v)
        self.addCleanup(lambda: [setattr(o, n, v) for o, n, v in saved])
        self.jit, self.session = jit, session
        self.app = app_mod.App()
        self.app.interruptible_sleep = lambda secs: None
        self.asked = []
        self.replies = []       # (answer, what the user does as they answer)
        self.app.ask = self.ask

    def ask(self, kind, title, message, options=()):
        self.asked.append((title, message, list(options)))
        answer, effect = self.replies.pop(0)
        if effect:
            effect()
        return answer

    def in_task(self, fn, *args, check=None):
        """`fn` on a thread named as the task's; `check(task)` is called with the task's state until it returns
        True (a wait the test acts on), then the thread is joined."""
        out = {}

        def go():
            try:
                out["v"] = fn(*args)
            except BaseException as e:
                out["e"] = e
        t = threading.Thread(target=go, name="task")
        t.start()
        if check:
            end = time.monotonic() + 10
            while not check(self.app.i["task"] or {}) and time.monotonic() < end and t.is_alive():
                time.sleep(0.005)
        t.join(10)
        self.assertFalse(t.is_alive())
        if "e" in out:
            raise out["e"]
        return out.get("v")

    def waiting(self, kind, note=None):
        return lambda task: task.get("wait") == kind and (note is None or task.get("note") == note)


class MobileData(NetCase):
    """S27: off Wi-Fi a task goes on on mobile data by default (no
    question, ucoooa 2026-12-24); Apple and downloads first, then the
    device's part in Airplane Mode, each wait one the user acts on."""

    def test_shortcut_wait_and_recovery(self):
        from unittest.mock import patch
        from baristore import main
        from baristore.pairing import netinfo
        out = []
        with patch.object(main, "say", side_effect=out.append), patch.object(main, "refresh", return_value=0) as run, \
                patch.object(main, "task_store", return_value=(None, False)), patch.object(main.Running, "load"), \
                patch.object(netinfo, "wifi_joined", side_effect=[False, False, True]), patch.object(main.time, "sleep"):
            self.assertEqual(main.refresh_command(["--progress", "--wait-wifi=5"], None, False), 0)
            run.assert_called_once()
            self.assertEqual(out, ["STATUS: " + x for x in
                                   ("STARTED", "NO_WIFI", "WAITING_FOR_NETWORK", "RETRYING", "COMPLETED")])
            self.assertEqual(main.refresh_command(["--wait-wifi=301"], None, False), 2)

    def test_shortcut_timeout_never_starts_a_refresh(self):
        from unittest.mock import patch
        from baristore import main
        from baristore.pairing import netinfo
        with patch.object(main, "say") as say, patch.object(main, "refresh") as run, \
                patch.object(netinfo, "wifi_joined", return_value=False), \
                patch.object(main.time, "monotonic", side_effect=[0, 6]):
            self.assertEqual(main.refresh_command(["--progress", "--wait-wifi=5"], None, False), 1)
            run.assert_not_called()
            say.assert_called_with("STATUS: FAILED")

    def test_unknown_download_size_and_small_files(self):
        show = self.app.downloading()
        show(130000, 0)
        task = self.app.snapshot()["task"]
        self.assertEqual((task["step"], task["progress"]), ("Downloaded 0.13 MB", None))
        show(250000, 500000)
        task = self.app.snapshot()["task"]
        self.assertEqual((task["step"], task["progress"]), ("Downloading 0.25 of 0.5 MB", 50))

    def test_mobile_data_is_the_default_without_a_question(self):
        # ucoooa, 2026-12-24: no No Wi-Fi question; off Wi-Fi the task
        # simply goes on on mobile data, page task or command alike.
        a = self.app
        a.task_request = {"action": "install"}
        self.assertTrue(a.mobile_data())
        self.assertTrue(a.mobile_data())
        self.assertEqual(self.asked, [])
        for request in ({"action": "refresh_all", "command": True}, {}):
            a.on_mobile_data, a.task_request = None, request
            self.assertTrue(a.mobile_data())
        self.assertEqual(self.asked, [])
        # JIT in Airplane Mode (mobile data off) needs nothing.
        a.on_mobile_data, self.net["cellular"] = None, False
        self.assertFalse(a.mobile_data(near=True))
        self.assertEqual(self.asked, [])
        # Any other task in Airplane Mode still defaults to mobile data
        # (the internet step asks for Airplane Mode off later).
        a.on_mobile_data = None
        self.assertTrue(a.mobile_data())
        self.net["wifi"] = True
        a.on_mobile_data = None
        self.assertFalse(a.mobile_data())

    def run_task(self, job, request):
        a = self.app
        self.assertTrue(a.spawn("Installing A", request, job))
        for _ in range(500):
            task = a.snapshot()["task"]
            if task and task["done"]:
                return task
            time.sleep(0.01)
        self.fail("the task did not end")

    def test_the_answer_is_kept_for_a_follow_up_and_the_end_says_airplane_mode(self):
        a = self.app
        a.dismiss_task()

        def first(app):
            app.on_mobile_data = True
            self.net["cellular"] = False        # the device's step: Airplane Mode is on at the end
            return "A is installed."
        task = self.run_task(first, {"action": "install"})
        self.assertEqual(task["step"], "A is installed. You can turn off Airplane Mode now.")
        seen = []
        a.dismiss_task()
        task = self.run_task(lambda app: seen.append(app.mobile_data()) or "Sent.", {"action": "lc_certificate"})
        self.assertEqual((seen, self.asked), ([True], []), "a follow-up does not ask again")
        self.assertEqual(task["step"], "Sent. You can turn off Airplane Mode now.", "found in Airplane Mode")
        # Not remembered once the ten minutes passed; mobile data is
        # still the default, with no question either way.
        a.dismiss_task()
        a.mobile_until = time.monotonic() - 1
        self.run_task(lambda app: seen.append(app.mobile_data()) or "Sent.", {"action": "lc_certificate"})
        self.assertEqual(self.asked, [])
        a.dismiss_task()
        task = self.run_task(lambda app: setattr(app, "on_mobile_data", True) or self.net.update(cellular=True) or "Done.",
                             {"action": "install"})
        self.assertEqual(task["step"], "Done.")
        a.dismiss_task()
        self.net["wifi"] = True
        self.run_task(lambda app: seen.append(app.on_mobile_data) or "Done.", {"action": "install"})
        self.assertEqual(seen[-1], None)

    def test_a_plain_end_is_said_at_the_top_and_more_stays(self):
        # A plain success is a toast at the top (owner, 2026-12-23), and a refresh's, a delete's or
        # an install's failure too; a next step (a share too), a held note and every
        # other task stay in the done square for Done.
        a = self.app
        a.dismiss_task()
        for action in ("install", "install_local", "update_app", "update_all", "refresh",
                       "refresh_all", "sign_again", "app_options", "delete", "lc_install",
                       "lc_install_local", "sources_import", "import_certificate",
                       "revoke_certificate", "place_pairing", "lc_certificate", "add_home",
                       "update", "jit", "ipa_fetch", "save_records", "modules", "pair",
                       "login", "reauthenticate"):
            plain = self.run_task(lambda app: "Done.", {"action": action})
            self.assertTrue(plain["toast"], action)
            a.dismiss_task()
        held = self.run_task(lambda app: app.hold_done() or "A is installed. Delete its old copy.",
                             {"action": "install"})
        self.assertFalse(held["toast"], "a note to read stays")
        a.dismiss_task()
        trust = self.run_task(lambda app: "A is installed. First trust your Apple ID in Settings › "
                              "General › VPN & Device Management.", {"action": "install"})
        self.assertTrue(trust["toast"], "the trust note is a toast too (owner, 2026-12-23)")
        with open(os.path.join(os.path.dirname(__file__), "..", "baristore", "app.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("if first and not job.certificate and not opts.keep_signature else", src)  # a certificate (or its own signature) says no trust note
        self.assertIn("if old or memory:\n                self.hold_done()", src)
        a.dismiss_task()
        nxt = self.run_task(lambda app: app.offer_next(
            {"label": "Share the file", "share": {"password": "x"}}) or "Done.", {"action": "update_app"})
        self.assertFalse(nxt["toast"], "a next step stays")
        a.dismiss_task()

        def fail(app):
            raise app_mod.TaskError("No.")
        for action in ("refresh", "refresh_all", "delete", "install", "install_local",
                       "update_app", "update_all", "update"):
            failed = self.run_task(fail, {"action": action})
            self.assertTrue(failed["toast"], action + " failing is a toast")
            a.dismiss_task()
        for action in ("export_certificate",):
            other = self.run_task(lambda app: "Done.", {"action": action})
            self.assertFalse(other["toast"], action + " stays")
            a.dismiss_task()

        def airplane(app):
            app.on_mobile_data = True
            self.net["cellular"] = False
            return "A is installed."
        ended = self.run_task(airplane, {"action": "install"})
        self.assertFalse(ended["toast"], "turning Airplane Mode off is said and stays")
        a.dismiss_task()

    def test_airplane_mode_then_the_device(self):
        a, calls = self.app, []
        a.device = lambda wait=True, airplane=False, force=False, loopback=False: calls.append((airplane, force)) or "session"
        # Ends by itself when mobile data goes down.
        out = []
        t = threading.Thread(target=lambda: out.append(a.airplane()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_on":
            time.sleep(0.005)
        self.assertEqual(a.i["task"]["step"], "Turn on Airplane Mode.")
        self.assertEqual(calls, [])
        self.net["cellular"] = False
        t.join(10)
        self.assertEqual((out, calls), (["session"], [(True, False)]))
        self.assertEqual(a.i["task"]["wait"], "", "the page's Check goes with the wait")
        # Wi-Fi joined meanwhile will do.
        self.net.update(cellular=True, wifi=False)
        out.clear()
        t = threading.Thread(target=lambda: out.append(a.airplane()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_on":
            time.sleep(0.005)
        self.net["wifi"] = True
        t.join(10)
        self.assertEqual(out, ["session"])

    def test_mobile_data_returns_during_vpn_reconnect(self):
        a = self.app
        self.net.update(cellular=False, wifi=False)
        calls = []
        def reconnect():
            calls.append("vpn")
            self.net["cellular"] = True
            self.net["wifi"] = len(calls) > 1
        a.vpn_back = reconnect
        a.device = lambda **kw: calls.append("device") or "ok"
        def wait(kind, step, ready, note=""):
            if calls:
                self.assertFalse(ready())
                self.net["wifi"] = True
            self.assertTrue(ready())
            return False
        a.wait_for = wait
        self.assertEqual(self.in_task(a.airplane), "ok")
        self.assertEqual(calls, ["vpn", "vpn", "device"])

    def test_check_ends_a_wait_at_once(self):
        a, calls = self.app, []
        a.device = lambda wait=True, airplane=False, force=False, loopback=False: calls.append(force) or "session"
        # Airplane Mode on: mobile data still looks up, the user says it is on: the device is tried anyway.
        out = []
        t = threading.Thread(target=lambda: out.append(a.airplane()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_on":
            time.sleep(0.005)
        a.wait_check()
        t.join(10)
        self.assertEqual((out, calls), (["session"], [True]))
        # Airplane Mode off: the data connection is not waited for after a Check.
        self.net.update(cellular=False)
        a.on_mobile_data, a.task_request = True, {"action": "install"}
        slept = []
        a.interruptible_sleep = slept.append
        t = threading.Thread(target=a.online, name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_off":
            time.sleep(0.005)
        self.assertEqual(a.i["task"]["step"], "Turn off Airplane Mode.")
        a.wait_check()
        t.join(10)
        self.assertEqual(slept, [])
        # By itself: mobile data up, then a moment for the connection.
        t = threading.Thread(target=a.online, name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_off":
            time.sleep(0.005)
        self.net["cellular"] = True
        t.join(10)
        self.assertEqual(slept, [2])
        # Cancel is heard in a wait.
        self.net["cellular"] = False
        errors = []

        def go():
            try:
                a.online()
            except app_mod.Cancelled as e:
                errors.append(e)
        t = threading.Thread(target=go, name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_off":
            time.sleep(0.005)
        a.cancel_task()
        t.join(10)
        self.assertEqual(len(errors), 1)

    def test_online_only_where_it_applies(self):
        a = self.app
        self.net["cellular"] = False
        a.on_mobile_data = True
        a.task_request = {"action": "jit", "command": True}
        self.in_task(a.online, True)        # a Shortcut's command: no page to tap Check on
        a.task_request = {"action": "install"}
        a.online()          # not the task's thread: a page's own check never waits
        a.on_mobile_data = None
        self.in_task(a.online)      # a task that did not go on off Wi-Fi
        self.net.update(wifi=True)
        a.on_mobile_data = True
        self.in_task(a.online)      # Wi-Fi joined
        self.net.update(wifi=False, cellular=True)
        self.in_task(a.online)      # mobile data on: Apple is reachable

    def test_apple_and_downloads_wait_for_the_internet(self):
        a, events = self.app, []
        a.online = lambda need=False: events.append("online")
        a.require_account = lambda ident: None
        a.apple_pairs["a" * 16] = (None, type("Account", (), {"token_fresh": lambda s: True, "ended": False})())
        a.apple("a" * 16)
        saved = store.download
        self.addCleanup(setattr, store, "download", saved)
        store.download = lambda v, show: events.append("download") or "path"
        self.assertEqual(a.fetch({}), "path")
        self.assertEqual(events, ["online", "online", "download"])

    def test_the_loopback_vpn_after_airplane_mode(self):
        a, calls = self.app, []
        a.device = lambda wait=True, airplane=False, force=False, loopback=False: calls.append(force) or "session"
        self.net["cellular"] = False
        # Connected: nothing is asked of it before Airplane Mode. Back within the silent wait: nothing is shown.
        app_mod.VPN_BACK = 5
        replies = iter([True, False, True])
        self.session.looped = lambda wait: next(replies)
        self.assertEqual(self.in_task(a.airplane), "session")
        self.assertEqual(a.i["task"]["wait"], "")
        # Not back: its own wait, until it answers; a Check that finds it still away stays in it.
        app_mod.VPN_BACK = 0
        self.session.looped = lambda wait: self.net["vpn"]
        self.net["vpn"] = False
        out = []
        t = threading.Thread(target=lambda: out.append(a.airplane()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "vpn":
            time.sleep(0.005)
        self.assertEqual(a.i["task"]["step"], "Connect the loopback VPN.")
        a.wait_check()
        time.sleep(0.1)
        self.assertEqual((a.i["task"]["wait"], out), ("vpn", []))
        self.net["vpn"] = True
        t.join(10)
        self.assertEqual(out, ["session"])

    def test_the_loopback_vpn_is_asked_for_before_airplane_mode(self):
        a, calls = self.app, []
        a.device = lambda wait=True, airplane=False, force=False, loopback=False: calls.append(force) or "session"
        self.session.looped = lambda wait: self.net["vpn"]
        self.net["vpn"] = False
        out = []
        t = threading.Thread(target=lambda: out.append(a.airplane()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "vpn":
            time.sleep(0.005)
        self.assertEqual(calls, [])
        self.net.update(vpn=True, cellular=False)
        t.join(10)
        self.assertEqual((out, calls), (["session"], [False]))

    def test_a_jit_the_page_started_waits_for_the_loopback_vpn(self):
        # The page's button or a Home Screen icon: connect the loopback VPN, come back, and it goes on. Cancel ends the wait.
        a, calls = self.app, []
        self.net.update(wifi=True, vpn=False)
        a.device = lambda wait=True, airplane=False, force=False, loopback=False: calls.append(airplane) or "session"
        a.task_request = {"action": "jit"}
        out = []
        t = threading.Thread(target=lambda: out.append(a.jit_session()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "vpn":
            time.sleep(0.005)
        self.assertEqual((a.i["task"]["step"], calls), ("Connect the loopback VPN.", []))
        self.net["vpn"] = True
        t.join(10)
        self.assertEqual((out, calls), (["session"], [True]))
        self.net["vpn"] = False
        raised = []

        def waits():
            try:
                a.jit_session()
            except app_mod.Cancelled as e:
                raised.append(e)
        t = threading.Thread(target=waits, name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "vpn":
            time.sleep(0.005)
        a.cancelled.set()
        t.join(10)
        a.cancelled.clear()
        self.assertEqual((len(raised), calls), (1, [True]))

    def test_a_shortcuts_jit_fails_at_once_without_the_loopback_vpn(self):
        self.net.update(wifi=True, vpn=False)
        self.session.VPN_WAIT = 0.01
        self.addCleanup(setattr, self.session, "VPN_WAIT", 5)
        self.app.task_request = {"action": "jit", "command": True}
        self.app.wait_for = lambda *args: self.fail("a Shortcut's command does not wait")
        with self.assertRaises(app_mod.TaskError) as e:
            self.in_task(self.app.jit_session)
        self.assertEqual(str(e.exception), self.session.NO_VPN)

    def test_a_check_that_fails_stays_waiting(self):
        a, calls = self.app, []

        def device(wait=True, airplane=False, force=False):
            calls.append(force)
            if len(calls) == 1:
                raise app_mod.TaskError("The loopback VPN is not connected. Connect it and try again.")
            return "session"
        a.device = device
        out = []
        t = threading.Thread(target=lambda: out.append(a.airplane()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_on":
            time.sleep(0.005)
        a.wait_check()
        end = time.monotonic() + 10
        while (a.i["task"] or {}).get("note") != "Not reachable yet." and time.monotonic() < end:
            time.sleep(0.005)
        self.assertEqual((a.i["task"]["wait"], a.i["task"]["note"], out), ("airplane_on", "Not reachable yet.", []))
        a.wait_check()
        t.join(10)
        self.assertEqual((out, calls), (["session"], [True, True]))
        # Without a Check an error is the task's.
        calls.clear()
        self.net["cellular"] = False
        a.device = lambda **k: (_ for _ in ()).throw(app_mod.TaskError("no"))
        with self.assertRaises(app_mod.TaskError):
            self.in_task(a.airplane)

    def test_the_certificate_given_right_after_an_install(self):
        a = self.app
        cert = type("Cert", (), {"serial": "C1"})()
        job = app_mod.Job(None, (None, None), portal.Team("TEAM", "Me", "free", True), "udid", "iPhone")
        saved = install.shared
        self.addCleanup(setattr, install, "shared", saved)
        install.shared = lambda *args: install.Shared(cert, [], [])
        saved_portal = portal.Portal
        self.addCleanup(setattr, portal, "Portal", saved_portal)
        portal.Portal = lambda *args: None
        a.i["setup"]["signed_in"] = True
        a.ensure_shared(job)
        a.team = lambda ident: portal.Team("TEAM", "Me", "free", True)
        a.apple = lambda ident: self.fail("no Apple for the certificate the install verified")
        self.assertIs(a.signing_cert(ident="a" * 16), cert)
        # Another team: asked from Apple.
        a.team = lambda ident: portal.Team("OTHER", "Me", "free", True)
        a.apple = lambda ident: (None, None)
        saved_cert = install.certificate
        self.addCleanup(setattr, install, "certificate", saved_cert)
        other = type("Cert", (), {"serial": "C2"})()
        install.certificate = lambda p, team, ask: other
        a.step = lambda text: None
        self.assertIs(a.signing_cert(ident="a" * 16), other)

    def test_pairing_needs_wi_fi(self):
        a = self.app
        with self.assertRaises(app_mod.TaskError) as e:
            a.pair()
        self.assertEqual(str(e.exception), "Pairing needs Wi-Fi. Join Wi-Fi and try again.")

    def test_apple_first_then_airplane_mode(self):
        a, events = self.app, []
        cert = type("Cert", (), {"serial": "C1"})()
        job = app_mod.Job(None, (None, None), portal.Team("TEAM", "Me", "free", True), "udid", "iPhone",
                          reach=lambda: events.append("Airplane Mode") or "session")
        job.shared[0] = install.Shared(cert, [], [])
        entries = [install.Installed(bundle_id=i, name=i[0].upper()) for i in ("a.TEAM", "b.TEAM")]
        saved = install.fetch_profiles, install.install_profiles, portal.Portal
        self.addCleanup(lambda: (setattr(install, "fetch_profiles", saved[0]),
                                 setattr(install, "install_profiles", saved[1]), setattr(portal, "Portal", saved[2])))
        portal.Portal = lambda *args: None
        a.forget_missing = lambda on: self.fail("nothing is forgotten by the list last read")
        install.fetch_profiles = lambda p, team, es, sh, status: events.append("profiles from Apple") or (
            cert, [[], ("signed with another", install.ANOTHER_CERTIFICATE)], {})

        def put_profiles(device, fetched, status, team, entries=(), again=True):
            events.append("profiles on the device: %s" % device())
            return [("ok", 0, "C1"), ("full", "signed with another", install.ANOTHER_CERTIFICATE)]
        install.install_profiles = put_profiles
        a.resign = lambda job_, e, later=False: events.append("%s signed, later: %s" % (e.name, later)) or e.name
        a.install_ready = lambda job_, ready: events.append("%s installed on %s" % (ready, job_.session))
        report = app_mod.Report()
        a.refresh_apple(job, entries, report)
        self.assertEqual(events, ["profiles from Apple", "B signed, later: True", "Airplane Mode",
                                  "profiles on the device: session", "B installed on session"])
        self.assertEqual((report.ok, report.again), (["a.TEAM", "b.TEAM"], [("B", install.ANOTHER_CERTIFICATE)]))
        job = app_mod.Job(None, None, None, "udid", "iPhone", reach=lambda: "reached")
        self.assertTrue(job.cellular)
        self.assertEqual(job.device_ids([{"bundle_id": "a.b"}, {}]), ["a.b"], "the list last read")
        self.assertEqual((job.session, job.session), ("reached", "reached"))


class DiskImage(NetCase):
    """JIT's disk image: Wi-Fi as 1.4.4, in Airplane Mode as it is, on mobile data with the waits; Apple's ticket
    kept with what it was made for and used again when it fits."""

    def setUp(self):
        super().setUp()
        jit = self.jit
        names = ("ddi_kept", "ddi_download_size", "ddi_files", "ddi_installed", "ddi_nonce", "cryptex_ticket",
                 "ddi_install")
        saved = {k: getattr(jit, k) for k in names}
        self.addCleanup(lambda: [setattr(jit, k, v) for k, v in saved.items()])
        jit.forget_ticket()
        self.addCleanup(jit.forget_ticket)
        self.events = []
        self.kept = [False]
        self.nonce = [b"nonce-1"]
        self.refuse = [False]
        self.identity = {"Cryptex1,Version": "26.4", "Manifest": {"Cryptex1,GenericDmg": {"Digest": b"\x01\x02"}}}
        self.chip = {"img4_chip_ecid": 77}
        jit.ddi_kept = lambda: self.kept[0]
        jit.ddi_download_size = lambda client: 0 if self.kept[0] else 21_000_000

        def files(client, progress):
            if not self.kept[0]:
                self.events.append("files on %s" % ("mobile data" if self.net["cellular"] else "nothing"))
            self.kept[0] = True
            return self.identity, ["p"] * 4
        jit.ddi_files = files
        jit.ddi_installed = lambda s: False
        jit.ddi_nonce = lambda s, identity: self.events.append("nonce from %s" % s) or (self.chip, self.nonce[0])
        jit.cryptex_ticket = lambda client, identity, chip, nonce: self.events.append(
            "Apple on %s" % ("Wi-Fi" if self.net["wifi"] else "mobile data" if self.net["cellular"] else "nothing")) or \
            b"ticket-" + nonce

        def install_(s, identity, payloads, ticket):
            if self.refuse[0] and ticket.startswith(b"kept"):
                raise jit.JitError("the device refused it")
            self.events.append("installed on %s with %s" % (s, ticket.decode()))
        jit.ddi_install = install_
        a = self.app
        a.task_request = {"action": "jit"}
        self.sessions = iter(range(1, 99))
        a.device = lambda wait=True, airplane=False, force=False, loopback=False: "session %d" % next(self.sessions)
        a.ask = lambda kind, title, message, options=(): self.events.append(title) or options[0]
        a.i["setup"]["devmode"] = True
        a._close_session = lambda s: None
        a._close_open_sessions = lambda kind=None: None

        def wait_for(kind, step, ready, note=""):
            # The user toggles Airplane Mode as each step asks.
            self.events.append(kind)
            self.net["cellular"] = kind == "airplane_off"
            return False
        a.wait_for = wait_for

    def keep(self, nonce=b"nonce-1"):
        self.jit.keep_ticket(self.identity, self.chip, nonce, b"kept-" + nonce)

    def test_wifi_uses_the_ticket_kept(self):
        self.net["wifi"] = True
        self.keep()
        self.assertEqual(self.in_task(self.app.jit_device), "session 2")
        self.assertEqual(self.events[-1], "installed on session 1 with kept-nonce-1")
        self.assertNotIn("Apple on Wi-Fi", self.events)
        self.assertEqual(self.events[:2], ["Developer disk image", "files on mobile data"])

    def test_the_nonce_changed(self):
        self.net["wifi"] = True
        self.keep(b"older")
        self.assertEqual(self.in_task(self.app.jit_device), "session 2")
        self.assertEqual(self.events[-2:], ["Apple on Wi-Fi", "installed on session 1 with ticket-nonce-1"])
        # What Apple signed is kept: a second install with the same nonce needs no Apple.
        self.events.clear()
        self.in_task(self.app.jit_device)
        self.assertEqual([e for e in self.events if e.startswith("Apple")], [])
        self.assertEqual(self.jit.kept_ticket(self.identity, self.chip, b"nonce-1")[0], b"ticket-nonce-1")
        # Another device, another image: no.
        self.assertIsNone(self.jit.kept_ticket(self.identity, {"img4_chip_ecid": 1}, b"nonce-1"))
        self.assertIsNone(self.jit.kept_ticket(dict(self.identity, **{"Cryptex1,Version": "27"}), self.chip, b"nonce-1"))

    def test_the_kept_ticket_refused(self):
        self.net["wifi"] = True
        self.keep()
        self.refuse[0] = True
        self.in_task(self.app.jit_device)
        self.assertEqual(self.events[-2:], ["Apple on Wi-Fi", "installed on session 1 with ticket-nonce-1"])
        self.assertEqual(self.jit.kept_ticket(self.identity, self.chip, b"nonce-1")[0], b"ticket-nonce-1")

    def test_airplane_mode_asks_nothing_and_goes_to_the_device(self):
        self.net["cellular"] = False
        self.kept[0] = True
        self.keep()
        self.assertEqual(self.in_task(self.app.jit_device), "session 2")
        self.assertEqual(self.events, ["nonce from session 1", "installed on session 1 with kept-nonce-1"])
        self.assertEqual(self.asked, [])

    def test_mobile_data_in_the_waits_airplane_mode_asks_for(self):
        self.assertEqual(self.in_task(self.app.jit_device), "session 3")
        # No question: the files on mobile data, Airplane Mode on for the nonce, off for Apple, on for the install.
        self.assertEqual(self.events, ["Developer disk image", "files on mobile data", "airplane_on",
                                       "nonce from session 1", "airplane_off", "Apple on mobile data", "airplane_on",
                                       "installed on session 2 with ticket-nonce-1", "airplane_on"])

    def test_the_kept_ticket_saves_the_apple_step_in_airplane_mode(self):
        a = self.app
        a.on_mobile_data = True
        self.kept[0] = True
        self.net["cellular"] = False
        self.keep()
        self.in_task(a.jit_device)
        self.assertEqual(self.events, ["airplane_on", "nonce from session 1", "installed on session 1 with kept-nonce-1",
                                       "airplane_on"])

    def test_airplane_mode_without_the_files(self):
        # The first JIT, in Airplane Mode: off for the files, on again for a session of its own (the first one was
        # dropped as Airplane Mode went off), off for Apple, on for the install.
        self.net["cellular"] = False
        self.in_task(self.app.jit_device)
        self.assertEqual(self.events, ["airplane_off", "Developer disk image", "files on mobile data", "airplane_on",
                                       "nonce from session 2", "airplane_off", "Apple on mobile data", "airplane_on",
                                       "installed on session 3 with ticket-nonce-1", "airplane_on"])


class AppIdHolders(unittest.TestCase):
    def test_an_app_store_app_does_not_hold_baristores_app_id(self):
        # Issue 63: YouTube from the App Store (com.google.ios.youtube) on the device, BariStore's own App ID for the
        # IPA under it.
        ids = [type("Id", (), {"identifier": i, "name": n, "expires": ""})()
               for i, n in (("com.google.ios.youtube.TEAM1", "YouTube"), ("com.google.ios.youtube.TEAM1.share", "Share"),
                            ("com.google.ios.youtube.widget", "Widget"))]
        apps = [("com.google.ios.youtube", "YouTube")]
        rows = {r["identifier"]: (r["app"], r["note"]) for r in app_mod.label_app_ids(ids, apps, [], "TEAM1")}
        self.assertEqual(rows["com.google.ios.youtube.TEAM1"][0], "")
        self.assertEqual(rows["com.google.ios.youtube.TEAM1.share"][0], "")
        self.assertEqual(rows["com.google.ios.youtube.widget"], ("YouTube", "extension"))
        # BariStore's own app under its App ID is still the holder, with its extension.
        own = [("com.google.ios.youtube.TEAM1", "YouTube")]
        rows = {r["identifier"]: r["app"] for r in app_mod.label_app_ids(ids, own, [], "TEAM1")}
        self.assertEqual((rows["com.google.ios.youtube.TEAM1"], rows["com.google.ios.youtube.TEAM1.share"]),
                         ("YouTube", "YouTube"))


class Offline(unittest.TestCase):
    def setUp(self):
        clear_sources()

    def tearDown(self):
        clear_sources()

    def test_one_warning_when_no_address_is_found(self):
        # Issue 60 (S26): every source's address not found is a-Shell off the internet; one source that answers
        # is not.
        saved = store.read_source
        self.addCleanup(setattr, store, "read_source", saved)
        store.save_sources([store.source("https://a.example/s.json", "A", n=0),
                            store.source("https://b.example/s.json", "B", n=1)])
        found = {}

        def read(url, c=None):
            if url not in found:
                raise store.SourceError(store.why(http.HttpError("DNS lookup failed (nodename nor servname provided)")))
            return found[url]
        store.read_source = read
        store.refresh()
        self.assertTrue(store.offline())
        found["https://a.example/s.json"] = {"url": "https://a.example/s.json", "name": "A", "identifier": "a",
                                             "apps": []}
        store.refresh()
        self.assertFalse(store.offline())


class SelfUpdate(unittest.TestCase):
    def test_the_version_updates_shows(self):
        # E21: Updates shows BariStore as the other apps: the version the branch holds, and Now (its own).
        from baristore import update
        saved = update.published
        self.addCleanup(setattr, update, "published", saved)
        a = app_mod.App()
        for published, shown in (("99.0.0", "99.0.0"), (update.VERSION, ""), ("0.1.0", "")):
            update.published = lambda: published
            a.check_self_update()
            self.assertEqual(a.snapshot()["self"]["version"], shown)

    def test_version_ordering(self):
        # ucoooa, 2026-12-25: official three parts plus this fork's
        # build number alone. The old date format is not read.
        from baristore import update
        order = ["1.6.7", "1.6.7.10", "1.6.7.11", "1.6.8", "1.6.8.1"]
        keys = [update.key(v) for v in order]
        self.assertNotIn(None, keys)
        self.assertEqual(keys, sorted(keys))
        for lower, higher in zip(keys, keys[1:]):
            self.assertLess(lower, higher)
        self.assertLess(update.key("1.6.8-alpha.1"), update.key("1.6.8"))
        self.assertIsNone(update.key("1.6.7-20261225.9"))

    def test_install_line_validate_reads_the_version(self):
        # 1.6.7.10: validate.py (the install line's check) still read
        # only the old date form, so install.sh refused the download
        # with "Missing version" on ucoooa's phone. It reads the same
        # forms update.key does, and the package as shipped passes.
        from baristore import validate
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        validate.check(os.path.join(root, "baristore"))

    def test_the_update_pill_moves_with_the_download(self):
        # ucoooa, 2026-12-25: Setting's update pill sat at 8% until success.
        # The backend reports the whole progress now (ucoooa, 2026-12-27):
        # the download owns 8-90 by its real percent, unpacking/replacing
        # sits at 95, and the page holds no guessing table.
        pct = app_mod.overall_pct
        self.assertEqual([pct("update", "Downloading BariStore 9.9", p) for p in (0, 50, 100)],
                         [8, 49, 90])
        self.assertEqual(pct("update", "Installing BariStore 9.9", None, 90), 95)
        self.assertEqual(pct("update", "Asking for the newest build", None), 4)
        # An app install's download owns 8-35 (ucoooa, 2026-12-28: the
        # signing, packing and iOS's install take the larger share now).
        self.assertEqual([pct("install", "Downloading 5 of 10 MB", p) for p in (0, 50, 100)],
                         [8, 22, 35])
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "baristore", "page", "dialogs.js"), encoding="utf-8") as f:
            dialogs = f.read()
        self.assertNotIn("function taskPct", dialogs)
        self.assertNotIn("pctSeen", dialogs)
        with open(os.path.join(root, "baristore", "update.py"), encoding="utf-8") as f:
            source = f.read()
        # The unpack/replace step is reported, after the download and before
        # the new build is put in place.
        self.assertLess(source.index('progress("Downloading BariStore %s"'),
                        source.index('step("Installing BariStore %s" % version)'))
        self.assertLess(source.index('step("Installing BariStore %s" % version)'),
                        source.index("unpack(data, new)"))

    def test_quick_refresh_reports_four_even_stages(self):
        # ucoooa, 2026-12-25: the refresh pill's fill was a clock creep to
        # 92, saying nothing about where it waited. The backend reports
        # four even stages (25/50/75/100) and they are the whole progress
        # as they are; no time formula remains anywhere.
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "baristore", "app.py"), encoding="utf-8") as f:
            app = f.read()
        self.assertIn('self.progress("Checking the certificate, App IDs and apps", 25)', app)
        self.assertIn("lambda text: self.progress(text, 50)", app)
        self.assertIn("lambda text: self.progress(text, 75)", app)
        self.assertIn('self.progress("Installing the new profiles", 100)', app)
        pct = app_mod.overall_pct
        stages = [("Checking the certificate, App IDs and apps", 25),
                  ("Getting 2 new profiles", 50),
                  ("Installing the new profiles", 75),
                  ("Installing the new profiles", 100)]
        seen, got = 0, []
        for step, p in stages:
            seen = pct("refresh_all", step, p, seen)
            got.append(seen)
        self.assertEqual(got, [25, 50, 75, 99])   # capped under 100 while running

    def test_the_update_pill_shows_no_percent(self):
        # ucoooa, 2026-12-25: like the App page's busy pill, the self-update
        # pill is the fill and the spinner only, no percent text. The fill
        # still follows the backend's pct (the test above); only the number is gone.
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "baristore", "page", "setting.js"), encoding="utf-8") as f:
            options = f.read()
        row = options[options.index("function selfUpdateRow"):options.index("VIEWS.home_setting")]
        self.assertIn('<span class="get upd busy"><span class="fillbar" data-key="fill" '
                      'style="width:${pct || 0}%"></span><span class="capspin"></span></span>', row)
        self.assertNotIn("${pct}%", row)
        self.assertNotIn("selfprog", row)
        with open(os.path.join(root, "baristore", "page", "base.css"), encoding="utf-8") as f:
            self.assertNotIn("selfprog", f.read())

    def test_every_fill_is_keyed_and_the_update_pill_is_spinner_only(self):
        # ucoooa, 2026-12-27: tapping Update, the pill's fill ran backwards
        # from the middle before rising again — morph had reused another
        # span for the fill, and its width transition animated from that
        # span's width. Every fill is keyed, so morph only reuses a fill
        # for a fill: first drawn at its percent, then sliding forward.
        # The asked update pill is the spinner alone, no "Updating…" words;
        # the asked refreshing pill too (ucoooa, 2026-12-30: the words
        # flashed once before the busy pill's spinner alone).
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        page = {}
        for name in ("mine.js", "store.js", "setting.js"):
            with open(os.path.join(root, "baristore", "page", name), encoding="utf-8") as f:
                page[name] = f.read()
        for name, text in page.items():
            self.assertEqual(text.count('class="fillbar"'), text.count('class="fillbar" data-key="fill"'), name)
            self.assertGreater(text.count('class="fillbar"'), 0, name)
        self.assertIn('<button class="get upd busy" aria-label="${t("Updating apps")}" disabled>'
                      '<span class="capspin"></span></button>', page["mine.js"])
        self.assertNotIn('t(update ? "Updating…"', page["mine.js"])
        self.assertNotIn('<span>${t("Refreshing…")}</span>', page["mine.js"])

    def test_default_version_prefers_the_higher_source_and_capsules_have_no_buttons(self):
        # ucoooa, 2026-12-27: the same LiveContainer 3.8.16 from his source
        # (first) and AltGallery (later that day) defaulted to AltGallery's,
        # picked by date. By version number now, the same version keeping
        # the earlier source. And a bubble only says: no cross, no Try
        # again, no Check in any capsule (Cancel stays in the task's square).
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        page = {}
        for name in ("store.js", "dialogs.js", "boot.js", "screens.css", "sources.js"):
            with open(os.path.join(root, "baristore", "page", name), encoding="utf-8") as f:
                page[name] = f.read()
        for name in ("dialogs.js", "boot.js", "screens.css"):
            self.assertNotIn("capx", page[name], name)
            self.assertNotIn("tact", page[name], name)
        self.assertNotIn("cancelUpload", page["store.js"])
        self.assertNotIn("tryAgain", page["boot.js"])
        self.assertIn('onclick="cancelTask()"', page["dialogs.js"])   # the square's Cancel
        node = shutil.which("node")
        if not node:
            self.skipTest("no node")
        fn = page["store.js"].split("function defaultVersion(a) {", 1)[1].split("\n/** An app's page", 1)[0]
        script = "function defaultVersion(a) {" + fn + "\n" + """
const v = (version, date, extra) => ({version, date, ...extra});
const cases = [
  [{versions: [v("3.8.16", "2026-12-18T16:08:57Z"), v("3.8.16", "2026-12-18T23:59:59Z")]}, 0],
  [{versions: [v("3.8.16", "2026-12-18"), v("3.8.17", "2026-12-01")]}, 1],
  [{versions: [v("1.10", ""), v("1.9", "2026-12-18")]}, 0],
  [{versions: [v("2.0", ""), v("2", "2026-12-18")]}, 0],
  [{versions: [v("3.0", "", {warning: "old"}), v("2.0", "")]}, 1],
  [{versions: [v("3.0", "", {channel: "nightly"}), v("2.0", "")]}, 1],
];
for (const [a, want] of cases) {
  const got = defaultVersion(a);
  if (got !== want) { console.error(JSON.stringify(a), got, want); process.exit(1); }
}
"""
        out = subprocess.run([node, "-e", script], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)


class TaskPresentation(unittest.TestCase):
    """Item 30 (ucoooa, 2026-12-27): how a task shows, its whole progress
    and BariStore's own update state are the backend's alone."""

    def test_presentation_is_one_decision(self):
        show = app_mod.presentation
        for action in ("refresh", "refresh_all", "install", "install_local", "update_app",
                       "lc_install", "lc_install_local", "update"):
            self.assertEqual(show({"done": False, "action": action}), "place", action)
        for action in ("login", "delete", "jit", "modules", "ipa_fetch", ""):
            self.assertEqual(show({"done": False, "action": action}), "capsule", action)
        self.assertEqual(show({"done": False, "action": "pair"}), "pairing")
        self.assertEqual(show({"done": False, "action": "modules"}, pairing_waiting=True), "pairing")
        self.assertEqual(show({"done": True, "toast": True}), "toast")
        self.assertEqual(show({"done": True, "toast": False}), "square")
        self.assertEqual(show({"done": True, "toast": True, "silent": True}), "dismiss")
        self.assertEqual(show(None), "")

    def test_overall_pct_stages_and_only_forward(self):
        pct = app_mod.overall_pct
        def walk(steps):
            seen, stages, got = 0, set(), []
            for step, p in steps:
                seen = pct("install", step, p, seen, stages)
                stages.add(app_mod.stage_of(step))
                got.append(seen)
            return got
        # Downloaded, signed with an Apple ID: every stage in turn, iOS's
        # own install in small steps as its words change.
        self.assertEqual(walk([("Connecting", None), ("Downloading 5 of 10 MB", 0),
                               ("Downloading 5 of 10 MB", 100), ("Reading the app", 50),
                               ("Creating an App ID", None), ("Getting the profiles", None),
                               ("Signing 50%", 50), ("Packing the app", None),
                               ("Sending 50%", 50), ("Preparing installation", None),
                               ("Unpacking the app", None), ("Verifying the app", None),
                               ("Registering the app", None), ("Finishing installation", None),
                               ("Checking installation", None)]),
                         [5, 8, 35, 40, 43, 45, 54, 64, 72, 82, 86, 90, 93, 96, 97])
        # A local IPA has no download to jump over: reading owns its stretch.
        self.assertEqual(walk([("Connecting", None), ("Reading the app", 0),
                               ("Reading the app", 100), ("Getting the profile", None),
                               ("Signing 50%", 50), ("Packing the app", None),
                               ("Sending 50%", 50), ("Waiting for iOS to install the app", None)]),
                         [5, 8, 30, 36, 52, 64, 72, 80])
        # A certificate has no App ID or profile; as-signed only its check,
        # the sending and iOS's install. Neither jumps.
        self.assertEqual(walk([("Connecting", None), ("Reading the app", 50),
                               ("Signing 50%", 50), ("Packing the app", None),
                               ("Sending 100%", 100), ("Installing 100%", 100)]),
                         [5, 19, 47, 64, 78, 97])
        self.assertEqual(walk([("Connecting", None), ("Checking the app", None),
                               ("Sending 50%", 50), ("Installing 50%", 50)]),
                         [5, 8, 60, 88])
        # Waiting for iOS holds the step reached, never jumps to the end.
        self.assertEqual(walk([("Sending 100%", 100), ("Preparing installation", None),
                               ("Waiting for iOS to install the app", None)]),
                         [78, 82, 82])
        # A stage reporting less never takes the fill back.
        self.assertEqual(pct("install", "Downloading 5 of 10 MB", 0, 50), 50)
        self.assertEqual(pct("install", "Something else", None, 0), 4)
        self.assertEqual(pct("install", "Something else", 50, 0), 52)

    def test_short_step(self):
        short = app_mod.short_step
        self.assertEqual(short("Downloading 5 of 10 MB"), "Downloading the IPA")
        self.assertEqual(short("Signing 45%"), "Signing")
        self.assertEqual(short("Sending 50%"), "Sending")
        self.assertEqual(short("Checking the certificate"), "Checking…")
        self.assertEqual(short("Opening LiveContainer"), "Opening LiveContainer")
        self.assertEqual(short(""), "Working…")

    def test_snapshot_carries_show_pct_short_pip(self):
        a = app_mod.App()
        with a.lock:
            a.i["task"] = {"title": "Installing X", "step": "Signing 50%", "progress": 50,
                           "pct": 66, "error": "", "done": False, "action": "install",
                           "toast": False}
        task = a.snapshot()["task"]
        self.assertEqual((task["show"], task["pct"], task["short"], task["pip"]),
                         ("place", 66, "Signing", ""))
        with a.lock:
            a.i["task"].update(action="pair", step="Waiting for Settings")
        task = a.snapshot()["task"]
        self.assertEqual((task["show"], task["pip"]), ("pairing", "pair"))

    def test_self_update_state_one_place(self):
        from baristore import update
        saved = update.published
        self.addCleanup(setattr, update, "published", saved)
        a = app_mod.App()
        self.assertEqual(a.snapshot()["self"]["state"], "unknown")
        # The page's own check brings only a newer build to notice.
        update.published = lambda: update.VERSION
        a.check_self_update()
        self.assertEqual(a.snapshot()["self"]["state"], "unknown")
        update.published = lambda: "99.0.0"
        a.check_self_update()
        self.assertEqual(a.snapshot()["self"],
                         {"state": "available", "version": "99.0.0", "message": "", "kind": ""})
        # A tapped check says latest, and a failure, in the row.
        update.published = lambda: update.VERSION
        a.check_self_update(shown=True)
        self.assertEqual(a.snapshot()["self"]["state"], "latest")
        def boom():
            raise RuntimeError("GitHub could not be reached.")
        update.published = boom
        with self.assertRaises(RuntimeError):
            a.check_self_update(shown=True)
        state = a.snapshot()["self"]
        self.assertEqual((state["state"], state["kind"]), ("error", "check"))
        # The page's own failing check leaves the state as it was.
        with self.assertRaises(RuntimeError):
            a.check_self_update()
        self.assertEqual(a.snapshot()["self"], state)

    def test_self_update_task_states(self):
        from baristore import update
        saved = update.download_and_replace
        self.addCleanup(setattr, update, "download_and_replace", saved)
        a = app_mod.App()
        with a.lock:
            a.i["self"].update(state="available", version="99.0.0")
        update.download_and_replace = lambda step, progress=None: "99.0.0"
        a.on_updated = lambda: None
        self.assertEqual(a.update(), "Updated to 99.0.0.")
        self.assertEqual(a.snapshot()["self"],
                         {"state": "updated", "version": "99.0.0", "message": "", "kind": ""})
        def fail(step, progress=None):
            raise RuntimeError("BariStore could not be downloaded.")
        update.download_and_replace = fail
        with self.assertRaises(RuntimeError):
            a.update()
        state = a.snapshot()["self"]
        self.assertEqual((state["state"], state["kind"]), ("error", "update"))
        # Cancel is no failure: back to the newer build waiting.
        def cancel(step, progress=None):
            raise app_mod.Cancelled()
        update.download_and_replace = cancel
        with self.assertRaises(app_mod.Cancelled):
            a.update()
        self.assertEqual(a.snapshot()["self"]["state"], "available")
        update.download_and_replace = lambda step, progress=None: None
        self.assertEqual(a.update(), "Already up to date.")
        self.assertEqual(a.snapshot()["self"]["state"], "latest")


class ReadJson(unittest.TestCase):
    # The page asks for the state every 0.9 s: settings and installed apps are read again only when they changed.
    def test_read_again_once_changed(self):
        state.save_settings({"theme": "dark"})
        self.assertEqual(state.settings()["theme"], "dark")
        state.settings()["anisette_servers"].append("https://x")      # a caller's change stays its own
        self.assertEqual(state.settings()["anisette_servers"], [])
        state.save_settings({"theme": "light"})
        self.assertEqual(state.settings()["theme"], "light")
        install.save_installed([install.Installed(bundle_id="a.b.TEAM", name="A", version="1")])
        e = install.installed()[0]
        e.ids["x"] = "y"
        self.assertEqual(install.installed()[0].ids, {})
        install.save_installed([install.Installed(bundle_id="a.b.TEAM", name="A", version="2")])
        self.assertEqual(install.installed()[0].version, "2")
        install.save_installed([])
        state.save_settings({"theme": "system"})

    def test_what_another_build_left(self):
        """M11: settings and installed apps another build wrote (keys this one does not know, values of another
        type, entries that are no record) are read for what they hold of this one's; the page's state is made."""
        settings_path, registry = state.path("settings.json"), install.registry_path()
        self.addCleanup(lambda: (install.save_installed([]), state.write_private(settings_path, "{}")))
        state.write_private(settings_path, json.dumps({
            "theme": "dark", "swipe": "bridge", "keep_id": "yes", "news_off": "all", "jit_scripts": [],
            "anisette_servers": [7, "https://a.example"], "language": None, "setup_done": True}))
        s = state.settings()
        self.assertEqual((s["theme"], s["jit_scripts"]), ("dark", {}))
        self.assertNotIn("setup_done", s)
        self.assertNotIn("language", s)
        self.assertNotIn("news_off", s)
        self.assertNotIn("keep_id", s)
        self.assertNotIn("swipe", s)
        state.write_private(registry, json.dumps([
            1, "com.a", None, {"bundle_id": 5, "name": ["x"], "ids": [], "options": "bad", "expires": "soon"},
            {"bundle_id": "com.b.TEAM", "name": "B", "version": "2", "ipa_build": 3, "shelf": {"x": 1}}]))
        entries = install.installed()
        self.assertEqual([(e.bundle_id, e.name, e.ids, e.expires, e.ipa_build) for e in entries],
                         [("com.b.TEAM", "B", {}, 0, "")])
        self.assertNotIn("shelf", entries[0].json())
        a = app_mod.App()
        self.assertEqual([x["name"] for x in a.snapshot()["installed"]], ["B"])
        state.write_private(registry, "[{broken")
        self.assertEqual(install.installed(), [])
        state.write_private(settings_path, "\x00")
        self.assertEqual(state.settings()["theme"], "system")


class DeviceIds(unittest.TestCase):
    def test_device_ids_reads_the_device_apps(self):
        # Deleted by mistake in the 2026-12-23 slimming (install.shared called it still):
        # a certificate install of LiveContainer died with NameError. It is the device's
        # installed identifiers, for the taken-identifier check.
        from baristore import install
        saved = install.services.installed_apps
        install.services.installed_apps = lambda session: [
            {"CFBundleIdentifier": "com.kdt.LiveContainer"}, {"CFBundleIdentifier": 7}, {}]
        try:
            self.assertEqual(install.device_ids(object()), ["com.kdt.LiveContainer"])
        finally:
            install.services.installed_apps = saved


class PageScripts(unittest.TestCase):
    def test_one_apple_id_page_and_remote_pairing_name(self):
        # One Apple ID page (ucoooa, 2026-12-26): Setting's account card
        # pushes it and the sign-in form is on it, no page between; the
        # Anisette row is drawn the one way, its chosen server's address.
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore", "page")
        page = {}
        for name in ("account.js", "nav.js", "setting.js"):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                page[name] = f.read()
        self.assertNotIn("VIEWS.signin", page["account.js"])
        self.assertNotIn("signin", page["nav.js"])
        self.assertIn("VIEWS.account", page["account.js"])
        self.assertNotIn("VIEWS.account", page["setting.js"])
        self.assertIn("function anisetteRow()", page["account.js"])
        self.assertNotIn('t("Manual")', page["account.js"].split("VIEWS.anisette")[0])
        self.assertIn("Pair remotely on this device", page["setting.js"])
        self.assertNotIn("Pair on this device", page["setting.js"])

    def test_signin_fields_one_keyboard_and_empty_words(self):
        # One keyboard for both sign-in fields (ucoooa, 2026-12-26): both
        # are type text with the email keyboard, the password masked by CSS
        # instead of type password, whose secure keyboard differs and whose
        # switch jumped the page and misplaced the caret on the device; both
        # ask for no capitalising, correcting or spelling. No source added
        # is said with no button onward; the Apps empty words carry no full
        # stop.
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore", "page")
        page = {}
        for name in ("store.js", "mine.js", "account.js", "base.css"):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                page[name] = f.read()
        lines = {f: [ln for ln in page["account.js"].splitlines() if f'id="{f}"' in ln][0]
                 for f in ("email", "password")}
        for line in lines.values():
            for attr in ('type="text"', 'inputmode="email"', 'autocapitalize="none"',
                         'autocorrect="off"', 'spellcheck="false"'):
                self.assertIn(attr, line)
        self.assertIn('autocomplete="username"', lines["email"])
        self.assertIn('class="field masked"', lines["password"])
        self.assertIn('autocomplete="current-password"', lines["password"])
        self.assertIn(".field.masked { -webkit-text-security: disc; }", page["base.css"])
        self.assertIn('t("No source added yet")', page["store.js"])
        self.assertIn('t("No apps installed yet")', page["mine.js"])
        self.assertNotIn('t("No apps installed yet.")', page["mine.js"])

    def test_refresh_all_says_so_at_once(self):
        # Refresh all answers in the tap itself (ucoooa, 2026-12-26): the
        # cycle icon starts turning and the button stops taking taps before
        # BariStore's task state comes back, a redraw while the task runs
        # keeps it so, and the task's end (or the ask refused) brings the
        # still, tappable icon back (ucoooa, 2027-01-01).
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore", "page")
        with open(os.path.join(root, "mine.js"), encoding="utf-8") as f:
            mine = f.read()
        with open(os.path.join(root, "base.css"), encoding="utf-8") as f:
            css = f.read()
        body = mine.split("async function refreshAll(button) {")[1].split("\n}")[0]
        self.assertLess(body.index("button.disabled = true;"), body.index('await act("refresh_all")'),
                        "disabled in the tap, not when the answer comes")
        self.assertLess(body.index('button.classList.add("spinning");'), body.index('await act("refresh_all")'),
                        "the icon turns in the tap too, disabled against a second tap")
        self.assertIn("refreshAllAsked = false;", body)
        self.assertIn("if (!r.ok) toast(r.message, true);", body)
        self.assertIn('const refreshingAll = refreshAllAsked || (S.task && !S.task.done && S.task.action === "refresh_all");',
                      mine, "a redraw while the task runs keeps it turning and disabled, its end restores it")
        self.assertIn('class="refreshall${refreshingAll ? " spinning" : ""}" ${refreshingAll ? "disabled" : ""}', mine)
        self.assertIn('aria-label="${t(refreshingAll ? "Refreshing…" : "Refresh all")}"', mine)
        self.assertIn('${ic("cycle")}</button>', mine)
        self.assertIn('onclick="refreshAll(this)"', mine)
        self.assertIn(".refreshall:disabled { color: var(--muted); opacity: .5; }", css)
        self.assertIn(".refreshall.spinning svg.i { animation: spin 2s linear infinite; }", css,
                      "one turn in two seconds (ucoooa, 2027-01-01: one second turned too fast)")
        self.assertIn("animation: spin 1s steps(8) infinite;", css,
                      "the other turning marks keep their own pace")

    def test_shelf_heads_copy_their_suffix_and_say_no_count(self):
        # ucoooa, 2027-01-01: a shelf head's email copies whole on a tap,
        # as a certificate's Bundle ID already did (same button, same grey
        # suffix), and no head's right says how many apps the card holds.
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore", "page")
        with open(os.path.join(root, "mine.js"), encoding="utf-8") as f:
            mine = f.read()
        with open(os.path.join(root, "base.css"), encoding="utf-8") as f:
            base = f.read()
        with open(os.path.join(root, "screens.css"), encoding="utf-8") as f:
            screens = f.read()
        self.assertIn('<button class="headcopy headsub ell" dir="ltr" data-v="${esc(k.email)}" '
                      'onclick="copyValue(this.dataset.v)">${esc(k.email)}</button>', mine)
        self.assertIn('<button class="headcopy headsub ell" dir="ltr" data-v="${esc(c.app_id)}" '
                      'onclick="copyValue(this.dataset.v)">${esc(c.app_id)}</button>', mine)
        self.assertIn(".headsub { font-weight: 400; color: var(--muted); }", screens)
        self.assertIn("font-size: 15px; font-weight: 700; color: var(--muted); line-height: 20px; }", base,
                      "the head's own words grey and bold, its suffix grey regular (ucoooa, 2027-01-01)")
        self.assertNotIn("seccount", mine)
        self.assertNotIn("seccount", base)
        self.assertNotIn('plural(total, "app")', mine)
        self.assertIn('`<div class="sechead">${title}</div>', mine)

    def test_install_question_groups_its_rows(self):
        # ucoooa, 2027-01-01: the Install question groups Apple ID /
        # Certificate / LiveContainer under bold titles, one line a row with
        # no icon: email and its App IDs left, certificate name and expiry
        # (no team id), a LiveContainer copy by its owner's email alone.
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore", "page")
        page = {}
        for name in ("core.js", "store.js", "account.js", "screens.css"):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                page[name] = f.read()
        store = page["store.js"]
        self.assertIn('row("Apple ID", a.email, appIdsLeft(a), go("apple", a.id));', store)
        self.assertIn('row(t("Certificate"), c.team_name, certLeft(c), go(c.serial));', store)
        self.assertIn('const certLeft = (c) => timeLeft(c.expires)?.short || "";', store,
                      "the certificate note is its days left, by the app's own rounding")
        self.assertIn("name: c.team_name, note: certLeft(c)", store,
                      "the certificate choice says days left too")
        self.assertIn('row("LiveContainer", c.who || "LiveContainer", "", () => {', store)
        self.assertIn('row("", t("Other Installs"), "", otherInstalls);', store)
        self.assertIn('if (!ways.length) row("", t("Install on Home Screen"), "", go(""));', store)
        self.assertIn("if (ways.length === 1) return ways[0].run();", store,
                      "one way alone still installs at once, no question")
        self.assertIn("html: () => pickGroupsHtml(groups) });", store)
        self.assertIn('pickGroupsHtml([{ title: t("Certificate"), rows: S.setup.certificates.map((c) => ({',
                      store, "the certificate choice shares the grouped rows")
        self.assertIn('pickGroupsHtml([{ title: "Apple ID", rows: known.map((a) => ({', page["account.js"],
                      "the Apple ID choice shares the grouped rows")
        core = page["core.js"]
        self.assertIn('<button class="pickrow" onclick="picked(${n++})"', core)
        self.assertNotIn("sq(", core.split("function pickGroupsHtml")[1].split("\n}")[0],
                         "no icon before a grouped row")
        css = page["screens.css"]
        self.assertIn(".picklab { font-size: 17px; font-weight: 700; color: var(--muted);", css,
                      "the group title grey and bold, the card's names black (ucoooa, 2027-01-01)")
        self.assertIn("font-weight: 400; color: var(--text); text-align: start; }", css,
                      "a grouped row's name stays black")
        self.assertIn(".pickcard { background: var(--card); border-radius: 16px; overflow: hidden; }", css,
                      "the choice cards white, as a page's cards are (ucoooa, 2027-01-02)")
        self.assertIn("min-height: 42px;", css)
        self.assertIn(".alert.wide:has(.pickgroups) { width: min(300px, 100%); background: var(--bg); }", css,
                      "the grouped question grey behind its white cards, drawn smaller, "
                      "less empty at its right (ucoooa, 2027-01-01 and 2027-01-02)")
        self.assertIn(".alert.wide:has(.pickgroups) .tx { padding: 20px 18px 18px; }", css,
                      "roomier around the choices, the width unchanged (ucoooa, 2027-01-02)")
        with open(os.path.join(root, "dialogs.js"), encoding="utf-8") as f:
            dialogs = f.read()
        self.assertIn("const grouped = html.includes('class=\"pickgroups\"');", dialogs)
        self.assertIn('const cancel = a.only || grouped ? "" :', dialogs,
                      "no Cancel row under the grouped question; the dim closes it (ucoooa, 2027-01-01)")
        self.assertIn("if (e.target === el && alertBox && !alertBox.only", dialogs,
                      "a tap on the dim around it still closes it")
        self.assertIn(".pickgroups { display: flex; flex-direction: column; gap: 12px; margin-top: 12px;", css)
        self.assertIn(".pickrow + .pickrow::before", css, "a hairline between rows, none after the last")
        self.assertIn(".picknote { flex: none; color: var(--muted); font-size: 13px; }", css,
                      "the grey note a size smaller than the row name, as .small is")

    def test_apps_no_search_box_and_refresh_all_at_the_title(self):
        # ucoooa, 2027-01-01: the Apps search box added 2026-12-27 is of
        # no use and goes whole -- box, filtering and its empty words --
        # every installed app shows; Refresh all stays at the title's
        # right. Source's and a source's own search boxes stay.
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore", "page")
        with open(os.path.join(root, "mine.js"), encoding="utf-8") as f:
            mine = f.read()
        with open(os.path.join(root, "store.js"), encoding="utf-8") as f:
            store_js = f.read()
        with open(os.path.join(root, "sources.js"), encoding="utf-8") as f:
            sources_js = f.read()
        self.assertIn('<div class="large"><h1>${t("Apps")}</h1>${refresh}</div>', mine)
        self.assertNotIn("mineq", mine)
        self.assertNotIn("searchedMine", mine)
        self.assertNotIn("mineMatches", mine)
        self.assertNotIn('t("Search apps")', mine)
        self.assertNotIn('t("No apps match.")', mine)
        self.assertIn("const shown = (S.installed || []).slice().sort(byName);", mine,
                      "the whole installed list, unfiltered")
        self.assertIn('<div id="mineresults">${mineResults(p)}</div>', mine)
        self.assertIn('morph($("#mineresults"), mineResults(p))', store_js)   # the next batch
        self.assertIn('placeholder="${t("Search apps")}"', store_js)
        self.assertIn('placeholder="${t("Search apps")}"', sources_js)
        self.assertNotIn("appshead", mine)

    def test_every_field_one_keyboard_and_reveal_after_keyboard(self):
        # Every typed field asks for the one email keyboard (ucoooa,
        # 2026-12-26), so the keyboard never changes kind between fields:
        # switching kinds jumped the page and misplaced the caret. The
        # exceptions are the six-digit code (numeric), the password
        # question (type password, its secure keyboard) and switches
        # (no keyboard). Nothing scrolls at focus: the guessed pre-scroll
        # bounced pages whose field was already in sight (ucoooa's video,
        # 2026-12-26). Once the view has shrunk over the keyboard, the
        # resize reveal glides a field left out of sight into view and
        # leaves one already in sight alone.
        import glob, re
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore", "page")
        fields = []
        for path in sorted(glob.glob(os.path.join(root, "*.js"))):
            with open(path, encoding="utf-8") as f:
                fields += [(os.path.basename(path), m) for m in re.findall(r"<input\b[^>]*", f.read())]
        self.assertGreaterEqual(len(fields), 18)
        for name, field in fields:
            if 'type="checkbox"' in field or 'type="password"' in field or 'inputmode="numeric"' in field:
                continue
            self.assertIn('inputmode="email"', field, f"{name}: {field}")
            self.assertNotIn('type="url"', field, f"{name}: {field}")
            self.assertNotIn('type="search"', field, f"{name}: {field}")
        with open(os.path.join(root, "nav.js"), encoding="utf-8") as f:
            nav = f.read()
        self.assertNotIn("sc.scrollTo", nav.split("// ---------------------------------------------------------------- typing")[1])
        self.assertNotIn("unroom", nav)
        self.assertNotIn("keyboardH", nav)
        self.assertIn('a.scrollIntoView({ block: "nearest", behavior: calm.matches ? "auto" : "smooth" })', nav)
        self.assertIn("r.top < 0 || r.bottom > innerHeight", nav)

    def test_no_duplicate_top_level_names(self):
        # The page scripts share one global scope: a const in one file and a
        # function of the same name in another is a SyntaxError that kills
        # the later file and white-screens the app (1.6.4-20261223.9).
        import re
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore", "page")
        with open(os.path.join(root, "index.html")) as f:
            order = re.findall(r'src="page/([\w-]+)\.js"', f.read())

        def blank(src):
            """`src` with strings, templates, comments and regex literals
            blanked (newlines kept), so their commas and brackets cannot
            hide or invent a declaration."""
            out, i, prev = list(src), 0, ""
            while i < len(src):
                c = src[i]
                if c in "\"'`":
                    quote, out[i], i = c, " ", i + 1
                    while i < len(src):
                        if src[i] == "\\":
                            out[i] = " "
                            if i + 1 < len(src) and src[i + 1] != "\n":
                                out[i + 1] = " "
                            i += 2
                            continue
                        if src[i] == quote:
                            out[i], i = " ", i + 1
                            break
                        if quote != "`" and src[i] == "\n":
                            break
                        if src[i] != "\n":
                            out[i] = " "
                        i += 1
                    prev = quote
                    continue
                if src.startswith("//", i):
                    while i < len(src) and src[i] != "\n":
                        out[i], i = " ", i + 1
                    continue
                if src.startswith("/*", i):
                    end = src.find("*/", i + 2)
                    end = len(src) if end < 0 else end + 2
                    for j in range(i, end):
                        if src[j] != "\n":
                            out[j] = " "
                    i = end
                    continue
                if c == "/" and (not prev or prev in "=(:,[!&|?{};+-*%<>^~"):
                    out[i], i, in_class = " ", i + 1, False
                    while i < len(src) and src[i] != "\n":
                        if src[i] == "\\":
                            out[i], i = " ", i + 1
                        elif src[i] == "[":
                            in_class = True
                        elif src[i] == "]":
                            in_class = False
                        elif src[i] == "/" and not in_class:
                            out[i], i = " ", i + 1
                            while i < len(src) and src[i].isalpha():
                                out[i], i = " ", i + 1
                            break
                        if i < len(src) and src[i] != "\n":
                            out[i] = " "
                        i += 1
                    prev = "/"
                    continue
                if not c.isspace():
                    prev = c
                i += 1
            return "".join(out)

        def declared(src):
            """Every top-level name `src` declares: a declaration list's
            every name (`let a = 1, b;`), destructured ones too, not just
            the first name of the line."""
            s, names = blank(src), []
            for m in re.finditer(r"(?m)^(const|let|var|class|async function|function)\s+", s):
                i = m.end()
                if m.group(1) in ("class", "async function", "function"):
                    one = re.match(r"[A-Za-z_$][\w$]*", s[i:])
                    if one:
                        names.append(one.group(0))
                    continue
                while i < len(s):
                    while i < len(s) and s[i].isspace():
                        i += 1
                    if i < len(s) and s[i] in "{[":
                        depth, j = 0, i
                        while j < len(s):
                            if s[j] in "{[(":
                                depth += 1
                            elif s[j] in "}])":
                                depth -= 1
                                if depth == 0:
                                    break
                            j += 1
                        for part in s[i + 1:j].split(","):
                            part = part.strip().lstrip(".")
                            if ":" in part:
                                part = part.split(":", 1)[1].strip()
                            one = re.match(r"[A-Za-z_$][\w$]*", part)
                            if one:
                                names.append(one.group(0))
                        i = j + 1
                    else:
                        one = re.match(r"[A-Za-z_$][\w$]*", s[i:])
                        if not one:
                            break
                        names.append(one.group(0))
                        i += len(one.group(0))
                    depth, more = 0, False
                    while i < len(s):
                        if s[i] in "{[(":
                            depth += 1
                        elif s[i] in "}])":
                            depth -= 1
                        elif depth == 0 and s[i] == ",":
                            i, more = i + 1, True
                            break
                        elif depth == 0 and s[i] == ";":
                            i += 1
                            break
                        i += 1
                    if not more:
                        break
            return names

        # The scanner itself: every name of a list, not the first alone.
        self.assertEqual(declared("let a = 1, b = {x: 1}, c;\nconst {d, e: f} = o, g = /x,y/;"),
                         ["a", "b", "c", "d", "f", "g"])
        seen = {}
        for name in order:
            with open(os.path.join(root, name + ".js")) as f:
                for declared_name in declared(f.read()):
                    self.assertNotIn(declared_name, seen,
                                     "%s declared in %s.js and %s.js" % (declared_name, seen.get(declared_name), name))
                    seen[declared_name] = name
        self.assertIn("LANG_LOADED", seen)    # a list's second name, once missed

    def test_black_and_white_batch(self):
        # 1.6.4-20261224.10: self-update badge on Setting, no fill on the
        # check row, grey row icons everywhere, no plus on suggested
        # sources, and a source's own iconURL shown in the list.
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore")
        page = {}
        for name in os.listdir(os.path.join(root, "page")):
            if name.endswith((".js", ".css")):
                with open(os.path.join(root, "page", name)) as f:
                    page[name] = f.read()
        self.assertNotIn("COLOURS", "".join(page.values()))
        self.assertIn('b.dataset.t === "setting" && S.self?.version', page["nav.js"])
        self.assertNotIn("self_update ? 1", page["mine.js"])
        # The check row itself has no fill; the self-update progress
        # in the same file legitimately uses one.
        self.assertIn('class="fillbar"', page["setting.js"])
        self.assertNotIn('selfval"><span class="fillbar"', page["setting.js"])
        self.assertNotIn('sq("plus")', page["sources.js"])
        self.assertIn("s.icon", page["sources.js"])
        with open(os.path.join(root, "store.py")) as f:
            self.assertIn('_text(doc, "iconURL")', f.read())


    def test_pairing_display_states_and_no_start_again(self):
        # Only a verified pairing is green; an imported but
        # unverified file is grey, no file orange, and the loopback
        # is connected only when it truly answers (ucoooa,
        # 2026-12-24). The setup Start again leftover, whose reset
        # no longer exists, is gone whole.
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "baristore", "page")
        with open(os.path.join(root, "setting.js")) as f:
            options = f.read()
        with open(os.path.join(root, "account.js")) as f:
            setup = f.read()
        self.assertIn('paired_unverified: ["", t("Not verified")]', options)
        self.assertIn('paired_none: ["warn", t("Not paired")]', options)
        self.assertIn('state === "verified" ? "paired_ok"', options)
        self.assertIn('r.loopback === "connected" ? "connected" : "disconnected"', options)
        self.assertNotIn('"no_wifi"', options)
        # No stale-result discarding or queued re-check (ucoooa,
        # 2026-12-25): a newer check just overwrites as it lands.
        self.assertNotIn("pairCheckAgain", options)
        self.assertNotIn("pairCheckGen", options)
        self.assertNotIn("pairChecking", options)
        # Direct checked first, classic after, nothing handed
        # through the page (ucoooa, 2026-12-25): no round
        # identifier, no shared-probe race, no host passed back.
        self.assertIn('act("pairing_check", { part: "direct" }', options)
        self.assertIn('act("pairing_check", { part: "classic" }', options)
        self.assertNotIn("r.host", options)
        self.assertNotIn("round", options[options.index("OPEN.pairing"):
                                          options.index("function pairingFileRow")])
        self.assertNotIn("bound", options)
        self.assertNotIn("confirmStartAgain", setup)
        self.assertNotIn("Start again", setup)
        self.assertNotIn("run: reset", setup)

    def test_language_state_is_declared(self):
        # Deleting the language row (1.6.4-20261223.13) took the declaration
        # of the language state with it: t() read an undeclared LANG and the
        # page white-screened at boot. The state applyLanguage assigns and
        # t/tr/plural/locale read must stay declared at the top level.
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore", "page")
        with open(os.path.join(root, "core.js")) as f:
            core = f.read()
        for name in ("LANG", "LANG_LOADED", "LANG_PATTERNS"):
            self.assertRegex(core, r"(?m)^let [^\n]*\b%s\b" % name,
                             "%s is assigned and read but never declared" % name)

    def test_owner_20261224_batch(self):
        # Owner, 2026-12-24: a real gear, BariStore + version centred at Setting's
        # foot, Check for updates all in its row, Refresh all grey and close,
        # apps by name alone, the installed badge by the record's signer,
        # the main-profile switch greyed but never sliding back, Source's + in
        # black, no Add IPA square before Files, Download soft like Install.
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore", "page")
        page = {}
        for name in os.listdir(root):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                page[name] = f.read()
        self.assertIn("M19.4 15a1.65", page["core.js"])                 # a gear, not a sun
        self.assertIn('<div class="foot verfoot">BariStore ${ver(S.version)}</div>', page["setting.js"])
        self.assertIn(".foot.verfoot { text-align: center;", page["base.css"])
        self.assertIn('t("Check for updates")', page["setting.js"])
        self.assertNotIn('t("Update BariStore")', page["setting.js"])
        self.assertNotIn("IN_PLACE", page["dialogs.js"])                # presentation is the backend's
        self.assertIn('task?.show === "capsule"', page["dialogs.js"])
        self.assertIn("S.self", page["setting.js"])                     # its end in the row, from the backend
        self.assertIn(".refreshall { flex: none; display: grid; place-items: center end; min-width: 76px; min-height: 44px;",
                      page["base.css"])
        self.assertIn("const byName = (a, b) => a.name.localeCompare(b.name);",
                      page["mine.js"])
        self.assertIn("found.copy.signer", page["store.js"])            # the record's signer
        self.assertIn('class="instpill upd"', page["store.js"])
        self.assertIn("badge: installBadge(a)", page["store.js"])
        self.assertNotIn("badge:", page["store.js"].split("VIEWS.local")[1].split("function installLocal")[0])
        self.assertIn("o.main_profile && !o.remove_extensions,", page["store.js"])   # stays on, greyed
        self.assertNotIn("&& !noExt,", page["store.js"])
        self.assertIn('class="circ addplus"', page["store.js"])
        self.assertIn(".circ.addplus { color: var(--text); }", page["base.css"])
        self.assertNotIn("addingHtml", page["dialogs.js"])              # straight to Files
        self.assertIn('adding?.kind === "upload"', page["dialogs.js"])  # the capsule stays
        self.assertIn('<button class="get" onclick="fetchIpa', page["store.js"])

    def test_owner_20261224_batch3(self):
        # Owner, 2026-12-24 (.3): check row title fixed, result on the right;
        # Reset and Quit rows gone; pull-down reconciles device apps; toasts
        # one size smaller; avatar soft; every sq icon soft-tinted.
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore", "page")
        page = {}
        for name in os.listdir(root):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                page[name] = f.read()
        self.assertIn('t("Up to date")', page["setting.js"])
        self.assertIn('toast(t("Already up to date"))', page["setting.js"])  # no version in the toast
        self.assertIn('t("New version found: {0}", ver(self.version))', page["setting.js"])  # .33 wording
        self.assertNotIn("Reset BariStore", page["setting.js"])
        self.assertNotIn("Quit BariStore", page["setting.js"])
        self.assertNotIn("confirmReset", page["setting.js"])
        self.assertIn('const sq = (name) => `<span class="sq sq-${name}">${ic(name)}</span>`;', page["core.js"])  # .10: grey, black icon, no colour
        self.assertNotIn(".avatar", page["screens.css"])  # no account card (ucoooa, 2026-12-27)
        self.assertIn("font-size: 14px;", page["screens.css"].split(".toast {")[1].split("}")[0])
        self.assertIn(".toast.bad { color: var(--bad); }", page["screens.css"])
        app_py = open(os.path.join(os.path.dirname(root), "app.py"), encoding="utf-8").read()
        self.assertIn("def reconcile_device_apps(self):", app_py)
        self.assertIn("self.reconcile_device_apps()", app_py)
        self.assertNotIn("def _reset(self):", app_py)
        self.assertNotIn("refresh_pace", app_py)   # no per-app animation hold (ucoooa, 2026-12-29)
        self.assertIn('self.refresh_mark(group, "busy", turn="group")', app_py)   # the group turns together
        # .4: two shelves, Apple ID above Certificate; Refresh all at the
        # title's right (ucoooa, 2026-12-27), refreshing that shelf alone.
        self.assertIn('cards.map((c) => shelf(c.title, c.apps)).join("")', page["mine.js"])  # one card per Apple ID
        self.assertIn('shelf(t("Certificate"), cert)', page["mine.js"])
        self.assertIn("shown.filter((i) => !i.signer && !i.options.keep_signature)", page["mine.js"])  # its own signature has its shelf
        # .55: LiveContainer first in the Apple ID shelf when installed;
        # .56: told by the Bundle ID's last segment, case aside.
        self.assertIn('.some((id) => (id || "").split(".").pop().toLowerCase() === "livecontainer")',
                      page["mine.js"])
        self.assertIn(".sort((a, b) => lcFirst(b) - lcFirst(a) || byName(a, b))", page["mine.js"])
        # .57: LiveContainer's + sits where Source's + sits; Source's + drops
        # a menu under itself (no centred pick), Add a file with a file icon.
        self.assertIn('<button class="circ addplus" onclick="addLcLink()"', page["mine.js"])
        self.assertIn(".nav .end .addplus { margin-inline-end: 12px; }", page["base.css"])
        self.assertIn('onclick="addIpaMenu(this)"', page["store.js"])
        self.assertIn("openDropMenu(button, t(\"Add IPA\")", page["store.js"])
        self.assertNotIn('modulePick(t("Add IPA")', page["store.js"])
        self.assertIn('{ name: t("Add a file"), icon: "file"', page["store.js"])
        self.assertIn("function openDropMenu(button, label, items)", page["dialogs.js"])
        self.assertIn(".dropmenu { position: absolute; width: 200px; border-radius: 24px;", page["screens.css"])
        # .58: Source rows at the Apps rows' smaller size, name and subtitle.
        self.assertIn(".lock .nm { font-weight: 600; font-size: 15px; line-height: 1.25; }",
                      page["screens.css"])
        self.assertIn(".lock .ds { color: var(--muted); font-size: 12px; line-height: 1.3; }",
                      page["screens.css"])
        self.assertIn("shown.filter((i) => i.signer)", page["mine.js"])
        self.assertIn('<div class="large"><h1>${t("Apps")}</h1>${refresh}</div>', page["mine.js"])
        self.assertIn(".sechead { display: flex;", page["base.css"])
        # The shelf head is inset to the card's content, 32 px a side
        # (owner, 2026-12-24: at 4 px the titles and Refresh all sat on
        # the screen's edge; 32 lines them up with the rows, as .lab is).
        self.assertIn("margin: 16px 32px 8px; font-size: 15px; font-weight: 700; color: var(--muted); line-height: 20px; }", page["base.css"])
        # The first shelf head's top margin matches Source's search box
        # and Setting's first card under their titles (6 px; ucoooa,
        # 2027-01-01), the 16 px between shelves unchanged.
        self.assertIn("#mineresults > .sechead:first-child { margin-top: 6px; }", page["base.css"])
        self.assertIn('.searchbox.pill { height: 44px; margin: 6px 16px 8px;', page["screens.css"])
        self.assertIn('<div class="card ics" style="margin-top:6px">', page["setting.js"])
        self.assertIn("install.shelf(e) == \"certificate\"", app_py)
        # AltStore's refreshing pill: saturated fill in the days' colour,
        # white iOS activity wheel (owner, 2026-12-24).
        # .7: the fill's leading edge a straight vertical cut, no arc; the
        # pill's round ends are the container's overflow clip (owner).
        self.assertIn(".get.days.busy .fillbar { background: color-mix(in srgb, var(--text) 18%, var(--bg)); }",
                      page["screens.css"])  # deeper pale green, about #a9e5bc (owner choice 2)
        self.assertNotIn("border-radius: 0 999px 999px 0", page["screens.css"])
        self.assertIn(".get.busy { position: relative; overflow: hidden; }", page["screens.css"])
        # .59: an updating pill keeps the update pill's pale green and a
        # green fill, not the refreshing pill's grey (owner, 2026-12-24).
        self.assertIn(".get.upd.busy { background: var(--good-bg); color: var(--good); }",
                      page["screens.css"])
        self.assertIn(".get.upd.busy .fillbar { background: color-mix(in srgb, var(--good) 32%, var(--good-bg)); }",
                      page["screens.css"])
        # .60: every small pill one size down (owner, 2026-12-24): the
        # days/update pill 64x26 at 13.5px, and the pairing state chip,
        # the filter chips, the installed badge, the pick capsule and
        # the task capsule with it.
        self.assertIn(".get { flex: none; min-width: 64px; height: 26px; padding: 0 13px;",
                      page["base.css"])
        self.assertIn("font-weight: 600; font-size: 13.5px; display: inline-flex;",
                      page["base.css"])
        self.assertIn("width: 56px; border-radius: 999px; padding: 3px 6px;",
                      page["base.css"])
        self.assertIn(".chiprow button { flex: none; padding: 5px 12px;",
                      page["screens.css"])
        self.assertIn(".instpill { flex: none; border-radius: 999px; padding: 2px 9px; font-size: 11px;",
                      page["screens.css"])
        self.assertIn("font-size: 13.5px; color: var(--acc); background: var(--bg);",
                      page["base.css"])
        # .61: Apps rows name and version only, no Bundle ID line; the
        # installed badge on the card white; Pair later small and grey
        # above Start pairing, skipping into the store; no completion page.
        self.assertNotIn('<div class="ell muted small" dir="ltr">${esc(i.bundle_id)}</div>',
                         page["mine.js"])
        self.assertIn("background: var(--card); color: var(--text); white-space: nowrap; }",
                      page["screens.css"])
        # No setup wizard (ucoooa, 2026-12-25): a fresh install opens the
        # store, and below iOS 27 the blocked page holds the whole store.
        self.assertNotIn("needsSetup", page["nav.js"])
        self.assertIn("blockedHtml", page["account.js"])
        self.assertNotIn("switchAccount", page["account.js"])  # no current account (ucoooa, 2026-12-27)
        self.assertNotIn("accountCard", page["setting.js"])
        self.assertNotIn("donemark", page["screens.css"])
        self.assertNotIn("homebox", page["screens.css"])
        # The wheel pinned to the pill's centre (owner, 2026-12-24).
        self.assertIn("position: absolute; left: 50%; top: 50%; margin: -9px 0 0 -9px;", page["screens.css"])
        self.assertIn("color-mix(in srgb, var(--warn) 32%, var(--warn-bg))", page["screens.css"])
        self.assertIn("color-mix(in srgb, var(--bad) 32%, var(--bad-bg))", page["screens.css"])
        # Spokes fading round from a bright head: all one brightness, the
        # stepped turn repeats its own pattern and looks still. Twelve
        # equal-width round-ended spokes as an SVG mask (owner, 2026-12-24:
        # a conic wedge is thin at the centre and thick at the rim), the
        # colour the element's own through the mask, every spinner alike.
        self.assertNotIn("conic-gradient(from", page["screens.css"])
        self.assertNotIn("conic-gradient(from", page["base.css"])
        self.assertIn(".loading::after, .spin, .capspin { background: currentColor;", page["base.css"])
        self.assertIn('stroke-width%3D%222.7%22%20stroke-linecap%3D%22round%22', page["base.css"])
        self.assertIn("animation: spin 1s steps(8) infinite;", page["base.css"])
        self.assertIn('const updating = busy?.task.action === "update_app";', page["mine.js"])
        self.assertIn('class="get ${updating ? "upd" : `days ${left ? left.cls : ""}`} busy"', page["mine.js"])
        # .5: the check row's right-hand words small on one line, the title
        # unmoved (the fill absolute, not a flex item shoving it).
        self.assertIn('class="val selfval selfupdline"', page["setting.js"])
        self.assertIn('t("Checking…")', page["setting.js"])
        self.assertIn(".li .val.selfval { font-size: 13px; white-space: nowrap;", page["base.css"])
        self.assertIn(".selfupdline { display: flex;", page["base.css"])  # .10: no fill, words on the right
        # No green tick on a success toast, the red cross stays (owner);
        # a toast is plain text, bdi markup never shows raw.
        self.assertIn('el.className = bad ? "toast bad" : "toast";', page["core.js"])
        self.assertIn(r"<\/?bdi", page["core.js"])
        # .7: no sentence-ending punctuation in any toast (owner), stripped
        # centrally so backend messages are covered too.
        self.assertIn('.replace(/[。.．!！?？]+$/, "")', page["core.js"])

    def test_delete_wait_is_bounded_and_hears_cancel(self):
        # 1.7.1.5 (ucoooa, 2026-12-27): uninstall replies each bought
        # another 120 s and Cancel was never heard, so a delete could
        # freeze for ever. One whole deadline, Cancel between replies.
        class Conn:
            def __init__(self, replies):
                self.replies = list(replies)
            def send(self, value):
                pass
            def recv(self, timeout=60):
                time.sleep(0.01)
                return self.replies.pop(0)
            def close(self):
                pass
        endless = [{"Status": "Uninstalling"}] * 50
        with self.assertRaises(services.ServiceError):
            list(services._replies(Conn(endless), {"Command": "Uninstall"}, 0.05, None))
        heard = []
        def cancel():
            heard.append(1)
            raise RuntimeError("cancelled")
        with self.assertRaises(RuntimeError):
            list(services._replies(Conn(endless), {"Command": "Uninstall"}, 60, cancel))
        self.assertEqual(heard, [1])
        done = list(services._replies(
            Conn([{"Status": "Uninstalling"}, {"Status": "Complete"}]),
            {"Command": "Uninstall"}, 60, None))
        self.assertEqual(len(done), 2)

    def test_an_imported_ipa_install_names_its_app(self):
        # 1.7.1.5 (ucoooa, 2026-12-27): an imported IPA has no key, and
        # its install sent no bundle id either, so the task named no app
        # and the button showed no progress once the tap's feedback
        # expired -- the Apple ID way, slower to start, showed it plain.
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "baristore", "page")
        with open(os.path.join(root, "store.js"), encoding="utf-8") as f:
            store_js = f.read()
        self.assertIn('act("install_local", { path: ipa.path, bundle_id: ipa.bundle_id,', store_js)
        self.assertIn('actWithPip("lc", "lc_install_local", { path: ipa.path, bundle_id: ipa.bundle_id,', store_js)
        self.assertNotIn("task.app === app.name", store_js)




class BySource(unittest.TestCase):
    def test_as_shown_falls_back(self):
        app = {"name": "A", "developer": "D", "subtitle": "S", "description": "x", "icon": "i",
               "by_source": {"https://b": {"name": "B", "icon": "j"}}}
        shown = store.as_shown(app, {"source_url": "https://b"})
        self.assertEqual((shown["name"], shown["developer"], shown["icon"]), ("B", "D", "j"))
        self.assertEqual(store.as_shown(app, {"source_url": "https://a"})["name"], "A")
        self.assertEqual(store.as_shown({"name": "A"}, {})["name"], "A")


if __name__ == "__main__":
    unittest.main()
