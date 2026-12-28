"""선택형 웹 회귀 검사. python3 tools/check_ui.py (Playwright 및 Chromium 필요).

임시 시연 홈과 임의의 로컬 포트만 사용한다. 서버 수집은 매초, UI 갱신 확인은
5초 간격이므로 고정 지연 대신 실제 표시 상태를 최대 20초까지 기다린다.
"""

import json
import sys
from contextlib import contextmanager
from pathlib import Path
from shutil import which
from subprocess import PIPE, Popen, TimeoutExpired
from tempfile import TemporaryDirectory
from threading import Timer

from playwright.sync_api import Error, expect, sync_playwright


@contextmanager
def demo(home):
    cmd = [sys.executable, "-m", "tvkb", "--home", str(home), "demo", "--port", "0", "--interval", "1"]
    with Popen(cmd, cwd=Path(__file__).resolve().parents[1], stdout=PIPE) as proc:
        timeout = Timer(30, proc.kill)
        timeout.start()
        try:
            for line in proc.stdout:
                if line.startswith(b"http://127.0.0.1:") and b"/#token=" in line:
                    timeout.cancel()
                    yield line.strip().decode("ascii")
                    return
            raise RuntimeError("30초 안에 시연 서버 주소를 얻지 못했습니다.")
        finally:
            timeout.cancel()
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except TimeoutExpired:
                proc.kill()


