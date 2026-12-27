"""Classic lockdown over Wi-Fi or Personal Hotspot, as iPadn does it: TCP to
the device's own address at 62078 (IPv4-mapped IPv6, no interface binding),
StartSession, TLS with the imported pairing record's host certificate, then
StartService per service. No loopback VPN. JIT's services are not here.

Dialling (ucoooa, 2026-12-25): plain only, on Wi-Fi and Personal
Hotspot alike, dialled twice, each dial waiting 3 s — for the
probe, the session and every service port alike. One layer of
retries only: a session built on a probe's result dials once.
"""

import base64
import hashlib
import os
import plistlib
import socket
import ssl
import struct
import threading
import time

from .. import state
from ..log import line as log
from ..pairing.identity import parse_private_key
from .session import OpenError
from .tcp import TcpError

PORT = 62078
LABEL = "BariStore"
DIAL_TIMEOUT = 3        # seconds a dial waits (ucoooa, 2026-12-24)
REPLY_TIMEOUT = 6       # a lockdown reply; normal answers are instant
TLS_TIMEOUT = 6
HEARTBEAT_FIRST = 3     # seconds for the first Marco/Polo (ucoooa, 2026-12-25)
DIALS = 2               # plain dials per try (ucoooa, 2026-12-25)


class ClassicError(OpenError):
    """Direct connection failed before any service work: safe to
    fall back. `refused`: the device answered and refused the
    pairing (against merely unreachable)."""

    def __init__(self, message, refused=False):
        super().__init__(message)
        self.refused = refused


class SocketConn:
    """A socket with TcpConn's interface (write_all/read_exact/close)."""

    def __init__(self, sock):
        self.sock = sock

    def write_all(self, data, timeout=120):
        self.sock.settimeout(timeout)
        try:
            self.sock.sendall(data)
        except socket.timeout as e:
            raise TimeoutError(str(e)) from e
        except OSError as e:
            raise TcpError(str(e)) from e

    def read_exact(self, n, timeout=60):
        out = bytearray()
        end = time.monotonic() + timeout
        while len(out) < n:
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError("timed out")
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(n - len(out))
            except socket.timeout as e:
                raise TimeoutError(str(e)) from e
            except OSError as e:
                raise TcpError(str(e)) from e
            if not chunk:
                raise TcpError("connection closed")
            out += chunk
        return bytes(out)

    def read_some(self, n, timeout=60):
        """Up to `n` bytes as they come; TimeoutError when none did in
        `timeout` seconds (services.ServiceConn buffers and decides)."""
        self.sock.settimeout(timeout)
        try:
            chunk = self.sock.recv(n)
        except socket.timeout as e:
            raise TimeoutError(str(e)) from e
        except OSError as e:
            raise TcpError(str(e)) from e
        if not chunk:
            raise TcpError("connection closed")
        return chunk

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def _send(conn, value, timeout=REPLY_TIMEOUT):
    body = plistlib.dumps(value, fmt=plistlib.FMT_XML)
    conn.write_all(struct.pack(">I", len(body)) + body, timeout=timeout)


def _recv(conn, timeout=REPLY_TIMEOUT):
    try:
        head = conn.read_exact(4, timeout)
    except (TcpError, TimeoutError) as e:
        raise ClassicError(str(e) or "connection closed") from e
    n = struct.unpack(">I", head)[0]
    if n == 0 or n > 16 << 20:
        raise ClassicError("bad lockdown reply length %d" % n)
    try:
        d = plistlib.loads(conn.read_exact(n, timeout))
    except (TcpError, TimeoutError) as e:
        raise ClassicError(str(e) or "connection closed") from e
    except plistlib.InvalidFileException as e:
        raise ClassicError(str(e)) from e
    if not isinstance(d, dict):
        raise ClassicError("lockdown answered with a non-dictionary")
    if "Error" in d:
        raise ClassicError("lockdown refused: %s" % (d.get("ErrorDescription") or d["Error"]), refused=True)
    return d


def _pem(data, kind):
    if b"-----BEGIN" in data:
        return data
    text = b"".join(data.split())
    try:
        base64.b64decode(text, validate=True)
        body = text
    except ValueError:
        body = base64.b64encode(data)
    lines = [body[i:i + 64] for i in range(0, len(body), 64)]
    return b"-----BEGIN " + kind + b"-----\n" + b"\n".join(lines) + b"\n-----END " + kind + b"-----\n"


def prune_temps():
    """classic-*.tmp files a killed process left behind: the TLS
    context's certificate and key, written once and deleted at once
    in normal use. Anything with that name still here at a start or
    a prune is a leftover, never a live file."""
    try:
        names = os.listdir(state.home())
    except OSError:
        return
    for name in names:
        if name.startswith("classic-") and name.endswith(".tmp"):
            try:
                os.remove(state.path(name))
            except OSError:
                pass


