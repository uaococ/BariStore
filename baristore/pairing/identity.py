"""Our long-term host identity and the RemotePairing record: an XML plist with
`public_key`, `private_key` (the 32-byte Ed25519 seed), `identifier` and
`alt_irk`, the layout jkcoxson/idevice reads (StikDebug, SideStore... import
it); `peer_*` keys about the paired device are added, readers skip them."""

import base64
import datetime
import os
import plistlib
import uuid

from .. import crypto
from .siphash import siphash24

MODEL = "Mac17,7"
WIRE_VERSION = 26
SERVICE_TYPE = "_remotepairing-pairable-host._tcp"


class HostIdentity:
    def __init__(self, seed, identifier, alt_irk):
        self.seed = seed
        self.identifier = identifier
        self.alt_irk = alt_irk
        self._public = None

    @classmethod
    def generate(cls):
        return cls(os.urandom(32), str(uuid.uuid4()).upper(), os.urandom(16))

    def public_key(self):
        if self._public is None:
            self._public = crypto.ed25519_public(self.seed)
        return self._public

    def sign(self, message):
        return crypto.ed25519_sign(self.seed, message)

    def auth_tag(self):
        """SipHash-2-4(altIRK, identifier): the first six bytes of the
        little-endian result, in reverse order."""
        tag = siphash24(self.alt_irk, self.identifier.encode()).to_bytes(8, "little")
        return bytes(tag[5 - i] for i in range(6))

    def txt(self, name):
        """The TXT keys idevice's pairable host publishes."""
        return [("name", name), ("identifier", self.identifier),
                ("authTag", base64.b64encode(self.auth_tag()).decode()),
                ("model", MODEL), ("flags", "1"), ("ver", str(WIRE_VERSION)), ("minVer", "17")]

    def base_dict(self):
        return {"public_key": self.public_key(), "private_key": self.seed,
                "identifier": self.identifier, "alt_irk": self.alt_irk}


class Peer:
    def __init__(self, udid="", identifier="", name="", model="", alt_irk=b"", public_key=b""):
        self.udid, self.identifier, self.name, self.model = udid, identifier, name, model
        self.alt_irk, self.public_key = alt_irk, public_key


class RemotePairingError(ValueError):
    """Why a remote pairing file cannot be used, in words for the page."""


