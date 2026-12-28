#!/usr/bin/env python3
"""Emit selected ASTs from a trusted local Linux Meson/Ninja lab build.

Only the compiler named by the operator is run. The compilation database is
data, never a shell script. This intentionally supports a narrow build recipe,
not arbitrary compiler options or untrusted source/build trees.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory

FLAGS = frozenset(
    """
-fdiagnostics-color=always -D_FILE_OFFSET_BITS=64 -Wall -Winvalid-pch -O0 -g
-fvisibility=hidden -fno-strict-aliasing -DG_DISABLE_CAST_CHECKS
-Wmissing-declarations -Wmissing-prototypes -Wredundant-decls -Wundef
-Wwrite-strings -Wformat -Wformat-nonliteral -Wformat-security
-Wold-style-definition -Winit-self -Wmissing-include-dirs -Waddress
-Waggregate-return -Wno-multichar -Wvla -Wpointer-arith -fPIC -pthread
-DHAVE_CONFIG_H -D_GNU_SOURCE -DG_LOG_DOMAIN="GStreamer"
-DGST_DISABLE_DEPRECATED -DBUILDING_GST
""".split()
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compiler_info(build, cc):
    info = json.loads((build / "meson-info/intro-compilers.json").read_text())["host"]["c"]
    compiler = shutil.which(cc)
    require(
        compiler and info["id"] == "clang" and info["exelist"] == [cc],
        "Use the same Clang executable as Meson",
    )
    version = subprocess.check_output([compiler, "--version"], text=True, timeout=15).splitlines()[0]
    require(version == info["full_version"], "Clang version changed since build")
    return str(Path(compiler).absolute()), version


def resolve_unit(build, rows, source, core, cc):
    matches = [row for row in rows if Path(row["file"]).name == source.name]
    require(len(matches) == 1, f"Missing or ambiguous compilation unit: {source.name}")
    row = matches[0]
    require(
        Path(row["directory"]).resolve() == build
        and (build / row["file"]).resolve(strict=True) == source,
        f"Wrong compilation path for {source.name}",
    )
    require(("arguments" in row) != ("command" in row), "Expected exactly one command")
    argv = row["arguments"] if "arguments" in row else shlex.split(row["command"])
    output = f"gst/{core.name}.p/{source.name}.o"
    # Validate the complete Meson dependency/output tail, then replace it.
    tail = ["-MD", "-MQ", output, "-MF", output + ".d", "-o", output, "-c", row["file"]]
    require(
        isinstance(argv, list)
        and len(argv) > len(tail) + 1
        and argv[0] == cc
        and row["output"] == output
        and argv[-len(tail) :] == tail,
        "Unexpected build command",
    )
    flags = argv[1 : -len(tail)]
    for arg in flags:
        if arg not in FLAGS:
            require(
                re.fullmatch(r"-I[\w./+ -]+", arg) and (build / arg[2:]).is_dir(),
                "Unsupported compile argument",
            )
    obj = build / output
    require(obj.resolve(strict=True) == obj, "Unexpected object symlink")
    command_hash = hashlib.sha256(json.dumps(argv, separators=(",", ":")).encode()).hexdigest()
    return flags, obj, command_hash


def ninja_outputs(build):
    outputs = {}
    for line in (build / ".ninja_log").read_text().splitlines():
        fields = line.split("\t")
        if len(fields) == 5 and fields[2].isdigit():
            outputs[fields[3]] = int(fields[2])
    return outputs


def emit(build, units, out, cc):
    build = build.resolve(strict=True)
    sources = [unit.resolve(strict=True) for unit in units]
    require(
        sources
        and all(s.suffix == ".c" and s.is_file() for s in sources)
        and len({s.name for s in sources}) == len(sources),
        "Specify unique C source files",
    )
    require(not out.exists() and not out.is_symlink(), "Use a new output directory")
    db = build / "compile_commands.json"
    core = (build / "gst/libgstreamer-1.0.so").resolve(strict=True)
    require(
        core.parent == build / "gst" and core.name.startswith("libgstreamer-1.0.so."),
        "Expected a local GStreamer core",
    )
    compiler, version = compiler_info(build, cc)
    rows = json.loads(db.read_text())
    jobs = [(s, *resolve_unit(build, rows, s, core, cc)) for s in sources]
    log = ninja_outputs(build)
    for binary in [core, *(job[2] for job in jobs)]:
        with binary.open("rb") as stream:
            require(
                stream.read(4) == b"\x7fELF"
                and log.get(str(binary.relative_to(build))) == binary.stat().st_mtime_ns,
                "Expected up-to-date Ninja output",
            )
    config = build / "config.h"
    files = [db, config, core, *sources, *(job[2] for job in jobs)]
    before = {file: digest(file) for file in files}
    manifest = {"core_sha256": before[core], "units": []}
    with TemporaryDirectory(dir=out.parent) as tmp:
        for source, flags, obj, command_hash in jobs:
            require(
                max(f.stat().st_mtime_ns for f in (source, db, config))
                <= obj.stat().st_mtime_ns
                <= core.stat().st_mtime_ns,
                "Stale build",
            )
            ast = Path(tmp) / (source.stem + ".ast")
            subprocess.run(
                [compiler, *flags, "-emit-ast", "-o", str(ast.absolute()), str(source)],
                cwd=build,
                check=True,
                timeout=120,
            )
            require(ast.stat().st_size, "Empty AST")
            manifest["units"].append(
                {
                    "file": source.name,
                    "source": str(source),
                    "source_sha256": before[source],
                    "ast": ast.name,
                    "ast_sha256": digest(ast),
                    "command_sha256": command_hash,
                    "object_sha256": before[obj],
                    "compiler": version,
                }
            )
        require(all(digest(file) == before[file] for file in files), "Build or source changed")
        (Path(tmp) / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        require(not out.exists(), "Output already exists")
        Path(tmp).rename(out)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--unit", nargs="+", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cc", default="clang-19")
    args = parser.parse_args()
    try:
        print(json.dumps(emit(args.build, args.unit, args.out, args.cc), indent=2))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
