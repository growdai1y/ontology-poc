"""Bounded, deterministic evidence extraction. No I/O, code execution, or approval."""

from __future__ import annotations

import json
import re
from collections import deque
from pathlib import PurePosixPath

MAX_RECORDS = 64
MAX_BODY = 720
CODE_EXTENSIONS = {".c", ".h", ".cc", ".cpp", ".cxx", ".hh", ".hpp", ".hxx", ".inc"}
SUPPORTED_EXTENSIONS = CODE_EXTENSIONS | {
    ".json",
    ".jsonl",
    ".ndjson",
    ".log",
    ".trace",
    ".txt",
    ".md",
    ".rst",
    ".spec",
    ".ini",
    ".cfg",
    ".conf",
    ".cmake",
    ".am",
    ".ac",
    ".tap",
}
SUPPORTED_NAMES = {
    "meson.build",
    "meson_options.txt",
    "meson.options",
    "cmakelists.txt",
    "makefile",
    "makefile.am",
    "configure.ac",
    "changelog",
    "readme",
}
KINDS = {
    "code",
    "build",
    "config",
    "feature",
    "spec",
    "issue",
    "review",
    "change",
    "test",
    "log",
    "decision",
    "note",
}
_ALIASES = {
    "bug": "issue",
    "incident": "issue",
    "ticket": "issue",
    "requirement": "spec",
    "specification": "spec",
    "commit": "change",
    "patch": "change",
    "rollback": "change",
    "revert": "change",
    "release": "build",
    "package": "build",
    "observation": "log",
    "experiment": "test",
    "test_result": "test",
    "run": "log",
    "event": "log",
    "hypothesis": "decision",
    "pr": "review",
    "support": "issue",
    "handover": "note",
    "reuse": "decision",
    "이슈": "issue",
    "장애": "issue",
    "사양": "spec",
    "기능": "feature",
    "변경": "change",
    "리뷰": "review",
    "결정": "decision",
    "시험": "test",
    "테스트": "test",
    "로그": "log",
    "빌드": "build",
    "판단": "decision",
}
_KEY = {
    "build_id": "build",
    "run_id": "run",
    "issue_id": "issue",
    "feature_id": "feature",
    "test_id": "test",
    "change_id": "change",
    "request_id": "request",
    "session_id": "session",
    "빌드": "build",
    "실행": "run",
    "이슈": "issue",
    "기능": "feature",
    "관련": "related",
    "사양": "spec",
    "시험": "test",
    "조건": "condition",
    "예외": "exception",
    "기대": "expected",
    "실제": "actual",
    "가설": "hypothesis",
    "근거": "evidence",
    "판단": "decision",
    "결정": "decision",
    "이유": "reason",
    "다음": "next",
    "결과": "result",
    "조치": "action",
    "상태": "status",
    "기각": "rejected",
    "경계": "boundary",
    "대상": "target",
    "담당": "owner",
    "정책": "policy",
    "세대": "generation",
    "마지막 정상": "last_ok",
    "첫 이상": "first_failure",
    "변경 이유": "reason",
    "재현 순서": "steps",
    "실행 후 결과": "result",
    "고정": "control",
    "조작": "variable",
    "반박": "counterexample",
    "표식": "event",
    "미측정": "unmeasured",
    "사용자 기대": "expected",
    "제보": "reported",
    "재현": "reproduction",
    "남은 가설": "remaining",
    "영향": "impact",
    "정정": "correction",
}
_FIELDS = set(_KEY.values()) | {
    "id",
    "source_id",
    "scope",
    "revision",
    "observed_at",
    "event",
    "timestamp",
    "version",
    "model",
    "profile",
    "firmware",
    "component",
    "symbol",
    "plugin",
    "session",
    "caller",
    "request",
    "process",
    "pid",
    "handle",
    "stream",
    "route",
    "generation",
    "issued_generation",
    "current_generation",
    "target_generation",
    "policy",
    "output",
    "frames",
    "consumed",
    "destination",
    "queue",
    "binding",
    "control",
    "accepted",
    "written",
    "received",
    "detected",
    "pts",
    "caps",
    "reproduction",
    "severity",
    "phase",
    "signal",
    "previous",
    "commit",
    "branch",
    "reverts",
    "reason",
    "test",
    "activity",
    "constraint",
    "counterexample",
    "impact",
}
_ID = re.compile(r"(?<![\w.-])[A-Z][A-Z0-9_]{1,23}(?:-[A-Z]{2,12})?-[A-Z]?\d{1,12}(?![\w.-])", re.ASCII)
_KV = re.compile(
    r"(?<![\w-])([A-Za-z_][A-Za-z0-9_]{0,31}|[가-힣]{1,6}(?: [가-힣]{1,4}){0,2})"
    r"[ \t]*[:=][ \t]*(?:\"([^\"\n]{1,144})\"|'([^'\n]{1,144})'|([^\s|,;]+))"
)
_SECRET = re.compile(
    r"(?i)(?:\b(?:api[_-]?key|auth(?:orization)?|bearer|cookie|secret|"
    r"pass(?:word|wd)?|(?:(?:access|refresh|id)[_-]?)?token|private[_-]?key)\b"
    r'["\s]*[:=]|\bbearer\s+\S+|-----BEGIN .*PRIVATE KEY-----)'
)
_ANSI = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")


