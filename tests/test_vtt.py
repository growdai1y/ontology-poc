"""Keep observations separated by build, stage, and input."""

from copy import deepcopy
import json
import os
from pathlib import Path
import unittest

from tools.vtt_advice import RULE_FILE, player_facts
from tools.issue_advice import compare
from tools.vtt_demo import page, validate_hosts
from tools.vtt_player import CASES, select_log, sha


class VTT(unittest.TestCase):
    def test_sanitized_log_preserves_source_and_track(self):
        rows = select_log(
            "LOG gsthlsdemux-stream.c:779:gst_hls_demux_stream_handle_buffer:<abc/text-en> buffer:0x111aaa at_eos:1 do_typefind:1 uri:http://127.0.0.1:3000/subtitle.vtt"
        )
        self.assertEqual(rows[0]["line"], 779)
        self.assertEqual(rows[0]["track"], "text")
        self.assertNotIn("127.0", rows[0]["text"])
        self.assertNotIn("0x111aaa", rows[0]["text"])

    def test_no_trial_from_different_samples_or_weak_evidence(self):
        rules = json.loads(RULE_FILE.read_text())
        facts = [
            ["a", "detected", "video/mpegts"],
            ["a", "has-track", "track"],
            ["track", "pending-then-drained", "true"],
            ["a", "bus-error", "type-not-found"],
            ["t", "first-return", "ok"],
            ["t", "retained", "same"],
            ["t", "drained", "same"],
            ["t", "final-return", "not-negotiated"],
            ["t", "posted", "type-not-found"],
            ["t", "detector", "finder"],
            ["finder", "requires-after-prefix", "7"],
            ["same", "short-by-one", "7"],
            ["finder", "allows", "LF"],
            ["track", "contains", "same"],
        ]

        def trial(facts):
            r = compare(dict(facts=facts, refs=[]), rules)
            self.assertEqual(r["off"]["direct"], r["on"]["direct"])
            self.assertFalse(r["off"]["derived"])
            return any(d["rule"] == "transfer" for d in r["on"]["derived"])

        self.assertTrue(trial(facts))
        for i in range(len(facts)):
            self.assertFalse(trial(facts[:i] + facts[i + 1 :]))
        self.assertFalse(trial(facts[:-1] + [["track", "contains", "different"]]))

    def test_same_hash_required_for_video_and_manifests(self):
        host = {}
        for k, sub in CASES.items():
            req = [
                dict(path=p, status=200, size=6, sha256="abc")
                for p in ("/master.m3u8", "/video.ts", "/vid.m3u8", "/text.m3u8")
            ]
            req.append(dict(path="/subtitle.vtt", status=200, size=len(sub), sha256=sha(sub)))
            host[k] = dict(
                requests=req, id=k, runtime="lab", client_sha256="same", subtitle_hex=sub.hex()
            )
        validate_hosts(host)
        host["lf7"]["requests"][1]["sha256"] = "other"
        with self.assertRaises(ValueError):
            validate_hosts(host)

    @unittest.skipUnless(os.environ.get("TVKB_VTT_DIR"), "requires vtt_run.sh outputs")
    def test_real_player_and_function_harness(self):
        base = Path(os.environ["TVKB_VTT_DIR"])

        def read(name):
            return json.loads((base / (name + ".json")).read_text())

        host, pre, post, case = map(read, ["player", "before", "after", "investigation"])
        view = page(pre, post, case, host)
        self.assertEqual(view, read("comparison"))
        self.assertEqual(set(read("initial")["cases"]), {"header6"})
        for key in ("header6", "repeat6", "invalid7"):
            self.assertEqual((host[key]["status"], host[key]["frames"]), ("error", 0))
            self.assertEqual(host[key]["details"][-1], "Could not determine type of stream")
        for key in ("lf7", "crlf8", "cue"):
            self.assertEqual(host[key]["status"], "eos")
            self.assertGreater(host[key]["frames"], 0)
        for key in ("header6", "invalid7"):
            self.assertEqual(pre["cases"][key]["eos"]["flow"], "not-negotiated")
            self.assertEqual(post["cases"][key]["eos"]["parser"], "WEBVTT")
        for build in (pre, post):
            self.assertEqual(build["cases"]["unrelated"]["eos"]["flow"], "not-negotiated")
        other = deepcopy(host["header6"])
        other["events"].reverse()
        self.assertFalse(any(f[1] == "pending-then-drained" for f in player_facts(other)))
        self.assertEqual(case["off"]["input_sha256"], case["on"]["input_sha256"])
        self.assertEqual(case["off"]["derived"], [])
        self.assertNotIn("EMPTY_VTT", json.dumps(case))
        self.assertNotIn("invalid7", json.dumps(case))
        for name, expected in read("frozen").items():
            self.assertEqual(sha((base / name).read_bytes()), expected)
