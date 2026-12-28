"""Separate, post-comparison drill-down. Does not change the rankings or read the fixture."""

from collections import defaultdict
from pathlib import Path
import argparse
import csv
import re
from .export import read, digest
from tvkb.db import Workspace
from tvkb.query import state
from tvkb.workspace import init, save


def follow(data, result, transport):
    if len(result["runs"]) != 1:
        raise ValueError("one run per investigation")
    run = result["runs"][0]
    unique = run["off"]["leader_ids"]
    if len(unique) != 1 or unique != run["on"]["leader_ids"]:
        return {"status": "ambiguous-alert", "paths": []}
    events = {e["id"]: e for e in data["events"] if e["run"] == run["run"]}
    alarm = events[unique[0]]
    emits = defaultdict(set)
    calls = defaultdict(set)
    for l in data["links"]:
        if l["kind"] == "emitted_at":
            emits[l["source"]].add(l["target"])
        if l["kind"] == "calls":
            calls[l["source"]].add(l["target"])

    def location(e):
        mapped = emits[e["id"]]
        return next(iter(mapped)) if len(mapped) == 1 else None

    site = location(alarm)
    out = dict(status="no-unique-path", alert=alarm["id"], site=site, paths=[])
    if not site:
        return out
    # Consider all earlier records emitted by the same compiled function, not the top k.
    earlier = [
        e
        for e in events.values()
        if e["seq"] < alarm["seq"] and e["object"] and e["thread"] == alarm["thread"] and e["thread"]
    ]
    anchors = [e for e in earlier if location(e) == site]
    # Find the same caller logging the same object, address and resource before and after the anchor.
    pairs = defaultdict(list)
    for e in earlier:
        src = location(e)
        if site not in calls[src]:
            continue
        ptr = set(re.findall(r"\bP\d+\b", e["text"]))
        uris = set(re.findall(r"\bR\d+\b", e["text"]))
        if len(ptr) == len(uris) == 1:
            k = (e["object"], src, e["line"], ptr.pop(), uris.pop())
            pairs[k].append(e)
    for (obj, src, line, ptr, resource), rows in pairs.items():
        responses = [r for r in transport if r["resource"] == resource]
        if len(responses) != 1:
            continue
        rows.sort(key=lambda e: e["seq"])
        for a, b in zip(rows, rows[1:]):
            for x in anchors:
                if not (x["object"] == obj and a["seq"] < x["seq"] < b["seq"]):
                    continue
                out["paths"].append(
                    dict(
                        caller=src,
                        line=line,
                        thread=a["thread"],
                        object=obj,
                        address=ptr,
                        resource=resource,
                        response=responses[0],
                        events=[a["id"], x["id"], b["id"], alarm["id"]],
                    )
                )
    if len(out["paths"]) == 1:
        out["status"] = "candidate"
    return out


def investigate(folder):
    result = read(folder / "OUTPUT.json")
    source = digest(folder / "INPUT.json")
    if source != result["input_sha256"]:
        raise ValueError("wrong output for input")
    with (folder / "transport.tsv").open() as f:
        summary = follow(read(folder / "INPUT.json"), result, list(csv.DictReader(f, delimiter="\t")))
    summary.update(
        source=source,
        transport=digest(folder / "transport.tsv"),
        ranking=digest(folder / "OUTPUT.json"),
    )
    return summary


def stage(folder, root, package):
    """Trusted local lab only. Keep the paired analysis offline, project a private observation afterward."""
    summary = investigate(folder)
    data = read(folder / "INPUT.json")
    sites = {s["id"]: s for s in data["sites"]}
    events = {e["id"]: e for e in data["events"]}
    if package not in {s["package"] for s in sites.values()}:
        raise ValueError("unknown package")
    if summary.get("site") and sites[summary["site"]]["package"] != package:
        raise ValueError("different package")
    base = root.resolve()
    home = base / "home"
    source = base / "observations"
    contract = dict(
        mode="local",
        rules=[],
        packages=[
            dict(
                name=package,
                sources=[dict(id="observations", owner="me", root=str(source), include=["*.json"])],
            )
        ],
    )
    if not (home / "config.json").exists():
        init(home, contract)
    if read(home / "config.json") != contract:
        raise ValueError("dedicated workspace required")
    path = summary["paths"][0] if summary["status"] == "candidate" else None
    keys = path["events"] if path else [summary["alert"]] if summary.get("alert") else []
    fragment = summary["source"][:16]
    body = ["같은 실행의 정적 연결 후보. 원인과 실제 호출 스택은 미확인.", summary["status"]]
    if path:
        r = path["response"]
        body.append(f"{path['resource']} HTTP {r['status']} / {r['response_bytes']} bytes")
    for k in keys:
        e = events[k]
        body.append(f"{k} {e['object']} {e['file']}:{e['line']} {e['text']}")
    body.extend([summary["source"], summary["transport"], summary["ranking"]])
    record = dict(kind="log", title=data["symptom"], body="\n".join(body), run=fragment)
    save(source / (fragment + ".json"), record)
    w = Workspace(home)
    w.scan()
    return dict(
        status=summary["status"],
        event_ids=keys,
        personal=state(w)["total"],
        team=state(w, scope="team")["total"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--private", type=Path)
    parser.add_argument("--package")
    args = parser.parse_args()
    if args.private and not args.package:
        parser.error("--package required with --private")
    print(stage(args.folder, args.private, args.package) if args.private else investigate(args.folder))
