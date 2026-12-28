"""Bind a trusted operator profile to one private, loopback-only TVKB workspace."""

import argparse
import json
import os
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.seed_discover import discover
from tvkb.collect import digest, signature
from tvkb.db import Workspace, get
from tvkb.extract import CODE_EXTENSIONS
from tvkb.server import httpd
from tvkb.workspace import check_user, config, init, register, save


class Blocked(ValueError):
    def __init__(self, code, action):
        super().__init__(action)
        self.report = {"status": "blocked", "code": code, "action": action}


def require(condition, code, action):
    if not condition:
        raise Blocked(code, action)


def path(base, name):
    target = Path(os.path.abspath(base / name))
    require(target.resolve() == target, "symlink", "심벌릭 링크가 없는 실제 경로를 지정하세요.")
    return target


def read(file):
    require(
        file.is_file() and not file.is_symlink() and file.stat().st_size <= 32_000_000,
        "missing_input",
        "프로필·명세·검토 범위 파일과 크기를 확인하세요.",
    )
    return json.loads(file.read_text(encoding="utf-8-sig"))


def reviewed(file, root, packages, versions):
    """No glob, external checkout, history or activity source can be smuggled in via a scope."""
    plan = config(file, root)
    valid = [p["name"] for p in plan["packages"]] == packages
    valid &= plan.get("inventory", str(root / "inventory.json")) == str(root / "inventory.json")
    for p in plan["packages"]:
        valid &= p.get("version") == versions.get(p["name"]) and bool(p["sources"])
        for src in p["sources"]:
            selected = set(src["include"])
            valid &= (
                src["root"] == str(root / p["name"]) and src["owner"] == "me" and not src.get("git")
            )
            valid &= selected == set(src.get("pins", {})) == set(src.get("windows", {}))
            valid &= all(re.fullmatch("[0-9a-f]{64}", pin) for pin in src.get("pins", {}).values())
            valid &= all(not re.search(r"[*?\[]", key) for key in selected)
    require(
        valid,
        "scope_mismatch",
        "명세의 패키지·순서·버전과 검토된 원천의 루트·파일·행·해시를 대조하세요.",
    )
    plan["inventory"] = str(root / "inventory.json")
    return plan


