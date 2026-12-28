"""Deterministic paired evidence ranking. No fitted parameters or external state."""
import argparse
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

VERSION = "1.0"
LIMIT = 10
LEVELS = dict.fromkeys("WARN WARNING W".split(), 1)
LEVELS.update(dict.fromkeys("ERROR ERR E".split(), 2))
LEVELS.update(dict.fromkeys("CRITICAL CRIT FATAL PANIC ALERT EMERG F".split(), 3))
META = ("component", "thread", "object")
FIELDS = ("text", "component", "object", "thread", "file", "function")
RELATIONS = {"object": 3, "calls": 2, "emitted_at": 2, "thread": 1, "component": 1}


def tokens(value):
    return re.findall(r"[^\W_]+", value.casefold())


def severity(event):
    return LEVELS.get(event["level"].strip().upper(), 0)


def normalize(values):
    denom = max(values.values(), default=0) or 1
    return {key: value / denom for key, value in values.items()}


def bm25(query, docs):
    """Okapi BM25, positive IDF, binary query weights."""
    bags = {k: Counter(tokens(doc)) for k, doc in docs.items()}
    df = Counter(term for bag in bags.values() for term in bag)
    mean = sum(b.total() for b in bags.values()) / len(bags) or 1
    terms = sorted(set(tokens(query)))
    def score(b):
        length = 1.2 * (0.25 + 0.75 * b.total() / mean)
        return sum(math.log(1 + (len(bags) - df[t] + .5) / (df[t] + .5))
                   * 2.2 * b[t] / (b[t] + length) for t in terms if b[t])
    return normalize({key: score(b) for key, b in bags.items()})


def walk(graph, keys, relevance, anchors):
    total = sum(relevance.values())
    seed = {k: relevance[k] / total if total else 0. for k in keys}
    for a in anchors:
        seed[a] += 1 / len(anchors)
    seed = normalize_sum(seed)
    state = dict(seed)
    ordered = {k: sorted(graph[k]) or [k] for k in sorted(set(graph) | set(keys))}
    for _ in range(12):
        new = defaultdict(float, {k: .25 * v for k, v in seed.items()})
        for k, neighbors in ordered.items():
            inc = .75 * state.get(k, 0.) / len(neighbors)
            for n in neighbors:
                new[n] += inc
        state = new
    return {k: state[k] for k in keys}


def normalize_sum(values):
    total = sum(values.values())
    return {k: v / total for k, v in values.items()}


def ranked(rows):
    rows.sort(key=lambda x: (-x["score"], x["id"]))
    counts = Counter(x["score"] for x in rows)
    best = []
    for i, row in enumerate(rows, 1):
        if i == 1 or row["score"] != rows[i-2]["score"]:
            rank = i
        row.update(rank=rank, tie_count=counts[row["score"]])
        if rank == 1:
            best.append(row["id"])
    return rows, best


def aggregate(rows, targets):
    groups = defaultdict(list)
    for row in rows:
        for target in targets(row["id"]):
            groups[target].append(row)
    result = []
    for key, group in groups.items():
        value = max(r["score"] for r in group)
        result.append(dict(id=key, score=value, witnesses=sorted(
            r["id"] for r in group if r["score"] == value)))
    return ranked(result)[0][:LIMIT]


