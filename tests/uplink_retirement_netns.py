"""Hosted CI only: real kernel route reconciliation, mocked timer and NM ownership."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from test_uplink_retirement_policy import policy

if (os.environ.get("GITHUB_ACTIONS") != "true"
        or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
        or os.geteuid() != 0 or len(sys.argv) != 2
        or os.readlink("/proc/self/ns/net") == sys.argv[1]):
    raise SystemExit("requires a fresh hosted CI network namespace")


def ip(*args):
    subprocess.run(["ip", *args], check=True)


ip("link", "add", "retire0", "type", "dummy")
ip("address", "add", "192.0.2.2/24", "dev", "retire0")
ip("link", "set", "retire0", "up")
ip("-4", "route", "add", "default", "via", "192.0.2.1", "dev", "retire0",
   "metric", "200", "proto", "static")
ip("-4", "route", "add", "default", "via", "192.0.2.1", "dev", "retire0",
   "metric", "5", "proto", "242")
ip("-4", "route", "add", "198.51.100.0/24", "dev", "retire0", "proto", "242")
ip("-4", "route", "add", "default", "via", "192.0.2.1", "dev", "retire0",
   "metric", "5", "proto", "242", "table", "1100")
before = subprocess.check_output(["ip", "-4", "-j", "route", "show", "table", "all"])
with tempfile.TemporaryDirectory() as directory:
    with patch.object(policy, "POLICY", Path(directory) / "retired.json"), \
         patch.object(policy, "timer_state", return_value=(True, True)), \
         patch.object(policy, "quiesce"), \
         patch.object(policy, "candidates", side_effect=lambda rows: [
             r for r in rows if not r["_owned"]]):
        try:
            policy.retire()
        except RuntimeError:
            pass
        else:
            raise AssertionError("unapproved override accepted")
        assert subprocess.check_output(
            ["ip", "-4", "-j", "route", "show", "table", "all"]) == before
        assert policy.retire("192.0.2.1", "retire0")
        assert policy.override(policy.routes()) is None
        assert not policy.retire()
import json
old = json.loads(before)
new = json.loads(subprocess.check_output(["ip", "-4", "-j", "route", "show", "table", "all"]))
expected = [r for r in old if not (r.get("dst") == "default" and
            r.get("metric") == 5 and r.get("table", "main") in ("main", 254))]
assert new == expected, (new, expected)
print("PASS: exact main-table override removed, ordinary default and unrelated protocol-242 routes preserved")
