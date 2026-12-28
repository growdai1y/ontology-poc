from lab import B, ISSUE_B, TOPIC, browsers, choose, expect, search, shot, wait
from case_b import LOG_B, TRACE_B


def read():
    with browsers() as (a, b):
        search(b, TOPIC, True)
        expect(b.locator("#detail h2")).to_contain_text("입력·출력 피크")
        shot(
            b,
            "팀 지식 검색",
            "A의 두 승인 문구가 B의 첫 실험으로 연결됐다",
            "공통 주제와 적용 조건이 일치한다. B는 원문 대신 관측 한 건과 다음 조사 한 건을 함께 본다. 팀 화면에서 확인할 수 있는 출처도 승인 문구 두 건뿐이다.",
            "승인 근거 2건",
        )
        wait(B, ISSUE_B, lambda s: any(r["title"] == LOG_B for r in s["items"]), "show_input")
        search(b, ISSUE_B)
        choose(b, LOG_B)
        shot(
            b,
            "첫 실험",
            "B의 큐는 비었고 입력부터 이미 무음이었다",
            "이전 시각의 버퍼는 0개였다. 새 입력과 출력은 각각 1,920바이트이고 두 피크가 모두 0이었다. B는 플러시를 반복하지 않고 상류 제어를 조사한다.",
            "입력 0 → 출력 0",
        )
        wait(B, ISSUE_B, lambda s: any(r["title"] == TRACE_B for r in s["items"]), "show_trace")
        search(b, ISSUE_B)
        choose(b, TRACE_B)
        shot(
            b,
            "경계 추적",
            "이전 요청의 완료가 현재 요청을 지웠다",
            "모의 앱이 42번 요청을 기다리던 중 41번의 완료 통지가 먼저 왔다. 그때 대기 번호가 사라져 이후 42번 완료에도 음소거가 풀리지 않았다.",
            "요청 42 → 대기 없음",
        )


if __name__ == "__main__":
    read()
