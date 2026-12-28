"""Integration checks. Everything is synthetic, including the local Git repository."""

import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tvkb.db import Workspace
from tvkb.workspace import init, register, save


class PipelineTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home, self.raw = root / "workspace", root / "sources"
        self.raw.mkdir()
        self.source = {"id": "primary", "root": str(self.raw), "include": ["*"]}
        self.spec = {
            "packages": [{"name": "package-a", "sources": [self.source]}, {"name": "package-b"}]
        }
        init(self.home, self.spec)
        register(self.home, "lee")
        self.w = Workspace(self.home)

    def update_config(self, **options):
        self.source.update(options)
        save(self.home / "config.json", self.spec)

    def rows(self):
        with self.w.transaction() as db:
            return [dict(r) for r in db.execute("SELECT * FROM records ORDER BY path")]

    def test_edit_invalidates_version_then_delete_cascades(self):
        path = self.raw / "log.json"
        save(path, {"kind": "log", "title": "Playback", "body": "old", "refs": ["TASK-7"]})
        self.assertEqual(self.w.scan()["added"], 1)
        (first,) = self.rows()
        self.w.grant("me", first["id"], first["version"], "공유한 문구")
        (approved,) = self.rows()
        self.assertEqual(self.w.scan()["bytes"], 0)
        self.w.scan(force=True)
        self.assertEqual(self.rows(), [approved])
        save(path, {"kind": "log", "title": "Playback", "body": "new", "refs": ["TASK-8"]})
        with self.assertRaises(ValueError):
            self.w.grant("me", approved["id"], approved["version"], "stale")
        self.assertEqual(self.w.scan()["changed"], 1)
        (corrected,) = self.rows()
        self.assertFalse(corrected["statement"])
        self.assertNotEqual(corrected["version"], approved["version"])
        self.assertIn("new", corrected["payload"])
        self.assertNotIn("TASK-7", corrected["searchable"])
        path.unlink()
        self.assertEqual(self.w.scan()["removed"], 1)
        self.assertFalse(self.rows())
        with self.w.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM edges").fetchone()[0], 0)

    def test_quarantine_invalid_update_and_recover(self):
        path = self.raw / "event.json"
        save(path, {"kind": "test", "body": "prior"})
        self.w.scan()
        (previous,) = self.rows()
        self.w.grant("me", previous["id"], previous["version"], "prior approval")
        path.write_text("{", encoding="utf-8")
        self.assertEqual(self.w.scan()["errors"], 1)
        self.assertFalse(self.rows())
        save(path, {"kind": "test", "body": "prior"})
        self.assertEqual(self.w.scan()["errors"], 0)
        self.assertFalse(self.rows()[0]["statement"])

    def test_pinned_annotation_fails_closed_when_source_drifts(self):
        path = self.raw / "unit.c"
        path.write_bytes(b"int x;\nint y;\n")
        pin = hashlib.sha256(path.read_bytes()).hexdigest()
        anchor = {
            "anchor": "EXAMPLE-5",
            "line": 1,
            "end_line": 1,
            "kind": "code",
            "title": "x declaration",
        }
        self.update_config(
            pins={path.name: pin}, windows={path.name: [[1, 1]]}, anchors={path.name: [anchor]}
        )
        self.assertEqual(self.w.scan()["code_lines"], 1)
        self.assertIn("EXAMPLE-5", self.rows()[0]["payload"])
        path.write_bytes(b"int x;\nint z;\n")
        self.assertEqual(self.w.scan()["errors"], 1)
        self.assertFalse(self.rows())

    def test_over_budget_files_recent_log_and_window(self):
        (self.raw / "large.md").write_bytes(b"x" * 130)
        (self.raw / "unit.c").write_bytes(b"\n" * 31 + b'GST_WARNING ("x");\n')
        (self.raw / "status.log").write_bytes(b"ERROR prior\n" + b"filler\n" * 20 + b"ERROR latest\n")
        self.update_config(max_bytes=100, max_code_lines=5)
        self.assertEqual(self.w.scan()["errors"], 2)
        (recent,) = self.rows()
        self.assertIn("latest", recent["payload"])
        self.assertNotIn("prior", recent["payload"])
        self.update_config(windows={"unit.c": [[31, 32]]})
        self.assertEqual(self.w.scan()["code_lines"], 2)
        (code,) = [r for r in self.rows() if r["kind"] == "code"]
        self.assertEqual(json.loads(code["payload"])["line"], 32)

    def test_boundaries_and_redaction(self):
        for name in ("grading", "answers", "rehearsal", ".aws", "gold"):
            folder = self.raw / name
            folder.mkdir()
            (folder / "note.md").write_bytes(b"must-not-appear")
        outside = self.raw.parent / "hidden.md"
        outside.write_bytes(b"must-not-appear")
        (self.raw / "link.md").symlink_to(outside)
        (self.raw / "secrets.md").write_bytes(b"must-not-appear")
        (self.raw / "safe.md").write_bytes(b"check me@sample.org\n\npassword=must-not-appear")
        self.w.scan()
        rows = self.rows()
        self.assertTrue(rows)
        self.assertNotIn("must-not-appear", str(rows))
        self.assertNotIn("me@sample.org", str(rows))
        with self.assertRaises(ValueError):
            self.w.add(
                "me", {"package": "package-a", "kind": "log", "title": "case", "body": "token=example"}
            )
        with self.assertRaises(ValueError):
            self.w.grant("me", rows[0]["id"], rows[0]["version"], "password=example")

    @unittest.skipUnless(shutil.which("git"), "Git unavailable")
    def test_git_history_only_for_commits_entirely_in_scope(self):
        def git(*args):
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Tester",
                    "-c",
                    "user.email=fake@example.org",
                    "-c",
                    "commit.gpgsign=false",
                    "-c",
                    "core.hooksPath=/dev/null",
                    *args,
                ],
                cwd=self.raw,
                capture_output=True,
                check=True,
            )

        def commit(text, title):
            (self.raw / "note.md").write_text(text, encoding="utf-8")
            git("add", ".")
            git("commit", "-m", title)

        self.update_config(git=True, include=["note.md"])
        git("init", "-q")
        commit("one", "WORK-1 first")
        self.w.scan()
        self.assertEqual(self.w.scan()["bytes"], 0)
        (self.raw / "out.md").write_bytes(b"excluded text")
        commit("two", "WORK-2 mixed commit")
        self.w.scan()
        commit("three", "WORK-3 third")
        self.assertEqual(self.w.scan()["changed"], 2)
        rows = self.rows()
        self.assertEqual(
            {json.loads(r["payload"])["title"] for r in rows if r["kind"] == "change"},
            {"WORK-1 first", "WORK-3 third"},
        )
        self.assertNotIn("excluded text", str(rows))

    def test_authorization_and_revocation(self):
        from tvkb.query import item, state

        rid = self.w.add(
            "me",
            {
                "package": "package-a",
                "kind": "decision",
                "title": "PrivateTitle",
                "body": "PrivateBody",
                "build": "PrivateBuild",
                "run": "PrivateRun",
                "refs": ["RESTRICTED-601"],
            },
        )
        version = item(self.w, "me", rid)["item"]["version"]
        self.assertEqual(state(self.w, "lee")["total"], 0)
        with self.assertRaises(ValueError):
            item(self.w, "lee", rid)
        with self.assertRaises(ValueError):
            self.w.grant("lee", rid, version, "wrong owner")
        self.w.grant("me", rid, version, "공유 경계 확인")
        with self.assertRaises(ValueError):
            self.w.grant("me", rid, version, "stale edit")
        shared = state(self.w, "lee", scope="team")
        (approved,) = shared["items"]
        self.assertEqual(approved["statement"], "공유 경계 확인")
        self.assertNotEqual(approved["id"], rid)
        view = item(self.w, "lee", approved["id"], scope="team")
        for private in (
            "PrivateTitle",
            "PrivateBody",
            "PrivateBuild",
            "PrivateRun",
            "RESTRICTED-601",
            rid,
        ):
            self.assertNotIn(private, str(shared) + str(view))
            self.assertEqual(state(self.w, "lee", scope="team", q=private)["total"], 0)
        current = item(self.w, "me", rid)["item"]
        self.w.grant("me", rid, current["version"])
        self.assertEqual(state(self.w, "lee", scope="team")["total"], 0)
        with self.assertRaises(ValueError):
            item(self.w, "lee", approved["id"], scope="team")

    def test_team_source_deleted_before_next_scan(self):
        from tvkb.query import state

        path = self.raw / "record.md"
        path.write_bytes(b"source")
        self.w.scan()
        (first,) = self.rows()
        self.w.grant("me", first["id"], first["version"], "availability")
        self.assertEqual(state(self.w, "lee", scope="team")["total"], 1)
        path.unlink()
        self.assertEqual(state(self.w, "lee", scope="team")["total"], 0)

    def test_removed_reader_and_publisher(self):
        from tvkb.query import state

        (self.raw / "record.md").write_bytes(b"source")
        self.w.scan()
        (first,) = self.rows()
        self.w.grant("me", first["id"], first["version"], "availability")
        (self.home / "members" / "me.json").unlink()
        with self.assertRaises(ValueError):
            state(self.w, "me")
        self.assertEqual(state(self.w, "lee", scope="team")["total"], 0)

    def test_owner_reassignment_revokes_grant(self):
        from tvkb.query import state

        (self.raw / "record.md").write_bytes(b"source")
        self.w.scan()
        (first,) = self.rows()
        self.w.grant("me", first["id"], first["version"], "availability")
        self.update_config(owner="lee")
        with self.assertRaises(ValueError):
            state(self.w, "me")
        self.w.scan()
        self.assertEqual(state(self.w, "me")["total"], 0)
        self.assertEqual(state(self.w, "lee")["total"], 1)
        self.assertEqual(state(self.w, "me", scope="team")["total"], 0)

    def test_explicit_revert_drops_approval_and_requires_fresh_review(self):
        from tvkb.query import state

        save(self.raw / "fix.json", {"kind": "change", "change": "CH-37", "title": "candidate change"})
        self.w.scan()
        (row,) = self.rows()
        self.w.grant("me", row["id"], row["version"], "#sound 확인")
        rollback = self.raw / "rollback.json"
        save(rollback, {"kind": "change", "reverts": "CH-37", "title": "rollback"})
        self.w.scan()
        self.assertEqual(state(self.w, "lee", scope="team")["total"], 0)
        (held,) = [r for r in self.rows() if r["id"] == row["id"]]
        with self.assertRaises(ValueError):
            self.w.grant("me", held["id"], held["version"], "retry")
        rollback.unlink()
        self.w.scan()
        self.assertEqual(state(self.w, "lee", scope="team")["total"], 0)

    def test_join_only_on_explicitly_approved_topics(self):
        from tvkb.query import state

        for person, package in (("me", "package-a"), ("lee", "package-b")):
            rid = self.w.add(
                person,
                {
                    "package": package,
                    "kind": "test",
                    "title": "case",
                    "body": "#private Original",
                    "refs": ["WORK-9"],
                },
            )
            (row,) = [r for r in self.rows() if r["id"] == rid]
            self.w.grant(person, rid, row["version"], "#resume " + package)
        view = state(self.w, "me", scope="team", q="#resume")
        self.assertEqual(set(view["answer"]["sources"]), {i["id"] for i in view["items"]})
        self.assertNotIn("Original", str(view))
        self.assertNotIn("WORK-9", str(view))
        self.assertEqual(state(self.w, "lee", scope="team", q="#private")["total"], 0)
        (first,) = [r for r in self.rows() if r["owner"] == "me"]
        self.w.grant("me", first["id"], first["version"])
        self.assertIsNone(state(self.w, "lee", scope="team", q="#resume")["answer"])

    def test_related_evidence_requires_compatible_run_and_request(self):
        from tvkb.query import item

        base = {
            "kind": "log",
            "body": "received",
            "build": "IMAGE",
            "run": "R7",
            "request": "seq1",
            "refs": ["TASK-7"],
        }
        save(
            self.raw / "events.json",
            [
                dict(base, title="current"),
                dict(base, title="wrong-image", build="OTHER"),
                dict(base, title="wrong-run", run="R8"),
                dict(base, title="wrong-request", request="seq2"),
                dict(base, title="missing-image", build=""),
                dict(base, title="consistent"),
            ],
        )
        self.w.scan()
        (current,) = [r for r in self.rows() if json.loads(r["payload"])["title"] == "current"]
        answer = item(self.w, "me", current["id"])
        self.assertEqual([r["title"] for r in answer["related"]], ["consistent"])

    def test_inbox_mention_cannot_replace_a_missing_pinned_anchor(self):
        from tvkb.query import state

        path = self.raw / "unit.c"
        path.write_bytes(b"int reviewed;\nint not_in_scope;\n")
        pin = hashlib.sha256(path.read_bytes()).hexdigest()
        anchor = {
            "anchor": "EXAMPLE-5",
            "line": 1,
            "end_line": 1,
            "kind": "code",
            "title": "declaration",
        }
        self.spec.update(
            mode="public",
            rules=[
                {
                    "terms": ["lookup"],
                    "require": ["EXAMPLE-5"],
                    "decision": "verified",
                    "reason": "evidence",
                    "steps": [],
                    "cautions": [],
                }
            ],
        )
        self.update_config(
            pins={path.name: pin}, windows={path.name: [[1, 1]]}, anchors={path.name: [anchor]}
        )
        self.w.scan()
        self.assertEqual(state(self.w, q="lookup")["answer"]["decision"], "verified")
        path.write_bytes(b"int changed;\n")
        self.w.add(
            "me",
            {
                "package": "package-a",
                "kind": "review",
                "title": "comment",
                "body": "reviewed",
                "refs": ["EXAMPLE-5"],
            },
        )
        result = state(self.w, q="lookup")
        self.assertNotEqual(result["answer"]["decision"], "verified")
        self.assertFalse(result["answer"]["sources"])