def _clean(value, limit=144):
    if not isinstance(value, (str, int, float, bool)):
        return ""
    s = str(value).strip()
    # The source adapter enforces authorization and input redaction before this layer.
    if _SECRET.search(s) or re.search(r"[\x00\ud800-\udfff]", s):
        return ""
    return s[:limit]


def _kind(value):
    value = _clean(value).lower()
    return _ALIASES.get(value, value if value in KINDS else "note")


def _facts(values):
    out = {}
    for k, value in values.items():
        k = k.lower()
        key = _KEY.get(k, k)
        if key in _FIELDS and (v := _clean(value)):
            out[key] = v
    return out


def _fields(line):
    fields = {m[1]: m[2] or m[3] or m[4] for m in _KV.finditer(line)}
    # Preserve Korean free text in explicit key=value activity lines.
    for field in re.split(r"(?:\s+/\s+|\s{2,}|\n|\|)", line):
        key, sep, value = field.strip(" -\t*").partition("=")
        if sep and key in _KEY and any("가" <= c <= "힣" for c in key):
            fields[key] = value.strip()
    return _facts(fields)


def _tokens(values):
    if isinstance(values, str):
        values = re.split(r"[\s,]+", values)
    if not isinstance(values, (tuple, list)):
        return []
    return [
        x
        for x in values
        if isinstance(x, str)
        and re.fullmatch(r"[\w가-힣][\w가-힣.:/-]{0,79}", x)
        and not re.search(r"(?i)token|secret|password|authorization|api[_-]?key|cookie|bearer", x)
    ]


def _card(kind, title, body, line, end=None, *, facts=None, tags=(), refs=()):
    facts = facts or {}
    body = body.strip()
    if len(body) > MAX_BODY:
        body = body[: MAX_BODY - 1] + "…"
    links = _tokens(refs)
    for field in ("issue", "feature", "test", "change", "related", "spec", "reverts"):
        # Free-form prose is not an identifier, even in a field labelled "issue".
        if (
            field in facts
            and re.fullmatch(r"[A-Za-z][\w.-]{0,63}", facts[field])
            and re.search(r"\d", facts[field])
        ):
            links.append(facts[field])
    if kind not in {"code", "config", "build"}:
        links.extend(_ID.findall(title + "\n" + body))
    return {
        "kind": kind,
        "title": title.strip()[:140],
        "body": body,
        "line": line,
        "end_line": end or line,
        "tags": list(dict.fromkeys(_tokens(tags)))[:12],
        "refs": list(dict.fromkeys(links))[:20],
        "build": facts.get("build", ""),
        "run": facts.get("run", ""),
        "facts": facts,
    }


def _json_items(text, suffix):
    # Preserve physical source line numbers even in indented top-level arrays.
    if suffix != ".json":
        for i, line in enumerate(text.splitlines(), 1):
            if line.strip():
                yield json.loads(line), i, i
        return
    data = json.loads(text)
    start = len(text) - len(text.lstrip())
    if not isinstance(data, list):
        yield data, text.count("\n", 0, start) + 1, text.rstrip().count("\n") + 1
        return
    decoder, pos, row = json.JSONDecoder(), start + 1, text.count("\n", 0, start) + 1
    for obj in data:
        begin = re.compile(r"[\s,]*").match(text, pos).end()
        _, end = decoder.raw_decode(text, begin)
        row += text.count("\n", pos, begin)
        last = row + text.count("\n", begin, end)
        yield obj, row, last
        pos, row = end, last


_DRAFT_PARTS = ("share_observation", "share_next", "share_counterexample")


