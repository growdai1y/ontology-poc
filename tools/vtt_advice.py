"""Issue-time engine. Only a pre-change snapshot and the two initial observations are admitted."""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
from tools.issue_advice import compare
from tvkb.codegraph import verified
from tvkb.workspace import save

HLS = "gsthlsdemux-stream.c"
FIND = "gsttypefindfunctions.c"
PINS = {
    HLS: "82062aec60000ae7914690a2430c037c525a5ce430c300b2af320787b6da04b8",
    FIND: "ac3850c2f9ec6b996298f76991dca4e035d48824e040042922c2eb49951418b0",
}
RULE_FILE = ROOT / "examples/vtt-rules.json"


def require(condition, msg="근거가 불완전해 조사를 보류합니다"):
    if not condition:
        raise ValueError(msg)


def check_player(run):
    paths = {r["path"]: r for r in run["requests"] if r["status"] == 200}
    require(set(paths) == {"/video.ts", "/subtitle.vtt", "/master.m3u8", "/vid.m3u8", "/text.m3u8"})
    raw = bytes.fromhex(run["subtitle_hex"])
    import hashlib

    require(
        paths["/subtitle.vtt"]["sha256"] == hashlib.sha256(raw).hexdigest()
        and paths["/subtitle.vtt"]["size"] == len(raw)
    )
    return paths


def player_facts(run):
    check_player(run)
    events = run["events"]

    def pos(track, s):
        return [i for i, e in enumerate(events) if e["track"] == track and s in e["text"]]

    media = pos("media", "Typefind result: video/mpegts")
    text = pos("text", "at_eos:0 do_typefind:1 uri:/subtitle.vtt")
    wait = pos("text", "Not enough data to typefind")
    finish = pos("text", "at_eos:1 do_typefind:1 uri:/subtitle.vtt")
    errors = pos("demux", "Could not determine type of stream")
    facts = []
    if media:
        facts.append(["player", "detected", "video/mpegts"])
    if text:
        facts.append(["player", "has-track", "subtitle.vtt"])
    if (
        errors
        and run["status"] == "error"
        and run["details"][-1] == "Could not determine type of stream"
    ):
        facts.append(["player", "bus-error", "type-not-found"])
    if (
        media
        and text
        and wait
        and finish
        and errors
        and text[0] < wait[0] < finish[0] < errors[0]
        and media[0] < finish[0]
    ):
        facts.append(["subtitle.vtt", "pending-then-drained", "true"])
    facts.append(["subtitle.vtt", "contains", run["subtitle_hex"]])
    return facts


def prepare(src, run, probe):
    require(
        probe["variant"] == "before" and set(probe["cases"]) == {"header6"}, "수정 전 최초 관측만 허용"
    )
    require(all(probe["source_sha256"][file] == pin for file, pin in PINS.items()))
    lines = {file: verified(src / file, pin).read_text().splitlines() for file, pin in PINS.items()}
    refs = []
    for name, numbers in [
        (HLS, [401, 403, 413, 414, 417, 419, 420, 421, 785, 907, 911]),
        (FIND, [5078, 5080, 5083, 5100, 5104]),
    ]:
        refs.extend(f"{name}:{n}  {lines[name][n - 1].strip()}" for n in numbers)
    functions = probe["functions"]
    detector = "webvtt_type_find"
    calls = {
        (name, site["line"], site["name"]) for name, fn in functions.items() for site in fn["calls"]
    }
    test = "gst_hls_demux_typefind_stream"
    require(
        {
            (detector, 5078, "gst_type_find_peek"),
            (detector, 5104, "gst_type_find_suggest"),
            (test, 403, "gst_type_find_helper_for_data"),
            (test, 414, "gst_element_message_full"),
            (test, 419, "gst_debug_log"),
        }
        <= calls
    )
    prefix = re.search(r'memcmp \(data, "([A-Z]+)", (\d+)\)', lines[FIND][5082])
    peek = re.search(r"gst_type_find_peek \(tf, 0, (\d+)\)", lines[FIND][5077])
    require(prefix and peek)
    sample = prefix[1].encode("ascii")
    required = int(peek[1])
    item = probe["cases"]["header6"]
    require(item["bytes"] == len(sample) == int(prefix[2]))
    key = sample.hex()
    a, z = item["initial"], item["eos"]
    facts = player_facts(run)
    facts.extend(
        [
            ["probe", "first-return", a["flow"]],
            ["probe", "final-return", z["flow"]],
            [detector, "requires-after-prefix", str(required)],
        ]
    )
    if a["pending_bytes"] == item["bytes"] and not a["done"]:
        facts.append(["probe", "retained", key])
    if not z["pending_bytes"] and z["typefind_calls"] == 1:
        facts.extend([["probe", "drained", key], ["probe", "detector", detector]])
    if z["error"] == "Could not determine type of stream":
        facts.append(["probe", "posted", "type-not-found"])
    if required - len(sample) == 1:
        facts.append([key, "short-by-one", str(required)])
    if "0xa" in lines[FIND][5099]:
        facts.append([detector, "allows", "LF"])
    return dict(
        files=PINS,
        refs=refs,
        player=run,
        observation=item,
        ast_sha256=probe["ast_sha256"],
        facts=facts,
        required=required,
        core=probe["runtime"],
    )


def investigate(data):
    rules = json.loads(RULE_FILE.read_text())
    result = compare(data, rules)
    proof = {p["rule"]: p["fact"] for p in result["on"]["derived"]}
    run = data["player"]
    n = len(bytes.fromhex(run["subtitle_hex"]))
    m = data["observation"]
    off = [
        f"영상과 자막 모두 HTTP 200이다. 영상은 MPEG-TS로 인식됐고, 자막 조각의 길이는 {n}바이트다.",
        f"수정 전 함수에서 최초 반환은 {m['initial']['flow']}, 조각 끝에서 다시 호출하면 {m['eos']['flow']}다.",
        f"검출기는 처음 {data['required']}바이트를 요청한다. WEBVTT 뒤에 허용하는 문자는 공백·탭·CR·LF다.",
    ]
    on = []
    if "trace" in proof:
        on.append(
            f"영상 디코더를 바꾸기 전에 {proof['trace'][2]}부터 본다. 보류된 자막을 다시 검사한 뒤 공통 오류가 올라왔다."
        )
    if "pending" in proof:
        on.append(
            "첫 OK는 보류를 뜻한다. 911행의 재검사 호출은 반환값을 저장하지 않는다. 버스에 올라온 오류도 함께 확인한다."
        )
    if "boundary" in proof:
        on.append(
            "검출기가 6바이트 헤더 다음 문자를 읽기 전에 멈춘다. 길이만 부족했는지 구분 문자도 필요한지 가른다."
        )
    trial = "판단 보류 · 같은 트랙의 끝 처리와 입력 원문을 다시 확인한다."
    if "transfer" in proof:
        trial = "영상과 목록은 그대로 두고 자막 끝에 LF 한 바이트만 붙인다. 이어서 LF를 X로 바꿔 길이가 같아도 결과가 달라지는지 확인한다."
    result["advice"] = dict(off=off, on=on, experiment=trial)
    return result


if __name__ == "__main__":
    src, incident, pre, out = map(Path, sys.argv[1:])
    result = investigate(prepare(src, json.loads(incident.read_text()), json.loads(pre.read_text())))
    require(not out.exists())
    save(out, result)
    print(result["advice"]["experiment"])
