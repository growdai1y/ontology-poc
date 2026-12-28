"""Exercise the installed profiles, activity loop and HTTP authorization."""

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tvkb import query, server
from tvkb.__main__ import initialize
from tvkb.db import Workspace
from tvkb.workspace import disable, register, save


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "workspace"
        initialize(self.home, "demo")
        self.w = Workspace(self.home)
        self.assertEqual(self.w.scan()["errors"], 0)

    def test_answers_and_invalidation(self):
        w = self.w
        self.assertEqual(query.inventory(w, "me")["total"], 6)
        for question, rule in zip(w.spec["suggestions"], w.spec["rules"]):
            answer = query.state(w, q=question, limit=1)["answer"]
            self.assertEqual(answer["decision"], rule["decision"])
            evidence = [query.item(w, "me", rid)["item"] for rid in answer["sources"]]
            self.assertEqual({r["package"] for r in evidence}, {"gstreamer", "gst-plugins-tizen"})
            self.assertTrue(all(r["build"] == "LAB-SIM" for r in evidence))
        p = self.home / "inputs/tv/audio.log"
        p.write_text(p.read_text().replace("accepted=false", "accepted=true"))
        self.assertEqual(w.scan()["changed"], 1)
        self.assertFalse(query.state(w, q="사운드바")["answer"]["sources"])
        self.assertTrue(query.state(w, q="자막")["answer"]["sources"])

    def test_member_and_scopes(self):
        w = self.w
        register(self.home, "qa")

        def publish(user, package, statement):
            rid = w.add(
                user, {"package": package, "title": "private", "kind": "test", "body": "private"}
            )
            w.grant(user, rid, query.item(w, user, rid)["item"]["version"], statement)

        publish("me", "gstreamer", "#soundbar 조건=TV-A | 관측=큐가 남음")
        publish("qa", "gst-plugins-tizen", "#soundbar 조건=TV-A | 다음=종료 이벤트 비교")

        def view(q):
            return query.state(w, "qa", scope="team", q=q)

        self.assertEqual(view("#sound")["total"], 0)
        self.assertEqual(view("#soundbar")["answer"]["decision"], "종료 이벤트 비교")
        self.assertNotIn("private", str(view("#soundbar")))
        publish("qa", "gst-plugins-tizen", "#soundbar 조건=TV-A | 반례=다른 출력 선택")
        self.assertIn("보류", view("#soundbar")["answer"]["decision"])
        disable(self.home, "qa")
        w.scan()
        with self.assertRaises(ValueError):
            register(self.home, "qa")
        self.assertEqual(query.state(w, "me", scope="team")["total"], 1)

    def test_invalid_source(self):
        self.w.spec["packages"][0]["sources"][0].update(root=str(self.home.parent), include=["*.json"])
        save(self.w.conf, self.w.spec)
        with self.assertRaises(ValueError):
            self.w.scan()
        with self.assertRaises(ValueError):
            query.state(self.w)

    def test_future_data(self):
        p = self.home / "inputs/tv/changes.jsonl"
        p.write_text('{"kind":"change","observed_at":"2999-01-01T00:00:00Z","title":"future"}')
        self.assertEqual(self.w.scan()["errors"], 1)
        self.assertFalse(query.state(self.w, q="future")["items"])

    def test_new_decision(self):
        self.w.add(
            "me",
            {
                "package": "gstreamer",
                "kind": "decision",
                "title": "DELAY-82",
                "body": "다음=실행 세대 확인 | 이유=주소 재할당 가능 | 미측정=init 시각",
            },
        )
        answer = query.state(self.w, q="DELAY-82")["answer"]
        self.assertEqual(answer["decision"], "실행 세대 확인")
        self.assertEqual(answer["cautions"], ["init 시각"])

    def test_http(self):
        srv = server.httpd(self.w, 0, 0)
        self.addCleanup(srv.server_close)
        worker = threading.Thread(target=srv.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 3)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_port}"
        auth = {"Authorization": "Bearer " + server.token(self.w, "me")}

        def check(path, headers, code, data=None):
            try:
                with urlopen(Request(base + path, headers=headers, data=data), timeout=4) as result:
                    self.assertEqual(code, result.status)
                    return json.load(result)
            except HTTPError as ex:
                with ex:
                    self.assertEqual(ex.code, code)

        check("/api/state", {}, 401)
        check("/api/state", {**auth, "Origin": "https://example.invalid"}, 403)
        check("/api/state", {**auth, "Host": "invalid.example"}, 403)
        check("/api/scan", auth, 400, b"{}")
        self.assertEqual(check("/api/state?user=other", auth, 200)["user"], "me")
        self.assertTrue(
            check("/api/scan", {**auth, "Content-Type": "application/json", "X-TVKB": "1"}, 200, b"{}")[
                "ok"
            ]
        )


@unittest.skipUnless(os.getenv("TVKB_TIZEN_ROOT"), "공개 Tizen 입력을 별도 지정해야 합니다")
class Public(unittest.TestCase):
    def test_pins_and_guides(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            initialize(home, "public", os.environ["TVKB_TIZEN_ROOT"])
            w = Workspace(home)
            counts = w.scan()
            self.assertEqual(counts["errors"], 0)
            self.assertEqual(counts["added"], 9)
            self.assertEqual(counts["code_lines"], 658)
            self.assertEqual(w.scan()["bytes"], 0)
            view = query.state(w, limit=100)
            self.assertEqual(view["total"], 85)
            self.assertEqual(sum("anchor" in r["facts"] for r in view["items"]), 41)
            for question, rule in zip(w.spec["suggestions"], w.spec["rules"]):
                answer = query.state(w, q=question)["answer"]
                self.assertEqual(answer["decision"], rule["decision"])
                evidence = [query.item(w, "me", rid) for rid in answer["sources"]]
                self.assertTrue(all(result["excerpt"] for result in evidence))
                self.assertEqual(
                    {r["item"]["package"] for r in evidence}, {"gstreamer", "gst-plugins-tizen"}
                )
                self.assertEqual({r["item"]["facts"]["anchor"] for r in evidence}, set(rule["require"]))
