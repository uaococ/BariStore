"""Pairing on Linux: the protocol against the Rust program's own code (an
oracle binary built from rootshell's src/srp.rs, src/siphash.rs and
src/pairing/opack.rs: set ORACLE to it, else those tests skip), RFC vectors,
and a whole pairing: the announcement through the ways to a stand-in for
mDNSResponder on 127.0.0.1:5353, a mock device (tests/mock_pairing_device.py)
tapping it, the code, M1-M6, the pairing record, the goodbyes; and the
store's pairing flow around it (events, tries, the record saved).

    python3 -I tests/test_pairing.py"""

import os
import plistlib
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import helpers  # noqa: E402,F401  (a scratch BARISTORE_HOME)
import mock_pairing_device as mock_device  # noqa: E402
from baristore import crypto, srp, state  # noqa: E402
from baristore.pairing import announcer, flow, identity, mdns, netinfo, opack, siphash, tlv8, ways  # noqa: E402

ORACLE = os.environ.get("ORACLE")
LOOP = {"wifi": {"iface": "lo", "addr": "127.0.0.1", "mask": "255.0.0.0", "broadcast": "127.255.255.255",
                 "ifindex": 1}, "vpn": None, "v6": None, "inets": [], "inet6s": []}


def oracle(*args):
    return subprocess.check_output([ORACLE, *args], text=True).split()


def wait(cond, what, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return
        time.sleep(0.05)
    raise AssertionError("timed out: " + what)


class Responder(threading.Thread):
    """Gets what is sent to 127.0.0.1:5353, as mDNSResponder does."""

    def __init__(self):
        super().__init__(daemon=True)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("", mdns.PORT))
        self.sock.settimeout(0.2)
        self.heard = []
        self.stop = False

    def run(self):
        while not self.stop:
            try:
                self.heard.append(self.sock.recvfrom(9000)[0])
            except socket.timeout:
                continue
            except OSError:
                return

    def ttls(self, name):
        out = set()
        for p in list(self.heard):
            recs = mdns.parse(p)[2]
            if any(r[2] == mdns.TXT and ("name=%s" % name).encode() in r[5] for r in recs):
                out.add(recs[0][4])
        return out


