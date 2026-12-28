"""Read selected, trusted Clang build products. No source parser, shell or network fallback."""

from __future__ import annotations

import ast
import ctypes.util
import difflib
import hashlib
import json
import os
import re
from collections import defaultdict, deque
from pathlib import Path


def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verified(path, pinned, limit=256 * 1024 * 1024):
    path = Path(path)
    if (
        not path.is_file()
        or path.is_symlink()
        or path.stat().st_size > limit
        or not pinned
        or sha(path) != pinned
    ):
        raise ValueError("자료 누락, 한도 초과 또는 해시 불일치 · " + path.name)
    return path


def stable_id(*key):
    return hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:20]


def compiler():
    from clang import cindex

    if not cindex.Config.loaded:
        lib = os.getenv("TVKB_LIBCLANG") or ctypes.util.find_library("clang-19")
        if lib:
            cindex.Config.set_library_file(lib)
    return cindex


def _literal(arg, kind):
    for k in arg.walk_preorder():
        if k.kind == kind.STRING_LITERAL:
            try:
                value = ast.literal_eval(k.spelling)
                if isinstance(value, str):
                    return value[:1024]
            except (ValueError, SyntaxError):
                pass
    return ""


def read_unit(spec, rules):
    """Accept a trusted .ast only for the selected main file. Store compiler symbols and call sites."""
    src = verified(spec["source"], spec["source_sha256"], 8 * 1024 * 1024).resolve()
    product = verified(spec["ast"], spec["ast_sha256"]).resolve()
    ci = compiler()
    tu = ci.TranslationUnit.from_ast_file(str(product))
    main = Path(tu.spelling)
    if not main.is_absolute():
        main = Path(spec.get("directory", ".")) / main
    if main.resolve() != src or any(d.severity >= ci.Diagnostic.Error for d in tu.diagnostics):
        raise ValueError("AST의 번역 단위 또는 컴파일 진단 확인 필요 · " + src.name)
    kind = ci.CursorKind
    function_kinds = {kind.FUNCTION_DECL, kind.CXX_METHOD, kind.CONSTRUCTOR, kind.DESTRUCTOR}
    containers = {
        kind.NAMESPACE,
        kind.LINKAGE_SPEC,
        kind.UNEXPOSED_DECL,
        kind.CLASS_DECL,
        kind.STRUCT_DECL,
    }

    def declarations(cursor):
        for n in cursor.get_children():
            if not n.location.file or n.location.file.name != tu.spelling:
                continue
            if n.kind in containers:
                yield from declarations(n)
            elif n.kind in function_kinds and n.is_definition():
                yield n

    functions = []
    for f in declarations(tu.cursor):
        usr = f.get_usr()
        if not usr:
            continue
        row = dict(
            id=stable_id(spec["package"], spec["file"], usr),
            name=f.spelling,
            usr=usr,
            package=spec["package"],
            file=spec["file"],
            start=f.extent.start.line,
            definition=f.location.line,
            end=f.extent.end.line,
            sites=[],
            calls=[],
            indirect=[],
            state_access=[],
        )
        # Avoid a guessed call for a stored function pointer. Only typed direct callees count.
        sites = set()
        for n in f.walk_preorder():
            if n.kind != kind.CALL_EXPR:
                continue
            start = n.extent.start.line
            end = max(n.extent.end.line, start)
            callee = n.referenced
            if callee is None or callee.kind not in function_kinds:
                row["indirect"].append(dict(line=start, name=n.spelling or "간접 호출"))
                continue
            name = callee.spelling
            if access := rules.get("state_access", {}).get(name):
                args = list(n.get_arguments())
                for ref in args[0].walk_preorder() if args else ():
                    if ref.kind == kind.MEMBER_REF_EXPR and ref.referenced:
                        row["state_access"].append(
                            dict(
                                field=ref.spelling,
                                usr=ref.referenced.get_usr(),
                                api=name,
                                line=start,
                                action=access,
                            )
                        )
            if name in rules["loggers"]:
                ix = rules["loggers"][name]
                args = list(n.get_arguments())
                template = _literal(args[ix], kind) if ix < len(args) else ""
                row["sites"].append(dict(start=start, end=end, logger=name, template=template))
            if name in rules.get("callbacks", {}):
                args = list(n.get_arguments())
                ix = rules["callbacks"][name]
                if ix < len(args):
                    for sub in args[ix].walk_preorder():
                        dest = sub.referenced if sub.kind == kind.DECL_REF_EXPR else None
                        if (
                            dest
                            and dest.kind in function_kinds
                            and dest.spelling not in rules.get("wrappers", [])
                        ):
                            sites.add((start, dest.get_usr(), dest.spelling, "callback", name))
            if name and not name.startswith("__builtin"):
                sites.add((start, callee.get_usr(), name, "call", name))
        row["calls"] = [
            dict(line=line, usr=dest, name=name, kind=k, api=api)
            for line, dest, name, k, api in sorted(sites)
        ]
        functions.append(row)
    if not functions:
        raise ValueError("선택한 번역 단위에 함수 정의 없음 · " + src.name)
    verified(src, spec["source_sha256"])
    return dict(
        package=spec["package"],
        file=spec["file"],
        version=spec["version"],
        hash=spec["source_sha256"],
        functions=functions,
    )


