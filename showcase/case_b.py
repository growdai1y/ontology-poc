"""The lab fixture exports B's issue and observations. No user-provided TV code."""

import json
import sys
from lab import (
    AG,
    B,
    HERE,
    ISSUE_B,
    TP,
    browsers,
    choose,
    commit,
    event,
    feed,
    out,
    repo,
    runprobe,
    save,
    search,
    shot,
    state,
    wait,
)

TITLE_B = "TV-392 · 연속 탐색 후 첫 PCM은 있는데 소리가 없다"
LOG_B = "TV-392 · 큐 길이와 새 PCM의 양쪽 피크"
TRACE_B = "TV-392 · 해제 요청과 완료 통지 순서"
QA_B = "TV-392 · 정상 복귀와 음소거 보호 시험"
original = '''"""Test application. Only a completion for the latest request may clear the transition mute."""
class Controller:
    def __init__(self,user_muted=False):
        self.user_muted=user_muted
        self.pending=None
        self.transition_mute=False

    def start(self,number):
        self.pending=number
        self.transition_mute=True

    def completed(self,number):
        expected=self.pending
        self.pending=None
        if expected==number:
            self.transition_mute=False

    def muted(self):
        return self.user_muted or self.transition_mute
'''


def issue(body, status):
    feed(
        B,
        AG,
        "issue",
        dict(kind="issue", title=TITLE_B, issue=ISSUE_B, build="LAB-126", body=body, status=status),
    )


def setup():
    commit(B, "controller.py", original, "실험용 전환 제어기 초기 상태")
    issue(
        "연속으로 두 번 탐색한 뒤 1배속으로 돌아왔다. 첫 버퍼는 1,920바이트인데 PCM 피크가 0이다.\n\n모의 앱의 사용자 음소거는 꺼져 있다. 정상 시험 신호의 피크는 1,200이다.\n\n조사 목표 · 이전 버퍼 유입인지 새 입력의 무음인지 구분하고 현재 요청이 끝난 뒤에만 출력한다.",
        "접수",
    )
    wait(B, ISSUE_B, lambda s: s["total"] == 1, "new_case")
    with browsers() as (a, b):
        search(b, ISSUE_B)
        choose(b, TITLE_B)
        shot(
            b,
            "새 장애",
            "B의 새 문제는 버퍼는 오는데 소리가 없다는 것",
            "연속 탐색이라는 새 조건을 주었다. B의 개인 검색에는 자기 이슈 한 건만 있다. A가 받은 이슈의 비공개 원문은 볼 수 없다.",
            "TV-392 · 1건",
        )


def controller(sequence=(41, 42), user=False):
    # Run the actual edited controller, then map its gate to deterministic raw PCM at the plugin input.
    ns = {}
    body = (repo(B) / "controller.py").read_text()
    if body not in (original, (HERE / "controller.fixed.py").read_text()):
        raise RuntimeError("허용한 모의 제어기와 내용이 다릅니다")
    exec(compile(body, "controller.py", "exec"), ns)  # Only the two fixed lab fixtures.
    x = ns["Controller"](user)
    result = []
    for action, no in [("start", 41), ("start", 42)] + [("completed", n) for n in sequence]:
        getattr(x, action)(no)
        result.append(dict(action=action, number=no, pending=x.pending, muted=x.muted()))
    return result


def variant():
    return "before" if (repo(B) / "controller.py").read_text() == original else "after"


def inspect_gate():
    s = controller()
    fmt = "\n".join(
        f"{i['action']}({i['number']})  →  pending={i['pending']} / mute={i['muted']}" for i in s
    )
    print(fmt)
    feed(
        B,
        AG,
        "events",
        dict(
            kind="log",
            issue=ISSUE_B,
            title=TRACE_B,
            body=fmt,
            build="LAB-126",
            run="B-" + variant(),
            event="control",
            refs=["CB-42"],
        ),
    )
    wait(B, ISSUE_B, lambda x: any(r["title"] == TRACE_B for r in x["items"]), "callback_trace")