class Protocol(unittest.TestCase):
    def test_tlv8(self):
        long = bytes([7]) * 600
        data = tlv8.encode([(tlv8.STATE, b"\x01"), (tlv8.PUBLIC_KEY, long), (tlv8.ERROR, b"")])
        self.assertEqual(len(data), 3 + (2 + 255) * 2 + (2 + 90) + 2)
        self.assertEqual(tlv8.decode(data)[tlv8.PUBLIC_KEY], long)

    def test_opack(self):
        value = {"altIRK": bytes(16), "name": "BariStore", "count": 300, "small": 3, "flag": True, "long": "x" * 40}
        self.assertEqual(opack.decode(opack.encode(value)), value)
        ref = bytes([0xE2, 0x44]) + b"name" + bytes([0x46]) + b"iPhone" + bytes([0x45]) + b"model" + bytes([0xA1])
        self.assertEqual(opack.decode(ref), {"name": "iPhone", "model": "iPhone"})

    def test_siphash_vector(self):
        self.assertEqual(siphash.siphash24(bytes(range(16)), bytes(range(15))), 0xA129CA6149BE45E5)

    def test_srp_both_sides_agree(self):
        salt = os.urandom(16)
        x = srp.x_with_user(srp.PAIR_SETUP, salt, b"Pair-Setup", b"123456")
        server, client = srp.Server(srp.PAIR_SETUP, b"Pair-Setup", salt, x), srp.Client(srp.PAIR_SETUP)
        mine = client.process(b"Pair-Setup", salt, server.public(), x)
        self.assertEqual(mine.client_proof, server.process(client.public()).client_proof)

    def test_chacha_and_ed25519_vectors(self):
        key, nonce = bytes(range(0x80, 0xA0)), bytes.fromhex("070000004041424344454647")
        aad = bytes.fromhex("50515253c0c1c2c3c4c5c6c7")
        plain = (b"Ladies and Gentlemen of the class of '99: If I could offer you only one tip for the future, "
                 b"sunscreen would be it.")
        sealed = crypto.chacha_seal(key, nonce, plain, aad)
        self.assertEqual(sealed[-16:].hex(), "1ae10b594f09e26a7e902ecbd0600691")     # RFC 8439 2.8.2
        self.assertEqual(crypto.chacha_open(key, nonce, sealed, aad), plain)
        seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        public = crypto.ed25519_public(seed)                                          # RFC 8032 test 1
        self.assertEqual(public.hex(), "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        self.assertEqual(crypto.ed25519_sign(seed, b"").hex()[:32], "e5564300c360ac729086e2cc806e828a")
        self.assertTrue(mock_device.ed25519_verify(public, crypto.ed25519_sign(seed, b"hello"), b"hello"))

    @unittest.skipUnless(ORACLE, "no oracle")
    def test_against_the_rust_code(self):
        salt = os.urandom(16)
        x = srp.x_with_user(srp.PAIR_SETUP, salt, b"Pair-Setup", b"04217")
        server = srp.Server(srp.PAIR_SETUP, b"Pair-Setup", salt, x)
        a_hex, m1_hex = oracle("client", salt.hex(), server.public().hex(), "04217")
        self.assertEqual(server.process(bytes.fromhex(a_hex)).client_proof.hex(), m1_hex)
        key = bytes(range(16))
        self.assertEqual("%016x" % siphash.siphash24(key, b"01234567"), oracle("siphash", key.hex(), "01234567")[0])
        value = {"altIRK": bytes([7]) * 16, "btAddr": "11:22:33:44:55:66", "count": 300, "small": 3,
                 "flag": True, "long": "x" * 40}
        self.assertEqual(opack.encode(value), bytes.fromhex(oracle("opack")[0]))

    def test_txt_keys(self):
        ident = identity.HostIdentity.generate()
        self.assertEqual([k for k, _ in ident.txt("BariStore")],
                         ["name", "identifier", "authTag", "model", "flags", "ver", "minVer"])


class Pairing(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.responder = Responder()
        self.responder.start()
        self.states = []
        self.a = announcer.Announcer(self.dir, "BariStore", net_info=LOOP,
                                     on_state=lambda s, t: self.states.append((s, t)))

    def tearDown(self):
        self.a.stop()
        self.responder.stop = True
        self.responder.sock.close()

    def test_wifi_address_changed_while_announcing(self):
        self.a._loop = lambda: None         # the loop rebinds between its sends: never beside them, as here
        self.assertTrue(self.a.start())
        self.addCleanup(self.a._close)
        old = self.a.ann.port, self.a.identity.identifier
        self.a.info = {"wifi": {"addr": "127.0.0.2", "ifindex": 1}}
        self.a._rebind()
        self.assertEqual(self.a.ann.addresses, ["127.0.0.2"])
        self.assertEqual((self.a.ann.port, self.a.identity.identifier), old)
        self.assertEqual(self.a.ways[1].sock.getsockname()[0], "127.0.0.2")
        self.a.info = {"wifi": None}
        self.a._rebind()
        self.assertEqual(self.a.ann.addresses, ["127.0.0.2"])

    def test_goes_on_after_a_suspension(self):
        """iOS suspends a-Shell behind Settings and takes its sockets (issue 95: every send EPIPE from then on, and no
        tap reached the listener): back again, the same name is announced on new ones, at the same port, every second."""
        self.assertTrue(self.a.start())
        wait(lambda: 120 in self.responder.ttls("BariStore"), "the announcement")
        port, identifier = self.a.ann.port, self.a.identity.identifier
        real, slept = time.time, [0]
        with mock.patch.object(time, "time", lambda: real() + slept[0]):
            for s in [w.sock for w in self.a.ways] + [self.a.listener]:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass            # not connected: shut down all the same
            with self.assertRaises(BrokenPipeError):
                self.a.ways[0].sock.sendto(b"x", ("127.0.0.1", 9))
            slept[0] = 60
            wait(lambda: self.a.fast_since > real() + 30, "its sockets opened again")
            self.responder.heard.clear()
            wait(lambda: 120 in self.responder.ttls("BariStore"), "the announcement again")
            self.assertEqual((self.a.ann.port, self.a.identity.identifier), (port, identifier))
            self.assertIn(("suspended", ""), self.states)
            mock_device.pair("127.0.0.1", port, lambda: wait(lambda: self.a.code, "the code") or self.a.code)
            wait(lambda: self.a.state == "paired", "paired")

    def test_announce_tap_pair(self):
        self.assertTrue(self.a.start())
        self.assertEqual([w.id for w in self.a.ways], ["uni-wifi", "bound-wifi", "bc-subnet"])   # no IPv6 here
        wait(lambda: 120 in self.responder.ttls("BariStore"), "the announcement")
        port = self.a.ann.port
        result = mock_device.pair("127.0.0.1", port, lambda: wait(lambda: self.a.code, "the code") or self.a.code)
        self.assertEqual(result["identifier"], self.a.identity.identifier)
        wait(lambda: self.a.state == "paired", "paired")
        self.a.wait(5)
        rec = plistlib.loads(self.a.record.to_xml())
        self.assertEqual((rec["identifier"], rec["peer_name"]), (self.a.identity.identifier, "Test device"))
        time.sleep(0.3)
        self.assertIn(0, self.responder.ttls("BariStore"))                            # the goodbye
        self.assertFalse(os.path.exists(os.path.join(self.dir, "live.json")))
        self.assertEqual([s for s, _ in self.states], ["announcing", "connected", "code", "paired"])

    def test_wrong_code_then_a_new_one(self):
        self.a.start()
        d = mock_device.Device("127.0.0.1", self.a.ann.port)
        d.start()
        wait(lambda: self.a.code, "the code")
        self.assertIn("error", d.finish("000000" if self.a.code != "000000" else "111111"))
        d.close()
        mock_device.pair("127.0.0.1", self.a.ann.port, lambda: wait(lambda: self.a.tries == 2, "2nd") or self.a.code)
        wait(lambda: self.a.state == "paired", "paired")

    def test_every_pairing_has_a_new_identity(self):
        self.a.start()
        first = self.a.identity.identifier
        self.a.stop()
        b = announcer.Announcer(self.dir, net_info=LOOP)
        b.start()
        self.assertNotEqual(first, b.identity.identifier)
        b.stop()

    def test_a_name_left_announced_is_withdrawn_at_the_next_start(self):
        self.a.start()
        self.a.stop_flag.set()                  # as if a-Shell had been closed
        self.a.thread.join(5)
        self.a._remember()                      # its live.json stays
        self.responder.heard.clear()
        b = announcer.Announcer(self.dir, "Other", net_info=LOOP)
        b.sweep()
        # The responder's thread takes the goodbyes in its own time (M13: asked at once, the test failed now and then).
        for _ in range(40):
            if 0 in self.responder.ttls("BariStore"):
                break
            time.sleep(0.05)
        self.assertIn(0, self.responder.ttls("BariStore"))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "live.json")))

    def test_a_live_file_that_cannot_be_read_is_dropped(self):
        live = os.path.join(self.dir, "live.json")
        for text in ('{"service": 1}', "[]", '{"service": "s", "instance": "i", "host": "h", "addresses": ["x"], '
                     '"port": 1, "txt": [["name", "BariStore"]]}'):
            with open(live, "w") as f:
                f.write(text)
            self.a.sweep()
            self.assertFalse(os.path.exists(live), text)

    def test_no_port_to_listen_on(self):
        real = announcer.listen
        announcer.listen = lambda: (_ for _ in ()).throw(OSError("cannot listen: EADDRINUSE"))
        try:
            self.assertFalse(self.a.start())
        finally:
            announcer.listen = real
        self.assertEqual(self.a.state, "failed")
        self.assertTrue(all(w.sock is None for w in self.a.ways))

    def test_no_wifi(self):
        a = announcer.Announcer(self.dir, net_info={"wifi": None})
        self.assertFalse(a.start())
        self.assertEqual(a.state, "failed")


