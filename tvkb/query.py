"""Permission-first search, typed evidence joins and conditional experiment guides."""

import json
import re
from collections import defaultdict

from .collect import clean, digest
from .db import get, links, topics
from .runtime import SELECTOR, refine
from .synthesis import combine


def revision(w):
    with w.transaction(readonly=True) as db:
        w.guard(db)
        return int(get(db, "revision", 0))


def inventory(w, user, q="", offset=0):
    w.member(user)
    with w.transaction(readonly=True) as db:
        w.guard(db)
        active = {p["name"] for p in w.spec["packages"]}
        q = q.casefold()[:200]
        where = " FROM inventory WHERE instr(lower(name||' '||version),?)"
        rows = db.execute(
            "SELECT *" + where + " ORDER BY name LIMIT 50 OFFSET ?", (q, max(0, int(offset)))
        )
        return {
            "items": [
                {
                    "name": r["name"],
                    "version": r["version"],
                    "depends": json.loads(r["depends"]),
                    "active": r["name"] in active,
                }
                for r in rows
            ],
            "total": db.execute("SELECT COUNT(*)" + where, (q,)).fetchone()[0],
        }


def _project(r, team):
    if team:
        return {
            "id": digest("team", r["id"], r["version"])[:24],
            "package": r["package"],
            "statement": r["statement"],
            "updated": r["approved"],
            "shared": True,
        }
    card = json.loads(r["payload"])
    if r["held"]:
        card["facts"]["효력"] = "명시적 변경 취소 · 재사용 보류"
        card["tags"].append("취소됨")
    card.update(
        id=r["id"],
        version=r["version"],
        path=clean(r["path"]),
        updated=r["updated"],
        statement=r["statement"],
        shared=bool(r["statement"]),
    )
    return card


class Visible:
    """Check origin freshness once per referenced file in this transaction."""

    def __init__(self, w, db, user, scope):
        w.member(user)
        w.guard(db)
        if scope not in ("personal", "team"):
            raise ValueError("범위 오류")
        self.w, self.db, self.user, self.team = w, db, user, scope == "team"
        self.ok = {}
        self.members = {m.stem for m in (w.home / "members").glob("*.json")}

    def rows(self, filters="", args=(), order_first="", priority=(), window=()):
        # No raw payload or private keywords in a team search.
        if self.team:
            cols = "r.id,r.version,r.package,r.statement,r.approved,r.owner,r.path"
            policy = "r.statement!='' AND h.id IS NULL"
            order = "r.approved DESC"
        else:
            cols = "r.*, h.id IS NOT NULL AS held"
            policy = "r.owner=?"
            args = (self.user, *args)
            order = "r.updated DESC"
        sql = f"""SELECT {cols},f.stamp FROM records r JOIN files f ON r.path=f.path
                LEFT JOIN holds h ON h.id=r.id WHERE {policy} {filters} ORDER BY {order_first}{order},r.id"""
        args = (*args, *priority)
        if window:
            sql += " LIMIT ? OFFSET ?"
            args = (*args, *window)
        for row in self.db.execute(sql, args):
            key = row["path"]
            if key not in self.ok:
                src = self.w.locations.get(key)
                self.ok[key] = (
                    row["owner"] in self.members
                    and src
                    and src.owner == row["owner"]
                    and src.stamp == row["stamp"]
                    and src.current()
                )
            if self.ok[key]:
                yield row


def find_guide(spec, q):
    if not q:
        return None
    matches = [
        (len(term), rule)
        for rule in spec.get("rules", [])
        for term in rule["terms"]
        if term and term.casefold() in q
    ]
    return max(matches, key=lambda pair: pair[0])[1] if matches else None


def _recommend(rule, refs, items, q):
    if rule and rule["require"]:
        missing = [x for x in rule["require"] if not refs.get(x)]
        if missing:
            return {
                "decision": "필수 근거가 없어 기존 제안을 보류합니다.",
                "reason": "선택한 범위에서 확인되지 않은 참조 · " + ", ".join(missing),
                "steps": ["패키지와 유형 필터, 수집 오류, 적용 버전과 변경 취소 여부를 확인하세요."],
                "cautions": ["같은 파일명이나 문구로 누락된 근거를 대체할 수 없습니다."],
                "sources": [],
            }
        selected = [refs[x][0] for x in rule["require"]]
        builds = {r["build"] for r in selected if r["build"]}
        runs = {(r["build"], r["run"]) for r in selected if r["run"]}
        mixed = any(
            len({r["facts"][key] for r in selected if r["facts"].get(key)}) > 1
            for key in ("session", "request", "process", "stream")
        )
        if len(builds) > 1 or len(runs) > 1 or mixed or any(not build for build, run in runs):
            return {
                "decision": "서로 다른 실행의 기록을 분리하세요.",
                "reason": "필수 근거의 빌드·실행 쌍이 일치하지 않습니다.",
                "steps": ["한 번의 재현에 고유한 빌드와 실행 ID를 지정하세요."],
                "cautions": ["동일 실행으로 해석하지 마세요."],
                "sources": [r["id"] for r in selected],
            }
        answer = {k: rule[k] for k in ("decision", "reason", "steps", "cautions")}
        answer["sources"] = list(dict.fromkeys(r["id"] for r in selected))
        return answer
    if not q:
        return None
    for r in items:
        facts = r["facts"]
        if (
            facts.get("next")
            and r["kind"] in ("test", "decision", "review", "issue")
            and "효력" not in facts
        ):
            return {
                "decision": facts["next"],
                "reason": facts.get("reason", r["title"]),
                "steps": [
                    label + facts[k]
                    for k, label in (
                        ("control", "고정 · "),
                        ("variable", "조작 · "),
                        ("boundary", "관측 · "),
                    )
                    if k in facts
                ],
                "cautions": [
                    facts.get("unmeasured", "기록자가 남긴 제안입니다. 새 빌드의 조건을 확인하세요.")
                ],
                "sources": [r["id"]],
            }
    return None


