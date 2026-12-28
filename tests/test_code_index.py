"""Demonstrate a Linux power controller independently of multimedia packages."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import code_index
from tvkb.codegraph import compiler, connect, sha


POWER = """void arm_wake(void (*handler)(void));
void wake_irq(void);
int main(void) {
    arm_wake(wake_irq);
    return 0;
}
"""
BOARD = r"""int puts(const char *);
int printf(const char *, ...);
static void pm_log(int line, const char *name, const char *fmt, int id) {
    printf("%d|%s|", line, name);
    printf(fmt, id);
    printf("\n");
}
static void open_gate(void) {
    pm_log(__LINE__, __func__, "gate opened id=%d", 7);
    puts("wake acknowledged");
}
void other_irq(void) { puts("wake acknowledged"); }
void wake_irq(void) { open_gate(); }
void arm_wake(void (*handler)(void)) { handler(); }
"""


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    return path


def fixture(root, real):
    """Build only this hardcoded fixture. The importer never runs a compiler or binary."""
    root.mkdir(mode=0o700)
    image = root / "wake"
    log = root / "events.jsonl"
    base = {"build": "linux-debug-1", "run": "wake-7"}
    units = []
    objects = []
    for package, name, code in [("power", "power.c", POWER), ("board", "board.c", BOARD)]:
        source = root / name
        source.write_text(code, encoding="utf-8")
        product = source.with_suffix(".ast")
        if real:
            obj = source.with_suffix(".o")
            args = ["clang-19", "-std=c11", "-O0", str(source)]
            subprocess.run([*args, "-emit-ast", "-o", str(product)], check=True, timeout=30)
            subprocess.run([*args, "-c", "-o", str(obj)], check=True, timeout=30)
            objects.append(str(obj))
        else:
            product.write_bytes(b"mock")
        units.append(
            dict(
                package=package,
                file=name,
                source=name,
                source_sha256=sha(source),
                ast=product.name,
                ast_sha256=sha(product),
                build=base["build"],
            )
        )
    if real:
        subprocess.run(["clang-19", *objects, "-o", str(image)], check=True, timeout=30)
        output = subprocess.check_output([str(image)], text=True, timeout=10).splitlines()
    else:
        image.write_bytes(b"mock")
        output = ["9|open_gate|gate opened id=7", "wake acknowledged"]
    base["image_sha256"] = sha(image)
    line, function, msg = output[0].split("|")
    events = [
        dict(base, seq=1, package="board", file="board.c", line=int(line), function=function, msg=msg),
        dict(base, seq=2, package="board", msg=output[1]),
    ]
    log.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    manifest = dict(
        base,
        image=image.name,
        packages={"power": "1", "board": "1"},
        units=units,
        log=log.name,
        log_sha256=sha(log),
        rules={
            "loggers": {"pm_log": 2, "puts": 0},
            "callbacks": {"arm_wake": 0},
            "fields": {"text": "msg"},
        },
        symbols=[{"name": "open_gate", "package": "board", "depth": 3}],
    )
    return save(root / "input.json", manifest)


class IndexTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "lab"
        self.file = fixture(self.root, real=False)
        self.spec = json.loads(self.file.read_text())

    def test_conflicting_run_scope_is_rejected_before_ast_access(self):
        log = self.root / "events.jsonl"
        events = [json.loads(s) for s in log.read_text().splitlines()]
        with patch.object(code_index, "read_unit") as read:
            for k, bad in (
                ("seq", 3),
                ("package", "other"),
                ("run", "another"),
                ("build", "newer"),
                ("image_sha256", "0" * 64),
            ):
                log.write_text(json.dumps(events[0]) + "\n" + json.dumps({**events[1], k: bad}) + "\n")
                self.spec["log_sha256"] = sha(log)
                with self.subTest(key=k), self.assertRaises(ValueError):
                    code_index.index(save(self.file, self.spec))
            read.assert_not_called()

    def test_source_ast_image_and_log_pins_before_import(self):
        with patch.object(code_index, "read_unit") as read:
            for name in ("power.c", "power.ast", "wake", "events.jsonl"):
                p = self.root / name
                original = p.read_bytes()
                p.write_bytes(b"changed")
                with self.subTest(name=name), self.assertRaises(ValueError):
                    code_index.index(self.file)
                p.write_bytes(original)
            read.assert_not_called()

    def test_no_parent_paths_negative_indexes_or_duplicate_fields(self):
        with patch.object(code_index, "read_unit") as read:
            for field, value in (("loggers", {"puts": -1}), ("fields", {"text": "run"})):
                spec = dict(self.spec, rules={**self.spec["rules"], field: value})
                with self.assertRaises(ValueError):
                    code_index.index(save(self.file, spec))
            self.spec["units"][0]["source"] = "../lab/power.c"
            with self.assertRaises(ValueError):
                code_index.index(save(self.file, self.spec))
            read.assert_not_called()

    def test_identical_template_in_wrong_package_is_not_a_match(self):
        def selected(spec, rules):
            package = spec["package"]
            fn = dict(
                name="open_gate",
                package=package,
                file=spec["file"],
                calls=[],
                usr=package,
                id=package,
                sites=[dict(logger="puts", start=1, end=1, template="wake acknowledged")]
                if package == "power"
                else [],
            )
            return {"functions": [fn]}

        with patch.object(code_index, "read_unit", side_effect=selected):
            result = code_index.index(self.file)
        self.assertEqual(result["events"][1]["input_package"], "board")
        self.assertEqual(result["events"][1]["status"], "unresolved")
        self.assertEqual(result["events"][1]["snippet"], [])
        self.assertEqual(result["symbols"][0]["function_id"], "board")

    def test_external_and_query_ambiguity_do_not_propagate(self):
        functions = [
            dict(name="switch_on", usr="c:@F@switch_on", package="board", file=name, calls=[], id=name)
            for name in ("a.c", "b.c")
        ]
        caller = dict(
            name="main",
            usr="c:@F@main",
            package="power",
            file="main.c",
            id="main",
            calls=[dict(name="switch_on", usr="c:@F@switch_on", line=1, kind="call")],
        )
        graph = connect([{"functions": [*functions, caller]}])
        self.assertFalse(graph[1])
        self.assertEqual(graph[2][0]["name"], "switch_on")
        query = {"name": "switch_on", "package": "board"}
        result = code_index.impact(query, graph, self.spec["packages"])
        self.assertEqual((result["status"], result["affected"]), ("ambiguous", []))
        chosen = code_index.impact(dict(query, file="a.c"), graph, self.spec["packages"])
        self.assertEqual(chosen["function_id"], "a.c")

    @unittest.skipUnless(shutil.which("clang-19"), "Optional Clang 19 fixture")
    def test_power_executable_to_actual_build_index(self):
        try:
            ci = compiler()
        except ImportError:
            self.skipTest("Optional Python Clang binding")
        try:
            ci.Index.create()
        except ci.LibclangError:
            self.skipTest("Optional libclang 19 runtime")
        path = fixture(self.root.parent / "actual", real=True)
        out = path.parent / "index.json"
        args = [
            sys.executable,
            str(Path(code_index.__file__)),
            "--manifest",
            str(path),
            "--out",
            str(out),
        ]
        subprocess.run(args, check=True, capture_output=True, timeout=30)
        result = json.loads(out.read_text())
        match, duplicate = result["events"]
        self.assertEqual(
            (match["function"], match["text"], match["match_type"]),
            ("open_gate", "gate opened id=7", "location"),
        )
        self.assertEqual((duplicate["status"], duplicate["candidate_count"]), ("ambiguous", 2))
        paths = result["symbols"][0]["affected"]
        self.assertEqual(paths[-1]["path"], ["main", "wake_irq", "open_gate"])
        self.assertEqual([e["kind"] for e in paths[-1]["links"]], ["callback", "call"])
        self.assertEqual(result["functions"][paths[-1]["function_id"]]["package"], "power")
        self.assertNotEqual(subprocess.run(args, capture_output=True, timeout=10).returncode, 0)
        self.assertEqual(json.loads(out.read_text()), result)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--fixture":
        print(fixture(Path(sys.argv[2]).resolve(), real=True))
    else:
        unittest.main()
