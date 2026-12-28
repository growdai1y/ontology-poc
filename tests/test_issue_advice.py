"""Rule removal and held-out validation of the historical WebRTC example."""

import json
import os
from pathlib import Path
import unittest

from tools.issue_advice import RULES, compare, infer, explain
from tools.issue_result import validate


class CollectionRules(unittest.TestCase):
    def setUp(self):
        self.rules = json.loads(RULES.read_text())
        self.facts = [
            ["serialize", "reads-index", "0"],
            ["serialize", "maps-index-to", "format"],
            ["serialize", "format-writes", "1"],
            ["out", "calls", "serialize"],
            ["out", "argument", "set"],
            ["out", "outside-iteration-of", "set"],
            ["out", "goal", "retain-multiple"],
            ["known", "calls", "serialize"],
            ["known", "rebuilt-per-item", "val"],
            ["known", "argument", "val"],
            ["out", "upstream-filter", "set"],
        ]

    def test_same_evidence_and_plain_facts_only(self):
        result = compare(dict(facts=self.facts, refs={"line": [1, 2]}), self.rules)
        for k in ("direct", "refs", "input_sha256"):
            self.assertEqual(result["on"][k], result["off"][k])
        self.assertEqual(result["off"]["derived"], [])
        self.assertEqual(
            result["on"]["derived"][-1]["fact"], ["out", "test", "measure-count-and-reverse-order"]
        )

    def test_missing_goal_or_incompatible_field_does_not_create_loss(self):
        for omitted in ("goal", "outside-iteration-of", "argument"):
            facts = [f for f in self.facts if f[1] != omitted]
            self.assertEqual([d["rule"] for d in infer(facts, self.rules)], ["first"])
        self.facts[5][2] = "different"
        self.assertEqual([d["rule"] for d in infer(self.facts, self.rules)], ["first"])

    def test_wrong_api_or_missing_alternative_blocks_trial(self):
        self.facts[7][2] = "another"
        self.assertEqual([d["rule"] for d in infer(self.facts, self.rules)], ["first", "loss"])

    def test_contradictory_index_or_multiple_writes(self):
        for idx in (0, 2):
            facts = [r.copy() for r in self.facts]
            facts[idx][2] = "2"
            self.assertFalse(infer(facts, self.rules))

    def test_no_order_effect_is_not_confirmation(self):
        variant = dict(status=0, formats=["x", "y"])
        run = dict(
            input=["x", "y"],
            before_each=variant,
            before_once=variant,
            after_once=variant,
            after_each=variant,
        )
        self.assertIn(
            "재검토", validate(dict(cases=dict(forward=run, reverse=run)), dict(after=""))["title"]
        )

    @unittest.skipUnless(os.environ.get("TVKB_ISSUE_DIR"), "requires issue_run.sh results")
    def test_real_prechange_investigation_is_separate_from_verification(self):
        folder = Path(os.environ["TVKB_ISSUE_DIR"])
        raw = (folder / "investigation.json").read_text()
        for leak in (
            "gst_sdp_media_add_media_from_structure",
            "Patch22",
            "before_once",
            "after_each",
            "9117",
        ):
            self.assertNotIn(leak, raw)
        result = json.loads(raw)
        on = explain(result)
        self.assertIn("4782", on["rows"][0]["on"])
        self.assertIn("3632", on["rows"][1]["on"])
        after = json.loads((folder / "test.json").read_text())
        for key, order in [("forward", ["103", "117"]), ("reverse", ["117", "103"])]:
            pair = after["cases"][key]
            self.assertEqual(pair["input"], order)
            for version in ("before", "after"):
                self.assertEqual(pair[version + "_once"]["formats"], order[:1])
                self.assertEqual(pair[version + "_each"]["formats"], order)
                self.assertEqual(pair[version + "_once"]["status"], 0)
        result["on"]["derived"].pop()
        with self.assertRaises(ValueError):
            explain(result)
