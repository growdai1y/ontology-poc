"""Replay bootstrap decisions inside an isolated workspace. Never changes a live team's scope."""

import json
import sys
import subprocess
import copy
from urllib.request import Request, urlopen
from lab import (
    A,
    AG,
    B,
    HERE,
    R,
    REPO,
    SRC,
    TP,
    browsers,
    choose,
    event,
    expect,
    feed,
    getjson,
    home,
    out,
    save,
    search,
    shot,
    state,
    token,
    wait,
    base,
)
from tools.coverage_check import compare
from tools.seed_discover import discover


def install(a, cfg, label, expected):
    save(home / "config.json", cfg)
    request = Request(
        base() + "/api/scan",
        data=b"{}",
        headers={
            "Content-Type": "application/json",
            "X-TVKB": "1",
            "Authorization": "Bearer " + token(A),
        },
    )
    with urlopen(request, timeout=18) as fd:
        assert json.load(fd)["ok"]
    d = state(A)
    assert d["total"] == expected and d["stats"]["errors"] == 0, (label, d["stats"])
    event("profile_replay", profile=label, records=d["total"], stats=d["stats"])
    a.reload()
    expect(a.locator("#user")).to_have_text(A)
    expect(a.locator("#total")).to_have_text(str(expected) + "건")


def run():
    cfg = getjson(R / "reviewed.json")
    with browsers() as (a, b):
        assert state(A)["stats"]["inventory"] == state(B)["total"] == 0
        a.locator("#status").click()
        expect(a.locator("#coverage")).to_contain_text("선별 분석")
        shot(
            a,
            "빈 작업공간",
            "첫 지식이 생기기 전",
            "두 패키지 이름과 역할만 등록했다. 수집 대상, 시험 결과, 조사 결론은 아직 없다. 사람의 판단과 승인 동작은 기존 예시를 재생한다.",
            "명세 0개 · 개인 기록 0건",
        )
        old = getjson(home / "config.json")
        old["inventory"] = cfg["inventory"]
        install(a, old, "inventory", 0)
        a.locator("#status").click()
        expect(a.locator("#inventory")).to_contain_text("1,100")
        shot(
            a,
            "자동 · 명세 읽기",
            "소스를 열기 전에 패키지를 고른다",
            "공개 Tizen 10.1 Unified 소스 패키지 목록을 읽었다. 담당자가 문제 경계로 지정한 두 패키지만 조사한다. TV 설치 목록은 별도 확인이 필요하다.",
            "명세 1,100개 · 선택 2개",
        )
        plan, disc = discover(
            SRC, [AG, TP], ["audiotp", "GstBaseSink"], ["TV", "FLUSH_STOP", "SEGMENT"]
        )
        save(out / "discovery.json", disc)
        score = compare(plan, getjson(REPO / "examples/tizen10.1.json"))
        save(out / "coverage.json", score)
        assert score["counts"] == dict(full=10, partial=6, missing=25)
        assert sum(p["files"] for p in disc["packages"]) == 8549
        assert sum(p["opened"] for p in disc["packages"]) == 16
        for p in plan["packages"]:
            for s in p["sources"]:
                s["owner"] = A
        install(a, plan, "proposals", 264)
        assert not state(A, "역재생")["answer"]
        a.locator("#status").click()
        expect(a.locator("#coverage")).to_contain_text("264건")
        shot(
            a,
            "자동 · 범위 제한",
            "파일 8,549개 중 본문 16개를 열었다",
            "빌드 파일과 이름 단서로 좁혀 16개를 확인했다. 일치 구간을 찾은 12개를 다시 읽어 264건을 추출했다. RPM 명세 조각도 포함돼 있어 제품 요구사항 수로 해석하면 안 된다.",
            "코드·헤더 6,457개 중 4개 열람",
        )
        a.locator("#personal").click()
        search(a, "audiotp")
        choose(a, "등록 지점 후보 · audiotp")
        shot(
            a,
            "자동 · 원문 후보",
            "등록 코드는 찾았지만 실행은 알 수 없다",
            "audiotp 이름과 등록 지점은 연결됐다. 기존 검토 표본 41건과 사후 대조하니 10건만 범위가 온전히 겹쳤고 길이 보관·무음 생성 구간도 놓쳤다.",
            "완전 10 · 일부 6 · 누락 25",
        )
        curated = copy.deepcopy(cfg)
        for field in ("rules", "start", "suggestions"):
            curated.pop(field, None)
        # Attach work logs and Git only once the source review is complete.
        for p in curated["packages"]:
            p["sources"] = [s for s in p["sources"] if s.get("pins")]
        lowered = copy.deepcopy(curated)
        for p in lowered["packages"]:
            for s in p["sources"]:
                s.pop("anchors", None)
        install(a, lowered, "reviewed windows", 44)
        a.locator("#status").click()
        expect(a.locator("#coverage")).to_contain_text("44건")
        shot(
            a,
            "사람 · 범위 보완",
            "놓친 구간을 포함해 다시 추출한다",
            "사전에 검토한 범위로 교체했다. 코드 4개와 빌드 파일 5개의 지문을 확인하고, 코드 중 658행을 추출기에 보냈다. 앞의 264건과 더하지 않는다.",
            "검토 범위의 자동 추출 44건",
        )
        install(a, curated, "reviewed meanings", 85)
        assert not state(A, "역재생")["answer"]
        search(a, "TP-FLUSH")
        choose(a, "FLUSH_START와 FLUSH_STOP의 차이")
        shot(
            a,
            "사람 · 의미 검토",
            "한 분기가 왜 중요한지 명시한다",
            "담당자가 원문 행과 해시에 묶은 설명 41개를 더했다. FLUSH_STOP에서 큐를 비운다는 설명은 검색되지만, 어떤 실험을 먼저 할지 정한 규칙은 아직 없다.",
            "자동 44 + 검토 주석 41 = 85건",
        )
        broken = copy.deepcopy(cfg)
        for p in broken["packages"]:
            for s in p["sources"]:
                for v in s.get("anchors", {}).values():
                    v[:] = [r for r in v if r["anchor"] != "TP-FLUSH"]
        install(a, broken, "negative control", 84)
        search(a, "역재생")
        decision = state(A, "역재생")["answer"]
        assert decision["sources"] == [] and "TP-FLUSH" in decision["reason"]
        expect(a.locator("#detail h2")).to_contain_text("보류")
        shot(
            a,
            "자동 · 누락 시험",
            "필수 근거 하나를 빼자 제안이 멈췄다",
            "사람이 작성한 조사 규칙을 적용하되 TP-FLUSH 주석만 제외했다. 같은 단어가 다른 문서에 있어도 승인된 근거를 대신할 수 없다. 이 조작은 누락을 재현하는 시험이다.",
            "필수 근거 9/10 · 추천 보류",
        )
        install(a, cfg, "restored reviewed profile", 85)
        assert len(state(A, "역재생")["answer"]["sources"]) == 10
        acquire(a)


