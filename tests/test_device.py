"""The device connection on Linux: the Rust build's own XPC and JIT unit tests, TLS-PSK
against OpenSSL (both suites), and a stand-in for the device's RemotePairing
service: pair-verify with the saved record, createListener, the TLS-PSK
tunnel, CDTunnel, and the first packet of our TCP stack through it (a SYN to
the RSD port). A host the device does not know is NotPaired.

    python3 -I tests/test_device.py"""

import base64
import json
import os
import plistlib
import socket
import ssl
import struct
import subprocess
import sys
import threading
from unittest import mock
import time
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402,F401  (a scratch BARISTORE_HOME)
import mock_pairing_device  # noqa: E402
from baristore import awake, crypto  # noqa: E402
from baristore.device import classic, jit, rppairing, services, session, tls_psk, xpc  # noqa: E402
from baristore.pairing import identity, tlv8  # noqa: E402


class ClassicDirect(unittest.TestCase):
    def test_probe_dials_the_ipv4_mapped_address(self):
        # probe must open a raw AF_INET6 socket to ::ffff:<host>:62078,
        # as iPadn does; socket.create_connection takes a (host, port)
        # pair and rejects the four-part IPv6 address before dialling.
        from unittest import mock
        reply = plistlib.dumps({"Type": "com.apple.mobile.lockdown",
                                "Request": "QueryType"})
        frame = struct.pack(">I", len(reply)) + reply
        sock = mock.Mock()
        sock.recv.side_effect = [frame[:4], frame[4:]]
        with mock.patch.object(classic.socket, "socket", return_value=sock) as make:
            self.assertIs(classic.probe("192.168.1.20"), True)  # plain dial proved
        make.assert_called_once_with(socket.AF_INET6, socket.SOCK_STREAM)
        sock.connect.assert_called_once_with(("::ffff:192.168.1.20", 62078, 0, 0))
        sent = sock.sendall.call_args[0][0]
        self.assertEqual(plistlib.loads(sent[4:])["Request"], "QueryType")

    def test_probe_dials_plain_twice_and_no_more(self):
        # Plain only, twice (ucoooa, 2026-12-25): no second dial
        # way, each dial waiting 3 s.
        from unittest import mock
        socks = [mock.Mock() for _ in range(2)]
        for sock in socks:
            sock.recv.side_effect = OSError("connection reset")
        with mock.patch.object(classic.socket, "socket", side_effect=socks) as make:
            self.assertIs(classic.probe("172.20.10.1"), False)
        self.assertEqual(make.call_count, 2)
        for sock in socks:
            sock.setsockopt.assert_not_called()
            sock.bind.assert_not_called()
            self.assertEqual(sock.settimeout.call_args_list[0].args, (3,))
            sock.connect.assert_called_once_with(("::ffff:172.20.10.1", 62078, 0, 0))

    def test_probe_dials_plain_first_on_hotspot_too(self):
        # Wi-Fi and Personal Hotspot alike: the plain dial, waiting
        # 3 s, is the only dial.
        from unittest import mock
        reply = plistlib.dumps({"Type": "com.apple.mobile.lockdown",
                                "Request": "QueryType"})
        frame = struct.pack(">I", len(reply)) + reply
        plain = mock.Mock()
        plain.recv.side_effect = [frame[:4], frame[4:]]
        with mock.patch.object(classic.socket, "socket", return_value=plain):
            self.assertIs(classic.probe("172.20.10.1"), True)
        plain.setsockopt.assert_not_called()
        self.assertEqual(plain.settimeout.call_args_list[0].args, (3,))
        plain.connect.assert_called_once_with(("::ffff:172.20.10.1", 62078, 0, 0))

    def test_pairing_check_hotspot_channel(self):
        # Entered once, checked once: the hotspot candidate is probed
        # (plain dial first, as everywhere) and the channel named.
        from unittest import mock
        from baristore import app as app_mod
        a = app_mod.App.__new__(app_mod.App)
        a.busy = lambda: True
        a.open_sessions = {}
        a.open_sessions_lock = threading.Lock()
        a._session_owner = threading.local()
        a.pairing_flights = {}
        a.pairing_flights_lock = threading.Lock()
        with mock.patch.object(app_mod.netinfo, "wifi_joined", return_value=False), \
             mock.patch.object(app_mod.session_mod, "override_endpoint", return_value=None), \
             mock.patch.object(app_mod.session_mod, "looped", return_value=False), \
             mock.patch.object(app_mod.flow, "load_record", return_value=None), \
             mock.patch.object(app_mod.flow, "classic_record_status",
                               return_value=(object(), True, "")), \
             mock.patch.object(app_mod.netinfo, "direct_candidates",
                               return_value=[("172.20.10.1", "bridge100")]), \
             mock.patch.object(app_mod.classic_mod, "probe", return_value=True) as probe:
            states = a.pairing_check()
        self.assertEqual(states["channel"], "direct_hotspot")
        probe.assert_called_once_with("172.20.10.1")
        self.assertFalse(hasattr(a, "direct_until"))

    def test_heartbeat_is_required(self):
        # iOS closes network services without a live heartbeat: a
        # session that cannot start one must fail (and fall back),
        # not be kept and die mid-refresh with connection closed.
        session = classic.ClassicSession.__new__(classic.ClassicSession)
        session.closed = False
        session.heartbeat = None
        session.start_service = lambda name: (_ for _ in ()).throw(
            classic.ClassicError("connection closed"))
        with self.assertRaises(classic.ClassicError):
            session._start_heartbeat()

    def test_heartbeat_first_polo_before_services(self):
        # The session is not usable until the first Marco is answered:
        # iOS closes network services with no answering heartbeat.
        import plistlib as pl
        marco = pl.dumps({"Command": "Marco", "Interval": 15})
        frame = struct.pack(">I", len(marco)) + marco
        sent = []
        class Conn:
            def __init__(self): self.buf = frame
            def read_exact(self, n, timeout=60):
                out, self.buf = self.buf[:n], self.buf[n:]
                if len(out) < n:
                    raise classic.TcpError("connection closed")
                return out
            def write_all(self, data, timeout=120): sent.append(data)
            def close(self): pass
        session = classic.ClassicSession.__new__(classic.ClassicSession)
        session.closed = False
        session.heartbeat = None
        session.start_service = lambda name: Conn()
        session._start_heartbeat()
        self.assertTrue(sent)
        self.assertEqual(pl.loads(sent[0][4:])["Command"], "Polo")
        session.close()
        self.assertFalse(session.heartbeat_thread and session.heartbeat_thread.is_alive())

    def test_direct_first_no_cooldown_loopback_off(self):
        # No direct cooldown: every device() re-routes, direct first,
        # even with the loopback off.
        from unittest import mock
        from baristore import app as app_mod
        a = app_mod.App.__new__(app_mod.App)
        a.open_sessions = {}
        a.open_sessions_lock = threading.Lock()
        a._session_owner = threading.local()
        a.pairing_flights = {}
        a.pairing_flights_lock = threading.Lock()
        a.lock = threading.Lock()
        a.i = {"setup": {}}
        a.facts = {}
        direct = mock.Mock(kind="classic", udid="u", properties={})
        with mock.patch.object(app_mod.flow, "load_classic_record", return_value=object()), \
             mock.patch.object(app_mod.flow, "load_record", return_value=object()), \
             mock.patch.object(app_mod.netinfo, "direct_candidates", return_value=[("192.168.1.20", "en0")]), \
             mock.patch.object(app_mod.session_mod, "override_endpoint", return_value=None), \
             mock.patch.object(app_mod.classic_mod, "ClassicSession", return_value=direct), \
             mock.patch.object(app_mod.services, "developer_mode", return_value=True), \
             mock.patch.object(a, "check_route", side_effect=app_mod.TaskError("loopback off")):
            self.assertIs(a.device(), direct)
        self.assertFalse(hasattr(a, "direct_until"))

    def test_every_device_ask_opens_a_new_session(self):
        # No reuse (ucoooa, 2026-12-25): two asks, two sessions;
        # closing one leaves the other open, nothing is handed back.
        from unittest import mock
        from baristore import app as app_mod
        a = app_mod.App.__new__(app_mod.App)
        a.open_sessions = {}
        a.open_sessions_lock = threading.Lock()
        a._session_owner = threading.local()
        a.pairing_flights = {}
        a.pairing_flights_lock = threading.Lock()
        a.lock = threading.Lock()
        a.i = {"setup": {}}
        a.facts = {}
        made = [mock.Mock(kind="classic", udid="u", properties={})
                for _ in range(2)]
        with mock.patch.object(app_mod.flow, "load_classic_record", return_value=object()), \
             mock.patch.object(app_mod.netinfo, "direct_candidates", return_value=[("192.168.1.20", "en0")]), \
             mock.patch.object(app_mod.session_mod, "override_endpoint", return_value=None), \
             mock.patch.object(app_mod.classic_mod, "ClassicSession", side_effect=made), \
             mock.patch.object(app_mod.services, "developer_mode", return_value=True):
            first, second = a.device(), a.device()
        self.assertIsNot(first, second)
        self.assertEqual(set(a.open_sessions), {first, second})
        a._close_session(first)
        first.close.assert_called_once()
        second.close.assert_not_called()
        a._close_open_sessions()
        second.close.assert_called_once()
        self.assertEqual(a.open_sessions, {})

    def test_direct_one_session_attempt_then_failure_without_loopback(self):
        # One layer of retries (ucoooa, 2026-12-24): the session's own
        # dials are the retries, App.device does not build it three
        # times; with no loopback route the direct failure is reported.
        from unittest import mock
        from baristore import app as app_mod
        a = app_mod.App.__new__(app_mod.App)
        a.open_sessions = {}
        a.open_sessions_lock = threading.Lock()
        a._session_owner = threading.local()
        a.pairing_flights = {}
        a.pairing_flights_lock = threading.Lock()
        a.lock = threading.Lock()
        a.i = {"setup": {}}
        a.facts = {}
        with mock.patch.object(app_mod.flow, "load_classic_record", return_value=object()), \
             mock.patch.object(app_mod.flow, "load_record", return_value=object()), \
             mock.patch.object(app_mod.netinfo, "direct_candidates", return_value=[("192.168.1.20", "en0")]), \
             mock.patch.object(app_mod.session_mod, "override_endpoint", return_value=None), \
             mock.patch.object(app_mod.classic_mod, "ClassicSession",
                               side_effect=classic.ClassicError("no")) as make, \
             mock.patch.object(a, "check_route", side_effect=app_mod.TaskError("loopback off")):
            with self.assertRaises(app_mod.TaskError) as caught:
                a.device()
        self.assertEqual(make.call_count, 1)
        self.assertIn("direct connection failed", str(caught.exception))


    def test_session_dials_plain_twice(self):
        # The session dials plain twice; no second layer repeats it.
        from unittest import mock
        record = mock.Mock(host_id="h", system_buid="s", udid="")
        with mock.patch.object(classic, "_connect",
                               side_effect=classic.ClassicError("no")) as dial:
            with self.assertRaises(classic.ClassicError):
                classic.ClassicSession(record, "192.168.1.20")
            self.assertEqual(dial.call_count, 2)
            for call in dial.call_args_list:
                self.assertEqual(len(call.args), 3)  # host, port, timeout only

    def test_service_port_dials_plain_twice(self):
        # Service ports dial plain twice, like everything else.
        from unittest import mock
        session = classic.ClassicSession.__new__(classic.ClassicSession)
        session.lock = threading.Lock()
        session.conn = object()
        session.host = "192.168.1.20"
        dialled = []
        def dial(host, port, timeout):
            dialled.append((host, port, timeout))
            if len(dialled) < 2:
                raise classic.ClassicError("no")
            return mock.Mock()
        with mock.patch.object(classic, "_send", lambda *a, **k: None), \
             mock.patch.object(classic, "_recv",
                               return_value={"Port": 1234, "EnableServiceSSL": False}), \
             mock.patch.object(classic, "_connect", dial):
            conn = session.start_service("com.apple.afc")
        self.assertEqual(dialled, [("192.168.1.20", 1234, 3)] * 2)
        conn.close()

    def test_heartbeat_first_marco_timeout_fails(self):
        # No Marco in time: the session fails here and falls back,
        # it is not kept as usable (ucoooa, 2026-12-24).
        from unittest import mock
        class Conn:
            def read_exact(self, n, timeout=60):
                time.sleep(0.6)
                raise classic.TcpError("connection closed")
            def write_all(self, data, timeout=120): pass
            def close(self): pass
        session = classic.ClassicSession.__new__(classic.ClassicSession)
        session.closed = False
        session.heartbeat = None
        session.start_service = lambda name: Conn()
        self.assertEqual(classic.HEARTBEAT_FIRST, 3)
        with mock.patch.object(classic, "HEARTBEAT_FIRST", 0.2):
            with self.assertRaises(classic.ClassicError):
                session._start_heartbeat()

    def test_tls_context_cached_and_ec_key(self):
        # One context per record, reused; an EC host key loads by its
        # real type, never labelled RSA; no temp file is left behind.
        import datetime
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "host")])
        now = datetime.datetime.utcnow()
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(1)
                .not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=30))
                .sign(key, hashes.SHA256()))
        class Record: pass
        record = Record()
        record.host_certificate = cert.public_bytes(serialization.Encoding.DER)
        record.root_certificate = b""
        record.host_private_key = key.private_bytes(
            serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption())
        first = classic._context(record)
        self.assertIs(classic._context(record), first)
        from baristore import state
        leftovers = [n for n in os.listdir(state.home())
                     if n.startswith("classic-") and n.endswith(".tmp")]
        self.assertEqual(leftovers, [])
        stale = state.path("classic-stale.tmp")
        with open(stale, "wb") as f:
            f.write(b"key")
        classic.prune_temps()
        self.assertFalse(os.path.exists(stale))

    def test_pairing_check_single_flight_and_busy_recheck(self):
        # Same part asked twice at once: one check runs, both callers
        # get its answer. And a task starting during the probe keeps
        # the device: no classic session is built over it.
        from unittest import mock
        from baristore import app as app_mod
        a = app_mod.App.__new__(app_mod.App)
        a.pairing_flights = {}
        a.pairing_flights_lock = threading.Lock()
        calls = []
        def slow(part=""):
            calls.append(part)
            time.sleep(0.3)
            return {"loopback": "connected"}
        a._pairing_check = slow
        answers = []
        threads = [threading.Thread(target=lambda: answers.append(a.pairing_check("loopback")))
                   for _ in range(2)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual(calls, ["loopback"])
        self.assertEqual(answers, [{"loopback": "connected"}] * 2)

        b = app_mod.App.__new__(app_mod.App)
        b.busy = lambda: True
        b.open_sessions = {}
        b.open_sessions_lock = threading.Lock()
        b._session_owner = threading.local()
        b.pairing_flights = {}
        b.pairing_flights_lock = threading.Lock()
        with mock.patch.object(app_mod.flow, "classic_record_status",
                               return_value=(object(), True, "")), \
             mock.patch.object(app_mod.netinfo, "direct_candidates",
                               return_value=[("192.168.1.20", "en0")]), \
             mock.patch.object(app_mod.classic_mod, "probe") as probe, \
             mock.patch.object(app_mod.classic_mod, "ClassicSession") as make:
            states = b.pairing_check("classic")
        probe.assert_not_called()
        make.assert_not_called()
        self.assertEqual(states["classic"], "unverified")
        self.assertNotIn("channel", states)

    def test_stored_classic_file_refused_shows_failed_not_none(self):
        # A stored file that fails validation stays present: failed
        # with its reason, never none/import as if never imported.
        from unittest import mock
        from baristore import app as app_mod
        a = app_mod.App.__new__(app_mod.App)
        a.busy = lambda: False
        a.open_sessions = {}
        a.open_sessions_lock = threading.Lock()
        a._session_owner = threading.local()
        a.pairing_flights = {}
        a.pairing_flights_lock = threading.Lock()
        reason = "The classic pairing file's SystemBUID is not usable."
        with mock.patch.object(app_mod.flow, "classic_record_status",
                               return_value=(None, True, reason)):
            states = a.pairing_check("classic")
        self.assertEqual(states["classic"], "failed")
        self.assertEqual(states["classic_error"], reason)
        self.assertNotIn("channel", states)

    def test_direct_first_classic_takes_backend_candidates(self):
        # Direct first, classic after, the backend taking its own
        # current candidates (ucoooa, 2026-12-25): nothing is handed
        # through the page. With no classic file kept, the channel
        # is still probed for real instead of shown disconnected
        # unmeasured.
        from unittest import mock
        from baristore import app as app_mod
        a = app_mod.App.__new__(app_mod.App)
        a.busy = lambda: False
        a.open_sessions = {}
        a.open_sessions_lock = threading.Lock()
        a._session_owner = threading.local()
        a.pairing_flights = {}
        a.pairing_flights_lock = threading.Lock()
        a.lock = threading.Lock()
        a.i = {"setup": {}}
        record = object()
        session = mock.Mock(kind="classic", udid="u", properties={})
        with mock.patch.object(app_mod.flow, "classic_record_status",
                               return_value=(record, True, "")), \
             mock.patch.object(app_mod.netinfo, "direct_candidates",
                               return_value=[("192.168.1.20", "en0")]), \
             mock.patch.object(app_mod.classic_mod, "probe",
                               return_value=True) as probe, \
             mock.patch.object(app_mod.classic_mod, "ClassicSession",
                               return_value=session) as make, \
             mock.patch.object(app_mod.services, "developer_mode",
                               return_value=True):
            direct = a.pairing_check("direct")
            classic = a.pairing_check("classic")
        # The channel probes; the classic part builds a session
        # straight away, no second probe round (ucoooa, 2026-12-25).
        self.assertEqual(probe.call_count, 1)
        probe.assert_called_with("192.168.1.20")
        make.assert_called_once_with(record, "192.168.1.20")
        # The check's session is closed as soon as it answered:
        # nothing is kept for the next operation.
        session.close.assert_called_once()
        self.assertEqual(a.open_sessions, {})
        self.assertEqual(direct, {"channel": "direct_wifi",
                                  "host": "192.168.1.20",
                                  "candidates": True})
        self.assertEqual(classic["classic"], "verified")

        b = app_mod.App.__new__(app_mod.App)
        b.busy = lambda: False
        b.open_sessions = {}
        b.open_sessions_lock = threading.Lock()
        b._session_owner = threading.local()
        b.pairing_flights = {}
        b.pairing_flights_lock = threading.Lock()
        with mock.patch.object(app_mod.flow, "classic_record_status",
                               return_value=(None, False, "")), \
             mock.patch.object(app_mod.netinfo, "direct_candidates",
                               return_value=[("172.20.10.1", "bridge100")]), \
             mock.patch.object(app_mod.classic_mod, "probe",
                               return_value=True) as probe:
            direct = b.pairing_check("direct")
            self.assertEqual(direct["channel"], "direct_hotspot")
            self.assertEqual(b.pairing_check("classic")["classic"], "none")
        probe.assert_called_once_with("172.20.10.1")

    def test_direct_channel_probed_for_real_every_time(self):
        # No reuse (ucoooa, 2026-12-25): the channel dials on every
        # check, and a task running leaves the classic unverified.
        from unittest import mock
        from baristore import app as app_mod
        a = self._bare_app(app_mod)
        a.busy = lambda: True
        with mock.patch.object(app_mod.flow, "classic_record_status",
                               return_value=(object(), True, "")), \
             mock.patch.object(app_mod.netinfo, "direct_candidates",
                               return_value=[("172.20.10.1", "bridge100")]), \
             mock.patch.object(app_mod.classic_mod, "probe",
                               return_value=True) as probe, \
             mock.patch.object(app_mod.classic_mod, "ClassicSession") as make:
            direct = a.pairing_check("direct")
            classic = a.pairing_check("classic")
        probe.assert_called_once_with("172.20.10.1")
        make.assert_not_called()
        self.assertEqual(direct["channel"], "direct_hotspot")
        self.assertEqual(classic["classic"], "unverified")

    def test_closing_a_session_failing_stops_nothing(self):
        # Audit problem 5: a close that raises is logged and
        # swallowed; the rest of the cleanup goes on.
        from unittest import mock
        from baristore import app as app_mod
        a = self._bare_app(app_mod)
        bad = mock.Mock(kind="classic", udid="u", properties={})
        bad.close.side_effect = RuntimeError("close failed")
        good = mock.Mock(kind="remote", udid="u", properties={})
        with mock.patch.object(app_mod.services, "developer_mode",
                               return_value=True):
            a._note_session(bad)
            a._note_session(good)
        a._close_open_sessions()
        bad.close.assert_called_once()
        good.close.assert_called_once()
        self.assertEqual(a.open_sessions, {})

    def test_remote_pairing_verifies_when_loopback_connected(self):
        # Loopback connected on Wi-Fi: pair-verify runs and the row
        # can reach verified. Loopback off: skipped, unverified.
        from unittest import mock
        from baristore import app as app_mod
        a = app_mod.App.__new__(app_mod.App)
        a.busy = lambda: False
        a.pairing_flights = {}
        a.pairing_flights_lock = threading.Lock()
        control = mock.Mock()
        with mock.patch.object(app_mod.netinfo, "wifi_joined", return_value=True), \
             mock.patch.object(app_mod.session_mod, "override_endpoint", return_value=None), \
             mock.patch.object(app_mod.session_mod, "looped", return_value=True), \
             mock.patch.object(app_mod.flow, "load_record", return_value=object()), \
             mock.patch.object(app_mod.session_mod, "endpoint", return_value=("10.7.0.1", 49152)), \
             mock.patch.object(app_mod.rppairing.Control, "open", return_value=control) as opened:
            states = a.pairing_check("remote")
        opened.assert_called_once()
        control.close.assert_called_once()
        self.assertEqual(states["remote"], "verified")
        with mock.patch.object(app_mod.netinfo, "wifi_joined", return_value=True), \
             mock.patch.object(app_mod.session_mod, "override_endpoint", return_value=None), \
             mock.patch.object(app_mod.session_mod, "looped", return_value=False), \
             mock.patch.object(app_mod.flow, "load_record", return_value=object()), \
             mock.patch.object(app_mod.rppairing.Control, "open") as opened:
            states = a.pairing_check("remote")
        opened.assert_not_called()
        self.assertEqual(states["remote"], "needs_loopback")


    def _bare_app(self, app_mod):
        a = app_mod.App.__new__(app_mod.App)
        a.busy_lock = threading.Lock()
        a.lock = threading.Lock()
        a.i = {"setup": {}}
        a.facts = {}
        a.open_sessions = {}
        a.open_sessions_lock = threading.Lock()
        a._session_owner = threading.local()
        a.pairing_flights = {}
        a.pairing_flights_lock = threading.Lock()
        a.check_route = lambda *args, **kw: None
        return a

    def test_remote_session_is_never_reused(self):
        # ucoooa, 2026-12-25: no session is reused, loopback or
        # classic; each ask opens a new one.
        from unittest import mock
        from baristore import app as app_mod
        a = self._bare_app(app_mod)
        a.busy = lambda: False
        made = []
        def open_new(record, wait=True):
            s = mock.Mock(kind="remote", udid="u", properties={})
            made.append(s)
            return s
        a._open_session = open_new
        with mock.patch.object(app_mod.flow, "load_classic_record",
                               return_value=None), \
             mock.patch.object(app_mod.flow, "load_record",
                               return_value=object()), \
             mock.patch.object(app_mod.session_mod, "override_endpoint",
                               return_value=None), \
             mock.patch.object(app_mod.services, "developer_mode",
                               return_value=True):
            first = a.device()
            second = a.device()
        self.assertIsNot(first, second)
        self.assertEqual(set(a.open_sessions), {first, second})
        a._close_open_sessions()
        first.close.assert_called_once()
        second.close.assert_called_once()
        self.assertEqual(a.open_sessions, {})

    def test_checking_builds_and_closes_every_time(self):
        # No reuse: each classic check builds its own session and
        # closes it; two checks, two sessions, none left open.
        from unittest import mock
        from baristore import app as app_mod
        a = self._bare_app(app_mod)
        a.busy = lambda: False
        made = [mock.Mock(kind="classic", udid="u", properties={})
                for _ in range(2)]
        with mock.patch.object(app_mod.flow, "classic_record_status",
                               return_value=(object(), True, "")), \
             mock.patch.object(app_mod.netinfo, "direct_candidates",
                               return_value=[("192.168.1.20", "en0")]), \
             mock.patch.object(app_mod.classic_mod, "probe") as probe, \
             mock.patch.object(app_mod.classic_mod, "ClassicSession",
                               side_effect=made) as make, \
             mock.patch.object(app_mod.services, "developer_mode",
                               return_value=True):
            self.assertEqual(a.pairing_check("classic")["classic"], "verified")
            self.assertEqual(a.pairing_check("classic")["classic"], "verified")
        self.assertEqual(make.call_count, 2)
        probe.assert_not_called()
        for session in made:
            session.close.assert_called_once()
        self.assertEqual(a.open_sessions, {})

    def test_ledger_pages_close_only_their_own_and_forget(self):
        # Ledger by owner page (ucoooa, 2026-12-25): closing a
        # session removes its record with it, twice is a no-op,
        # one page's end leaves another page's session alive, and
        # the whole-ledger close clears every record.
        from unittest import mock
        from baristore import app as app_mod
        a = self._bare_app(app_mod)
        task_page, page_page = object(), object()
        task_s = mock.Mock(kind="classic", udid="u", properties={})
        page_s = mock.Mock(kind="remote", udid="u", properties={})
        a._register_session(task_s, owner=task_page)
        a._register_session(page_s, owner=page_page)
        a._close_open_sessions(owner=task_page)
        task_s.close.assert_called_once()
        page_s.close.assert_not_called()
        self.assertEqual(set(a.open_sessions), {page_s})
        a._close_session(page_s)
        a._close_session(page_s)      # idempotent: no second close
        page_s.close.assert_called_once()
        self.assertEqual(a.open_sessions, {})

    def test_registered_before_developer_mode_is_asked(self):
        from unittest import mock
        from baristore import app as app_mod
        a = self._bare_app(app_mod)
        s = mock.Mock(kind="classic", udid="u", properties={})
        seen = []
        def devmode(session):
            seen.append(session in a.open_sessions)
            return True
        with mock.patch.object(app_mod.services, "developer_mode", devmode):
            a._note_session(s)
        self.assertEqual(seen, [True])
        a._close_session(s)
        self.assertEqual(a.open_sessions, {})

    def test_classic_unreachable_unverified_refused_failed(self):
        from unittest import mock
        from baristore import app as app_mod
        for error, want in ((classic.ClassicError("no route"), "unverified"),
                            (classic.ClassicError("refused", refused=True), "failed")):
            a = self._bare_app(app_mod)
            a.busy = lambda: False
            with mock.patch.object(app_mod.flow, "classic_record_status",
                                   return_value=(object(), True, "")), \
                 mock.patch.object(app_mod.netinfo, "direct_candidates",
                                   return_value=[("192.168.1.20", "en0")]), \
                 mock.patch.object(app_mod.classic_mod, "ClassicSession",
                                   side_effect=error):
                self.assertEqual(a.pairing_check("classic")["classic"], want)
            self.assertEqual(a.open_sessions, {})

    def test_classic_check_capped_and_late_session_closed(self):
        # Classic verification capped in all (ucoooa, 2026-12-25):
        # past the cap it lands unverified, and the session that
        # answers late is closed, never kept. Simulated slow
        # session, no real dialing.
        from unittest import mock
        from baristore import app as app_mod
        a = self._bare_app(app_mod)
        a.busy = lambda: False
        session = mock.Mock(kind="classic", udid="u", properties={})
        def slow_session(record, host):
            time.sleep(0.6)
            return session
        started = time.monotonic()
        with mock.patch.object(app_mod, "CLASSIC_VERIFY_FOR", 0.2), \
             mock.patch.object(app_mod.flow, "classic_record_status",
                               return_value=(object(), True, "")), \
             mock.patch.object(app_mod.netinfo, "direct_candidates",
                               return_value=[("192.168.1.20", "en0")]), \
             mock.patch.object(app_mod.classic_mod, "ClassicSession",
                               side_effect=slow_session), \
             mock.patch.object(app_mod.services, "developer_mode",
                               return_value=True):
            states = a.pairing_check("classic")
            self.assertEqual(states["classic"], "unverified")
            self.assertLess(time.monotonic() - started, 0.5)
            deadline = time.monotonic() + 2
            while not session.close.called and time.monotonic() < deadline:
                time.sleep(0.05)
        session.close.assert_called_once()
        self.assertEqual(a.open_sessions, {})

    def test_shared_tags_only_the_device_branch(self):
        # ensure_shared redoes the whole Apple batch only when the device
        # branch failed; an Apple failure must surface as itself.
        from baristore import install
        from unittest import mock
        portal = mock.Mock()
        portal.ensure_device.return_value = None
        portal.app_ids.return_value = []
        with mock.patch.object(install, "certificate", return_value=object()), \
             mock.patch.object(install, "device_ids", side_effect=Exception("connection closed")):
            with self.assertRaises(install.DeviceAppsError):
                install.shared(portal, "team", "udid", "name", object(), lambda *a: None)
        portal.app_ids.side_effect = RuntimeError("apple unreachable")
        with mock.patch.object(install, "certificate", return_value=object()), \
             mock.patch.object(install, "device_ids", return_value=[]):
            with self.assertRaises(RuntimeError):
                install.shared(portal, "team", "udid", "name", object(), lambda *a: None)

    def test_dial_connect_budget_is_short_and_ipv4_first(self):
        # A black-holed IPv6 answer on mobile data must not burn the
        # request timeout: IPv4 is tried first, connecting is capped,
        # and the socket handed back carries the request timeout.
        from baristore import http as http_mod
        from unittest import mock
        answers = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", 443, 0, 0)),
                   (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 443))]
        made = []
        def make(family, kind):
            sock = mock.Mock()
            made.append((family, sock))
            return sock
        with mock.patch.object(http_mod.socket, "getaddrinfo", return_value=answers), \
             mock.patch.object(http_mod.socket, "socket", side_effect=make):
            sock = http_mod.dial("example.com", 443, 60)
        self.assertEqual(made[0][0], socket.AF_INET)
        self.assertIs(sock, made[0][1])
        connect_timeout = made[0][1].settimeout.call_args_list[0][0][0]
        self.assertLessEqual(connect_timeout, 15)
        self.assertEqual(made[0][1].settimeout.call_args_list[-1][0][0], 60)
        # Cellular (Personal Hotspot) is often IPv6/NAT64: the IPv4
        # answer black-holes. It must not eat the whole connect budget
        # before the IPv6 answer is tried, or Apple's services are
        # unreachable and a refresh fails though direct is connected.
        made.clear()
        def make_blackhole(family, kind):
            sock = mock.Mock()
            if family == socket.AF_INET:
                sock.connect.side_effect = socket.timeout("black hole")
            made.append((family, sock))
            return sock
        with mock.patch.object(http_mod.socket, "getaddrinfo", return_value=answers), \
             mock.patch.object(http_mod.socket, "socket", side_effect=make_blackhole):
            sock = http_mod.dial("example.com", 443, 60)
        self.assertEqual([f for f, _ in made], [socket.AF_INET, socket.AF_INET6])
        self.assertIs(sock, made[1][1])
        self.assertLessEqual(made[0][1].settimeout.call_args_list[0][0][0], 5)

    def test_profile_install_retries_on_the_fallback_session(self):
        from baristore import install
        from unittest import mock
        app = type("A", (), {"id": "id1"})()
        cert = type("C", (), {"serial": "s1"})()
        fetched = (cert, [[app]], {"id1": (b"profile", 123)})
        direct, loopback = object(), object()
        sessions = iter([direct, loopback])
        sent = []

        def install_profile(session, profile):
            sent.append(session)
            if session is direct:
                raise Exception("connection closed")

        with mock.patch.object(services, "install_profile", install_profile):
            out = install.install_profiles(lambda: next(sessions), fetched, lambda s: None, "TEAM")
        self.assertEqual(out[0][0], "ok")
        self.assertEqual(sent, [direct, loopback])


