"""Exercise a small synthetic spec and, when available, the pinned public patch."""

import gzip
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.seed_patch import seed_patch
from tvkb.__main__ import initialize
from tvkb.db import Workspace
from tvkb.extract import extract
from tvkb.query import item, state
from tvkb.workspace import save


class PatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pkg = Path(tmp.name)
        d = pkg / "srpm"
        d.mkdir()
        self.spec = d / "package.spec"
        self.spec.write_text(
            "Version: 2.1\nRelease: 5\nPatch7: foo.diff.gz\n%prep\n%patch7 -p1\n%build\n"
        )
        self.patch = d / "foo.diff.gz"
        self.target = pkg / "driver.c"
        self.target.write_text("int\ndriver_set (void)\n{\n  return 42;\n}\n")
        self.diff = b"""From: example <name@example.org>
Subject: Stored contact author@example.org
diff --git a/driver.c b/driver.c
--- a/driver.c
+++ b/driver.c
@@ -1,1 +1,5 @@
 int
+driver_set (void)
+{
+  return 42;
+}
"""
        self.patch.write_bytes(gzip.compress(self.diff))

    def card(self):
        return seed_patch(self.spec, 7, "driver.c", "driver_set")

    def test_nonmedia_with_no_prose_or_code_export(self):
        raw = json.dumps(self.card())
        self.assertNotIn("example.org", raw)
        self.assertNotIn("return 42", raw)
        (row,) = extract("change.json", raw, "nonmedia")
        self.assertEqual(row["kind"], "change")
        self.assertEqual(row["facts"]["target"], "driver.c:2")
        self.assertEqual(row["facts"]["symbol"], "driver_set")
        self.assertEqual(
            row["facts"]["revision"], "sha256:" + hashlib.sha256(self.patch.read_bytes()).hexdigest()
        )

    def test_wrong_or_ambiguous_diff(self):
        for text in (
            self.diff.replace(b"+++ b/driver.c", b"+++ b/other.c"),
            self.diff.replace(b"+++ b/driver.c\n", b""),
            self.diff + self.diff,
            self.diff.replace(b"+driver_set", b"+driver_setup"),
        ):
            self.patch.write_bytes(gzip.compress(text))
            with self.assertRaises(ValueError):
                self.card()

    def test_hunk_drift(self):
        self.target.write_text(self.target.read_text().replace("42", "23"))
        with self.assertRaises(ValueError):
            self.card()

    def test_no_unconditional_apply(self):
        text = self.spec.read_text()
        for replacement in ("#%patch7 -p1", "%if 0\n%patch7 -p1\n%endif", "%patch7 -p0"):
            self.spec.write_text(text.replace("%patch7 -p1", replacement))
            with self.assertRaises(ValueError):
                self.card()


@unittest.skipUnless(os.environ.get("TVKB_TIZEN_ROOT"), "공개 소스 경로 필요")
class PublicPatch(unittest.TestCase):
    def test_patch_matches_tv_get(self):
        base = Path(os.environ["TVKB_TIZEN_ROOT"]).resolve()
        card = seed_patch(
            base / "gstreamer/srpm/gstreamer.spec",
            0,
            "subprojects/gstreamer/gst/gstelementfactory.c",
            "gst_element_factory_get",
        )
        self.assertTrue(card["target"].endswith(":1338"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / "world"
            initialize(home, "public", base)
            w = Workspace(home)
            source = root / "changes"
            save(source / "patch.json", card)
            pkg = next(p for p in w.spec["packages"] if p["name"] == "gstreamer")
            pkg["sources"].append(
                {"id": "patches", "owner": "me", "root": str(source), "include": ["patch.json"]}
            )
            save(w.conf, w.spec)
            self.assertEqual(w.scan()["errors"], 0)
            (patch,) = state(w, kind="change")["items"]
            self.assertTrue(
                any(
                    row["facts"].get("anchor") == "TV-GET"
                    for row in item(w, "me", patch["id"])["related"]
                )
            )
