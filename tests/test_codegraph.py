"""Negative evidence is as important as a hit. Run with TVKB_EVIDENCE for the public build."""

import json
import os
from pathlib import Path
import tempfile
import unittest

from tvkb import query
from tvkb.__main__ import initialize
from tvkb.db import Workspace
from tvkb.workspace import register, save
from tvkb.codegraph import affected, changed_spans, connect, map_event
from tools.code_evidence import checked_stream, write_activities
from tools.code_report import render
from tools.code_lookup import impact, run_info


def fn(pkg, name, calls=(), usr=None):
    return dict(
        id=pkg + name,
        usr=usr or "c:@F@" + name,
        name=name,
        file="src/thing.c",
        package=pkg,
        calls=list(calls),
        sites=[dict(start=3, end=6, logger="emit", template="wake id=%d started")],
    )


def site(name, line, kind="call"):
    return dict(
        usr="c:@F@" + name,
        name=name,
        line=line,
        kind=kind,
        api="register" if kind == "callback" else name,
    )


class CodeGraph(unittest.TestCase):
    def setUp(self):
        self.fn = fn("one", "start")
        self.table = {"onestart": self.fn}
        self.lines = {("one", "src/thing.c"): ["example"] * 10}
        self.log = dict(file="thing.c", function="start", text="wake id=7 started", line=6)

    def lookup(self, **kwargs):
        return map_event({**self.log, **kwargs}, self.table, self.lines)

    def test_macro_includes_its_closing_line_but_not_next_site(self):
        self.assertEqual(self.lookup()["match_type"], "location")
        for bad in (
            dict(line=7),
            dict(function="stop"),
            dict(file="other/thing.c"),
            dict(text="started wake id=7"),
            dict(package="two"),
        ):
            self.assertEqual(self.lookup(**bad)["status"], "unresolved")
        self.assertEqual(self.lookup(line=0)["match_type"], "template")

    def test_gstreamer_pointer_format_and_assertion(self):
        self.fn["sites"][0]["template"] = "output %p\x07A with size %d"
        self.assertEqual(self.lookup(text="output buffer with size 42")["match_type"], "location")
        self.fn["sites"][0].update(logger="g_return_if_fail_warning", template="n >= size")
        e = self.lookup(file="", line=0, function="", text="start: assertion 'n >= size' failed")
        self.assertEqual((e["match_type"], e["raw_line"], e["line"]), ("assertion", 0, 3))
        self.assertEqual(self.lookup(text="start: assertion 'n > size' failed")["status"], "unresolved")

    def test_same_basename_and_duplicate_usr_must_not_choose_first(self):
        self.table["twostart"] = fn("two", "start")
        self.assertEqual(self.lookup()["status"], "ambiguous")
        self.assertEqual(self.lookup(package="one")["package"], "one")
        g = connect([dict(functions=[*self.table.values(), fn("third", "caller", [site("start", 9)])])])
        self.assertFalse(g[1])
        self.assertEqual(g[2][0]["reason"], "중복 정의")

    def test_reverse_cycle_callback_and_multiple_sites(self):
        g = connect(
            [
                dict(
                    functions=[
                        fn("core", "dispatch", [site("run", 12), site("run", 15)]),
                        fn("plugin", "run", [site("dispatch", 21)]),
                        fn("core", "init", [site("dispatch", 5, "callback")]),
                    ]
                )
            ]
        )
        paths = affected(g, "pluginrun")
        self.assertEqual(len(paths), 2)
        self.assertIn("12, 15", paths[0]["reason"])
        self.assertEqual([e["kind"] for e in paths[1]["links"]], ["callback", "call"])
        self.assertEqual(len(affected(g, "pluginrun", depth=1)), 1)

    def test_diff_delete_uses_old_site_and_unknown_outside_function(self):
        before = ["header", "removed", "unchanged"]
        after = ["header", "unchanged", "footer"]
        edits, unknown = changed_spans(
            before, after, [dict(id="x", start=2, end=2)], [dict(id="y", start=2, end=2)]
        )
        self.assertEqual(edits, {"x": [dict(side="before", line=2)]})
        self.assertEqual(unknown, [dict(side="after", line=3)])

    def test_stream_never_joins_across_runs_or_missing_sequences(self):
        first = dict(seq=1, timestamp_ns=42, mode="plain", variant="baseline")
        last = dict(first, seq=2)
        checked_stream([first, last])
        for change in [
            dict(seq=1),
            dict(seq=3),
            dict(mode="flush"),
            dict(timestamp_ns=41),
            dict(variant="after"),
        ]:
            with self.assertRaises(ValueError):
                checked_stream([first, {**last, **change}])

    def test_offline_report_keeps_log_markup_inert(self):
        data = dict.fromkeys(("builds", "functions", "edges", "runs", "changes", "limits"), [])
        page = render(dict(data, title="</script><script>LOG_INJECTION</script>"))
        self.assertNotIn("<script>LOG_INJECTION", page)
        self.assertIn("LOG_INJECTION", page)