class Flow(unittest.TestCase):
    """flow.run as the store runs it: events, the record saved and read back,
    a wrong code then the right one."""

    def setUp(self):
        self.responder = Responder()
        self.responder.start()
        self.discover = netinfo.discover
        netinfo.discover = lambda: LOOP
        try:
            os.remove(flow.record_path())
        except OSError:
            pass

    def tearDown(self):
        netinfo.discover = self.discover
        self.responder.stop = True
        self.responder.sock.close()

    def run_flow(self, device):
        events, out = [], {}

        def on_event(kind, value):
            events.append((kind, value))

        def target():
            try:
                out["record"] = flow.run(on_event)
            except flow.Failed as e:
                out["error"] = str(e)

        t = threading.Thread(target=target, daemon=True)
        t.start()
        wait(lambda: ("waiting", None) in events, "waiting")
        port = self.port_announced()
        device(port, events)
        t.join(15)
        return events, out

    def port_announced(self):
        wait(lambda: any(mdns.SRV in [r[2] for r in mdns.parse(p)[2]] for p in self.responder.heard), "the SRV")
        for p in self.responder.heard:
            for r in mdns.parse(p)[2]:
                if r[2] == mdns.SRV:
                    return int.from_bytes(r[5][4:6], "big")

    def test_pairs_and_saves_the_record(self):
        def device(port, events):
            mock_device.pair("127.0.0.1", port, lambda: wait(lambda: any(k == "code" for k, _ in events), "code")
                             or next(v for k, v in events if k == "code")[0])

        events, out = self.run_flow(device)
        self.assertNotIn("error", out)
        self.assertEqual([k for k, _ in events], ["waiting", "code", "paired"])
        self.assertEqual(events[-1], ("paired", "Test device"))
        saved = flow.load_record()
        self.assertEqual(saved.peer.name, "Test device")
        self.assertEqual(saved.to_xml(), out["record"].to_xml())
        self.assertEqual(oct(os.stat(flow.record_path()).st_mode & 0o777), "0o600")

    def test_wrong_code_then_the_new_one(self):
        def device(port, events):
            d = mock_device.Device("127.0.0.1", port)
            d.start()
            wait(lambda: any(k == "code" for k, _ in events), "code")
            code = next(v for k, v in events if k == "code")[0]
            self.assertIn("error", d.finish("000000" if code != "000000" else "111111"))
            d.close()
            wait(lambda: ("wrong", 2) in events, "wrong")
            mock_device.pair("127.0.0.1", port, lambda: wait(
                lambda: [v for k, v in events if k == "code"][-1][1] == 2, "the second code")
                or [v for k, v in events if k == "code"][-1][0])

        events, out = self.run_flow(device)
        self.assertNotIn("error", out)
        self.assertEqual([k for k, _ in events], ["waiting", "code", "wrong", "code", "paired"])

    def test_cancelled(self):
        cancel = threading.Event()
        out = {}

        def target():
            try:
                flow.run(lambda k, v: None, cancel)
            except flow.Failed as e:
                out["error"] = str(e)

        t = threading.Thread(target=target, daemon=True)
        t.start()
        self.port_announced()
        self.responder.heard.clear()
        cancel.set()
        t.join(5)
        self.assertEqual(out.get("error"), flow.CANCELLED)
        wait(lambda: 0 in self.responder.ttls("BariStore"), "the goodbye")

    def test_adopts_the_pairing_tools_record(self):
        old_dir = os.path.join(os.path.dirname(state.home()), "BariStore", "data")
        os.makedirs(old_dir, exist_ok=True)
        rec = identity.PairingRecord(identity.HostIdentity.generate(), identity.Peer(
            "00008140-OLD", "11111111-2222-3333-4444-555555555555", "Old device", "iPhone17,1", bytes(16),
            crypto.ed25519_public(os.urandom(32))))
        with open(os.path.join(old_dir, "pairing.plist"), "wb") as f:
            f.write(rec.to_xml())
        flow.adopt_lab_pairing()
        self.assertEqual(flow.load_record().peer.name, "Old device")


