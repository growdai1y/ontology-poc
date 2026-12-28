"""One-command operation across a new package, private activity feeds and live updates."""

import json
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.request import Request, urlopen

from tools.operate import Blocked, prepare
from tvkb.query import state
from tvkb.workspace import disable, save


class OperationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "private"
        self.profile = self.base / "run.json"
        self.data = {
            "root": "tree",
            "packages": ["power"],
            "symbols": ["standby"],
            "terms": ["ENTER_IDLE"],
            "feeds": [
                {"package": "power", "id": "trial", "owner": "qa", "root": "qa", "include": ["*.json"]}
            ],
        }
        save(self.profile, self.data)
        self.tree = self.base / "tree"
        save(self.tree / "inventory.json", {"packages": [{"name": "power", "version": "lab.2"}]})
        self.src = self.tree / "power" / "standby.c"
        self.src.parent.mkdir()
        self.src.write_text("void on_standby(void) { /* ENTER_IDLE */ }\n")
        self.row = self.base / "qa" / "trial.json"
        self.event = {"kind": "test", "title": "local only", "body": "power check"}
        save(self.row, self.event)

    def open(self):
        op = prepare(self.home, self.profile)
        op.scan()
        return op

    def test_no_approval_or_cross_owner_results(self):
        op = self.open()
        candidate = state(op)["items"][0]
        self.assertEqual(candidate["kind"], "code")
        self.assertFalse(state(op, q="local only")["items"])
        self.assertFalse(state(op, "qa", scope="team")["items"])
        with self.assertRaisesRegex(Blocked, "검토 전"):
            op.grant("me", candidate["id"], candidate["version"], "publish")
        self.assertEqual(op.summary["shared"], 0)
        self.assertNotIn("local only", json.dumps(op.summary))
        with patch("tools.operate.discover", side_effect=AssertionError("must not rediscover")):
            self.assertEqual(self.open().summary["scan"]["bytes"], 0)
        save(self.row, {**self.event, "body": "changed"})
        self.assertEqual(op.scan()["changed"], 1)
        self.assertEqual(state(op, "qa")["items"][0]["body"], "changed")

    def test_stale_pin_or_profile_stops_reads(self):
        op = self.open()
        self.src.write_text("changed\n")
        with self.assertRaises(Blocked):
            state(op, "qa")
        with self.assertRaises(Blocked):
            self.open()
        self.assertEqual(json.loads((self.home / "config.json").read_text())["mode"], "local")
        self.data["feeds"][0]["owner"] = "me"
        save(self.profile, self.data)
        with self.assertRaisesRegex(Blocked, "변경된"):
            self.open()

    def test_scope_must_match_manifest(self):
        self.open()
        spec = json.loads((self.home / "config.json").read_text())
        spec["packages"][0]["version"] = "other"
        scope = self.base / "reviewed.json"
        save(scope, spec)
        with self.assertRaisesRegex(Blocked, "명세"):
            prepare(self.base / "second", self.profile, scope=scope)

    def test_invalid_feed_can_recover_without_exposing_raw_text(self):
        self.row.write_text("{malformed-private-body")
        op = self.open()
        self.assertEqual(op.summary["status"], "degraded")
        self.assertEqual(op.summary["check_owners"], ["qa"])
        self.assertNotIn("malformed-private-body", str(op.summary))
        self.assertEqual(state(op, "qa")["total"], 0)
        save(self.row, self.event)
        op.scan()
        self.assertEqual(op.summary["status"], "active")
        self.assertEqual(state(op, "qa")["total"], 1)

    def test_no_overwrite_no_disabled_account_recreation(self):
        self.open()
        disable(self.home, "qa")
        with self.assertRaisesRegex(Blocked, "차단된"):
            self.open()
        self.assertFalse((self.home / "members/qa.json").exists())
        other = self.base / "other"
        save(other / "config.json", {"keep": True})
        with self.assertRaisesRegex(Blocked, "비어"):
            prepare(other, self.profile)
        self.assertEqual(json.loads((other / "config.json").read_text()), {"keep": True})

    def test_overlapping_feeds_are_rejected_before_discovery(self):
        self.data["feeds"].append({**self.data["feeds"][0], "id": "second", "owner": "me"})
        save(self.profile, self.data)
        with (
            patch("tools.operate.discover", side_effect=AssertionError("unauthorized traversal")),
            self.assertRaisesRegex(Blocked, "분리"),
        ):
            self.open()

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_git_monitor_is_opt_in_and_owner_only(self):
        folder = self.base / "checkout"
        folder.mkdir()

        def git(*args):
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    "-c",
                    "core.hooksPath=/dev/null",
                    *args,
                ],
                cwd=folder,
                check=True,
                capture_output=True,
            )

        git("init", "-q")
        self.data["feeds"].append(
            {
                "id": "history",
                "package": "power",
                "owner": "qa",
                "root": "checkout",
                "include": ["driver.c"],
                "git": True,
            }
        )
        save(self.profile, self.data)
        for step in (1, 2):
            (folder / "driver.c").write_text(f"int value = {step};\n")
            git("add", "driver.c")
            git("commit", "-m", f"WORK-{step} change")
            if step == 1:
                op = self.open()
            else:
                op.scan()
            self.assertEqual(state(op, "qa", kind="change")["total"], step)
            self.assertFalse(state(op, "me", q="WORK-")["items"])
            self.assertFalse(state(op, "me", scope="team")["items"])

    def test_1001_eligible_files_keep_existing_approval_and_degrade_once(self):
        # trial.json sorts last. An older implementation displaced it silently.
        folder = self.row.parent
        for i in range(1, 1000):
            (folder / f"{i:04d}.json").write_text('{"kind":"log","title":"sample"}')
        (folder / "not-authorized.dat").write_text("not an activity")
        op = self.open()
        self.assertEqual(op.summary["status"], "active")
        self.assertEqual(op.summary["scan"]["skipped"], 1)
        self.assertEqual(op.summary["scan"]["over_limit"], 0)
        row = state(op, "qa", kind="test")["items"][0]
        op.grant("qa", row["id"], row["version"], "approved statement")
        save(folder / "0000.json", {**self.event, "title": "late addition"})
        script = Path(__file__).resolve().parents[1] / "tools/operate.py"
        cmd = [
            sys.executable,
            str(script),
            "--profile",
            str(self.profile),
            "--home",
            str(self.home),
            "--once",
        ]
        attempt = subprocess.run(cmd, capture_output=True, text=True, timeout=12, check=False)
        self.assertEqual(attempt.returncode, 1)
        report = json.loads(attempt.stdout)
        self.assertEqual(report["status"], "degraded")
        self.assertEqual(report["scan"]["skipped"], 2)
        self.assertEqual(report["scan"]["over_limit"], 1)
        self.assertEqual(report["scan"]["errors"], 0)
        self.assertEqual(
            report["file_limits"], [{"source": "trial", "limit": 1000, "eligible": 1001, "unread": 1}]
        )
        self.assertIn("adjust_file_limit", report["actions"])
        self.assertEqual(report["check_owners"], ["qa"])
        self.assertEqual(report["shared"], 1)
        self.assertNotIn("late addition", attempt.stdout)
        self.assertEqual(state(op, "me", scope="team")["items"][0]["statement"], "approved statement")
        (folder / "0001.json").unlink()
        op.scan()
        self.assertEqual(op.summary["status"], "active")
        self.assertEqual(state(op, "qa", q="late")["total"], 1)
        self.assertEqual(op.summary["shared"], 1)

    def test_live_file_limit_and_recovery(self):
        # Keep skipped=1 while a disallowed file is replaced by an eligible overflow.
        self.data["feeds"][0]["max_files"] = 1
        save(self.profile, self.data)
        extra = self.row.parent / "extra.dat"
        save(extra, {**self.event, "title": "second"})
        script = Path(__file__).resolve().parents[1] / "tools/operate.py"
        cmd = [
            sys.executable,
            str(script),
            "--profile",
            str(self.profile),
            "--home",
            str(self.home),
            "--port",
            "0",
            "--interval",
            "1",
        ]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as svc:
            try:
                info = json.loads(svc.stdout.readline())
                self.assertEqual(info["status"], "active")
                token = json.loads((self.home / "members/qa.json").read_text())["token"]
                req = Request(info["url"] + "api/state", headers={"Authorization": "Bearer " + token})

                def wait_for(limit):
                    end = time.monotonic() + 7
                    while True:
                        with urlopen(req, timeout=3) as response:
                            result = json.load(response)
                        if result["stats"]["over_limit"] == limit:
                            return result
                        self.assertLess(time.monotonic(), end)
                        time.sleep(0.1)

                extra.rename(extra.with_suffix(".json"))
                limited = wait_for(1)
                self.assertGreater(limited["revision"], info["revision"])
                self.assertEqual(limited["items"][0]["title"], "local only")
                extra.with_suffix(".json").rename(extra)
                recovered = wait_for(0)
                self.assertGreater(recovered["revision"], limited["revision"])
                svc.terminate()
                output, _ = svc.communicate(timeout=5)
                lines = [json.loads(line) for line in output.splitlines()]
                self.assertEqual([row["status"] for row in lines], ["degraded", "active"])
                self.assertIn("adjust_file_limit", lines[0]["actions"])
                self.assertFalse(lines[1]["file_limits"])
            finally:
                if svc.poll() is None:
                    svc.terminate()

    def test_live_updates_and_stop(self):
        script = Path(__file__).resolve().parents[1] / "tools/operate.py"
        cmd = [sys.executable, str(script), "--profile", str(self.profile), "--home", str(self.home)]
        first = subprocess.run([*cmd, "--once"], capture_output=True, text=True, check=True, timeout=10)
        self.assertEqual(json.loads(first.stdout)["shared"], 0)
        with subprocess.Popen(
            [*cmd, "--port", "0", "--interval", "1"], stdout=subprocess.PIPE, text=True
        ) as svc:
            try:
                info = json.loads(svc.stdout.readline())
                self.assertNotIn("token", str(info))
                token = json.loads((self.home / "members/qa.json").read_text())["token"]
                req = Request(info["url"] + "api/state", headers={"Authorization": "Bearer " + token})
                save(self.row, {**self.event, "title": "new trial"})
                end = time.monotonic() + 8
                while True:
                    with urlopen(req, timeout=3) as response:
                        result = json.load(response)
                    if result["items"] and result["items"][0]["title"] == "new trial":
                        break
                    self.assertLess(time.monotonic(), end)
                    time.sleep(0.1)
                self.assertGreater(result["revision"], info["revision"])
                self.src.write_text("drift\n")
                output, _ = svc.communicate(timeout=8)
                self.assertEqual(svc.returncode, 2)
                self.assertEqual(json.loads(output.splitlines()[-1])["code"], "stale_source")
            finally:
                if svc.poll() is None:
                    svc.terminate()