def sample():
    s = controller()
    r = runprobe("muted" if s[-1]["muted"] else "flush", "B-" + variant())
    assert r["old_count"] == 0 and r["input_peak"] == r["output_peak"] and r["input_bytes"] == 1920
    body = f"새 세그먼트 직전 큐 {r['queue_at_segment']}개 · 이전 PTS 버퍼 {r['old_count']}개\n입력 {r['input_bytes']:,} B / 피크 {r['input_peak']} → 출력 {r['output_bytes']:,} B / 피크 {r['output_peak']}\n입출력 PCM 바이트는 모두 같다.\n\n플러시가 이미 적용됐다. 새 버퍼의 PTS는 {r['input_pts_ms']:,} ms다. 공통 크기 검사 오류 {r['critical']}건."
    print(body)
    feed(
        B,
        TP,
        "point",
        dict(
            kind="log",
            issue=ISSUE_B,
            title=LOG_B,
            body=body,
            build="LAB-126",
            run="B-" + variant(),
            event="buffer",
            queue=r["queue_at_segment"],
            plugin="audiotp",
            refs=["CB-42"],
        ),
    )
    wait(B, ISSUE_B, lambda x: any(i["title"] == LOG_B for i in x["items"]), "queue_and_peaks")


def verify():
    tests = [
        ("연속 탐색", [41, 42], False, 1200),
        ("이전 완료만 도착", [41], False, 0),
        ("정상 완료", [42], False, 1200),
        ("사용자 음소거", [41, 42], True, 0),
        ("현재 완료 후 늦은 통지", [42, 41], False, 1200),
    ]
    lines = []
    passed = 0
    for i, (name, seq, user, want) in enumerate(tests):
        s = controller(seq, user)
        r = runprobe("muted" if s[-1]["muted"] else "flush", f"B-{variant()}-check-{i + 1}")
        ok = (
            r["input_peak"] == r["output_peak"] == want
            and r["old_count"] == 0
            and r["output_bytes"] == 1920
        )
        passed += int(ok)
        lines.append(
            f"{'통과' if ok else '실패'}   {name}  ·  피크 {r['output_peak']:,}  (기대 {want:,})"
        )
        event("gate_check", case=name, expected=want, pass_test=ok, trace=s)
    body = (
        f"실험용 제어기 {passed}/5 통과 · 새 PCM 1,920 B\n\n"
        + "\n".join(lines)
        + "\n\n역방향 버퍼 크기 검사 오류는 별도 미해결."
    )
    print(body)
    feed(
        B,
        AG,
        "test",
        dict(
            kind="test",
            title=QA_B,
            body=body,
            issue=ISSUE_B,
            build="LAB-126",
            test="QA-392",
            result=f"{passed}/5",
            refs=["CB-42"],
        ),
    )
    wait(
        B,
        ISSUE_B,
        lambda s: any(r["title"] == QA_B and r["body"] == body for r in s["items"]),
        "regression",
    )
    if passed == 5:
        save(out / "B-pass.json", dict(body=body, passed=passed))


if __name__ == "__main__":
    cmd = sys.argv[1]
    q = " ".join(sys.argv[2:])
    event("B_command", cmd=cmd, query=q)
    if cmd == "setup":
        setup()
    elif cmd in ("team", "personal"):
        view = state(B, q, cmd)
        print(
            json.dumps(
                dict(
                    count=view["total"],
                    answer=view["answer"],
                    results=[
                        dict(package=r["package"], body=r.get("body", r.get("statement")))
                        for r in view["items"][:6]
                    ],
                ),
                indent=2,
                ensure_ascii=False,
            )
        )
        event("B_query", q=q, scope=cmd, total=view["total"], answer=view["answer"])
    elif cmd == "sample":
        sample()
    elif cmd == "trace":
        inspect_gate()
    elif cmd == "verify":
        verify()
    else:
        raise ValueError("unknown command")