class Xpc(unittest.TestCase):
    """The Rust build's src/device/xpc.rs tests."""

    def test_roundtrip(self):
        v = {"MessageType": "Handshake", "n": 7, "u": uuid.UUID(bytes=bytes([1]) * 16), "ok": True,
             "list": [xpc.I64(-3), b"\x01\x02\x03"], "empty": {}}
        self.assertEqual(xpc.decode_payload(xpc.encode_payload(v)), v)

    def test_file_transfer_is_encoded_as_idevice_does(self):
        out = xpc.encode_payload(xpc.FileTransfer(2, 0x1234))[8:]
        self.assertEqual(out[:4], struct.pack("<I", 0x1A000))
        self.assertEqual(out[4:12], struct.pack("<Q", 2))
        self.assertEqual(out[12:], xpc.encode_payload({"s": 0x1234})[8:])

    def test_ints(self):
        self.assertEqual(xpc.encode_payload(3)[8:12], struct.pack("<I", 0x4000))
        self.assertEqual(xpc.encode_payload(-1)[8:12], struct.pack("<I", 0x3000))
        self.assertEqual(xpc.encode_payload(True)[8:12], struct.pack("<I", 0x2000))


class Jit(unittest.TestCase):
    """The Rust build's src/device/jit.rs tests."""

    def test_stop_reply_registers(self):
        stop = "T05thread:1a2b;name:main;00:0100000000000000;01:0040000000000000;10:0100000000000000;20:f0debc9a78563412;"
        self.assertEqual(jit.register(stop, "00"), 1)
        self.assertEqual(jit.register(stop, "01"), 0x4000)
        self.assertEqual(jit.register(stop, "10"), 1)
        self.assertEqual(jit.register(stop, "20"), 0x123456789ABCDEF0)
        self.assertEqual(jit.thread_of(stop), "1a2b")
        self.assertEqual(jit.le_hex(0x1234), "3412000000000000")

    def test_txm_as_stikdebug_reads_it(self):
        txm = lambda product, os_version: jit.has_txm({"ProductType": product, "OSVersion": os_version})
        self.assertTrue(txm("iPhone16,2", "27.1"))
        self.assertTrue(txm("iPhone11,2", "27.0"))
        self.assertFalse(txm("iPad8,11", "27.0"))
        self.assertTrue(txm("iPhone14,2", "26.0"))
        self.assertFalse(txm("iPhone13,4", "26.2"))
        self.assertFalse(txm("iPhone14,10", "26.0"), "14,10 reads as 14.1")
        self.assertTrue(txm("iPad14,5", "26.1"))
        self.assertFalse(txm("iPad14,4", "26.1"))
        self.assertFalse(txm("iPhone17,1", "18.6"))
        self.assertFalse(txm("iPhone17,1", ""))

    def test_scripts_follow_stikdebug_and_the_app(self):
        txm = {"ProductType": "iPhone16,2", "OSVersion": "27.0"}
        self.assertEqual(jit.choose("MeloNX", "x.melonx", [], txm), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("UTM", "x.utm", [], txm), jit.LEGACY_JS)
        self.assertEqual(jit.choose("ARMSX2 iOS", "x.armsx2", [], txm), jit.LEGACY_JS)
        self.assertEqual(jit.choose("Geode", "x.geode", [], txm), jit.GEODE_JS)
        self.assertEqual(jit.choose("maciOS", "x.macios", [], txm), jit.MACIOS_JS)
        self.assertEqual(jit.choose("Delta", "x.delta", [], txm), jit.DETACH)
        # Names without case and accents; LiveContainer serves the apps inside it.
        self.assertEqual(jit.choose("MeloCafé", "x", [], txm), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("henge", "x", [], txm), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("LiveContainer", "com.kdt.livecontainer.ABCDE12345", [], txm), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("LiveContainer2", "com.kdt.LiveContainer2.ABCDE12345", [], txm), jit.UNIVERSAL_JS)
        # An app StikDebug does not list is served as its code asks.
        self.assertEqual(jit.choose("Provenance", "x.p", ["legacy"], txm), jit.LEGACY_JS)
        self.assertEqual(jit.choose("Other", "x.o", ["legacy", "universal"], txm), jit.UNIVERSAL_JS)
        # Code that was not read (signed by 1.3.2, its IPA gone): universal.js answers either kind.
        self.assertEqual(jit.choose("Delta", "x.delta", [], txm, read=False), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("UTM", "x.utm", [], txm, read=False), jit.LEGACY_JS)
        self.assertEqual(jit.choose("Delta", "x.delta", [], {"ProductType": "iPhone12,1", "OSVersion": "18.5"},
                                    read=False), jit.DETACH)
        # Without TXM attach and detach is all; the user's choice wins; not connected yet: as with TXM.
        old = {"ProductType": "iPhone12,1", "OSVersion": "18.5"}
        self.assertEqual(jit.choose("MeloNX", "x.melonx", ["universal"], old), jit.DETACH)
        self.assertEqual(jit.choose("Delta", "x.delta", [], txm, "legacy"), jit.LEGACY_JS)
        self.assertEqual(jit.choose("Delta", "x.delta", [], old, "universal"), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("MeloNX", "x.melonx", [], None), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("MeloNX", "x.melonx", [], txm, "nonsense"), jit.UNIVERSAL_JS)