def adjudicate(run, stream, sites, links, symptom):
    stream.sort(key=lambda e: (e["seq"], e["id"]))
    events = {e["id"]: e for e in stream}
    answer = dict(run=run, symptom_ids=[], endpoint_matches=[], endpoint_rule=None)
    def empty(reason):
        return dict(events=[], sites=[], objects=[], activities=[], chain=[], chain_basis=None,
                    activity_objects=[], activity_sites=[], activity_leaders=[], activity_reference=[],
                    alert_count=0, activity_count=0, leader_ids=[],
                    abstain=[reason], next_inspection="Verify endpoint, ordering and diagnostic coverage.")
    raw = {k: e["text"] for k, e in events.items()}
    quality = bm25(symptom, raw)
    if not any(quality.values()):
        return dict(answer, off=empty("No symptom token matched."), on=empty("No symptom token matched."))
    exact = [k for k in events if symptom.strip().casefold() in raw[k].casefold()]
    pool = exact or [k for k in events if quality[k] == 1]
    end = max(events[k]["seq"] for k in pool)
    anchors = [k for k in pool if events[k]["seq"] == end]
    answer.update(symptom_ids=anchors, endpoint_matches=pool,
                  endpoint_rule="last substring" if exact else "last maximal BM25")
    keys = [k for k, e in events.items() if e["seq"] < end]
    if not keys:
        return dict(answer, off=empty("No prior observations."), on=empty("No prior observations."))
    active = set(keys + anchors)
    graph, emitted, adjacent = (defaultdict(set) for _ in range(3))
    def connect(a, b):
        graph[a].add(b)
        graph[b].add(a)
    for l in links:
        a, b, kind = l["source"], l["target"], l["kind"]
        if kind == "emitted_at" and a in active and b in sites:
            emitted[a].add(b)
        elif kind == "calls" and a in sites and b in sites:
            adjacent[a].add(b)
            adjacent[b].add(a)
        elif kind != "next" or a not in active or b not in active:
            continue
        connect(a, b)
    documents = {}
    for k in keys + anchors:
        e = events[k]
        for field in META:
            if e[field]:
                connect(k, json.dumps([field, e[field]]) + "\0meta")
        documents[k] = " ".join([e[f] for f in FIELDS] +
            [" ".join(sites[s][f] for f in ("package", "file", "function", "excerpt"))
             for s in sorted(emitted[k])])
    seq = {k: e["seq"] for k, e in events.items()}
    alerts = [k for k in keys if severity(events[k])]
    others = [k for k in keys if not severity(events[k])]

    def relations(a, b):
        shared = [f for f in META if events[a][f] and events[a][f] == events[b][f]]
        if emitted[a] & emitted[b]:
            shared.append("emitted_at")
        elif any(adjacent[s] & emitted[b] for s in emitted[a]):
            shared.append("calls")
        return shared

    def retrieve(candidates, targets, query):
        if not candidates:
            return {}
        lex = bm25(query, documents)
        pr = walk(graph, list(documents), lex, targets)
        lx, gr = [normalize({k: source[k] for k in candidates}) for source in (lex, pr)]
        index = {v: i for i, v in enumerate(sorted(set(seq[k] for k in active)))}
        stop = max(index[seq[t]] for t in targets)
        return {k: dict(bm25=lx[k], flat_walk=gr[k],
                        proximity=1 / math.log2(1 + stop - index[seq[k]]),
                        severity=severity(events[k]) / 3) for k in candidates}

    def support_for(k, downstream, targets):
        strongest, nearest = {}, {}
        for b in downstream:
            if seq[b] <= seq[k]:
                continue
            shared = relations(k, b)
            if not shared:
                continue
            value = sum(RELATIONS[r] for r in shared) / 7
            category = "linked_target" if b in targets else "linked_later_alert"
            key = (value, -seq[b])
            if category not in strongest or key > strongest[category]:
                strongest[category] = key
                nearest[category] = {}
            if strongest[category] == key:
                nearest[category][b] = shared
        return strongest, nearest

    def rank_candidates(candidates, features, targets, typed, downstream):
        targets = set(targets)
        rows = []
        for k in candidates:
            f = features[k].copy()
            witness = None
            if typed:
                support, witnesses = support_for(k, downstream, targets)
                if support:
                    witness = witnesses
                    for category, (strength, _) in support.items():
                        f[category] = strength
                    if severity(events[k]):
                        fields = {r for group in witnesses.values() for shared in group.values()
                                  for r in shared}
                        f["onset"] = .5 if not any(
                            seq[a] < seq[k] and fields.intersection(relations(a, k))
                            for a in alerts) else 0.
            rows.append(dict(id=k, score=round(sum(f.values()), 8),
                             features={key: round(value, 8) for key, value in f.items()},
                             emitted_at=sorted(emitted[k]), witness=witness))
        return ranked(rows)

    base = retrieve(alerts, anchors, symptom)
    for mode in ("off", "on"):
        typed = mode == "on"
        rows, leaders = rank_candidates(alerts, base, anchors, typed, alerts + anchors)
        # With no earlier alert the endpoint is the only available reference.
        refs = leaders or anchors
        # A trigger must be earlier than every tied reference.
        boundary = min(seq[t] for t in refs)
        prior = [k for k in others if seq[k] < boundary]
        activity_base = retrieve(prior, refs, " ".join(sorted({raw[k] for k in refs})))
        activities, first = rank_candidates(prior, activity_base, refs, typed, refs)
        locations = aggregate(rows, lambda k: emitted[k])
        objects = aggregate(rows, lambda k: [events[k]["object"]] if events[k]["object"] else [])
        abstain = ["Causation is not established by observational associations."]
        if not leaders:
            abstain.append("No earlier alert. Activities refer to the endpoint.")
        if len(anchors) > 1:
            abstain.append("Endpoint tie.")
        if len(leaders) > 1:
            abstain.append("Alert tie.")
        if leaders and not all(emitted[k] for k in leaders):
            abstain.append("Missing leading source mapping.")
        if leaders and not all(events[k]["object"] for k in leaders):
            abstain.append("Leading alert object missing.")
        if leaders and any(len(emitted[k]) > 1 for k in leaders):
            abstain.append("Multiple possible leading source mappings.")
        if len(first) != 1:
            abstain.append("Activity tie or no earlier activity.")
        chain = []
        if len(anchors) == len(leaders) == 1:
            if not typed or relations(leaders[0], anchors[0]):
                chain = [leaders[0], anchors[0]]
                if len(first) == 1 and (not typed or relations(first[0], leaders[0])):
                    chain.insert(0, first[0])
        if not chain:
            abstain.append("No unique supported sequence.")
        elif len(chain) == 2:
            abstain.append("No unique supported preceding activity.")
        inspect = ("Inspect the leading alerts' emission conditions and direct callers. "
                   if leaders else "Inspect the endpoint condition and its direct callers. ")
        inspect += ("Trace the object or thread through the earlier activity. "
                    "Reject the link if the condition was absent or the executions were independent."
                    if first else "Collect earlier activity with object and thread identifiers.")
        activity_objects = aggregate(activities, lambda k: [events[k]["object"]] if events[k]["object"] else [])
        activity_sites = aggregate(activities, lambda k: emitted[k])
        answer[mode] = dict(events=rows[:LIMIT], sites=locations, objects=objects,
                            activities=activities[:LIMIT], activity_objects=activity_objects,
                            activity_sites=activity_sites, activity_leaders=first, activity_reference=refs,
                            alert_count=len(rows), activity_count=len(activities),
                            leader_ids=leaders, chain=chain, abstain=abstain,
                            chain_basis="typed association" if typed else "sequence only",
                            next_inspection=inspect)
    return answer


def analyze(data):
    events, sites = data["events"], data["sites"]
    ids = [x["id"] for x in events + sites]
    if any("\0" in k for k in ids):
        raise ValueError("Node IDs cannot contain NUL.")
    if len(ids) != len(set(ids)):
        raise ValueError("Node IDs must be globally unique.")
    by_run = defaultdict(list)
    for e in events:
        by_run[e["run"]].append(e)
    index = {s["id"]: s for s in sites}
    return dict(method_version=VERSION, display_limit=LIMIT,
                runs=[adjudicate(r, by_run[r], index, data["links"], data["symptom"])
                      for r in sorted(by_run)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    buf = args.input.read_bytes()
    output = analyze(json.loads(buf))
    output["input_sha256"] = hashlib.sha256(buf).hexdigest()
    args.out.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n")