_context_lock = threading.Lock()
_context_kept = {}


def _context(record):
    """The TLS context for a pairing record, made once and kept:
    lockdown and every service share it, so the certificate and key
    are written to temporary files once per record, not once per
    service. As iPadn's idevice does, the device's certificate is
    not verified (ucoooa, 2026-12-24: smooth and fast first)."""
    cert = _pem(record.host_certificate, b"CERTIFICATE")
    root = getattr(record, "root_certificate", b"")
    if root:
        cert += _pem(root, b"CERTIFICATE")
    key = record.host_private_key
    stamp = hashlib.sha256(cert + b"\0" + key).hexdigest()
    with _context_lock:
        kept = _context_kept.get(stamp)
        if kept is not None:
            return kept
        prune_temps()
        try:
            from cryptography.hazmat.primitives import serialization
            loaded = parse_private_key(key)
            key_pem = loaded.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption())
        except Exception as e:
            raise ClassicError("the classic pairing certificate cannot be used (%s)" % e, refused=True) from e
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        paths = []
        try:
            for data in (cert, key_pem):
                p = state.path("classic-" + os.urandom(6).hex() + ".tmp")
                state.write_private(p, data)
                paths.append(p)
            ctx.load_cert_chain(certfile=paths[0], keyfile=paths[1])
        except (ssl.SSLError, OSError, ValueError) as e:
            raise ClassicError("the classic pairing certificate cannot be used (%s)" % e, refused=True) from e
        finally:
            for p in paths:
                try:
                    os.remove(p)
                except OSError:
                    pass
        _context_kept.clear()
        _context_kept[stamp] = ctx
        return ctx


def _connect(host, port, timeout):
    # A raw AF_INET6 socket, as iPadn: create_connection takes a
    # (host, port) pair and would reject the four-part IPv6 address
    # before dialling at all.
    sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(("::ffff:" + host, port, 0, 0))
    except OSError as e:
        sock.close()
        raise ClassicError("direct connection failed (%s)" % e) from e
    return sock


def probe(host, timeout=DIAL_TIMEOUT):
    """Whether lockdownd itself answers QueryType (TCP alone can be
    reset), dialled plain twice. The session that follows a proven
    probe dials once, instead of repeating the dials that failed."""
    for _ in range(DIALS):
        try:
            raw = _connect(host, PORT, timeout)
        except ClassicError:
            continue
        conn = SocketConn(raw)
        try:
            _send(conn, {"Label": LABEL, "Request": "QueryType"}, timeout)
            reply = _recv(conn, timeout)
            if "lockdown" in str(reply.get("Type", "")).lower() \
                    or reply.get("Request") == "QueryType":
                return True
        except Exception:
            pass
        finally:
            conn.close()
    return False