def acquire(a):
    # Historical evidence is remeasured before the two tickets. No future ticket answers.
    patch = json.loads(
        subprocess.check_output(
            [
                sys.executable,
                REPO / "tools/seed_patch.py",
                SRC / AG / "srpm/gstreamer.spec",
                "0",
                "subprojects/gstreamer/gst/gstelementfactory.c",
                "gst_element_factory_get",
            ]
        )
    )
    save(out / "patch.json", patch)
    feed(A, AG, "seed-patch", patch)
    wait(
        A,
        "gst_element_factory_get",
        lambda v: any(r["title"] == patch["title"] for r in v["items"]),
        "patch",
    )
    search(a, "gst_element_factory_get")
    choose(a, patch["title"])
    shot(
        a,
        "자동 · 변경 이력",
        "패치가 어느 소스에 반영됐는지 대조한다",
        "별도 지정한 Patch0의 추가 행과 적용 후 소스 108행을 대조했다. 일치한 것은 함수 정의다. 이 이력만으로 제품에서 함수가 호출됐거나 무음이 해결됐다고 결론짓지 않는다.",
        "명세 → 패치 → 소스 1,338행",
    )
    feature = dict(
        kind="feature",
        feature="TRICK-10",
        title="실험 기능 · 재생 방향 전환",
        body="위치 이동 여부와 첫 PCM의 크기·피크를 따로 측정한다. 공개 TV 제품 사양은 미확보.",
    )
    spec = dict(
        kind="spec",
        feature="TRICK-10",
        spec="PCM-48",
        title="실험 사양 · 무음과 빈 버퍼를 구별한다",
        body="S16LE 48 kHz, 2채널, 10 ms라면 480프레임 × 2채널 × 2바이트 = 1,920바이트.\n\n무음 PCM은 길이와 0인 표본을 함께 확인한다. 크기 0인 버퍼만 보고 가청 무음의 길이를 추정하지 않는다.\n\n실험자가 정한 판별 기준이다. TV 제품의 요구 사양은 미확인.",
    )
    feed(A, TP, "feature", feature)
    feed(A, TP, "spec", spec)
    wait(A, "TRICK-10", lambda d: d["total"] == 2, "contract")
    search(a, "TRICK-10")
    choose(a, spec["title"])
    shot(
        a,
        "사람 · 시험 기준",
        "먼저 정상 크기를 계산한다",
        "기능과 시험 사양을 표준 활동으로 가져왔다. 0바이트 버퍼와 표본이 0인 정상 길이의 무음은 다르다. 판별 기준은 실험자가 정했고 수집과 연결은 자동이다.",
        "48,000 × 0.01 × 2 × 2 = 1,920 B",
    )
    directory = out / "experiment"
    subprocess.run(
        [
            sys.executable,
            HERE / "compare.py",
            "--source",
            SRC / TP / "audiotp/src",
            "--probe",
            HERE / "probe",
            "--out",
            directory,
        ],
        check=True,
    )
    result = getjson(directory / "results.json")
    old = result["baseline"]["plain"]
    new = result["size_only"]["plain"]
    assert result["lifetime"] == {k: dict(plain=0, flush=3, muted=3) for k in ("baseline", "size_only")}
    common = dict(issue="SIZE-445", spec="PCM-48", feature="TRICK-10", plugin="audiotp")
    log = dict(
        **common,
        kind="log",
        build="LAB-126",
        run="size-baseline",
        event="gst_buffer_resize_range",
        title="크기 검사 실패 · 0바이트 버퍼 3개",
        body=f"역방향 입력 직후 CRITICAL {old['critical']}회.\n이전 PTS {old['old_pts_ms']} ms · 출력 {old['old_bytes']} B.\n새 입력과 출력은 각각 {old['input_bytes']:,} B.\n확인 위치 · gstaudiotp.c 436–445행, 495–516행.\n원시 기록 · experiment/stderr.log 및 raw.jsonl",
    )
    feed(A, TP, "size-log", log)
    wait(A, "SIZE-445", lambda d: d["total"] == 1, "diagnostic")
    search(a, "SIZE-445")
    choose(a, log["title"])
    shot(
        a,
        "자동 · 실험 로그",
        "원본을 실행하니 크기 검사가 세 번 실패했다",
        "공개 audiotp를 Linux에서 컴파일했다. 플러시가 없는 조건에서 이전 시각의 버퍼는 모두 0바이트다. 길이를 보관하는 지점과 무음 버퍼 할당을 함께 본다.",
        "gst_buffer_resize_range · 3회",
    )
    change = dict(
        **common,
        kind="change",
        title="진단용 임시 사본 · 입력 길이만 따로 보관",
        body="빈 메타버퍼의 크기를 늘리는 대신 원래 길이를 별도 보관하고 할당 때 그 길이를 사용했다. 원본 변경과 제품 배포는 없다.",
        revision=result["size_only_sha256"],
        build="LAB-SIZE",
        change="PROTO-445",
    )
    test = dict(
        **common,
        kind="test",
        build="LAB-SIZE",
        run="size-only",
        change="PROTO-445",
        title="진단 대조 · 길이는 회복했지만 해제는 미확인",
        body=f"크기 오류 {old['critical']} → {new['critical']}건. 이전 PTS는 같고 길이는 {new['old_bytes']} B. 세 버퍼 모두 표본 0.\n별도 수명 시험에서 플러시 없이 요소를 해제했을 때 메타버퍼 해제 관측은 두 구현 모두 0/3. 플러시 조건은 3/3.\n단일 장치·제품 빌드 검증 없음.",
        next="크기 오류와 큐 수명을 분리하고 제품 반영을 보류한다.",
        reason="입력 길이를 별도 보관하자 0바이트가 1,920바이트로 바뀌었지만 해제 여부가 남았다.",
        control="같은 48 kHz 입력과 PTS, 플러시 없음",
        variable="길이 보관·참조 방식만 바꾼 임시 사본",
        boundary="오류 수, 이전 PTS별 바이트 수, 종료 시 해제 횟수",
        unmeasured="해제 0/3은 관측 종료 시점 기준이다. 장기 누수나 TV에서 들리는 무음은 미확인.",
    )
    feed(A, TP, "size-change", change)
    feed(A, TP, "size-test", test)
    wait(A, "SIZE-445", lambda d: d["total"] == 3 and d["answer"], "comparison")
    search(a, "SIZE-445")
    expect(a.locator("#detail h2")).to_contain_text("제품 반영")
    shot(
        a,
        "사람 · 채택 보류",
        "오류가 사라져도 수정 채택은 보류한다",
        "길이 보관 방식만 바꾼 임시 사본에서는 1,920바이트 무음 PCM이 세 개 나왔다. 별도 수명 검사에서 두 구현 모두 플러시 없이 요소를 해제할 때까지 메타버퍼 해제를 확인하지 못했다.",
        "오류 3 → 0 · 해제 관측 0/3",
    )
    assert state(A)["total"] == 91 and state(B)["total"] == 85 and not state(B, "SIZE-445")["items"]
