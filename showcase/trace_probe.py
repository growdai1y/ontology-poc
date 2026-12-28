"""Capture bounded GST diagnostics, entry counts and exact compile commands for the Linux lab."""

import argparse
import base64
import hashlib
import json
import os
import shlex
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

if __package__:
    from . import compare
else:
    import compare

HERE = Path(__file__).resolve().parent
MODES = ("plain", "flush", "muted")


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def instrument(text):
    text = compare.once(text, "#define FRAME_SIZE", '#include "trace.c"\n#define FRAME_SIZE')
    text = compare.once(text, "gst_init(NULL,NULL);", "gst_init(NULL,NULL);\n    start_recording();")
    text = compare.once(
        text,
        "g_log_default_handler(domain,level,msg,user);",
        'record("glib", "", 0, "", domain, level & G_LOG_LEVEL_CRITICAL ? "CRITICAL" : "WARNING", NULL, msg);',
    )
    for phase, needle in [
        ("reverse_segment", "    segment(h,-1.0);"),
        ("reverse_input", "    for(int i=0;i<3;i++) REQUIRE(gst_harness_push"),
        ("flush_start", "        REQUIRE(gst_harness_push_event(h,gst_event_new_flush_start"),
        ("flush_stop", "        REQUIRE(gst_harness_push_event(h,gst_event_new_flush_stop"),
        ("forward_segment", "    segment(h,1.0);"),
        ("forward_input", "    REQUIRE(gst_harness_push(h,create_buffer(5000"),
        ("teardown", "    gst_harness_teardown(h);"),
    ]:
        text = compare.once(text, needle, f'    phase = "{phase}";\n' + needle)
    text = compare.once(
        text,
        'strcmp(argv[1],"muted"))) {',
        'strcmp(argv[1],"muted") && strcmp(argv[1],"eos") && strcmp(argv[1],"discont"))) {',
    )
    text = compare.once(
        text,
        '    if (strcmp(argv[1],"plain")) {',
        """
    int eos = !strcmp(argv[1], "eos");
    int discont = !strcmp(argv[1], "discont");
    if (!eos && !discont && strcmp(argv[1],"plain")) {""",
    )
    text = compare.once(
        text,
        "    segment(h,1.0);",
        """
    if (eos) {
        phase = "eos";
        REQUIRE(gst_harness_push_event(h,gst_event_new_eos()));
    } else if (discont) {
        phase = "discont";
        GstBuffer *discontinuity = create_buffer(6000, input);
        GST_BUFFER_FLAG_SET(discontinuity, GST_BUFFER_FLAG_DISCONT);
        REQUIRE(gst_harness_push(h, discontinuity)==GST_FLOW_OK);
    } else {
        segment(h,1.0);
    }
""",
    )
    text = compare.once(
        text,
        '    if (!strcmp(argv[1],"muted")) memset',
        """
    if (eos || discont) {
        int after = g_queue_get_length(tp->reverse);
        int seen = saw_eos(h);
        phase = "teardown";
        gst_harness_teardown(h);
        REQUIRE(!dropped && seen == eos);
        reverse_summary(argv[1], before, after, seen, n, pts, size, empty, silent, critical, warnings);
        return 0;
    }
    if (!strcmp(argv[1],"muted")) memset""",
    )
    return compare.once(
        text,
        "    guint major,minor,micro,nano;",
        "    if (dropped) abort();\n    guint major,minor,micro,nano;",
    )


def build_flags(src, core):
    # A custom Meson core provides its own Check headers and libs. Its generated
    # audio enum header is enough for the caps macro used by this plugin.
    if (
        core
        and shutil.which("pkg-config")
        and not subprocess.run(["pkg-config", "--exists", "gobject-2.0"], check=False).returncode
    ):
        common = shlex.split(
            subprocess.check_output(["pkg-config", "--cflags", "--libs", "gobject-2.0"], text=True)
        )
    else:
        common = compare.flags(HERE / "probe")
    compile_flags = [
        x
        for x in common
        if not x.startswith(("-l", "-L", "-Wl,")) and not (core and "gstreamer-1.0" in x)
    ]
    links = [x for x in common if x.startswith(("-l", "-L", "-Wl,")) and "gstaudio" not in x]
    if core is None:
        return compile_flags, links, []
    projects = src.parents[2] / "gstreamer/subprojects"
    headers = [
        core,
        core / "libs",
        projects / "gstreamer",
        projects / "gstreamer/libs",
        projects / "gst-plugins-base/gst-libs",
    ]
    dirs = [core / "gst", core / "libs/gst/check"]
    libraries = [dirs[1] / "libgstcheck-1.0.so", dirs[0] / "libgstreamer-1.0.so"]
    for f in [
        *libraries,
        core / "gst/gstconfig.h",
        core / "gst/audio/audio-enumtypes.h",
        projects / "gstreamer/gst/gst.h",
    ]:
        if not f.is_file():
            raise FileNotFoundError(f)
    deps = [x for x in links if not any(s in x for s in ("gstcheck", "gstreamer", "gstbase"))]
    return [*("-I" + str(p) for p in headers), *compile_flags], [*map(str, libraries), *deps], dirs


