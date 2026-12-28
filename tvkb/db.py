"""Incremental indexing and approved projections for a trusted local installation."""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import subprocess
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .collect import KINDS, VERSION, clean, digest, list_sources, signature
from .workspace import check_user, config, inbox, save, sources


def now():
    return datetime.now(UTC).isoformat(timespec="microseconds")


DDL = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY,v TEXT);
CREATE TABLE IF NOT EXISTS files(
 path TEXT PRIMARY KEY, owner TEXT, package TEXT, stamp TEXT, fingerprint TEXT,
 hash TEXT, error TEXT, amount INTEGER, depth INTEGER, tail INTEGER);
CREATE TABLE IF NOT EXISTS records(
 id TEXT PRIMARY KEY, path TEXT REFERENCES files(path) ON DELETE CASCADE,
 owner TEXT, package TEXT, kind TEXT, build TEXT, run TEXT, payload TEXT,
 version TEXT, updated TEXT, searchable TEXT, statement TEXT DEFAULT '', approved TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS paths ON records(path);
CREATE INDEX IF NOT EXISTS listing ON records(owner, updated DESC);
CREATE INDEX IF NOT EXISTS runs ON records(owner,build,run);
CREATE TABLE IF NOT EXISTS edges(
 id TEXT REFERENCES records(id) ON DELETE CASCADE, relation TEXT, target TEXT,
 PRIMARY KEY(id,relation,target));
CREATE INDEX IF NOT EXISTS lookup ON edges(relation,target);
CREATE TABLE IF NOT EXISTS holds(
 id TEXT PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS topics(
 id TEXT REFERENCES records(id) ON DELETE CASCADE, topic TEXT,
 PRIMARY KEY(id,topic));
CREATE INDEX IF NOT EXISTS bytopic ON topics(topic);
CREATE TABLE IF NOT EXISTS changes(
 seq INTEGER PRIMARY KEY, owner TEXT, time TEXT, action TEXT, package TEXT, path TEXT);
CREATE TABLE IF NOT EXISTS inventory(name TEXT, version TEXT, depends TEXT);
CREATE INDEX IF NOT EXISTS byname ON inventory(name);
"""


def get(db, key, default=""):
    row = db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    return row[0] if row else default


def setval(db, key, val):
    db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, str(val)))


def bump(db):
    setval(db, "revision", int(get(db, "revision", 0)) + 1)


def audit(db, owner, action, package, path):
    db.execute(
        "INSERT INTO changes(owner,time,action,package,path) VALUES(?,?,?,?,?)",
        (owner, now(), action, package, clean(path)),
    )


def read_inventory(db, spec):
    path = Path(spec["inventory"]) if spec.get("inventory") else None
    stamp = digest([(p["name"], p.get("version", "")) for p in spec["packages"]])
    if path:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 32_000_000:
            raise ValueError("패키지 명세 없음 또는 32 MB 초과")
        stamp = digest(stamp, str(path), signature(path))
    if get(db, "inventory") == stamp:
        return False
    items = []
    if path:
        items = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(items, dict):
            items = items["packages"]
        if not isinstance(items, list):
            raise ValueError("잘못된 패키지 명세")
    names = set()
    rows = []
    for item in items:
        name = item["name"]
        deps = item.get("depends", [])
        if (
            not isinstance(name, str)
            or not name
            or not isinstance(deps, list)
            or not all(isinstance(x, str) for x in deps)
        ):
            raise ValueError("잘못된 패키지 항목")
        if name in names:
            raise ValueError("패키지 이름 중복")
        names.add(name)
        rows.append((clean(name), clean(str(item.get("version", ""))), json.dumps(clean(deps))))
    if not path:
        rows.extend((p["name"], p.get("version", ""), "[]") for p in spec["packages"])
    db.execute("DELETE FROM inventory")
    db.executemany("INSERT INTO inventory VALUES(?,?,?)", rows)
    setval(db, "inventory", stamp)
    return True


def topics(text):
    # Only identifiers that a person explicitly put in the published statement.
    return set(re.findall(r"(?<!\w)#[\w-]{2,50}(?![\w-])", text.casefold()))


def reconcile(db):
    """An explicit same-owner/package revert kills sharing, even if later removed."""
    db.execute("DELETE FROM holds")
    db.execute("""INSERT OR IGNORE INTO holds
        SELECT a.id FROM edges a JOIN edges b ON b.relation='reverts' AND b.target=a.target
        JOIN records x ON x.id=a.id JOIN records y ON y.id=b.id
        WHERE a.relation IN ('commit','change') AND x.package=y.package AND x.owner=y.owner
          AND a.id<>b.id AND x.kind='change' AND y.kind='change' """)
    db.execute("""UPDATE records SET statement='',approved='',version=hex(randomblob(12))
        WHERE statement!='' AND id IN (SELECT id FROM holds)""")
    db.execute("DELETE FROM topics WHERE id IN (SELECT id FROM records WHERE statement='')")


def links(r):
    # Mention, participation, and observation are distinct. No causal edge is inferred.
    yield "package", r["package"]
    if r["build"]:
        yield "build", r["build"]
    if r["build"] and r["run"]:
        yield "run", json.dumps([r["build"], r["run"]], ensure_ascii=False)
    for value in r["refs"]:
        yield "mentions", value
    for key in (
        "feature",
        "issue",
        "test",
        "change",
        "spec",
        "symbol",
        "plugin",
        "component",
        "commit",
        "reverts",
    ):
        if r["facts"].get(key):
            yield key, r["facts"][key]


def put(db, src, r, ordinal):
    r = clean(r)
    r["package"] = src.package
    rid = digest(
        ordinal,
        src.key,
        src.owner,
        src.package,
        r["kind"],
        r["line"],
        r["title"],
        r["facts"].get("commit", ""),
    )[:24]
    terms = json.dumps(r, ensure_ascii=False).casefold()
    db.execute(
        """INSERT INTO records(id,path,owner,package,kind,build,run,payload,version,updated,searchable)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (
            rid,
            src.key,
            src.owner,
            src.package,
            r["kind"],
            r["build"],
            r["run"],
            json.dumps(r, ensure_ascii=False),
            secrets.token_hex(12),
            now(),
            terms,
        ),
    )
    db.executemany("INSERT OR IGNORE INTO edges VALUES(?,?,?)", ((rid, k, v) for k, v in links(r)))


class Workspace:
    def __init__(self, home):
        self.home = Path(home).resolve()
        self.lock = threading.RLock()
        self.conf = self.home / "config.json"
        self.spec = config(self.conf)
        self.stale = True
        self.locations = {}
        with self.transaction() as db:
            db.executescript(DDL)

    @contextmanager
    def transaction(self, readonly=False):
        with self.lock:
            db = sqlite3.connect(self.home / "knowledge.sqlite", timeout=20)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            try:
                db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()

    def scan(self, force=False):
        with self.lock:
            self.stale = True
            cfg = config(self.conf)
            cfg_digest = digest(cfg, VERSION)
            seen = set()
            loc = {}
            counts = {
                "added": 0,
                "changed": 0,
                "removed": 0,
                "skipped": 0,
                "over_limit": 0,
                "errors": 0,
                "bytes": 0,
                "code_lines": 0,
                "unchanged": 0,
            }
            owner_stats = {}
            with self.transaction() as db:
                dirty = read_inventory(db, cfg) or get(db, "config") != cfg_digest
                old = {row["path"]: row for row in db.execute("SELECT * FROM files")}
                for pkg, source in sources(self.home, cfg):
                    owner = source["owner"]
                    meter = owner_stats.setdefault(
                        owner, {"skipped": 0, "over_limit": 0, "bytes": 0, "code_lines": 0, "errors": 0}
                    )
                    fp = digest(
                        VERSION, source, pkg["name"], pkg.get("version", ""), cfg.get("team", "")
                    )
                    try:
                        for src in list_sources(pkg, source, meter, previous=old):
                            key = src.key
                            prev = old.get(key)
                            seen.add(key)
                            loc[key] = src
                            same = prev and prev["fingerprint"] == fp
                            if not force and same and src.stamp == prev["stamp"] and not prev["error"]:
                                counts["unchanged"] += 1
                                continue
                            try:
                                rows, n, depth, h, tail = src.read()
                                meter["bytes"] += n
                                meter["code_lines"] += depth
                                error = ""
                            except (
                                OSError,
                                ValueError,
                                TypeError,
                                KeyError,
                                RecursionError,
                                subprocess.SubprocessError,
                            ) as ex:
                                rows, n, depth, h, tail = [], 0, 0, "", False
                                error = (
                                    str(ex)[:70] if type(ex) is ValueError else "읽기 또는 형식 오류"
                                )
                                if len(meter.setdefault("problems", [])) < 10:
                                    meter["problems"].append(clean(key) + " · " + error)
                                meter["errors"] += 1
                            if same and prev["hash"] == h and error == prev["error"]:
                                db.execute("UPDATE files SET stamp=? WHERE path=?", (src.stamp, key))
                                counts["unchanged"] += 1
                                continue
                            dirty = True
                            if prev:
                                db.execute("DELETE FROM files WHERE path=?", (key,))
                            db.execute(
                                "INSERT INTO files VALUES(?,?,?,?,?,?,?,?,?,?)",
                                (key, owner, src.package, src.stamp, fp, h, error, n, depth, int(tail)),
                            )
                            for ordinal, row in enumerate(rows):
                                if pkg.get("version") and not source["id"].startswith("inbox"):
                                    row["facts"]["패키지 버전"] = pkg["version"]
                                put(db, src, row, ordinal)
                            counts["changed" if prev else "added"] += 1
                            audit(
                                db,
                                owner,
                                "보류" if error else "갱신" if prev else "등록",
                                src.package,
                                key,
                            )
                    except (OSError, ValueError, subprocess.SubprocessError):
                        meter["errors"] += 1
                        meter.setdefault("missing", []).append(source["id"])
                for key in set(old) - seen:
                    prev = old[key]
                    db.execute("DELETE FROM files WHERE path=?", (key,))
                    audit(db, prev["owner"], "제외", prev["package"], key)
                    counts["removed"] += 1
                    dirty = True
                if get(db, "config") != cfg_digest:
                    # Changed visibility or team definition must never inherit previous grants.
                    db.execute(
                        "UPDATE records SET statement='',approved='',version=hex(randomblob(12)) WHERE statement!=''"
                    )
                setval(db, "config", cfg_digest)
                for owner, meter in owner_stats.items():
                    for name in ("skipped", "over_limit", "bytes", "code_lines", "errors"):
                        counts[name] += meter[name]
                    health = (meter["errors"], meter["skipped"])
                    if meter["over_limit"]:
                        health += (digest(meter["file_limits"]),)
                    if get(db, "health:" + owner) != str(health):
                        dirty = True
                    setval(db, "health:" + owner, health)
                    setval(db, "stats:" + owner, json.dumps(meter))
                if dirty:
                    reconcile(db)
                    bump(db)
                db.execute("DELETE FROM changes WHERE seq < (SELECT MAX(seq)-5000 FROM changes)")
                setval(db, "scan", now())
            self.spec, self.locations, self.stale = cfg, loc, False
            return counts

    def guard(self, db):
        if (
            self.stale
            or get(db, "config") != digest(self.spec, VERSION)
            or self.spec != config(self.conf)
        ):
            raise ValueError("설정이 바뀌었거나 수집이 중지됐습니다. 다시 동기화하세요")

    def member(self, user):
        if not (self.home / "members" / (check_user(user) + ".json")).is_file():
            raise ValueError("미등록 사용자")

    def add(self, user, data):
        self.member(user)
        package = data["package"]
        if package not in {p["name"] for p in self.spec["packages"]} or data["kind"] not in KINDS:
            raise ValueError("패키지 또는 유형 오류")
        row = {"kind": data["kind"]}
        for k, limit in (("title", 140), ("body", 720), ("run", 80), ("build", 80)):
            val = data.get(k, "")
            if (
                not isinstance(val, str)
                or len(val) > limit
                or (not val.strip() and k in ("title", "body"))
            ):
                raise ValueError(k + " 입력을 확인하세요")
            row[k] = val.strip()
        refs = data.get("refs", [])
        if (
            not isinstance(refs, list)
            or len(refs) > 12
            or not all(isinstance(x, str) and len(x) <= 80 for x in refs)
        ):
            raise ValueError("참조 형식 오류")
        row["refs"] = refs
        if clean(row) != row or "PRIVATE KEY" in str(row):
            raise ValueError("민감값을 제거하세요")
        name = secrets.token_hex(12) + ".json"
        with self.lock:
            save(inbox(self.home, user, package) / name, row)
            self.scan()
            with self.transaction() as db:
                found = db.execute(
                    "SELECT id FROM records WHERE owner=? AND path LIKE ?", (user, "%/" + name)
                ).fetchone()
                if not found:
                    raise ValueError("저장한 활동이 수집되지 않았습니다. 수집 오류를 확인하세요")
                return found[0]

    def grant(self, user, rid, version, statement=None):
        self.member(user)
        if statement is not None:
            if (
                not isinstance(statement, str)
                or not 0 < len(statement.strip()) <= 500
                or clean(statement) != statement
                or "PRIVATE KEY" in statement
            ):
                raise ValueError("공유할 문구의 길이나 민감값을 확인하세요")
            statement = statement.strip()
        with self.transaction() as db:
            if statement:
                self.guard(db)
            row = db.execute("SELECT * FROM records WHERE id=? AND owner=?", (rid, user)).fetchone()
            if not row or row["version"] != version:
                raise ValueError("변경되었거나 접근할 수 없는 항목입니다")
            src = self.locations.get(row["path"])
            if statement and (
                not src
                or src.owner != user
                or not src.current()
                or src.stamp
                != db.execute("SELECT stamp FROM files WHERE path=?", (row["path"],)).fetchone()[0]
            ):
                raise ValueError("원문 변경 감지. 동기화 후 다시 확인하세요")
            if statement and db.execute("SELECT 1 FROM holds WHERE id=?", (rid,)).fetchone():
                raise ValueError("명시적으로 취소된 변경입니다")
            db.execute("DELETE FROM topics WHERE id=?", (rid,))
            if statement:
                db.executemany("INSERT INTO topics VALUES(?,?)", ((rid, t) for t in topics(statement)))
            db.execute(
                "UPDATE records SET statement=?,approved=?,version=? WHERE id=?",
                (statement or "", now() if statement else "", secrets.token_hex(12), rid),
            )
            audit(db, user, "승인" if statement else "철회", row["package"], row["path"])
            bump(db)
