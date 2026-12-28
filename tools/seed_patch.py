"""Export one public, verified SRPM change as a TVKB JSON activity.

Use with one prepared source tree. Never run spec macros, apply a patch, or
export people, source lines, or free text from a mail header.
"""

import argparse
import gzip
import hashlib
import io
import json
import re
from pathlib import Path


def _unique(rows):
    if len(rows) != 1:
        raise ValueError("근거가 없거나 여러 곳에 있어 변경 연결을 보류합니다")
    return rows[0]


def _metadata(spec, number):
    if spec.is_symlink() or spec.stat().st_size > 2_000_000:
        raise ValueError("읽을 수 없는 spec")
    lines = spec.read_text(encoding="utf-8").splitlines()

    def find(pattern):
        return _unique(
            [
                (i, m)
                for i, s in enumerate(lines, 1)
                if (m := re.fullmatch(pattern, s.strip(), re.IGNORECASE))
            ]
        )

    before, _ = find("%prep")
    after, _ = find("%build")
    declaration, match = find(rf"Patch{number}:\s*([\w][\w.+-]*)")
    applied, _ = find(rf"%patch{number}\s+-p1")
    if not declaration < before < applied < after:
        raise ValueError("Patch 선언과 %prep 적용 지시 순서가 일치하지 않습니다")
    depth = 0
    for i, text in enumerate(lines[:applied], 1):
        if re.match(r"^\s*%if", text):
            depth += 1
        if re.match(r"^\s*%endif\b", text):
            depth -= 1
        if i in (declaration, applied) and depth:
            raise ValueError("조건부 패치의 적용 여부는 별도 확인이 필요합니다")
    version = "-".join(find(k + r":\s*([\w.+-]+)")[1][1] for k in ("Version", "Release"))
    return match[1], declaration, applied, version


def _diff(raw, compressed, target, symbol):
    """Find one added signature, keeping only its file's small new-side hunks."""
    source = io.BytesIO(raw)
    expected = f"diff --git a/{target} b/{target}".encode("ascii")
    needle = re.compile(rb"^\+" + symbol.encode("ascii") + rb"\s*\(")
    selected = marked = False
    header = ""
    hits = []
    hunk = None
    with gzip.GzipFile(fileobj=source) if compressed else source as data:
        for i, line in enumerate(data, 1):
            if data.tell() > 64_000_000:
                raise ValueError("패치 해제 한도 초과")
            line = line.rstrip(b"\r\n")
            if i <= 10 and re.fullmatch(rb"Subject: Raw diff [0-9a-f]{7,64}\.\.[0-9a-f]{7,64}", line):
                header = line.decode("ascii").removeprefix("Subject: ")
            if line.startswith(b"diff --git "):
                selected = line == expected
                marked = False
                hunk = None
                continue
            if not selected:
                continue
            if hunk is None and line.startswith(b"+++ "):
                if line != b"+++ b/" + target.encode("ascii"):
                    raise ValueError("패치 대상 경로 불일치")
                marked = True
            if line.startswith(b"@@ "):
                m = re.match(rb"@@ -[0-9,]+ \+(\d+)(?:,(\d+))? @@", line)
                if not marked or not m:
                    raise ValueError("지원하지 않는 변경 구간 형식")
                start, size = int(m[1]), int(m[2] or 1)
                if size > 600:
                    raise ValueError("변경 구간이 600행을 초과합니다")
                hunk = []
            elif hunk is not None and line[:1] in (b"+", b" ") and len(hunk) < size:
                if needle.match(line):
                    hits.append((i, start, size, hunk, len(hunk)))
                hunk.append(line[1:])
    row, start, size, hunk, offset = _unique(hits)
    if start < 1 or len(hunk) != size or hunk[offset + 1 : offset + 2] != [b"{"]:
        raise ValueError("추가된 함수 정의를 확인할 수 없습니다")
    return header, row, start, hunk, start + offset


def seed_patch(spec, number, target, symbol):
    """Match an exact package-relative path, added symbol and complete postimage."""
    spec = Path(spec)
    if (
        not re.fullmatch(r"[A-Za-z_]\w*", symbol, re.ASCII)
        or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.+/-]*", target)
        or Path(target).as_posix() != target
        or ".." in Path(target).parts
        or number < 0
    ):
        raise ValueError("대상 경로나 심벌 오류")
    name, declared, applied, version = _metadata(spec, number)
    patch = spec.parent / name
    dest = spec.parent.parent / target
    for path, limit in ((patch, 16_000_000), (dest, 2_000_000)):
        if path.is_symlink() or path.stat().st_size > limit:
            raise ValueError("허용되지 않는 입력 파일")
    if dest.resolve() != spec.parent.parent.resolve() / target:
        raise ValueError("대상 경로가 패키지 범위를 벗어납니다")
    raw = patch.read_bytes()
    header, row, start, hunk, line = _diff(raw, name.endswith(".gz"), target, symbol)
    postimage = dest.read_bytes().splitlines()
    if postimage[start - 1 : start - 1 + len(hunk)] != hunk:
        raise ValueError("변경 구간과 준비된 소스 불일치")
    sha = hashlib.sha256(raw).hexdigest()
    desc = f" · {header}" if header else ""
    return {
        "kind": "change",
        "title": f"Patch{number} · {symbol} 추가 행 확인",
        "body": (
            f"{spec.name} {declared}행에서 Patch{number} 선언, {applied}행에서 %patch{number} -p1 적용 지시.\n"
            f"{name}{desc} · 원문 {row}행(압축 해제 기준).\n"
            f"{target} {line}행에 {symbol} 정의가 있다. 패치 후 {start}–{start + len(hunk) - 1}행과 일치한다.\n"
            "실제 제품 빌드·호출, 장애 원인과 해결 여부는 미확인."
        ),
        "version": version,
        "revision": "sha256:" + sha,
        "source_id": name,
        "spec": f"{spec.name}:{declared},{applied}",
        "change": f"Patch{number}-{sha[:16]}",
        "target": f"{target}:{line}",
        "symbol": symbol,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("number", type=int)
    parser.add_argument("target")
    parser.add_argument("symbol")
    args = parser.parse_args()
    try:
        card = seed_patch(args.spec, args.number, args.target, args.symbol)
    except (OSError, ValueError, EOFError) as exc:
        parser.error(str(exc))
    print(json.dumps(card, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