class ClassicSession:
    kind = "classic"

    def __init__(self, record, host):
        """Dialled plain twice, as everywhere."""
        self.record, self.host = record, host
        self.lock = threading.Lock()
        self.closed = False
        self.heartbeat = None
        self.heartbeat_thread = None
        self.heartbeat_generation = 0
        self.conn = None
        error = None
        for _ in range(DIALS):
            try:
                self._open()
                break
            except Exception as e:
                error = e
                self.closed = False
                self.conn = None
        else:
            self.closed = True
            raise error
        log("device: direct lockdown connected")

    def _open(self):
        record, host = self.record, self.host
        raw = _connect(host, PORT, DIAL_TIMEOUT)
        conn = SocketConn(raw)
        try:
            try:
                _send(conn, {"Label": LABEL, "Request": "GetValue",
                             "Key": "ProductVersion"}, timeout=2)
                _recv(conn, timeout=2)
            except Exception:
                pass  # iPadn/idevice swallow this; StartSession decides
            _send(conn, {"Label": LABEL, "Request": "StartSession",
                         "HostID": record.host_id, "SystemBUID": record.system_buid})
            reply = _recv(conn)
            if reply.get("EnableSessionSSL") is not True:
                raise ClassicError("the device did not accept the classic pairing", refused=True)
            raw.settimeout(TLS_TIMEOUT)
            try:
                raw = _context(record).wrap_socket(raw, server_hostname="Device")
            except (ssl.SSLError, OSError) as e:
                raise ClassicError("direct TLS failed (%s)" % e, refused=True) from e
            self.conn = SocketConn(raw)
            self.properties = {}
            for key in ("DeviceName", "ProductType", "ProductVersion",
                        "OSVersion", "UniqueDeviceID"):
                try:
                    value = self.get_value(key=key, timeout=3)
                except Exception:
                    value = None
                if value is not None:
                    self.properties[key] = value
            if "OSVersion" not in self.properties and "ProductVersion" in self.properties:
                self.properties["OSVersion"] = self.properties["ProductVersion"]
            udid = self.properties.get("UniqueDeviceID")
            if record.udid and isinstance(udid, str) and udid and udid != record.udid:
                raise ClassicError("the classic pairing file is for another device", refused=True)
            self.udid = udid if isinstance(udid, str) and udid else record.udid
            if not self.udid:
                raise ClassicError("the device did not say its UDID")
            # iOS closes network service connections without a live
            # heartbeat (idevice's own warning, iPadn keeps one): a
            # session whose heartbeat cannot start, or whose first
            # Marco is not answered in time, is not a usable direct
            # session, so it fails here and the caller falls back to
            # the loopback instead of dying mid-refresh.
            self._start_heartbeat()
        except BaseException:
            self.closed = True
            self.heartbeat_generation = getattr(self, "heartbeat_generation", 0) + 1
            for held in (self.heartbeat, self.conn):
                if held is not None:
                    try:
                        held.close()
                    except Exception:
                        pass
            self.heartbeat = None
            self.conn = None
            try:
                raw.close()
            except OSError:
                pass
            raise

    def get_value(self, domain=None, key=None, timeout=REPLY_TIMEOUT):
        req = {"Label": LABEL, "Request": "GetValue"}
        if domain:
            req["Domain"] = domain
        if key:
            req["Key"] = key
        with self.lock:
            _send(self.conn, req, timeout)
            return _recv(self.conn, timeout).get("Value")

    def start_service(self, name):
        try:
            with self.lock:
                _send(self.conn, {"Request": "StartService", "Service": name})
                reply = _recv(self.conn)
        except ClassicError:
            raise
        except Exception as e:
            raise ClassicError("StartService %s failed (%s)" % (name, e)) from e
        port = reply.get("Port")
        if not isinstance(port, int) or not 1 <= port <= 65535:
            raise ClassicError("the device gave no port for %s" % name)
        error = None
        for _ in range(DIALS):
            raw = None
            try:
                raw = _connect(self.host, port, DIAL_TIMEOUT)
                if reply.get("EnableServiceSSL") is True:
                    raw.settimeout(TLS_TIMEOUT)
                    raw = _context(self.record).wrap_socket(
                        raw, server_hostname="Device")
            except Exception as e:
                error = e
                if raw is not None:
                    try:
                        raw.close()
                    except OSError:
                        pass
                continue
            return SocketConn(raw)
        raise ClassicError("StartService %s failed (%s)" % (name, error))

    def connect(self, names):
        raise OpenError("JIT needs the loopback VPN.")

    def _start_heartbeat(self):
        conn = self.start_service("com.apple.mobile.heartbeat")
        generation = getattr(self, "heartbeat_generation", 0) + 1
        self.heartbeat_generation = generation
        self.heartbeat = conn
        first = threading.Event()
        result = {}

        def run():
            interval = 15
            try:
                while not self.closed and generation == self.heartbeat_generation:
                    reply = _recv(conn, interval + 5)
                    value = reply.get("Interval")
                    if not isinstance(value, int) or value < 0:
                        raise ClassicError("the heartbeat service closed")
                    interval = max(5, min(60, value))
                    _send(conn, {"Command": "Polo"})
                    if not first.is_set():
                        # The first result, handed over whole: whether
                        # the thread dies a moment later is the next
                        # use's news, not this build's verdict.
                        result["ok"] = True
                        first.set()
            except Exception as e:
                if not first.is_set():
                    result["error"] = e
                    first.set()
                if not self.closed and generation == self.heartbeat_generation:
                    log("device: heartbeat ended: %s" % e)
            finally:
                if not first.is_set():
                    result.setdefault("error", ClassicError("the heartbeat service closed"))
                    first.set()

        thread = threading.Thread(target=run, daemon=True, name="heartbeat")
        self.heartbeat_thread = thread
        thread.start()
        if not first.wait(HEARTBEAT_FIRST):
            self.heartbeat_generation = generation + 1
            try:
                conn.close()
            except Exception:
                pass
            thread.join(timeout=2)
            raise ClassicError("the heartbeat service did not answer")
        if not result.get("ok"):
            raise ClassicError("the heartbeat service closed")

    def close(self):
        self.closed = True
        self.heartbeat_generation = getattr(self, "heartbeat_generation", 0) + 1
        for held in (self.heartbeat, getattr(self, "conn", None)):
            if held is not None:
                try:
                    held.close()
                except Exception:
                    pass
        self.heartbeat = None
        thread = getattr(self, "heartbeat_thread", None)
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)
        self.heartbeat_thread = None