class StoreTask(unittest.TestCase):
    """Pairing as the page starts it (the store's task): the code in the
    page's state while the device asks for it, gone after; the device's name
    in setup; the first connection's failure said, not fatal."""

    def setUp(self):
        self.responder = Responder()
        self.responder.start()
        self.discover = netinfo.discover
        netinfo.discover = lambda: LOOP
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            os.environ["BARISTORE_DEVICE"] = "127.0.0.1:%d" % s.getsockname()[1]   # nothing answers there
        try:
            os.remove(flow.record_path())
        except OSError:
            pass

    def tearDown(self):
        netinfo.discover = self.discover
        os.environ.pop("BARISTORE_DEVICE", None)
        self.responder.stop = True
        self.responder.sock.close()

    def test_pair_task(self):
        from baristore import app as app_mod
        store = app_mod.App()
        self.assertTrue(store.spawn("Pairing", {"action": "pair"}, lambda a: a.pair()))
        wait(lambda: store.snapshot()["pairing_waiting"], "waiting for Settings")
        self.assertEqual(store.snapshot()["task"]["step"], "Waiting for Settings")
        port = Flow.port_announced(self)
        codes = []

        def code():
            wait(lambda: store.snapshot()["pairing_code"], "the code in the page's state")
            codes.append(store.snapshot()["pairing_code"])
            return codes[-1]

        mock_device.pair("127.0.0.1", port, code)
        wait(lambda: store.snapshot()["task"]["done"], "the task's end", 30)
        snap = store.snapshot()
        self.assertEqual(snap["task"]["error"], "")
        self.assertEqual(snap["task"]["step"], "Paired with Test device, but not connected yet. "
                                               "The device's pairing service moved. Try again.")
        self.assertEqual((snap["setup"]["paired"], snap["setup"]["device_name"]), (True, "Test device"))
        self.assertEqual((snap["pairing_code"], snap["pairing_waiting"]), ("", False))
        self.assertEqual(len(codes[0]), 6)
        self.assertEqual(flow.load_record().peer.name, "Test device")