def _draft_fields(obj):
    """Only explicit JSON fields can seed an editable, private draft.

    Never infer text from excerpts or drop a malformed caveat from a draft.
    """
    topic = obj.get("share_topic")
    if not isinstance(topic, str) or not re.fullmatch(r"[A-Za-z0-9가-힣_-]{2,50}", topic):
        return {}
    selected = {"share_topic": topic}
    if not any(key in obj for key in _DRAFT_PARTS):
        return {}
    for key in ("share_condition", *_DRAFT_PARTS):
        if key != "share_condition" and key not in obj:
            continue
        value = obj.get(key)
        if (
            not isinstance(value, str)
            or not 0 < len(value) <= 140
            or not _clean(value)
            or re.search(r"[|#@/\\=\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]", value)
            or "PRIVATE KEY" in value
        ):
            return {}
        selected[key] = value.strip()
    return selected


def _activities(text, suffix):
    out = []
    try:
        for obj, first, last in _json_items(text, suffix):
            if not isinstance(obj, dict):
                continue
            raw_kind = obj.get("kind", obj.get("type", ""))
            if not raw_kind and not any(k in obj for k in ("body", "message", "event")):
                continue
            facts = _facts(obj.get("facts", {})) if isinstance(obj.get("facts"), dict) else {}
            facts.update(_facts(obj))
            kind = _kind(raw_kind or ("log" if "event" in facts else "note"))
            title = _clean(obj.get("title"), 140)
            body = next(
                (
                    s
                    for k in ("body", "message", "summary", "description")
                    if (s := _clean(obj.get(k), MAX_BODY + 1))
                ),
                "",
            )
            if kind in {"decision", "issue", "test", "review"} and body:
                for key, value in _fields(body).items():
                    if key in {
                        "next",
                        "reason",
                        "variable",
                        "control",
                        "boundary",
                        "counterexample",
                        "unmeasured",
                    }:
                        facts.setdefault(key, value)
            if not body and not title and not facts:
                continue
            title = title or facts.get("event") or body.split("\n")[0] or facts.get("id") or "활동 기록"
            body = body or " ".join(f"{k}={v}" for k, v in facts.items()) or title
            facts.update(_draft_fields(obj))
            out.append(
                _card(
                    kind,
                    title,
                    body,
                    first,
                    last,
                    facts=facts,
                    tags=obj.get("tags", []),
                    refs=obj.get("refs", []),
                )
            )
            if len(out) > MAX_RECORDS:
                raise ValueError("too many activities")
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"JSON 형식 또는 레코드 수를 확인하세요 (최대 {MAX_RECORDS}건)") from exc
    return out


def _mask_c(text):
    """Remove comments and literals for matching. Never evaluate macros."""
    lex = re.compile(
        r'//[^\n]*|/\*[\s\S]*?(?:\*/|\Z)|"(?:\\.|[^"\\\n])*"?|'
        r"'(?:\\.|[^'\\\n])*'?",
        re.DOTALL,
    )
    # Fail closed when a chunk appears to start inside an existing block comment.
    close = text.find("*/")
    if close >= 0 and "/*" not in text[:close]:
        text = re.sub(r"[^\n]", " ", text[: close + 2]) + text[close + 2 :]
    return lex.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), text)


_BOUNDARY = re.compile(
    r"\b(GST_PLUGIN_DEFINE|GST_ELEMENT_REGISTER(?:_DEFINE(?:_WITH_CODE|_CUSTOM)?)?|"
    r"gst_(?:element|type_find|device_provider)_register|GST_START_TEST|"
    r"g_test_add_func|tcase_add_test|TEST(?:_F)?|g_signal_connect(?:_object|_data|_after)?|"
    r"gst_(?:pad_set_\w+_function(?:_full)?|bus_set_sync_handler|bus_add_watch)|"
    r"hal_audio_stream_(?:add_event_cb|remove_event_cb|control|write|get_status|open|close)|"
    r"GST_(?:ELEMENT_ERROR|ELEMENT_WARNING|ERROR|WARNING|WARN)(?:_OBJECT)?)\s*\("
)
_SIGNATURE = re.compile(r"\b([A-Za-z_]\w{1,119})\s*\(")
_CALLBACK = re.compile(
    r"(?i)(?:^on[A-Z]|callback|_cb$|^(?:[A-Za-z0-9]+_)*on_|"
    r"(?:release|acquire|focus|route|session|resume|suspend|change_state|"
    r"set_state|set_caps|sink_event|src_event|_render|_flush|_dispose|_finalize|"
    r"_open_device|_close_device|_write_(?:pcm|offload)|_drain_offload))"
)
_TESTS = {"GST_START_TEST", "g_test_add_func", "tcase_add_test", "TEST", "TEST_F"}


