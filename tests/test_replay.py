"""Offline checks for the diagnostic boundary and post-comparison investigation."""

import gzip
import json
import tempfile
import unittest
from pathlib import Path

from tools.replay.export import locus
from tools.replay.follow import follow, investigate, stage
from tools.replay.strict import sanitize
from tvkb.db import Workspace
from tvkb.query import state
from tvkb.workspace import register


class ReplayBoundaryTests(unittest.TestCase):
    def test_locus_requires_unique_source_symbol_and_range(self):
        site = {"file": "pkg/src/parser.c", "start": 20, "end": 40}
        index = {"parse": [site]}
        self.assertIs(locus("../pkg/src/parser.c", "parse", 20, index), site)
        self.assertIs(locus(site["file"], "parse", 40, index), site)
        for path in ("parser.c", "host/src/parser.c", "otherpkg/src/parser.c"):
            self.assertIsNone(locus(path, "parse", 30, index))
        self.assertIsNone(locus(site["file"], "other", 30, index))
        self.assertIsNone(locus(site["file"], "parse", 41, index))
        index["parse"].append(site.copy())
        self.assertIsNone(locus(site["file"], "parse", 30, index))

    def test_second_mask_hides_probe_names_but_keeps_correlations(self):
        site = {"file": "pkg/unit.c", "function": "gst_sub_parse_type_find", "excerpt": "secret"}
        first = {
            "component": "ssaparse",
            "file": site["file"],
            "function": site["function"],
            "text": "ssaparse buffer:P9 uri:R7 12 bytes at_eos:0",
            "line": 71,
        }
        external = dict(first, file="host/decoder.c", component="[redacted]")
        end = {"component": "bus", "function": "", "file": "", "text": "Could not determine type"}
        data = sanitize({"events": [first, external, end], "sites": [site], "symptom": end["text"]})
        for word in ("ssaparse", "gst_sub_parse", "secret", "decoder.c", "[redacted]"):
            self.assertNotIn(word, json.dumps(data))
        self.assertEqual(site["excerpt"], "")
        self.assertEqual(first["file"], "pkg/unit.c")
        self.assertEqual(first["line"], 71)
        self.assertEqual(first["function"], site["function"])
        self.assertEqual(first["function"], external["function"])
        self.assertEqual(first["text"], external["text"])
        self.assertIn("buffer:P9 uri:R7 12 bytes at_eos:0", first["text"])
        self.assertEqual(external["component"], "")
        self.assertEqual(end["text"], data["symptom"])

    def test_rejects_symptom_outside_vocabulary(self):
        event = {"component": "bus", "file": "", "function": "", "text": "Unknown codecXYZ"}
        with self.assertRaises(ValueError):
            sanitize({"events": [event], "sites": [], "symptom": event["text"]})


class FollowTests(unittest.TestCase):
    def setUp(self):
        def event(seq, text, obj="O2"):
            return {
                "id": f"E{seq}",
                "run": "a",
                "seq": seq,
                "object": obj,
                "thread": "T1",
                "line": 7,
                "text": text,
            }

        events = [
            event(1, "P4 R3"),
            event(2, "pending"),
            event(3, "P4 R3"),
            event(4, "error", "O9"),
        ]
        links = [
            {"kind": "emitted_at", "source": e["id"], "target": s}
            for e, s in zip(events, ["caller", "callee", "caller", "callee"])
        ]
        links.append({"kind": "calls", "source": "caller", "target": "callee"})
        self.data = {"events": events, "links": links}
        self.run = {"run": "a", "off": {"leader_ids": ["E4"]}, "on": {"leader_ids": ["E4"]}}
        self.transport = [{"resource": "R3", "status": "200", "response_bytes": "12"}]

    def trace(self):
        return follow(self.data, {"runs": [self.run]}, self.transport)

    def test_unique_path_in_sequence_order(self):
        self.data["events"].reverse()
        result = self.trace()
        self.assertEqual(result["status"], "candidate")
        (path,) = result["paths"]
        self.assertEqual(path["events"], ["E1", "E2", "E3", "E4"])
        self.assertEqual(path["response"], self.transport[0])

    def test_no_splicing_other_runs_objects_threads_or_later_events(self):
        third = self.data["events"][2]
        for key, value in (
            ("run", "b"),
            ("object", "O3"),
            ("thread", "T2"),
            ("seq", 5),
            ("line", 8),
            ("text", "P5 R3"),
            ("text", "P4 R3 R7"),
        ):
            with self.subTest(key=key, value=value):
                self.data["events"][2] = dict(third, **{key: value})
                self.assertEqual(self.trace()["paths"], [])

    def test_requires_one_transport_response_and_directed_call(self):
        self.transport.append(dict(self.transport[0], response_bytes="40"))
        self.assertEqual(self.trace()["paths"], [])
        self.transport.pop()
        self.data["links"][-1].update(source="callee", target="caller")
        self.assertEqual(self.trace()["paths"], [])

    def test_two_plausible_resources_do_not_yield_a_unique_candidate(self):
        for i in (0, 2):
            event = dict(self.data["events"][i], id=f"alt{i}", text="P8 R7")
            self.data["events"].append(event)
            self.data["links"].append(
                {"kind": "emitted_at", "source": event["id"], "target": "caller"}
            )
        self.transport.append(dict(self.transport[0], resource="R7"))
        result = self.trace()
        self.assertEqual(result["status"], "no-unique-path")
        self.assertEqual({p["resource"] for p in result["paths"]}, {"R3", "R7"})

    def test_disagreement_or_tie_does_not_choose_an_alert(self):
        self.run["on"]["leader_ids"] = ["E2"]
        self.assertEqual(self.trace()["status"], "ambiguous-alert")
        self.run["off"]["leader_ids"] = self.run["on"]["leader_ids"] = ["E2", "E4"]
        self.assertEqual(self.trace()["status"], "ambiguous-alert")