def connect(units):
    """Resolve static functions inside their own TU, external USRs only with one definition."""
    by_usr = defaultdict(list)
    functions = {}
    for unit in units:
        for fn in unit["functions"]:
            if fn["id"] in functions:
                raise ValueError("같은 빌드에 번역 단위 또는 정의가 중복됨")
            functions[fn["id"]] = fn
            by_usr[fn["usr"]].append(fn)
    edges = []
    unresolved = []
    for f in functions.values():
        for site in f["calls"]:
            dest = by_usr.get(site["usr"], [])
            local = [d for d in dest if (d["package"], d["file"]) == (f["package"], f["file"])]
            if local:
                dest = local
            elif not site["usr"].startswith("c:@"):
                dest = []
            if len(dest) != 1:
                unresolved.append(
                    dict(
                        source=f["id"],
                        name=site["name"],
                        line=site["line"],
                        reason="중복 정의" if dest else "선택 범위 밖",
                    )
                )
                continue
            edges.append(
                dict(
                    source=f["id"],
                    target=dest[0]["id"],
                    kind=site["kind"],
                    line=site["line"],
                    label=site["api"] if site["kind"] == "callback" else "직접 호출",
                )
            )
    return functions, edges, unresolved


def affected(graph, changed, depth=3):
    """Reverse BFS. Keep each call site on the chosen shortest path for audit."""
    functions, edges, _ = graph
    incoming = defaultdict(list)
    for edge in edges:
        incoming[edge["target"]].append(edge)
    seen = {changed}
    queue = deque([(changed, [])])
    result = []
    while queue:
        cur, chain = queue.popleft()
        if len(chain) >= depth:
            continue
        for edge in sorted(incoming[cur], key=lambda k: (k["kind"] != "call", k["line"])):
            src = edge["source"]
            if src in seen:
                continue
            seen.add(src)
            trace = [edge] + chain
            positions = [
                x["line"] for x in incoming[cur] if x["source"] == src and x["kind"] == edge["kind"]
            ]
            path = [functions[x["source"]]["name"] for x in trace] + [functions[changed]["name"]]
            what = "콜백 등록 지점" if edge["kind"] == "callback" else "호출 지점"
            reason = (
                f"{functions[src]['file']} {', '.join(map(str, sorted(set(positions))))}행 · {what}"
            )
            result.append(
                dict(function_id=src, distance=len(trace), path=path, links=trace, reason=reason)
            )
            queue.append((src, trace))
    return result


