"""Verify the common pipeline in temporary workspaces. The resulting report never grants access."""

import argparse
from datetime import datetime, timezone
from html import escape
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from tools import scale_check
from tools.pilot_flow import replay
from tools.coverage_check import compare
from tools.operate import prepare

# A human adjudicates each decision. Test outcomes cannot grant authority.
REVIEWS = [
    (
        "제품·패키지 담당",
        "실제 제품에 포함되는가",
        "설치 목록, 변형별 빌드 옵션, 실제 로딩한 플러그인과 버전을 대조한다. 확인 전에는 공개 코드의 후보로만 쓴다.",
    ),
    (
        "원천 소유자·보안",
        "누가 무엇을 볼 수 있는가",
        "소유자별 허용 경로와 보존 기간, 팀 공개 범위, 탈퇴·정정 시 철회 경로를 승인한다. 실운영에는 별도 인증과 접근 통제가 필요하다.",
    ),
    (
        "모듈 개발자",
        "어떤 증거를 필수로 둘 것인가",
        "미열람 표본과 실제 장애 경계를 대조한다. 빠진 구간과 동명 심벌, 적용 조건을 검토하고 범위·해시·설명·규칙을 확정한다.",
    ),
    (
        "개발자·시험 담당",
        "무엇을 바꾸고 언제 중단할 것인가",
        "고정 조건, 변경 변수, 합격 기준, 회귀·수명 시험을 정한다. 원인 채택, 코드 반영, 제품 출하는 별도 결정이다.",
    ),
    (
        "지식 소유자",
        "팀에 어떤 문장을 남길 것인가",
        "개인 초안에서 기밀과 과잉 일반화를 제거한다. 관측·조건·다음 시험·반례를 확인한 뒤 승인한다. 정정·취소 후에는 다시 판단한다.",
    ),
    (
        "운영·독립 평가자",
        "다음 패키지로 확대해도 되는가",
        "권한 누출과 잘못된 연결, 다음 실험의 적절성, 진단 시간, 개입 시간, 비용을 비교한다. 장애 복구와 부하, 실기기 시험 결과도 확인한다.",
    ),
]

GROUPS = {
    "test_codegraph": "빌드 AST·변경 구간·콜백과 실행 연결",
    "test_issue_advice": "수정 전 이슈 단서, 규칙 제거와 사후 대조",
    "test_vtt": "HLS 자막 경계, 입력 고정과 복원한 코드의 실행 대조",
    "test_emit_selected_ast": "선택 컴파일 조건과 오브젝트 확인",
    "test_trace_probe": "플러그인 진입·호출 지점 계측",
    "test_code_index": "타 패키지 AST·실행 범위와 연결 보류",
    "test_extract": "코드·사양·로그 구분과 공유 초안",
    "test_operate": "실시간 수집, 원천 격리와 중단·복구",
    "test_pilot_flow": "패키지 교체와 조건 불일치",
    "test_pipeline": "권한, 선택 수집, 변경 취소와 철회",
    "test_rollout": "근거 충돌과 범위 밖 반례",
    "test_scale": "명세 확대와 증분 처리",
    "test_team": "다른 페이지의 상충 근거와 반례 표시",
    "test_seed_discover": "미검토 후보, 열람 한도와 경로",
    "test_seed_patch": "패치의 실제 적용 구간 대조",
    "test_workflow": "시점 제한, 실험 추천과 웹 접근",
}


def checks(root):
    if root:
        os.environ["TVKB_TIZEN_ROOT"] = str(root)
    else:
        os.environ.pop("TVKB_TIZEN_ROOT", None)
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    rows = {}

    class Results(unittest.TextTestResult):
        def startTest(self, test):
            rows[test.id()] = "failed"
            super().startTest(test)

        def addSuccess(self, test):
            rows[test.id()] = "passed"
            super().addSuccess(test)

        def addSkip(self, test, reason):
            rows[test.id()] = "skipped"
            super().addSkip(test, reason)

    buf = io.StringIO()
    result = unittest.TextTestRunner(stream=buf, resultclass=Results).run(suite)
    if not result.wasSuccessful():
        print(buf.getvalue(), file=sys.stderr)
    return rows


def public_sample(root):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()

        def scan(name, scope=None):
            work = prepare(base / name, public_root=root, scope=scope)
            work.scan()
            return work

        work = scan("auto")
        first = work.summary
        reviewed = ROOT / "examples/tizen10.1.json"
        coverage = compare(work.spec, json.loads(reviewed.read_text(encoding="utf-8")))
        restart = scan("auto").summary
        second = scan("review", reviewed).summary
        if (
            first["shared"]
            or second["shared"]
            or restart["scan"]["bytes"]
            or first["status"] != "active"
            or second["status"] != "active"
            or not second["records"]
        ):
            raise ValueError("수집·재시작·공유 상태를 확인하세요")
        return dict(first=first, restart=restart, reviewed=second, coverage=coverage)


