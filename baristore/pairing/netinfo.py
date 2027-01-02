"""What this device's network looks like from inside a-Shell.

Every judgment here reads one `getifaddrs` snapshot and checks the
interface flags in it (ucoooa, 2026-12-24): Wi-Fi is `en0` up and
running, Personal Hotspot is `bridge100` up, a VPN tunnel and mobile
data must be up too. There is no second, older source of addresses
beside it: a stale record reviving an address the device no longer
has is how direct dials black-holed.
"""

import ctypes
import ipaddress
import re
import socket
import sys

from ..log import line as log

_FLAG_NAMES = ((0x1, "UP"), (0x2, "BROADCAST"), (0x8, "LOOPBACK"),
               (0x10, "POINTOPOINT"), (0x40, "RUNNING"), (0x8000, "MULTICAST"))


def _snapshot():
    """(interfaces, error): the system's interfaces from getifaddrs,
    each {name, flags, inet: [{addr, peer, mask, broadcast}],
    inet6: [addr]}, or (None, why) when getifaddrs cannot be read.
    Darwin only; elsewhere the network is simply unknown."""
    if sys.platform not in ("darwin", "ios"):
        return None, "getifaddrs is not available on %s" % sys.platform
    try:
        libc = ctypes.CDLL(None, use_errno=True)

        class Sockaddr(ctypes.Structure):
            # sockaddr_in6 is the widest read here (28 bytes).
            _fields_ = [("len", ctypes.c_uint8), ("family", ctypes.c_uint8),
                        ("data", ctypes.c_uint8 * 26)]

        class Ifaddrs(ctypes.Structure):
            pass

        Ifaddrs._fields_ = [("next", ctypes.POINTER(Ifaddrs)), ("name", ctypes.c_char_p),
                            ("flags", ctypes.c_uint), ("addr", ctypes.POINTER(Sockaddr)),
                            ("netmask", ctypes.POINTER(Sockaddr)),
                            ("dst", ctypes.POINTER(Sockaddr)), ("data", ctypes.c_void_p)]
        head = ctypes.POINTER(Ifaddrs)()
        if libc.getifaddrs(ctypes.byref(head)) != 0 or not head:
            return None, "getifaddrs failed (errno %d)" % ctypes.get_errno()
        found = {}
        try:
            node = head
            while node:
                item = node.contents
                name = item.name.decode() if item.name else ""
                if name and item.addr:
                    iface = found.setdefault(name, {"name": name,
                        "flags": [word for bit, word in _FLAG_NAMES if item.flags & bit],
                        "inet": [], "inet6": []})
                    family = item.addr.contents.family
                    if family == socket.AF_INET:
                        raw = bytes(item.addr.contents.data)
                        addr = socket.inet_ntoa(raw[2:6])
                        mask = peer = broadcast = None
                        if item.netmask and item.netmask.contents.family == socket.AF_INET:
                            mask = socket.inet_ntoa(bytes(item.netmask.contents.data)[2:6])
                        if item.dst and item.dst.contents.family == socket.AF_INET:
                            dst = socket.inet_ntoa(bytes(item.dst.contents.data)[2:6])
                            if "POINTOPOINT" in iface["flags"]:
                                peer = dst
                            elif "BROADCAST" in iface["flags"]:
                                broadcast = dst
                        if addr not in [e["addr"] for e in iface["inet"]]:
                            iface["inet"].append({"addr": addr, "peer": peer,
                                                  "mask": mask, "broadcast": broadcast})
                    elif family == socket.AF_INET6:
                        raw = bytes(item.addr.contents.data)
                        addr = socket.inet_ntop(socket.AF_INET6, raw[6:22])
                        if addr.lower().startswith("fe80"):
                            addr += "%" + name
                        if addr not in iface["inet6"]:
                            iface["inet6"].append(addr)
                node = item.next
        finally:
            libc.freeifaddrs(head)
        return list(found.values()), None
    except Exception as e:
        return None, "getifaddrs failed (%s)" % e


def _link_local(addr):
    return addr.startswith("169.254.") or addr.startswith("127.")


