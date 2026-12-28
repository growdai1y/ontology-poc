"""Team explanations must preserve links to opposing evidence outside the result window."""

import tempfile
import unittest
from pathlib import Path
from tvkb.db import Workspace
from tvkb.query import state, item
from tvkb.workspace import init, register, save
from tvkb.synthesis import combine


class TeamTests(unittest.TestCase):
    def test_ambiguous_counterexample(self):
        for sep in (":", "："):
            rows = [
                dict(id=1, package="app", statement="#승인 조건=TV | 관측=성공 | 반례" + sep + "실패"),
                dict(id=2, package="app", statement="#승인 조건=TV | 다음=재사용"),
            ]
            answer = combine(rows, {"#승인"})
            self.assertIn("보류", answer["decision"])
            self.assertIn(1, answer["sources"])

    def test_links_outside_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "work"
            data = Path(tmp) / "data"
            save(
                data / "a.json",
                [dict(kind="issue", title=f"INTERNAL-{i}", body="private") for i in range(9)],
            )
            init(
                home,
                dict(
                    packages=[
                        dict(name="app", sources=[dict(id="a", root=str(data), include=["*.json"])])
                    ]
                ),
            )
            register(home, "qa")
            w = Workspace(home)
            w.scan()
            cards = state(w)["items"]
            for c, text in zip(
                cards,
                ["조건=TV | 다음=첫 실험", "조건=모바일 | 다음=두 번째 실험"]
                + ["조건=TV | 관측=동일"] * 7,
            ):
                w.grant("me", c["id"], c["version"], "#test " + text)
            page = state(w, "qa", q="#test", scope="team", limit=1)
            self.assertEqual(len(page["items"]), 1)
            answer = page["answer"]
            self.assertIn("보류", answer["decision"])
            linked = [item(w, "qa", key, scope="team")["item"] for key in answer["sources"]]
            self.assertNotIn("private", str(linked))
            self.assertNotIn("INTERNAL", str(linked))
            for fragment in ("모바일", "첫 실험", "두 번째 실험"):
                self.assertIn(fragment, str(linked))