def state(w, user="me", q="", package="", kind="", scope="personal", limit=60, offset=0, interval=0):
    raw = q.strip()[:240]
    selectors = SELECTOR.findall(raw)
    if len(selectors) > 1:
        raise ValueError("빌드와 실행을 하나만 지정하세요")
    q = raw.casefold()
    limit = max(1, min(int(limit), 100))
    offset = max(0, int(offset))
    with w.transaction(readonly=True) as db:
        vis = Visible(w, db, user, scope)
        team = vis.team
        spec = w.spec
        first = spec.get("start", "") if not q and not package and not kind else ""
        rule = (
            None
            if team or user != spec.get("guide_owner", "me")
            else find_guide(spec, q or first.casefold())
        )
        wanted = set(rule["require"] if rule else [])
        filters = ""
        args = []
        if package:
            filters += " AND r.package=?"
            args.append(package)
        if kind and not team:
            filters += " AND r.kind=?"
            args.append(kind)
        base_filters, base_args = filters, tuple(args)
        runtime = rule.get("runtime") if rule and not team and selectors else None
        words = list(dict.fromkeys(re.findall(r"[\w.:/#-]+", q)))[:10] or ([q] if q else [])
        tag_only = bool(re.fullmatch(r"#[\w-]{2,50}", q))
        anchors_sql = (
            "r.id IN (SELECT id FROM edges WHERE relation='mentions' AND target IN ("
            + ",".join("?" for _ in wanted)
            + "))"
        )
        if team and tag_only:
            filters += " AND r.id IN (SELECT id FROM topics WHERE topic=?)"
            args.append(q)
        elif words:
            clauses = []
            for word in words:
                clauses.append(
                    "instr(lower(r.statement||' '||r.package),?)"
                    if team
                    else "instr(r.searchable||' '||lower(r.path),?)"
                )
                args.append(word)
            if runtime:
                clauses.append("(r.kind='log' AND r.build=? AND r.run=?)")
                args.extend(selectors[0])
            if wanted:
                clauses.append(anchors_sql)
                args.extend(wanted)
            filters += " AND (" + " OR ".join(clauses) + ")"
        if team:
            # Evaluate all approved statements on this topic, including counterexamples
            # that fall outside the visible page. Unrelated personal rows are never read.
            records = [_project(row, True) for row in vis.rows(filters, args)]
            total = len(records)
            items = records[offset : offset + limit]
            answer = (
                combine(records, topics(q))
                if not package and not offset and (not q or tag_only)
                else None
            )
        else:
            total = db.execute(
                "SELECT count(*) FROM records r WHERE r.owner=? " + filters, (user, *args)
            ).fetchone()[0]
            order = ("CASE WHEN " + anchors_sql + " THEN 0 ELSE 1 END,") if wanted else ""
            rows = vis.rows(filters, args, order, tuple(wanted) if order else (), (limit, offset))
            items = [_project(row, False) for row in rows]
            if not offset and total <= limit:
                total = len(items)
            refs = defaultdict(list)
            if wanted and not offset:
                for row in vis.rows(base_filters + " AND " + anchors_sql, (*base_args, *wanted)):
                    if row["held"]:
                        continue
                    card = _project(row, False)
                    # A note mentioning a pinned anchor cannot attest to its code.
                    if rule.get("pinned", spec["mode"] == "public"):
                        anchors = {card["facts"].get("anchor")} & wanted
                    else:
                        anchors = set(card["refs"]) & wanted
                    for a in anchors:
                        match = rule.get("criteria", {}).get(a, {})
                        facts = {
                            **card["facts"],
                            "package": card["package"],
                            "kind": card["kind"],
                            "path": card["path"],
                        }
                        if all(facts.get(k) == v for k, v in match.items()):
                            refs[a].append(card)
            answer = _recommend(rule, refs, items, q) if offset == 0 else None
            if answer and runtime and answer["sources"]:
                records = [
                    _project(r, False)
                    for r in vis.rows(
                        base_filters + " AND r.kind='log' AND r.build=? AND r.run=?",
                        (*base_args, *selectors[0]),
                    )
                ]
                answer = refine(runtime, selectors[0], answer, records)
            if answer and first:
                answer["question"] = first
        packages = []
        for p in spec["packages"]:
            name = p["name"]
            n = (
                0
                if team
                else db.execute(
                    "SELECT count(*) FROM files WHERE owner=? AND package=? AND error=''", (user, name)
                ).fetchone()[0]
            )
            nr = (
                0
                if team
                else db.execute(
                    "SELECT count(*) FROM records WHERE owner=? AND package=?", (user, name)
                ).fetchone()[0]
            )
            packages.append(
                {
                    "name": name,
                    "label": p["label"],
                    "status": "" if team else p["status"],
                    "files": n,
                    "records": nr,
                }
            )
        changes = []
        stats = {}
        if not team:
            stats = json.loads(get(db, "stats:" + user, "{}"))
            stats.update(
                inventory=db.execute("SELECT COUNT(*) FROM inventory").fetchone()[0],
                files=sum(p["files"] for p in packages),
                records=sum(p["records"] for p in packages),
                updated=get(db, "scan"),
                shared=db.execute(
                    "SELECT COUNT(*) FROM records WHERE owner=? AND statement!=''", (user,)
                ).fetchone()[0],
            )
            changes = [
                dict(r)
                for r in db.execute(
                    """SELECT time,action,path,package FROM changes
                     WHERE owner=? ORDER BY seq DESC LIMIT 16""",
                    (user,),
                )
            ]
        return {
            "user": user,
            "team": spec.get("team", "TV 플랫폼"),
            "mode": spec["mode"],
            "revision": int(get(db, "revision", 0)),
            "interval": interval,
            "suggestions": []
            if team or user != spec.get("guide_owner", "me")
            else spec.get("suggestions", []),
            "packages": packages,
            "stats": stats,
            "changes": changes,
            "total": total,
            "items": items,
            "answer": answer,
        }


