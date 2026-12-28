"""합성 파일로 확인하는 패키지 명세, 코드 수집 범위 및 증분 회귀 검사."""

from __future__ import annotations

import builtins
import io
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tvkb.db import Workspace
from tvkb.workspace import config, init, save

# These names identify synthetic fixtures only. No product source is copied.
TARGETS = ("gstreamer", "gst-plugins-tizen", "power-manager")
FILES_PER_PACKAGE = 10
LINES_PER_FILE = 1000


def generate(root, count):
    packages = []
    profiles = []
    for n in range(count):
        name = TARGETS[n] if n < len(TARGETS) else f"component-{n:04}"
        package = root / name
        package.mkdir()
        dependencies = [] if n == 0 else [packages[n - 1]["name"]]
        packages.append({"name": name, "version": "synthetic", "depends": dependencies})
        for j in range(FILES_PER_PACKAGE):
            # Each generated .c has exactly 1,000 lines, including one symbol.
            code = (
                f"void unit_{n}_{j}_resume(void) {{\n" + "    (void)0;\n" * (LINES_PER_FILE - 2) + "}\n"
            )
            (package / f"unit{j}.c").write_bytes(code.encode())
        if n < len(TARGETS):
            source = {
                "id": f"src-{n}",
                "root": name,
                "include": ["unit0.c"],
                "windows": {"unit0.c": [[1, 8]]},
            }
            profiles.append({"name": name, "version": "synthetic", "sources": [source]})
    save(root / "inventory.json", packages)
    save(root / "profile.json", {"inventory": "inventory.json", "packages": profiles[:2]})
    return profiles[2]


def verify(condition, message):
    if not condition:
        raise AssertionError(message)


def measure(work, count, expected_names):
    # Observe normal Python file opens, including pathlib. The workspace and
    # inventory are deliberately not counted as project C files.
    opened = []
    expected = sorted(work.home.parent / name / "unit0.c" for name in expected_names)

    def trace(original):
        def watched(path, *args, **kwargs):
            if not isinstance(path, int) and Path(path).suffix == ".c":
                opened.append(Path(path))
            return original(path, *args, **kwargs)

        return watched

    with patch.object(io, "open", trace(io.open)), patch.object(builtins, "open", trace(builtins.open)):
        start = perf_counter()
        result = work.scan()
        elapsed = perf_counter() - start
    verify(sorted(opened) == expected, f"예상 밖 C 파일 열기 {opened}")
    verify(result["errors"] == 0 and result["code_lines"] == 8 * len(expected), str(result))
    with work.transaction() as db:
        verify(db.execute("SELECT COUNT(*) FROM inventory").fetchone()[0] == count, "명세 누락")
        symbols = {
            row["package"]: json.loads(row["payload"])["facts"]["symbol"]
            for row in db.execute("SELECT package, payload FROM records WHERE kind='code'")
        }
    size = len(work.spec["packages"])
    verify(set(symbols) == set(TARGETS[:size]), str(symbols))
    return dict(scan_ms=round(elapsed * 1000, 2), source_opens=len(opened), **result), symbols


def run(count=1000):
    if count < 3:
        raise ValueError("3개 이상의 패키지가 필요합니다")
    with TemporaryDirectory(prefix="tvkb-scale-") as folder:
        root = Path(folder).resolve()
        third = generate(root, count)
        home = root / "state"
        init(home, config(root / "profile.json"))
        work = Workspace(home)
        initial, before = measure(work, count, TARGETS[:2])
        verify(before == {TARGETS[0]: "unit_0_0_resume", TARGETS[1]: "unit_1_0_resume"}, str(before))
        idle, unchanged = measure(work, count, [])
        verify(before == unchanged and idle["unchanged"] == 2, "무변경 재처리")
        # An edit outside the allow-list must not create any new record.
        for name in (TARGETS[1], TARGETS[2]):
            file = root / name / "unit0.c"
            file.write_bytes(file.read_bytes().replace(b"_resume", b"_suspend"))
        edited, after = measure(work, count, [TARGETS[1]])
        verify(edited["changed"] == 1 and after[TARGETS[1]] == "unit_1_0_suspend", str(after))
        # A new package uses the same collector and the same configuration shape.
        spec = json.loads((root / "profile.json").read_text())
        spec["packages"].append(third)
        save(root / "profile.json", spec)
        save(home / "config.json", config(root / "profile.json"))
        expanded, final = measure(work, count, [TARGETS[2]])
        verify(expanded["added"] == 1 and final[TARGETS[2]] == "unit_2_0_suspend", str(final))
        files = count * FILES_PER_PACKAGE
        return {
            "synthetic": True,
            "packages": count,
            "c_files": files,
            "lines": files * LINES_PER_FILE,
            "initial": initial,
            "idle": idle,
            "edited": edited,
            "expanded": expanded,
        }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
