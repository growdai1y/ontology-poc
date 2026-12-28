"""Run with python3 -m tvkb --help. Local operator commands, not a remote IAM service."""

import argparse
import json
import os
import shutil
import sqlite3
import sys
import threading
from pathlib import Path

from . import query, server
from .db import Workspace
from .workspace import check_roots, config, disable, init, register, save

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def initialize(home, mode, path=None):
    home = home.resolve()
    if home.exists() and any(home.iterdir()):
        raise ValueError("초기화에는 비어 있는 작업공간이 필요합니다")
    home.mkdir(parents=True, mode=0o700, exist_ok=True)
    if mode == "demo":
        copy = home / "inputs"
        shutil.copytree(EXAMPLES / "demo", copy)
        spec = config(copy / "config.json")
    elif mode == "public":
        spec = config(EXAMPLES / "tizen10.1.json", Path(path).resolve())
        inventory = Path(path).resolve() / "inventory.json"
        if inventory.exists():
            spec["inventory"] = str(inventory)
        if any(not Path(s["root"]).is_dir() for p in spec["packages"] for s in p["sources"]):
            raise ValueError("공개 소스가 없습니다. tools/fetch_tizen.py로 입력 디렉터리를 준비하세요")
    else:
        spec = config(Path(path).resolve())
    check_roots(home, spec)
    init(home, spec)


def cli():
    app = argparse.ArgumentParser(description="TV 개발 지식 · 로컬 운영자 도구")
    app.add_argument("--home", type=Path, default=Path(os.getenv("TVKB_HOME", ".tvkb")))
    app.add_argument("--user", default="me")
    commands = app.add_subparsers(dest="command", required=True)
    c = commands.add_parser("init", help="작업공간 생성과 첫 수집")
    src = c.add_mutually_exclusive_group(required=True)
    src.add_argument("--demo", action="store_true")
    src.add_argument("--public-root", type=Path)
    src.add_argument("--config", type=Path)
    for cmd, title in (
        ("serve", "웹 UI와 자동 갱신"),
        ("watch", "자동 갱신만 실행"),
        ("demo", "시연 환경 생성 및 실행"),
    ):
        c = commands.add_parser(cmd, help=title)
        c.add_argument("--interval", type=int, default=5)
        if cmd != "watch":
            c.add_argument("--port", type=int, default=8765)
    commands.add_parser("scan", help="변경분 수집").add_argument("--force", action="store_true")
    commands.add_parser("status", help="수집 범위와 오류")
    commands.add_parser("member", help="사용자 생성").add_argument("name")
    commands.add_parser("disable", help="사용자 접근 차단 및 승인 제거").add_argument("name")
    commands.add_parser("token", help="지정한 사용자의 개인 접속 토큰")
    c = commands.add_parser("connect", help="선택 패키지에 로컬 자료원 추가")
    c.add_argument("package")
    c.add_argument("id")
    c.add_argument("root", type=Path)
    c.add_argument("--include", nargs="+", required=True)
    c.add_argument("--git", action="store_true")
    c = commands.add_parser("inventory", help="패키지 명세")
    c.add_argument("q", nargs="?", default="")
    c.add_argument("--offset", type=int, default=0)
    c = commands.add_parser("query", help="다음 조사와 근거")
    c.add_argument("q", nargs="?", default="")
    c.add_argument("--package", default="")
    c.add_argument("--kind", default="")
    c.add_argument("--scope", choices=["personal", "team"], default="personal")
    c.add_argument("--limit", type=int, default=20)
    c.add_argument("--offset", type=int, default=0)
    c = commands.add_parser("show", help="근거와 연결 정보")
    c.add_argument("id")
    c.add_argument("--scope", choices=["personal", "team"], default="personal")
    c = commands.add_parser("add", help="개인 활동 기록")
    for name in ("package", "kind", "title", "body"):
        c.add_argument(name)
    c.add_argument("--build", default="")
    c.add_argument("--run", default="")
    c.add_argument("--refs", nargs="*", default=[])
    for cmd in ("share", "revoke"):
        c = commands.add_parser(cmd, help="문구 승인" if cmd == "share" else "승인 철회")
        c.add_argument("id")
        c.add_argument("version")
        if cmd == "share":
            c.add_argument("statement")
    args = app.parse_args()
    cmd, user, home = args.command, args.user, args.home.resolve()
    if cmd == "init":
        initialize(
            home,
            "demo" if args.demo else "public" if args.public_root else "local",
            args.public_root or args.config,
        )
    if cmd == "demo" and not (home / "config.json").exists():
        initialize(home, "demo")
    if not (home / "config.json").is_file():
        raise ValueError("먼저 init으로 작업공간을 만드세요")
    w = Workspace(home)
    if cmd == "demo" and w.spec["mode"] != "demo":
        raise ValueError("시연용 --home을 따로 지정하세요")
    if cmd == "member":
        register(home, args.name)
        return {"member": args.name}
    if cmd == "disable":
        disable(home, args.name)
        w.scan()
        return {"disabled": args.name}
    w.member(user)
    if cmd == "token":
        print(server.token(w, user))
        return
    if cmd == "connect":
        pkg = next((p for p in w.spec["packages"] if p["name"] == args.package), None)
        if not pkg or not args.root.is_dir():
            raise ValueError("선택한 패키지와 디렉터리를 확인하세요")
        pkg["sources"].append(
            {
                "id": args.id,
                "owner": user,
                "root": str(args.root.resolve()),
                "include": args.include,
                "git": args.git,
            }
        )
        staging = home / "config.pending"
        save(staging, w.spec)
        check_roots(home, config(staging))
        os.replace(staging, w.conf)
    if cmd == "revoke":
        w.grant(user, args.id, args.version)
        return {"ok": True}
    counts = w.scan(getattr(args, "force", False))
    if cmd in ("scan", "init", "connect"):
        return counts
    if cmd in ("serve", "demo", "watch"):
        if args.interval < 0 or cmd == "watch" and not args.interval:
            raise ValueError("갱신 간격은 양의 초 단위로 지정하세요")
        if cmd == "watch":
            return server.watch(w, args.interval, threading.Event(), True)
        return server.serve(w, user, args.port, args.interval)
    if cmd == "inventory":
        return query.inventory(w, user, args.q, args.offset)
    if cmd == "query":
        return query.state(
            w, user, args.q, args.package, args.kind, args.scope, args.limit, args.offset
        )
    if cmd == "show":
        return query.item(w, user, args.id, args.scope)
    if cmd == "status":
        view = query.state(w, user, limit=1)
        with w.transaction() as db:
            files = [
                dict(r)
                for r in db.execute(
                    """SELECT path,error,amount AS bytes,depth AS code_lines,
                   tail,hash FROM files WHERE owner=? ORDER BY path""",
                    (user,),
                )
            ]
        return {
            "stats": view["stats"],
            "packages": view["packages"],
            "files": files,
            "changes": view["changes"],
        }
    if cmd == "add":
        return query.item(w, user, w.add(user, vars(args)))["item"]
    if cmd == "share":
        w.grant(user, args.id, args.version, args.statement)
        return {"ok": True}


if __name__ == "__main__":
    try:
        os.umask(0o077)
        result = cli()
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        sys.exit(f"오류 · {exc}")
