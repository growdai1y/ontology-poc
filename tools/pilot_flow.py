"""합성 입력을 격리된 임시 작업공간에서만 재생한다. 승인 단계는 테스트 전용이다."""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.seed_discover import discover
from tvkb.db import Workspace
from tvkb.query import item, state
from tvkb.workspace import init, register, save


def require(ok, message):
    if not ok:
        raise ValueError(message)


def replay(data):
    require(data.get("synthetic") is True, "합성 입력 전용")
    name, stem = data["package"], data["stem"]
    for part in (name, stem):
        require(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{1,79}", part), "잘못된 식별자")
    with TemporaryDirectory(prefix="pilot-") as folder:
        root = Path(folder)
        home, tree, feed = root / "private", root / "tree", root / "activities"
        init(home, {"packages": [{"name": name}]})
        register(home, "dev-b")
        work = Workspace(home)
        work.scan()
        empty = state(work)["total"]
        require(empty == 0, "빈 작업공간 필요")

        src = tree / name
        src.mkdir(parents=True)
        save(tree / "inventory.json", {"packages": [{"name": name, "version": "sim.1"}]})
        (src / "package.spec").write_text(
            f"Name: {name}\nVersion: sim.1\nRelease: 1\n", encoding="utf-8"
        )
        (src / (stem + ".c")).write_text(data["code"], encoding="utf-8")
        (src / "unrelated.c").write_text("int unrelated;\n", encoding="utf-8")
        plan, report = discover(tree, [name], [stem], [data["symbol"]])
        plan["packages"][0]["sources"].append(
            {"id": "activity", "root": str(feed), "include": ["*.json"]}
        )
        save(home / "config.json", plan)

        def update(key, value):
            save(feed / (key + ".json"), value)
            counts = work.scan()
            require(not counts["errors"], "수집 오류")
            return {
                "added": counts["added"],
                "changed": counts["changed"],
                "total": state(work)["total"],
            }

        def team():
            return state(work, "dev-b", q=data["topic"], scope="team")

        seed = update("history", data["history"])
        cards = state(work)["items"]
        seed["kinds"] = dict(sorted(Counter(c["kind"] for c in cards).items()))
        code = next(
            (c for c in cards if c["kind"] == "code" and c["facts"]["symbol"] == data["symbol"]), None
        )
        require(code, "심벌과 일치하는 코드 경계를 찾지 못함")
        related = item(work, "me", code["id"])["related"]
        change = next((c for c in related if c["kind"] == "change"), None)
        require(change, "심벌과 연결된 기존 변경을 찾지 못함")
        old = state(work, q=change["facts"]["issue"])["answer"]
        require(old, "과거 해결 기록을 찾지 못함")
        seed.update(
            symbol=code["facts"]["symbol"], previous_change=change["body"], prior_advice=old["decision"]
        )
        incident, trial, experiment = (data[k] for k in ("incident", "trial", "experiment"))
        steps = {k: update(k, data[k]) for k in ("incident", "trial", "experiment")}
        current = state(work, q=incident["issue"])
        records = {c["kind"]: c for c in current["items"]}
        links = item(work, "me", records["log"]["id"])["related"]
        require(
            {code["id"], change["id"]} <= {r["id"] for r in links}, "새 장애와 과거 기록의 심벌 불일치"
        )
        require(
            records["change"]["facts"]["change"] == experiment["change"] == trial["change"],
            "시험 변경 불일치",
        )
        require(
            current["answer"] and current["answer"]["decision"] == experiment["next"], "A의 제안 없음"
        )
        work.add(
            "dev-b",
            {"package": name, "kind": "issue", "title": data["question"], "body": data["question"]},
        )
        before = team()
        require(
            not before["total"]
            and not before["answer"]
            and not state(work, "dev-b", q=incident["issue"])["total"],
            "공유 전 노출",
        )
        # Replay two owner approvals in this throwaway test workspace only.
        visible = [before["total"]]
        for kind, label, field in (("log", "관측", "body"), ("test", "다음", "next")):
            row = records[kind]
            value = row["body"] if field == "body" else row["facts"][field]
            text = f"{data['topic']} 조건={row['facts']['condition']} | {label}={value}"
            work.grant("me", row["id"], row["version"], text)
            shared = team()
            visible.append(shared["total"])
            if kind == "log":
                require(not shared["answer"], "단일 근거 합성")
        answer = shared["answer"]
        require(
            visible == [0, 1, 2]
            and answer
            and answer["decision"] == experiment["next"]
            and len(set(answer["sources"])) == 2,
            "승인 제안 불일치",
        )
        require(
            all(not ({"body", "path", "facts", "title"} & r.keys()) for r in shared["items"]),
            "원문 노출",
        )
        corrected = update("incident", dict(incident, body=data["correction"]))
        after = team()
        require(after["total"] == 1 and not after["answer"], "정정된 관측이 합성에 잔존")
        discovery = report["packages"][0]
        return {
            "synthetic": True,
            "approvals": "임시 작업공간에서만 승인 재생",
            "package": name,
            "empty": empty,
            "discovery": {
                k: discovery[k] for k in ("code_files", "opened_code", "not_opened_code", "code_lines")
            },
            "seed": seed,
            "updates": steps,
            "a": {
                "linked_symbol": records["log"]["facts"]["symbol"],
                "observation": records["log"]["body"],
                "change": records["change"]["body"],
                "test": records["test"]["body"],
                "next": current["answer"]["decision"],
            },
            "b": {
                "question": data["question"],
                "query": data["topic"],
                "visible": visible,
                "decision": answer["decision"],
                "reason": answer["reason"],
                "steps": answer["steps"],
                "sources": len(answer["sources"]),
            },
            "correction": {
                **corrected,
                "reason": data["correction"],
                "visible": after["total"],
                "answer": after["answer"],
            },
        }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path)
    args = cli.parse_args()
    print(
        json.dumps(
            replay(json.loads(args.input.read_text(encoding="utf-8"))), ensure_ascii=False, indent=2
        )
    )