def build(src, folder, cc, core, variant, env):
    folder.mkdir(mode=0o700)
    harness = HERE / "probe"
    source = folder / "gstaudiotp.c"
    for name, root in [("gstaudiotp.c", src), ("gstaudiotp.h", src), ("probe.c", harness)]:
        compare.check(root / name)
        shutil.copyfile(root / name, folder / name)
        compare.check(folder / name)
    if variant == "size_only":
        source.write_text(compare.size_only(source.read_text()))
    probe = folder / "probe.c"
    probe.write_text(instrument(probe.read_text()))
    shutil.copyfile(harness / "trace.c", folder / "trace.c")
    flags, links, dirs = build_flags(src, core)
    commands = []
    inputs = {
        path: digest(path) for path in (source, folder / "gstaudiotp.h", probe, folder / "trace.c")
    }
    extra = {}
    for f in (source, probe):
        obj = f.with_suffix(".o")
        options = [
            cc,
            "-std=c11",
            "-O0",
            "-g",
            "-fPIE",
            "-D_GNU_SOURCE",
            '-DPACKAGE="gst-plugins-tizen"',
            '-DVERSION="1.24.11"',
            "-I" + str(folder),
            *flags,
        ]
        if f == source:
            options.append("-finstrument-functions")
            if "clang" in Path(cc).name:
                ast = f.with_suffix(".ast")
                args = [*options, "-emit-ast", str(f), "-o", str(ast)]
                subprocess.run(args, cwd=folder, env=env, check=True, timeout=60)
                extra.update(ast_sha256=digest(ast), ast_arguments=args)
        args = [*options, "-c", str(f), "-o", str(obj)]
        subprocess.run(args, cwd=folder, env=env, check=True, timeout=60)
        commands.append(
            {"arguments": args, "file": str(f), "directory": str(folder), "output": str(obj)}
        )
    binary = folder / "probe"
    link = [cc, "-pie", *(c["output"] for c in commands), *links, "-ldl", "-o", str(binary)]
    subprocess.run(link, cwd=folder, env=env, check=True, timeout=60)
    if any(digest(f) != fingerprint for f, fingerprint in inputs.items()):
        raise RuntimeError("Source changed during compilation")
    save(folder / "compile_commands.json", commands)
    metadata = dict(
        source_sha256=digest(source),
        header_sha256=digest(folder / "gstaudiotp.h"),
        probe_sha256=digest(probe),
        trace_sha256=digest(folder / "trace.c"),
        object_sha256=digest(source.with_suffix(".o")),
        binary_sha256=digest(binary),
        link_arguments=link,
        **extra,
    )
    return commands, binary, dirs, metadata


def decode(s):
    return base64.b64decode(s, validate=True).decode("utf-8")


