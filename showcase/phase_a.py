import sys
import subprocess
from lab import (
    A,
    AG,
    B,
    ISSUE_A,
    TOPIC,
    TP,
    approve,
    browsers,
    choose,
    commit,
    event,
    expect,
    feed,
    git,
    out,
    pick,
    repo,
    runprobe,
    save,
    search,
    shot,
    state,
    wait,
)

TITLE = "TV-241 · 1배속 복귀 때 이전 구간의 버퍼가 섞인다"
TEST = "TV-241 · 플러시 전후 비교 및 회귀 시험"
CONDITION = "audiotp 역재생 후 1배속 복귀"
NEXT = "먼저 큐 길이와 새 PCM의 입력·출력 피크를 함께 비교한다. 큐가 비었고 입력부터 0이면 상류의 음소거 해제를 확인한다."


def issue(body, status, observation=None):
    fields = (
        dict(share_topic=TOPIC[1:], share_condition=CONDITION, share_observation=observation)
        if observation
        else {}
    )
    feed(
        A,
        TP,
        "case",
        dict(
            kind="issue",
            issue=ISSUE_A,
            build="LAB-126",
            title=TITLE,
            body=body,
            status=status,
            refs=["TRACE-274"],
            **fields,
        ),
    )


def main():
    assert state(A)["total"] > state(B)["total"] == 85
    assert state(B, TOPIC, "team")["total"] == 0
    with browsers() as (a, b):
        search(a, "역재생")
        expect(a.locator("#detail h2")).to_contain_text("첫 정방향 샘플")
        shot(
            a,
            "공개 소스",
            "같은 증상을 조사할 출발점",
            "담당자가 정한 필수 근거 10개가 확인돼 조사 순서가 나타났다. 이전 크기 시험과 이번 전환 문제를 구분한다.",
            "필수 근거 10/10",
        )
        base = "실험 조건 · 48 kHz 스테레오, 10 ms PCM. 역재생 중 다른 위치로 건너뛴 뒤 1배속으로 복귀한다."
        issue(
            "접수 · 첫 새 PCM보다 앞서 이전 구간의 버퍼가 관측된다는 시험 요청.\n\n"
            + base
            + "\n합격 조건 · 이전 구간 버퍼 0개, 새 PCM 값 보존.\n\n비공개 시험 번호 · PRIVATE-A-771",
            "접수",
        )
        wait(A, ISSUE_A, lambda v: v["total"] == 1, "ticket")
        search(a, ISSUE_A)
        choose(a, TITLE)
        before = pick(A, ISSUE_A, TITLE)
        shot(
            a,
            "장애 접수",
            "A가 받은 문제와 합격 기준",
            "이슈 파일이 생성되자 1건이 나타났다. 이전 구간의 버퍼가 새 입력보다 먼저 나오는지를 측정한다.",
            "TV-241 · 1건",
        )
        commit(
            A,
            "seek.py",
            'def transition(jump):\n    return "plain"\n',
            "TV-241 · 위치 이동 시 기존 전환 순서 재현",
        )
        first = runprobe("plain", "A-before")
        assert first["old_count"] == first["old_empty"] == 3 and first["old_silent"] == 0
        raw = f"플러시 없음 · 역방향 큐 {first['queue_before']}개 → 새 세그먼트 직전 {first['queue_at_segment']}개.\n이전 PTS {first['old_pts_ms']} ms · 크기 {first['old_bytes']} B.\n새 PCM {first['output_bytes']:,} B · PTS {first['output_pts_ms']:,} ms · 피크 {first['output_peak']:,}.\nGStreamer 크기 검사 오류 {first['critical']}건은 별도 조사."
        feed(
            A,
            TP,
            "trace-before",
            dict(
                kind="log",
                title="TV-241 · 역재생 종료 직전 큐와 첫 출력",
                body=raw,
                issue=ISSUE_A,
                run="A-before",
                build="LAB-126",
                event="segment",
                queue="3",
                plugin="audiotp",
                refs=["TRACE-274", "TP-SEGMENT"],
            ),
        )
        issue(
            "재현됨 · 새 PCM 전에 0바이트 버퍼 3개가 나왔다.\n\n"
            + raw
            + "\n\n비공개 시험 번호 · PRIVATE-A-771",
            "재현",
        )
        wait(
            A,
            ISSUE_A,
            lambda v: v["total"] == 3 and any("재현됨" in i["body"] for i in v["items"]),
            "first_result",
        )
        # Do not refresh, submit, or call scan. Wait for the five-second UI poll.
        expect(a.locator("#detail .lead")).to_contain_text("재현됨")
        after = pick(A, ISSUE_A, TITLE)
        assert before["id"] == after["id"] and before["version"] != after["version"]
        event("auto_refresh_verified", issue=ISSUE_A, same_card=True, version_changed=True)
        shot(
            a,
            "자동 갱신",
            "같은 이슈에 새 측정값과 커밋이 붙었다",
            "수집 버튼과 새로고침을 누르지 않았다. 파일과 Git 변경을 감지해 같은 카드의 버전이 바뀌었다. 0바이트 버퍼로는 재생된 무음 길이를 계산할 수 없다.",
            "1건 → 3건",
        )
        search(a, "TP-FLUSH")
        choose(a, "FLUSH_START와 FLUSH_STOP의 차이")
        shot(
            a,
            "코드 확인",
            "무엇을 바꿀지 원문에서 찾는다",
            "FLUSH_STOP 분기는 역방향 큐를 비운다. 이를 근거로 A는 위치가 바뀔 때만 전환 순서에 플러시를 추가하기로 했다.",
            "gstaudiotp.c · 296–305행",
        )
        sha = commit(
            A,
            "seek.py",
            'def transition(jump):\n    return "flush" if jump else "plain"\n',
            "TV-241 · 위치가 바뀔 때만 새 세그먼트 전에 플러시",
        )

        def apply(jump):
            return subprocess.check_output(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    "from seek import transition;print(transition(" + str(jump) + "))",
                ],
                cwd=repo(A),
                text=True,
            ).strip()

        assert apply(False) == "plain"
        runs = [runprobe(apply(True), f"A-after-{j}") for j in (1, 2, 3)]
        assert all(
            r["old_count"] == 0 and r["output_peak"] == 1200 and r["queue_at_segment"] == 0
            for r in runs
        )
        fix = runs[0]
        test = f"통과 · 3회 모두 이전 시각의 버퍼 0개.\n\n변경 전   큐 {first['queue_at_segment']}개 / 이전 버퍼 {first['old_count']}개 / 새 PCM 피크 {first['output_peak']:,}\n변경 후   큐 {fix['queue_at_segment']}개 / 이전 버퍼 {fix['old_count']}개 / 새 PCM 피크 {fix['output_peak']:,}\n\n위치 이동 때만 FLUSH_START와 FLUSH_STOP을 추가했다.\n역방향 크기 검사 오류는 매회 3건으로 남았다."
        feed(
            A,
            AG,
            "qa",
            dict(
                kind="test",
                title=TEST,
                body=test,
                issue=ISSUE_A,
                test="QA-241",
                build="LAB-126",
                commit=sha,
                result="PASS",
                share_topic=TOPIC[1:],
                share_condition=CONDITION,
                share_next=NEXT,
                refs=["TRACE-274", "TP-FLUSH"],
            ),
        )
        issue(
            "해결 · 실험용 플레이어에서 위치 이동 전에 플러시를 적용했다.\n\n"
            + test
            + "\n\n비공개 시험 번호 · PRIVATE-A-771",
            "시험 통과",
            f"위치 이동 전 플러시를 추가하자 이전 PTS의 0바이트 버퍼가 {first['old_empty']}개에서 {fix['old_empty']}개로 줄었다.",
        )
        wait(
            A,
            ISSUE_A,
            lambda v: v["total"] == 5 and any("해결" in r["body"] for r in v["items"]),
            "fixed",
        )
        search(a, ISSUE_A)
        choose(a, TEST)
        shot(
            a,
            "수정과 시험",
            "A가 전환 순서를 고치자 이전 버퍼가 사라졌다",
            "실험용 플레이어만 수정했다. 새 PCM의 값은 보존됐다. 공개 플러그인 자체나 TV 음향 출력까지 고쳤다는 뜻은 아니다.",
            "회귀 시험 3/3 통과",
        )
        search(b, TOPIC, True)
        expect(b.locator("#total")).to_have_text("0건")
        assert state(B, ISSUE_A)["total"] == state(B, TOPIC, "team")["total"] == 0
        shot(
            b,
            "공유 전",
            "B에게는 아직 아무것도 보이지 않는다",
            "A의 개인 업무에는 이슈·로그·커밋·시험이 5건 쌓였지만 B의 팀 검색은 0건이다. 공개 소스와 개인 활동은 분리돼 있다.",
            "팀 0건",
        )
        condition = TOPIC + " 조건=audiotp 역재생 후 1배속 복귀"
        approve(
            a,
            TITLE,
            condition
            + " | 관측=위치 이동 전 플러시를 추가하자 이전 PTS의 0바이트 버퍼가 3개에서 0개로 줄었다.",
            ISSUE_A,
            draft=True,
            preview=True,
        )
        approve(
            a,
            TEST,
            condition
            + " | 다음=먼저 큐 길이와 새 PCM의 입력·출력 피크를 함께 비교한다. 큐가 비었고 입력부터 0이면 상류의 음소거 해제를 확인한다.",
            ISSUE_A,
            draft=True,
        )
        assert len(state(B, TOPIC, "team")["answer"]["sources"]) == 2
        assert state(B, "PRIVATE-A-771")["total"] == state(B, "PRIVATE-A-771", "team")["total"] == 0
        assert state(B, ISSUE_A)["total"] == state(B, ISSUE_A, "team")["total"] == 0
        shot(
            a,
            "공유 승인",
            "공개할 관측과 다음 실험만 A가 승인한다",
            "A가 이슈와 시험에서 각각 한 문구를 승인했다. 원문, 사내 시험 번호, 파일 경로는 공개하지 않았다. 관측은 측정값으로, 다음 조사는 사전에 정한 절차로 초안을 만들었다.",
            "승인 문구 2개",
        )
        event(
            "permission_assertion", user=B, private_case_matches=0, private_marker_matches=0, approved=2
        )
        save(
            out / "A-change.json",
            dict(
                diff=git(repo(A), "diff", "HEAD~1", "HEAD"),
                commits=git(repo(A), "log", "-2", "--format=%h %s"),
            ),
        )


if __name__ == "__main__":
    main()
