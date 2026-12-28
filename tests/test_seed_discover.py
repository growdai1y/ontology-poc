"""Scope and selection checks for unreviewed discovery candidates."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.seed_discover import MAX_BYTES, MAX_CODE, discover
from tvkb.db import Workspace
from tvkb.query import state
from tvkb.workspace import init, save


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = Path(work.name).resolve()
        self.inputs = self.home / "inputs"
        self.module = self.inputs / "power"
        self.module.mkdir(parents=True)
        save(
            self.inputs / "inventory.json",
            {
                "packages": [
                    {"name": "power", "version": "dev.2"},
                    {"name": "display", "version": "dev.4"},
                ]
            },
        )

    def run_probe(self):
        return discover(self.inputs, ["power"], ["Standby"], ["ENTER_IDLE"])

    def test_import_rejects_stale_and_unmatched_source(self):
        source = self.module / "standby.c"
        source.write_text(
            "void on_standby(void) {\n  switch (phase) {\n    case ENTER_IDLE: break;\n  }\n}\n"
        )
        (self.module / "meson.build").write_text("library('standby', 'standby.c')\n")
        (self.module / "other.c").write_text("case ENTER_IDLE:")
        (self.module / "evaluation").mkdir()
        (self.module / "evaluation" / "standby.c").write_text("case ENTER_IDLE:")
        (self.module / "standby.h").symlink_to(self.module / "other.c")
        other = self.inputs / "display"
        other.mkdir()
        (other / "standby.c").write_text("case ENTER_IDLE:")
        allowed = {source, self.module / "meson.build", self.inputs / "inventory.json"}
        actual_open = Path.open

        def guarded(path, *args, **kwargs):
            self.assertIn(path, allowed)
            return actual_open(path, *args, **kwargs)

        with patch.object(Path, "open", guarded):
            spec, report = self.run_probe()
        p = report["packages"][0]
        self.assertEqual(report["inventory"], 2)
        self.assertEqual((p["opened"], p["opened_code"], p["not_opened"]), (2, 1, 1))
        self.assertNotIn("rules", spec)
        src = spec["packages"][0]["sources"][0]
        self.assertNotIn("anchors", src)
        self.assertTrue(src["pins"]["standby.c"])
        self.assertEqual(src["windows"]["standby.c"], [[1, 5]])
        home = self.home / "kb"
        init(home, spec)
        w = Workspace(home)
        self.assertEqual(w.scan()["errors"], 0)
        self.assertIsNone(state(w, q="Standby")["answer"])
        source.write_text("changed")
        self.assertEqual(w.scan()["errors"], 1)

    def test_bound_and_unknowns(self):
        for n in range(MAX_CODE + 2):
            (self.module / f"standby{n}.cc").write_text("case ENTER_IDLE:\n" * 5000)
        (self.module / "standby.c").write_text("x" * (MAX_BYTES + 1))
        _, report = self.run_probe()
        p = report["packages"][0]
        self.assertEqual(p["code_matches"], MAX_CODE + 3)
        self.assertEqual(p["opened_code"], MAX_CODE - 1)
        self.assertLessEqual(p["code_lines"], p["opened_code"] * 600)
        cfg, stats = discover(self.inputs, ["power"], ["other"], ["STOP"])
        self.assertEqual(stats["packages"][0]["opened"], 0)
        self.assertEqual(cfg["packages"][0]["sources"], [])
        self.assertNotIn("case ENTER_IDLE", str(report))
        with self.assertRaises(ValueError):
            discover(self.inputs, ["../outside"], ["Standby"], [])

    def test_no_traversal_outside_selected_root(self):
        block = self.module / "cache"
        block.mkdir()
        (block / "standby.c").write_text("case ENTER_IDLE:")
        with patch("tools.seed_discover.MAX_ENTRIES", 1):
            _, report = self.run_probe()
        p = report["packages"][0]
        self.assertTrue(p["truncated"])
        self.assertEqual(p["opened"], 0)