def collect(binary, run, env, core):
    variant, mode = run["variant"], run["mode"]
    proc = subprocess.run(
        [str(binary), mode],
        cwd=binary.parent,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    observed = json.loads(proc.stdout)
    counts = defaultdict(Counter)
    callers = defaultdict(Counter)
    libraries = {}
    events = []
    for raw in proc.stderr.splitlines():
        kind, *row = raw.split("\t")
        if kind == "H":
            phase, addr, caller = row
            if caller != "0":
                callers[addr][caller] += 1
            counts[addr][phase] += 1
        elif kind == "L":
            symbol, file = row
            path = Path(file).resolve(strict=True)
            label = {"gst_init": "core", "gst_harness_new_with_element": "check"}[symbol]
            expected = {
                "core": "gst/libgstreamer-1.0.so",
                "check": "libs/gst/check/libgstcheck-1.0.so",
            }[label]
            if core and (
                not path.is_relative_to(core) or path != (core / expected).resolve(strict=True)
            ):
                raise RuntimeError(f"Unexpected library: {path}")
            libraries[label + "_library"] = str(path)
            libraries[label + "_sha256"] = digest(path)
        elif kind == "E":
            seq, t, phase, origin, file, line, fn, cat, level, obj, text = row
            events.append(
                dict(
                    **run,
                    seq=int(seq),
                    timestamp_ns=int(t),
                    phase=phase,
                    kind=origin,
                    file=file,
                    line=int(line),
                    function=fn,
                    category=cat,
                    level=level.strip(),
                    object=decode(obj),
                    text=decode(text),
                )
            )
        else:
            raise RuntimeError("Unexpected diagnostics: " + raw[:160])
    if (
        not counts
        or len(libraries) != 4
        or {r["file"] for r in events if r["kind"] == "gst"}
        != {"gstaudiotp.c", "gstbuffer.c", "gstpad.c"}
    ):
        raise RuntimeError(f"Incomplete capture {variant}/{mode}: {Counter(r['file'] for r in events)}")
    addresses = dict.fromkeys([*counts, *(pc for group in callers.values() for pc in group)])
    lines = subprocess.check_output(
        ["addr2line", "-f", "-e", str(binary), *addresses], env=env, text=True
    ).splitlines()
    symbols = {}
    for addr, (fn, where) in zip(addresses, zip(lines[::2], lines[1::2]), strict=True):
        filename, lineno = where.rsplit(":", 1)
        if fn == "??" or lineno.startswith("?"):
            raise RuntimeError("Cannot resolve instrumented function: " + where)
        if Path(filename) == binary.parent / "gstaudiotp.c":
            symbols[addr] = (fn, int(lineno.split()[0]))
    hits = []
    for addr, phases in counts.items():
        if addr in symbols:
            fn, line = symbols[addr]
            sites = [
                {"file": "gstaudiotp.c", "function": symbols[pc][0], "line": symbols[pc][1], "count": n}
                for pc, n in callers[addr].items()
                if pc in symbols
            ]
            hits.append(
                dict(
                    **run,
                    file="gstaudiotp.c",
                    function=fn,
                    line=line,
                    count=sum(phases.values()),
                    phases=dict(phases),
                    callsites=sites,
                )
            )
    expected = 3 if mode == "eos" else 4
    if not any(row["function"] == "gst_audiotp_chain" and row["count"] == expected for row in hits):
        raise RuntimeError(f"Expected {expected} measured chain entries")
    return observed, events, hits, libraries


def run(source, out, cc="cc", core_build=None, *, with_eos=False, with_discont=False):
    modes = list(MODES)
    if with_eos:
        modes.append("eos")
    if with_discont:
        modes.append("discont")
    src = source.resolve(strict=True)
    out = out.resolve()
    core = core_build.resolve(strict=True) if core_build else None
    if (
        out.is_relative_to(src)
        or out.is_relative_to(HERE / "probe")
        or (core and out.is_relative_to(core))
    ):
        raise ValueError("Output must be separate from sources")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    cc = shutil.which(cc)
    if not cc:
        raise ValueError("Compiler not found")
    cc = os.path.abspath(cc)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GST_", "PROBE_", "G_DEBUG"))}
    env.update(
        TMPDIR=str(out),
        HOME=str(out),
        LC_ALL="C",
        GST_PLUGIN_PATH_1_0="",
        GST_PLUGIN_SYSTEM_PATH_1_0="",
        GST_REGISTRY_1_0=str(out / "registry.bin"),
    )
    results = {"builds": {}, "timestamp_clock": "gst_util_get_timestamp (monotonic ns, per process)"}
    events, hits, commands = [], [], []
    for variant in ("baseline", "size_only"):
        results[variant] = {}
        rows, binary, dirs, metadata = build(src, out / variant, cc, core, variant, env)
        commands.extend(rows)
        runtime = env.copy()
        if dirs:
            runtime["LD_LIBRARY_PATH"] = os.pathsep.join(map(str, dirs))
        libraries = None
        for mode in modes:
            row, log, entries, actual = collect(
                binary, {"variant": variant, "mode": mode}, runtime, core
            )
            if libraries and libraries != actual:
                raise RuntimeError("Changed shared libraries")
            libraries = actual
            results[variant][mode] = row
            for entry in [*log, *entries]:
                entry["image_sha256"] = metadata["binary_sha256"]
                entry["core_sha256"] = actual["core_sha256"]
            events.extend(log)
            hits.extend(entries)
        if digest(binary) != metadata["binary_sha256"]:
            raise RuntimeError("Executable changed during capture")
        if variant == "size_only" and any(
            libraries[k] != results["builds"]["baseline"][k] for k in libraries
        ):
            raise RuntimeError("Different libraries in the comparison")
        results["builds"][variant] = {**metadata, **libraries}
    for name in ("gstaudiotp.c", "gstaudiotp.h"):
        compare.check(src / name)
    save(out / "compile_commands.json", commands)
    save(out / "events.json", events)
    save(out / "hits.json", hits)
    results["artifacts"] = {name: digest(out / name) for name in ("events.json", "hits.json")}
    save(out / "results.json", results)
    return results


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--cc", default=os.environ.get("CC", "cc"))
    cli.add_argument("--core-build", type=Path)
    cli.add_argument("--with-eos", action="store_true", help="Push EOS immediately after reverse input")
    cli.add_argument(
        "--with-discont",
        action="store_true",
        help="Push a fourth reverse input with DISCONT at 6000 ms",
    )
    args = cli.parse_args()
    result = run(
        args.source,
        args.out,
        args.cc,
        args.core_build,
        with_eos=args.with_eos,
        with_discont=args.with_discont,
    )
    print(
        json.dumps(
            {
                "out": str(args.out),
                "runtime": result["baseline"]["plain"]["runtime"],
                "runs": 2 * len(result["baseline"]),
            }
        )
    )