def _broadcast(addr, mask):
    try:
        a = int.from_bytes(socket.inet_aton(addr), "big")
        m = int.from_bytes(socket.inet_aton(mask), "big")
        return socket.inet_ntoa((a | (~m & 0xFFFFFFFF)).to_bytes(4, "big"))
    except OSError:
        return None


def _up(iface, running=False):
    flags = set(iface["flags"])
    return "UP" in flags and (not running or "RUNNING" in flags)


def _lan(ifaces):
    """(interface, inet entry) of Wi-Fi, or None: `en0` up and running
    with an IPv4 address that is not link-local, as iPadn reads it
    (ucoooa, 2026-12-24: en0 only, no other en interface)."""
    for i in ifaces:
        if i["name"] == "en0" and _up(i, running=True):
            for e in i["inet"]:
                if not _link_local(e["addr"]):
                    return i, e
    return None


def _is_vpn(iface, entry):
    """A VPN's tunnel up now: a utun or ipsec interface with an IPv4
    address. LocalDevVPN's has a 10.7.x.x one (its own, or its peer's,
    10.7.0.1); a proxy's has its own (198.18.0.1, 172.19.0.1)."""
    return iface["name"].startswith(("utun", "ipsec")) and _up(iface) \
        and not _link_local(entry["addr"])


def _loopback_first(entry):
    return entry["addr"].startswith("10.7.") or (entry["peer"] or "").startswith("10.7.")


def discover():
    """A dict: wifi {iface, addr, mask, broadcast, ifindex} (`_lan`),
    vpn {iface, addr} (a VPN's tunnel up now, LocalDevVPN's first),
    v6 (the Wi-Fi interface's link-local address). One snapshot."""
    ifaces, _ = _snapshot()
    info = {"wifi": None, "vpn": None, "v6": None}
    if ifaces is None:
        return info
    tunnels = [(i, e) for i in ifaces for e in i["inet"] if _is_vpn(i, e)]
    chosen = next((t for t in tunnels if _loopback_first(t[1])), tunnels[0] if tunnels else None)
    if chosen:
        info["vpn"] = {"iface": chosen[0]["name"], "addr": chosen[1]["addr"]}
    lan = _lan(ifaces)
    if lan:
        i, e = lan
        mask = e["mask"] or "255.255.255.0"
        info["wifi"] = {"iface": i["name"], "addr": e["addr"], "mask": mask,
                        "broadcast": e["broadcast"] or _broadcast(e["addr"], mask)}
        info["v6"] = next((a.split("%")[0] for a in i["inet6"]
                           if a.lower().startswith("fe80")), None)
        try:
            info["wifi"]["ifindex"] = socket.if_nametoindex(i["name"])
        except (OSError, ValueError, AttributeError):
            info["wifi"]["ifindex"] = 0
    return info


def direct_candidates():
    """[(host, iface)] for classic lockdown, as iPadn finds them, from
    one getifaddrs snapshot. With Wi-Fi joined only en0's own IPv4
    address; without Wi-Fi, Personal Hotspot's bridge100 (ucoooa,
    2026-12-24: en0 and bridge100 only). Never a tunnel, cellular or
    a fake-IP address: dialling that is not dialling the device. Why
    there is no candidate is logged, for the hotspot that comes and
    goes."""
    ifaces, error = _snapshot()
    if ifaces is None:
        log("network: no direct candidate: %s" % error)
        return []
    wifi, hotspot, notes = [], [], []
    for i in ifaces:
        if i["name"] not in ("en0", "bridge100"):
            continue
        # A stale address on an interface that is no longer up (the
        # Wi-Fi address left behind after switching to Personal
        # Hotspot) is not this device any more: dialling it
        # black-holes. Wi-Fi must be UP and RUNNING; bridge100 need
        # only be UP (Personal Hotspot's bridge is up before any
        # client joins, without RUNNING, and its address still
        # reaches lockdown), as iPadn does.
        if i["name"] == "en0" and not _up(i, running=True):
            notes.append("en0 is %s" % (",".join(i["flags"]) or "down"))
            continue
        if i["name"] == "bridge100" and not _up(i):
            notes.append("bridge100 is %s" % (",".join(i["flags"]) or "down"))
            continue
        for e in i["inet"]:
            addr = e["addr"]
            if _link_local(addr):
                notes.append("%s %s is link-local" % (i["name"], shown(addr)))
            elif addr.startswith(("10.7.", "198.18.", "198.19.")):
                notes.append("%s %s is an excluded tunnel/fake-IP address, not dialled"
                             % (i["name"], shown(addr)))
            elif i["name"] == "en0":
                wifi.append((addr, "en0"))
            else:
                hotspot.append((addr, "bridge100"))
    out = []
    for cand in wifi or hotspot:
        if cand[0] not in [h for h, _ in out]:
            out.append(cand)
    if not out:
        seen = {i["name"] for i in ifaces}
        for name in ("en0", "bridge100"):
            if name not in seen:
                notes.append("no %s" % name)
        log("network: no direct candidate: %s" % ("; ".join(notes) or "no usable address"))
    elif notes:
        log("network: direct candidate notes: %s" % "; ".join(notes))
    return out


