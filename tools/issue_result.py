"""Join a frozen pre-change investigation with a later, independent Linux probe and patch record."""

import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.issue_advice import explain
from tools.issue_4458 import collect
from tvkb.workspace import save


def validate(measured, history):
    details = []
    for key in ["forward", "reverse"]:
        run = measured["cases"][key]
        x = run["input"]

        def fmt(z):
            return "[" + ", ".join(z) + "]"

        if len(set(x)) != 2 or any(
            run[k]["status"] != 0 for k in ["before_once", "before_each", "after_once", "after_each"]
        ):
            raise ValueError("입력 또는 상태 확인 필요")
        details.append(
            f"구버전 입력 {fmt(x)} → 묶어서 한 번 {fmt(run['before_once']['formats'])} · 하나씩 반복 {fmt(run['before_each']['formats'])}"
        )
    pairs = list(measured["cases"].values())
    supported = pairs[0]["input"] == pairs[1]["input"][::-1] and all(
        r["before_once"]["formats"] == r["input"][:1] and r["before_each"]["formats"] == r["input"]
        for r in pairs
    )
    details.append(
        "구버전의 두 호출 방식 모두 성공 코드를 반환했다. 반환값만 확인하면 형식 누락을 놓친다."
    )
    details.append(history["after"])
    if all(
        r["after_once"]["formats"] == r["input"][:1] and r["after_each"]["formats"] == r["input"]
        for r in pairs
    ):
        details.append(
            "패치 적용본도 기존 API를 한 번 부르면 첫 항목만 나온다. 추가된 API를 항목별로 호출하면 두 형식이 모두 남았다."
        )
    return dict(
        title="구버전에서 입력 순서를 뒤집자 남는 형식도 바뀌었다"
        if supported
        else "예상과 다른 측정값 · 가설 재검토",
        details=details,
        limits="같은 Linux 코어의 SDP 함수에 합성한 두 형식을 직접 전달했다. 전체 WebRTC 협상과 실제 TV 제품 동작은 검증하지 않았다.",
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("folder", type=Path)
    a = p.parse_args()
    folder = a.folder
    report = explain(json.loads((folder / "investigation.json").read_text()))
    history = collect(a.source.resolve())
    report["validation"] = validate(json.loads((folder / "test.json").read_text()), history)
    save(folder / "patch-review.json", history)
    save(folder / "comparison.json", report)
    template = Path(__file__).with_name("issue_compare.html").read_text()
    data = json.dumps(report, ensure_ascii=False).replace("<", r"\u003c")
    (folder / "comparison.html").write_text(template.replace("__ISSUE_JSON__", data), encoding="utf-8")
    print(folder / "comparison.html")


if __name__ == "__main__":
    main()
