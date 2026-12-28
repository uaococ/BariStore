"""More than one Apple ID (accounts.py): each app is renewed with the one that signed it, a sign-in that fails leaves
everything as it was, and signing out of one leaves the others.

    python3 -I tests/test_accounts.py"""

import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402,F401
from baristore import accounts, app as app_mod, doctor, install, state  # noqa: E402
from baristore.apple import gsa, portal  # noqa: E402

ONE, TWO = "one@example.com", "two@example.com"


class Accounts(unittest.TestCase):
    def setUp(self):
        self.app = app_mod.App()
        self.app.online = lambda need=False: None
        self.app.step = lambda text: None
        self.addCleanup(self.clean)
        self.teams = {ONE: "TEAM1", TWO: "TEAM2"}
        for p in (patch.object(gsa, "login", side_effect=self.apple), patch.object(portal, "Portal", self.portal)):
            p.start()
            self.addCleanup(p.stop)

    def clean(self):
        for k in accounts.listed():
            accounts.forget(k.id)
        state.remove_tree(state.path(accounts.DIR))
        install.save_installed([])

    def apple(self, ident, email, password, ask, status):
        if password == "wrong":
            raise gsa.LoginError("no")
        return (type("Gs", (), {"route": ("https://a.example", None)})(),
                gsa.Account(email=email, adsid="1", ident=ident))

    def portal(self, gs, account, tv=False):
        team = portal.Team(self.teams[account.email], account.email[:3], "free", True)
        return type("P", (), {"teams": lambda self: [team]})()

    def both(self):
        with patch.object(gsa, "_save_route"):
            self.app.add_account(ONE, "right")
            self.app.add_account(TWO, "right")
        by = {k.account.email: k.id for k in accounts.listed()}
        return by[ONE], by[TWO]

    def test_added_and_none_is_current(self):
        first, second = self.both()
        self.assertTrue(all(len(x)==16 for x in (first,second)))
        s = self.app.snapshot()
        self.assertEqual(sorted((k["email"], k["team"]) for k in s["accounts"]),
                         sorted([(ONE, "TEAM1"), (TWO, "TEAM2")]))
        self.assertNotIn("account", state.settings(), "no current account is kept")
        self.assertFalse(any("used" in k for k in s["accounts"]))
        with self.assertRaises(app_mod.TaskError):
            self.app.require_account("0" * 16)
        self.assertFalse(hasattr(state, "account"), "no current account is kept anywhere")
        with patch.object(gsa, "_save_route"):
            self.app.add_account(TWO, "right")
        self.assertEqual(len(accounts.listed()), 2, "one that is here is signed in again")

    def test_adding_one_keeps_the_first_until_it_is_in(self):
        with patch.object(gsa, "_save_route"):
            self.app.add_account(ONE, "right")
            seen = []
            real = self.apple
            def during(ident, email, password, ask, status):
                seen.append([k["email"] for k in self.app.snapshot()["accounts"]])
                return real(ident, email, password, ask, status)
            with patch.object(gsa, "login", side_effect=during):
                self.app.add_account(TWO, "right")
        self.assertEqual(seen, [[ONE]], "the first stays signed in while the second signs in")
        self.assertEqual(sorted(k["email"] for k in self.app.snapshot()["accounts"]), sorted([ONE, TWO]))

    def test_a_sign_in_that_fails_changes_nothing(self):
        with patch.object(gsa, "_save_route"):
            self.app.add_account(ONE, "right")
        with self.assertRaises(gsa.LoginError):
            self.app.add_account(TWO, "wrong")
        self.assertEqual([k.account.email for k in accounts.listed()], [ONE])
        self.assertEqual(len(os.listdir(state.path(accounts.DIR))), 1)
        self.assertEqual([k["email"] for k in self.app.snapshot()["accounts"]], [ONE])

    def test_each_app_with_its_own(self):
        first, second = self.both()
        install.save_installed([install.Installed(bundle_id=b, name=b, team=t, signed_by_id=True, expires=int(time.time()) + 9)
                                for b, t in (("a", "TEAM1"), ("b", "TEAM2"), ("c", "GONE"))])
        a, b, c = install.installed()
        self.assertEqual([self.app.account_of(e) for e in (a, b, c)], [first, second, ""])
        worked = []

        def job(signer="", account="", download=False):
            worked.append(account)
            return app_mod.Job(None, None, None, "udid", "iPhone", ident=account)
        self.app.job = job
        self.app.refresh_apple = lambda job, entries, report: worked.append([e.name for e in entries])
        self.app.finish = lambda job: ""
        task = self.run_task(lambda x: x.refresh_all())
        # Each app with its own account, in the accounts' own (folder) order.
        self.assertEqual({(worked[i], tuple(worked[i + 1])) for i in (0, 2)},
                         {(first, ("a",)), (second, ("b",))}, task)
        self.assertEqual(task["apps"]["c"], "failed")
        worked.clear()
        of, made = self.app.jobs()
        self.assertIs(of(a), of(a))
        self.assertIsNot(of(a), of(b))
        self.assertEqual((sorted(worked), len(made)), (sorted([first, second]), 2))

    def run_task(self, job):
        self.assertTrue(self.app.spawn("Refreshing all apps", None, job))
        with self.app.busy_lock:        # let go once the task ended
            return self.app.snapshot()["task"]

    def test_signed_out_of_one(self):
        first, second = self.both()
        folder = os.path.dirname(state.mine("x", second))
        self.assertTrue(os.path.isdir(folder))
        self.app.sign_out(second)
        self.assertFalse(os.path.exists(folder))
        s = self.app.snapshot()
        self.assertEqual([k["email"] for k in s["accounts"]], [ONE])
        self.assertTrue(s["setup"]["signed_in"])
        with patch.object(gsa, "_save_route"):
            self.app.add_account(TWO, "right")
        for k in list(accounts.listed()):
            self.app.sign_out(k.id)
        s = self.app.snapshot()
        self.assertEqual((s["setup"]["signed_in"], s["accounts"]), (False, []))

    def test_app_ids_left_kept_per_account_and_overwritten(self):
        first, second = self.both()
        self.assertEqual([k["app_ids"] for k in self.app.snapshot()["accounts"]], [None, None])
        accounts.keep_app_ids(first, 3, 10, True)
        accounts.keep_app_ids(second, 9, 10, True)
        by = {k["email"]: k["app_ids"] for k in self.app.snapshot()["accounts"]}
        self.assertEqual(by, {ONE: {"left": 3, "max": 10, "free": True},
                              TWO: {"left": 9, "max": 10, "free": True}})
        accounts.keep_app_ids(first, 2, 10, True)
        self.assertEqual(accounts.app_ids(first)["left"], 2, "the latest answer overwrites")
        self.assertTrue(os.path.isfile(state.mine("app-ids.json", first)))

    def test_app_id_table_is_split_per_account(self):
        first, second = self.both()
        asked = []
        self.app.apple = lambda ident: (asked.append(ident), (None, None))[1]
        self.app.team_checked = lambda ident, apple: portal.Team(
            "TEAM1" if ident == first else "TEAM2", "Me", "free", True)
        self.app.device = lambda: (_ for _ in ()).throw(RuntimeError("no device"))
        class FakePortal:
            def __init__(self, gs, account):
                pass
            def app_ids(self, team):
                return [portal.AppId("1", "com.example." + team, team, {}, 0)]
        with patch.object(portal, "Portal", FakePortal):
            self.app.load_app_ids(first)
            table = self.app.snapshot()["app_ids"]
            self.assertEqual(list(table), [first], "asking one account writes only its own place")
            self.app.load_app_ids(second)
            self.app.load_app_ids(first)
        table = self.app.snapshot()["app_ids"]
        self.assertEqual(sorted(table), sorted([first, second]))
        self.assertEqual(table[first]["list"][0]["identifier"], "com.example.TEAM1")
        self.assertEqual(table[second]["list"][0]["identifier"], "com.example.TEAM2")
        self.assertEqual(asked, [first, second, first])
        # Signing out of one drops only its own place; the other's stays shown.
        self.app.sign_out(second)
        self.assertEqual(list(self.app.snapshot()["app_ids"]), [first])

    def test_install_picks_its_account(self):
        first, second = self.both()
        self.assertEqual(self.app.install_account("apple", first), first, "the picked one works for the install")
        self.assertEqual(self.app.install_account("apple", second), second)
        self.assertNotIn("account", state.settings(), "and none becomes current")
        self.assertEqual(self.app.install_account("some-serial", second), "", "a certificate install picks no account")
        with self.assertRaises(app_mod.TaskError):
            self.app.install_account("apple", "0" * 16)

    def test_none_of_them_is_in_the_log(self):
        self.both()
        text = doctor.public(self.app, "%s and %s of TEAM1 and TEAM2" % (ONE, TWO))
        for word in (ONE, TWO, "TEAM1", "TEAM2"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main(verbosity=1)
