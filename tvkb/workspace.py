"""Local workspace registration. Configuration is trusted and lives outside scanned roots."""

import json
import os
import secrets
from pathlib import Path

from .collect import USER, digest


def save(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.parent / (".tmp-" + secrets.token_hex(12))
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def check_user(user):
    if not isinstance(user, str) or not USER.fullmatch(user):
        raise ValueError("사용자 ID는 영문, 숫자, _ 또는 - 1~50자")
    return user


def config(path, base=None):
    base = base or path.parent
    spec = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict) or not isinstance(spec.get("packages"), list) or not spec["packages"]:
        raise ValueError("packages 설정 필수")
    spec.setdefault("mode", "local")
    if spec["mode"] not in ("local", "demo", "public"):
        raise ValueError("mode 설정 오류")
    if not isinstance(spec.get("rules", []), list):
        raise TypeError("규칙 목록 형식 오류")
    for rule in spec.get("rules", []):
        if not isinstance(rule, dict) or not all(
            isinstance(rule.get(k), str) for k in ("decision", "reason")
        ):
            raise ValueError("규칙의 결정과 근거가 필요합니다")
        for k in ("terms", "require", "steps", "cautions"):
            if not isinstance(rule.get(k), list) or not all(isinstance(v, str) and v for v in rule[k]):
                raise ValueError("규칙 목록 형식 오류 · " + k)
        if not rule["require"] or not rule["terms"]:
            raise ValueError("검색어와 필수 근거가 필요합니다")
    ids = set()
    names = set()
    for p in spec["packages"]:
        name = p["name"]
        if not isinstance(name, str) or not name.strip() or len(name) > 80 or name in names:
            raise ValueError("패키지 이름 오류 또는 중복")
        names.add(name)
        p.setdefault("label", name)
        p.setdefault("status", "사용자 지정")
        for s in p.setdefault("sources", []):
            sid = check_user(s["id"])
            if sid in ids or sid.startswith("inbox"):
                raise ValueError("자료원 ID 중복 또는 예약어")
            ids.add(sid)
            check_user(s.setdefault("owner", "me"))
            s["root"] = os.path.abspath(base / s["root"])
            inc = s["include"]
            if not isinstance(inc, list) or not inc:
                raise ValueError("원천별 include 파일/패턴이 필요합니다")
            for g in inc + s.get("exclude", []):
                if (
                    not isinstance(g, str)
                    or not g
                    or Path(g).anchor
                    or ".." in Path(g).parts
                    or "\\" in g
                ):
                    raise ValueError("허용 목록에는 루트 내부의 상대 경로만 지정하세요")
            for name, ranges in s.get("windows", {}).items():
                if (
                    not isinstance(ranges, list)
                    or not ranges
                    or any(
                        not isinstance(pair, list)
                        or len(pair) != 2
                        or not all(type(v) is int for v in pair)
                        or not 1 <= pair[0] <= pair[1]
                        for pair in ranges
                    )
                ):
                    raise ValueError("잘못된 줄 범위 · " + name)
            for k in ("max_bytes", "max_files", "max_code_lines", "commits"):
                if k in s and (not isinstance(s[k], int) or s[k] < 1):
                    raise ValueError(k + " 설정 오류")
    if spec.get("inventory"):
        spec["inventory"] = os.path.abspath(base / spec["inventory"])
    return spec


def check_roots(home, spec):
    private = home.resolve()
    for pkg in spec["packages"]:
        for source in pkg.get("sources", []):
            root = Path(source["root"]).resolve()
            if private.is_relative_to(root) or (
                root.is_relative_to(private)
                and not (spec.get("mode") == "demo" and root.is_relative_to(private / "inputs"))
            ):
                raise ValueError("자료원과 비공개 작업공간 경로가 겹칩니다")


def register(home, user):
    check_user(user)
    if not (home / "config.json").exists():
        raise ValueError("먼저 init을 실행하세요")
    member = home / "members" / (user + ".json")
    if member.exists() or (home / "disabled" / member.name).exists():
        raise ValueError("이미 등록된 사용자입니다")
    save(member, {"token": secrets.token_urlsafe(32)})


def disable(home, user):
    member = home / "members" / (check_user(user) + ".json")
    if not member.is_file():
        raise ValueError("미등록 사용자")
    target = home / "disabled" / member.name
    save(target, {"disabled": True})
    member.unlink()


def inbox(home, user, name):
    return home / "inbox" / check_user(user) / digest(name)[:16]


def init(home, spec):
    if (home / "config.json").exists() or (home / "knowledge.sqlite").exists():
        raise ValueError("기존 작업공간입니다. 다른 --home 경로를 지정하세요")
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    save(home / "config.json", spec)
    register(home, "me")


def sources(home, spec):
    check_roots(home, spec)
    for pkg in spec["packages"]:
        for source in pkg["sources"]:
            if (home / "members" / (source["owner"] + ".json")).is_file():
                yield pkg, source
        for member in sorted((home / "members").glob("*.json")):
            folder = inbox(home, member.stem, pkg["name"])
            folder.mkdir(parents=True, exist_ok=True)
            yield (
                pkg,
                {
                    "owner": member.stem,
                    "id": "inbox-" + digest(member.stem, pkg["name"])[:16],
                    "root": str(folder),
                    "include": ["*.json"],
                    "max_files": 100000,
                },
            )