class FakeGdb:
    """debugserver as the served app sees it: scripted stops, memory with one
    instruction per stop's pc, and every packet BariStore sent."""

    def __init__(self, stops, code):
        self.stops, self.code, self.sent = list(stops), code, []

    def command(self, packet, timeout=20):
        self.sent.append(packet)
        if packet == "c" or packet.startswith("vCont"):
            return self.stops.pop(0)
        if packet.startswith("m"):
            at, n = (int(x, 16) for x in packet[1:].split(","))
            return self.code[at].to_bytes(4, "little").hex() if at in self.code else "00" * n
        if packet.startswith("_M"):
            return "7000000000"
        return "OK"

    def send_raw(self, data):
        self.sent += [p.split("#")[0] for p in data.decode().split("$") if p]

    def response(self, timeout=20):
        return "OK"


def stop(pc, x0=0, x1=0, x16=0, sig="05", x2=0):
    r = lambda n, v: "%s:%s;" % (n, jit.le_hex(v))
    return "T%sthread:1a;%s%s%s%s%s" % (sig, r("00", x0), r("01", x1), r("02", x2), r("10", x16), r("20", pc))


BRK = lambda imm: 0xD4200000 | (imm << 5)


class Serve(unittest.TestCase):
    def test_universal(self):
        code = {0x100: BRK(0xF00D), 0x200: BRK(0xF00D), 0x300: 0xD503201F, 0x400: BRK(1), 0x500: BRK(0xF00D)}
        gdb = FakeGdb([stop(0x100, 0, 0x8000, 1),          # a region, allocated by debugserver
                       stop(0x200, 0x9000000, 0x4000, 1),  # a region at the app's address
                       stop(0x300, sig="0b"),             # a signal of the app's own
                       stop(0x400),                       # a brk of its own: its SIGTRAP goes back
                       stop(0x500, x16=0)], code)         # detach
        self.assertEqual(jit.serve(gdb, jit.UNIVERSAL_JS), "detached")
        sent = gdb.sent
        self.assertIn("_M8000,rx", sent)
        self.assertIn("M7000000000,1:69", sent)
        self.assertIn("M7000004000,1:69", sent)                   # one byte in each 16 KB page
        self.assertIn("P0=%s;thread:1a;" % jit.le_hex(0x7000000000), sent)
        self.assertIn("M9000000,1:69", sent)
        self.assertIn("vCont;S0b:1a", sent)
        self.assertIn("vCont;S05:1a", sent)
        self.assertNotIn("P20=%s;thread:1a;" % jit.le_hex(0x404), sent)
        self.assertIn("P20=%s;thread:1a;" % jit.le_hex(0x504), sent)

    def test_served_on_its_own_thread(self):
        # JIT's task ends once the app runs: its requests are answered on a thread of its own, on a tunnel of its
        # own, that ends with the app's detach (the silent audio with it).
        closed = []
        conn = type("C", (), {"close": lambda self: closed.append("conn")})()
        own = type("Own", (), {"close": lambda self: closed.append("own")})()
        gdb = FakeGdb([stop(0x100, 0, 0x4000, 1), stop(0x200, x16=0)], {0x100: BRK(0xF00D), 0x200: BRK(0xF00D)})
        t = threading.Thread(target=jit._serve_on, args=(own, conn, "App", lambda: jit._served(gdb, jit.UNIVERSAL_JS)))
        with jit._serving_lock:
            jit._serving.append(t)
        t.start()
        t.join(5)
        self.assertEqual(jit.serving(), [])
        self.assertEqual((gdb.sent[-1], closed), ("D", ["conn", "own"]))
        self.assertEqual(awake._holders, 0, "the silent audio is let go")
        # A tunnel that goes ends the serving quietly, its connections closed.
        broken = FakeGdb([], {})
        jit._serve_on(own, conn, "App", lambda: jit._served(broken, jit.UNIVERSAL_JS))
        self.assertEqual(closed, ["conn", "own", "conn", "own"])

    def test_the_app_quits(self):
        self.assertEqual(jit.serve(FakeGdb(["W00"], {}), jit.UNIVERSAL_JS), "ended")
        # A signal passed back whose reply is the app's end.
        self.assertEqual(jit.serve(FakeGdb([stop(0x300, sig="0b"), "X09"], {0x300: 0xD503201F}),
                                   jit.UNIVERSAL_JS), "ended")

    def test_legacy_one_region(self):
        gdb = FakeGdb([stop(0x100, 0x5000000, 0x4000)], {0x100: BRK(0x69)})
        self.assertEqual(jit.serve(gdb, jit.LEGACY_JS), "detached")
        self.assertIn("M5000000,1:69", gdb.sent)

    def test_a_legacy_app_under_universal(self):
        # LiveContainer is served with universal.js; a legacy app inside asks with brk #0x69 (as legacy.js
        # answers it, then lets go). 1.3.2 sent its SIGTRAP back: the app crashed.
        gdb = FakeGdb([stop(0x100, 0x5000000, 0x8000)], {0x100: BRK(0x69)})
        self.assertEqual(jit.serve(gdb, jit.UNIVERSAL_JS), "detached")
        self.assertIn("M5004000,1:69", gdb.sent)
        self.assertNotIn("vCont;S05:1a", gdb.sent)
        # After a universal request, a legacy one is answered and the app goes on.
        gdb = FakeGdb([stop(0x100, 0, 0x4000, 1), stop(0x200, 0x6000000, 0x4000), stop(0x300, x16=0)],
                      {0x100: BRK(0xF00D), 0x200: BRK(0x69), 0x300: BRK(0xF00D)})
        self.assertEqual(jit.serve(gdb, jit.UNIVERSAL_JS), "detached")
        self.assertIn("M6000000,1:69", gdb.sent)
        self.assertEqual(gdb.stops, [])

    def test_a_universal_app_under_legacy(self):
        # ARMSX2 is legacy.js's in StikDebug's list but asks with brk #0xf00d: answered, not sent back.
        gdb = FakeGdb([stop(0x100, 0, 0x4000, 1), stop(0x200, 0x5000000, 0x4000)],
                      {0x100: BRK(0xF00D), 0x200: BRK(0x69)})
        self.assertEqual(jit.serve(gdb, jit.LEGACY_JS), "detached")
        self.assertIn("_M4000,rx", gdb.sent)
        self.assertNotIn("vCont;S05:1a", gdb.sent)

    def test_macios_three_regions(self):
        code = {0x100: BRK(0x69), 0x200: BRK(0x69), 0x300: BRK(0x69)}
        gdb = FakeGdb([stop(a, 0x5000000 + a * 0x10000, 0x4000) for a in (0x100, 0x200, 0x300)], code)
        self.assertEqual(jit.serve(gdb, jit.MACIOS_JS), "detached")
        self.assertEqual(gdb.stops, [])

    def test_geode_copies_and_lets_go(self):
        code = {0x100: BRK(0x69), 0x200: BRK(0x70), 0x300: BRK(0x68), 0x400: BRK(0x71)}
        gdb = FakeGdb([stop(0x100, 0x5000000, 0), stop(0x200, 0x7000, 0x9000, x2=8), stop(0x300),
                       stop(0x400)], code)
        self.assertEqual(jit.serve(gdb, jit.GEODE_JS), "detached")
        self.assertIn("M500c000,1:69", gdb.sent)                  # 64 KB when Geode gives no size
        self.assertIn("m9000,8", gdb.sent)
        self.assertEqual(gdb.stops, [])
        # Geode's own requests are only Geode's: elsewhere their SIGTRAP goes back.
        gdb = FakeGdb([stop(0x200, 0x7000, 0x9000, x2=8), stop(0x100, 0x5000000, 0x4000)], code)
        self.assertEqual(jit.serve(gdb, jit.LEGACY_JS), "detached")
        self.assertIn("vCont;S05:1a", gdb.sent)
        self.assertNotIn("m9000,8", gdb.sent)


