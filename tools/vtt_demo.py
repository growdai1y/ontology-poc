"""Record the incident, freeze advice, then execute controls and a separate post-patch comparison."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
from tools.vtt_snapshot import snapshot
from tools.vtt_player import experiment, CASES
from tools.vtt_advice import check_player, require
from tvkb.codegraph import sha
from tvkb.workspace import save


def read(p):
    return json.loads(p.read_text())


def validate_hosts(measurements):
    require(set(measurements) == set(CASES))
    fingerprints = set()
    for key, run in measurements.items():
        paths = check_player(run)
        require(run["id"] == key and run["subtitle_hex"] == CASES[key].hex())
        fingerprints.add(
            (
                run["runtime"],
                run["client_sha256"],
                *(v["sha256"] for k, v in sorted(paths.items()) if k != "/subtitle.vtt"),
            )
        )
    require(len(fingerprints) == 1, "대조 중 영상·목록 또는 실행기가 변경됐습니다")


def page(pre, after, advice, host):
    validate_hosts(host)
    for k in ("client_sha256", "core_sha256", "base_sha256", "runtime"):
        require(pre[k] == after[k], "함수 대조 중 공통 조건 변경")
    require(pre["variant"] == "before" and after["variant"] == "after")
    require(
        advice["common"]["player"] == host["header6"]
        and advice["common"]["observation"] == pre["cases"]["header6"]
    )
    require(advice["off"]["input_sha256"] == advice["on"]["input_sha256"])
    require(
        any(p["rule"] == "transfer" for p in advice["on"]["derived"]),
        "실행의 근거가 달라 제안을 보류합니다",
    )
    initial = host["header6"]
    require(initial["frames"] == 0 and initial["status"] == "error")

    def summary(key):
        r = host[key]
        return f"영상 버퍼 {r['frames']}개 · " + ("정상 종료" if r["status"] == "eos" else "오류")

    rows = []
    for key, name in [
        ("header6", "WEBVTT"),
        ("lf7", "WEBVTT + LF"),
        ("invalid7", "WEBVTTX"),
        ("crlf8", "WEBVTT + CRLF"),
        ("cue", "자막 한 줄 포함"),
        ("unrelated", "NOT-VTT"),
    ]:

        def result(probe):
            row = probe["cases"][key]["eos"]
            if row["done"] and row["parser"] == "WEBVTT":
                return "VTT 인식"
            return row["flow"]

        size = pre["cases"][key]["bytes"]
        require(size == after["cases"][key]["bytes"] and (key not in host or size == len(CASES[key])))
        rows.append(
            dict(
                name=name,
                bytes=size,
                before=result(pre),
                after=result(after),
                note=summary(key) if key in host else "함수 대조만 실행",
            )
        )
    reasons = []
    if (
        host["lf7"]["status"] == "eos"
        and host["lf7"]["frames"]
        and host["invalid7"]["status"] == "error"
        and host["invalid7"]["frames"] == 0
    ):
        reasons.append(
            "같은 7바이트라도 LF를 붙이면 영상이 나오고 X를 붙이면 실패했다. 길이와 구분 문자 조건을 함께 확인해야 한다."
        )
    else:
        reasons.append(
            "이번 호스트에서 7바이트 두 조건의 결과가 예상과 달랐다. 재생기 버전과 검출기 구성을 확인한다."
        )
    reasons.append("다시 6바이트로 되돌린 결과도 확인했다. " + summary("repeat6") + ".")
    if after["cases"]["invalid7"]["eos"]["parser"] == "WEBVTT":
        reasons.append(
            "수정본은 WEBVTTX도 VTT로 판정했다. 유효하지 않은 형식까지 허용하는지 회귀 시험에 남긴다."
        )
    reasons.append(
        "Tizen 10.1 공개 패치 0012는 조각 끝에서 형식 인식에 실패하고 WEBVTT 문자열이 보이면 대체 자막과 형식 정보를 설정한다."
    )
    events = initial["events"]

    def event(track, match):
        e = next(e for e in events if e["track"] == track and match in e["text"])
        return f"{track} · {e['file']}:{e['line']} · {e['text']}"

    return dict(
        **advice["advice"],
        title="영상도 자막도 HTTP 200인데 왜 첫 화면이 안 나올까?",
        question="HLS 재생기에서 영상 출력이 0개다. 다음 한 번의 실험에서 어떤 파일의 무엇을 바꿀까?",
        scope=f"Tizen 10.1 공개 HLS 패치 0012 · 재구성한 장애 · 로컬 재생기 {initial['runtime']} / 함수 실험 {pre['runtime']}",
        incident=[
            event("media", "video/mpegts"),
            event("text", "Not enough data"),
            event("text", "at_eos:1"),
            event("demux", "Could not determine"),
        ],
        cases=rows,
        validation=reasons,
        limits=[
            "수정 전후 열은 복원한 Tizen 소스의 형식 검출 함수 결과다. 전체 재생을 판정하지 않는다.",
            f"영상 버퍼 수는 별도 Linux GStreamer {initial['runtime']} 재생기의 디코딩 출력이다. 자막과 영상이 실제 TV에 표시됐는지는 측정하지 않았다.",
            "기존 패치 설명을 보고 설계한 회고 실험이다. 규칙과 관측 항목은 사람이 지정했다. 해결 시간 단축은 측정하지 않았다.",
        ],
        refs=advice["common"]["refs"],
        rules=[r["explain"] for r in advice["rules"]],
        inputHash=advice["on"]["input_sha256"],
    )


def run(source, out, build):
    os.umask(0o077)
    require(not out.exists() and not out.is_relative_to(source) and not out.is_relative_to(ROOT))
    out.mkdir()
    snap = out / "snapshot"
    snapshot(source, snap)

    def launch(name, *arguments):
        subprocess.run(
            [sys.executable, str(ROOT / "tools" / name), *arguments], check=True, timeout=230
        )

    def probe(stage, name, *flags):
        launch(
            "vtt_probe.py",
            "--source",
            source,
            "--core-build",
            build,
            "--snapshot",
            snap / stage,
            "--variant",
            stage,
            "--out",
            out / name,
            *flags,
        )

    with experiment(out / "playbin") as measure:
        seed = measure("header6")
        save(out / "incident.json", seed)
        probe("before", "initial.json", "--incident")
        advice = out / "investigation.json"
        launch("vtt_advice.py", snap / "before", out / "incident.json", out / "initial.json", advice)
        freeze = {
            name: sha(out / name) for name in ("incident.json", "initial.json", "investigation.json")
        }
        save(out / "frozen.json", freeze)
        host = {"header6": seed}
        for key in list(CASES)[1:]:
            host[key] = measure(key)
            print(key, host[key]["status"], host[key]["frames"], flush=True)
    save(out / "player.json", host)
    probe("before", "before.json")
    probe("after", "after.json")
    require(all(sha(out / name) == v for name, v in freeze.items()))
    data = page(read(out / "before.json"), read(out / "after.json"), read(advice), host)
    save(out / "comparison.json", data)
    template = Path(__file__).with_name("vtt_view.html").read_text()
    body = json.dumps(data, ensure_ascii=False).replace("<", r"\u003c")
    (out / "index.html").write_text(template.replace("__VTT_JSON__", body))
    print(out / "index.html")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "out", "build"):
        p.add_argument(key, type=Path)
    args = p.parse_args()
    run(args.source.resolve(), args.out.resolve(), args.build.resolve())
