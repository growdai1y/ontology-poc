"""Synthetic and metamorphic checks. No incident inputs."""
from copy import deepcopy
import unittest

from engine import analyze


def event(i, text, level="INFO", obj="", thread="", component="", run="a"):
    return dict(id=run+str(i), seq=i, run=run, time_ns=i, level=level, text=text,
                thread=thread, object=obj, component=component, file="", function="", line=0)


def site(name):
    return dict(id=name, package="", file="", line=0, function="", excerpt="")


def link(a, b, kind="emitted_at"):
    return dict(source=a, target=b, kind=kind)


def case(*events):
    return dict(symptom="zeta", sites=[], links=[], events=list(events))


def evaluate(data):
    return analyze(data)["runs"][0]


class SyntheticTests(unittest.TestCase):
    def setUp(self):
        self.d = case(event(1, "alpha", obj="one"),
                      event(2, "beta", "WARNING", obj="one"),
                      event(3, "gamma", "ERROR", obj="one"),
                      event(4, "zeta", "FATAL", obj="one"))
        self.d["sites"] = [site("s"), site("t")]
        self.d["links"] = [link("a2", "s"), link("a3", "t"), link("s", "t", "calls"),
                           link("a2", "a3", "next")]

    def test_shared_baseline_features_and_evidence(self):
        r = evaluate(self.d)
        base = {row["id"]: row for row in r["off"]["events"]}
        for row in r["on"]["events"]:
            for key, value in base[row["id"]]["features"].items():
                self.assertEqual(value, row["features"][key])
        first = next(row for row in r["on"]["events"] if row["id"] == "a2")
        self.assertEqual(first["witness"]["linked_later_alert"]["a3"], ["object", "calls"])
        self.assertEqual(first["witness"]["linked_target"]["a4"], ["object"])
        self.assertEqual(first["features"]["onset"], .5)
        for mode in ("off", "on"):
            self.assertEqual(r[mode]["chain"][::2], ["a1", "a4"])
            self.assertEqual(r[mode]["objects"][0]["id"], "one")
            self.assertEqual(r[mode]["sites"][0]["witnesses"], r[mode]["leader_ids"])

    def test_order_and_future_isolation(self):
        original = evaluate(self.d)
        d = deepcopy(self.d)
        d["events"].extend([event(6, "beta", "FATAL", obj="one"),
                            event(4, "zeta", "ERROR", run="b")])
        d["links"].extend([link("a6", "s"), link("b4", "s")])
        for key in ["links", "events", "sites"]:
            d[key].reverse()
        self.assertEqual(original, evaluate(d))

    def test_unknown_context_not_a_link(self):
        r = evaluate(case(event(1, "alpha"), event(2, "beta", "E"), event(3, "zeta")))
        self.assertEqual(r["on"]["events"], r["off"]["events"])
        self.assertEqual(r["on"]["chain"], [])
        self.assertFalse(r["on"]["objects"])

    def test_preserves_ties_even_if_display_limited(self):
        d = case(*(event(i, "beta", "ERROR") for i in range(1,16)), event(20, "zeta"))
        for e in d["events"][:-1]:
            e["seq"] = 1
        for mode in ("off", "on"):
            r = evaluate(d)[mode]
            self.assertEqual(len(r["leader_ids"]), 15)
            self.assertEqual(r["events"][-1]["tie_count"], 15)
            self.assertEqual(r["events"][-1]["rank"], 1)
            self.assertEqual(r["chain"], [])

    def test_missing_anchor_and_no_prior(self):
        for d in [case(event(1, "alpha")), case(event(1, "zeta"))]:
            r = evaluate(d)
            self.assertEqual(r["off"], r["on"])
            self.assertEqual(r["on"]["events"], [])
            self.assertTrue(r["on"]["abstain"])

    def test_sparse_episode(self):
        r = evaluate(case(event(1, "alpha", thread="a"), event(2, "zeta", thread="a")))
        for mode in ("off", "on"):
            self.assertEqual(r[mode]["activity_leaders"], ["a1"])
            self.assertEqual(r[mode]["chain"], [])
        self.assertIn("linked_target", r["on"]["activities"][0]["features"])

    def test_invalid_identity(self):
        with self.assertRaises(ValueError):
            analyze(case(event(1, "alpha"), event(1, "zeta")))


if __name__ == "__main__":
    unittest.main()