def prepare(home, profile=None, public_root=None, scope=None):
    base = Path.cwd()
    home = path(base, home)
    controls = []
    if profile:
        profile = path(base, profile)
        controls.append(profile)
        data = read(profile)
        base = profile.parent
    else:
        data = {
            "root": str(public_root),
            "packages": ["gstreamer", "gst-plugins-tizen"],
            "symbols": ["audiotp", "GstBaseSink"],
            "terms": ["TV", "FLUSH_STOP", "SEGMENT"],
        }
    require(
        set(data) <= {"root", "packages", "symbols", "terms", "feeds", "scope"}
        and not (scope and data.get("scope")),
        "profile",
        "프로필 키를 확인하고 검토 범위는 한 곳에서만 지정하세요.",
    )
    scope = path(Path.cwd(), scope) if scope else path(base, data["scope"]) if "scope" in data else None
    root = path(base, data["root"])
    inventory = root / "inventory.json"
    controls.append(inventory)
    if scope:
        controls.append(scope)
    before = {p: signature(p) for p in controls if p.is_file() and not p.is_symlink()}
    require(len(before) == len(controls), "missing_input", "명세와 검토 범위 파일을 확인하세요.")
    rows = read(inventory)["packages"]
    versions = {p["name"]: p["version"] for p in rows}
    packages = data["packages"]
    require(
        isinstance(packages, list)
        and packages
        and len(set(packages)) == len(packages)
        and len(versions) == len(rows)
        and all(
            re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,79}", name)
            and versions.get(name)
            and path(root, name).is_dir()
            for name in packages
        ),
        "inventory",
        "패키지별 전용 폴더와 명세의 고유 이름·버전을 확인하세요.",
    )
    roots = [root, home]
    feeds = []
    for feed in data.get("feeds", []):
        folder = path(base, feed["root"])
        git = feed.get("git", False)
        patterns = feed["include"]
        require(
            set(feed)
            <= {"package", "id", "owner", "root", "include", "git", "commits", "windows", "max_files"}
            and "id" in feed
            and feed["package"] in packages
            and type(git) is bool
            and type(feed.get("max_files", 1000)) is int
            and feed.get("max_files", 1000) > 0
            and folder.is_dir()
            and isinstance(patterns, list)
            and patterns
            and all(
                Path(g).suffix.lower()
                in {".json", ".jsonl", ".ndjson", ".log", ".tap", ".trace", ".txt", ".md", ".rst"}
                or (git and Path(g).suffix.lower() in CODE_EXTENSIONS and not re.search(r"[*?\[]", g))
                for g in patterns
            ),
            "feed",
            "활동 전용 폴더, 소유자, 선택 패키지 및 허용한 활동 파일 패턴을 확인하세요.",
        )
        check_user(feed["owner"])
        roots.append(folder)
        feeds.append({**feed, "root": str(folder)})
    require(
        all(not a.is_relative_to(b) for i, a in enumerate(roots) for j, b in enumerate(roots) if i != j)
        and all(not file.is_relative_to(folder) for file in controls for folder in roots[1:]),
        "overlap",
        "소스, 사용자별 활동 폴더, 작업공간을 상하위 관계 없이 분리하세요.",
    )
    binding = digest(data, str(root), feeds, rows, str(scope), read(scope) if scope else None)
    marker = home / "operation.json"
    if home.exists() and any(home.iterdir()):
        require(
            marker.is_file() and not marker.is_symlink(),
            "existing_home",
            "비어 있는 새 --home을 지정하세요.",
        )
        record = read(marker)
        require(
            "discovery" in record, "old_home", "이전 형식의 작업공간입니다. 새 --home으로 시작하세요."
        )
        require(
            record["binding"] == binding and record["config"] == digest(read(home / "config.json")),
            "scope_changed",
            "변경된 명세·설정·범위를 재검토해 새 --home에 연결하세요.",
        )
    else:
        report = None
        if scope:
            plan = reviewed(scope, root, packages, versions)
        else:
            plan, report = discover(root, packages, data["symbols"], data.get("terms", []))
        byname = {p["name"]: p for p in plan["packages"]}
        for source in feeds:
            byname[source["package"]]["sources"].append(
                {k: v for k, v in source.items() if k != "package"}
            )
        home.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=home.parent) as tmp:
            stage = Path(tmp)
            init(stage, plan)
            config(stage / "config.json")  # validate every source before any scan
            for user in sorted({s["owner"] for s in feeds} - {"me"}):
                register(stage, user)
            seed = {}
            if report:
                save(stage / "discovery.json", report)
                seed = {
                    k: sum(pkg[k] for pkg in report["packages"])
                    for k in ("opened", "bytes", "code_lines", "truncated")
                }
            record = {"binding": binding, "config": digest(plan), "discovery": seed}
            save(stage / "operation.json", record)
            stage.rename(home)
    for file in (marker, home / "config.json", home / "knowledge.sqlite", home / "members"):
        path(home, file)
    before.update({p: signature(p) for p in (marker, home / "config.json")})
    return Managed(home, before, scope is not None, record["discovery"])