def _neighbors(db, vis, row, card):
    if vis.team:
        return vis.rows(
            """ AND r.id IN
            (SELECT b.id FROM topics a JOIN topics b USING(topic) WHERE a.id=? AND a.id<>b.id)""",
            (row["id"],),
        )
    return vis.rows(
        """ AND r.id IN (SELECT b.id FROM edges a JOIN edges b ON
        a.relation=b.relation AND a.target=b.target WHERE a.id=? AND a.id<>b.id
        AND a.relation IN ('run','mentions','feature','issue','test','change','spec','symbol','commit'))""",
        (row["id"],),
    )


def _compatible(a, b):
    if a["build"] and b["build"] and a["build"] != b["build"]:
        return False
    if a["run"] and b["run"]:
        if not a["build"] or not b["build"] or a["run"] != b["run"]:
            return False
        for k in ("session", "request", "stream", "process"):
            v = a["facts"].get(k)
            if v and b["facts"].get(k) and v != b["facts"][k]:
                return False
    return a["package"] == b["package"] or bool(
        set(a["refs"]) & set(b["refs"]) or a["run"] and b["run"]
    )


def item(w, user, rid, scope="personal"):
    with w.transaction(readonly=True) as db:
        vis = Visible(w, db, user, scope)
        rows = vis.rows() if vis.team else vis.rows(" AND r.id=?", (rid,))
        for row in rows:
            card = _project(row, vis.team)
            if card["id"] == rid:
                break
        else:
            raise ValueError("삭제·변경되었거나 볼 수 없는 항목입니다")
        related = []
        for other in _neighbors(db, vis, row, card):
            candidate = _project(other, vis.team)
            if vis.team or _compatible(card, candidate):
                related.append(candidate)
                if len(related) == 20:
                    break
        excerpt = ""
        if not vis.team:
            excerpt = card["body"]
            if card["facts"].get("anchor"):
                # Show only the reviewed, pinned interval; never expand adjacent raw data.
                src = w.locations[row["path"]]
                lines = src.path.read_text(encoding="utf-8-sig").splitlines()
                if not src.current():
                    raise ValueError("원문이 변경되었습니다")
                excerpt = clean("\n".join(lines[card["line"] - 1 : card["end_line"]]))[:3600]
        edges = (
            [{"relation": "topic", "target": t} for t in sorted(topics(card["statement"]))]
            if vis.team
            else [{"relation": r, "target": t} for r, t in links(card)]
        )
        return {"item": card, "related": related, "excerpt": excerpt, "edges": edges}
