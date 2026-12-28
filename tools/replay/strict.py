"""Second, stricter redaction. Preserve generic operation words and measured values only."""

import argparse
from pathlib import Path
import re
import shutil
from tools.replay.export import Mask, read, write, table

VOCAB = set(
    """a an and are as at after before by can cannot could did does do done end ending
about add adding added allocate available begin beginning buffer buffers byte bytes called
cancel cancelled change changed check checking code complete completed completion current
data determine download downloading downloaded empty enough eos error event failed failure
false fatal file final finish finished finishing first flow for format fragment from get got
handle handling has have header id in input invalid is last length level limit load loading
max message min more needs new next no none not null object of offset ok on only out output
pending post posted posting processing pulled push pushed queue read ready received remaining
request response result return returning retry running segment sent size start started starting
state status stop stopped stopping stream success successful the this time timeout to total
transfer true type unknown valid value wait waiting warning with without write written
at_eos uri ms ns s kb mb""".split()
)
WORD = re.compile(r"\w+")


def sanitize(data):
    ids = Mask()

    def word(m):
        v = m[0]
        if v.isdecimal() or re.fullmatch("[OPDR][0-9]+", v) or v.lower() in VOCAB:
            return v
        return ids.tag("W", v)

    files = {s["file"] for s in data["sites"]}
    for e in data["events"]:
        e["component"] = ids.tag("C", e["component"]) if e["component"] != "[redacted]" else ""
        if e["file"] not in files:
            e["file"] = ids.tag("U", e["file"])
        e["function"] = ids.tag("F", e["function"])
        e["text"] = WORD.sub(word, e["text"])
    for s in data["sites"]:
        s["function"] = ids.tag("F", s["function"])
        s["excerpt"] = ""
    if data["symptom"] != data["events"][-1]["text"]:
        raise ValueError("bus symptom outside approved generic vocabulary")
    return data


def strict(source, target):
    data = sanitize(read(source / "INPUT.json"))
    target.mkdir(mode=0o700)
    for name in ["transport.tsv", "links.tsv", "symptom.txt"]:
        shutil.copyfile(source / name, target / name)
    for key in ("events", "sites"):
        values = data[key]
        table(target / (key + ".tsv"), list(values[0]), [r.values() for r in values])
    write(target / "INPUT.json", data)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("target", type=Path)
    a = p.parse_args()
    strict(a.source, a.target)