def owns(addr):
    """Whether `addr` is one of this device's own."""
    ifaces, _ = _snapshot()
    return bool(ifaces) and any(e["addr"] == addr for i in ifaces for e in i["inet"])


def beside(wifi, addr):
    """Whether `addr` is another device's on the network of `wifi` (discover's)."""
    try:
        net = ipaddress.ip_network("%s/%s" % (wifi["addr"], wifi["mask"]), strict=False)
        a = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return a in net and addr != wifi["addr"] and a not in (net.network_address, net.broadcast_address)


def shown(addr):
    """An address as a log may show it (issues are public): a private IPv4
    one whole, any other only by its network (its first two IPv4 numbers, its
    first two IPv6 groups: an IPv6 address holds its hardware's identifier)."""
    a = addr.split("%")[0]
    if ":" in a:
        return a if a == "::1" else ":".join(a.split(":")[:2]) + ":…"
    private = a.startswith(("10.", "192.168.", "127.", "169.254.", "198.18.", "198.19.")) or \
        re.match(r"172\.(1[6-9]|2\d|3[01])\.", a) or re.match(r"100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.", a)
    return a if private else ".".join(a.split(".")[:2]) + ".…"


def summary():
    """The network as a log line each: every interface in the one
    snapshot with its flags and addresses (shown), and the VPN
    tunnels that are up, whether or not the loopback answers."""
    ifaces, error = _snapshot()
    if ifaces is None:
        return [("interfaces", "none (%s)" % error), ("tunnels", "none up")]
    parts, tunnels = [], []
    for i in ifaces:
        addrs = [e["addr"] + (" -> " + e["peer"] if e["peer"] else "")
                 for e in i["inet"] if e["addr"] != "127.0.0.1"]
        addrs += [a for a in i["inet6"] if a.split("%")[0] != "::1"]
        if not addrs:
            continue
        parts.append("%s[%s] %s" % (i["name"], ",".join(i["flags"]) or "down",
                     ", ".join(" -> ".join(shown(x) for x in a.split(" -> ")) for a in addrs)))
        if any(_is_vpn(i, e) for e in i["inet"]):
            tunnels.append(i["name"])
    return [("interfaces", "; ".join(parts) or "none"),
            ("tunnels", ", ".join(tunnels) + " up" if tunnels else "none up")]


def cellular_up():
    """Whether mobile data has an address now (a pdp_ip interface up
    with an IPv4 or a global IPv6 one): True, False (Airplane Mode,
    or no mobile data on this device), or None when getifaddrs
    cannot be read."""
    ifaces, _ = _snapshot()
    if ifaces is None:
        return None
    return any(re.fullmatch(r"pdp_ip\d+", i["name"]) and _up(i) and
               (any(not _link_local(e["addr"]) for e in i["inet"]) or
                any(not a.lower().startswith("fe80") and a.split("%")[0] != "::1"
                    for a in i["inet6"]))
               for i in ifaces)


def wifi_joined():
    """Whether Wi-Fi has an IPv4 address now (`_lan`): True, False, or
    None when getifaddrs cannot be read."""
    ifaces, _ = _snapshot()
    if ifaces is None:
        return None
    return _lan(ifaces) is not None