def _closing_paren(look, start):
    depth = 1
    for pos in range(start, len(look)):
        if look[pos] == "(":
            depth += 1
        elif look[pos] == ")":
            depth -= 1
            if depth == 0:
                return pos
    return -1


def _code(path, text):
    raw = text.split("\n")
    masked = _mask_c(text).split("\n")
    header = path.suffix.lower() in {".h", ".hh", ".hpp", ".hxx"}
    candidates, continuation = [], False
    for idx, code in enumerate(masked):
        line = code.strip()
        if continuation or line.startswith("#"):
            continuation = line.endswith("\\")
            continue
        if not line:
            continue
        # Inspect the current line and a bounded continuation for wrapped signatures.
        look = "\n".join(masked[idx : idx + 16])[:1600]
        call = _BOUNDARY.search(look)
        if not call or call.start() >= len(code):
            call = _SIGNATURE.search(look)
            if not call or call.start() >= len(code):
                continue
            symbol = call[1]
            prefix = code[: call.start()].strip()
            if re.search(r"[=;{}.!?]|->|\b(return|if|while|for|switch|case)\b", prefix):
                continue
            if not header and not _CALLBACK.search(symbol):
                continue
            if symbol in {"if", "for", "switch", "while", "return", "sizeof"} or symbol.isupper():
                continue
            if not prefix:
                before = masked[idx - 1].strip() if idx else ""
                if not re.fullmatch(r"[A-Za-z_][\w \t*]{0,99}", before):
                    continue
            closing = _closing_paren(look, call.end())
            if closing < 0 or not re.match(r"\s*(?:G_GNUC_\w+\s*)?[{;]", look[closing + 1 :]):
                continue
            rank, label, tag = (
                (2, "API 선언 후보", "api") if header else (1, "상태·수명 함수 후보", "callback")
            )
            name = symbol
        else:
            symbol = call[1]
            closing = _closing_paren(look, call.end())
            if closing < 0:
                continue
            args = look[call.end() : closing]
            name = ""
            if symbol in _TESTS:
                rank, label, tag = 1, "시험 코드", "test-definition"
                name = args.split(",")[-1].strip()
            elif symbol.startswith("GST_") and ("ERROR" in symbol or "WARN" in symbol):
                rank, label, tag = 3, "로그 발생 지점 후보", "log-site"
            elif "register" in symbol.lower() or symbol == "GST_PLUGIN_DEFINE":
                rank, label, tag = 0, "등록 지점 후보", "registration"
                args = args.split(",")
                if symbol == "GST_PLUGIN_DEFINE":
                    name = args[2].strip() if len(args) > 2 else ""
                elif symbol.startswith("GST_ELEMENT_REGISTER"):
                    name = args[0].strip()
                else:
                    # Use only a literal name in the actual second argument.
                    m = re.match(
                        r'[^,\n]*,\s*"([\w.-]+)"', "\n".join(raw[idx : idx + 16])[call.end() : closing]
                    )
                    name = m[1] if m else ""
            elif symbol.startswith("hal_audio_stream_"):
                rank, label, tag = 1, "장치 경계 후보", "device"
                if symbol.endswith("_event_cb"):
                    rank, label, tag = 1, "콜백 등록·해제 후보", "callback"
                    parts = args.split(",")
                    name = parts[2].strip() if len(parts) > 2 else ""
            else:
                rank, label, tag = 1, "콜백 연결 후보", "callback"
                match = re.search(r"\bG_CALLBACK\s*\(\s*(\w+)\s*\)", args)
                name = match[1] if match else ""
            if not re.fullmatch(r"[\w.-]{1,100}", name):
                name = ""
        count = look.count("\n", 0, closing) + 1
        excerpt = "\n".join(raw[idx : idx + count]).strip()
        if _SECRET.search(excerpt):
            continue
        target = name or symbol
        facts = {"symbol": target, "boundary": tag}
        if target != symbol:
            facts["site"] = symbol
        kind = "test" if tag == "test-definition" else "code"
        candidates.append(
            (
                rank,
                _card(
                    kind,
                    f"{label} · {target}",
                    excerpt,
                    idx + 1,
                    idx + count,
                    facts=facts,
                    tags=["static", tag, target],
                ),
            )
        )
    return _select(candidates)