class Scripts(unittest.TestCase):
    """Imported scripts, run in JavaScriptCore as StikDebug runs them (where
    this machine has it: libjavascriptcoregtk)."""

    def setUp(self):
        from baristore.device import jsjit
        if not jsjit.usable():
            self.skipTest("no JavaScriptCore here")
        self.jsjit = jsjit

    def test_stikdebugs_functions(self):
        # As universal.js does: attach, wait for the request, read its registers, make the region, let go.
        source = """
        const le = (h) => BigInt("0x" + h.match(/../g).reverse().join(""));
        log(`attach = ${send_command(`vAttach;${get_pid().toString(16)}`)}`);
        let r = send_command("c");
        let x0 = le(/00:([0-9a-f]{16});/.exec(r)[1]), x1 = le(/01:([0-9a-f]{16});/.exec(r)[1]);
        if (prepare_memory_region(x0, x1) !== "OK") throw "not OK";
        if (hasTXM() !== true || resume_app() !== "OK") throw "wrong answers";
        send_command(`P20=${"0".repeat(16)};thread:1a;`);
        send_command("D");
        """
        gdb = FakeGdb([stop(0x100, 0x7000000000, 0x8000, 1)], {})
        self.assertEqual(self.jsjit.run(gdb, 0x1234, source, "test", True), "detached")
        self.assertEqual(gdb.sent[0], "vAttach;1234")
        self.assertIn("M7000000000,1:69", gdb.sent)
        self.assertIn("M7000004000,1:69", gdb.sent)
        self.assertEqual(gdb.sent[-1], "D", "detached by the script, not again")
        self.assertEqual(gdb.sent.count("D"), 1)

    def test_the_app_ends_and_a_script_that_runs_on(self):
        # The app quits; a script that goes on asking (and catches what it is told) is stopped.
        source = 'while (true) { try { send_command("c"); } catch (e) {} }'
        gdb = FakeGdb(["W00"], {})
        self.assertEqual(self.jsjit.run(gdb, 1, source, "loop", True), "ended")
        self.assertEqual(gdb.sent, ["c"])

    def test_an_error_lets_go(self):
        gdb = FakeGdb([], {})
        self.assertEqual(self.jsjit.run(gdb, 1, "send_command(", "broken", False), "detached")
        self.assertEqual(gdb.sent, ["D"], "an app left attached is let go")


