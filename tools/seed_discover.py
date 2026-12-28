"""Propose bounded, unreviewed input windows from authorized package roots only."""

import argparse
import hashlib
import json
import os
import re
import sys
from itertools import islice
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tvkb.collect import SECRET, allowed, signature
from tvkb.extract import CODE_EXTENSIONS, SUPPORTED_NAMES

MAX_ENTRIES = 30000
MAX_BYTES = 262144
MAX_CODE = 4
MAX_BUILD = 6
RADIUS = 12
MAX_LINES = 600
NAMES = SUPPORTED_NAMES - {"readme", "changelog"}
BOUNDARY = re.compile(
    r"\b(?:\w*_(?:register|class_init|sink_event|change_state|chain)|GST_PLUGIN_DEFINE)\s*\("
)
SAFE = {"include": ["*"]}


def names(root, report):
    """Only enumerate names. Stop when the entry budget is consumed."""
    pending = [root]
    while pending:
        current = pending.pop()
        left = MAX_ENTRIES - report["entries"]
        with os.scandir(current) as it:
            batch = list(islice(it, left + 1))
        if len(batch) > left:
            report["truncated"] = True
            batch = batch[:left]
        for node in sorted(batch, key=lambda e: e.name):
            report["entries"] += 1
            rel = Path(node.path).relative_to(root)
            text = rel.as_posix()
            if (
                node.is_symlink()
                or not allowed(text, SAFE)
                or SECRET.search(text)
                or re.search(r"[*?\[\\\x00-\x1f]", text)
            ):
                report["excluded"] += 1
                continue
            if node.is_dir(follow_symlinks=False):
                pending.append(root / rel)
            elif node.is_file(follow_symlinks=False):
                report["files"] += 1
                yield rel
        if report["truncated"]:
            break


def prioritized(files, symbols, report):
    code, build = [], []
    for path in files:
        if path.suffix.lower() in CODE_EXTENSIONS:
            report["code_files"] += 1
            stem = re.sub("[^a-z0-9]", "", path.stem.lower())
            for token in symbols:
                norm = re.sub("[^a-z0-9]", "", token.lower())
                if norm in stem:
                    code.append((stem != norm, path, token))
                    break
        elif path.name.lower() in NAMES or path.suffix.lower() == ".spec":
            build.append(path)
    focus = sorted(code)[:MAX_CODE]
    report["code_matches"] = len(code)
    roots = {p for _, path, _ in focus for p in path.parents}
    targets = []
    for path in build:
        if path.suffix.lower() == ".spec" and len(path.parts) <= 2:
            targets.append((0, path, "패키지 명세"))
        elif len(path.parts) == 1:
            targets.append((1, path, "루트 빌드 선언"))
        elif path.parent in roots:
            targets.append((2 + len(path.parts), path, "일치한 소스의 상위 빌드 선언"))
    report["build_matches"] = len(targets)
    for _, path, reason in sorted(targets)[:MAX_BUILD]:
        yield path, "build", reason
    for _, path, token in focus:
        yield path, "code", "파일명 단서 " + token


def windows(lines, kind, clues):
    evidence = []
    for n, line in enumerate(lines, 1):
        hits = [k for k, pattern in clues.items() if pattern.search(line)]
        if kind == "code" and BOUNDARY.search(line):
            evidence.append((0, n, "등록·이벤트·상태 함수 후보"))
        elif kind == "build" and re.search(r"^\s*(?:Name|Version|Release)\s*:", line, re.IGNORECASE):
            evidence.append((0, n, "RPM 패키지 식별"))
        elif hits:
            priority = 1 if re.search(r"\bcase\b|\bif\b|%if", line) else 2
            evidence.append((priority, n, ",".join(hits)))
    picked = set()
    reasons = []
    for _, n, why in sorted(evidence):
        start, end = max(n - RADIUS, 1), min(n + RADIUS, len(lines))
        if n in picked:
            continue
        group = set(range(start, end + 1))
        if len(picked | group) > MAX_LINES:
            break
        picked.update(group)
        reasons.append({"line": n, "reason": why})
    merged = []
    for n in sorted(picked):
        if merged and merged[-1][1] + 1 == n:
            merged[-1][1] = n
        else:
            merged.append([n, n])
    return merged, reasons, len(picked)


