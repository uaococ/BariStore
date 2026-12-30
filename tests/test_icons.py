"""Pictures: shrinking icons and screenshots, Xcode's CgBI PNGs read back
(straight alpha from premultiplied), custom icons checked, pictures that
cannot be had asked for once (1.3.2 asked twenty times in a second; the
source's CDN then answered 429 to all its icons).

    python3 -I tests/test_icons.py"""

import collections
import http.server
import io
import os
import struct
import sys
import threading
import time
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402,F401  (a scratch home)
from PIL import Image

from baristore import icons, store


def png(img):
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def crush(img):
    """An Xcode-style CgBI PNG, made from a plain one: its filtered rows with
    red and blue swapped, deflated without zlib's wrapper, behind a CgBI
    chunk."""
    plain = png(img)
    at, ihdr, data = 8, None, b""
    while at < len(plain):
        n = struct.unpack_from(">I", plain, at)[0]
        kind = plain[at + 4:at + 8]
        if kind == b"IHDR":
            ihdr = plain[at:at + 12 + n]
        elif kind == b"IDAT":
            data += plain[at + 8:at + 8 + n]
        at += 12 + n
    rows = bytearray(zlib.decompress(data))
    stride = img.width * 4 + 1
    for y in range(img.height):
        for x in range(img.width):
            p = y * stride + 1 + x * 4
            rows[p], rows[p + 2] = rows[p + 2], rows[p]
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    raw = c.compress(bytes(rows)) + c.flush()
    chunk = lambda k, b: struct.pack(">I", len(b)) + k + b + b"\0" * 4
    return plain[:8] + chunk(b"CgBI", b"\x50\0\x20\2") + ihdr + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