def own_home(test):
    """A home of the test's own, for what it keeps."""
    import tempfile
    old = os.environ.get("BARISTORE_HOME")
    os.environ["BARISTORE_HOME"] = tempfile.mkdtemp(prefix="baristore-test-home-")

    def back():
        if old is None:
            os.environ.pop("BARISTORE_HOME", None)
        else:
            os.environ["BARISTORE_HOME"] = old
    test.addCleanup(back)


class KeptScripts(unittest.TestCase):
    """Options › JIT scripts: imported scripts kept by name."""

    def test_kept_by_name(self):
        from baristore.device import jsjit
        own_home(self)
        sid = jsjit.add("My Emu/../x.js", "log(1)")
        self.assertEqual(sid, "js:x")
        self.assertEqual(jsjit.add("Ünïcode Emu.JS", "log(2)"), "js:Ünïcode Emu")
        self.assertEqual([s["id"] for s in jsjit.listed()], ["js:x", "js:Ünïcode Emu"])
        self.assertEqual(jsjit.source("js:x"), "log(1)")
        self.assertIsNone(jsjit.source("js:../x"))
        self.assertTrue(jit.known("js:x") and jit.known("legacy") and not jit.known("js:y"))
        self.assertEqual(jit.choose("Delta", "x.delta", [], None, "js:x"), "js:x")
        with self.assertRaises(ValueError):
            jsjit.add("empty.js", "  ")
        jsjit.remove("js:x")
        self.assertIsNone(jsjit.source("js:x"))


class FakeAfc:
    """LiveContainer's container as house_arrest serves it: {path: bytes}."""

    def __init__(self, files):
        self.files, self.reads = files, []

    def read_dir(self, path):
        from baristore.device import services
        names = {p[len(path) + 1:].split("/")[0] for p in self.files if p.startswith(path + "/")}
        if not names:
            raise services.ServiceError("AFC error 8")
        return sorted(names)

    def read_file(self, path, most):
        from baristore.device import services
        self.reads.append(path)
        if path not in self.files:
            raise services.ServiceError("AFC error 8")
        return self.files[path]

    def mkdir(self, path):
        self.files.setdefault(path + "/.", b"")

    def write_file(self, path, f, total):
        from baristore.device import services
        if not any(p.startswith(path.rsplit("/", 1)[0] + "/") for p in self.files):
            raise services.ServiceError("AFC error 8")
        self.files[path] = f.read()
        assert len(self.files[path]) == total


def lc_app(folder, info, lc=None, icon=None, own=()):
    import plistlib
    base = "/Documents/Applications/" + folder
    files = {base + "/Info.plist": plistlib.dumps(info)}
    if lc is not None:
        files[base + "/LCAppInfo.plist"] = plistlib.dumps(lc)
    if icon is not None:
        files[base + "/LCAppIconLight.png"] = icon
    for name, data in own:
        files[base + "/" + name] = data
    return files


def png_head(width, cgbi=False):
    """A PNG's start, as far as its size: Apple's "CgBI" variant with `cgbi`."""
    import struct
    from baristore import png
    return png.SIGNATURE + (png.chunk(b"CgBI", b"\x50\x00\x20\x06") if cgbi else b"") \
        + png.chunk(b"IHDR", struct.pack(">IIBBBBB", width, width, 8, 6, 0, 0, 0))


class InLiveContainer(unittest.TestCase):
    """Apps › In LiveContainer (lcapps.py)."""

    def setUp(self):
        from baristore import lcapps
        own_home(self)
        self.lcapps = lcapps
        self.files = {}
        self.own_icon = png_head(180, cgbi=True)
        self.files.update(lc_app("A1B2.app", {"CFBundleIdentifier": "com.example.emu", "CFBundleName": "Emu",
                                              "CFBundleShortVersionString": "1.2",
                                              "CFBundleIcons": {"CFBundlePrimaryIcon": {"CFBundleIconFiles": ["AppIcon60x60"]}}},
                                 {"isJITNeeded": True, "jitLaunchScriptJs": base64.b64encode(b"log(1)").decode()},
                                 b"\x89PNG emu", [("AppIcon60x60@2x.png", png_head(120)),
                                                  ("AppIcon60x60@3x.png", self.own_icon), ("Default.png", png_head(640))]))
        # As LiveContainer keeps an app whose identifier it changed: its own one is LCOrignalBundleIdentifier.
        self.files.update(lc_app("C3D4.app", {"CFBundleIdentifier": "com.kdt.livecontainer.renamed",
                                              "CFBundleDisplayName": "Reader", "CFBundleVersion": "7"},
                                 {"doUseLCBundleId": True, "LCOrignalBundleIdentifier": "app.reader.Reader"},
                                 b"\x89PNG reader"))
        self.files.update(lc_app("E5F6.app", {"CFBundleIdentifier": "com.example.hidden"}, {"isHidden": True}))
        self.files.update(lc_app("G7H8.app", {"CFBundleIdentifier": "com.example.locked"}, {"isLocked": True}))
        self.files["/Documents/Applications/notes.txt"] = b"x"

    def test_read_as_livecontainer_lists_them(self):
        apps = self.lcapps.read(FakeAfc(self.files))
        self.assertEqual([(a["bundle_id"], a["name"], a["version"], a["jit"], a["lc_script"]) for a in apps],
                         [("com.example.emu", "Emu", "1.2", True, True), ("app.reader.Reader", "Reader", "7", False, False)])
        self.assertTrue(apps[0]["icon"].startswith("lc:com.example.emu.icon.png#"))
        self.assertEqual(self.lcapps.icon(apps[0]["icon"]), self.own_icon, "the app's own widest icon")
        self.assertEqual(self.lcapps.icon(apps[1]["icon"]), b"\x89PNG reader", "none of its own: LiveContainer's")
        self.assertIsNone(self.lcapps.icon("lc:../state.json#0"))
        self.assertEqual(self.lcapps.read(FakeAfc({})), [], "no Applications folder: no apps")

    def test_an_icon_is_read_again_only_for_a_new_version(self):
        before = self.lcapps.read(FakeAfc(self.files))
        own = "/Documents/Applications/A1B2.app/AppIcon60x60@3x.png"
        afc = FakeAfc(self.files)
        self.lcapps.read(afc, before)
        self.assertNotIn(own, afc.reads)
        before[0]["version"] = "1.1"
        afc = FakeAfc(self.files)
        self.lcapps.read(afc, before)
        self.assertIn(own, afc.reads)
        # 1.4.0-alpha.4 kept LiveContainer's own picture under another name: read again.
        before = [dict(a, icon=self.lcapps._keep_icon("x", b"\x89PNG old").replace("x.icon.png", "com.example.emu.png"))
                  for a in self.lcapps.read(FakeAfc(self.files))]
        afc = FakeAfc(self.files)
        self.lcapps.read(afc, before)
        self.assertIn(own, afc.reads)

    def test_found_with_its_script(self):
        found = self.lcapps.find(FakeAfc(self.files), "COM.example.EMU")
        self.assertEqual((found[0]["folder"], found[1]), ("A1B2.app", "log(1)"))
        self.assertEqual(self.lcapps.find(FakeAfc(self.files), "app.reader.Reader")[1], "")
        self.assertIsNone(self.lcapps.find(FakeAfc(self.files), "com.example.hidden"))
        self.assertIsNone(self.lcapps.find(FakeAfc(self.files), "com.example.none"))
        # A folder known from the last read is looked at first; one that no longer holds the app is passed over.
        before = [{"folder": "C3D4.app", "bundle_id": "com.example.emu"}]
        self.assertEqual(self.lcapps.find(FakeAfc(self.files), "com.example.emu", before)[0]["folder"], "A1B2.app")

    def test_a_never_run_app_gets_its_container(self):
        import plistlib
        afc = FakeAfc(self.files)
        self.lcapps.give_container(afc, "A1B2.app", "com.example.emu")
        lc = plistlib.loads(self.files["/Documents/Applications/A1B2.app/LCAppInfo.plist"])
        name = lc["LCDataUUID"]
        self.assertEqual(lc["LCContainers"], [{"folderName": name, "name": name}])
        self.assertTrue(lc["isJITNeeded"], "the rest kept")
        info = plistlib.loads(self.files["/Documents/Data/Application/%s/LCContainerInfo.plist" % name])
        self.assertEqual((info["appIdentifier"], info["name"]), ("com.example.emu", name))
        self.assertIn(info["keychainGroupId"], range(128))
        # One that has its container is left as it is.
        before = dict(self.files)
        self.lcapps.give_container(afc, "A1B2.app", "com.example.emu")
        self.assertEqual(self.files, before)
        # Containers but no default one: the first is the default.
        self.files["/Documents/Applications/C3D4.app/LCAppInfo.plist"] = plistlib.dumps(
            {"LCContainers": [{"folderName": "F1", "name": "Mine"}, {"folderName": "F2", "name": "F2"}]})
        self.lcapps.give_container(afc, "C3D4.app", "app.reader.Reader")
        lc = plistlib.loads(self.files["/Documents/Applications/C3D4.app/LCAppInfo.plist"])
        self.assertEqual((lc["LCDataUUID"], len(lc["LCContainers"])), ("F1", 2))

    def test_kept_and_icons_pruned(self):
        apps = self.lcapps.read(FakeAfc(self.files))
        self.lcapps.save("com.kdt.livecontainer", apps)
        self.assertEqual(self.lcapps.saved()["com.kdt.livecontainer"]["apps"], apps)
        self.lcapps.save("com.kdt.livecontainer", apps[1:])
        self.assertIsNone(self.lcapps.icon(apps[0]["icon"]), "the icon of an app LiveContainer no longer has goes")

    def test_updates_from_the_sources(self):
        self.assertTrue(self.lcapps.newer("1.10", "1.9") and not self.lcapps.newer("1.2", "1.2.0")
                        and not self.lcapps.newer("nightly", "1.0"))
        apps = self.lcapps.read(FakeAfc(self.files))
        catalog = [{"key": "emu", "bundle_id": "com.example.EMU", "versions": [
            {"version": "2.0b1", "channel": "beta"}, {"version": "1.4", "channel": ""},
            {"version": "1.3", "channel": ""}, {"version": "1.1", "channel": ""}]},
            {"key": "reader", "bundle_id": "app.reader.Reader", "versions": [{"version": "6", "channel": ""}]}]
        d = self.lcapps.with_updates({"com.kdt.livecontainer": {"apps": apps, "at": 1}}, catalog)["com.kdt.livecontainer"]
        self.assertEqual(d["apps"][0]["update"], {"key": "emu", "version": 1, "to": "1.4"})
        self.assertIsNone(d["apps"][1]["update"])
        self.assertIsNone(self.lcapps.with_updates(None, catalog))


