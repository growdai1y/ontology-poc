"""Check boundaries that become ambiguous as more packages share a workspace."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.coverage_check import compare
from tvkb.db import Workspace
from tvkb.query import _compatible, _recommend, state
from tvkb.runtime import refine
from tvkb.synthesis import combine
from tvkb.workspace import init, register, save


class RolloutTests(unittest.TestCase):
    def test_context_collisions(self):
        a = {
            "package": "a",
            "refs": [],
            "facts": {
                "version": "v1",
                "profile": "tv",
                "generation": "7",
                "firmware": "10.1",
                "branch": "stable",
            },
            "build": "x",
            "run": "r",
        }
        for key in a["facts"]:
            with self.subTest(key=key):
                other = {**a, "facts": {key: "different"}}
                self.assertFalse(_compatible(a, other))
        self.assertTrue(_compatible(a, {**a, "package": "b", "facts": {"version": "v9"}}))
        self.assertFalse(
            _compatible(a, {**a, "package": "b", "run": "", "refs": [], "facts": {"profile": "phone"}})
        )

    def test_anchor_collision(self):
        result = _recommend({"require": ["BASE-1"]}, {"BASE-1": [{}, {}]}, [], "issue")
        self.assertIn("보류", result["decision"])
        self.assertEqual(result["sources"], [])

    def test_conflicting_rule_cannot_be_overridden_by_runtime(self):
        rule = {
            "require": ["A", "B"],
            "decision": "proceed",
            "steps": [],
            "reason": "ok",
            "cautions": [],
        }
        a = {
            "id": "a",
            "package": "core",
            "build": "LAB",
            "run": "R7",
            "facts": {"version": "v1", "branch": "main"},
        }
        b = dict(a, id="b")
        for change in [
            {"build": "OTHER"},
            {"build": ""},
            {"run": "R8"},
            {"facts": {"branch": "other"}},
            {"facts": {"version": "v2"}},
            {"facts": {"anchor": "B", "패키지 버전": "v2"}},
        ]:
            with self.subTest(change=change):
                answer = _recommend(rule, {"A": [a], "B": [b | change]}, [], "issue")
                self.assertTrue(answer["blocked"])
                self.assertEqual(answer["sources"], ["a", "b"])
                self.assertIs(refine({}, ("LAB", "R7"), answer, []), answer)
        other = dict(b, package="plugin", facts={"version": "v2", "branch": "other"})
        answer = _recommend(rule, {"A": [a], "B": [other]}, [], "issue")
        self.assertEqual(answer["decision"], "proceed")

    def test_public_pool_rule_checks_private_context_and_freshness(self):
        # Reuse the public rule with a minimal synthetic source and no product logs.
        path = Path(__file__).resolve().parents[1] / "examples/tizen10.1.json"
        rule = next(r for r in json.loads(path.read_text(encoding="utf-8"))["rules"] if r.get("runtime"))
        rule.update(require=["CHECK-1"], pinned=False)
        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            home = base / "private"
            packages = []
            readings = []
            for i, probe in enumerate(rule["runtime"]["probes"]):
                folder = base / probe["package"]
                folder.mkdir()
                src = {"id": f"sample{i}", "root": str(folder), "include": ["*.json"]}
                packages.append({"name": probe["package"], "sources": [src]})
                reading = dict(
                    probe["where"],
                    kind="log",
                    event=probe["event"],
                    build="LAB",
                    run="R7",
                    session="B",
                    process="42",
                    generation="4",
                    profile="tv",
                    model="lab",
                    firmware="sim",
                    request="seq1",
                    stream="audio",
                )
                reading[probe["value"]] = ("hit", 3)[i]
                readings.append((folder / "trace.json", reading))
            init(home, {"packages": packages, "rules": [rule]})
            register(home, "other")
            work = Workspace(home)
            source = readings[0][0].parent / "baseline.json"
            baseline = {"kind": "test", "refs": ["CHECK-1"], "title": "baseline", "build": "LAB"}
            save(source, baseline)
            for file, data in readings:
                save(file, data)
            query = "요소 풀 @LAB/R7"

            def result():
                self.assertFalse(work.scan()["errors"])
                return state(work, q=query)["answer"]

            expected = rule["runtime"]["cases"][0]["decision"]
            self.assertEqual(result()["decision"], expected)
            self.assertFalse(state(work, "other", q=query)["items"])
            self.assertIsNone(state(work, scope="team", q=query)["answer"])
            file, original = readings[1]
            for key in ("profile", "model", "firmware", "stream", "request", "generation", "version"):
                with self.subTest(key=key):
                    save(file, original | {key: "other"})
                    self.assertTrue(result()["blocked"])
            save(file, original)
            for changes in ({"build": "OTHER"}, {"profile": "mobile"}, {"version": "wrong"}):
                with self.subTest(changes=changes):
                    save(source, baseline | changes)
                    self.assertTrue(result()["blocked"])
            save(source, baseline)
            self.assertEqual(result()["decision"], expected)
            file.unlink()
            self.assertTrue(state(work, q=query)["answer"]["blocked"])
            self.assertTrue(result()["blocked"])

    def test_conflicting_labels_and_hidden_counterexample(self):
        def answer(last):
            rows = [
                {"id": i, "package": "p", "statement": "#주제 조건=TV | 관측=완료"} for i in range(64)
            ]
            rows.append({"id": 64, "package": "q", "statement": "#주제 조건=TV | 다음=전환 순서 확인"})
            rows.append({"id": 65, "package": "q", "statement": "#주제 " + last})
            return combine(rows, {"#주제"})

        self.assertEqual(answer("조건=TV | 관측=성공")["decision"], "전환 순서 확인")
        for last in [
            "조건=TV | 반례=실패",
            "조건=모바일 | 조건=TV | 관측=성공",
            "조건=TV | 반례=",
            "조건=TV | 관측=성공 #다른주제",
            "조건=TV | 다음=다른 시험 | 다음=전환 순서 확인",
        ]:
            with self.subTest(case=last):
                result = answer(last)
                self.assertIn("보류", result["decision"])
                self.assertIn(65, result["sources"])

    def test_coverage_key(self):
        def plan(start=1, name="a", version="v1", path="a.c", pin="abc"):
            s = {
                "windows": {path: [[start, 10]]},
                "pins": {path: pin},
                "anchors": {path: [{"anchor": "X", "line": start, "end_line": 10}]},
            }
            return {"packages": [{"name": name, "version": version, "sources": [s]}]}

        self.assertEqual(compare(plan(), plan())["counts"]["full"], 1)
        self.assertEqual(compare(plan(start=4), plan())["counts"]["partial"], 1)
        for field in ("name", "version", "path", "pin"):
            self.assertEqual(compare(plan(**{field: "b"}), plan())["counts"]["missing"], 1)
