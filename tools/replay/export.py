"""Diagnostic boundary for the synthetic loopback harness. No inference or case selection."""

import argparse
import base64
import collections
import csv
import hashlib
import json
from pathlib import Path
import re
import secrets

# This mask is a confidentiality control, never part of scoring. Hide media words in
# identifiers, plugin enumeration and message bodies alike. Do not mask the source tree.
MEDIA = re.compile(
    r"(?i)[\w./+-]*(?:audio|video|image|subtit|subparse|subpic|vtt|caption|ttml|teletext|closedcaption|(?<![a-z])text(?![a-z])|\b(?:ass|srt|smi|ssa)\b)[\w./+-]*"
)
DUMP = re.compile(
    r"(?i)\b(?:[0-9a-f]{2}[ :]){5}|^\s*#|[\n\r]|\b(?:data|codec_data|streamheader)=\(buffer\)"
)
URL = re.compile(r"https?://[^\s\x22\x27,;<>\\)]+")
PTR = re.compile(r"0x[\da-fA-F]{6,}|\b[\da-fA-F]{16,}\b")
NAMES = re.compile(r"\b[\w-]*[a-f\d]{20,}[\w./-]*")


def read(p):
    return json.loads(p.read_text())


def write(p, d):
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n")


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def table(path, header, rows):
    with path.open("w") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


class Mask:
    def __init__(self):
        self.ids = collections.defaultdict(dict)
        self.dynamic = None

    def tag(self, kind, value):
        if not value:
            return ""
        m = self.ids[kind]
        return m.setdefault(value, kind + str(len(m) + 1))

    def hide(self, s):
        if DUMP.search(s):
            return "[omitted]"
        s = URL.sub(lambda m: self.tag("R", "/" + m[0].split("/", 3)[-1].split("?")[0]), s)
        if self.dynamic:
            s = self.dynamic.sub(lambda m: self.tag("O", m[0]), s)
        s = NAMES.sub(lambda m: self.tag("D", m[0]), s)
        s = PTR.sub(lambda m: self.tag("P", m[0]), s)
        return MEDIA.sub("[redacted]", s).replace("\t", " ")[:512]


def locus(file, fn, line, by_name):
    # A host path sharing the same basename or symbol is insufficient.
    candidates = [
        f
        for f in by_name.get(fn, ())
        if ("/" + file).endswith("/" + f["file"]) and f["start"] <= line <= f["end"]
    ]
    return candidates[0] if len(candidates) == 1 else None


def export(root, index, record, out):
    meta = read(record / "record.json")
    if meta["raw_sha256"] != digest(record / "raw.tsv") or meta["status"] != "error":
        raise ValueError("expected unmodified failure capture")
    mask = Mask()
    out.mkdir(mode=0o700)
    transport = [[mask.tag("R", r["path"]), r["status"], r["size"]] for r in meta["requests"]]
    table(out / "transport.tsv", ["resource", "status", "response_bytes"], transport)
    graph = read(index)
    by_name = collections.defaultdict(list)
    contents = {}
    for u in graph["units"]:
        p = root / u["file"]
        if digest(p) != u["hash"]:
            raise ValueError("wrong source")
        contents[u["file"]] = p.read_text(errors="replace").splitlines()
    sites = []
    for fid, f in graph["functions"].items():
        by_name[f["name"]].append(f)
        row = contents[f["file"]][f["definition"] - 1]
        sites.append(
            dict(
                id="S" + fid,
                package=f["package"],
                file=mask.hide(f["file"]),
                line=f["definition"],
                function=mask.hide(f["name"]),
                excerpt=mask.hide(row.strip()),
            )
        )
    links = [
        dict(source="S" + r["source"], target="S" + r["target"], kind="calls")
        for r in graph["edges"]
        if r["kind"] == "call"
    ]
    events = []
    rows = collections.deque(maxlen=3000)
    count = 0

    def decode(t):
        return base64.b64decode(t, validate=True).decode(errors="replace")

    with (record / "raw.tsv").open() as handle:
        for row in handle:
            if row.startswith("E\t"):
                count += 1
                fields = row.rstrip("\n").split("\t")
                if int(fields[1]) != count:
                    raise ValueError("sequence gap")
                rows.append(fields)
    names = {decode(r[9]) for r in rows}
    dynamic = sorted(
        (s for s in names if re.search(r"\d", s) and len(s) >= 4), key=lambda x: (-len(x), x)
    )
    if dynamic:
        mask.dynamic = re.compile("|".join(map(re.escape, dynamic)))
    for _, seq, time, thread, level, component, file, line, fn, obj, msg in rows:
        hit = locus(file, fn, int(line), by_name)
        k = "E" + seq
        events.append(
            dict(
                id=k,
                run="r01",
                seq=int(seq),
                time_ns=int(time),
                thread=mask.tag("T", thread),
                level=level.strip(),
                component=mask.hide(component),
                object=mask.tag("O", decode(obj)),
                file=mask.hide(hit["file"] if hit else file),
                line=int(line),
                function=mask.hide(fn),
                text=mask.hide(decode(msg)),
            )
        )
        if hit:
            links.append(dict(source=k, target="S" + hit["id"], kind="emitted_at"))
    symptom = mask.hide(meta["error"])
    # Bus endpoint is the captured END record. The harness did not timestamp it.
    events.append(
        dict(
            id="END",
            run="r01",
            seq=count + 1,
            time_ns=0,
            thread="",
            level="ERROR",
            component="bus",
            object=mask.tag("O", meta["element"]),
            file="",
            line=0,
            function="",
            text=symptom,
        )
    )
    links.extend(dict(source=a["id"], target=b["id"], kind="next") for a, b in zip(events, events[1:]))
    bundle = dict(events=events, sites=sites, links=links, symptom=symptom)
    write(out / "INPUT.json", bundle)
    (out / "symptom.txt").write_text(symptom + "\n")
    for field in ["events", "sites", "links"]:
        values = bundle[field]
        table(out / (field + ".tsv"), list(values[0]), [r.values() for r in values])
    print(
        "captured",
        count,
        "retained",
        len(events) - 1,
        "plus END",
        collections.Counter(r["kind"] for r in links),
    )


COMMON = ("events.tsv", "transport.tsv", "symptom.txt", "sites.tsv", "links.tsv")


def assign(folder, left, right, sealed):
    result = read(folder / "OUTPUT.json")
    if digest(folder / "INPUT.json") != result["input_sha256"]:
        raise ValueError("wrong input")
    modes = ["on", "off"]
    secrets.SystemRandom().shuffle(modes)
    for side, path in zip(modes, [left, right]):
        path.mkdir(mode=0o700)
        for name in COMMON:
            (path / name).write_bytes((folder / name).read_bytes())
        arm = result["runs"][0][side]
        write(
            path / "ranking.json",
            {k: arm[k] for k in ["events", "activities", "chain", "abstain", "next_inspection"]},
        )
    write(
        sealed,
        dict(
            input=result["input_sha256"],
            output=digest(folder / "OUTPUT.json"),
            assignment={p.name: s for p, s in zip([left, right], modes)},
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    cmd = parser.add_subparsers(required=True)
    for name, func in [("export", export), ("assign", assign)]:
        sub = cmd.add_parser(name)
        sub.set_defaults(func=func)
        for field in func.__code__.co_varnames[: func.__code__.co_argcount]:
            sub.add_argument(field, type=Path)
    args = vars(parser.parse_args())
    args.pop("func")(**args)