@unittest.skipUnless(os.environ.get("TVKB_EVIDENCE"), "requires code_run.sh evidence")
class PublicBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(os.environ["TVKB_EVIDENCE"])
        cls.report = json.loads((cls.root / "report.json").read_text())
        cls.runs = {r["id"]: r for r in cls.report["runs"]}

    def test_measured_three_sites_and_two_guards(self):
        self.assertEqual(len(self.runs), 10)
        for variant in ["baseline", "size_only"]:
            for mode, line in [
                ("plain", 257),
                ("eos", 278),
                ("discont", 408),
                ("flush", 0),
                ("muted", 0),
            ]:
                r = self.runs[variant + "-" + mode]
                hits = [h for h in r["hits"] if h["name"] == "gst_audiotp_push_silent_frame"]
                self.assertEqual(
                    [(s["line"], s["count"]) for h in hits for s in h["callsites"]],
                    [(line, 3)] if line else [],
                )
                m = r["metrics"]
                self.assertEqual(
                    m["old_bytes"], [0 if variant == "baseline" else 1920] * 3 if line else []
                )
                self.assertEqual(
                    m["critical"], (4 if mode == "discont" else 3) if variant == "baseline" else 0
                )
                if mode in ("plain", "flush", "muted"):
                    self.assertEqual(m["output_peak"], 0 if mode == "muted" else 1200)

    def test_event_chain_ast_dependencies_and_indirect_call(self):
        g = json.loads((self.root / "baseline-graph.json").read_text())
        names = {fid: f["name"] for fid, f in g["functions"].items()}
        calls = {(names[e["source"]], e["line"], names[e["target"]], e["kind"]) for e in g["edges"]}
        self.assertIn(("gst_audiotp_chain", 445, "gst_buffer_set_size", "call"), calls)
        self.assertIn(("gst_buffer_set_size", 1670, "gst_buffer_resize_range", "call"), calls)
        self.assertIn(("gst_audiotp_init", 124, "gst_audiotp_chain", "callback"), calls)
        self.assertFalse(
            any(
                a == "gst_pad_chain_data_unchecked" and b == "gst_audiotp_chain" for a, _, b, _ in calls
            )
        )
        rows = self.runs["baseline-plain"]["events"]
        first = next(i for i, e in enumerate(rows) if "Input buffer :" in e["text"])
        self.assertEqual(
            [e["line"] for e in rows[first - 1 : first + 7]],
            [4492, 344, 865, 569, 1707, 1717, 446, 4498],
        )
        self.assertEqual(rows[first + 4]["match_type"], "assertion")
        self.assertEqual((rows[first]["start"], rows[first]["end"]), (341, 344))
        changes = {c["name"]: c for c in self.report["changes"]}
        self.assertEqual(changes["gst_audiotp_push_silent_frame"]["lines"], [495, 508])
        self.assertTrue(
            any(
                p.get("kind") == "shared_field" and p["path"][1] == "reverse"
                for p in changes["gst_audiotp_chain"]["affected"]
            )
        )

    def test_lookup_compares_graph_hash_and_separates_guards(self):
        name = "gst_audiotp_push_silent_frame"
        summary = "\n".join(impact(self.root, self.report, name, "baseline"))
        self.assertIn("257행 3회", summary)
        self.assertNotIn("baseline-flush ·", summary)
        candidate = next(
            e for e in self.runs["baseline-plain"]["events"] if e.get("match_type") == "assertion"
        )
        self.assertIn("후보", "\n".join(run_info(self.runs["baseline-plain"], candidate["seq"])))
        with self.assertRaises(ValueError):
            impact(self.root, dict(self.report, graph_sha256={"baseline": "wrong"}), name, "baseline")

    def test_private_ingestion_and_no_automatic_grant(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            write_activities(tmp, self.report)
            initialize(tmp / "local", "local", tmp / "activities.json")
            w = Workspace(tmp / "local")
            self.assertEqual(w.scan()["errors"], 0)
            symbol = "gst_audiotp_push_silent_frame"
            view = query.state(w, "me", symbol)
            self.assertTrue(view["total"])
            expected = sum(len(r["events"]) + 1 for r in self.runs.values())
            expected += len(self.report["functions"]) + len(self.report["changes"])
            self.assertEqual(view["stats"]["records"], expected)
            self.assertEqual(query.state(w, "me", symbol, scope="team")["total"], 0)
            self.assertEqual(w.scan()["bytes"], 0)

    def test_one_approved_conclusion_then_correction_removes_it(self):
        # Simulated review on a fresh copy. Never grants access to a real workspace.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            write_activities(root, self.report)
            home = root / "private"
            initialize(home, "local", root / "activities.json")
            register(home, "peer")
            w = Workspace(home)
            w.scan()
            symbol = "gst_audiotp_push_silent_frame"
            card = query.state(w, "me", symbol, kind="change")["items"][0]
            self.assertEqual(query.state(w, "peer", symbol)["total"], 0)
            self.assertEqual(query.state(w, "peer", symbol, scope="team")["total"], 0)
            summary = (
                symbol + " 변경 시 SEGMENT, EOS, DISCONT를 따로 시험한다. Linux 실험이며 실기기 미확인."
            )
            w.grant("me", card["id"], card["version"], summary)
            shared = query.state(w, "peer", "DISCONT", scope="team")["items"]
            self.assertEqual([r["statement"] for r in shared], [summary])
            self.assertFalse(set(shared[0]) & {"body", "path", "facts", "snippet"})
            self.assertEqual(query.state(w, "peer", symbol)["total"], 0)
            artifact = root / "activities" / card["package"] / Path(card["path"]).name
            row = json.loads(artifact.read_text())
            row["body"] = "정정 훈련 · 재검토 중"
            save(artifact, row)
            self.assertEqual(w.scan()["changed"], 1)
            self.assertEqual(query.state(w, "peer", "DISCONT", scope="team")["total"], 0)
            with self.assertRaises(ValueError):
                w.grant("me", card["id"], card["version"], summary)
