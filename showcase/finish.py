import json
from lab import (
    A,
    AG,
    B,
    ISSUE_A,
    ISSUE_B,
    TOPIC,
    approve,
    browsers,
    choose,
    commit,
    event,
    expect,
    exports,
    feed,
    getjson,
    git,
    out,
    repo,
    runprobe,
    save,
    search,
    shot,
    state,
    wait,
)
import case_b
from phase_a import TEST


def finish():
    path = repo(B) / "controller.py"
    assert path.read_text() != case_b.original
    measurements = [json.loads(l) for l in (out / "events.jsonl").read_text().splitlines()]
    observed = [
        r["measured"]
        for r in measurements
        if r["activity"] == "gst_harness" and r["run"] in ("B-initial", "B-before")
    ]
    assert observed[0]["input_peak"] == 0
    runs = [r for r in measurements if r["activity"] == "gate_check"]
    assert (
        len(runs) >= 10
        and sum(r["pass_test"] for r in runs[:5]) == 4
        and all(r["pass_test"] for r in runs[-5:])
    )
    save(
        out / "B-summary.json",
        {"before": runs[:5], "after": runs[-5:], "first_measurement": observed[0]},
    )
    sha = commit(
        B, "controller.py", path.read_text(), "TV-392 · 현재 탐색 요청과 일치할 때만 음소거 해제"
    )
    save(out / "B-change.json", dict(diff=git(repo(B), "diff", "HEAD~1", "HEAD"), commit=sha))
    print("Remeasure the first non-empty buffer")
    case_b.sample()
    corrected = getjson(out / "B-after.json")
    assert corrected["input_peak"] == corrected["output_peak"] == 1200 and corrected["old_count"] == 0
    case_b.issue(
        "해결 · 이전 완료가 최신 요청을 지우지 않도록 수정했다.\n\n41번 완료 시   대기 42 유지 · 음소거 유지\n42번 완료 시   대기 해제 · 전환 음소거 해제\n\n연속 탐색의 첫 PCM 피크   0 → 1,200\n보호 시험 포함   4/5 → 5/5\n\n사용자 음소거가 켜져 있을 때는 그대로 유지한다.",
        "시험 통과",
    )
    wait(
        B,
        ISSUE_B,
        lambda s: (
            s["total"] == 5
            and any(x["body"].startswith("해결") for x in s["items"])
            and any("피크 1200" in x["body"] for x in s["items"])
        ),
        "B_solution",
    )
    with browsers() as (a, b):
        search(b, ISSUE_B)
        choose(b, case_b.TITLE_B)
        shot(
            b,
            "수정 결과",
            "최신 요청의 완료만 전환 음소거를 푼다",
            "완료 번호를 비교한 뒤에만 대기 번호를 지우도록 실험용 제어기를 수정했다. 사용자 음소거는 별도로 유지한다.",
            "새 PCM 피크 0 → 1,200",
        )
        choose(b, case_b.QA_B)
        shot(
            b,
            "회귀 시험",
            "다섯 가지 순서와 보호 조건을 다시 확인했다",
            "연속 탐색 실패가 해소됐다. 이전 완료만 왔거나 사용자가 음소거한 경우에는 계속 무음이었다. 여기서 검증한 범위는 장치에 전달하기 전 PCM까지다.",
            "4/5 → 5/5",
        )
        cond = TOPIC + " 조건=audiotp 역재생 후 1배속 복귀"
        approve(
            b,
            case_b.TITLE_B,
            cond
            + " | 관측=연속 탐색에서 입력부터 무음이었다. 이전 완료가 최신 요청 번호를 지우지 않도록 하자 피크가 0에서 1,200으로 회복됐다.",
            ISSUE_B,
        )
        assert state(A, ISSUE_B)["total"] == 0
        search(a, TOPIC, True)
        expect(a.locator("#total")).to_have_text("3건")
        expect(a.locator("#detail h2")).to_contain_text("입력·출력 피크")
        assert len(state(A, TOPIC, "team")["answer"]["sources"]) == 3
        shot(
            a,
            "지식 환류",
            "이번에는 A가 B의 결과를 받았다",
            "A의 승인 문구 두 건에 B의 관측 한 건이 더해졌다. 개발자 A도 B의 원문 이슈와 커밋은 조회할 수 없었다.",
            "팀 2건 → 3건",
        )
        # Edit the upstream report after a new measurement. No manual rescan or refresh.
        prior = state(B, TOPIC, "team")
        stale = next(x["id"] for x in prior["items"] if "다음=" in x["statement"])
        proof = runprobe("flush", "A-recheck")
        assert proof["critical"] == 3
        report = getjson(exports(A) / AG / "qa.json")
        report["body"] += (
            "\n\n재검토 · 0바이트 버퍼는 무음 PCM이 아니다. 실제 TV의 출력은 측정하지 않았다."
        )
        report.pop("share_next", None)
        feed(A, AG, "qa", report)
        expect(a.locator("#total")).to_have_text("2건")
        expect(a.locator("#detail h2")).to_contain_text("함께 비교")
        updated = state(B, TOPIC, "team")
        assert updated["total"] == 2 and stale not in str(updated) and "다음=" not in str(updated)
        event("old_approval_removed", old_team_id=stale, revision=updated["revision"], team_count=2)
        shot(
            a,
            "자동 · 원문 정정",
            "A의 시험 보고서를 고치자 예전 제안이 내려갔다",
            "수집기가 파일 변경을 감지하면서 이 보고서에서 승인했던 문구가 제외됐다. 나머지 관측 두 건만 남아 기존 실험을 자동 추천하지 않는다.",
            "팀 3건 → 2건",
        )
        approve(
            a,
            TEST,
            cond
            + " | 다음=이전 PTS의 0바이트 버퍼면 플러시 순서를 본다. 새 PCM이 정상 크기인데 입력 피크가 0이면 완료 번호와 음소거 상태를 맞춰 본다.",
            ISSUE_A,
        )
        search(b, TOPIC, True)
        expect(b.locator("#total")).to_have_text("3건")
        expect(b.locator("#detail h2")).to_contain_text("완료 번호")
        final = state(B, TOPIC, "team")
        assert final["total"] == 3 and len(final["answer"]["sources"]) == 3 and stale not in str(final)
        save(
            out / "final-team.json",
            dict(items=final["items"], answer=final["answer"], revision=final["revision"]),
        )
        shot(
            b,
            "사람 · 재승인",
            "다음 담당자는 먼저 두 종류의 버퍼를 구분한다",
            "A가 두 사건을 반영해 조사 절차를 다시 승인했다. 팀은 관측 두 건과 공통 절차 한 건을 재사용한다. 이 시연으로 해결 시간 단축까지 입증할 수는 없다.",
            "관측 2건 + 조사 절차 1건",
        )


if __name__ == "__main__":
    finish()