def discover(root, packages, symbols, terms):
    if root.is_symlink():
        raise ValueError("패키지 루트의 심벌릭 링크 금지")
    root = root.resolve()
    manifest = root / "inventory.json"
    if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 32_000_000:
        raise ValueError("허용된 명세 파일 필요")
    rows = json.loads(manifest.read_text(encoding="utf-8"))["packages"]
    index = {p["name"]: p for p in rows}
    if not packages or len(index) != len(rows) or len(set(packages)) != len(packages):
        raise ValueError("중복 명세 또는 패키지 선택 오류")
    if (
        not symbols
        or len(symbols) + len(terms) > 32
        or any(
            not re.fullmatch(r"[A-Za-z][A-Za-z0-9_+.-]{1,79}", word) or SECRET.search(word)
            for word in [*symbols, *terms]
        )
    ):
        raise ValueError("단서에는 영문 식별자를 사용하세요")
    clues = {
        word: re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", re.IGNORECASE)
        for word in symbols + terms
    }
    code_clues = {t: clues[t] for t in terms}
    plan = {"mode": "local", "inventory": str(manifest), "packages": []}
    report = {
        "inventory": len(index),
        "symbols": symbols,
        "terms": terms,
        "limits": {
            "entries_per_package": MAX_ENTRIES,
            "bytes_per_file": MAX_BYTES,
            "code_files": MAX_CODE,
            "build_files": MAX_BUILD,
            "radius": RADIUS,
            "lines_per_file": MAX_LINES,
        },
        "packages": [],
    }
    for serial, name in enumerate(packages, 1):
        path = root / name
        if (
            name not in index
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,79}", name)
            or not path.is_dir()
            or path.is_symlink()
        ):
            raise ValueError("명세와 일치하는 전용 패키지 폴더가 필요합니다")
        source = {
            "id": f"proposal-{serial}",
            "owner": "me",
            "root": str(path),
            "include": [],
            "windows": {},
            "pins": {},
        }
        pkg = {
            "name": name,
            "version": index[name]["version"],
            "status": "자동 후보 · 검토 전",
            "sources": [],
        }
        item = {
            "name": name,
            "entries": 0,
            "files": 0,
            "code_files": 0,
            "excluded": 0,
            "truncated": False,
            "opened": 0,
            "opened_code": 0,
            "bytes": 0,
            "code_lines": 0,
            "inspected": [],
        }
        for rel, kind, reason in prioritized(names(path, item), symbols, item):
            file = path / rel
            key = rel.as_posix()
            row = {"path": key, "kind": kind, "reason": reason}
            item["inspected"].append(row)
            if file.resolve() != file or file.stat().st_size > MAX_BYTES:
                row["skip"] = "경로 또는 크기 제한"
                continue
            before = signature(file)
            with file.open("rb") as fd:
                raw = fd.read(MAX_BYTES + 1)
            item["opened"] += 1
            item["opened_code"] += int(kind == "code")
            item["bytes"] += len(raw)
            if signature(file) != before or len(raw) > MAX_BYTES:
                raise ValueError("탐색 중 원문 변경")
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                row["skip"] = "인코딩 오류"
                continue
            if "\0" in text or "PRIVATE KEY-----" in text:
                row["skip"] = "바이너리 또는 민감 자료"
                continue
            spans, hits, n = windows(text.splitlines(), kind, code_clues if kind == "code" else clues)
            row.update(windows=spans, hits=hits, lines=n)
            if not spans:
                row["skip"] = "해당 줄 없음"
                continue
            source["include"].append(key)
            source["windows"][key] = spans
            source["pins"][key] = hashlib.sha256(raw).hexdigest()
            item["code_lines"] += n if kind == "code" else 0
        item["not_opened"] = item["files"] - item["opened"]
        item["not_opened_code"] = item["code_files"] - item["opened_code"]
        if source["include"]:
            pkg["sources"].append(source)
        plan["packages"].append(pkg)
        report["packages"].append(item)
    return plan, report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--package", nargs="+", required=True)
    cli.add_argument("--symbol", nargs="+", required=True)
    cli.add_argument("--term", nargs="+", default=[])
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.out.resolve().is_relative_to(args.root.resolve()):
        cli.error("출력은 자료원 밖에 둡니다")
    plan, report = discover(args.root, args.package, args.symbol, args.term)
    args.out.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, data in (("proposed.json", plan), ("discovery.json", report)):
        target = args.out / name
        with target.open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        print(target)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"탐색 중단 · {error}") from error
