import json
import unittest
from pathlib import Path

from tools.pilot_flow import replay

PILOTS = sorted((Path(__file__).resolve().parents[1] / "examples/pilot").glob("*.json"))


class PilotFlowTests(unittest.TestCase):
    def test_common_flow(self):
        self.assertGreaterEqual(len(PILOTS), 3)
        for path in PILOTS:
            with self.subTest(package=path.stem):
                data = json.loads(path.read_text(encoding="utf-8"))
                report = replay(data)
                self.assertEqual(report["package"], path.stem)
                self.assertEqual(report["empty"], 0)
                self.assertEqual(report["discovery"]["opened_code"], 1)
                self.assertEqual(report["discovery"]["not_opened_code"], 1)
                self.assertEqual(report["seed"]["symbol"], data["symbol"])
                self.assertEqual(
                    report["seed"]["kinds"],
                    {
                        "feature": 1,
                        "spec": 1,
                        "decision": 1,
                        "issue": 1,
                        "change": 1,
                        "test": 1,
                        "log": 1,
                        "build": 3,
                        "code": 1,
                    },
                )
                self.assertEqual([r["total"] for r in report["updates"].values()], [12, 13, 14])
                self.assertEqual(report["a"]["next"], data["experiment"]["next"])
                self.assertEqual(report["b"]["visible"], [0, 1, 2])
                self.assertEqual(report["b"]["decision"], report["a"]["next"])
                self.assertEqual(report["b"]["sources"], 2)
                self.assertEqual(report["correction"]["changed"], 1)
                self.assertEqual(report["correction"]["visible"], 1)
                self.assertIsNone(report["correction"]["answer"])

    def test_reject_conflicting_conditions(self):
        data = json.loads(PILOTS[0].read_text(encoding="utf-8"))
        data["experiment"]["condition"] = "다른 기기에서 수행"
        with self.assertRaisesRegex(ValueError, "승인 제안 불일치"):
            replay(data)

    def test_only_isolated_synthetic_inputs(self):
        for data in (
            {"synthetic": False},
            {"synthetic": True, "package": "../external", "stem": "abc"},
        ):
            with self.assertRaises(ValueError):
                replay(data)
