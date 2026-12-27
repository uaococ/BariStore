"""HTTP/1.1 client: what BariStore asks of one. GET, HEAD, POST, PUT and
PATCH with headers and a body, redirects followed, gzip and deflate answers
unpacked, a body read whole or a piece at a time, a time limit, and a
connection kept for the next request to the same host (GrandSlam's client
keeps none). Plus the WebSocket anisette provisioning talks over.

TLS checks against the system's roots and Apple's own root (GrandSlam and
the developer services present certificates under it). Errors name their
cause (DNS, refused, reset, TLS, time), not only "request failed"."""

import base64
import http.client
import ipaddress
import json as _json
import os
import pkgutil
import select
import socket
import ssl
import struct
import threading
import time
import urllib.parse
import zlib


IDLE = 45.0          # an idle kept connection older than this is dropped


class HttpError(Exception):
    def __init__(self, message, timeout=False):
        super().__init__(message)
        self.timeout = timeout


def _tls_context():
    ctx = ssl.create_default_context()
    if not ctx.cert_store_stats().get("x509_ca"):
        try:
            import certifi
            ctx.load_verify_locations(certifi.where())
        except (ImportError, OSError):
            pass
    for name in ("AppleRootCA.cer", "AppleRootCAG3.cer"):
        ctx.load_verify_locations(cadata=pkgutil.get_data(__package__, "certs/" + name))
    return ctx


_CTX = None
_CTX_LOCK = threading.Lock()


def tls_context():
    global _CTX
    with _CTX_LOCK:
        if _CTX is None:
            _CTX = _tls_context()
        return _CTX


def cause(e):
    """What went wrong, in words."""
    if isinstance(e, HttpError):
        return str(e)
    if isinstance(e, socket.gaierror):
        return "DNS lookup failed (%s)" % (e.strerror or e)
    if isinstance(e, (socket.timeout, TimeoutError)):
        return "it did not answer in time"
    if isinstance(e, ConnectionRefusedError):
        return "connection refused"
    if isinstance(e, ConnectionResetError):
        return "connection reset"
    if isinstance(e, ssl.SSLCertVerificationError):
        return "TLS certificate not trusted (%s)" % e.verify_message
    if isinstance(e, ssl.SSLError):
        return "TLS failed (%s)" % (e.reason or e)
    if isinstance(e, (http.client.RemoteDisconnected, http.client.IncompleteRead)):
        return "the server closed the connection"
    if isinstance(e, OSError) and e.strerror:
        return e.strerror
    return str(e) or type(e).__name__


class Headers:
    """Header fields in order; names compare without case."""

    def __init__(self, pairs=()):
        self.pairs = []
        if isinstance(pairs, Headers):
            pairs = pairs.pairs
        for k, v in (pairs.items() if isinstance(pairs, dict) else pairs):
            self[k] = v

    def get(self, name, default=None):
        low = name.lower()
        for k, v in self.pairs:
            if k.lower() == low:
                return v
        return default

    def __contains__(self, name):
        return self.get(name) is not None

    def __setitem__(self, name, value):
        value = str(value).replace("\r", " ").replace("\n", " ")
        low = name.lower()
        self.pairs = [(k, v) for k, v in self.pairs if k.lower() != low] + [(name, value)]

    def update(self, other):
        for k, v in (other.pairs if isinstance(other, Headers) else other.items()):
            self[k] = v

    def copy(self):
        return Headers(self.pairs)