class Requests(unittest.TestCase):
    def test_found_in_code_at_instruction_boundaries(self):
        from baristore.sign import codesign
        found = set()
        codesign.jit_requests(b"\0\xa0\x01\x3e\xd4\0\0\0" + b"\x1f\x20\x03\xd5", found)
        self.assertEqual(found, set(), "not on a 4-byte boundary")
        codesign.jit_requests(b"\x1f\x20\x03\xd5" * 3 + b"\x20\x0d\x20\xd4", found)
        self.assertEqual(found, {"legacy"})
        codesign.jit_requests(b"\0\0\xa0\x01\x3e\xd4\0\0\xa0\x01\x3e\xd4", found)
        self.assertEqual(found, {"legacy", "universal"})
        self.assertEqual(int.from_bytes(codesign.JIT_REQUESTS[0][0], "little"), BRK(0xF00D))
        self.assertEqual(int.from_bytes(codesign.JIT_REQUESTS[1][0], "little"), BRK(0x69))


class DiskImage(unittest.TestCase):
    def test_kept_only_whole(self):
        """The image's files are kept only as the manifest signs them; a damaged one, or one of a newer image than
        the manifest kept, is downloaded again."""
        import hashlib
        from baristore import http, state

        def image(version):
            payloads = {"%s.%d" % (key[-4:], version): b"%s %d" % (key.encode(), version) for key in jit.PAYLOADS}
            return dict(payloads, **{jit.MANIFEST: plistlib.dumps({"BuildIdentities": [{
                "Info": {"Variant": "Developer Disk Image Cryptex"},
                "Manifest": {key: {"Info": {"Path": n.split(".")[0]}, "Digest": hashlib.sha384(d).digest()}
                             for key, (n, d) in zip(jit.PAYLOADS, payloads.items())}}]})})
        served, asked = {}, []

        def serve(version):
            served.clear()
            served.update({n.split(".")[0] if n != jit.MANIFEST else n: d for n, d in image(version).items()})

        class Client:
            def get(self, url, timeout=None):
                name = url.rsplit("/", 1)[1]
                asked.append(name)
                if served[name] is None:
                    raise http.HttpError("the answer broke off")
                return type("R", (), {"ok": True, "read": lambda self: served[name]})()

        def forget():
            state.remove_tree(state.path("ddi"))
        forget()
        self.addCleanup(forget)
        serve(1)
        self.assertFalse(jit.ddi_kept())
        payloads = jit.ddi_files(Client(), lambda m: None)[1]
        self.assertEqual(payloads, [b"%s 1" % k.encode() for k in jit.PAYLOADS])
        self.assertTrue(jit.ddi_kept())
        asked.clear()
        jit.ddi_files(Client(), lambda m: None)
        self.assertEqual(asked, [], "downloaded once")
        # One cut short by an older BariStore, while a newer image is out.
        name = [n for n in served if n != jit.MANIFEST][0]
        with open(os.path.join(state.path("ddi"), name), "wb") as f:
            f.write(b"Cry")
        self.assertFalse(jit.ddi_kept())
        serve(2)
        self.assertEqual(jit.ddi_files(Client(), lambda m: None)[1], [b"%s 2" % k.encode() for k in jit.PAYLOADS])
        self.assertTrue(jit.ddi_kept())
        # A manifest cut short is no manifest; files that never match are said so.
        with open(os.path.join(state.path("ddi"), jit.MANIFEST), "wb") as f:
            f.write(served[jit.MANIFEST][:300])
        self.assertFalse(jit.ddi_kept())
        served[name] = b"other"
        with self.assertRaisesRegex(jit.JitError, "do not match"):
            state.remove_tree(state.path("ddi"))
            jit.ddi_files(Client(), lambda m: None)


class Awake(unittest.TestCase):
    def test_holds_overlap(self):
        # No Objective-C runtime here: nothing plays, but the holds are counted all the same.
        first, second = awake.hold(), awake.hold()
        self.assertEqual(awake._holders, 2)
        first()
        first()
        self.assertEqual(awake._holders, 1)
        second()
        self.assertEqual(awake._holders, 0)


def psk_server_context():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers("PSK-AES256-CBC-SHA384:PSK-AES128-CBC-SHA")
    return ctx