class PairingRecord:
    """Our host identity and the device it paired with (pairing.plist)."""

    # Keys only a classic lockdown record carries: a file with these
    # and no RemotePairing identity was picked for the wrong row.
    CLASSIC_KEYS = ("HostCertificate", "HostPrivateKey", "RootCertificate",
                    "DeviceCertificate", "SystemBUID")

    def __init__(self, host, peer):
        self.host, self.peer = host, peer

    @classmethod
    def validate(cls, data):
        """The record in `data`, or RemotePairingError saying why not:
        importing refuses a file whole, with the reason, and never
        replaces a good record already kept (ucoooa, 2026-12-25)."""
        if not data or len(data) > 64 * 1024:
            raise RemotePairingError("This is not a remote pairing file.")
        try:
            d = plistlib.loads(data)
        except Exception:
            raise RemotePairingError("This is not a remote pairing file.")
        if not isinstance(d, dict):
            raise RemotePairingError("This is not a remote pairing file.")
        if "private_key" not in d and any(k in d for k in cls.CLASSIC_KEYS):
            raise RemotePairingError(
                "This is a classic pairing file, not a remote pairing file.")
        for k in ("private_key", "identifier"):
            if k not in d or d[k] in (None, "", b""):
                raise RemotePairingError(
                    "The remote pairing file is missing {0}.".format(k))
        seed, identifier = d["private_key"], d["identifier"]
        if not isinstance(seed, bytes) or len(seed) != 32:
            raise RemotePairingError(
                "The remote pairing file's {0} is not usable.".format("private_key"))
        if not isinstance(identifier, str) or not identifier.strip():
            raise RemotePairingError(
                "The remote pairing file's {0} is not usable.".format("identifier"))
        alt_irk = d.get("alt_irk")
        if alt_irk in (None, b""):
            alt_irk = os.urandom(16)
        elif not isinstance(alt_irk, bytes) or len(alt_irk) != 16:
            raise RemotePairingError(
                "The remote pairing file's {0} is not usable.".format("alt_irk"))
        host = HostIdentity(seed, identifier, alt_irk)
        public = d.get("public_key")
        if public is not None and (not isinstance(public, bytes)
                                   or public != host.public_key()):
            raise RemotePairingError(
                "The remote pairing file's public_key does not match its private_key.")
        text = lambda k: d.get(k) if isinstance(d.get(k), str) else ""
        raw = lambda k: bytes(d.get(k)) if isinstance(d.get(k), bytes) else b""
        return cls(host, Peer(text("peer_udid"), text("peer_identifier"), text("peer_name"), text("peer_model"),
                              raw("peer_alt_irk"), raw("peer_public_key")))

    @classmethod
    def from_bytes(cls, data):
        try:
            return cls.validate(data)
        except RemotePairingError:
            return None

    def to_xml(self):
        d = self.host.base_dict()
        d.update({"peer_udid": self.peer.udid, "peer_identifier": self.peer.identifier, "peer_name": self.peer.name,
                  "peer_model": self.peer.model, "peer_alt_irk": self.peer.alt_irk,
                  "peer_public_key": self.peer.public_key})
        return plistlib.dumps(d, fmt=plistlib.FMT_XML)

    def remote_only_xml(self):
        """Only the RemotePairing keys: what apps import (SideStore rejects a file
        that looks like it holds a second, lockdown record)."""
        return plistlib.dumps(self.host.base_dict(), fmt=plistlib.FMT_XML)

class ClassicPairingError(ValueError):
    """Why a classic pairing file cannot be used, in words for the page."""


def parse_certificate(data):
    """An X.509 certificate from PEM or DER bytes (cryptography 3.4.8,
    as a-Shell ships: no newer API)."""
    from cryptography import x509
    try:
        return x509.load_pem_x509_certificate(data)
    except ValueError:
        return x509.load_der_x509_certificate(data)


def parse_private_key(data):
    """A private key from PEM or DER bytes, whatever its real type
    (RSA, EC): never labelled as a type it is not."""
    from cryptography.hazmat.primitives import serialization
    try:
        return serialization.load_pem_private_key(data, password=None)
    except ValueError:
        return serialization.load_der_private_key(data, password=None)


