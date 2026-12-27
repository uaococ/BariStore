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
        state.account = ""
        state.save_settings({"account": ""})
        install.save_installed([])

    def apple(self, email, password, ask, status):
        if password == "wrong":
            raise gsa.LoginError("no")
        return type("Gs", (), {"route": ("https://a.example", None)})(), gsa.Account(email=email, adsid="1")

    def portal(self, gs, account, tv=False):
        team = portal.Team(self.teams[account.email], account.email[:3], "free", True)
        return type("P", (), {"teams": lambda self: [team]})()

    def both(self):
        with patch.object(gsa, "_save_route"):
            self.app.add_account(ONE, "right")
            self.app.add_account(TWO, "right")
        by = {k.account.email: k.id for k in accounts.listed()}
        return by[ONE], by[TWO]

    def test_added_and_in_use(self):
        first, second = self.both()
        self.assertEqual((state.account, accounts.chosen()), (second, second))
        self.assertTrue(all(len(x)==16 for x in (first,second)))
        s = self.app.snapshot()
        self.assertEqual(sorted((k["email"], k["team"], k["used"]) for k in s["accounts"]),
                         sorted([(ONE, "TEAM1", False), (TWO, "TEAM2", True)]))
        self.assertEqual((s["setup"]["email"], s["setup"]["team"]), (TWO, "TEAM2"))
        self.app.use_account(first)
        self.assertEqual(self.app.snapshot()["setup"]["email"], ONE)
        self.assertEqual(app_mod.App().snapshot()["setup"]["email"], ONE, "kept over a start")
        with self.assertRaises(app_mod.TaskError):
            self.app.use_account("0" * 16)
        with patch.object(gsa, "_save_route"):
            self.app.add_account(TWO, "right")
        self.assertEqual(len(accounts.listed()), 2, "one that is here is signed in again")
        self.assertEqual(accounts.chosen(), second)

    def test_adding_one_keeps_the_shown_account_until_it_is_in(self):
        with patch.object(gsa, "_save_route"):
            self.app.add_account(ONE, "right")
            seen = []
            real = self.apple
            def during(email, password, ask, status):
                seen.append(self.app.snapshot()["setup"]["email"])
                return real(email, password, ask, status)
            with patch.object(gsa, "login", side_effect=during):
                self.app.add_account(TWO, "right")
        self.assertEqual(seen, [ONE], "not an empty signed-out page while the second signs in")
        self.assertEqual(self.app.snapshot()["setup"]["email"], TWO)

    def test_a_sign_in_that_fails_changes_nothing(self):
        with patch.object(gsa, "_save_route"):
            self.app.add_account(ONE, "right")
        with self.assertRaises(gsa.LoginError):
            self.app.add_account(TWO, "wrong")
        self.assertEqual([k.account.email for k in accounts.listed()], [ONE])
        self.assertEqual(len(os.listdir(state.path(accounts.DIR))), 1)
        self.assertEqual(self.app.snapshot()["setup"]["email"], ONE)

    def test_each_app_with_its_own(self):
        first, second = self.both()
        install.save_installed([install.Installed(bundle_id=b, name=b, team=t, signed_by_id=True, expires=int(time.time()) + 9)
                                for b, t in (("a", "TEAM1"), ("b", "TEAM2"), ("c", "GONE"))])
        a, b, c = install.installed()
        self.assertEqual([self.app.account_of(e) for e in (a, b, c)], [first, second, second])
        worked = []

        def job(signer=""):
            worked.append(state.account)
            return app_mod.Job(None, None, None, "udid", "iPhone")
        self.app.job = job
        self.app.refresh_apple = lambda job, entries, report: worked.append([e.name for e in entries])
        self.app.finish = lambda job: ""
        task = self.run_task(lambda x: x.refresh_all())
        self.assertEqual(worked, [first, ["a"], second, ["b"]], task)
        self.assertEqual(task["apps"]["c"], "failed")
        self.assertEqual((state.account, self.app.snapshot()["setup"]["email"]), (second, TWO), "the one in use again")
        worked.clear()
        of, made = self.app.jobs()
        self.assertIs(of(a), of(a))
        self.assertIsNot(of(a), of(b))
        self.assertEqual((worked, len(made)), ([first, second], 2))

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
        self.assertEqual((s["setup"]["email"], [k["email"] for k in s["accounts"]]), (ONE, [ONE]))
        with patch.object(gsa, "_save_route"):
            self.app.add_account(TWO, "right")
        self.app.sign_out()
        self.app.sign_out()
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

    def test_install_picks_its_account(self):
        first, second = self.both()
        self.app.install_as("apple", first)
        self.assertEqual((state.account, accounts.chosen()), (first, second),
                         "the picked one works for the install, the one shown stays")
        self.app.install_as("some-serial", second)
        self.assertEqual(state.account, first, "a certificate install picks no account")
        with self.assertRaises(app_mod.TaskError):
            self.app.install_as("apple", "0" * 16)

    def test_none_of_them_is_in_the_log(self):
        self.both()
        text = doctor.public(self.app, "%s and %s of TEAM1 and TEAM2" % (ONE, TWO))
        for word in (ONE, TWO, "TEAM1", "TEAM2"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main(verbosity=1)