class Managed(Workspace):
    def __init__(self, home, controls, reviewed_scope, discovery):
        self.controls = controls
        self.reviewed_scope = reviewed_scope
        self.discovery = discovery
        super().__init__(home)
        sources = [src for p in self.spec["packages"] for src in p["sources"]]
        self.feeds = [s for s in sources if not s.get("pins")]
        self.owners = {"me", *(s["owner"] for s in sources)}
        self.pins = {
            src["id"] + "/" + name: pin for src in sources for name, pin in src.get("pins", {}).items()
        }
        self.required = {}
        self.verify()

    def verify(self):
        require(
            all(
                p.is_file() and not p.is_symlink() and signature(p) == stamp
                for p, stamp in self.controls.items()
            ),
            "scope_changed",
            "프로필·명세·범위가 변경되었습니다. 운영을 중지하고 재검토하세요.",
        )
        require(
            all((self.home / "members" / (u + ".json")).is_file() for u in self.owners),
            "owner_disabled",
            "차단된 사용자를 자동 복구하지 않습니다. 소유자와 내보내기 권한을 확인하세요.",
        )
        require(
            all(src.current() for src in self.required.values()),
            "stale_source",
            "고정 원문이 바뀌었습니다. 새 범위를 검토하고 새 --home으로 시작하세요.",
        )

    def guard(self, db):
        self.verify()
        super().guard(db)

    def grant(self, user, rid, version, statement=None):
        if statement and not self.reviewed_scope:
            with self.transaction(readonly=True) as db:
                row = db.execute(
                    "SELECT path FROM records WHERE id=? AND owner=?", (rid, user)
                ).fetchone()
                require(
                    not row or row[0] not in self.pins,
                    "candidate",
                    "검토 전 후보입니다. 원문과 적용 범위를 검토한 뒤 새 작업공간에 연결하세요.",
                )
        return super().grant(user, rid, version, statement)

    def scan(self, force=False):
        with self.lock:
            self.stale = True
            self.verify()
            counts = super().scan(force)
            self.stale = True
            with self.transaction(readonly=True) as db:
                hashes = {r[0]: r[1] for r in db.execute("SELECT path,hash FROM files WHERE error=''")}
                require(
                    all(hashes.get(k) == pin for k, pin in self.pins.items()),
                    "stale_source",
                    "원문 누락·해시·줄 범위를 확인하고 새 범위를 검토하세요.",
                )
                self.required = {k: self.locations[k] for k in self.pins}
                self.verify()
                actions = []
                if not self.reviewed_scope:
                    actions.append("review_candidates")
                if not self.pins:
                    actions.append("check_symbols")
                if self.discovery.get("truncated"):
                    actions.append("check_discovery_budget")
                if counts["errors"]:
                    actions.append("check_exports")
                if counts["over_limit"]:
                    actions.append("adjust_file_limit")
                affected, limits = [], []
                for owner in sorted(self.owners):
                    stats = json.loads(get(db, "stats:" + owner, "{}"))
                    if stats.get("errors") or stats.get("over_limit"):
                        affected.append(owner)
                    limits.extend(stats.get("file_limits", []))
                summary = {
                    "status": "degraded" if counts["errors"] or counts["over_limit"] else "active",
                    "file_limits": limits,
                    "scope": "configured" if self.reviewed_scope else "private_candidates",
                    "inventory": db.execute("SELECT COUNT(*) FROM inventory").fetchone()[0],
                    "packages": [p["name"] for p in self.spec["packages"]],
                    "pinned_files": len(self.pins),
                    "feeds": len(self.feeds),
                    "initial_discovery": self.discovery,
                    "check_owners": affected,
                    "records": db.execute("SELECT COUNT(*) FROM records").fetchone()[0],
                    "shared": db.execute("SELECT COUNT(*) FROM records WHERE statement!=''").fetchone()[
                        0
                    ],
                    "revision": int(get(db, "revision", 0)),
                    "scan": counts,
                    "actions": actions,
                }
            self.stale = False
            self.summary = summary
            return counts


def emit(data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


def run(args):
    require(
        args.interval >= 1 and 0 <= args.port <= 65535,
        "server",
        "서버 포트(0~65535)와 1초 이상의 자동 갱신 간격을 지정하세요.",
    )
    work = prepare(args.home, args.profile, args.public_root, args.scope)
    work.scan()
    if args.once:
        emit(work.summary)
        return 1 if work.summary["status"] == "degraded" else 0
    with httpd(work, args.port, args.interval) as service:
        emit(
            {
                **work.summary,
                "url": f"http://127.0.0.1:{service.server_port}/",
                "interval": args.interval,
            }
        )
        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            while True:
                prev = work.summary["revision"]
                time.sleep(args.interval)
                work.scan()
                if work.summary["revision"] != prev:
                    emit(work.summary)
        finally:
            service.shutdown()
            thread.join()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--profile", type=Path)
    source.add_argument("--public-root", type=Path)
    cli.add_argument("--home", type=Path, required=True)
    cli.add_argument("--scope", type=Path)
    cli.add_argument("--once", action="store_true")
    cli.add_argument("--port", type=int, default=8765)
    cli.add_argument("--interval", type=int, default=5)
    args = cli.parse_args()
    os.umask(0o077)
    try:
        return run(args)
    except Blocked as exc:
        emit(exc.report)
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RecursionError,
        OSError,
        sqlite3.Error,
    ) as exc:
        emit(
            {
                "status": "blocked",
                "code": type(exc).__name__,
                "action": "입력 경로·권한·JSON 형식과 서버 포트를 확인하세요.",
            }
        )
    except KeyboardInterrupt:
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
