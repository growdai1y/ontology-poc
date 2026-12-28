#!/usr/bin/env python3
"""Rebuild the pinned audiotp file twice in a temporary directory; never edit the input."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
HASH = {
    "gstaudiotp.c": "278145b72177db0eb87ef321abbdb78807da2ca9700317c3d1757696e047e95e",
    "gstaudiotp.h": "cbf0113290fdebd9092bd2921e10be64e70608e06bb523815be75bd9d1d3f99d",
    "probe.c": "d825f156f8be741d937df1fb7b4a4e65e82c42c95ccafd62e6fd89cd8133637b",
}


def check(path):
    if hashlib.sha256(path.read_bytes()).hexdigest() != HASH[path.name]:
        raise ValueError("Unexpected input: " + str(path))


def once(text, needle, replacement):
    if text.count(needle) != 1:
        raise ValueError("Expected one occurrence of " + needle)
    return text.replace(needle, replacement)


def size_only(text):
    # Use qdata for local queue metadata. No PCM payload is retained by this edit.
    key = 'g_quark_from_static_string("lab-audiotp-bytes")'
    obj = "GST_MINI_OBJECT_CAST (MetaDataBuf)"
    store = (
        f"gst_mini_object_set_qdata ({obj}, {key}, GSIZE_TO_POINTER (gst_buffer_get_size (buf)), NULL);"
    )
    count = f"GPOINTER_TO_SIZE (gst_mini_object_get_qdata ({obj}, {key}))"
    text = once(text, "gst_buffer_set_size(MetaDataBuf, gst_buffer_get_size(buf));", store)
    # Only the allocation and visible size of the emitted silent buffer consume the length.
    for template in ("gst_buffer_new_and_alloc({})", "gst_buffer_set_size(out, {})"):
        text = once(text, template.format("gst_buffer_get_size(MetaDataBuf)"), template.format(count))
    return text


def add_lifetime_checks(text):
    # Separate run: weak references do not keep the queued metadata alive.
    text = once(
        text,
        "static int critical, warnings;",
        """
static int critical, warnings;
static unsigned finalizations, element_disposed;
static void disposed(gpointer unused, GObject *object) { ++element_disposed; }
static void released(gpointer unused, GstMiniObject *object) { ++finalizations; }
""",
    )
    text = once(
        text,
        "    GstHarness *h=gst_harness_new_with_element",
        """
    gst_object_ref_sink(tp);
    g_object_weak_ref(G_OBJECT(tp),disposed,NULL);
    GstHarness *h=gst_harness_new_with_element""",
    )
    text = once(
        text,
        "    int before=g_queue_get_length(tp->reverse);",
        """
    int before=g_queue_get_length(tp->reverse);
    for (GList *it=tp->reverse->head; it; it=it->next) {
        GstMiniObject *item=GST_MINI_OBJECT_CAST(it->data);
        gst_mini_object_weak_ref(item,released,NULL);
    }
""",
    )
    return once(
        text,
        "    gst_harness_teardown(h);",
        """
    gst_harness_teardown(h);
    gst_object_unref(tp);
    fprintf(stderr, "element_disposed=%u\\n",element_disposed);
    REQUIRE(element_disposed==1);
    fprintf(stderr, "released_at_teardown=%u\\n",finalizations);
