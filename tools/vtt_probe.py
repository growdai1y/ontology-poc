#!/usr/bin/env python3
"""Exercise three pinned source functions in a Linux harness, one snapshot per invocation."""

import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tvkb.codegraph import compiler, sha, verified

CLIENT = ROOT / "showcase/probe/vtt.c"
STREAM = "gsthlsdemux-stream.c"
FIND = "gsttypefindfunctions.c"
PINS = {
    "before": (
        "82062aec60000ae7914690a2430c037c525a5ce430c300b2af320787b6da04b8",
        "10ad6ea791352c47642dd2b6ccfb5e54078d3f49e6482800ce22e31ac829a7af",
    ),
    "after": (
        "e2b5f6d479f62068e0f8c74752d1d21f205a85dc85d94a8fef4fe88d9d7833f9",
        "8691d13420ebb55ed23f5a21069dfcda7559a14eb73e6293de93e8b2fb63dbee",
    ),
}
FIND_SHA = "ac3850c2f9ec6b996298f76991dca4e035d48824e040042922c2eb49951418b0"


def require(value, message):
    if not value:
        raise ValueError(message)


def extract(snapshot, variant, header):
    stream_hash, meson_hash = PINS[variant]
    hashes = {STREAM: stream_hash, FIND: FIND_SHA, "meson.build": meson_hash}
    files = {key: verified(snapshot / key, sha256).read_text() for key, sha256 in hashes.items()}
    enabled = "cdata.set('TIZEN_FEATURE_HLSDEMUX2_EMPTY_VTT', true)" in files["meson.build"]
    require(enabled == (variant == "after"), "Build switch mismatch")
    # Fixed slices of hash-verified inputs. Keep a physical-to-original source map.
    generated = []
    ranges = {}
    for name, path, marker in [
        ("webvtt_type_find", FIND, "static GstStaticCaps webvtt_caps ="),
        ("caps_to_parser_type", STREAM, "static GstHLSParserType\ncaps_to_parser_type ("),
        ("gst_hls_demux_typefind_stream", STREAM, "static gboolean\ngst_hls_demux_typefind_stream ("),
    ]:
        text = files[path]
        start = text.index(marker)
        section = text[start : text.index("\n}\n", start) + 3]
        first = text.count("\n", 0, start) + 1
        generated.append(f'#line {first} "{path}"\n')
        ranges[name] = (path, first - len(generated) - 1, text.splitlines())
        generated.extend(section.splitlines(keepends=True))
    header.write_text("".join(generated))
    return hashes, ranges, enabled


def inspect_ast(ast, ranges):
    ci = compiler()
    tu = ci.TranslationUnit.from_ast_file(str(ast))
    require(not any(d.severity >= ci.Diagnostic.Error for d in tu.diagnostics), "AST diagnostics")
    kind = ci.CursorKind
    functions = {}
    for fn in tu.cursor.get_children():
        if fn.kind != kind.FUNCTION_DECL or not fn.is_definition() or fn.spelling not in ranges:
            continue
        path, delta, lines = ranges[fn.spelling]
        location = fn.location.file.name
        if Path(location).name == path:
            delta = 0
        definition = fn.location.line + delta
        require(fn.spelling in lines[definition - 1], "Source map mismatch")
        calls = set()
        for call in fn.walk_preorder():
            if (
                call.kind == kind.CALL_EXPR
                and call.referenced
                and call.referenced.kind == kind.FUNCTION_DECL
            ):
                name = call.referenced.spelling
                if not name.startswith("__builtin"):
                    calls.add((call.extent.start.line + delta, name))
        functions[fn.spelling] = dict(
            file=path,
            definition=definition,
            start=fn.extent.start.line + delta,
            end=fn.extent.end.line + delta,
            calls=[dict(line=n, name=k) for n, k in sorted(calls)],
        )
    require(functions.keys() == ranges.keys(), "Missing AST definitions")
    return functions


def parse(raw, incident=False):
    runtime, *rows = raw.splitlines()
    require(runtime == "1.24.11", "Wrong runtime")
    cases = {}
    for row in rows:
        (
            name,
            size,
            eos,
            done,
            ret,
            flow,
            pending,
            parser,
            caps,
            error,
            code,
            probes,
            active,
            same,
            refs,
        ) = row.split("\t")
        case = cases.setdefault(name, {"bytes": int(size)})
        phase = "eos" if int(eos) else "initial"
        require(phase not in case and int(size) == case["bytes"], "Duplicate or inconsistent phase")
        case[phase] = dict(
            done=bool(int(done)),
            ret=int(ret),
            flow=flow,
            pending_bytes=int(pending),
            parser=parser,
            caps=caps or None,
            error=error or None,
            error_code=int(code) if error else None,
            typefind_calls=int(probes),
            do_typefind=bool(int(active)),
            output_is_original=bool(int(same)),
            original_refs=int(refs),
            guard_refs=int(eos),
        )
    require(
        len(cases) == (1 if incident else 13)
        and all("initial" in c and "eos" in c for c in cases.values()),
        "Incomplete probe",
    )
    return runtime, cases