class Response:
    def __init__(self, raw, conn, url, release):
        self.raw = raw
        self.status = raw.status
        self.url = url
        self.headers = Headers(raw.getheaders())
        self._conn = conn
        self._release = release
        encoding = (self.headers.get("Content-Encoding") or "").lower()
        self._inflate = zlib.decompressobj(47) if encoding in ("gzip", "x-gzip", "deflate") else None
        self._inflating = self._done = False

    @property
    def ok(self):
        return 200 <= self.status < 300

    def content_length(self):
        if self._inflate is not None:
            return None
        try:
            return int(self.headers.get("Content-Length"))
        except (TypeError, ValueError):
            return None

    def chunk(self, size=1 << 20):
        """The next piece of the body as the server meant it (b"" at its
        end)."""
        while not self._done:
            if self._inflate is not None and self._inflate.unconsumed_tail:
                data = self._inflate.decompress(self._inflate.unconsumed_tail, size)
                if data:
                    return data
                continue
            try:
                data = self.raw.read1(size) if hasattr(self.raw, "read1") else self.raw.read(size)
            except Exception as e:
                self.close(False)
                raise HttpError("the answer broke off: %s" % cause(e), isinstance(e, socket.timeout)) from e
            if not data:
                # http.client's read1 ends quietly where the connection did, before what Content-Length promised.
                if self.raw.length or self._inflating and not self._inflate.eof:
                    self.close(False)
                    raise HttpError("the answer broke off: the server closed the connection")
                self._done = True
                tail = self._inflate.flush() if self._inflate is not None else b""
                self.close(not self.raw.will_close)
                return tail
            if self._inflate is not None:
                self._inflating = True
                data = self._inflate.decompress(data, size)
                if not data:
                    continue
            return data
        return b""

    def read(self, most=None):
        """The whole body; with `most`, no more of it than reaches that."""
        parts, size = [], 0
        while most is None or size < most:
            piece = self.chunk()
            if not piece:
                return b"".join(parts)
            parts.append(piece)
            size += len(piece)
        self.close(False)
        return b"".join(parts)

    def text(self):
        return self.read().decode("utf-8", "replace")

    def json(self):
        try:
            return _json.loads(self.read() or b"null")
        except ValueError as e:
            raise HttpError("the answer is not JSON (%s)" % e) from e

    def close(self, keep=False):
        if self._conn is not None:
            keep = keep and self._done
            if not keep:
                # An answer left unread holds the socket too (http.client hands it to an answer that ends the
                # connection): closed with it at once, not by the garbage collector (M13).
                self.raw.close()
            self._release(self._conn, keep)
            self._conn = None


def _dropped(conn):
    """Whether a kept connection is gone: an idle one has nothing to read
    unless the server closed it, or its network did (Wi-Fi turned off: a
    request on it waited out its whole timeout, as urllib3 checks before it
    reuses one)."""
    if conn.sock is None:
        return True
    try:
        return bool(select.select([conn.sock], [], [], 0)[0])
    except (OSError, ValueError):
        return True


# A proxy tunnel's fake-IP DNS answers with 198.18.0.0/15 for every name on
# the internet (Clash and its kin; the connection to the fake address is
# carried to the real one by the tunnel). It is the one non-global range a
# public name may answer with: a module naming a host cannot aim it at
# anything on the Wi-Fi, as the tunnel maps it from the name asked.
_FAKE_IP = ipaddress.ip_network("198.18.0.0/15")


def _public(addresses):
    found = [ipaddress.ip_address(a) for a in addresses]
    return bool(found) and all(a.is_global and not a.is_multicast for a in found)


# DNS over HTTPS, by address: no name to look up first.
DNS_SERVERS = ("https://1.1.1.1/dns-query", "https://8.8.8.8/resolve")


def _ask_dns(host):
    """The addresses DNS_SERVERS give for `host`, IPv4 ones first; none when neither server answers."""
    name = urllib.parse.quote(host.encode("idna").decode(), safe="")
    client = Client(timeout=8.0, fresh=True)
    for server in DNS_SERVERS:
        try:
            for kind, code in (("A", 1), ("AAAA", 28)):
                r = client.get("%s?name=%s&type=%s" % (server, name, kind), headers={"Accept": "application/dns-json"})
                if not r.ok:
                    r.close()
                    raise HttpError("HTTP %d" % r.status)
                found = [a["data"] for a in r.json().get("Answer", ()) if a["type"] == code]
                if found:
                    return found
            return []
        except (HttpError, AttributeError, KeyError, TypeError):
            continue
    return []