def _select(candidates):
    """Prefer high-value evidence. Preserve original source order within that selection."""
    chosen = sorted(candidates, key=lambda pair: pair[0])[:MAX_RECORDS]
    return sorted([card for _, card in chosen], key=lambda card: card["line"])


_RPM = re.compile(
    r"^(Name|Version|Epoch|Release|Summary|BuildRequires|Requires|Provides|"
    r"Source\d*|Patch\d*|Obsoletes)\s*:\s*(.+)$",
    re.IGNORECASE,
)
_BUILD = re.compile(
    r"\b(project|library|shared_library|shared_module|static_library|dependency|executable|"
    r"subdir|test|option|add_library|add_executable|find_package|add_test|AC_INIT|"
    r"PKG_CHECK_MODULES)\s*\(\s*['\"]?([\w.:-]+)",
    re.IGNORECASE,
)
_CONFIG = re.compile(r"^([\w.:-]+)\s*[:=]\s*(.+)")
_CONFIG_KEY = re.compile(
    r"(?i)(?:^|[_:.-])(?:audio|video|media|sink|src|"
    r"route|output|profile|feature|plugin|option|enabled?|codec|"
    r"element|module|tizen|gst|rank|flags|version|build|device|policy|"
    r"libadd|libs|ldflags|sources|programs|ltlibraries)(?:$|[_:.-])"
)


def _build(text, is_config=False):
    items = []
    for i, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()[:MAX_BODY]
        if not line or line.startswith(("#", ";", "//")) or _SECRET.search(line):
            continue
        if match := _RPM.match(line):
            key, value = match.groups()
            facts = {"field": key, "value": value[:144]}
            if key.lower() == "version":
                facts["version"] = value[:144]
            title = f"패키지 명세 · {key} = {value}"
            kind, tag = "build", "rpm"
            rank = 0 if key.lower() in {"name", "version", "release"} else 2
        elif not is_config and (match := _BUILD.search(line)):
            key, value = match.groups()
            facts = {"target": value[:144], "declaration": key}
            kind = "test" if key.lower() in {"test", "add_test"} else "build"
            tag = "test-definition" if kind == "test" else "build-input"
            title, rank = f"빌드 선언 · {key} · {value}", 1
        elif (match := _CONFIG.match(line)) and _CONFIG_KEY.search(match[1]):
            key, value = match.groups()
            facts = {"field": key[:144], "value": value[:144]}
            title, kind, tag, rank = f"설정 · {key}", "config", "option", 2
        else:
            continue
        items.append((rank, _card(kind, title, line, i, facts=facts, tags=["static", tag])))
    return _select(items)


_LOG_SIGNAL = re.compile(
    r"(?:\b|_)(error|critical|fatal|failed|failure|warn(?:ing)?|EOS|flush[_ -]?(?:start|stop)|"
    r"segment|caps|clock|state|playing|paused|dropped|not[-_]negotiated|timeout|"
    r"underrun|starvation|discontinuity|released?|acquired?|resume|callback|focus|"
    r"policy|generation|session|route|queue|output|binding|write|consumed|frames|"
    r"buffer|pts|device|selected|plugin)\b|무음|선점|복귀|출력|실패",
    re.IGNORECASE,
)
_LEVEL = re.compile(r"\b(FATAL|CRITICAL|ERROR|WARNING|WARN)\b")