class TlsPsk(unittest.TestCase):
    @unittest.skipUnless(subprocess.run(["which", "openssl"], capture_output=True).returncode == 0, "no openssl")
    def test_against_openssl_both_suites(self):
        psk = os.urandom(32)
        for cipher in ("PSK-AES256-CBC-SHA384", "PSK-AES128-CBC-SHA"):
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            with subprocess.Popen(["openssl", "s_server", "-accept", "127.0.0.1:%d" % port, "-nocert",
                                   "-psk", psk.hex(), "-cipher", cipher, "-tls1_2", "-quiet", "-naccept", "1"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as server:
                try:
                    for _ in range(50):
                        try:
                            sock = socket.create_connection(("127.0.0.1", port), timeout=5)
                            break
                        except OSError:
                            time.sleep(0.1)
                    with sock:
                        reader, writer = tls_psk.connect(sock, psk)
                        writer.write(b"x" * 40000 + b"\n")
                        got = b""
                        while len(got) < 40001:
                            got += server.stdout.read1(65536)
                        self.assertEqual(got, b"x" * 40000 + b"\n")
                        server.stdin.write(b"hello back\n")
                        server.stdin.flush()
                        self.assertEqual(reader.read(), b"hello back\n")
                finally:
                    server.kill()

    def test_wrong_key_fails(self):
        a, b = socket.socketpair()
        ctx = psk_server_context()
        ctx.set_psk_server_callback(lambda identity: bytes(32))

        def serve():
            try:
                ctx.wrap_socket(b, server_side=True).recv(10)
            except (ssl.SSLError, OSError):
                pass

        threading.Thread(target=serve, daemon=True).start()
        with self.assertRaises(tls_psk.TlsError):
            tls_psk.connect(a, os.urandom(32))
        a.close()
        b.close()


RSD_PORT = 58783


class MockDevice(threading.Thread):
    """The device's RemotePairing service, as far as the tunnel's first packet."""

    def __init__(self, known_host_public):
        super().__init__(daemon=True)
        self.known = known_host_public
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.first_packet = None
        self.verified = False
        self.error = None

    def send(self, sock, message, seq):
        body = json.dumps({"message": message, "originatedBy": "device", "sequenceNumber": seq}).encode()
        sock.sendall(b"RPPairing" + len(body).to_bytes(2, "big") + body)

    def recv(self, sock):
        head = rppairing.read_exact(sock, 11)
        assert head[:9] == b"RPPairing"
        return json.loads(rppairing.read_exact(sock, int.from_bytes(head[9:], "big")))["message"]

    def pairing_data(self, sock, entries, seq):
        self.send(sock, {"plain": {"_0": {"event": {"_0": {"pairingData": {"_0": {
            "data": base64.b64encode(tlv8.encode(entries)).decode(), "kind": "verifyManualPairing"}}}}}}}, seq)

    def run(self):
        try:
            self.serve()
        except Exception as e:      # the test reports it
            self.error = e

    def serve(self):
        conn, _ = self.listener.accept()
        self.listener.close()
        hello = self.recv(conn)["plain"]["_0"]["request"]["_0"]["handshake"]["_0"]
        assert hello["wireProtocolVersion"] == rppairing.WIRE_VERSION and hello["hostOptions"]["attemptPairVerify"]
        self.send(conn, {"plain": {"_0": {"response": {"_1": {"handshake": {"_0": {
            "peerDeviceInfo": {"name": "Mock device"}}}}}}}}, 0)
        m1 = tlv8.decode(base64.b64decode(self.recv(conn)["plain"]["_0"]["event"]["_0"]["pairingData"]["_0"]["data"]))
        private, public = crypto.x25519_pair()
        shared = crypto.x25519_shared(private, m1[tlv8.PUBLIC_KEY])
        self.pairing_data(conn, [(tlv8.STATE, b"\x02"), (tlv8.PUBLIC_KEY, public)], 1)
        m3 = tlv8.decode(base64.b64decode(self.recv(conn)["plain"]["_0"]["event"]["_0"]["pairingData"]["_0"]["data"]))
        key = crypto.hkdf_sha512(shared, b"Pair-Verify-Encrypt-Salt", b"Pair-Verify-Encrypt-Info")
        inner = tlv8.decode(crypto.chacha_open(key, b"\0\0\0\0PV-Msg03", m3[tlv8.ENCRYPTED_DATA]))
        if not mock_pairing_device.ed25519_verify(self.known, inner[tlv8.SIGNATURE],
                                     m1[tlv8.PUBLIC_KEY] + inner[tlv8.IDENTIFIER] + public):
            self.pairing_data(conn, [(tlv8.STATE, b"\x04"), (tlv8.ERROR, b"\x02")], 2)
            self.recv(conn)         # pairVerifyFailed
            conn.close()
            return
        self.verified = True
        self.pairing_data(conn, [(tlv8.STATE, b"\x04")], 2)
        client = crypto.hkdf_sha512(shared, b"\0" * 64, b"ClientEncrypt-main")
        server = crypto.hkdf_sha512(shared, b"\0" * 64, b"ServerEncrypt-main")
        sealed = base64.b64decode(self.recv(conn)["streamEncrypted"]["_0"])
        nonce = bytes(12)
        request = json.loads(crypto.chacha_open(client, nonce, sealed))["request"]["_0"]["createListener"]
        assert base64.b64decode(request["key"]) == shared and request["transportProtocolType"] == "tcp"
        tunnel = socket.create_server(("127.0.0.1", 0))
        answer = {"response": {"_1": {"createListener": {"port": tunnel.getsockname()[1]}}}}
        self.send(conn, {"streamEncrypted": {"_0": base64.b64encode(
            crypto.chacha_seal(server, nonce, json.dumps(answer).encode())).decode()}}, 3)
        raw, _ = tunnel.accept()
        tunnel.close()
        ctx = psk_server_context()
        ctx.set_psk_server_callback(lambda identity: shared)
        tls = ctx.wrap_socket(raw, server_side=True)
        got = b""
        while len(got) < 10 or len(got) < 10 + int.from_bytes(got[8:10], "big"):
            got += tls.recv(4096)
        assert got[:8] == b"CDTunnel"
        asked = json.loads(got[10:10 + int.from_bytes(got[8:10], "big")])
        assert asked["type"] == "clientHandshakeRequest"
        reply = json.dumps({"clientParameters": {"address": "fd00::2", "mtu": 1280}, "serverAddress": "fd00::1",
                            "serverRSDPort": RSD_PORT, "type": "serverHandshakeResponse"}).encode()
        tls.sendall(b"CDTunnel" + len(reply).to_bytes(2, "big") + reply)
        packet = b""
        while len(packet) < 40 or len(packet) < 40 + int.from_bytes(packet[4:6], "big"):
            packet += tls.recv(4096)
        self.first_packet = packet
        time.sleep(0.5)
        tls.close()
        conn.close()


def handshake_server(reply):
    """A listener that answers one handshake per connection with `reply`
    (the message it got, for an echo): its port."""
    listener = socket.create_server(("127.0.0.1", 0))

    def run():
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            try:
                head = rppairing.read_exact(conn, 11)
                body = rppairing.read_exact(conn, int.from_bytes(head[9:], "big"))
                conn.sendall(head + body if reply is None else rppairing.frame(reply))
            except (OSError, rppairing.VerifyError):
                pass                 # a connection only opened (the sweep's)
            finally:
                conn.close()

    threading.Thread(target=run, daemon=True).start()
    return listener


DEVICE_REPLY = {"message": {"plain": {"_0": {"response": {"_1": {"handshake": {"_0": {
    "peerDeviceInfo": {"name": "Mock device"}}}}}}}}, "originatedBy": "device", "sequenceNumber": 0}


class Finding(unittest.TestCase):
    """Where the RemotePairing service answers (1.3.2: a socket that read its
    own handshake, come back through LocalDevVPN, was taken for it; a sweep
    that gave up after 90 s and missed it)."""

    def setUp(self):
        real = session.LOOPBACK
        session.LOOPBACK = "127.0.0.1"
        self.addCleanup(lambda: setattr(session, "LOOPBACK", real))

    def test_knock_wants_the_device_answer(self):
        device, echo = handshake_server(DEVICE_REPLY), handshake_server(None)
        self.addCleanup(helpers.stop, device)
        self.addCleanup(helpers.stop, echo)
        self.assertEqual(session.knock("127.0.0.1", device.getsockname()[1], 3), session.ANSWERED)
        self.assertEqual(session.knock("127.0.0.1", echo.getsockname()[1], 3), session.CLOSED)
        closed = socket.create_server(("127.0.0.1", 0))
        port = closed.getsockname()[1]
        closed.close()
        self.assertEqual(session.knock("127.0.0.1", port, 3), session.CLOSED)
        self.assertTrue(rppairing.answers_handshake(DEVICE_REPLY))
        self.assertFalse(rppairing.answers_handshake({"message": {"plain": {"_0": rppairing.handshake()}}}))

    def test_sweep_finds_the_service_among_closed_ports(self):
        device, echo = handshake_server(DEVICE_REPLY), handshake_server(None)
        self.addCleanup(helpers.stop, device)
        self.addCleanup(helpers.stop, echo)
        closed = []
        for _ in range(40):
            c = socket.create_server(("127.0.0.1", 0))
            closed.append(c.getsockname()[1])
            c.close()
        shown = []
        ports = closed[:20] + [echo.getsockname()[1]] + closed[20:] + [device.getsockname()[1]]
        self.assertEqual(session._sweep(ports, lambda pct: None, wait=1.0), device.getsockname()[1])
        self.assertIsNone(session._sweep(closed, shown.append, window=8, rate=100, wait=1.0))
        self.assertTrue(shown and shown == sorted(shown) and shown[-1] == 99)

    def test_sweep_with_nothing_answering_is_no_route(self):
        # A listener whose queue is full drops what comes: as LocalDevVPN off, nothing answers at all.
        full = socket.socket()
        full.bind(("127.0.0.1", 0))
        full.listen(0)
        port = full.getsockname()[1]
        queued = []
        for _ in range(3):
            q = socket.socket()
            q.setblocking(False)
            q.connect_ex(("127.0.0.1", port))
            queued.append(q)
        self.addCleanup(lambda: [x.close() for x in queued + [full]])
        time.sleep(0.2)
        with self.assertRaises(session.NoRoute):
            session._sweep([port], lambda pct: None, wait=0.3)

    def test_off_wifi_only_jit_in_airplane_mode(self):
        # On mobile data the device never answered (1.4.0-alpha.1 tried a
        # refresh there): Wi-Fi is asked first. JIT goes through LocalDevVPN
        # alone in Airplane Mode, where mDNSResponder and the other ports are
        # not searched.
        os.environ.pop("BARISTORE_DEVICE", None)
        knocked, cellular = [], [True]
        real = (session.netinfo.wifi_joined, session.netinfo.cellular_up, session.udp_echo, session.knock,
                session.advertised_ports)
        self.addCleanup(lambda: (setattr(session.netinfo, "wifi_joined", real[0]),
                                 setattr(session.netinfo, "cellular_up", real[1]), setattr(session, "udp_echo", real[2]),
                                 setattr(session, "knock", real[3]), setattr(session, "advertised_ports", real[4]),
                                 session._forget_port()))
        session.netinfo.wifi_joined = lambda: False
        session.netinfo.cellular_up = lambda: cellular[0]
        session.udp_echo = lambda host, data, wait: True
        session.knock = lambda host, port, answer: knocked.append(port) or session.CLOSED
        session.advertised_ports = lambda: self.fail("mDNSResponder asked off Wi-Fi")
        self.assertEqual(session.route(), session.NO_WIFI)
        self.assertEqual(session.route(airplane=True), session.NO_WIFI_JIT)
        cellular[0] = False
        self.assertEqual(session.route(), session.NO_WIFI)
        self.assertIsNone(session.route(airplane=True))
        # Check says Airplane Mode is on: the interfaces are not believed, the loopback VPN still is asked.
        cellular[0] = True
        self.assertIsNone(session.route(airplane=True, force=True))
        session.udp_echo = lambda host, data, wait: False
        saved_tcp, saved_wait = session.tcp_echo, session.VPN_WAIT
        self.addCleanup(lambda: (setattr(session, "tcp_echo", saved_tcp), setattr(session, "VPN_WAIT", saved_wait)))
        session.tcp_echo, session.VPN_WAIT = lambda host, data, wait: False, 0
        self.assertEqual(session.route(airplane=True, force=True), session.NO_VPN)
        session.udp_echo = lambda host, data, wait: True
        cellular[0] = False
        session._save_port(50321)
        with self.assertRaises(session.NoRoute) as e:
            session._Search()._find()
        self.assertEqual((str(e.exception), knocked), (session.OFF_WIFI, [50321, session.PAIRING_PORT]))

    def test_no_loopback_is_logged_once_until_it_answers(self):
        os.environ.pop("BARISTORE_DEVICE", None)
        said, echo = [], [False]
        real = (session.netinfo.wifi_joined, session.udp_echo, session.tcp_echo, session.VPN_WAIT, session.log)
        self.addCleanup(lambda: (setattr(session.netinfo, "wifi_joined", real[0]), setattr(session, "udp_echo", real[1]),
                                 setattr(session, "tcp_echo", real[2]), setattr(session, "VPN_WAIT", real[3]),
                                 setattr(session, "log", real[4]), session._said.clear()))
        session.netinfo.wifi_joined = lambda: True
        session.udp_echo = session.tcp_echo = lambda host, data, wait: echo[0]
        session.VPN_WAIT, session.log = 0, said.append
        session._said.clear()
        for _ in range(3):
            self.assertEqual(session.route(), session.NO_VPN)
        self.assertEqual(len(said), 1)
        echo[0] = True
        self.assertIsNone(session.route())
        echo[0] = False
        self.assertEqual(session.route(), session.NO_VPN)
        self.assertEqual(len(said), 2)

    def test_a_vpn_whose_own_address_is_the_loopback_s(self):
        # Official issue 184: what is sent to 10.7.0.1 stays in the device, whose ports refuse it. Where the device
        # said its port nothing is searched for; else the search's end says it.
        from unittest.mock import patch
        owns, sweeps, said = [True], [], [50001]
        for name, value in (("knock", lambda *a: session.CLOSED), ("advertised_ports", lambda: said),
                            ("_sweep", lambda *a: sweeps.append(1))):
            p = patch.object(session, name, value)
            p.start()
            self.addCleanup(p.stop)
        with patch.object(session.netinfo, "wifi_joined", lambda: True), \
                patch.object(session.netinfo, "owns", lambda addr: owns[0]):
            for own, ports, searched, words in ((True, [50001], 0, session.OWN_ADDRESS),
                                                (True, [], 1, session.OWN_ADDRESS),
                                                (False, [50001], 1, session.NOT_FOUND)):
                owns[0], said = own, ports
                sweeps.clear()
                with self.assertRaises(session.OpenError) as e:
                    session._Search()._find()
                self.assertEqual((str(e.exception), len(sweeps)), (words, searched))
        for addr, own in (("10.7.0.1", True), ("10.7.1.1", False)):
            snap = ([{"name": "utun4", "flags": ["UP"], "inet": [{"addr": addr}], "inet6": []}], None)
            with patch.object(session.netinfo, "_snapshot", lambda: snap):
                self.assertEqual(session.netinfo.owns("10.7.0.1"), own)

    def test_a_remote_endpoint(self):
        """Official issue 179: another address than the loopback VPN's, which is then not asked; the port given,
        kept or said by mDNS, and no search through another machine's ports."""
        from unittest.mock import patch
        for text, want in ((" 100.64.0.5 ", ("100.64.0.5", None)), ("nas.local:50000", ("nas.local", 50000))):
            self.assertEqual(session.remote_address(text), want)
        for text in ("", "300.1.1.1", "1.2.3", "a b", "host:0", "host:70000", "http://host", "::1", "-a"):
            with self.assertRaises(ValueError):
                session.remote_address(text)
        os.environ.pop("BARISTORE_DEVICE", None)
        device = handshake_server(DEVICE_REPLY)
        self.addCleanup(helpers.stop, device)
        port = device.getsockname()[1]
        closed = socket.create_server(("127.0.0.1", 0))
        refused = closed.getsockname()[1]
        closed.close()
        self.addCleanup(session.state.save_settings, {"endpoint": ""})
        self.addCleanup(session._forget_port)
        use = lambda text: session.state.save_settings({"endpoint": text})
        never = lambda *a, **k: self.fail("asked with a remote endpoint")
        with patch.object(session, "udp_echo", never), patch.object(session, "tcp_echo", never), \
                patch.object(session, "_sweep", never), patch.object(session, "PAIRING_PORT", refused), \
                patch.object(session, "advertised_ports", lambda: [port]), patch.object(session, "VPN_WAIT", 0), \
                patch.object(session.netinfo, "wifi_joined", lambda: True):
            for text in ("127.0.0.1:%d" % port, "localhost"):
                use(text)
                self.assertIsNone(session.route())
                self.assertEqual(session.endpoint(), ("127.0.0.1", port))
            self.assertEqual(session._saved_port(), port)       # mDNS's, kept
            use("127.0.0.1:%d" % refused)
            self.assertIsNone(session.route())                  # a machine is there, the service is not
            with self.assertRaises(session.OpenError) as e:
                session.endpoint()
            self.assertEqual(str(e.exception), session.ENDPOINT_PORT)
            use("no-such-name.invalid")
            # This machine's DNS answers even that (fake-IP): say it does not.
            real_gai = session.socket.getaddrinfo
            def no_name(host, *a, **k):
                if host == "no-such-name.invalid":
                    raise OSError("no such name")
                return real_gai(host, *a, **k)
            with patch.object(session.socket, "getaddrinfo", no_name):
                self.assertEqual(session.route(), session.NO_ENDPOINT)
            with patch.object(session.netinfo, "wifi_joined", lambda: False), \
                    patch.object(session.netinfo, "cellular_up", lambda: False):
                self.assertEqual(session.route(airplane=True), session.NO_WIFI)

    def test_a_loopback_that_hands_back_tcp_alone(self):
        # sing-box's and mihomo's loopback-address hands back TCP and no datagram: the check asks
        # both at once (1.4.0-alpha.4 asked UDP alone and said "not connected").
        self.assertTrue(session.tcp_echo("127.0.0.1", b"BariStore 1", 1.0))
        # Nothing there, simulated locally: the connect is refused without
        # dialing any real unreachable address.
        with mock.patch.object(socket.socket, "connect", side_effect=ConnectionRefusedError):
            self.assertFalse(session.tcp_echo("127.0.0.1", b"BariStore 1", 0.3), "nothing there")
        real = session.LOOPBACK, session.udp_echo, session.tcp_echo
        self.addCleanup(lambda: (setattr(session, "LOOPBACK", real[0]), setattr(session, "udp_echo", real[1]),
                                 setattr(session, "tcp_echo", real[2])))
        session.LOOPBACK = "127.0.0.1"
        session.udp_echo = lambda host, data, wait: False
        self.assertTrue(session.looped(1.0))
        session.tcp_echo = lambda host, data, wait: False
        self.assertFalse(session.looped(0.2))
        session.udp_echo = lambda host, data, wait: True
        self.assertTrue(session.looped(0.2), "every packet reflected, as LocalDevVPN does")

    def test_a_vpn_still_connecting_is_waited_for(self):
        # A Shortcut's Set VPN asks for the connection and goes on (1.4.2): the task asks again for VPN_WAIT seconds.
        os.environ.pop("BARISTORE_DEVICE", None)
        real = session.netinfo.wifi_joined, session.looped, session.VPN_WAIT
        self.addCleanup(lambda: (setattr(session.netinfo, "wifi_joined", real[0]), setattr(session, "looped", real[1]),
                                 setattr(session, "VPN_WAIT", real[2])))
        session.netinfo.wifi_joined = lambda: True
        up = time.monotonic() + 1.0
        session.looped = lambda wait: time.monotonic() >= up
        self.assertIsNone(session.route(), "connected a second later")
        session.looped = lambda wait: False
        session.VPN_WAIT = 0.5
        started = time.monotonic()
        self.assertEqual(session.route(), session.NO_VPN)
        self.assertLess(time.monotonic() - started, 1.5)

    def test_one_search_for_everyone(self):
        os.environ.pop("BARISTORE_DEVICE", None)
        calls, release = [], threading.Event()

        def find(search):
            calls.append(1)
            search.pct = 42
            release.wait(5)
            return "127.0.0.1", 50123

        real = session._Search._find
        session._Search._find = find
        self.addCleanup(lambda: setattr(session._Search, "_find", real))
        got = []
        waiter = threading.Thread(target=lambda: got.append(session.endpoint()))
        waiter.start()
        for _ in range(100):
            if session.searching() is not None:
                break
            time.sleep(0.02)
        self.assertEqual(session.searching(), 42)
        with self.assertRaises(session.Searching) as e:
            session.endpoint(wait=False)
        self.assertEqual(str(e.exception), "Looking for the device's pairing service (42%).")
        shown = []
        second = threading.Thread(target=lambda: got.append(session.endpoint(shown.append)))
        second.start()
        time.sleep(0.4)
        release.set()
        waiter.join(5)
        second.join(5)
        self.assertEqual(got, [("127.0.0.1", 50123)] * 2)
        self.assertEqual((calls, shown), ([1], [42]))
        self.assertIsNone(session.searching())


class Tunnel(unittest.TestCase):
    def setUp(self):
        self.record = identity.PairingRecord(identity.HostIdentity.generate(), identity.Peer(
            "00008140-MOCK", "11111111-2222-3333-4444-555555555555", "Mock device", "iPhone17,1", bytes(16),
            crypto.ed25519_public(os.urandom(32))))

    def device(self, known):
        d = MockDevice(known)
        d.start()
        os.environ["BARISTORE_DEVICE"] = "127.0.0.1:%d" % d.port
        return d

    def tearDown(self):
        os.environ.pop("BARISTORE_DEVICE", None)

    def test_pair_verify_tunnel_and_the_first_packet(self):
        d = self.device(self.record.host.public_key())
        t = session.Tunnel(self.record, session.endpoint())
        try:
            self.assertEqual(t.rsd_port, RSD_PORT)
            threading.Thread(target=lambda: self.try_connect(t), daemon=True).start()
            for _ in range(100):
                if d.first_packet or d.error:
                    break
                time.sleep(0.05)
            self.assertIsNone(d.error)
            p = d.first_packet
            self.assertEqual(p[0] >> 4, 6)                                       # IPv6
            self.assertEqual(p[6], 6)                                            # TCP
            self.assertEqual(socket.inet_ntop(socket.AF_INET6, p[8:24]), "fd00::2")
            self.assertEqual(socket.inet_ntop(socket.AF_INET6, p[24:40]), "fd00::1")
            self.assertEqual(int.from_bytes(p[42:44], "big"), RSD_PORT)
            self.assertEqual(p[53] & 0x12, 0x02)                                # SYN, no ACK
        finally:
            t.close()

    @staticmethod
    def try_connect(t):
        try:
            t.stack.connect(RSD_PORT)
        except Exception:
            pass

    def test_a_remote_endpoint_that_carries_one_port_alone(self):
        from unittest.mock import patch
        self.device(self.record.host.public_key())
        closed = socket.create_server(("127.0.0.1", 0))
        port = closed.getsockname()[1]
        closed.close()
        with patch.object(rppairing.Control, "create_tcp_listener", lambda c: port), \
                self.assertRaises(session.OpenError) as e:
            session.Session(self.record, session.endpoint(), elsewhere=True)
        self.assertEqual(str(e.exception), session.ENDPOINT_TUNNEL)

    def test_a_host_the_device_does_not_know(self):
        d = self.device(crypto.ed25519_public(os.urandom(32)))
        with self.assertRaises(session.NotPaired):
            session.Tunnel(self.record, session.endpoint())
        d.join(5)
        self.assertFalse(d.verified)
        self.assertIsNone(d.error)


class InstallResponse(unittest.TestCase):
    def test_lost_reply_checks_the_build_without_reinstalling(self):
        from unittest.mock import Mock, patch
        from baristore import install
        entry = install.Installed(bundle_id="a", ipa_version="1.0", ipa_build="5")
        app = {"CFBundleIdentifier": "a", "CFBundleVersion": "5", "CFBundleShortVersionString": "1.0",
               "ProfileValidated": True, "Path": "/2"}
        for changes, before, came in (({}, [], True), ({"CFBundleVersion": "4"}, [], False),
                                      ({"ProfileValidated": False}, [], False), ({}, [dict(app, Path="/1")], True),
                                      ({}, [app], False), ({"Path": ""}, [dict(app, Path="/1")], False)):
            self.assertIs(install.landed(entry, before, [dict(app, **changes)]), came, (changes, before))
        with patch.object(services, "install", side_effect=services.InstallUnconfirmed()) as send, \
                patch.object(install, "installed", return_value=[]), patch.object(install, "save_installed") as save:
            for confirm in (None, lambda: False, lambda: True):
                if confirm and confirm():
                    install.install_signed(None, os.path.join(helpers.scratch("lost-reply"), "test.ipa"), entry, Mock(), confirm)
                else:
                    with self.assertRaises(services.InstallUnconfirmed):
                        install.install_signed(None, os.path.join(helpers.scratch("lost-reply"), "test.ipa"), entry, Mock(), confirm)
            save.assert_called_once_with([entry])
            self.assertEqual(send.call_count, 3)

    def test_staged_swap_refused_installed_once_more(self):
        """The staged swap refused is retried once with the same package;
        twice, or any other error, stands (ucoooa, 2026-12-28)."""
        from unittest.mock import Mock, patch
        from baristore import install
        entry = install.Installed(bundle_id="a", name="iPadn")
        refused = services.ServiceError(
            "install failed: APIInternalError %s for app identity: [a.TEAM/x/[system-defined]]"
            % install.STAGED_REFUSED)
        cases = (([refused, None], None, 2), ([refused, refused], refused, 2),
                 ([services.ServiceError("install failed: APIInternalError something else")], "other", 1))
        for effects, raised, calls in cases:
            with patch.object(services, "install", side_effect=effects) as send, \
                    patch.object(install.time, "sleep") as wait, \
                    patch.object(install, "installed", return_value=[]), \
                    patch.object(install, "save_installed"):
                path = os.path.join(helpers.scratch("staged"), "test.ipa")
                if raised is None:
                    install.install_signed(None, path, entry, Mock())
                    wait.assert_called_once_with(install.STAGED_WAIT)
                else:
                    with self.assertRaises(services.ServiceError):
                        install.install_signed(None, path, entry, Mock())
                self.assertEqual(send.call_count, calls, effects)

    def test_geode_starts_game_in_attached_process(self):
        from unittest.mock import Mock, patch
        own = Mock()
        with patch.object(jit, "launch", return_value=42) as launch, patch.object(jit, "Gdb") as gdb:
            for response in ("", "W00", "OK", "E01"):
                gdb.return_value.command.side_effect = ["OK", response]
                with self.assertRaises(jit.JitError):
                    jit.enable(None, lambda: own, "com.geode.launcher.team", "Geode", Mock(), jit.GEODE_JS)
                launch.assert_called_with(own, "com.geode.launcher.team", True,
                                          ("-selected", "com.robtop.geometryjump.app", "-selectedContainer", "GeometryDash"))
            self.assertEqual(own.close.call_count, 4)
            gdb.return_value.command.side_effect = ["OK", "T05thread:1;"]
            with patch.object(jit.threading, "Thread") as thread, patch.object(jit, "_serving", []):
                jit.enable(None, lambda: own, "com.geode.launcher.team", "Geode", Mock(), jit.GEODE_JS)
                thread.return_value.start.assert_called_once()
                gdb.return_value.command.assert_called_with("vAttach;2a")
                self.assertEqual(own.close.call_count, 4)

    def test_progress_is_measured_and_never_rewinds(self):
        from unittest.mock import patch
        events = []
        def upload(remote, stream, total, callback):
            callback(total // 2, total)
            callback(total, total)
        with patch.object(services.Afc, "open") as afc, patch.object(services.ServiceConn, "open") as conn:
            afc.return_value.write_file.side_effect = upload
            conn.return_value.recv.side_effect = [
                {"PercentComplete": 0}, {"Status": "ExtractingPackage", "PercentComplete": 24},
                {"Status": "VerifyingApplication"}, {"PercentComplete": 2}, {"PercentComplete": "unknown"},
                {"Status": "InstallingApplication", "PercentComplete": 55}, {"PercentComplete": 55},
                {"Status": "RegisteringApplication", "PercentComplete": 89}, {"PercentComplete": 100},
                {"Status": "Complete"}]
            services.install(None, __file__, lambda *args: events.append(args))
        self.assertEqual(events[0][0], "Sending")
        self.assertEqual(events[1:], [("Preparing", None), ("Installing", None), ("Extracting", 24),
                                      ("Verifying", 24), ("Installing", 55), ("Registering", 89),
                                      ("Finishing", None)])

    def test_reset_after_upload(self):
        from unittest.mock import patch
        from baristore.device.tcp import TcpError
        with patch.object(services.Afc, "open"), patch.object(services.ServiceConn, "open") as conn:
            service = conn.return_value
            service.recv.side_effect = TcpError("the device reset the connection")
            progress = []
            with self.assertRaisesRegex(services.ServiceError, "confirm"):
                services.install(None, __file__, lambda *args: progress.append(args))
            service.send.assert_called_once()
            self.assertEqual(progress, [("Installing", None)])

    def test_the_package_stays_while_ios_may_read_it(self):
        """A lost answer leaves it in the staging folder, which used to be emptied under iOS's hands; the next install
        empties it, of what an earlier run left too, and of nothing that is not BariStore's."""
        from unittest.mock import patch
        from baristore.device.tcp import TcpError
        folder = {"baristore-old.ipa", "other.ipa"}
        with patch.object(services.Afc, "open") as afc, patch.object(services.ServiceConn, "open") as conn:
            afc.return_value.read_dir.side_effect = lambda path: sorted(folder)
            afc.return_value.remove.side_effect = lambda path: folder.remove(path.split("/")[-1])
            afc.return_value.write_file.side_effect = lambda path, *rest: folder.add(path.split("/")[-1])
            conn.return_value.recv.side_effect = TcpError("the device reset the connection")
            with self.assertRaises(services.InstallUnconfirmed):
                services.install(None, __file__, lambda *args: None)
            left = folder - {"other.ipa"}
            self.assertEqual(len(left), 1)
            self.assertNotIn("baristore-old.ipa", folder)
            conn.return_value.recv.side_effect = [{"Status": "Complete"}]
            services.install(None, __file__, lambda *args: None)
            self.assertEqual(folder, {"other.ipa"})


if __name__ == "__main__":
    unittest.main()
