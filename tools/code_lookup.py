"""Read a local evidence export without rebuilding or loading Clang."""

import argparse
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.code_evidence import read, require, VARIANTS
from tvkb.codegraph import affected, verified


def run_info(r, seq=None):
    lines = [r["id"] + " · " + r["description"]]
    if seq is not None:
        matches = [e for e in r["events"] if e["seq"] == seq]
        require(len(matches) == 1, "해당 실행에서 로그 순번을 확인하세요")
        e = matches[0]
        lines.extend([f"#{seq} {e['text']}", e["reason"]])
        if e.get("function_id"):
            lines.append(f"{e['package']} · {e['file']}:{e['line']} · {e['function']}")
            for s in e["snippet"]:
                lines.append(
                    f"{'>' if e['start'] <= s['line'] <= e['end'] else ' '} {s['line']:5}  {s['text']}"
                )
    for step in r["steps"]:
        if seq is None or seq in step["seqs"]:
            lines.append(
                f"{step['title']}  {step['detail']}  " + " ".join("#" + str(n) for n in step["seqs"])
            )
    return lines


def impact(folder, report, symbol, variant, package=None, file=None, depth=3):
    require(variant in VARIANTS, "알 수 없는 빌드")
    path = folder / (variant + "-graph.json")
    g = read(verified(path, report["graph_sha256"][variant]))
    fs, edges = g["functions"], g["edges"]
    found = [
        f
        for f in fs.values()
        if f["name"] == symbol
        and (not package or f["package"] == package)
        and (not file or f["file"] == file)
    ]
    require(
        len(found) == 1, f"조회 후보 {len(found)}개 · 패키지와 파일 또는 선택 AST 범위를 확인하세요"
    )
    f = found[0]
    fid = f["id"]
    output = [f"{variant} · {f['package']} · {f['file']}:{f['definition']} · {symbol}"]
    for e in edges:
        if e["target"] == fid:
            p = fs[e["source"]]
            output.append(f"{e['label']} · {p['package']}/{p['file']}:{e['line']} {p['name']}")
    for row in affected((fs, edges, g["unresolved"]), fid, depth):
        if row["distance"] > 1:
            output.append("역방향 후보 · " + " → ".join(row["path"]) + " · " + row["reason"])
    for field in f["state_access"]:
        output.append(f"공유 필드 후보 · {field['line']}행 {field['field']} {field['action']}")
    observed = False
    for r in report["runs"]:
        if r["variant"] != variant:
            continue
        hits = [h for h in r["hits"] if h["function_id"] == fid]
        logs = [
            e["seq"]
            for e in r["events"]
            if e.get("function_id") == fid and e.get("match_type") == "location"
        ]
        if not hits and not logs:
            continue
        observed = True
        data = [r["id"], r["description"]]
        for h in hits:
            data.append(f"진입 {h['count']}회")
            data.extend(f"{s['function']} {s['line']}행 {s['count']}회" for s in h["callsites"])
        if logs:
            data.append("위치 일치 로그 " + " ".join("#" + str(i) for i in logs))
        output.append(" · ".join(data))
    if not observed:
        output.append("해당 함수의 진입과 위치 일치 로그 없음 · 실행 여부 미확인")
    for c in report["changes"]:
        if c["function_id"] == fid:
            output.extend([c["unknowns"][0], c["diff"]])
            output.extend(t["mode"] + " · " + t["result"] for t in c["tests"])
    return output


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    sub = p.add_subparsers(dest="what", required=True)
    run = sub.add_parser("flow")
    run.add_argument("run")
    run.add_argument("--seq", type=int)
    symbol = sub.add_parser("impact")
    symbol.add_argument("symbol")
    symbol.add_argument("--variant", choices=VARIANTS, default="baseline")
    symbol.add_argument("--package")
    symbol.add_argument("--file")
    symbol.add_argument("--depth", type=int, choices=range(1, 6), default=3)
    args = p.parse_args()
    try:
        report = read(args.folder / "report.json")
        if args.what == "flow":
            runs = [r for r in report["runs"] if r["id"] == args.run]
            require(len(runs) == 1, "실행 ID를 확인하세요")
            result = run_info(runs[0], args.seq)
        else:
            result = impact(
                args.folder, report, args.symbol, args.variant, args.package, args.file, args.depth
            )
        print("\n".join(result))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
