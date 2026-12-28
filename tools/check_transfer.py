"""Public static evidence plus *synthetic* instrument readings, in a disposable workspace."""

import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tvkb.__main__ import initialize
from tvkb.db import Workspace
from tvkb.query import state
from tvkb.workspace import save


def check(root):
    with TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        home = base / "isolated"
        initialize(home, "public", root)
        w = Workspace(home)
        paths = []
        for i, p in enumerate(w.spec["packages"]):
            source = base / p["name"]
            source.mkdir()
            paths.append(source / "run.json")
            p["sources"].append(
                {"id": f"lab{i}", "owner": "me", "root": str(source), "include": ["run.json"]}
            )
        save(w.conf, w.spec)
        facts = {
            "kind": "log",
            "build": "LAB",
            "run": "R7",
            "session": "B",
            "process": "p42",
            "generation": "gen-4",
            "plugin": "audiotp",
            "title": "합성 계측 · 제품 실행 미확인",
        }

        def lookup(outcome):
            save(paths[0], dict(facts, event="pool_lookup", version="1.24.11-40", result=outcome))

        def probe(size, generation="gen-4"):
            values = dict(
                facts,
                event="queue_probe",
                version="1.24.11-69",
                phase="before_first_segment",
                queue=size,
                generation=generation,
            )
            save(paths[1], values)

        def verify(expected, n):
            counts = w.scan()
            if counts["errors"] or counts["changed"] != n:
                raise AssertionError(counts)
            view = state(w, q="요소 풀 @LAB/R7")
            answer = view["answer"]
            if not answer or expected not in answer["decision"]:
                raise AssertionError(answer)
            if len(answer["sources"]) != (14 if "보류" in expected else 16):
                raise AssertionError("근거 수가 예상과 다릅니다")
            print("합성 관측 ·", answer["decision"])

        lookup("hit")
        probe(3)
        verify("이전 세션 마지막 PTS", 0)
        probe(0)
        verify("첫 비정상 샘플", 1)
        lookup("miss")
        verify("풀 재사용 가설을 제외", 1)
        probe(7)
        verify("신규 객체", 1)
        probe(7, "gen-5")
        verify("보류", 1)
        paths[1].unlink()
        counts = w.scan()
        if counts["removed"] != 1 or "보류" not in state(w, q="요소 풀 @LAB/R7")["answer"]["decision"]:
            raise AssertionError("누락된 관측을 재사용했습니다")
        print("합성 관측 · 근거 삭제 후 제안 보류")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    check(parser.parse_args().root)