class ClassicPairingRecord:
    """A classic lockdown pairing record (classic-pairing.plist), imported
    from a computer: certificates, HostID and SystemBUID for StartSession.
    The six fields iPadn requires; RootPrivateKey and WiFiMACAddress are
    kept when present, not demanded (ucoooa, 2026-12-24). Importing
    parses the certificates and the host key for real: a file that only
    has the right field names with garbage in them is refused, with the
    reason, and never replaces a good file already kept."""

    DATA = ("HostCertificate", "HostPrivateKey", "RootCertificate", "DeviceCertificate")
    TEXT = ("HostID", "SystemBUID")
    OPTIONAL_DATA = ("RootPrivateKey",)
    OPTIONAL_TEXT = ("WiFiMACAddress",)
    CERTIFICATES = ("HostCertificate", "RootCertificate", "DeviceCertificate")

    def __init__(self, values):
        self.values = values
        self.host_certificate = values["HostCertificate"]
        self.host_private_key = values["HostPrivateKey"]
        self.root_certificate = values["RootCertificate"]
        self.host_id = values["HostID"]
        self.system_buid = values["SystemBUID"]
        udid = values.get("UDID")
        if isinstance(udid, bytes):
            udid = udid.decode("utf-8", "replace").strip("\x00").strip()
        self.udid = udid if isinstance(udid, str) else ""

    @classmethod
    def validate(cls, data, udid=""):
        """The record in `data`, or ClassicPairingError saying why not.
        `udid`: this device's, when known; a file for another device
        is refused here instead of at the first direct dial."""
        if not data or len(data) > 64 * 1024:
            raise ClassicPairingError("This is not a classic pairing file.")
        try:
            d = plistlib.loads(data)
        except Exception:
            raise ClassicPairingError("This is not a classic pairing file.")
        if not isinstance(d, dict):
            raise ClassicPairingError("This is not a classic pairing file.")
        for k in cls.DATA + cls.TEXT:
            if k not in d or d[k] in (None, "", b""):
                raise ClassicPairingError("The classic pairing file is missing {0}.".format(k))
        for k in cls.DATA:
            if not isinstance(d[k], bytes):
                raise ClassicPairingError("The classic pairing file's {0} is not usable.".format(k))
        for k in cls.TEXT:
            # HostID/SystemBUID are opaque strings to lockdownd (idevice
            # keeps them as plain strings; real exports carry 32-hex,
            # braced, upper-case and non-UUID BUIDs). Any non-empty
            # value is kept exactly as stored and sent; demanding a
            # canonical UUID refused files that worked (2026-12-25).
            if not isinstance(d[k], str) or not d[k].strip():
                raise ClassicPairingError("The classic pairing file's {0} is not usable.".format(k))
        keep = {k: d[k] for k in cls.DATA + cls.TEXT}
        for k in cls.OPTIONAL_DATA:
            if k in d and d[k] not in (None, "", b""):
                if not isinstance(d[k], bytes):
                    raise ClassicPairingError("The classic pairing file's {0} is not usable.".format(k))
                keep[k] = d[k]
        for k in cls.OPTIONAL_TEXT:
            if k in d and d[k] not in (None, "", b""):
                if not isinstance(d[k], str):
                    raise ClassicPairingError("The classic pairing file's {0} is not usable.".format(k))
                keep[k] = d[k]
        for k in ("EscrowBag", "UDID"):
            if isinstance(d.get(k), (bytes, str)) and d[k]:
                keep[k] = d[k]
        record = cls(keep)
        try:
            certs = {k: parse_certificate(keep[k]) for k in cls.CERTIFICATES}
        except Exception:
            for k in cls.CERTIFICATES:
                try:
                    parse_certificate(keep[k])
                except Exception:
                    raise ClassicPairingError(
                        "The classic pairing file's {0} is not usable.".format(k))
            raise ClassicPairingError("This is not a classic pairing file.")
        now = datetime.datetime.utcnow()
        for k, cert in certs.items():
            starts = getattr(cert, "not_valid_before_utc", None) or cert.not_valid_before
            ends = getattr(cert, "not_valid_after_utc", None) or cert.not_valid_after
            if starts.tzinfo is not None:
                starts = starts.replace(tzinfo=None)
            if ends.tzinfo is not None:
                ends = ends.replace(tzinfo=None)
            if now < starts or now > ends:
                raise ClassicPairingError("The classic pairing file's {0} has expired.".format(k))
        try:
            key = parse_private_key(keep["HostPrivateKey"])
        except Exception:
            raise ClassicPairingError(
                "The classic pairing file's HostPrivateKey is not usable.")
        from cryptography.hazmat.primitives import serialization
        public = lambda k: k.public_bytes(serialization.Encoding.DER,
                                          serialization.PublicFormat.SubjectPublicKeyInfo)
        if public(certs["HostCertificate"].public_key()) != public(key.public_key()):
            raise ClassicPairingError(
                "The classic pairing file's HostCertificate and HostPrivateKey do not match.")
        if udid and record.udid and record.udid != udid:
            raise ClassicPairingError("This classic pairing file is for another device.")
        return record

    @classmethod
    def from_bytes(cls, data):
        try:
            return cls.validate(data)
        except ClassicPairingError:
            return None

    def to_xml(self):
        return plistlib.dumps(self.values, fmt=plistlib.FMT_XML)