def render(report):
    def e(s):
        return escape(str(s))

    tests = report["tests"]
    passed = sum(v == "passed" for v in tests.values())
    total = len(tests)
    rows = []
    for group, label in GROUPS.items():
        selected = {k: v for k, v in tests.items() if k.startswith("tests." + group + ".")}
        successful = sum(v == "passed" for v in selected.values())
        actual = len(selected)
        style = "ok" if actual and actual == successful else "hold"
        contents = "".join(f"<li>{e(k.split('.')[-1])} · {e(v)}</li>" for k, v in selected.items())
        rows.append(
            f'<details><summary><span class="{style}">{successful}/{actual}</span>{label}</summary><ul>{contents}</ul></details>'
        )
    reviews = "".join(
        f"<article><label>{e(owner)}</label><h3>{e(q)}</h3><p>{e(why)}</p></article>"
        for owner, q, why in REVIEWS
    )
    pilots = ""
    for data in report.get("pilots", []):
        pilots += f"""<article><label>{e(data["package"])}</label><h3>{e(data["b"]["question"])}</h3>
        <p>{e(data["b"]["decision"])}</p><p class="correction">정정 후 추천 해제<br>{e(data["correction"]["reason"])}</p></article>"""
    scope = ""
    if p := report.get("sample"):
        a = p["first"]
        c = p["coverage"]
        scope = f"""<h2>공개 소스에서 확인한 검토 부담</h2><div class="sheet"><p>두 패키지에서 파일 {a["initial_discovery"]["opened"]}개를 열고 {a["pinned_files"]}개를 색인했다. 초기 후보 {a["records"]}건, 공유 {a["shared"]}건. 무변경 재시작 시 원천 본문 {p["restart"]["scan"]["bytes"]}바이트를 읽었다.</p>
        <p>기존 검토 범위로 교체하면 {p["reviewed"]["records"]}건이다. 검토된 코드 {c["reviewed_code"]}행 중 {c["common_code"]}행이 자동 탐색과 겹쳤다. 두 결과는 합산하지 않는다.</p>
        <b>주석 범위 전체 포함 {c["counts"]["full"]} · 일부 포함 {c["counts"]["partial"]} · 누락 {c["counts"]["missing"]}</b>
        <details><summary>범위 대조 결과 보기</summary><ul>"""
        for row in c["details"]:
            tag = {"full": "전체", "partial": "일부", "missing": "누락"}[row["status"]]
            scope += f"<li>{tag} · {e(row['anchor'])} · {e(row['package'])}/{e(row['path'])} {row['first']}–{row['last']}행</li>"
        scope += "</ul></details><p>기존 검토 표본의 범위와 비교했다. 전체 결함 포착률이나 설명의 정확도를 나타내지 않는다.</p></div>"
    scale = ""
    if s := report.get("scale"):
        scale = (
            '<h2>합성 코드 규모 검사</h2><div class="sheet"><p>'
            + f"{s['packages']:,}개 패키지 · C 파일 {s['c_files']:,}개 · {s['lines']:,}행. 미리 지정한 코드 구간을 사용하는 검사다. 실제 제품에서 모든 파일을 처리하는 시간은 미측정이다.</p>"
        )
        scale += "<table><tr><th>수집 단계</th><th>열람 C 파일</th><th>읽은 바이트</th><th>추출 행</th><th>시간(ms)</th></tr>"
        for k, name in zip(
            ("initial", "idle", "edited", "expanded"),
            ("최초", "변경 없음", "활성·비활성 동시 변경", "패키지 추가"),
        ):
            stage = s[k]
            scale += (
                f"<tr><td>{name}</td>"
                + "".join(
                    f"<td>{stage[j]:,}</td>" for j in ("source_opens", "bytes", "code_lines", "scan_ms")
                )
                + "</tr>"
            )
        scale += "</table></div>"
    state = (
        "검사 실패" if report["errors"] else "일부 미실행" if report["omitted"] else "자동 검사 통과"
    )
    info = " · ".join(map(e, report["errors"] + report["omitted"]))
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>TV 개발 지식 · 횡전개 판정 기록</title><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#f3f6fa;color:#192c44;font:16px/1.68 'Noto Sans CJK KR','Malgun Gothic',sans-serif;word-break:keep-all;overflow-wrap:anywhere}}
    main{{width:min(1120px,92vw);margin:44px auto}}header{{background:#112d48;color:white;padding:34px;border-radius:12px}}header b{{color:#89dfd4}}h1{{font-size:clamp(24px,4vw,36px);margin:12px 0;letter-spacing:-1px}}header p{{color:#dce7f1}}
    h2{{font-size:23px;margin-top:36px}}h3{{font-size:18px;margin:10px 0}}.sheet,article{{background:white;border:1px solid #d9e1eb;border-radius:12px;padding:18px 22px}}.sheet{{overflow:auto}}
    .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(305px,100%),1fr));gap:12px}}label,.ok{{font-weight:700;color:#047062}}.hold,.correction{{color:#944c10}}
    article p,.sheet p{{font-size:15px;margin:10px 0}}summary{{cursor:pointer;padding:12px 0;font-weight:bold}}summary span{{float:right}}summary:hover{{color:#066b9f}}li{{font-size:14px;overflow-wrap:anywhere}}details{{border-bottom:1px solid #dae2ec}}table{{width:100%;min-width:510px;border-collapse:collapse}}th,td{{text-align:right;padding:10px;border-bottom:1px solid #dae2ec}}th:first-child,td:first-child{{text-align:left}}footer{{margin-top:20px;font-size:14px}}@media print{{article,details{{break-inside:avoid}}}}</style>
    <main><header><b>TV 개발 지식 &nbsp; / &nbsp; 횡전개 판정 기록</b><h1>{state} · 제품 확대는 검토 대기</h1>
    <p>회귀 시험 {passed}/{total} 통과 &nbsp; · &nbsp; {e(report["date"])} UTC</p>{info}
    <p>자동 검사는 수집과 접근, 추천의 동작을 확인한다. 실기기 동작과 진단 시간 단축은 별도 평가가 필요하다.</p></header>
    <h2>사람이 결정해야 할 여섯 가지</h2><div class="grid">{reviews}</div>{scope}
    <h2>패키지만 바꾼 합성 인계 시험</h2><p>빈 작업공간에서 시작해 표준 활동을 수집하고 두 문구의 승인을 재생했다. 각 카드에 B의 질문과 추천, 이후 원문 정정으로 추천을 해제한 이유를 담았다.</p>
    <div class="grid">{pilots}</div>{scale}<h2>자동 검사의 범위</h2><div class="sheet">{"".join(rows)}</div>
    <footer>웹 화면 검사 · {e(report.get("ui", "미실행"))}　 공개 코드와 합성 실행 분기 대조 · {e(report.get("transfer", "미실행"))}</footer>
    </main></html>"""


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--public-root", type=Path)
    cli.add_argument("--ui", action="store_true")
    args = cli.parse_args()
    os.umask(0o077)
    folder = args.out.resolve()
    root = args.public_root.resolve() if args.public_root else None
    if not __debug__ or (root and folder.is_relative_to(root)):
        cli.error("일반 Python 모드에서 소스 바깥의 새 출력 폴더를 지정하세요.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    report = dict(
        date=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
        errors=[],
        omitted=[],
        pilots=[],
        tests={},
        production_approved=False,
    )

    def attempt(name, func):
        try:
            return func()
        except Exception as exc:
            print(name, type(exc).__name__, file=sys.stderr)
            report["errors"].append(name)

    report["tests"] = attempt("회귀 검사", lambda: checks(root)) or {}
    if not report["tests"] or "failed" in report["tests"].values():
        report["errors"].append("회귀 검사 실패")
    if "skipped" in report["tests"].values():
        report["omitted"].append("환경 의존 검사 생략")
    paths = sorted((ROOT / "examples/pilot").glob("*.json"))
    if len(paths) < 3:
        report["errors"].append("패키지 입력 누락")
    for path in paths:
        row = attempt(path.stem, lambda: replay(json.loads(path.read_text(encoding="utf-8"))))
        if row:
            report["pilots"].append(row)
    report["scale"] = attempt("합성 규모 검사", scale_check.run)

    def extra(script, *args):
        subprocess.run(
            [sys.executable, ROOT / "tools" / script, *args], cwd=ROOT, check=True, timeout=240
        )
        return "통과"

    if root:
        report["sample"] = attempt("공개 입력 운영", lambda: public_sample(root))
        report["transfer"] = attempt("근거 분기", lambda: extra("check_transfer.py", root)) or "실패"
    else:
        report["omitted"].append("공개 입력 미지정")
    if args.ui:
        report["ui"] = attempt("웹 검사", lambda: extra("check_ui.py")) or "실패"
    else:
        report["omitted"].append("웹 검사 생략")
    (folder / "checks.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (folder / "checks.html").write_text(render(report), encoding="utf-8")
    print(folder / "checks.html", report["errors"], report["omitted"])
    return 1 if report["errors"] else 2 if report["omitted"] and args.ui and root else 0


if __name__ == "__main__":
    sys.exit(main())
