"""Synthetic extraction fixtures. None are product failures or runtime results."""

import json
import unittest

from tvkb.extract import MAX_BODY, MAX_RECORDS, extract


class Extraction(unittest.TestCase):
    def test_drafts_are_explicit_local_json_fields_only(self):
        fields = {
            "share_topic": "역재생복귀",
            "share_condition": "audiotp 역재생 후 1배속 복귀",
            "share_observation": "출력 파형이 무음",
            "share_next": "첫 render와 대조",
            "share_counterexample": "입력부터 무음",
        }
        original = {"kind": "test", "body": "비공개 내용", "approved": True}

        def draft(row):
            (card,) = extract("ci.jsonl", json.dumps(original | row), "tv")
            self.assertNotIn("statement", card)
            self.assertNotIn("approved", card)
            return {k: v for k, v in card["facts"].items() if k.startswith("share_")}

        self.assertEqual(fields, draft(fields))
        self.assertEqual({}, draft({"facts": fields}))
        self.assertEqual({}, draft({"body": " ".join(f"{k}={v}" for k, v in fields.items())}))
        self.assertEqual({}, draft({"share_topic": "복귀", "share_condition": "LAB"}))
        self.assertEqual({}, draft({"share_topic": "복귀", "share_next": "재시험"}))
        for key, value in [
            ("share_topic", "#비공개"),
            ("share_condition", "사내/자료"),
            ("share_observation", "abc@example.com"),
            ("share_next", "리뷰 | 반례=조작"),
            ("share_counterexample", "X" * 141),
            ("share_counterexample", "주석\n다음 단계"),
            ("share_counterexample", False),
        ]:
            with self.subTest(key=key, value=value):
                self.assertEqual({}, draft(fields | {key: value}))

    def test_scoped_registration(self):
        src = """/* gst_element_register(p, "skip", r, t); */
// GST_PLUGIN_DEFINE(1, 2, fake)
const char *s = "gst_element_register(p, fake)";
#define DUMMY() GST_WARNING_OBJECT(obj, "hidden")
return gst_element_register (plugin, "tvsink",
      GST_RANK_NONE, GST_TYPE_TV_SINK);
GST_PLUGIN_DEFINE(1, 2, tvsink, "Demo", init, VER, "L", PKG, ORIGIN)
GST_ELEMENT_ERROR (sink, STREAM, FAILED, ("partial"),
"""
        rows = extract("plugin.c", src, "gst")
        self.assertEqual([(5, 6), (7, 7)], [(r["line"], r["end_line"]) for r in rows])
        self.assertTrue(all("static" in r["tags"] and r["kind"] == "code" for r in rows))
        self.assertEqual(["tvsink", "tvsink"], [r["facts"]["symbol"] for r in rows])
        self.assertFalse(extract("plugin.c", "GST_PLUGIN_DEFINE(a,b,c) */\n", "gst"))

    def test_boundaries_not_executions(self):
        src = """static void
hal_stream_event_callback (void *h, const char *event)
{
  hal_audio_stream_add_event_cb (h, d, hal_stream_event_callback, sink);
  g_signal_connect (s, "notify", G_CALLBACK (handle_cb), self);
  GST_WARNING_OBJECT (s, "sink failed");
  hal_audio_stream_write (h, d, buf, n);
}
GST_START_TEST (test_reconnect)
"""
        rows = extract("gsttvsink.cpp", src, "tv")
        self.assertEqual(
            ["callback", "callback", "callback", "log-site", "device", "test-definition"],
            [r["facts"]["boundary"] for r in rows],
        )
        self.assertEqual("handle_cb", rows[2]["facts"]["symbol"])
        self.assertEqual("test", rows[-1]["kind"])
        self.assertNotIn("result", rows[-1]["facts"])
        self.assertFalse(extract("x.c", "int x = 1;\nreturn do_release();\n", "tv"))
        (api,) = extract("x.h", "int tv_start (void);", "tv")
        self.assertEqual("api", api["facts"]["boundary"])

    def test_metadata_not_build_or_test_result(self):
        rows = extract("g.spec", "Name: gst\nVersion: 1.24\nRelease: 4\nPatch0: fix.patch", "gst")
        self.assertEqual("1.24", rows[1]["facts"]["version"])
        self.assertTrue(all(r["build"] == "" for r in rows))
        rows = extract("meson.build", "dependency('gst')\ntest('focus', focus)\n", "gst")
        self.assertEqual(["build", "test"], [r["kind"] for r in rows])
        (conf,) = extract("output.ini", "audio.output=sink\npassword=hidden\nother=42", "tv")
        self.assertEqual("sink", conf["facts"]["value"])

    def test_logs_keep_structured_facts_local(self):
        src = (
            "build_id=B1 run_id=R2 policy=allow output=speaker frames=0 handle=5 "
            "generation=A2 consumed=0 destination=pcm status=active\n"
            "\x1b[31mERROR\x1b[0m GST_MESSAGE_EOS\nDEBUG nothing"
        )
        a, b = extract("tv.log", src, "tv")
        self.assertEqual(("B1", "R2", "0"), (a["build"], a["run"], a["facts"]["consumed"]))
        self.assertEqual("", b["run"])
        self.assertEqual("ERROR", b["facts"]["severity"])
        self.assertNotIn("\x1b", b["body"])

    def test_log_sampling_preserves_tail_and_error(self):
        lines = ["frames=1"] * 300 + ["ERROR timeout"] + ["frames=0"] * 298
        rows = extract("tv.log", "\n".join(lines), "tv")
        self.assertEqual(MAX_RECORDS, len(rows))
        self.assertEqual((1, 599), (rows[0]["line"], rows[-1]["line"]))
        self.assertIn(301, [r["line"] for r in rows])

    def test_documents_and_distinct_executions(self):
        (spec,) = extract(
            "specs/contract.md", "# 출력\n기능=EX-F1 / 조건=선점 종료 / 기대=소리 복구", "tv"
        )
        self.assertEqual(
            ("spec", ["EX-F1"], "소리 복구"), (spec["kind"], spec["refs"], spec["facts"]["expected"])
        )
        (review,) = extract("reviews/1.txt", "관련=EX-I17 / 결정=상태 보호 / 기각=통지 무시", "tv")
        self.assertEqual(("review", "통지 무시"), (review["kind"], review["facts"]["rejected"]))
        rows = extract("issues/demo.md", "run=r1 frames=0\nrun=r2 frames=8", "tv")
        self.assertEqual(["r1", "r2"], [r["run"] for r in rows])
        results = extract("x.tap", "ok 1 - open\nnot ok 2 - resume", "tv")
        self.assertEqual(["ok", "not ok"], [r["facts"]["result"] for r in results])

    def test_json_positions_and_authority(self):
        data = [
            {
                "kind": "issue",
                "title": "EX-I17",
                "body": "복귀 무음",
                "package": "other",
                "facts": {"source_id": "S", "scope": "team", "revision": 3, "approved": True},
                "tags": ["focus", "password"],
                "secret": "hidden",
            },
            {"type": "event", "event": "play", "build_id": "B", "run_id": "R"},
        ]
        a, b = extract("events.json", json.dumps(data, indent=2), "tv")
        self.assertEqual((2, a["end_line"] + 1), (a["line"], b["line"]))
        self.assertEqual(["EX-I17"], a["refs"])
        self.assertEqual(["focus"], a["tags"])
        self.assertEqual({"source_id": "S", "scope": "team", "revision": "3"}, a["facts"])
        self.assertNotIn("hidden", str(a))
        self.assertEqual(("B", "R"), (b["build"], b["run"]))
        rows = extract("import.jsonl", "\n" + "\n\n".join(map(json.dumps, data)), "tv")
        self.assertEqual([2, 4], [r["line"] for r in rows])

    def test_bounds_and_rejection(self):
        for name, body in [
            ("x.log", "ERROR token=secret_value"),
            ("x.bin", "ERROR"),
            ("x.md", "a\x00b"),
            ("x.json", '{"credential":"hidden"}'),
        ]:
            self.assertEqual([], extract(name, body, "tv"))
        for data in ['{"kind":"issue"', '{"body":"x"}\n' * (MAX_RECORDS + 1)]:
            with self.assertRaises(ValueError):
                extract("x.jsonl", data, "tv")
        src = json.dumps({"body": "복귀" * 900})
        rows = extract("x.json", src, "tv")
        self.assertEqual(MAX_BODY, len(rows[0]["body"]))
        self.assertEqual(rows, extract("x.json", src, "tv"))


if __name__ == "__main__":
    unittest.main()
