"""Where BariStore keeps its files, its settings, and how secrets are written.

a-Shell's $HOME is the app's container and cannot be written; its Documents
folder can (the terminal starts there). Everything lives in
~/Documents/.baristore, which the Files app does not show; what the user
should see (exports) goes to ~/Documents/BariStore."""

import json
import os
import shutil
import threading


def home():
    """`$BARISTORE_HOME`, else ~/Documents/.baristore (a-Shell), else
    ~/.baristore."""
    if os.environ.get("BARISTORE_HOME"):
        return os.environ["BARISTORE_HOME"]
    base = os.path.expanduser("~")
    docs = os.path.join(base, "Documents")
    return os.path.join(docs if os.path.isdir(docs) else base, ".baristore")


def path(name):
    return os.path.join(home(), name)


def mine(name, ident):
    """A file of the Apple ID `ident`: every account lives in
    accounts/<id>/ (ucoooa, 2026-12-27: no old format). Accounts are
    equals and none is current (ucoooa, 2026-12-27), so the caller
    always names the one whose file it wants."""
    if not ident:
        raise ValueError("an account file needs its account")
    return path(os.path.join("accounts", ident, name))


def exports():
    """A folder the Files app shows (On My iPhone › a-Shell › BariStore):
    what the user saves when the page cannot hand a file over."""
    d = os.path.join(os.path.dirname(home()), "BariStore")
    os.makedirs(d, exist_ok=True)
    return d


def remove_tree(path):
    """Deletes a folder and everything in it, one name at a time. Not
    shutil.rmtree: Clear cache, which used it, never answered in a-Shell and
    the whole store stopped (owner, 1.2.4-alpha.1); its dir_fd calls (openat,
    unlinkat, fdopendir) are what nothing else in BariStore does."""
    for root, dirs, files in os.walk(path, topdown=False):
        for name in files + dirs:
            p = os.path.join(root, name)
            try:
                if name in dirs and not os.path.islink(p):
                    os.rmdir(p)
                else:
                    os.remove(p)
            except OSError:
                pass
    try:
        os.rmdir(path)
    except OSError:
        pass


def write_private(target, data, sync=True):
    """Writes `data` (a text, bytes, or a file read a piece at a time) whole or not at all (pairing records, sessions,
    keys): to a file beside it, then in its place, readable by this user only. Without `sync` iOS writes it to the disk in its own time: for many files at once."""
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    tmp = target + "." + os.urandom(6).hex() + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            if hasattr(data, "read"):
                shutil.copyfileobj(data, f, 1 << 20)
            else:
                f.write(data if isinstance(data, (bytes, bytearray)) else data.encode())
            f.flush()
            if sync:
                os.fsync(f.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


_read_cache = {}
_read_lock = threading.Lock()


def read_json(target, keep=True):
    """A JSON file's value, or None when it cannot be read. `keep`: kept,
    and read again only when the file changed (its inode, size and time:
    write_private replaces a file whole); the page asks for the state every
    0.9 s (M5). A kept value is shared: callers copy what they change."""
    try:
        st = os.stat(target)
    except OSError:
        return None
    stamp = (st.st_ino, st.st_size, st.st_mtime_ns)
    with _read_lock:
        kept = _read_cache.get(target)
        if keep and kept and kept[0] == stamp:
            return kept[1]
    try:
        with open(target, "rb") as f:
            value = json.load(f)
    except (OSError, ValueError):
        return None
    if keep:
        with _read_lock:
            _read_cache[target] = (stamp, value)
    return value


def read_text(name, default=""):
    try:
        with open(path(name), encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return default


# What settings.json may hold, with the defaults: the page's theme, the
# install defaults (Use main profile, one App ID for an app and its
# extensions, issues 26-28: "on", "off", or "" as the team is, on for a
# free one and off for a paid one (feature 14)),
# the anisette server chosen in Setting ("" = automatic) and the anisette
# servers the user added. Keys no longer here (language, proxy) in an old
# settings.json are ignored.
DEFAULTS = {"theme": "system", "oled": True, "increased_memory": False,
            "remove_extensions": False, "file_access": False, "remove_watch": False, "install_main_profile": "",
            "anisette": "", "anisette_servers": [], "fallback_auto": True, "fallback_manual": False,
            "jit_scripts": {}, "endpoint": ""}

_settings_lock = threading.Lock()


def _merge(into, patch):
    """Known keys of `patch` with the same type replace the saved ones."""
    if isinstance(patch, dict):
        for k, v in patch.items():
            if k in into and type(into[k]) is type(v):
                into[k] = v


def remove_watch_of(d):
    """Remove Watch App as a record, settings or request `d` says it: before
    the two switches were split Remove extensions took the watch app with
    it, so a `d` without remove_watch reads it as that switch. The one
    place this old shape is read (ucoooa, 2026-12-27)."""
    if not isinstance(d, dict):
        return False
    return d.get("remove_watch") is True if "remove_watch" in d else d.get("remove_extensions") is True


def settings():
    return normalized_settings(read_json(path("settings.json")))


def normalized_settings(saved):
    s = json.loads(json.dumps(DEFAULTS))
    if saved is not None:
        _merge(s, json.loads(json.dumps(saved)))
        # Up to 1.4.4 Use main profile was on unless turned off (`main_profile`): off stays off.
        if isinstance(saved, dict) and "install_main_profile" not in saved and saved.get("main_profile") is False:
            s["install_main_profile"] = "off"
        if isinstance(saved, dict) and "remove_watch" not in saved:
            s["remove_watch"] = remove_watch_of(saved)
    return s


def save_settings(patch):
    with _settings_lock:
        s = settings()
        _merge(s, patch)
        write_private(path("settings.json"), json.dumps(s))
