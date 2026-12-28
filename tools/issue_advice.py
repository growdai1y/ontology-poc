"""Historical investigation. Reads only three pinned pre-change files, one AST, and collection rules."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tvkb.codegraph import read_unit, sha, verified
from tvkb.workspace import save

OLD = {
    "gstsdpmessage.c": "1618df22ce247dd6d02cf1b76744b92d827b0e16ed8ca4c44c13c57708ac95c3",
    "gstsdpmessage.h": "c8656c9ccbe55cb6c2260b1cfafb58c38480169919f3dca210abd0d317f6d58e",
    "gstwebrtcbin.c": "b120614987bf9b915d0b2d2495b6af506223482ab25f8b5a429c96b5113e1f63",
}
RULES = Path(__file__).resolve().parents[1] / "examples/collection-rules.json"


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def infer(facts, rules):
    """Positive, finite triple rules. Retain the witnesses of each newly inferred edge."""
    known = {tuple(f) for f in facts}
    derived = []
    for _ in range(len(rules) + 1):
        initial = len(known)
        for rule in rules:
            matches = [({}, [])]
            for pattern in rule["when"]:
                next_batch = []
                for bindings, proof in matches:
                    for triple in sorted(known):
                        b = dict(bindings)
                        for key, val in zip(pattern, triple, strict=True):
                            if (b.setdefault(key, val) if key.startswith("?") else key) != val:
                                break
                        else:
                            next_batch.append((b, proof + [list(triple)]))
                matches = next_batch
            for binding, proof in matches:
                triple = tuple(binding[t] if t.startswith("?") else t for t in rule["then"])
                if triple not in known:
                    known.add(triple)
                    derived.append(dict(rule=rule["id"], fact=list(triple), witness=proof))
        if len(known) == initial:
            return derived
    raise ValueError("규칙 반복 한도 초과")


def check(ok):
    if not ok:
        raise ValueError("대상 코드나 AST 구성이 달라 분석 보류")


def locate(lines, pattern, lo=1, hi=None):
    matches = [i for i in range(lo, (hi or len(lines)) + 1) if re.search(pattern, lines[i - 1])]
    check(len(matches) == 1)
    return matches[0]


def prepare(source, ast):
    """Bounded adapter for a reviewed call boundary, not a general C data flow analyzer."""
    text = {p: verified(source / p, h).read_text().splitlines() for p, h in OLD.items()}
    c = "gstsdpmessage.c"
    rtc = "gstwebrtcbin.c"
    body = text[c]
    caller = text[rtc]
    # Use the actual selected compiler product for the conversion implementation.
    unit = read_unit(
        dict(
            package="gstreamer",
            file=c,
            version="pre",
            ast=ast,
            source=source / c,
            ast_sha256=sha(ast),
            source_sha256=OLD[c],
        ),
        dict(loggers={}),
    )
    api = "gst_sdp_media_set_media_from_caps"
    (fn,) = [f for f in unit["functions"] if f["name"] == api]
    decl = locate(text["gstsdpmessage.h"], rf"\b{api}\s*\(")

    def sites(name):
        return [s["line"] for s in fn["calls"] if s["name"] == name]

    (extract,) = sites("gst_caps_get_structure")
    (append,) = sites("gst_sdp_media_add_format")
    (payload,) = [i for i in sites("gst_structure_get_int") if '"payload"' in body[i - 1]]
    check(
        "s = gst_caps_get_structure (caps, 0)" in body[extract - 1]
        and '(s, "payload", &caps_pt)' in body[payload - 1]
        and 'tmp = g_strdup_printf ("%d", caps_pt);' in body[append - 2]
        and "(media, tmp)" in body[append - 1]
        and extract < payload < append
    )
    facts = [
        [api, "reads-index", "0"],
        [api, "maps-index-to", "format"],
        [api, "format-writes", str(len(sites("gst_sdp_media_add_format")))],
    ]

    def ref(file, n):
        return f"{file}:{n}  {text[file][n - 1].strip()}"

    refs = {
        "api": [ref("gstsdpmessage.h", decl)]
        + [ref(c, n) for n in (fn["definition"], extract, payload, append - 1, append)]
    }
    # Recover both callers from the old file, including the independent counterexample.
    for n, s in enumerate(caller, 1):
        call = re.search(rf"\b{api}\s*\((\w+), media\)", s)
        if not call:
            continue
        arg = call[1]
        start = max(i for i in range(1, n) if re.match(r"^\w+ \(", caller[i - 1]))
        fn_name = caller[start - 1].split()[0]
        node = f"{rtc}:{n}"
        facts.extend([[node, "calls", api], [node, "inside", fn_name], [node, "argument", arg]])
        loops = [
            (i, m[1])
            for i in range(start, n)
            if (m := re.search(r"for \(.+? < gst_caps_get_size \((\w+)\);", caller[i - 1]))
        ]
        check(loops)
        loop, collection = loops[-1]
        indent = caller[loop - 1].split("for")[0]
        end = next(i for i in range(loop + 1, len(caller) + 1) if caller[i - 1] == indent + "}")
        if end < n and collection == arg:
            lookup = locate(caller, rf"gst_caps_get_structure \({arg}, \w+\)", loop, end)
            check(not any(re.search(rf"\b{arg}\s*=[^=]", l) for l in caller[end : n - 1]))
            facts.append([node, "outside-iteration-of", arg])
            filters = [
                i for i in range(start, loop) if f"{arg} = gst_caps_intersect (" in caller[i - 1]
            ]
            if filters:
                facts.append([node, "upstream-filter", arg])
            if fn_name == "_create_answer_task":
                facts.append([node, "goal", "retain-multiple"])
            refs["batch"] = [ref(rtc, i) for i in (start, *filters, loop, lookup, end, n)]
        elif loop < n < end:
            new = locate(caller, rf"\*{arg} = gst_caps_new_empty \(\)", loop, n)
            item = locate(
                caller, rf"gst_structure_copy \(gst_caps_get_structure \({collection}, \w+\)", new, n
            )
            add = locate(caller, rf"gst_caps_append_structure \({arg}, s\)", item, n)
            facts.append([node, "rebuilt-per-item", arg])
            refs["each"] = [ref(rtc, i) for i in (start, loop, new, item, add, n - 2, n - 1, n)]
    check(set(refs) == {"batch", "each", "api"})
    return dict(
        files=OLD,
        question="WebRTC에서 한 미디어에 허용하려던 형식 두 개 중 하나가 SDP 응답에서 사라진다. 협상과 응답 작성 중 어디를 먼저 확인할까?",
        facts=facts,
        refs=refs,
        ast_sha256=sha(ast),
    )


def analyze(input_data, rules):
    derived = infer(input_data["facts"], rules)
    return dict(
        input_sha256=digest(input_data),
        rules_sha256=digest(rules),
        derived=derived,
        direct=input_data["facts"],
        refs=input_data["refs"],
    )


def compare(data, rules):
    off = analyze(data, [])
    on = analyze(data, rules)
    check(
        off["input_sha256"] == on["input_sha256"]
        and off["direct"] == on["direct"]
        and off["refs"] == on["refs"]
    )
    return dict(common=data, off=off, on=on, rules=rules)


def explain(result):
    d = result["common"]
    if d["files"] != OLD or compare(d, json.loads(RULES.read_text())) != result:
        raise ValueError("입력과 판정 기록의 재계산 불일치")
    proofs = {p["rule"]: p["fact"] for p in result["on"]["derived"]}
    if set(proofs) != {"first", "loss", "analogy", "trial"}:
        raise ValueError("필수 관계가 부족해 이 사례의 조사 순서를 제안할 수 없습니다")
    api = proofs["first"][0]
    risk = proofs["loss"][0]
    peer = proofs["analogy"][2]
    refs = d["refs"]

    def entry(id, title, off, on, label, keys):
        why = next(r["explain"] for r in result["rules"] if r["id"] == id)
        return dict(
            id=id,
            title=title,
            off=off,
            on=on,
            verdict=label,
            rule=why,
            refs=[r for k in keys for r in refs[k]],
        )

    return dict(
        title="WebRTC 응답에서 두 번째 형식이 빠진다",
        question=d["question"],
        scope="GStreamer #4458 · 수정 전 코드 재구성 · Tizen 10.1 공개 자료",
        input=dict(
            hash=result["off"]["input_sha256"],
            links=len(d["facts"]),
            runs=0,
            events=0,
            files=len(d["files"]),
        ),
        rows=[
            entry(
                "loss",
                "어디에 먼저 중단점을 걸까?",
                f"{risk}에서 answer_caps를 넘긴다. {api}는 gstsdpmessage.c 3851행에서 0번만 읽고 3870행에서 형식을 추가한다.",
                f"{risk} 직전에 answer_caps 개수를 확인한다. 2개 이상이면 복수 입력을 한 번에 넘기는 이 호출부에서 누락될 수 있다. 이미 1개면 상류 협상부터 본다.",
                "조사 우선순위",
                ["batch", "api"],
            ),
            entry(
                "analogy",
                "같은 API를 호출하는 두 곳 모두 바꿔야 할까?",
                f"{peer}의 기존 주석이 첫 구조체만 읽는다고 설명한다. 3617행부터는 루프 안에서 format을 매번 만든다. 4782행은 루프 밖에 있다.",
                f"{peer}는 항목마다 하나씩 보내는 비교 경로다. 우선 이 방식을 응답 작성 경로와 대조한다. 공통 API부터 고치면 기존 호출자까지 동작이 달라질 수 있다.",
                "비교 경로",
                ["each", "batch"],
            ),
            entry(
                "trial",
                "코덱이 거부된 것과 순서 문제를 어떻게 가를까?",
                "4680·4745행에 형식 교집합을 구하는 분기가 있다. 4774행은 항목을 순회한다. 이 코드만으로 해당 실행에 몇 개가 들어왔는지는 알 수 없다.",
                "형식 두 개를 고정하고 순서만 뒤집는다. 남는 형식이 항상 첫 항목을 따라가면 순서에 따른 누락을 지지한다. 같은 형식만 남으면 형식별 필터를 확인한다.",
                "가설을 가를 시험",
                ["batch", "api", "each"],
            ),
        ],
        decision="호출 직전과 직후의 형식 목록을 기록한다. 두 개가 들어왔을 때만 순서를 바꿔 본다. 이어서 같은 구버전 API에 하나씩 전달해 결과를 비교한다.",
        limits=[
            "OFF와 ON 모두 같은 소스 발췌와 호출 링크를 본다. 주석에도 단서가 있다. ON은 사람이 정의한 규칙으로 조사 순서와 대조 실험을 제안한다.",
            "원 이슈 본문은 확보하지 못했다. 질문은 패치 설명에서 증상만 재구성했다. 수정 내역을 알고 설계한 회고 사례여서 독립적인 문제 해결 능력이나 시간 단축을 입증하지 않는다.",
            "수정과 같은 머지 요청의 선행 API 추가까지 제외했다. 수정 전 세 파일을 복원한 실험이며 당시 전체 릴리스나 TV 실기기를 재현하지 않았다.",
        ],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("ast", type=Path)
    p.add_argument("out", type=Path)
    a = p.parse_args()
    if a.out.exists():
        p.error("새 출력 경로를 지정하세요")
    result = compare(prepare(a.source.resolve(), a.ast.resolve()), json.loads(RULES.read_text()))
    save(a.out, result)
    for row in result["on"]["derived"]:
        print(*row["fact"])
    view = explain(result)
    lines = [
        "# 수정 전 조사 단서",
        view["question"],
        "> 이슈 증상을 재구성한 회고 실험이다. 당시 소스 세 파일과 질문에서 출발했다.",
    ]
    for row in view["rows"]:
        lines.extend(
            [
                "## " + row["title"],
                "**공통 근거**  " + row["off"],
                "**규칙을 적용한 단서**  " + row["on"],
                "**적용 조건**  " + row["rule"],
                "```c\n" + "\n".join(row["refs"]) + "\n```",
            ]
        )
    lines.extend(["## 먼저 할 실험", view["decision"], "## 판단의 한계", *view["limits"]])
    with a.out.with_suffix(".md").open("x", encoding="utf-8") as out:
        out.write("\n\n".join(lines) + "\n")