def _logs(text):
    first, tail = [[] for _ in range(3)], [deque(maxlen=MAX_RECORDS // 2) for _ in range(3)]
    for i, raw in enumerate(text.splitlines(), 1):
        line = _ANSI.sub("", raw).strip()[:MAX_BODY]
        if not line or _SECRET.search(line):
            continue
        facts = _fields(line)
        match = _LOG_SIGNAL.search(line)
        if not match and not facts:
            continue
        level = _LEVEL.search(line)
        event = facts.get("event") or (match[0] if match else "실행 정보")
        if level:
            facts["severity"] = level[0]
        tag = level[0] if level else event
        title = f"실행 로그 · {tag} · {line}"
        rank = 0 if level or event.lower() in {"eos", "error", "failed", "timeout"} else 1
        if rank and not any(
            k in facts for k in ("policy", "request", "destination", "consumed", "frames")
        ):
            rank = 2
        rows = first[rank] if len(first[rank]) < MAX_RECORDS // 2 else tail[rank]
        rows.append(_card("log", title, line, i, facts=facts, tags=["runtime", tag]))
    # Keep the first and most recent evidence in each priority class.
    window = []
    for rank in (0, 1, 2):
        rows = first[rank] + list(tail[rank])
        room = MAX_RECORDS - len(window)
        if room <= 0:
            break
        if len(rows) > room:
            rows = rows[: room // 2] + rows[-(room - room // 2) :]
        window.extend(rows)
    return sorted(window, key=lambda x: x["line"])


_TEST_LINE = re.compile(r"^(not ok|ok|PASSED|FAIL(?:ED)?|SKIP(?:PED)?|PASS)\b", re.IGNORECASE)
_HEADING = re.compile(r"^#{1,6}\s+(.{1,180})$")
_WORDS = re.compile(r"[A-Za-z]+|[가-힣]+")


def _doc_kind(value):
    for word in _WORDS.findall(value.lower()):
        candidate = _kind(word)
        if candidate == "note" and word.endswith("s"):
            candidate = _kind(word[:-1])
        if candidate != "note":
            return candidate
    return "note"


def _documents(path, text):
    kind = _doc_kind(path.stem)
    if kind == "note":
        kind = _doc_kind(path.parent.name)
    if path.suffix == ".spec":
        kind = "spec"
    cards = []
    section, current, start = "", [], 0

    def flush():
        if not current or len(cards) >= MAX_RECORDS:
            return
        body = "\n".join(current)
        facts = _fields(body)
        category = kind
        if m := re.search(r"(?mi)^\s*(?:kind|유형)\s*[:=]\s*([\w-]+)", body):
            category = _kind(m[1])
        if category == "note" and section:
            category = _doc_kind(section)
        if category == "note":
            for field, choice in (
                ("decision", "decision"),
                ("issue", "issue"),
                ("test", "test"),
                ("feature", "feature"),
                ("spec", "spec"),
            ):
                if field in facts:
                    category = choice
                    break
        title = section or current[0].strip(" -*#")
        cards.append(
            _card(
                category,
                title or path.name,
                body,
                start,
                start + len(current) - 1,
                facts=facts,
                tags=["document"],
            )
        )

    for i, raw in enumerate(text.splitlines(), 1):
        if len(cards) >= MAX_RECORDS:
            break
        line = raw.strip()[:MAX_BODY]
        if not line or _SECRET.search(line):
            flush()
            current = []
            continue
        if m := _HEADING.match(line):
            flush()
            section, current, start = m[1], [line], i
            continue
        if m := _TEST_LINE.match(line):
            flush()
            if len(cards) < MAX_RECORDS:
                facts = _fields(line)
                facts["result"] = m[1]
                cards.append(
                    _card("test", f"시험 기록 · {line}", line, i, facts=facts, tags=["test-result"])
                )
            current = []
            continue
        if current and (
            sum(map(len, current)) + len(current) + len(line) > MAX_BODY
            or len(current) >= 12
            or ({"build", "run"} & _fields(line).keys() & _fields("\n".join(current)).keys())
        ):
            flush()
            current = []
        if not current:
            start = i
        current.append(line)
    flush()
    return cards


def extract(path: str, text: str, package: str) -> list[dict]:
    """Produce local, 1-based evidence ranges from an already authorized text chunk.

    The caller owns the package and source identity. A mention inside a document must
    never override either identity or turn into an authorization directive.
    """
    if not text or not text.strip() or "\x00" in text or re.search(r"[\ud800-\udfff]", text):
        return []
    rel = PurePosixPath(path.replace("\\", "/"))
    suffix, name = rel.suffix.lower(), rel.name.lower()
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if suffix in CODE_EXTENSIONS:
        return _code(rel, text)
    if suffix in {".json", ".jsonl", ".ndjson"}:
        return _activities(text, suffix)
    if suffix in {".log", ".trace"}:
        return _logs(text)
    if suffix == ".spec" and any(_RPM.match(line.strip()) for line in text.splitlines()):
        return _build(text)
    if name in SUPPORTED_NAMES - {"readme", "changelog"} or suffix in {".cmake", ".am", ".ac"}:
        return _build(text)
    if suffix in {".ini", ".cfg", ".conf"}:
        return _build(text, is_config=True)
    if suffix in SUPPORTED_EXTENSIONS or name in SUPPORTED_NAMES:
        return _documents(rel, text)
    return []