class Ways(unittest.TestCase):
    def test_destinations(self):
        info = {"wifi": {"iface": "en0", "addr": "192.168.1.127", "broadcast": "192.168.1.255", "ifindex": 16},
                "v6": "fe80::1"}
        net = ways.Net(info)
        d = {w: ways.Way(net, w).destinations() for w in ways.WAYS}
        self.assertEqual(d["uni-wifi"], [("192.168.1.127", 5353)])
        self.assertEqual(d["bc-subnet"], [("192.168.1.255", 5353)])
        self.assertEqual(d["uni6"], [("fe80::1", 5353, 0, 16)])


def iface(name, flags, inet=(), inet6=()):
    """One interface as netinfo._snapshot gives it."""
    return {"name": name, "flags": flags,
            "inet": [{"addr": a, "peer": p, "mask": m, "broadcast": b}
                     for a, p, m, b in inet],
            "inet6": list(inet6)}


UP_RUNNING = ["UP", "BROADCAST", "RUNNING", "MULTICAST"]
WIFI = iface("en0", UP_RUNNING,
             [("192.168.1.7", None, "255.255.255.0", "192.168.1.255")],
             ["fe80::1c2d:3e4f:5a6b:7c8d%en0", "2a02:810d:4b3f:a1:1c2d:3e4f:5a6b:7c8d"])
HOTSPOT = iface("bridge100", UP_RUNNING,
                [("172.20.10.1", None, "255.255.255.240", "172.20.10.15")])
CELLULAR = iface("pdp_ip0", ["UP", "POINTOPOINT", "MULTICAST"],
                 [("10.120.4.9", "10.120.4.9", "255.0.0.0", None)])
TUNNEL = iface("utun4", ["UP", "POINTOPOINT", "RUNNING", "MULTICAST"],
               [("10.7.1.1", "10.7.0.1", "255.255.255.0", None)])