def changed_spans(old, new, old_functions, new_functions):
    """Use both sides of the diff. Do not assign a deleted function to its shifted successor."""
    edits = defaultdict(list)
    unknown = []
    for op, a, b, x, y in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        for side, lo, hi, fns in [("before", a, b, old_functions), ("after", x, y, new_functions)]:
            for number in range(lo + 1, hi + 1):
                matches = [f["id"] for f in fns if f["start"] <= number <= f["end"]]
                row = dict(side=side, line=number)
                if len(matches) == 1:
                    edits[matches[0]].append(row)
                else:
                    unknown.append(row)
    return dict(edits), unknown


def snippet(lines, first, last=None, margin=2):
    lo = max(1, first - margin)
    hi = min(len(lines), (last or first) + margin)
    return [dict(line=i, text=lines[i - 1][:360]) for i in range(lo, hi + 1)]


def _signature(text):
    # Only literal chunks, in order. Input data is never turned into a regular expression.
    # GST_PTR_FORMAT appends ASCII BEL + 'A' to %p to ask the formatter to describe a GstObject.
    text = text.replace("%p\x07A", "%p")
    return [p for p in re.split(r"%(?:[-+ #0]*[\d.*]*[hlLzjt]*[a-zA-Z%])", text) if p.strip()]


def _template_matches(template, text):
    pieces = _signature(template.strip())
    if not pieces or sum(len(p.strip()) for p in pieces) < 5:
        return False
    pos = 0
    for chunk in pieces:
        at = text.find(chunk, pos)
        if at < 0:
            return False
        pos = at + len(chunk)
    return True


def map_event(event, functions, source_lines, assert_logger="g_return_if_fail_warning"):
    """Functions must already be restricted to a single verified process image set and run."""
    entry = {
        **event,
        "status": "unresolved",
        "reason": "일치하는 AST 로그 지점 없음",
        "package": "",
        "function_id": "",
        "snippet": [],
    }
    rawfile = event.get("file", "")
    line = event.get("line", 0)
    label = event.get("function", "")
    text = event["text"].strip()
    assertion = re.fullmatch(r"([a-zA-Z_]\w*): assertion '(.+)' failed", text)
    if assertion and not label:
        label = assertion.group(1)
    candidates = []
    for f in functions.values():
        if event.get("package") and event["package"] != f["package"]:
            continue
        if rawfile and (rawfile != f["file"] if "/" in rawfile else rawfile != Path(f["file"]).name):
            continue
        if label and label != f["name"]:
            continue
        for site in f["sites"]:
            if line and not site["start"] <= line <= site["end"]:
                continue
            if assertion:
                if site["logger"] != assert_logger or site["template"] != assertion.group(2):
                    continue
                match_type = "assertion"
            elif line and rawfile and label:
                # __LINE__ may be the closing line of a macro expansion.
                if (
                    site["template"]
                    and _signature(site["template"])
                    and sum(len(x.strip()) for x in _signature(site["template"])) >= 5
                    and not _template_matches(site["template"], text)
                ):
                    continue
                match_type = "location"
            elif _template_matches(site["template"], text):
                match_type = "template"
            else:
                continue
            candidates.append((f, site, match_type))
    if len(candidates) > 1:
        entry.update(
            status="ambiguous", reason="후보가 여러 곳이라 연결 보류", candidate_count=len(candidates)
        )
    elif candidates:
        f, site, how = candidates[0]
        reason = {
            "location": "파일·함수·로그 매크로 구간 일치",
            "template": "로그 형식과 유일하게 일치한 후보 · 원본 위치 없음",
            "assertion": "함수와 검사식으로 역추적한 후보 · 로그에 행 번호 없음",
        }[how]
        entry.update(
            status="matched",
            reason=reason,
            match_type=how,
            raw_file=rawfile,
            raw_line=line,
            file=f["file"],
            line=line or site["start"],
            start=site["start"],
            end=site["end"],
            function=f["name"],
            function_id=f["id"],
            package=f["package"],
            logger=site["logger"],
            template=site["template"],
            snippet=snippet(source_lines[(f["package"], f["file"])], site["start"], site["end"]),
        )
    return entry