class ArchivedReplayTests(unittest.TestCase):
    def setUp(self):
        archive = Path(__file__).resolve().parents[1] / "docs" / "replay" / "02"
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.root = self.folder / "private"
        raw = gzip.decompress((archive / "INPUT.json.gz").read_bytes())
        (self.folder / "INPUT.json").write_bytes(raw)
        for name in ("OUTPUT.json", "transport.tsv"):
            (self.folder / name).write_bytes((archive / name).read_bytes())

    def test_wrong_input_or_package_cannot_stage(self):
        with self.assertRaises(ValueError):
            stage(self.folder, self.root, "different")
        with (self.folder / "INPUT.json").open("ab") as f:
            f.write(b"\n")
        with self.assertRaises(ValueError):
            stage(self.folder, self.root, "gstreamer")
        self.assertFalse(self.root.exists())

    def test_private_observation_is_idempotent_and_shares_only_approved_words(self):
        summary = investigate(self.folder)
        (path,) = summary["paths"]
        ids = ["E22475", "E22479", "E22487", "E22806"]
        self.assertEqual(path["events"], ids)
        self.assertEqual(
            path["response"], {"resource": "R5", "status": "200", "response_bytes": "6"}
        )
        for _ in range(2):
            result = stage(self.folder, self.root, "gstreamer")
            self.assertEqual(result["status"], "candidate")
            self.assertEqual(result["event_ids"], ids)
            self.assertEqual((result["personal"], result["team"]), (1, 0))

        home = self.root / "home"
        register(home, "qa")
        workspace = Workspace(home)
        workspace.scan()
        (card,) = state(workspace)["items"]
        self.assertEqual(card["kind"], "log")
        self.assertFalse(card["shared"])
        self.assertEqual(state(workspace, "qa")["total"], 0)
        self.assertEqual(state(workspace, "qa", scope="team")["total"], 0)
        for value in ids:
            self.assertIn(value, card["body"])
        # A search card has a bounded preview. Check provenance in the saved observation.
        (record,) = (self.root / "observations").glob("*.json")
        body = json.loads(record.read_text())["body"]
        for key in ("source", "transport", "ranking"):
            self.assertIn(summary[key], body)

        approved = "#replay Review the repeated buffer operation"
        workspace.grant("me", card["id"], card["version"], approved)
        team = state(workspace, "qa", scope="team")
        (shared,) = team["items"]
        self.assertEqual(shared["statement"], approved)
        for value in ids + [card["title"], card["path"], summary["source"]]:
            self.assertNotIn(value, json.dumps(team))

        (current,) = state(workspace)["items"]
        workspace.grant("me", current["id"], current["version"])
        self.assertEqual(state(workspace, "qa", scope="team")["total"], 0)
        self.assertEqual(state(workspace)["total"], 1)


class RecalculationTests(unittest.TestCase):
    def test_offline_recalculation_and_report(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from tools.replay.repeat import repeat
        from tools.replay.report import report

        with tempfile.TemporaryDirectory() as temp, redirect_stdout(StringIO()):
            folder = Path(temp) / "generated"
            page = Path(temp) / "review.html"
            repeat(folder)
            report(folder, page)
            self.assertIn("E22487", page.read_text())
            self.assertIn("E3265", page.read_text())
            with (folder / "02" / "INPUT.json").open("ab") as stream:
                stream.write(b" ")
            with self.assertRaises(ValueError):
                report(folder, page)
