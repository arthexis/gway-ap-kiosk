"""Isolated retirement policy tests; no host systemctl or network mutations."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "scripts/ap/gway-uplink-recovery"
loader = importlib.machinery.SourceFileLoader("uplink_policy", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
policy = importlib.util.module_from_spec(spec)
loader.exec_module(policy)

APPROVED = ("192.0.2.1", "eth0")
NORMAL = {"dst": "default", "gateway": APPROVED[0], "dev": APPROVED[1],
          "metric": 200, "_owned": False}
OVERRIDE = dict(NORMAL, metric=5, protocol="242", flags=[], _owned=True)


class RetirementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "uplink-recovery-retired.json"
        for name, value in (("POLICY", self.path), ("trusted", lambda *a, **k: None)):
            p = patch.object(policy, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.rows = [NORMAL.copy(), OVERRIDE.copy()]
        self.state = (True, True)
        self.commands = []
        self.quiesces = 0
        for name, value in (("routes", lambda: self.rows),
                            ("candidates", lambda rows: [r for r in rows if not r["_owned"]]),
                            ("timer_state", lambda: self.state),
                            ("quiesce", self.quiesce),
                            ("checked", self.checked)):
            p = patch.object(policy, name, value)
            p.start()
            self.addCleanup(p.stop)

    def quiesce(self):
        self.quiesces += 1
        self.state = (False, False)

    def checked(self, args):
        self.commands.append(args)
        if args[0] == "ip":
            self.rows = [r for r in self.rows if not r["_owned"]]
        elif args[1] == "enable":
            self.state = (True, self.state[1] or "--now" in args)
        elif args[1] == "disable":
            self.state = (False, self.state[1])
        elif args[1] == "start":
            self.state = (self.state[0], True)
        elif args[1] == "stop":
            self.state = (self.state[0], False)
        return ""

    def test_default_preserves_legacy_enablement(self):
        self.state = (False, False)
        self.assertTrue(policy.converge())
        self.assertEqual(self.state, (True, True))
        self.assertFalse(self.path.exists())
        self.assertFalse(policy.converge())

    def test_exact_approved_override_retired_and_reinstall_preserves_optout(self):
        self.assertTrue(policy.retire(*APPROVED))
        self.assertEqual(self.commands, [["ip", "-4", "route", "del", "default", "via",
                                          "192.0.2.1", "dev", "eth0", "metric", "5",
                                          "proto", "242", "table", "main"]])
        self.assertEqual(self.rows, [NORMAL])
        self.assertEqual(policy.read_policy()["phase"], "retired")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(policy.converge())
        self.assertFalse(policy.retire())
        self.assertEqual(self.state, (False, False))
        self.assertTrue(policy.restore())
        self.assertEqual(self.state, (True, True))
        self.assertFalse(self.path.exists())
        self.assertEqual(self.rows, [NORMAL])  # no stale route reinserted

    def test_unapproved_or_unrelated_route_never_mutated(self):
        for rows, approval in (
            ([NORMAL, OVERRIDE], (None, None)),
            ([NORMAL, OVERRIDE], ("192.0.2.2", "eth0")),
            ([NORMAL, dict(OVERRIDE, metric=6)], APPROVED),
            ([NORMAL, dict(OVERRIDE, nexthops=[])], APPROVED),
            ([OVERRIDE], APPROVED),
            ([NORMAL, OVERRIDE, dict(OVERRIDE, dev="wlan1")], APPROVED),
        ):
            with self.subTest(rows=rows, approval=approval):
                self.rows = rows
                with self.assertRaises(RuntimeError):
                    policy.retire(*approval)
                self.assertEqual(self.quiesces, 0)
                self.assertEqual(self.commands, [])
                self.assertFalse(self.path.exists())

    def test_fresh_optout_and_disabled_timer_restored(self):
        self.rows = [NORMAL.copy()]
        self.state = (False, False)
        self.assertTrue(policy.retire())
        self.assertTrue(policy.restore())
        self.assertEqual(self.state, (False, False))
        self.assertFalse(any(cmd[0] == "ip" for cmd in self.commands))

    def test_interrupted_retirement_is_durable_and_resume_idempotent(self):
        with patch.object(policy, "quiesce", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                policy.retire(*APPROVED)
        self.assertEqual(policy.read_policy()["phase"], "pending")
        with self.assertRaises(RuntimeError):
            policy.converge()
        self.assertTrue(policy.retire())
        self.assertEqual(policy.read_policy()["phase"], "retired")

    def test_pending_retirement_can_be_abandoned_without_route_mutation(self):
        with patch.object(policy, "quiesce", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                policy.retire(*APPROVED)
        self.assertTrue(policy.restore())
        self.assertEqual(self.rows, [NORMAL, OVERRIDE])
        self.assertFalse(any(cmd[0] == "ip" for cmd in self.commands))

    def test_interrupted_restore_retains_receipt(self):
        policy.retire(*APPROVED)
        with patch.object(policy, "checked", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                policy.restore()
        self.assertFalse(self.path.exists())
        self.assertTrue(policy.restore_journal().exists())
        self.assertTrue(policy.restore())
        self.assertEqual(self.state, (True, True))
        self.assertFalse(policy.restore_journal().exists())

    def test_late_unapproved_override_fails_closed(self):
        self.rows = [NORMAL.copy()]
        def raced():
            self.quiesce()
            self.rows.append(OVERRIDE.copy())
        with patch.object(policy, "quiesce", side_effect=raced):
            with self.assertRaises(RuntimeError):
                policy.retire()
        self.assertEqual(policy.read_policy()["phase"], "pending")
        self.assertEqual(self.commands, [])

    def test_marker_inhibits_direct_execution(self):
        self.path.write_text("{}")
        with patch.object(policy, "cycle") as cycle, patch("sys.argv", ["helper"]):
            self.assertEqual(policy.main(), 0)
            cycle.assert_not_called()

    def test_unit_conditions_and_installer_contract(self):
        root = SOURCE.parents[2]
        for suffix in ("service", "timer"):
            unit = (root / f"kiosk/systemd/gway-uplink-recovery.{suffix}").read_text()
            self.assertIn("ConditionPathExists=!/var/lib/gway-ap-kiosk/uplink-recovery-retired.json", unit)
        play = (root / "ansible/playbooks/install.yml").read_text()
        self.assertIn("kiosk_uplink_recovery_policy | default('preserve')", play)
        self.assertIn("not kiosk_ci_mode | bool and not ansible_check_mode", play)
        self.assertNotIn("name: Enable uplink recovery timer", play)


if __name__ == "__main__":
    unittest.main()
