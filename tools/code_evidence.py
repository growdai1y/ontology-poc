"""Join selected Clang ASTs to synchronized process logs. Never execute a compilation database here."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import difflib
import json
import os
from pathlib import Path
import re
import sys
from itertools import groupby

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from tvkb.codegraph import (
    affected,
    changed_spans,
    connect,
    map_event,
    read_unit,
    sha,
    snippet,
    stable_id,
    verified,
)
from tvkb.workspace import save
from tvkb.extract import MAX_RECORDS
from tools.code_report import render

CORE = "gstreamer"
PLUGIN = "gst-plugins-tizen"
UNIT = "audiotp/src/gstaudiotp.c"
VARIANTS = ("baseline", "size_only")


def read(path):
    if path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("입력 한도 32 MiB 초과")
    return json.loads(path.read_text(encoding="utf-8"))


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def one(candidates):
    return candidates[0] if len(candidates) == 1 else None


def checked_stream(events):
    if not events or len(events) > 4096:
        raise ValueError("비어 있거나 한도 초과한 실행 로그")
    last = -1
    for n, e in enumerate(events, 1):
        require(e["seq"] == n and e["timestamp_ns"] >= last, "중복·누락·역순 로그 · 재수집 필요")
        last = e["timestamp_ns"]
        require(
            (e["variant"], e["mode"]) == (events[0]["variant"], events[0]["mode"]), "다른 실행이 섞임"
        )


def collect_builds(core_root, traces):
    """Adapter for the pinned laboratory experiment. The compiler reader itself is package independent."""
    manifest = read(core_root / "manifest.json")
    results = read(traces / "results.json")
    require(set(results["builds"]) == set(VARIANTS), "두 빌드가 필요합니다")
    for name in ("events.json", "hits.json"):
        verified(traces / name, results["artifacts"][name])
    units = []
    for u in manifest["units"]:
        name = u["file"]
        require(
            name == Path(u["source"]).name and name in ("gstpad.c", "gstbuffer.c"),
            "코어 허용 범위 초과",
        )
        require(Path(u["ast"]).name == u["ast"], "잘못된 AST 경로")
        units.append(
            dict(
                **{k: v for k, v in u.items() if k not in ("file", "ast")},
                ast=str(core_root / u["ast"]),
                file="subprojects/gstreamer/gst/" + name,
                image=manifest["core_sha256"],
                variant="shared",
                package=CORE,
                version="1.24.11-40",
            )
        )
    require(len(units) == 2 and len({u["file"] for u in units}) == 2, "코어 AST 중복 또는 누락")
    for variant in VARIANTS:
        b = results["builds"][variant]
        verified(traces / variant / "probe", b["binary_sha256"])
        verified(traces / variant / "gstaudiotp.o", b["object_sha256"])
        verified(traces / variant / "gstaudiotp.h", b["header_sha256"])
        verified(b["core_library"], b["core_sha256"])
        require(b["core_sha256"] == manifest["core_sha256"], "로드한 코어와 AST의 빌드가 다릅니다")
        require(
            b["header_sha256"] == results["builds"]["baseline"]["header_sha256"], "대조군 헤더 불일치"
        )
        require(all(x["runtime"] == "1.24.11" for x in results[variant].values()), "다른 런타임")
        args = b["ast_arguments"]
        command = one(
            [
                row
                for row in read(traces / variant / "compile_commands.json")
                if Path(row["file"]).name == "gstaudiotp.c"
            ]
        )
        require(
            command
            and args[: args.index("-emit-ast")]
            == command["arguments"][: command["arguments"].index("-c")],
            "오브젝트와 AST의 컴파일 조건 불일치",
        )
        units.append(
            dict(
                variant=variant,
                package=PLUGIN,
                version="1.24.11-69" + (" · 실험 사본" if variant != "baseline" else ""),
                file=UNIT,
                source=str(traces / variant / "gstaudiotp.c"),
                ast=str(traces / variant / "gstaudiotp.ast"),
                compiler=Path(args[0]).name,
                image=b["binary_sha256"],
                command_sha256=sha(traces / variant / "compile_commands.json"),
                object_sha256=b["object_sha256"],
                source_sha256=b["source_sha256"],
                ast_sha256=b["ast_sha256"],
            )
        )
    return results, units


def materialize(units, rules):
    graphs = {}
    source = {}
    builds = []
    loaded = []
    for item in units:
        unit = read_unit(item, rules)
        file = item["file"]
        builds.append(
            dict(
                id=stable_id(item["image"], file),
                variant=item["variant"],
                package=item["package"],
                version=item["version"],
                file=file,
                sha256=item["source_sha256"],
                ast_sha256=item["ast_sha256"],
                object_sha256=item["object_sha256"],
                image_sha256=item["image"],
                command_sha256=item["command_sha256"],
                compiler=item["compiler"],
                definitions=len(unit["functions"]),
            )
        )
        lines = Path(item["source"]).read_text(encoding="utf-8").splitlines()
        loaded.append((item["variant"], unit, lines))
    for variant in VARIANTS:
        subset = [(u, l) for v, u, l in loaded if v in ("shared", variant)]
        graphs[variant] = connect([u for u, _ in subset])
        source[variant] = {(u["package"], u["file"]): l for u, l in subset}
    return graphs, source, builds


def bind_hit(hit, graph):
    functions, edges, _ = graph
    f = one(
        [
            fn
            for fn in functions.values()
            if Path(fn["file"]).name == hit["file"]
            and fn["name"] == hit["function"]
            and fn["start"] <= hit["line"] <= fn["end"]
        ]
    )
    if not f:
        return None
    links = []
    for site in hit.get("callsites", []):
        edge = one(
            [
                e
                for e in edges
                if e["target"] == f["id"]
                and e["kind"] == "call"
                and e["line"] == site["line"]
                and functions[e["source"]]["name"] == site["function"]
                and Path(functions[e["source"]]["file"]).name == site["file"]
            ]
        )
        if edge:
            links.append(dict(**site, caller_id=edge["source"]))
    return dict(
        function_id=f["id"], name=f["name"], count=hit["count"], phases=hit["phases"], callsites=links
    )


def clean_text(text, index):
    # Pointer identity only within this single process. Never carry it across runs.
    def alias(m):
        return index.setdefault(m[0], f"⟨주소{len(index) + 1}⟩")

    return re.sub(r"0x[0-9a-fA-F]{7,}", alias, text).strip()


def steps_for(events, m):
    """Interpret the instrumented playback contract, only with events from this invocation."""
    steps = []
    for phase, records in groupby(events, key=lambda r: r["phase"]):
        group = list(records)
        good = [r for r in group if r.get("match_type") == "location"]

        def at(*words):
            return [r for r in good if any(s in r["text"] for s in words)]

        def add(title, detail, records):
            if records:
                steps.append(dict(title=title, detail=detail, seqs=[r["seq"] for r in records]))

        if phase == "reverse_segment":
            rates = at("rate: -")
            if rates:
                add("역방향 구간 시작", rates[0]["text"] + " · 새 세그먼트의 속도를 읽는다.", rates)
        if phase == "reverse_input":
            entries = at("Input buffer :")
            queue = at("Pushing into reverse queue")
            checks = [r for r in group if r.get("match_type") == "assertion"]
            chain = at("calling chainfunction &gst_audiotp_chain")
            if entries and chain:
                add(
                    "코어에서 플러그인으로",
                    f"패드가 체인 처리기를 호출했다. 역방향 입력 로그 {len(entries)}건을 확인했다.",
                    [chain[0], entries[0]],
                )
            if queue:
                trim = at("trim ")
                seqs = sorted(trim[:1] + checks[:1] + queue[:1], key=lambda k: k["seq"])
                note = (
                    f"할당 한도 검사 실패 {len(checks)}회. "
                    if checks
                    else "이 단계의 크기 검사 오류 없음. "
                )
                add(
                    "메타버퍼를 큐에 저장",
                    note
                    + f"큐 길이 {m['queue_before']}개. 메타버퍼 길이와 최종 출력 길이를 따로 확인한다.",
                    seqs,
                )
        if phase == "flush_stop":
            flush = at("GST_EVENT_FLUSH_STOP")
            clears = at("Flushing buffers in reverse queue")
            if flush and clears:
                add(
                    "이전 구간 폐기",
                    f"큐에서 {len(clears)}개를 꺼냈다. 새 구간 직전 잔량 {m['queue_at_segment']}개.",
                    flush + clears,
                )
        if phase in ("forward_segment", "eos", "discont"):
            outputs = at("Out buffer ts")
            causes = {
                "forward_segment": "새 정방향 구간",
                "eos": "스트림 종료",
                "discont": "불연속 입력",
            }
            markers = at("rate: 1.", "eos event:", "discont", "NEED to reverse")
            desc = f"이전 PTS {m['old_count']}개 · 바이트 {m['old_bytes']}."
            if m["old_empty"]:
                desc += " 빈 버퍼에는 표본이 없다."
            if m["old_silent"]:
                desc += f" 0인 PCM 표본을 담은 출력 {m['old_silent']}개."
            if phase == "eos":
                desc += f" 종료 후 큐 {m['queue_after_eos']}개."
            if phase == "discont":
                desc += f" 새 입력을 포함한 잔량 {m['queue_after_discont']}개."
            add(causes[phase], desc, markers[:1] + outputs)
        if phase == "forward_input":
            peaks = f"새 PCM {m['output_bytes']:,} B · 피크 {m['input_peak']:,} → {m['output_peak']:,}."
            if m["input_peak"] == 0:
                peaks += " 이미 입력이 무음이다. 상류의 음소거 조건을 먼저 확인한다."
            elif m["pcm_equal"]:
                peaks += " 입력과 출력 바이트가 같다."
            add("첫 정방향 샘플", peaks, at("Input buffer :"))
    return steps


def bind_runs(traces, graphs, source, results, rules):
    raw = read(traces / "events.json")
    hits = read(traces / "hits.json")
    expected = {(v, key) for v in VARIANTS for key in results[v]}
    require(
        {(r["variant"], r["mode"]) for r in raw} == expected
        and {(r["variant"], r["mode"]) for r in hits} == expected,
        "실행별 이벤트 또는 계측 묶음이 다름",
    )
    for row in [*raw, *hits]:
        binding = results["builds"][row["variant"]]
        require(
            row["image_sha256"] == binding["binary_sha256"]
            and row["core_sha256"] == binding["core_sha256"],
            "로그와 실행 이미지 불일치",
        )
    runs = []
    for v in VARIANTS:
        for key, description in rules["cases"].items():
            if key not in results[v]:
                continue
            seq = [r for r in raw if r["variant"] == v and r["mode"] == key]
            checked_stream(seq)
            names = {}
            events = []
            for e in seq:
                row = map_event(e, graphs[v][0], source[v])
                row["text"] = clean_text(row["text"], names)
                row["object"] = clean_text(row.get("object", ""), names)
                events.append(row)
            entered = [bind_hit(h, graphs[v]) for h in hits if h["variant"] == v and h["mode"] == key]
            m = results[v][key]
            require(m["mode"] == key, "실행 조건 이름이 다름")
            runs.append(
                dict(
                    id=v + "-" + key,
                    variant=v,
                    mode=key,
                    description=description,
                    metrics=m,
                    binary_sha256=results["builds"][v]["binary_sha256"],
                    core_sha256=results["builds"][v]["core_sha256"],
                    steps=steps_for(events, m),
                    events=events,
                    hits=[h for h in entered if h],
                    unmatched_hits=entered.count(None),
                )
            )
    require(len(runs) == len(expected), "시나리오 이름 또는 사양 누락")
    return runs


def impacted_tests(fid, runs):
    base = {x["mode"]: x for x in runs if x["variant"] == "baseline"}
    after = {x["mode"]: x for x in runs if x["variant"] == "size_only"}
    tests = []
    features = []
    for key, b in base.items():
        a = after.get(key)
        if not a:
            continue
        h = next((x for x in b["hits"] if x["function_id"] == fid), None)
        h2 = next((x for x in a["hits"] if x["function_id"] == fid), None)
        if h or h2:
            features.append(b["description"])
            why = f"함수 진입 {h['count'] if h else 0} → {h2['count'] if h2 else 0}회"
            for site in (h or h2)["callsites"]:
                why += f" · {site['function']} {site['line']}행에서 {site['count']}회"
        else:
            why = "보호 시험 · 해당 함수 진입 미관측"
        first, last = b["metrics"], a["metrics"]
        result = f"이전 출력 길이 {first['old_bytes']} → {last['old_bytes']} B · 크기 오류 {first['critical']} → {last['critical']}회"
        if first.get("no_forward_pcm"):
            result += " · 정방향 입력 없음"
        else:
            result += f" · 새 출력 피크 {first['output_peak']} → {last['output_peak']}"
        tests.append(dict(mode=key, reason=why, result=result, observed=bool(h or h2)))
    return features, tests


def changes_for(graphs, sources, runs):
    file = (PLUGIN, UNIT)
    a, b = [sources[k][file] for k in VARIANTS]
    f1, f2 = [
        {i: f for i, f in graphs[k][0].items() if (f["package"], f["file"]) == file} for k in VARIANTS
    ]
    changed, unknown = changed_spans(a, b, f1.values(), f2.values())
    changes = []
    for fid, edits in changed.items():
        if fid not in f1 or fid not in f2:
            unknown += edits
            continue
        x, y = f1[fid], f2[fid]
        features, tests = impacted_tests(fid, runs)
        diff = list(
            difflib.unified_diff(
                a[x["start"] - 1 : x["end"]], b[y["start"] - 1 : y["end"]], lineterm="", n=1
            )
        )

        # Convert relative hunk positions to source line coordinates.
        def offset(m):
            return f"@@ -{int(m[1]) + x['start'] - 1}{m[2] or ''} +{int(m[3]) + y['start'] - 1}{m[4] or ''} @@"

        patch = "\n".join(
            re.sub(r"^@@ -(\d+)(,\d+)? \+(\d+)(,\d+)? @@", offset, line)
            if line.startswith("@@")
            else line
            for line in diff[2:]
        )

        def calls(f):
            return {(s["line"], s["name"]) for s in f["calls"] if s["kind"] == "call"}

        impacted = affected(graphs["baseline"], fid)
        field_ids = {k["usr"] for k in x["state_access"] if k["usr"]}
        for other in f1.values():
            if other["id"] == fid:
                continue
            matches = [a for a in other["state_access"] if a["usr"] in field_ids]
            if matches:
                impacted.append(
                    dict(
                        function_id=other["id"],
                        distance=1,
                        path=[other["name"], matches[0]["field"], x["name"]],
                        kind="shared_field",
                        reason="공유 상태 후보 · 호출 관계와 구분 · "
                        + matches[0]["field"]
                        + " 필드에 접근한 "
                        + ", ".join(str(a["line"]) for a in matches)
                        + "행",
                    )
                )
        changes.append(
            dict(
                function_id=fid,
                name=x["name"],
                file=UNIT,
                lines=sorted({z["line"] for z in edits if z["side"] == "before"}),
                diff=patch,
                added_calls=sorted(calls(y) - calls(x)),
                removed_calls=sorted(calls(x) - calls(y)),
                affected=impacted,
                features=features,
                tests=tests,
                unknowns=[
                    "입력 길이의 저장과 사용을 함께 바꾼 대조다. 이 함수 하나의 단독 효과로 해석하지 않는다.",
                    "3단계까지의 역방향 경로다. 콜백 등록은 직접 호출과 다르다. 외부 모듈과 해석하지 못한 함수 포인터는 범위 밖이다.",
                    "장기 참조 수명, 다른 포맷, 제품 승인과 실기기 동작은 미확인이다.",
                ],
            )
        )
    return sorted(changes, key=lambda c: -len(c["affected"])), unknown


def prioritize(graphs, sources, runs, changes, rules):
    functions, edges, _ = graphs["baseline"]
    roles = rules["roles"]
    changed = {c["function_id"] for c in changes}
    callers = {
        i["function_id"] for c in changes for i in c["affected"] if i.get("kind") != "shared_field"
    }
    shared = {
        i["function_id"] for c in changes for i in c["affected"] if i.get("kind") == "shared_field"
    }
    callbacks = {e["target"] for e in edges if e["kind"] == "callback"}
    observed = defaultdict(dict)
    for r in runs:
        if r["variant"] != "baseline":
            continue
        logged = Counter(e["function_id"] for e in r["events"] if e.get("match_type") == "location")
        entered = {e["function_id"]: e["count"] for e in r["hits"]}
        for fid in logged.keys() | entered.keys():
            observed[fid][r["mode"]] = dict(logs=logged[fid], hits=entered.get(fid))
    ranking = []
    for fid, f in functions.items():
        contexts = observed[fid]
        rolestr = roles.get(f["name"])
        if not (contexts or fid in changed | callbacks | callers | shared or rolestr):
            continue
        reasons = []
        if fid in changed:
            reasons.append("실험용 두 사본의 변경 행이 이 함수 안에 있다.")
        if fid in callbacks:
            for e in edges:
                if e["kind"] == "callback" and e["target"] == fid:
                    reasons.append(
                        f"{functions[e['source']]['name']} {e['line']}행에서 {e['label']}의 처리기로 등록한다."
                    )
        if fid in callers:
            reasons.append("바뀐 함수를 호출하거나 그 처리기를 등록하는 경로에 있다.")
        if contexts:
            hits = sum(x["hits"] or 0 for x in contexts.values())
            logs = sum(x["logs"] for x in contexts.values())
            if hits:
                reasons.append(f"원본 시험에서 함수 진입 {hits}회 계측. 같은 함수의 반복을 포함한다.")
            if logs:
                reasons.append(f"원본의 로그 {logs}건을 이 함수의 AST 발생 위치와 대조했다.")
        for field in sorted({x["field"] for x in f["state_access"]}):
            ops = ", ".join(
                f"{x['line']}행 {x['action']}" for x in f["state_access"] if x["field"] == field
            )
            reasons.append(
                f"공유 필드 {field} · {ops}. 같은 필드를 다루는 정적 경로이며 동일 객체인지는 별도 확인한다."
            )
        if not contexts:
            reasons.append("정적 연결 후보로 남겼다. 직접 진입이나 로그로 실행을 확인하지 못했다.")
        labels = [rules["cases"][k] for k in contexts]
        feature = (
            labels[0] + (f" 외 {len(labels) - 1}개" if len(labels) > 1 else "")
            if labels
            else "정적 경로 후보"
        )
        data = {k: f[k] for k in ("id", "name", "package", "file", "start", "end", "definition", "usr")}
        lines = sources["baseline"][(f["package"], f["file"])]
        focus = [
            e["line"]
            for e in edges
            if e["source"] == fid and (e["target"] in changed or e["kind"] == "callback")
        ]
        focus.extend(z for c in changes if c["function_id"] == fid for z in c["lines"])
        excerpt = snippet(lines, f["start"], min(f["start"] + 6, f["end"]), 0)
        for line in sorted(set(focus))[:7]:
            excerpt += snippet(lines, line, margin=1)
        excerpt = sorted({s["line"]: s for s in excerpt}.values(), key=lambda s: s["line"])
        priority = (fid in changed, fid in callbacks, fid in callers, bool(rolestr), len(contexts))
        ranking.append(
            (
                priority,
                dict(
                    **data,
                    role=rolestr
                    or (
                        "실행에서 관측된 함수 · 세부 의미 검토 전"
                        if contexts
                        else "정적 경로 후보 · 실제 진입 미확인"
                    ),
                    role_origin="검토한 기능 설명"
                    if rolestr
                    else ("계측" if contexts else "정적 분석"),
                    feature=feature,
                    observed=contexts,
                    reasons=reasons,
                    snippet=excerpt,
                ),
            )
        )
    ranking.sort(key=lambda r: r[0], reverse=True)
    chosen = [dict(**f, rank=rank) for rank, (_, f) in enumerate(ranking, 1)]
    ids = {f["id"] for f in chosen}
    return chosen, [e for e in edges if e["source"] in ids and e["target"] in ids]


def analyze(core, traces, rules):
    results, units = collect_builds(core, traces)
    graphs, sources, builds = materialize(units, rules)
    runs = bind_runs(traces, graphs, sources, results, rules)
    changes, unknown = changes_for(graphs, sources, runs)
    chosen, links = prioritize(graphs, sources, runs, changes, rules)
    statuses = Counter(e.get("match_type", e["status"]) for r in runs for e in r["events"])
    info = dict(
        sources=len(sources["baseline"]),
        definitions=len(graphs["baseline"][0]),
        resolved_edges=len(graphs["baseline"][1]),
        event_mapping=dict(statuses),
        unknown_edits=unknown,
    )
    report = dict(
        title="역재생 복귀 때 빈 버퍼가 나오는 이유",
        summary="입력 길이와 메타버퍼 용량, 큐에서 꺼낸 출력의 크기를 순서대로 비교한다.",
        scope="Tizen 10.1 공개 코드 · Linux 호스트 빌드 · GStreamer 1.24.11-40 + gst-plugins-tizen 1.24.11-69",
        stats=info,
        limits=[
            "TV 프로필로 빌드한 Linux 시험이다. 장치, 스피커, 장기 메모리 수명은 측정하지 않았다.",
            "두 패키지에서 선택한 C 파일 3개를 분석했다. 이벤트는 동기식 시험에서 필터링한 표본이다.",
            "기능 이름과 역할 문구는 시험 사양에서 왔다. 실행 연결은 함수 진입과 로그에 근거한다.",
            "단계의 번호는 해당 실행 안의 순서다. 형식·검사식 역추적은 원문 위치가 없는 후보로 구분한다.",
        ],
        builds=builds,
        functions=chosen,
        edges=links,
        runs=runs,
        changes=changes,
    )
    return report, graphs


def write_activities(out, report):
    """Index bounded activity batches. Only measured or attributed events enter a package."""
    config = dict(mode="local", team="빌드 근거 · 개인 실험", packages=[])
    for pkg in (CORE, PLUGIN):
        version = next(
            u["version"]
            for u in report["builds"]
            if u["package"] == pkg and u["variant"] != "size_only"
        )
        config["packages"].append(
            dict(
                name=pkg,
                version=version,
                sources=[
                    dict(owner="me", id="ast-" + pkg, root="activities/" + pkg, include=["*.json"])
                ],
            )
        )
    root = out / "activities"
    for r in report["runs"]:
        by_pkg = defaultdict(list)
        common = dict(
            build="LAB-" + r["binary_sha256"][:16], run=r["id"], feature="audiotp-" + r["mode"]
        )
        for e in r["events"]:
            if not e.get("package") or e["status"] != "matched":
                continue
            pkg = e["package"]
            label = "" if e["match_type"] == "location" else "후보 · "
            where = f"{e['file']}:{e['line']}"
            body = f"{e['text']}\n{e['reason']} · {where} · {r['description']}"
            by_pkg[pkg].append(
                dict(
                    **common,
                    kind="log",
                    source_id=r["id"] + "-" + str(e["seq"]),
                    phase=e["phase"],
                    title=f"{label}[{r['id']} #{e['seq']}] {e['function']} · {Path(where).name}",
                    event=e["level"],
                    body=body,
                    symbol=e["function"],
                    scope="Linux 실험",
                    reason=e["reason"],
                )
            )
        steps = [
            s["title"] + " · " + s["detail"] + " #" + ",".join(map(str, s["seqs"])) for s in r["steps"]
        ]
        by_pkg[PLUGIN].append(
            dict(
                **common,
                kind="feature",
                title=f"{r['id']} · {r['description']}",
                body="\n".join(steps),
                scope="Linux 실험",
            )
        )
        for pkg, rows in by_pkg.items():
            for i in range(0, len(rows), MAX_RECORDS):
                save(root / pkg / f"{r['id']}-{i // MAX_RECORDS}.json", rows[i : i + MAX_RECORDS])
    fs = {f["id"]: f for f in report["functions"]}
    for pkg in (CORE, PLUGIN):
        rows = []
        for f in fs.values():
            if f["package"] != pkg:
                continue
            calls = [
                f"{e['line']}행 {e['kind']} {fs[e['target']]['name']}"
                for e in report["edges"]
                if e["source"] == f["id"]
            ]
            body = "\n".join(
                [f"{f['file']}:{f['start']}–{f['end']} · {f['role']}", *calls, *f["reasons"]]
            )
            baseline = next(
                u for u in report["builds"] if u["file"] == f["file"] and u["variant"] != "size_only"
            )
            rows.append(
                dict(
                    kind="code",
                    title="원본 AST · " + f["name"],
                    body=body,
                    symbol=f["name"],
                    source_id=f["id"],
                    revision=baseline["sha256"],
                    scope="Linux 실험 원본",
                )
            )
        if rows:
            save(root / pkg / "functions.json", rows)
    for c in report["changes"]:
        body = "\n".join(
            [
                c["unknowns"][0],
                *(t["mode"] + " · " + t["reason"] + " · " + t["result"] for t in c["tests"]),
                c["diff"],
            ]
        )
        save(
            root / PLUGIN / ("change-" + c["function_id"] + ".json"),
            dict(
                kind="change",
                symbol=c["name"],
                title="실험 사본의 변경 영향 · " + c["name"],
                body=body,
                scope="원본과 실험 사본 대조",
            ),
        )
    save(out / "activities.json", config)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--core", type=Path, required=True)
    cli.add_argument("--traces", type=Path, required=True)
    cli.add_argument("--rules", type=Path, default=ROOT / "examples/audiotp-code.json")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    report, graphs = analyze(args.core, args.traces, read(args.rules))
    args.out.mkdir(parents=True, exist_ok=False)
    report["graph_sha256"] = {}
    for variant, (f, e, u) in graphs.items():
        save(args.out / (variant + "-graph.json"), dict(functions=f, edges=e, unresolved=u))
        report["graph_sha256"][variant] = sha(args.out / (variant + "-graph.json"))
    save(args.out / "report.json", report)
    write_activities(args.out, report)
    (args.out / "report.html").write_text(render(report), encoding="utf-8")
    print(args.out / "report.html", report["stats"])


if __name__ == "__main__":
    main()
