"""Bounded, read-only collection from explicitly configured local roots."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .extract import CODE_EXTENSIONS, extract

VERSION = "2"
HARD_LIMIT = 2_000_000
IGNORE = {
    ".git",
    ".svn",
    "node_modules",
    ".venv",
    "__pycache__",
    "rehearsal",
    "evaluation",
    "answers",
    ".ssh",
    ".aws",
    "gold",
    "grading",
}
SENSITIVE = re.compile(
    r"(?i)(?:^|/)(?:\.env.*|credentials.*|secrets?\..*|id_rsa.*)|\.(pem|key|p12|pfx|sqlite3?|db)$"
)
SECRET = re.compile(r"""(?ix)
 (?:(?:authorization|proxy-authorization|set-cookie|cookie)\s*:\s*[^\r\n]+)
 |(?:bearer\s+[\w.=+/~-]+)
 |(?:(?:password|passwd|access[_-]?token|token|sessionid|api[_-]?key|secret|serial[_-]?number)["']?\s*[:=]\s*["']?[^\s,;"']+)
 |(?:https?://[^\s"'<>]+[?@][^\s"'<>]*)
 |(?:(?:gh[pousr]_|github_pat_|sk-)[A-Za-z0-9_-]{12,})
 |(?:[\w.+-]+@[\w.-]+\.[A-Za-z]{2,})
 """)
USER = re.compile(r"[a-zA-Z0-9_-]{1,50}")
KINDS = (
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
)


def clean(value):
    if isinstance(value, str):
        return SECRET.sub("[가림]", value.replace("\x00", ""))
    if isinstance(value, list):
        return [clean(x) for x in value]
    if isinstance(value, dict):
        return {
            k: clean(v)
            for k, v in value.items()
            if not re.search("token|password|secret|authorization|cookie|api.key", k, re.IGNORECASE)
        }
    return value


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def allowed(name, src):
    if SENSITIVE.search(name) or any(p.lower() in IGNORE or p.startswith(".") for p in name.split("/")):
        return False
    return any(fnmatch.fnmatchcase(name, g) for g in src["include"]) and not any(
        fnmatch.fnmatchcase(name, g) for g in src.get("exclude", [])
    )


def signature(p):
    st = p.stat(follow_symlinks=False)
    return f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}"


def git(root, *args):
    # No fetching, user hooks, shell or checkout.
    r = subprocess.run(
        ["git", "--no-pager", "-c", "core.fsmonitor=false", "-C", str(root), *args],
        capture_output=True,
        check=False,
        timeout=12,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    )
    if r.returncode:
        raise ValueError("Git 이력 확인 실패")
    return r.stdout.decode("utf8", "replace").strip()


def head(root):
    return git(root, "rev-parse", "--verify", "HEAD")


@dataclass
class Source:
    owner: str
    package: str
    key: str
    path: Path
    stamp: str
    spec: dict
    rel: str
    commit: str = ""

    def current(self):
        try:
            if self.commit:
                return head(self.path) == self.commit
            return self.path.resolve() == self.path and self.stamp == signature(self.path)
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
            return False

    def read(self):
        if not self.current():
            raise ValueError("수집 중 원천이 변경됨")
        if self.commit:
            return self.history()
        limit = min(HARD_LIMIT, int(self.spec.get("max_bytes", 262144)))
        code = self.path.suffix.lower() in CODE_EXTENSIONS
        is_log = self.path.suffix.lower() in (".log", ".jsonl")
        with self.path.open("rb") as fd:
            size = os.fstat(fd.fileno()).st_size
            tail = size > limit and is_log
            if tail:
                fd.seek(size - limit - 1)
            elif size > limit:
                raise ValueError("파일 바이트 한도 초과")
            raw = fd.read(limit + 1)
        if len(raw) > limit and not tail:
            raise ValueError("수집 중 크기 변경")
        if tail:
            raw = raw.partition(b"\n")[2]
            if not raw:
                raise ValueError("로그 행 길이 한도 초과")
        if b"\0" in raw or b"PRIVATE KEY-----" in raw:
            raise ValueError("허용되지 않은 내용")
        text = raw.decode("utf-8-sig")
        # Source windows are explicit, inclusive and merged; never parse a whole tree.
        ranges = self.spec.get("windows", {}).get(self.rel)
        lines = text.splitlines()
        chunks = []
        if ranges:
            for start, stop in sorted(ranges):
                if not (1 <= start <= stop <= len(lines)):
                    raise ValueError("근거 구간 불일치")
                if chunks and chunks[-1][1] >= start - 1:
                    chunks[-1][1] = max(stop, chunks[-1][1])
                else:
                    chunks.append([start, stop])
        else:
            chunks = [[1, len(lines)]]
        depth = sum(b - a + 1 for a, b in chunks)
        if code and depth > min(600, self.spec.get("max_code_lines", 600)):
            raise ValueError("국소 코드 구간 지정 필요")
        records = []
        checksum = hashlib.sha256(raw).hexdigest()
        anchors = self.spec.get("anchors", {}).get(self.rel, [])
        pin = self.spec.get("pins", {}).get(self.rel)
        if (anchors or pin) and (tail or checksum != pin):
            raise ValueError("고정한 원본과 해시 불일치. 범위와 주석을 재검토하세요")
        for anchor in anchors:
            a, b = anchor["line"], anchor["end_line"]
            if not any(start <= a <= b <= stop for start, stop in chunks):
                raise ValueError("주석이 근거 구간을 벗어남")
            record = extract("anchor.json", json.dumps(anchor), self.package)
            if not record:
                raise ValueError("잘못된 주석")
            r = record[0]
            r.update(line=a, end_line=b)
            r["facts"].update(
                {"분류": "검토한 정적 근거", "anchor": anchor["anchor"], "SHA-256": checksum}
            )
            r["refs"] = list(dict.fromkeys([anchor["anchor"]] + r["refs"]))
            records.append(r)
        for start, stop in chunks:
            snippet = "\n".join(lines[start - 1 : stop])
            rows = extract(self.rel, snippet, self.package)
            for r in rows:
                r["line"] += start - 1
                r["end_line"] = r.get("end_line", r["line"] - start + 1) + start - 1
                if tail:
                    r.setdefault("facts", {})["위치"] = "최근 구간 기준 상대 행"
                records.append(r)
        for r in records:
            when = r["facts"].get("observed_at")
            if when:
                try:
                    dt = datetime.fromisoformat(when)
                except ValueError:
                    raise ValueError("observed_at 시각 형식 오류") from None
                if not dt.tzinfo or dt > datetime.now(UTC):
                    raise ValueError("미래 관측 또는 시각대가 없는 자료")
        if not self.current():
            raise ValueError("수집 중 원천이 변경됨")
        return records, len(raw), depth if code else 0, checksum, tail

    def history(self):
        # Limit both history and returned metadata. No raw diff, email or author fields.
        rows, amount = [], 0
        ids = git(
            self.path,
            "rev-list",
            "--max-count=" + str(min(60, self.spec.get("commits", 20))),
            self.commit,
        )
        for sha in ids.splitlines():
            paths = git(
                self.path,
                "diff-tree",
                "--root",
                "--no-commit-id",
                "--name-only",
                "-r",
                "--no-renames",
                sha,
            ).splitlines()
            match = [p for p in paths if allowed(p, self.spec)]
            if not match or len(match) != len(paths):
                continue  # never show the subject of an out-of-scope/mixed commit
            subject = git(self.path, "show", "-s", "--format=%s", sha)[:240]
            revert = re.search(
                r"(?m)^This reverts commit ([0-9a-f]{40,64})\.$",
                git(self.path, "show", "-s", "--format=%b", sha),
            )
            facts = {"commit": sha, "파일": str(len(match))}
            if revert:
                facts["reverts"] = revert[1]
            body = subject + "\n" + "\n".join(match[:8])
            amount += len(body.encode())
            rows.append(
                {
                    "kind": "change",
                    "title": subject[:140] or sha[:12],
                    "body": body[:720],
                    "line": 1,
                    "end_line": 1,
                    "refs": re.findall(r"\b[A-Z][A-Z0-9_]+-\d+\b", subject),
                    "facts": facts,
                    "tags": ["git", "변경"],
                    "build": "",
                    "run": "",
                }
            )
        return rows, amount, 0, self.commit, False


def list_sources(pkg, src, counts, previous=None):
    root = Path(src["root"])
    if not root.is_dir() or root.resolve() != root:
        raise ValueError("자료 경로 접근 불가")
    owner, name, prefix = src["owner"], pkg["name"], src["id"] + "/"
    if src.get("git"):
        if Path(git(root, "rev-parse", "--show-toplevel")).resolve() != root:
            raise ValueError("Git 루트에서만 이력 수집 가능")
        h = head(root)
        yield Source(owner, name, prefix + "@history", root, h, src, "@history", h)
    maximum = int(src.get("max_files", 1000))
    eligible = used = 0
    pending = []

    def stop(err):
        raise err

    # A list of literal filenames does not walk the repository at all.
    if all(not any(ch in g for ch in "*?[") for g in src["include"]):
        paths = (root / g for g in sorted(set(src["include"])))
    else:

        def walk():
            for current, sub, files in os.walk(root, onerror=stop):
                sub[:] = sorted(
                    x
                    for x in sub
                    if not x.startswith(".")
                    and x.lower() not in IGNORE
                    and not (Path(current) / x).is_symlink()
                )
                for f in sorted(files):
                    yield Path(current) / f

        paths = walk()
    for path in paths:
        rel = path.relative_to(root).as_posix()
        if not allowed(rel, src) or path.is_symlink() or not path.is_file() or path.resolve() != path:
            if not path.exists() and rel in src["include"]:
                counts["errors"] += 1
                counts.setdefault("missing", []).append(prefix + rel)
            counts["skipped"] += 1
            continue
        eligible += 1
        if used >= maximum:
            continue
        # A newly arrived, alphabetically earlier file must not evict an approved record.
        # Keep at most one quota of newcomers while confirming existing paths still qualify.
        if previous and prefix + rel not in previous:
            if len(pending) < maximum:
                pending.append((path, rel))
            continue
        used += 1
        yield Source(owner, name, prefix + rel, path, signature(path), src, rel)
    for path, rel in pending[: maximum - used]:
        yield Source(owner, name, prefix + rel, path, signature(path), src, rel)
    if eligible > maximum:
        excess = eligible - maximum
        counts["skipped"] += excess
        counts["over_limit"] = counts.get("over_limit", 0) + excess
        counts.setdefault("file_limits", []).append(
            {"source": src["id"], "limit": maximum, "eligible": eligible, "unread": excess}
        )
        counts.setdefault("problems", []).append(
            f"{src['id']} · 허용 파일 {eligible}개 중 {excess}개 미수집. 파일 한도 {maximum}개를 확인하세요."
        )
