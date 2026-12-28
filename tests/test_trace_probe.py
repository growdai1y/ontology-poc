"""The optional native test uses only a local public SDK and a new isolated directory."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from showcase import trace_probe


class TraceTests(unittest.TestCase):
    def test_existing_output_and_source_overlap_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            src = out / "src"
            src.mkdir()
            with self.assertRaises(FileExistsError):
                trace_probe.run(src, out)
            with self.assertRaises(ValueError):
                trace_probe.run(src, src / "new")
            self.assertEqual(list(src.iterdir()), [])

    def test_instrumentation_requires_known_probe(self):
        source = trace_probe.HERE / "probe/probe.c"
        trace_probe.compare.check(source)
        with self.assertRaises(ValueError):
            trace_probe.instrument(source.read_text().replace("segment(h,1.0);", ""))
        self.assertIn("start_recording();", trace_probe.instrument(source.read_text()))

    @unittest.skipUnless(
        os.environ.get("TVKB_TRACE_SOURCE"), "requires TVKB_TRACE_SOURCE and Linux SDK"
    )
    def test_linux_trace(self):
        src = Path(os.environ["TVKB_TRACE_SOURCE"])
        core = os.environ.get("TVKB_TRACE_CORE_BUILD")
        with tempfile.TemporaryDirectory() as root:
            out = Path(root) / "run"
            report = trace_probe.run(
                src,
                out,
                os.environ.get("CC", "cc"),
                Path(core) if core else None,
                with_eos=True,
                with_discont=True,
            )
            events = json.loads((out / "events.json").read_text())
            hits = json.loads((out / "hits.json").read_text())
            commands = json.loads((out / "compile_commands.json").read_text())
            self.assertEqual(len(commands), 4)
            self.assertEqual(
                report["builds"]["baseline"]["source_sha256"], trace_probe.digest(src / "gstaudiotp.c")
            )
            self.assertNotEqual(
                report["builds"]["baseline"]["source_sha256"],
                report["builds"]["size_only"]["source_sha256"],
            )
            for variant in ("baseline", "size_only"):
                files = report["builds"][variant]
                self.assertEqual(files["binary_sha256"], trace_probe.digest(out / variant / "probe"))
                self.assertEqual(files["core_sha256"], trace_probe.digest(files["core_library"]))
                if "ast_sha256" in files:
                    self.assertEqual(
                        files["ast_sha256"], trace_probe.digest(out / variant / "gstaudiotp.ast")
                    )
                for mode, site in (
                    ("plain", 257),
                    ("flush", None),
                    ("muted", None),
                    ("eos", 278),
                    ("discont", 408),
                ):
                    with self.subTest(variant=variant, mode=mode):
                        observed = report[variant][mode]
                        rows = [r for r in events if (r["variant"], r["mode"]) == (variant, mode)]
                        self.assertTrue(0 < len(rows) < 150)
                        self.assertEqual([r["seq"] for r in rows], list(range(1, len(rows) + 1)))
                        self.assertEqual(
                            {r["file"] for r in rows if r["kind"] == "gst"},
                            {"gstaudiotp.c", "gstpad.c", "gstbuffer.c"},
                        )
                        critical = [r for r in rows if r["level"] == "CRITICAL"]
                        self.assertEqual(len(critical), observed["critical"])
                        self.assertTrue(
                            all(
                                not r["function"] and r["line"] == 0 and not r["file"] for r in critical
                            )
                        )
                        matched = [
                            r
                            for r in hits
                            if (r["variant"], r["mode"], r["function"])
                            == (variant, mode, "gst_audiotp_push_silent_frame")
                        ]
                        self.assertEqual(
                            [(c["line"], c["count"]) for r in matched for c in r["callsites"]],
                            [(site, 3)] if site else [],
                        )
                        self.assertEqual(
                            observed["old_bytes"],
                            [1920 if variant == "size_only" else 0] * 3 if site else [],
                        )
                        if mode in ("eos", "discont"):
                            self.assertTrue(observed["no_forward_pcm"])
                            self.assertIsNone(observed["input_peak"])
                            self.assertIsNone(observed["output_peak"])
                            self.assertEqual(observed["queue_after_" + mode], 0 if mode == "eos" else 1)
                            self.assertEqual(observed["eos_seen"], int(mode == "eos"))
                        else:
                            self.assertTrue(observed["pcm_equal"])
                            self.assertEqual(observed["output_peak"], 0 if mode == "muted" else 1200)