class WifiInterface(unittest.TestCase):
    """Every network judgment from one getifaddrs snapshot, interface
    state included (ucoooa, 2026-12-24): Wi-Fi is en0 up and running,
    Personal Hotspot bridge100 up, cellular pdp_ip up. en2 is not
    Wi-Fi and not a direct candidate."""

    def setUp(self):
        self.saved = netinfo._snapshot
        self.lines = []
        self.saved_log = netinfo.log
        netinfo.log = self.lines.append

    def tearDown(self):
        netinfo._snapshot = self.saved
        netinfo.log = self.saved_log

    def snapshot(self, ifaces, error=None):
        netinfo._snapshot = lambda: (ifaces, error)

    def test_wifi_is_en0_up_and_running(self):
        self.snapshot([WIFI, CELLULAR, HOTSPOT, TUNNEL])
        self.assertTrue(netinfo.wifi_joined())
        with mock.patch.object(netinfo.socket, "if_nametoindex", return_value=12):
            info = netinfo.discover()
        self.assertEqual((info["wifi"]["iface"], info["wifi"]["addr"],
                          info["wifi"]["broadcast"], info["wifi"]["ifindex"]),
                         ("en0", "192.168.1.7", "192.168.1.255", 12))
        self.assertEqual(info["v6"], "fe80::1c2d:3e4f:5a6b:7c8d")
        self.assertEqual(info["vpn"]["addr"], "10.7.1.1")
        self.assertEqual(netinfo.direct_candidates(), [("192.168.1.7", "en0")])

    def test_en2_is_not_wifi(self):
        en2 = iface("en2", UP_RUNNING,
                    [("192.168.1.7", None, "255.255.255.0", "192.168.1.255")])
        self.snapshot([en2, HOTSPOT, CELLULAR])
        self.assertFalse(netinfo.wifi_joined())
        self.assertIsNone(netinfo.discover()["wifi"])
        self.assertEqual(netinfo.direct_candidates(), [("172.20.10.1", "bridge100")])
        self.assertTrue(netinfo.cellular_up())

    def test_stale_addresses_count_for_nothing(self):
        # Switched to Personal Hotspot: en0 keeps its old address but
        # is no longer UP/RUNNING; a down tunnel and a down cellular
        # interface likewise. Nothing stale is believed.
        stale_wifi = iface("en0", ["BROADCAST", "MULTICAST"],
                           [("192.168.1.7", None, "255.255.255.0", "192.168.1.255")])
        down_tunnel = iface("utun4", ["POINTOPOINT", "MULTICAST"],
                            [("10.7.1.1", "10.7.0.1", "255.255.255.0", None)])
        down_cell = iface("pdp_ip0", ["POINTOPOINT", "MULTICAST"],
                          [("10.120.4.9", "10.120.4.9", "255.0.0.0", None)])
        self.snapshot([stale_wifi, HOTSPOT, down_tunnel, down_cell])
        self.assertFalse(netinfo.wifi_joined())
        self.assertIsNone(netinfo.discover()["wifi"])
        self.assertIsNone(netinfo.discover()["vpn"])
        self.assertFalse(netinfo.cellular_up())
        self.assertEqual(netinfo.direct_candidates(), [("172.20.10.1", "bridge100")])

    def test_airplane_mode_and_snapshot_failure(self):
        self.snapshot([HOTSPOT, TUNNEL])
        self.assertEqual((netinfo.wifi_joined(), netinfo.cellular_up()), (False, False))
        self.snapshot(None, "getifaddrs failed (errno 1)")
        self.assertIsNone(netinfo.wifi_joined())
        self.assertIsNone(netinfo.cellular_up())
        self.assertEqual(netinfo.discover(), {"wifi": None, "vpn": None, "v6": None})
        self.assertEqual(netinfo.direct_candidates(), [])
        self.assertTrue(any("getifaddrs failed" in line for line in self.lines), self.lines)

    def test_any_vpn_tunnel(self):
        proxy = iface("utun4", ["UP", "POINTOPOINT", "RUNNING", "MULTICAST"],
                      [("198.18.0.1", "198.18.0.1", "255.255.0.0", None)])
        self.snapshot([WIFI, proxy])
        self.assertEqual(netinfo.discover()["vpn"]["addr"], "198.18.0.1")
        self.snapshot([WIFI, proxy, TUNNEL])
        self.assertEqual(netinfo.discover()["vpn"]["iface"], "utun4")
        idle = iface("utun4", ["UP", "POINTOPOINT", "RUNNING", "MULTICAST"], [], ["fe80::1%utun4"])
        self.snapshot([WIFI, idle])
        self.assertIsNone(netinfo.discover()["vpn"],
                          "iOS's own tunnels have link-local addresses alone")

    def test_the_network_for_the_log(self):
        self.snapshot([WIFI, CELLULAR, HOTSPOT, TUNNEL])
        self.assertEqual(netinfo.summary(), [
            ("interfaces",
             "en0[UP,BROADCAST,RUNNING,MULTICAST] 192.168.1.7, fe80::…, 2a02:810d:…; "
             "pdp_ip0[UP,POINTOPOINT,MULTICAST] 10.120.4.9 -> 10.120.4.9; "
             "bridge100[UP,BROADCAST,RUNNING,MULTICAST] 172.20.10.1; "
             "utun4[UP,POINTOPOINT,RUNNING,MULTICAST] 10.7.1.1 -> 10.7.0.1"),
            ("tunnels", "utun4 up")])
        self.assertEqual(netinfo.shown("8.8.4.4"), "8.8.…")
        self.snapshot(None, "getifaddrs is not available on linux")
        self.assertEqual(netinfo.summary(),
                         [("interfaces", "none (getifaddrs is not available on linux)"),
                          ("tunnels", "none up")])

    def test_direct_candidates_hotspot_and_excluded_addresses(self):
        # Personal Hotspot on, no client joined yet: bridge100 is UP
        # without RUNNING. iPadn takes it on UP alone.
        idle = iface("bridge100", ["UP", "BROADCAST", "MULTICAST"],
                     [("172.20.10.1", None, "255.255.255.240", "172.20.10.15")])
        self.snapshot([idle])
        self.assertEqual(netinfo.direct_candidates(), [("172.20.10.1", "bridge100")])
        down = iface("bridge100", ["BROADCAST", "MULTICAST"],
                     [("172.20.10.1", None, "255.255.255.240", None)])
        self.snapshot([down])
        self.assertEqual(netinfo.direct_candidates(), [])
        # A fake-IP or tunnel address on en0 is never dialled, and
        # the log says it was excluded and why there is no candidate.
        for fake in ("198.18.0.1", "198.19.0.1", "10.7.0.1"):
            self.snapshot([iface("en0", UP_RUNNING,
                                 [(fake, None, "255.255.255.0", None)])])
            self.lines.clear()
            self.assertEqual(netinfo.direct_candidates(), [])
            self.assertTrue(any(fake in line and "excluded" in line
                                for line in self.lines), self.lines)