def check(page, home):
    ui = page.locator
    detail = ui("#detail")
    results = ui("#results")

    def search(query):
        ui("#q").fill(query)
        ui("#q").press("Enter")
        expect(ui("#filter-info")).to_contain_text(query)

    search("사운드바")
    expect(ui("#detail h2")).to_contain_text("PCM 재협상")
    expect(detail).to_contain_text("판단을 유보할 조건")
    ui("#detail .related").filter(has_text="사운드바를 끈 뒤").click()
    expect(ui("#detail .source-head")).to_contain_text("issues.jsonl:")
    expect(ui("#detail pre")).to_contain_text("5초")
    print("통과 · 사운드바 질문과 다음 조사, 상세 근거")

    title = "시험용 개별 기록"
    body = "사적 메모 UI-9137. 장치 소비 시점을 재확인할 것."
    statement = "출력 전환 직후 PCM 수락과 장치 소비 시각을 구분한다."
    ui("#add").click()
    ui("#new-package").select_option("gst-plugins-tizen")
    ui("#new-kind").select_option("test")
    ui("#new-title").fill(title)
    ui("#new-body").fill(body)
    ui("#save").click()
    expect(ui("#detail h2")).to_have_text(title)
    expect(ui("#detail .lead")).to_have_text(body)
    detail.get_by_role("button", name="팀에 공유").click()
    expect(ui("#statement")).to_have_value("")
    expect(ui("#draft-notice")).to_be_hidden()
    ui("#statement").fill(statement)
    ui("#save").click()
    expect(ui("#detail .info")).to_contain_text(statement)
    ui("#team-view").click()
    expect(ui("#scope-title")).to_have_text("팀 지식")
    expect(ui("#detail .lead")).to_have_text(statement)
    expect(ui("#explore")).not_to_contain_text(title)
    expect(ui("#explore")).not_to_contain_text("UI-9137")
    expect(ui("#detail .source")).to_have_count(0)

    ui("#personal").click()
    expect(ui("#scope-title")).to_have_text("개인 지식")
    search("UI-9137")
    results.get_by_text(title, exact=True).click()
    detail.get_by_role("button", name="공유 철회").click()
    ui("#save").click()
    expect(detail.get_by_role("button", name="팀에 공유")).to_be_visible()
    ui("#team-view").click()
    expect(ui("#scope-title")).to_have_text("팀 지식")
    expect(ui("#results .empty")).to_be_visible()
    expect(ui("#explore")).not_to_contain_text(statement)
    print("통과 · 개인 활동, 승인 문구만 팀에 공개, 공유 철회")

    ui("#personal").click()
    expect(ui("#scope-title")).to_have_text("개인 지식")
    # CI의 구조화된 개인 기록에서만 초안을 만든다. 취소, 편집, 재승인 경계를 검사한다.
    activity = {
        "kind": "log",
        "title": "CI-9801 전환 실험",
        "body": "개인 원문 /private/input.log",
        "share_topic": "역재생복귀",
        "share_condition": "audiotp 역재생 후 1배속 복귀",
        "share_observation": "첫 버퍼 무음",
        "approved": True,
    }
    feed = home / "inputs/tv/issues.jsonl"
    pending = feed.with_suffix(".pending")
    pending.write_text(
        feed.read_text(encoding="utf-8").rstrip() + "\n" + json.dumps(activity) + "\n", encoding="utf-8"
    )
    pending.replace(feed)
    search("CI-9801")
    expect(ui("#detail h2")).to_have_text(activity["title"])
    draft = "#역재생복귀 조건=audiotp 역재생 후 1배속 복귀 | 관측=첫 버퍼 무음"
    detail.get_by_role("button", name="팀에 공유").click()
    expect(ui("#draft-notice")).to_be_visible()
    expect(ui("#statement")).to_have_value(draft)
    ui("#editor").get_by_role("button", name="취소").click()
    ui("#team-view").click()
    expect(ui("#scope-title")).to_have_text("팀 지식")
    expect(ui("#results .empty")).to_be_visible()
    ui("#personal").click()
    expect(ui("#scope-title")).to_have_text("개인 지식")
    search("CI-9801")
    expect(ui("#detail h2")).to_have_text(activity["title"])
    detail.get_by_role("button", name="팀에 공유").click()
    approved = draft.replace("첫 버퍼 무음", "첫 출력 샘플 무음")
    ui("#statement").fill(approved)
    ui("#save").click()
    expect(ui("#detail .info")).to_contain_text(approved)
    detail.get_by_role("button", name="공유 수정").click()
    expect(ui("#draft-notice")).to_be_hidden()
    expect(ui("#statement")).to_have_value(approved)
    ui("#editor").get_by_role("button", name="취소").click()
    ui("#team-view").click()
    expect(ui("#scope-title")).to_have_text("팀 지식")
    expect(ui("#detail .lead")).to_have_text(approved)
    for private in (draft, "CI-9801", "issues.jsonl", "/private/input.log"):
        expect(ui("#explore")).not_to_contain_text(private)
    print("통과 · 비공개 초안, 취소 시 미공개, 승인한 수정본만 공유, 수정 시 초안 덮어쓰기 방지")

    ui("#personal").click()
    expect(ui("#scope-title")).to_have_text("개인 지식")
    search("사운드바")
    expect(ui("#detail h2")).to_contain_text("PCM 재협상")
    expect(results).to_contain_text("spec.md")
    # 이 구간에서는 브라우저를 조작하지 않고 서버 감시와 화면 자동 갱신을 확인한다.
    spec = home / "inputs/tv/spec.md"
    marker = "갱신된 모의 사양"
    pending = spec.with_suffix(".pending")
    changed = spec.read_text(encoding="utf-8").replace("모의 사양", marker, 1)
    pending.write_text(changed, encoding="utf-8")
    pending.replace(spec)
    expect(results).to_contain_text(marker)
    expect(ui("#detail h2")).to_contain_text("PCM 재협상")
    spec.unlink()
    expect(ui("#detail h2")).to_contain_text("보류")
    expect(detail).to_contain_text("RULE-A41")
    expect(results).not_to_contain_text("spec.md")
    print("통과 · 외부 사양 수정과 삭제 자동 반영, 제안 보류")

    page.set_viewport_size({"width": 390, "height": 844})
    expect(results).to_be_visible()
    results.locator(".entry").filter(has_text="사운드바를 끈 뒤").click()
    expect(ui("#detail .source")).to_be_visible()
    expect(results).not_to_be_visible()
    detail.get_by_role("button", name="목록").click()
    expect(results).to_be_visible()
    ui("#menu").click()
    ui("#status").click()
    expect(ui("#coverage")).to_contain_text("전체 패키지 목록 · L0")
    rows = ui("#inventory tbody tr")
    expect(rows.filter(has_text="선별 분석")).to_have_count(2)
    expect(rows.filter(has_text="목록만")).to_have_count(4)
    ui("#inventory-form input").fill("demo-player")
    ui("#inventory-form input").press("Enter")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("gstreamer, gst-plugins-tizen")
    print("통과 · 모바일 목록과 상세 이동, 분석 범위와 L0 의존 패키지 검색")


def main():
    expect.set_options(timeout=20000)
    with (
        TemporaryDirectory(prefix="tvkb-browser-") as tmp,
        sync_playwright() as pw,
        demo(Path(tmp)) as url,
    ):
        browser = pw.chromium.launch(executable_path=which("chromium"))
        try:
            page = browser.new_page()
            page.set_default_timeout(20000)
            try:
                page.goto(url)
            except Error:
                # Playwright의 기본 이동 오류에는 접속 토큰이 포함될 수 있다.
                raise RuntimeError("시연 홈 접속 실패") from None
            expect(page.locator("#workspace")).to_be_visible()
            if "#" in page.url:
                raise AssertionError("접속 후 주소에서 토큰을 제거하지 않았습니다.")
            check(page, Path(tmp))
        finally:
            browser.close()


if __name__ == "__main__":
    main()
