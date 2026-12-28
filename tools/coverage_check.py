"""Compare a *proposal* with reviewed code spans. Never feed the reference into discovery."""

import argparse
import json
from pathlib import Path


def collect(spec):
    keys, anchors = {}, {}
    for p in spec["packages"]:
        for s in p["sources"]:
            for path, ranges in s.get("windows", {}).items():
                key = (p["name"], p["version"], path, s["pins"][path])
                lines = keys.setdefault(key, set())
                for a, b in ranges:
                    if a < 1 or b < a or b - a > 100000:
                        raise ValueError("잘못된 평가 범위")
                    lines.update(range(a, b + 1))
                for rec in s.get("anchors", {}).get(path, []):
                    if rec["anchor"] in anchors:
                        raise ValueError("중복된 근거 ID")
                    span = range(rec["line"], rec.get("end_line", rec["line"]) + 1)
                    if not 1 <= len(span) <= 100001 or not set(span) <= lines:
                        raise ValueError("검토 범위 밖의 주석")
                    anchors[rec["anchor"]] = (key, span)
    return keys, anchors


def compare(proposal, review):
    auto, _ = collect(proposal)
    ref, anchors = collect(review)
    counts = dict(full=0, partial=0, missing=0)
    details = []
    for name, (k, span) in anchors.items():
        n = len(auto.get(k, set()).intersection(span))
        status = "full" if n == len(span) else "partial" if n else "missing"
        counts[status] += 1
        details.append(
            dict(
                anchor=name,
                package=k[0],
                path=k[2],
                first=span.start,
                last=span.stop - 1,
                included=n,
                status=status,
            )
        )
    code = {
        k
        for k in ref
        if k[2].lower().endswith((".c", ".h", ".cc", ".hh", ".cpp", ".hpp", ".cxx", ".hxx"))
    }
    return dict(
        scope="검토 표본과의 비교만 가능 · 정답률 아님",
        counts=counts,
        common_files=len(ref.keys() & auto.keys()),
        review_only=len(ref.keys() - auto.keys()),
        proposal_only=len(auto.keys() - ref.keys()),
        reviewed_code=sum(len(ref[k]) for k in code),
        common_code=sum(len(ref[k] & auto.get(k, set())) for k in code),
        details=details,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("proposal", type=Path)
    cli.add_argument("reviewed", type=Path)
    args = cli.parse_args()
    print(
        json.dumps(
            compare(
                *(json.loads(p.read_text(encoding="utf-8")) for p in (args.proposal, args.reviewed))
            ),
            indent=2,
            ensure_ascii=False,
        )
    )
