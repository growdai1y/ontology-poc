#!/usr/bin/env python3
"""Post-hoc SDP comparison on Linux. Keep these results outside the investigation input."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory

CLIENT = Path(__file__).resolve().parents[1] / "showcase/probe/sdp.c"
PIN = {
    "before": (
        "1618df22ce247dd6d02cf1b76744b92d827b0e16ed8ca4c44c13c57708ac95c3",
        "c8656c9ccbe55cb6c2260b1cfafb58c38480169919f3dca210abd0d317f6d58e",
    ),
    "after": (
        "43ba8bad95d63217381d3e5c4a923ec85cb0829955574b1b3def67427a51adb7",
        "23af5913d7bd3a63b0763665888c9ae4c3b7e66a7203efd19bad621a0b527403",
    ),
}
PATCH = "0022-sdp-Add-media_add_media_from_structure-API.patch"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def restore(work, current, patch):
    require(
        sha(patch) == "a58652274e3f0744547cbe5e799e6939c224b6e4ac65454a7afb2c21422cd5d0",
        "Unexpected patch",
    )
    folder = work / "restored"
    folder.mkdir()
    for ext in ("c", "h"):
        shutil.copyfile(current / ("gstsdpmessage." + ext), folder / ("gstsdpmessage." + ext))
    parts = patch.read_bytes().split(b"diff --git ")
    diff = b"".join(
        b"diff --git " + part
        for part in parts
        if part.startswith(b"a/subprojects/gst-plugins-base/gst-libs/gst/sdp/gstsdpmessage.")
    )
    subprocess.run(
        ["patch", "--batch", "-s", "-R", "-p6"], cwd=folder, input=diff, check=True, timeout=20
    )
    return folder


def measurement(lines):
    status, *pairs = next(lines).split("\t")
    require(len(pairs) % 2 == 0, "Incomplete format/rtpmap pair")
    return dict(status=int(status), formats=pairs[::2], rtpmap=pairs[1::2])


def probe(source, build, before, work):
    project = source / "gstreamer"
    core = project / "subprojects/gstreamer"
    base = project / "subprojects/gst-plugins-base/gst-libs"
    current = base / "gst/sdp"
    lib = build / "gst/libgstreamer-1.0.so"
    require(lib.resolve(strict=True).parent == build / "gst", "Expected local GStreamer core")
    before = before or restore(work, current, project / "srpm" / PATCH)
    # Only codec-utils.h is needed at compile time. Unused H264/RTP/MIKEY
    # code is discarded by the linker. No replacement functions are provided.
    shim = work / "gst/pbutils/pbutils.h"
    shim.parent.mkdir(parents=True)
    shim.write_text("#include <gst/pbutils/codec-utils.h>\n")
    overlay = work / "old/gst/sdp/gstsdpmessage.h"
    overlay.parent.mkdir(parents=True)
    overlay.symlink_to(before / "gstsdpmessage.h")
    env = dict(
        os.environ,
        GST_PLUGIN_SYSTEM_PATH_1_0="",
        GST_PLUGIN_PATH_1_0="",
        GST_REGISTRY_1_0=str(work / "registry.bin"),
        LC_ALL="C",
    )
    pc = build.parent / "deps/usr/lib/x86_64-linux-gnu/pkgconfig"
    if pc.is_dir():
        env["PKG_CONFIG_PATH"] = str(pc)

    def output(*args):
        return subprocess.check_output(list(args), cwd=work, text=True, env=env, timeout=60)

    includes = [work, build, build / "libs", core, core / "libs", base, current]
    args = [
        os.environ.get("CC", "clang-19"),
        "-std=c11",
        "-Werror=implicit-function-declaration",
        "-ffunction-sections",
        *("-I" + str(p) for p in includes),
        *shlex.split(output("pkg-config", "--cflags", "gio-2.0")),
    ]
    link = ["-Wl,--gc-sections", str(lib), *shlex.split(output("pkg-config", "--libs", "gio-2.0"))]
    env["LD_LIBRARY_PATH"] = str(build / "gst") + os.pathsep + env.get("LD_LIBRARY_PATH", "")
    report = dict(
        core_sha256=sha(lib),
        client_sha256=sha(CLIENT),
        compiler=output(args[0], "--version").splitlines()[0],
        platform="Linux host",
        pbutils="codec-utils.h only",
        cases={"forward": {}, "reverse": {}},
    )
    for name, folder in (("before", before), ("after", current)):
        c, h = (folder / ("gstsdpmessage." + ext) for ext in ("c", "h"))
        require((sha(c), sha(h)) == PIN[name], "Unexpected SDP source/header: " + name)
        report[name + "_sha256"] = {"source": sha(c), "header": sha(h)}
        options = ["-I" + str(work / "old")] if name == "before" else ["-DBOTH"]
        if name == "before":
            trial = subprocess.run(
                [args[0], *options, *args[1:], "-DBOTH", "-fsyntax-only", str(CLIENT)],
                cwd=work,
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            errors = [s for s in trial.stderr.splitlines() if "error:" in s]
            require(
                trial.returncode
                and len(errors) == 1
                and "gst_sdp_media_add_media_from_structure" in errors[0],
                "Expected precisely one missing declaration with the old header",
            )
            report["before_new_api_compile"] = dict(
                returncode=trial.returncode, diagnostic=errors[0].split("error:")[-1].strip()
            )
        exe = work / name
        output(args[0], *options, *args[1:], str(c), str(CLIENT), *link, "-o", str(exe))
        gst = [s.split()[2] for s in output("ldd", str(exe)).splitlines() if "libgst" in s]
        require(len(gst) == 1 and Path(gst[0]).resolve() == lib.resolve(), "Wrong GStreamer runtime")
        lines = iter(output(str(exe)).splitlines())
        report["runtime"] = next(lines)
        require(report["runtime"] == "1.24.11", "Wrong GStreamer version")
        for case in report["cases"].values():
            payloads = next(lines).split("\t")
            require(case.setdefault("input", payloads) == payloads, "Unequal input")
            case[name + "_once"] = measurement(lines)
            case[name + "_each"] = measurement(lines)
        require(next(lines, None) is None, "Unexpected output")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--core-build", type=Path, required=True)
    parser.add_argument(
        "--before", type=Path, help="Restored pre-0022 SDP folder, else reverse 0022 privately"
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        report = probe(
            args.source.resolve(),
            args.core_build.resolve(),
            args.before.resolve() if args.before else None,
            Path(temp),
        )
    with args.out.open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
        out.write("\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