def probe(source, build, snapshot, variant, tmp, incident=False):
    project = source / "gstreamer/subprojects/gstreamer"
    core = build / "gst/libgstreamer-1.0.so"
    base = build / "libs/gst/base/libgstbase-1.0.so"
    env = dict(
        os.environ,
        LC_ALL="C",
        GST_PLUGIN_SYSTEM_PATH_1_0="",
        GST_PLUGIN_PATH_1_0="",
        GST_REGISTRY_1_0=str(tmp / "registry.bin"),
    )
    pc = build.parent / "deps/usr/lib/x86_64-linux-gnu/pkgconfig"
    if pc.is_dir():
        env["PKG_CONFIG_PATH"] = str(pc)

    def run(*args):
        return subprocess.check_output(args, cwd=tmp, env=env, timeout=120, text=True)

    hashes, ranges, enabled = extract(snapshot, variant, tmp / "selected.h")
    if not base.exists():
        tools = build.parent / "tools"
        if tools.is_dir():
            for key, directory in (("PATH", tools / "bin"), ("PYTHONPATH", tools)):
                env[key] = str(directory) + os.pathsep + env.get(key, "")
        run("ninja", "-C", str(build), "-j4", "libs/gst/base/libgstbase-1.0.so.0.2411.0")
    for lib in (core, base):
        require(lib.resolve(strict=True).parent == lib.parent, "Library outside local build")
    compiler_cmd = os.environ.get("CC", "clang-19")
    command = [
        compiler_cmd,
        "-std=c11",
        "-O0",
        "-g",
        *("-I" + str(p) for p in (tmp, build, build / "libs", project, project / "libs")),
        *shlex.split(run("pkg-config", "--cflags", "gobject-2.0")),
    ]
    if enabled:
        command.append("-DTIZEN_FEATURE_HLSDEMUX2_EMPTY_VTT")
    command.append(str(CLIENT))
    ast, exe = tmp / "probe.ast", tmp / "probe"
    run(*command, "-emit-ast", "-o", str(ast))
    functions = inspect_ast(ast, ranges)
    run(
        *command,
        str(base),
        str(core),
        *shlex.split(run("pkg-config", "--libs", "gobject-2.0")),
        "-o",
        str(exe),
    )
    env["LD_LIBRARY_PATH"] = os.pathsep.join(
        [str(core.parent), str(base.parent), env.get("LD_LIBRARY_PATH", "")]
    )
    loaded = {
        Path(line.split()[2]).resolve()
        for line in run("ldd", str(exe)).splitlines()
        if "libgst" in line
    }
    require(loaded == {core.resolve(), base.resolve()}, "Unexpected GStreamer runtime")
    env.pop("TVKB_INCIDENT_ONLY", None)
    if incident:
        require(variant == "before", "Original observation requires the pre-change snapshot")
        env["TVKB_INCIDENT_ONLY"] = "1"
    runtime, cases = parse(run(str(exe)), incident)
    return dict(
        variant=variant,
        runtime=runtime,
        core_sha256=sha(core),
        base_sha256=sha(base),
        source_sha256=hashes,
        client_sha256=sha(CLIENT),
        ast_sha256=sha(ast),
        selected_sha256=sha(tmp / "selected.h"),
        binary_sha256=sha(exe),
        compiler=run(compiler_cmd, "--version").splitlines()[0],
        scope="Linux function harness with real GstBuffer, GstBus and WebVTT-only typefinder",
        substitutes=["pipeline for demux", "pad plus state for stream", "caps observer"],
        zero_padding_bytes=64,
        functions=functions,
        cases=cases,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ("source", "core-build", "snapshot", "out"):
        parser.add_argument("--" + opt, type=Path, required=True)
    parser.add_argument("--variant", choices=PINS, required=True)
    parser.add_argument("--incident", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        result = probe(
            args.source.resolve(),
            args.core_build.resolve(),
            args.snapshot.resolve(),
            args.variant,
            Path(folder),
            args.incident,
        )
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2)
        file.write("\n")
    print(json.dumps({key: c["eos"]["flow"] for key, c in result["cases"].items()}))


if __name__ == "__main__":
    main()