""",
    )


def flags(folder):
    packages = ["gstreamer-check-1.0", "gstreamer-audio-1.0"]
    if (
        shutil.which("pkg-config")
        and not subprocess.run(["pkg-config", "--exists", *packages]).returncode
    ):
        import shlex

        return shlex.split(
            subprocess.check_output(["pkg-config", "--cflags", "--libs", *packages], text=True)
        )
    includes = folder / "headers" / "usr"
    if not includes.is_dir():
        raise RuntimeError(
            "Provide GStreamer check and audio development headers (or use probe/build.sh)."
        )
    return [
        "-I" + str(includes / path)
        for path in (
            "include/gstreamer-1.0",
            "include/glib-2.0",
            "lib/x86_64-linux-gnu/glib-2.0/include",
        )
    ] + [
        "-l:lib" + name + ".so.0"
        for name in ("gstcheck-1.0", "gstaudio-1.0", "gstreamer-1.0", "gobject-2.0", "glib-2.0")
    ]


def run(src, harness, tmp, diagnostics, trace):
    out = tmp / "run"
    env = {
        **os.environ,
        "PROBE_TRACE": "1",
        "GST_REGISTRY": str(tmp / "registry.bin"),
        "TMPDIR": str(tmp),
    }
    results = {"inputs_sha256": HASH, "lifetime": {}}
    cc = [
        "cc",
        "-std=c11",
        "-O1",
        "-Wall",
        '-DPACKAGE="gst-plugins-tizen"',
        '-DVERSION="1.24.11"',
        "-I" + str(src),
    ]
    args = flags(harness)
    candidate = tmp / "size_only.c"
    candidate.write_text(size_only((src / "gstaudiotp.c").read_text()))
    results["size_only_sha256"] = hashlib.sha256(candidate.read_bytes()).hexdigest()
    instrument = tmp / "weak.c"
    instrument.write_text(add_lifetime_checks((harness / "probe.c").read_text()))
    for kind, code in (("baseline", src / "gstaudiotp.c"), ("size_only", candidate)):
        results[kind] = {}
        results["lifetime"][kind] = {}
        for probe in (harness / "probe.c", instrument):
            subprocess.run([*cc, str(probe), str(code), "-o", str(out), *args], env=env, check=True)
            for mode in ("plain", "flush", "muted"):
                proc = subprocess.run(
                    [str(out), mode],
                    text=True,
                    check=True,
                    capture_output=True,
                    env=env,
                    timeout=15,
                )
                row = json.loads(proc.stdout)
                diagnostics.write(f"[{kind}/{mode}/{probe.name}]\n{proc.stderr}\n")
                trace.write(json.dumps({"variant": kind, "probe": probe.name, "output": row}) + "\n")
                if probe == instrument:
                    if results[kind][mode] != row:
                        raise AssertionError("Instrumentation changed output")
                    results["lifetime"][kind][mode] = int(
                        proc.stderr.split("released_at_teardown=")[-1]
                    )
                else:
                    results[kind][mode] = row
                    print(kind, mode, proc.stdout.strip(), flush=True)
    return results


def validate(result):
    for kind in ("baseline", "size_only"):
        for mode in ("plain", "flush", "muted"):
            row = result[kind][mode]
            plain = mode == "plain"
            fixed = kind == "size_only"
            if not (
                row["input_bytes"] == row["output_bytes"] == 1920
                and row["pcm_equal"]
                and row["input_pts_ms"] == row["output_pts_ms"] == 5000
                and row["input_peak"] == row["output_peak"] == (0 if mode == "muted" else 1200)
                and row["critical"] == (0 if fixed else 3)
                and row["warnings"] == 0
                and row["queue_before"] == 3
                and row["queue_at_segment"] == (3 if plain else 0)
                and row["old_pts_ms"] == ([7020, 7010, 7000] if plain else [])
                and row["old_count"] == (3 if plain else 0)
                and row["old_bytes"] == ([1920 if fixed else 0] * 3 if plain else [])
                and row["old_silent"] == (3 if plain and fixed else 0)
                and row["old_empty"] == (3 if plain and not fixed else 0)
            ):
                raise AssertionError((kind, mode, row))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--source", type=Path, default=HERE.parent.parent / "tizen-input/gst-plugins-tizen/audiotp/src"
    )
    ap.add_argument("--probe", type=Path, default=HERE / "probe")
    ap.add_argument("--out", type=Path, required=True)
    opts = ap.parse_args()
    src = opts.source.resolve()
    harness = opts.probe.resolve()
    directory = opts.out.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    for name in HASH:
        check((harness if name == "probe.c" else src) / name)
    with (
        tempfile.TemporaryDirectory(dir=directory) as scratch,
        (directory / "stderr.log").open("w") as diagnostics,
        (directory / "raw.jsonl").open("w") as trace,
    ):
        result = run(src, harness, Path(scratch), diagnostics, trace)
    for name in HASH:
        check((harness if name == "probe.c" else src) / name)
    (directory / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    validate(result)
    print("PASS", result["lifetime"])


if __name__ == "__main__":
    main()
