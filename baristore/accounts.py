"""The Apple IDs BariStore signs with. An install picks which one signs it; each app is renewed with
the one that signed it (App.account_of), as another team's signature would make another app of it.

What an Apple ID keeps (its session, team, signing key, certificate list, anisette identities and how
many App IDs it had left when Apple was last asked) is under accounts/<id>/ for every one of them
(ucoooa, 2026-12-27: the old root files are not read; sign in again).
`state.mine` names a file of the one at work (`state.account`): there is no current or shown
account and settings keep none (ucoooa, 2026-12-27) -- a task or a page works with the account it
names (an install's pick, a refresh's signer, a card's own App IDs and certificates), in memory
alone, and a task ends back with the one it started with."""

import json
import os
import re

from . import state
from .apple import gsa

DIR = "accounts"


class Known:
    def __init__(self, ident, account, team):
        self.id, self.account, self.team = ident, account, team        # team: [id, name, "free" or "paid"]


def listed():
    """Every Apple ID signed in here."""
    try:
        names = sorted(n for n in os.listdir(state.path(DIR)) if re.fullmatch("[0-9a-f]{16}", n))
    except OSError:
        names = []
    out = []
    for ident in names:
        account = gsa.Account.load(ident)
        team = [x.strip() for x in state.read_text(state.mine("team", ident)).splitlines()]
        if account and team and team[0]:
            out.append(Known(ident, account, team))
    return out


def first():
    """The first Apple ID signed in, else "": the one at work before anything names
    another. It is not a current account: nothing shows or keeps it as chosen."""
    known = listed()
    return known[0].id if known else ""


def new(from_):
    """A folder for one more, with the anisette identities and the route of `from_`: Apple took them already, and a new
    identity is often refused (gsa.MISMATCH). The caller signs in into it, or forgets it."""
    ident = os.urandom(8).hex()
    os.makedirs(state.mine("", ident))
    if from_:
        folder = os.path.dirname(state.mine("x", from_))
        for name in os.listdir(folder):
            if name == "anisette-server" or name.startswith("anisette-") and name.endswith(".plist"):
                with open(os.path.join(folder, name), "rb") as f:
                    state.write_private(state.mine(name, ident), f)
    return ident


def app_ids(ident):
    """How many App IDs `ident` had left when Apple was last asked for them
    ({"left", "max", "free"}), kept in its own folder; None until then."""
    try:
        kept = json.loads(state.read_text(state.mine("app-ids.json", ident)) or "{}")
    except ValueError:
        return None
    if not isinstance(kept, dict) or not isinstance(kept.get("left"), int) or not isinstance(kept.get("max"), int):
        return None
    return {"left": kept["left"], "max": kept["max"], "free": kept.get("free") is True}


def keep_app_ids(ident, left, most, free):
    """Apple's latest answer for `ident`, over the one kept before."""
    try:
        state.write_private(state.mine("app-ids.json", ident),
                            json.dumps({"left": left, "max": most, "free": bool(free)}))
    except OSError:
        pass


def forget(ident):
    """Its whole folder: session, team, signing key, certificate list, identities."""
    if ident:
        state.remove_tree(os.path.dirname(state.mine("x", ident)))
