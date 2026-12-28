#!/usr/bin/env python3
"""Index an explicitly selected, trusted Clang build and one normalized run."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tvkb.codegraph import affected, connect, map_event, read_unit, sha, verified

MIB = 1024 * 1024
EVENT_FIELDS = ("seq", "run", "build", "image_sha256", "package", "text", "function", "file", "line")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def text(value, limit=200):
    return isinstance(value, str) and 0 < len(value) <= limit and value.strip() == value


def relative(name):
    return (
        text(name, 1024)
        and not Path(name).is_absolute()
        and ".." not in Path(name).parts
        and "\\" not in name
        and name != "."
        and name == Path(name).as_posix()
    )


def artifact(root, row, key, limit):
    name = row[key]
    require(relative(name), "자료 경로는 매니페스트 하위의 상대 경로여야 합니다")
    path = root / name
    require(path.resolve(strict=True) == path, "자료 경로에 심볼릭 링크가 있습니다")
    return verified(path, row[key + "_sha256"], limit * MIB)


def field_rules(rules):
    for name in ("loggers", "callbacks"):
        pairs = rules.get(name, {})
        require(
            isinstance(pairs, dict)
            and len(pairs) <= 64
            and all(text(k) and type(v) is int and 0 <= v < 64 for k, v in pairs.items()),
            "로그 또는 콜백 인자 위치 오류",
        )
    wrappers = rules.get("wrappers", [])
    require(
        "loggers" in rules and isinstance(wrappers, list) and all(map(text, wrappers)),
        "loggers 또는 wrappers 오류",
    )
    access = rules.get("state_access", {})
    require(
        isinstance(access, dict)
        and all(text(k) and text(v) for k, v in access.items())
        and ("assert_logger" not in rules or rules["assert_logger"] in rules["loggers"]),
        "상태 접근 또는 검사 로거 규칙 오류",
    )
    fields = {key: key for key in EVENT_FIELDS}
    aliases = rules.get("fields", {})
    require(isinstance(aliases, dict) and aliases.keys() <= fields.keys(), "로그 필드 이름 오류")
    fields.update(aliases)
    require(
        all(map(text, fields.values())) and len(set(fields.values())) == len(fields),
        "로그 필드 이름 중복",
    )
    return fields


def load_run(root, spec, fields):
    log = artifact(root, spec, "log", 2)
    events = []
    for seq, raw in enumerate(log.read_text(encoding="utf-8").splitlines(), 1):
        require(seq <= 512, "로그 512건 초과")
        record = json.loads(raw)
        require(isinstance(record, dict), "JSONL 로그 형식 오류")
        e = {k: record[v] for k, v in fields.items() if v in record}
        require(type(e.get("seq")) is int and e["seq"] == seq, "로그 순번 누락 또는 중복")
        require(
            all(e.get(k) == spec[k] for k in ("run", "build", "image_sha256"))
            and e.get("package") in spec["packages"],
            "실행·빌드·이미지·패키지 범위 불일치",
        )
        require(
            isinstance(e.get("text"), str)
            and 0 < len(e["text"]) <= 4096
            and ("line" not in e or type(e["line"]) is int and e["line"] > 0)
            and ("function" not in e or text(e["function"]))
            and ("file" not in e or relative(e["file"])),
            "로그 내용 또는 위치 오류",
        )
        events.append(e)
    require(events and sha(log) == spec["log_sha256"], "로그 누락 또는 변경")
    return events


def impact(query, graph, packages):
    package, name = query["package"], query["name"]
    depth = query.get("depth", 3)
    require(
        package in packages and text(name) and type(depth) is int and 1 <= depth <= 5,
        "심볼 범위·이름·깊이 오류",
    )
    require(query.keys() <= {"name", "package", "file", "usr", "depth"}, "심볼 필드 오류")
    require(
        ("file" not in query or relative(query["file"]))
        and ("usr" not in query or text(query["usr"], 1024)),
        "심볼 경로 또는 USR 오류",
    )
    matches = [
        f
        for f in graph[0].values()
        if f["package"] == package
        and f["name"] == name
        and all(f[key] == query[key] for key in ("file", "usr") if key in query)
    ]
    if len(matches) != 1:
        return dict(
            query=query,
            status="ambiguous" if matches else "unresolved",
            candidate_count=len(matches),
            affected=[],
        )
    fn = matches[0]
    return dict(
        query=query, status="matched", function_id=fn["id"], affected=affected(graph, fn["id"], depth)
    )


def index(manifest):
    """The manifest is an operator-provided allowlist, not a discovery root."""
    manifest = manifest.resolve(strict=True)
    root = manifest.parent
    require(manifest.stat().st_size <= MIB, "매니페스트 1 MiB 초과")
    manifest_hash = sha(manifest)
    spec = json.loads(manifest.read_text(encoding="utf-8"))
    packages, units, rules = spec["packages"], spec["units"], spec["rules"]
    queries = spec.get("symbols", [])
    require(
        text(spec["build"])
        and text(spec["run"])
        and isinstance(packages, dict)
        and packages
        and all(text(k) and text(v) for k, v in packages.items()),
        "빌드·실행·버전 필요",
    )
    require(
        isinstance(units, list)
        and 1 <= len(units) <= 32
        and isinstance(queries, list)
        and len(queries) <= 16,
        "번역 단위 1~32개, 심볼 질의 최대 16개",
    )
    image = artifact(root, spec, "image", 256)
    events = load_run(root, spec, field_rules(rules))
    selected, lines, provenance, seen = [], {}, [], set()
    size = source_size = definitions = calls = 0
    for unit in units:
        key = unit["package"], unit["file"]
        require(
            unit["build"] == spec["build"]
            and key[0] in packages
            and relative(key[1])
            and key not in lines,
            "번역 단위 중복 또는 범위 불일치",
        )
        source = artifact(root, unit, "source", 8)
        product = artifact(root, unit, "ast", 256)
        require(
            source.name == Path(key[1]).name and product.suffix == ".ast",
            "소스 파일 이름 또는 AST 확장자 오류",
        )
        for path in (source, product):
            stat = path.stat()
            identity = stat.st_dev, stat.st_ino
            require(identity not in seen, "동일한 원본 또는 AST 중복 지정")
            seen.add(identity)
        size += source.stat().st_size + product.stat().st_size
        source_size += source.stat().st_size
        require(size <= 512 * MIB and source_size <= 16 * MIB, "소스 또는 AST 합계 한도 초과")
        pins = {k: unit[k] for k in ("package", "file", "source_sha256", "ast_sha256")}
        provenance.append(pins)
        selected.append(
            read_unit(
                dict(
                    pins,
                    version=packages[key[0]],
                    directory=str(root),
                    source=str(source),
                    ast=str(product),
                ),
                rules,
            )
        )
        definitions += len(selected[-1]["functions"])
        calls += sum(len(fn["calls"]) for fn in selected[-1]["functions"])
        require(definitions <= 4096 and calls <= 32768, "함수 또는 호출 한도 초과 · 범위를 좁혀 주세요")
        lines[key] = source.read_text(encoding="utf-8").splitlines()
        require(
            sha(source) == pins["source_sha256"] and sha(product) == pins["ast_sha256"],
            "가져오는 중 소스 또는 AST 변경",
        )
    require(set(packages) == {p for p, _ in lines}, "대상 패키지의 번역 단위 누락")
    graph = connect(selected)
    functions, edges, unresolved = graph
    mapped = []
    for event in events:
        result = map_event(event, functions, lines, rules.get("assert_logger", ""))
        result["input_package"] = event["package"]
        mapped.append(result)
    require(
        sha(image) == spec["image_sha256"] and sha(manifest) == manifest_hash,
        "가져오는 중 실행 이미지 또는 매니페스트 변경",
    )
    return dict(
        build=spec["build"],
        run=spec["run"],
        packages=packages,
        manifest_sha256=manifest_hash,
        image_sha256=spec["image_sha256"],
        log_sha256=spec["log_sha256"],
        units=provenance,
        functions=functions,
        edges=edges,
        unresolved=unresolved,
        events=mapped,
        symbols=[impact(q, graph, packages) for q in queries],
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--manifest", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    try:
        require(not args.out.exists(), "새 출력 파일을 지정해 주세요")
        result = index(args.manifest)
        # Publish privately and atomically, never replacing an existing index.
        with NamedTemporaryFile(mode="w", dir=args.out.parent, encoding="utf-8") as temp:
            json.dump(result, temp, ensure_ascii=False, indent=2)
            temp.flush()
            os.link(temp.name, args.out)
        print(
            json.dumps(
                dict(
                    build=result["build"],
                    run=result["run"],
                    functions=len(result["functions"]),
                    edges=len(result["edges"]),
                    unresolved=len(result["unresolved"]),
                    events=Counter(e["status"] for e in result["events"]),
                )
            )
        )
    except ImportError:
        cli.error("빌드와 호환되는 Python Clang 바인딩이 필요합니다")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