class Icons(unittest.TestCase):
    def test_big_png_is_shrunk_and_small_one_kept(self):
        result, small = icons.shrink(png(Image.new("RGBA", (512, 512), (20, 60, 200, 255))), icons.ICON)
        self.assertEqual(result, "smaller")
        self.assertEqual(icons.kind(small), "image/png")
        self.assertEqual(Image.open(io.BytesIO(small)).size, (icons.ICON, icons.ICON))
        self.assertEqual(icons.shrink(png(Image.new("RGBA", (64, 64))), icons.ICON)[0], "fits")
        self.assertEqual(icons.shrink(b"not an image", icons.ICON)[0], "unreadable")
        # Drawn big (an app's page), an icon is a 360 px PNG: 120 px enlarged was blurry.
        result, big = icons.shrink(png(Image.new("RGBA", (512, 512), (20, 60, 200, 255))), icons.BIG)
        self.assertEqual((result, icons.kind(big)), ("smaller", "image/png"))
        self.assertEqual(Image.open(io.BytesIO(big)).size, (icons.BIG, icons.BIG))

    def test_apple_crushed_icons_are_read(self):
        img = Image.frombytes("RGBA", (180, 180), bytes(v for y in range(180) for x in range(180)
                                                         for v in ((x * 7) % 256, (y * 3) % 256, (x ^ y) % 256, 255)))
        crushed = crush(img)
        self.assertTrue(icons.crushed(crushed))
        with self.assertRaises(Exception):
            Image.open(io.BytesIO(crushed)).load()
        self.assertEqual(icons.uncrush(crushed).convert("RGBA").tobytes(), img.tobytes())
        # Premultiplied alpha comes back straight.
        half = Image.new("RGBA", (4, 1), (100, 50, 200, 128))
        stored = Image.new("RGBA", (4, 1), tuple(v * 128 // 255 for v in (100, 50, 200)) + (128,))
        back = icons.uncrush(crush(stored))
        got, want = back.convert("RGBA").tobytes(), half.tobytes()
        self.assertTrue(all(abs(x - y) <= 2 for x, y in zip(got, want)), (got, want))
        # Small enough already, but still made a plain PNG.
        result, small = icons.shrink(crushed, icons.ICON)
        self.assertEqual(result, "smaller")
        self.assertEqual(Image.open(io.BytesIO(small)).width, icons.ICON)
        result, small = icons.shrink(crush(half), icons.ICON)
        self.assertEqual((result, Image.open(io.BytesIO(small)).width), ("smaller", 4))

    def test_a_big_icon_becomes_a_small_png(self):
        result, small = icons.shrink(png(Image.new("RGB", (1024, 1024), (240, 240, 245))), icons.BIG)
        self.assertEqual((result, icons.kind(small)), ("smaller", "image/png"))
        self.assertEqual(Image.open(io.BytesIO(small)).size, (icons.BIG, icons.BIG))

    def test_custom_icons(self):
        name = icons.save_custom_icon(png(Image.new("RGB", (512, 512), (1, 2, 3))))
        self.assertEqual(len(name), 28)
        self.assertTrue(icons.custom_icon(name))
        self.assertIsNone(icons.custom_icon("../x.png"))
        with self.assertRaises(ValueError):
            icons.save_custom_icon(b"<svg>")


class Asked(http.server.BaseHTTPRequestHandler):
    hits = collections.Counter()
    colour, etag, gone = (9, 9, 9), '"one"', False

    def do_GET(self):
        Asked.hits[self.path] += 1
        if self.path.startswith("/busy"):
            self.send_response(429)
            self.send_header("Retry-After", "120")
            body = b""
        elif self.path.startswith("/page"):
            self.send_response(200)
            body = b"<!DOCTYPE html><html></html>"
        elif self.path.startswith("/change"):
            if Asked.gone:
                self.send_response(404)
                body = b""
            elif self.headers.get("If-None-Match") == Asked.etag:
                self.send_response(304)
                body = b""
            else:
                self.send_response(200)
                self.send_header("ETag", Asked.etag)
                body = png(Image.new("RGB", (64, 64), Asked.colour))
        elif self.path.startswith("/icon"):
            self.send_response(200)
            body = png(Image.new("RGB", (64, 64), (9, 9, 9)))
        else:
            self.send_response(404)
            body = b""
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Unavailable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Asked)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path):
        return icons.get(store.client(), self.base + path, icons.ICON)

    def test_asked_once(self):
        for path, why in (("/gone.png", "HTTP 404"), ("/page.png", "not an image")):
            for _ in range(3):
                with self.assertRaises(ValueError) as e:
                    self.get(path)
                self.assertEqual(str(e.exception), why)
            self.assertEqual(Asked.hits[path], 1)
        # Asked for side by side (the page and the prefetch): once.
        errors = []

        def one():
            try:
                self.get("/gone2.png")
            except ValueError as e:
                errors.append(str(e))
        threads = [threading.Thread(target=one) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual((errors, Asked.hits["/gone2.png"]), (["HTTP 404"] * 8, 1))
        self.assertTrue(self.get("/icon.png"))
        self.assertTrue(self.get("/icon.png"))
        self.assertEqual(Asked.hits["/icon.png"], 1)

    def test_a_busy_host_is_left_alone(self):
        self.addCleanup(icons._busy_hosts.clear)
        with self.assertRaises(ValueError) as e:
            self.get("/busy1.png")
        self.assertEqual(str(e.exception), "HTTP 429")
        with self.assertRaises(ValueError) as e:
            self.get("/busy2.png")
        self.assertEqual(str(e.exception), "127.0.0.1 is busy (HTTP 429)")
        self.assertEqual((Asked.hits["/busy1.png"], Asked.hits["/busy2.png"]), (1, 0))


class Changed(unittest.TestCase):
    """A picture changed at the same address is shown anew (official
    1.7.4), known from the one icon-checks.json table (ucoooa)."""

    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Asked)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Asked.colour, Asked.etag, Asked.gone = (9, 9, 9), '"one"', False
        icons._looked.clear()
        icons._changed.clear()

    def wait_for(self, what):
        for _ in range(200):
            if what():
                return
            time.sleep(0.02)
        self.fail("not in time")

    def backdate(self, url, size=icons.ICON):
        name = icons.os.path.basename(icons._path(url, size))
        with icons._checks_lock:
            table = icons._checks()
            table[name] = {**table.get(name, {}), "checked_at": 0}
            icons._save_checks(table)
        return name

    def test_changed_picture_replaces_the_kept_one(self):
        url = self.base + "/change-a.png"
        first = icons.get(store.client(), url, icons.ICON)
        icons.get(store.client(), url, icons.BIG)
        name = self.backdate(url)
        self.assertEqual(icons._checks()[name]["etag"], '"one"')
        # Unchanged: a 304, only the checked time moves.
        hits = Asked.hits["/change-a.png"]
        self.assertEqual(icons.get(store.client(), url, icons.ICON), first)
        self.wait_for(lambda: icons._checks()[name]["checked_at"] > 0)
        self.assertEqual(Asked.hits["/change-a.png"], hits + 1)
        self.assertNotIn(url, icons.changes()["new"])
        # Changed at the same address: replaced, the other size dropped,
        # the page's stamp for it moves.
        Asked.colour, Asked.etag = (200, 30, 30), '"two"'
        self.backdate(url)
        icons._looked.clear()
        icons.get(store.client(), url, icons.ICON)
        self.wait_for(lambda: icons.changes()["new"].get(url) == 1)
        self.assertNotEqual(icons.cached(url, icons.ICON), first)
        self.assertIsNone(icons.cached(url, icons.BIG))
        big = icons.os.path.basename(icons._path(url, icons.BIG))
        self.assertNotIn(big, icons._checks())
        self.assertEqual(icons._checks()[name]["etag"], '"two"')

    def test_a_failed_look_keeps_the_picture_and_waits(self):
        url = self.base + "/change-b.png"
        first = icons.get(store.client(), url, icons.ICON)
        self.backdate(url)
        Asked.gone = True
        hits = Asked.hits["/change-b.png"]
        self.assertEqual(icons.get(store.client(), url, icons.ICON), first)
        self.wait_for(lambda: Asked.hits["/change-b.png"] == hits + 1)
        time.sleep(0.1)
        icons.get(store.client(), url, icons.ICON)      # within the hour: not asked again
        time.sleep(0.1)
        self.assertEqual(Asked.hits["/change-b.png"], hits + 1)
        self.assertEqual(icons.cached(url, icons.ICON), first)

    def test_clear_and_prune_take_the_rows_with_the_pictures(self):
        keep_url, drop_url = self.base + "/change-keep.png", self.base + "/change-drop.png"
        icons.get(store.client(), keep_url, icons.ICON)
        icons.get(store.client(), drop_url, icons.ICON)
        keep_name = icons.os.path.basename(icons._path(keep_url, icons.ICON))
        drop_name = icons.os.path.basename(icons._path(drop_url, icons.ICON))
        stamp = icons.changes()["v"]
        icons.clear([keep_url])
        table = icons._checks()
        self.assertEqual(table[keep_name]["checked_at"], 0)     # looked at again at once when shown
        self.assertNotIn(drop_name, table)
        self.assertIsNotNone(icons.cached(keep_url, icons.ICON))
        self.assertNotEqual(icons.changes()["v"], stamp)
        icons.prune([], [])
        self.assertNotIn(keep_name, icons._checks())
        self.assertIsNone(icons.cached(keep_url, icons.ICON))

    def test_source_icon_fields(self):
        self.assertEqual(store.source_icon({"iconURL": "https://a.example/i.png"}), "https://a.example/i.png")
        self.assertEqual(store.source_icon({"META": {"repoIcon": "https://a.example/r.png"}}),
                         "https://a.example/r.png")
        self.assertEqual(store.source_icon({"iconURL": "http://a.example/i.png"}), "")
        self.assertEqual(store.source_icon({"iconURL": "https://a.example/i .png"}), "")
        self.assertEqual(store.source_icon({}), "")


if __name__ == "__main__":
    unittest.main()