class ClassicPairingFile(unittest.TestCase):
    """The six fields iPadn requires, parsed for real at import
    (ucoooa, 2026-12-24): garbage, expiry, a mismatched host key and
    another device's file are refused with the reason, and a refused
    import never replaces the file already kept."""

    @classmethod
    def setUpClass(cls):
        import datetime
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
        cls.serialization = serialization
        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)

        def make_key():
            return rsa.generate_private_key(65537, 2048)

        def make_cert(key, days=30, starts=-1):
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "classic")])
            return (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                    .public_key(key.public_key())
                    .serial_number(x509.random_serial_number())
                    .not_valid_before(now + datetime.timedelta(days=starts))
                    .not_valid_after(now + datetime.timedelta(days=days))
                    .sign(key, hashes.SHA256()))

        cls.host_key, cls.root_key, cls.device_key = make_key(), make_key(), make_key()
        cls.host_cert = make_cert(cls.host_key)
        cls.root_cert = make_cert(cls.root_key)
        cls.device_cert = make_cert(cls.device_key)
        cls.expired_cert = make_cert(cls.device_key, days=-1, starts=-30)

    def record_bytes(self, **over):
        s = self.serialization
        der = lambda cert: cert.public_bytes(s.Encoding.DER)
        values = {
            "HostCertificate": der(self.host_cert),
            "HostPrivateKey": self.host_key.private_bytes(
                s.Encoding.DER, s.PrivateFormat.PKCS8, s.NoEncryption()),
            "RootCertificate": der(self.root_cert),
            "DeviceCertificate": der(self.device_cert),
            "HostID": "11111111-2222-3333-4444-555555555555",
            "SystemBUID": "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE",
        }
        values.update(over)
        values = {k: v for k, v in values.items() if v is not None}
        return plistlib.dumps(values)

    def test_six_fields_are_enough_and_optionals_kept(self):
        record = identity.ClassicPairingRecord.validate(self.record_bytes())
        self.assertEqual(record.host_id, "11111111-2222-3333-4444-555555555555")
        record = identity.ClassicPairingRecord.validate(self.record_bytes(
            RootPrivateKey=b"root-key", WiFiMACAddress="aa:bb:cc:dd:ee:ff",
            EscrowBag=b"escrow", UDID=b"00008140-0011223344556677"))
        self.assertEqual(record.values["RootPrivateKey"], b"root-key")
        self.assertEqual(record.values["WiFiMACAddress"], "aa:bb:cc:dd:ee:ff")
        self.assertEqual(record.values["EscrowBag"], b"escrow")
        self.assertEqual(record.udid, "00008140-0011223344556677")
        self.assertEqual(record.values["UDID"], b"00008140-0011223344556677")

    def test_garbage_expiry_mismatch_and_format_refused(self):
        cases = [
            ({"HostCertificate": b"garbage"}, "HostCertificate"),
            ({"DeviceCertificate": self.expired_cert.public_bytes(
                self.serialization.Encoding.DER)}, "expired"),
            ({"HostPrivateKey": self.root_key.private_bytes(
                self.serialization.Encoding.DER,
                self.serialization.PrivateFormat.PKCS8,
                self.serialization.NoEncryption())}, "do not match"),
            ({"HostID": ""}, "missing HostID"),
            ({"SystemBUID": "   "}, "SystemBUID"),
            ({"RootCertificate": None}, "missing RootCertificate"),
        ]
        for over, words in cases:
            with self.assertRaises(identity.ClassicPairingError) as caught:
                identity.ClassicPairingRecord.validate(self.record_bytes(**over))
            self.assertIn(words, str(caught.exception))
            self.assertIsNone(identity.ClassicPairingRecord.from_bytes(
                self.record_bytes(**over)))

    def test_host_id_and_system_buid_are_opaque_strings(self):
        # Real exports are not canonical UUIDs (2026-12-25 regression:
        # a working file was refused for its SystemBUID). Any
        # non-empty value loads, kept exactly as stored.
        for buid in ("AABBCCDD11223344556677889900AABB",
                     "{AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE}",
                     "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                     "not-a-uuid-buid"):
            record = identity.ClassicPairingRecord.validate(
                self.record_bytes(SystemBUID=buid, HostID=buid))
            self.assertEqual(record.system_buid, buid)
            self.assertEqual(record.host_id, buid)
            self.assertIsNotNone(identity.ClassicPairingRecord.from_bytes(
                self.record_bytes(SystemBUID=buid)))

    def test_another_devices_file_refused(self):
        data = self.record_bytes(UDID="00008140-0011223344556677")
        with self.assertRaises(identity.ClassicPairingError) as caught:
            identity.ClassicPairingRecord.validate(data, "00008140-9999888877776666")
        self.assertIn("another device", str(caught.exception))
        identity.ClassicPairingRecord.validate(data, "00008140-0011223344556677")

    def test_refused_import_keeps_the_file_already_kept(self):
        import base64
        import threading as th
        from baristore import app as app_mod
        a = app_mod.App.__new__(app_mod.App)
        a.lock = th.Lock()
        a.busy_lock = th.Lock()
        a.i = {"setup": {"udid": ""}}
        with mock.patch.object(app_mod.flow, "save_classic_record") as save:
            with self.assertRaises(app_mod.TaskError) as caught:
                a.import_pairing("classic", base64.b64encode(
                    self.record_bytes(HostCertificate=b"garbage")).decode())
            self.assertIn("HostCertificate", str(caught.exception))
            save.assert_not_called()
            a._close_open_sessions = lambda kind=None: None
            a._setup = lambda **kw: None
            a.import_pairing("classic", base64.b64encode(self.record_bytes()).decode())
            save.assert_called_once()


class RemotePairingImport(unittest.TestCase):
    """Importing a remote pairing file from the pairing page
    (ucoooa, 2026-12-25): an exported file round-trips, garbage and
    a classic file are refused with the reason, and a refused import
    never replaces the record already kept."""

    def exported(self):
        record = identity.PairingRecord(
            identity.HostIdentity.generate(),
            identity.Peer("00008140-0011223344556677", "peer-id",
                          "Test device", "iPhone18,4", b"p" * 16, b"q" * 32))
        return record, record.remote_only_xml()

    def app(self):
        import threading as th
        from baristore import app as app_mod
        a = app_mod.App.__new__(app_mod.App)
        a.lock = th.Lock()
        a.busy_lock = th.Lock()
        a.i = {"setup": {"paired": False, "udid": "", "device_name": ""}}
        a.dropped = []
        a._close_open_sessions = lambda kind=None: a.dropped.append(kind)
        return app_mod, a

    def test_exported_file_round_trips(self):
        import base64
        record, data = self.exported()
        again = identity.PairingRecord.validate(data)
        self.assertEqual(again.host.seed, record.host.seed)
        self.assertEqual(again.host.identifier, record.host.identifier)
        app_mod, a = self.app()
        with mock.patch.object(app_mod.flow, "save_record") as save:
            message = a.import_pairing(
                "remote", base64.b64encode(data).decode())
            save.assert_called_once()
            self.assertEqual(save.call_args[0][0].host.seed, record.host.seed)
        self.assertIn("imported", message)
        self.assertTrue(a.i["setup"]["paired"])
        self.assertEqual(a.dropped, ["remote"])

    def test_garbage_and_classic_refused_and_keep_existing(self):
        import base64
        from baristore import app as app_mod
        _, a = self.app()
        a.i["setup"]["paired"] = True
        classic = plistlib.dumps({
            "HostCertificate": b"x", "HostPrivateKey": b"y",
            "HostID": "h", "SystemBUID": "b"})
        cases = [(b"not a plist", "not a remote pairing file"),
                 (plistlib.dumps({"private_key": b"short",
                                  "identifier": "x"}), "private_key"),
                 (plistlib.dumps({"identifier": "x"}), "missing private_key"),
                 (classic, "classic pairing file")]
        with mock.patch.object(app_mod.flow, "save_record") as save:
            for data, words in cases:
                with self.assertRaises(app_mod.TaskError) as caught:
                    a.import_pairing("remote",
                                     base64.b64encode(data).decode())
                self.assertIn(words, str(caught.exception))
            save.assert_not_called()
        self.assertTrue(a.i["setup"]["paired"])
        self.assertEqual(a.dropped, [])

    def test_public_key_mismatch_refused(self):
        record, _ = self.exported()
        d = record.host.base_dict()
        d["public_key"] = b"z" * 32
        with self.assertRaises(identity.RemotePairingError) as caught:
            identity.PairingRecord.validate(plistlib.dumps(d))
        self.assertIn("public_key", str(caught.exception))
        self.assertIsNone(identity.PairingRecord.from_bytes(plistlib.dumps(d)))


if __name__ == "__main__":
    unittest.main()