_asked = {}         # {a host: (its address as DNS_SERVERS gave it, until when it is used again)}


def public_address(host, port):
    """The address of `host` on the internet, looked up once so that what was checked is what is connected to.
    The address connected to is the one checked, so one acceptable answer is
    enough (a name may answer with a global and a fake-IP address alike). A VPN
    such as Clash Mi may instead answer with fake-ip addresses of its own
    (172.19.x.x): the real one is then asked for over HTTPS, checked the same,
    and kept for five minutes (a module's pictures are many connections to one host)."""
    found = [a[4][0] for a in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    for a in found:
        ip = ipaddress.ip_address(a)
        if ip.is_global and not ip.is_multicast:
            return a
    kept, until = _asked.get(host, ("", 0))
    if time.monotonic() < until:
        return kept
    real = _ask_dns(host)
    try:
        if _public(real):
            _asked[host] = real[0], time.monotonic() + 300
            return real[0]
    except ValueError:
        pass        # not an address
    for a in found:         # the VPN's own fake-ip still routes there when DoH cannot answer
        if ipaddress.ip_address(a) in _FAKE_IP:
            return a
    raise HttpError("%s is not on the internet (DNS: %s; DNS over HTTPS: %s)" % (
        host, ", ".join(found) or "nothing", ", ".join(map(str, real)) or "nothing"))


def dial(host, port, timeout, at=None):
    """A TCP connection to `host`; `at`: the address `host` was looked up to
    already, connected to instead of the name.

    Connecting gets its own short budget, shared over every address the
    name answers with, IPv4 first: on mobile data a black-holed answer
    otherwise burns the whole request timeout (60 s for Apple's
    services) per address, in sequence, before the working address is
    even tried. No one address may take the whole budget while others
    wait (cellular is often IPv6/NAT64, where the IPv4 answer black-
    holes and only the IPv6 one connects: Personal Hotspot refresh).
    The request's own timeout still governs reading."""
    budget = min(timeout or 15.0, 15.0)
    deadline = time.monotonic() + budget
    if at:
        answers = [(socket.AF_INET6 if ":" in at else socket.AF_INET, (at, port, 0, 0) if ":" in at else (at, port))]
    else:
        answers = []
        for fam, _type, _proto, _name, addr in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
            if (fam, addr) not in answers:
                answers.append((fam, addr))
        answers.sort(key=lambda a: a[0] != socket.AF_INET)
    last = None
    for n, (family, addr) in enumerate(answers):
        left = deadline - time.monotonic()
        if left <= 0:
            break
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.settimeout(min(left, 5.0) if n + 1 < len(answers) else left)
            sock.connect(addr)
            sock.settimeout(timeout)
            return sock
        except OSError as e:
            last = e
            sock.close()
    raise last or OSError("could not connect to %s" % host)


# What an address may hold as it is; anything else in it (a space, a letter outside ASCII) is escaped.
_LEGAL = "!#$%&'()*+,/:;=?@[]~"


class Client:
    """`fresh`: a new connection for every request. `public`: only to addresses on the internet, never to one of the
    Wi-Fi, this device or a VPN (what a module names, its redirects too). Thread-safe."""

    def __init__(self, timeout=30.0, user_agent=None, fresh=False, public=False):
        self.public = public
        self.timeout = timeout
        self.user_agent = user_agent
        self.fresh = fresh
        self._idle = {}
        self._lock = threading.Lock()

    def _connect(self, scheme, host, port, timeout):
        c = http.client.HTTPSConnection(host, port, timeout=timeout, context=tls_context()) if scheme == "https" else \
            http.client.HTTPConnection(host, port, timeout=timeout)
        c._create_connection = lambda where, timeout, source=None: dial(
            host, port, timeout, public_address(host, port) if self.public else None)
        return c

    def _take(self, key, timeout):
        if not self.fresh:
            with self._lock:
                pool = self._idle.get(key, [])
                while pool:
                    conn, since = pool.pop()
                    if time.monotonic() - since < IDLE and not _dropped(conn):
                        conn.timeout = timeout
                        if conn.sock is not None:
                            conn.sock.settimeout(timeout)
                        return conn, True
                    conn.close()
        return self._connect(*key, timeout), False

    def _release_to(self, key):
        def release(conn, keep):
            if keep and not self.fresh:
                with self._lock:
                    self._idle.setdefault(key, []).append((conn, time.monotonic()))
            else:
                conn.close()
        return release

    def request(self, method, url, headers=None, body=None, json=None, timeout=None, redirects=10):
        """The answer's head; read its body with `read`, `json`, `chunk`.
        `headers`: Headers, a dict or pairs (the caller's are never changed).
        1.3.0 made a JSON request's Headers again from Headers, which it could
        not go through: every text-message or call code (PUT and POST
        /auth/verify/phone…) failed with "'Headers' object is not
        iterable"."""
        headers = headers.copy() if isinstance(headers, Headers) else Headers(headers or {})
        if json is not None:
            body = _json.dumps(json, separators=(",", ":")).encode()
            if "Content-Type" not in headers:
                headers["Content-Type"] = "application/json"
        if self.user_agent and "User-Agent" not in headers:
            headers["User-Agent"] = self.user_agent
        if "Accept-Encoding" not in headers:
            headers["Accept-Encoding"] = "gzip, deflate"
        timeout = self.timeout if timeout is None else timeout
        if isinstance(body, str):
            body = body.encode()
        for _ in range(redirects + 1):
            try:
                u = urllib.parse.urlsplit(url)
                port = u.port or (443 if u.scheme == "https" else 80)
            except ValueError:
                u = None
            if u is None or u.scheme not in ("http", "https") or not u.hostname:
                raise HttpError("not a web address: %s" % url[:80])
            key = (u.scheme, u.hostname, port)
            target = urllib.parse.quote((u.path or "/") + ("?" + u.query if u.query else ""), safe=_LEGAL)
            resp = self._send(key, method, target, headers, body, timeout, url)
            if resp.status in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
                # http.client reads a header's bytes as Latin-1.
                to = urllib.parse.quote(resp.headers.get("Location").encode("latin-1", "replace"), safe=_LEGAL)
                try:
                    location = urllib.parse.urljoin(url, to)
                    to = urllib.parse.urlsplit(location)
                except ValueError:
                    resp.close()
                    raise HttpError("not a web address: %s" % to[:80]) from None
                try:
                    resp.read()
                except HttpError:
                    pass
                if resp.status == 303 or (resp.status in (301, 302) and method == "POST"):
                    method, body = "GET", None
                if (to.scheme.lower(), to.netloc.lower()) != (u.scheme.lower(), u.netloc.lower()):
                    # Another site, or the same one without TLS, is not given what was meant for this one.
                    headers.pairs = [(k, v) for k, v in headers.pairs
                                     if k.lower() not in ("authorization", "cookie", "proxy-authorization")]
                url = location
                continue
            return resp
        raise HttpError("too many redirects")

    def _send(self, key, method, target, headers, body, timeout, url):
        for attempt in range(2):
            conn, kept = self._take(key, timeout)
            try:
                conn.putrequest(method, target, skip_accept_encoding=True)
                for k, v in headers.pairs:
                    conn.putheader(k, v)
                if body is not None or method in ("POST", "PUT", "PATCH"):
                    conn.putheader("Content-Length", str(len(body or b"")))
                conn.endheaders(body)
                raw = conn.getresponse()
            except (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError,
                    socket.timeout, TimeoutError) as e:
                conn.close()
                if kept and attempt == 0 and (not isinstance(e, (socket.timeout, TimeoutError))
                                              or method in ("GET", "HEAD")):
                    continue        # a kept connection the network change killed: once more, new
                raise HttpError(cause(e), isinstance(e, (socket.timeout, TimeoutError))) from e
            except HttpError:
                conn.close()
                raise
            except Exception as e:
                conn.close()
                raise HttpError(cause(e), isinstance(e, (socket.timeout, TimeoutError))) from e
            return Response(raw, conn, url, self._release_to(key))
        raise HttpError("no answer")

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def head(self, url, **kw):
        return self.request("HEAD", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    def put(self, url, **kw):
        return self.request("PUT", url, **kw)

    def patch(self, url, **kw):
        return self.request("PATCH", url, **kw)


class WebSocket:
    """A WebSocket's text messages (RFC 6455, client side)."""

    def __init__(self, sock, rest):
        self.sock = sock
        self.buf = bytearray(rest)

    def _read(self, n):
        while len(self.buf) < n:
            data = self.sock.recv(65536)
            if not data:
                raise HttpError("the WebSocket closed")
            self.buf += data
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def _send(self, opcode, payload):
        mask = os.urandom(4)
        n = len(payload)
        head = bytes((0x80 | opcode,))
        if n < 126:
            head += bytes((0x80 | n,))
        elif n < 65536:
            head += bytes((0x80 | 126,)) + struct.pack(">H", n)
        else:
            head += bytes((0x80 | 127,)) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(head + mask + masked)

    def send_text(self, text):
        self._send(1, text.encode())

    def next_text(self, timeout):
        """The next text message (pings answered); None once it closed."""
        self.sock.settimeout(timeout)
        message, kind = bytearray(), None
        try:
            while True:
                b0, b1 = self._read(2)
                n = b1 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._read(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._read(8))[0]
                mask = self._read(4) if b1 & 0x80 else None
                payload = self._read(n)
                if mask:
                    payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
                opcode = b0 & 0x0F
                if opcode == 8:
                    return None
                if opcode == 9:
                    self._send(10, payload)
                    continue
                if opcode == 10:
                    continue
                if opcode in (1, 2):
                    kind = opcode
                message += payload
                if b0 & 0x80:
                    if kind == 1:
                        return message.decode("utf-8", "replace")
                    message, kind = bytearray(), None
        except (socket.timeout, TimeoutError) as e:
            raise HttpError("the WebSocket did not answer in time", True) from e
        except OSError as e:
            raise HttpError(cause(e)) from e

    def close(self):
        try:
            self._send(8, b"\x03\xe8")
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def websocket(url, timeout=30.0):
    u = urllib.parse.urlsplit(url)
    secure = u.scheme == "wss"
    port = u.port or (443 if secure else 80)
    raw = sock = None
    try:
        raw = dial(u.hostname, port, timeout)
        sock = tls_context().wrap_socket(raw, server_hostname=u.hostname) if secure else raw
        key = base64.b64encode(os.urandom(16)).decode()
        target = (u.path or "/") + ("?" + u.query if u.query else "")
        host = u.hostname if u.port in (None, 443 if secure else 80) else "%s:%d" % (u.hostname, port)
        sock.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (target, host, key)).encode())
        head = b""
        while b"\r\n\r\n" not in head:
            data = sock.recv(4096)
            if not data:
                raise HttpError("the server closed the WebSocket before answering")
            head += data
    except Exception as e:
        for s in (sock, raw):       # no socket is left open by a connection that failed
            if s is not None:
                s.close()
        if isinstance(e, HttpError):
            raise
        raise HttpError(cause(e), isinstance(e, (socket.timeout, TimeoutError))) from e
    end = head.index(b"\r\n\r\n") + 4
    status = head.split(b"\r\n", 1)[0]
    if b" 101" not in status:
        sock.close()
        raise HttpError("no WebSocket: %s" % status.decode("latin-1"))
    return WebSocket(sock, head[end:])
