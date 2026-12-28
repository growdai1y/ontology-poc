"""Trusted lab generator. No code, fixtures or labels in this module enter the diagnostic process."""

import argparse
import hashlib
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import os
import subprocess
import threading
from tvkb.workspace import save
from tvkb.codegraph import sha

INDEX = b"""#EXTM3U
#EXT-X-VERSION:4
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="g",NAME="en",DEFAULT=YES,AUTOSELECT=YES,LANGUAGE="en",URI="r2.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=1500000,RESOLUTION=320x180,SUBTITLES="g"
r1.m3u8
"""
MEDIA = b"""#EXTM3U
#EXT-X-VERSION:4
#EXT-X-TARGETDURATION:2
#EXT-X-MEDIA-SEQUENCE:1
#EXTINF:2.0,
%s
#EXT-X-ENDLIST
"""


def headers(inc):
    if (inc / "include/gstreamer-1.0").is_dir():
        return [
            "-I" + str(inc / p)
            for p in (
                "include/gstreamer-1.0",
                "include/glib-2.0",
                "lib/x86_64-linux-gnu/glib-2.0/include",
            )
        ]
    import shlex

    return shlex.split(
        subprocess.check_output(["pkg-config", "--cflags", "gstreamer-base-1.0"], text=True)
    )


def record(lab, folder, variant):
    folder.mkdir(mode=0o700)
    inc = lab / "deps/usr"
    client = folder / "capture"
    subprocess.run(
        [
            "cc",
            "-O1",
            "-Wall",
            str(Path(__file__).with_name("capture.c")),
            *headers(inc),
            "-l:libgstreamer-1.0.so.0",
            "-l:libgobject-2.0.so.0",
            "-l:libglib-2.0.so.0",
            "-o",
            str(client),
        ],
        check=True,
    )
    video = folder / "pattern.ts"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=25",
            "-t",
            "2",
            "-an",
            "-c:v",
            "mpeg2video",
            "-g",
            "25",
            "-f",
            "mpegts",
            str(video),
        ],
        check=True,
        timeout=30,
    )
    inputs = {
        "initial": b"WEBVTT",
        "newline": b"WEBVTT\n",
        "letter": b"WEBVTTX",
        "repeat": b"WEBVTT",
        "other": b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nB\n",
    }
    inputs["restore-main"] = inputs["other"]
    payload = {
        "/index.m3u8": INDEX,
        "/r1.m3u8": MEDIA % b"a.bin",
        "/r2.m3u8": MEDIA % b"b.bin",
        "/a.bin": video.read_bytes() if variant != "other" else b"123456",
        "/b.bin": inputs[variant],
    }
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path not in payload:
                self.send_error(404)
                return
            b = payload[self.path]
            self.send_response(200)
            self.send_header(
                "Content-Type",
                "application/vnd.apple.mpegurl"
                if self.path.endswith(".m3u8")
                else "application/octet-stream",
            )
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            requests.append(
                dict(path=self.path, size=len(b), status=200, sha256=hashlib.sha256(b).hexdigest())
            )

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as srv:
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            env = dict(
                HOME=str(folder),
                PATH="/usr/bin:/bin",
                LC_ALL="C",
                XDG_CACHE_HOME=str(folder),
                GST_REGISTRY_1_0=str(folder / "r.bin"),
                GST_PLUGIN_SYSTEM_PATH_1_0=str(lab / "plugins"),
                GST_PLUGIN_PATH_1_0="",
            )
            with (folder / "raw.tsv").open("xb") as log:
                subprocess.run(
                    [str(client), f"http://127.0.0.1:{srv.server_port}/index.m3u8"],
                    env=env,
                    stdout=log,
                    timeout=30,
                    check=True,
                )
        finally:
            srv.shutdown()
            thread.join()
    fields = {}
    mapped = {}
    for row in (folder / "raw.tsv").read_text().splitlines():
        if row.startswith("L\t"):
            path = Path(row[2:])
            if path.resolve().is_relative_to(lab):
                mapped[path.name] = sha(path)
        elif row.startswith("V\t"):
            fields["runtime"] = row[2:]
        elif row.startswith("END\t"):
            _, status, count, element, error = row.split("\t")
            fields.update(status=status, frames=int(count), element=element, error=error)
    for name in ("libgstadaptivedemux2.so", "libgsttypefindfunctions.so"):
        if mapped.get(name) != sha(lab / "plugins" / name):
            raise ValueError(f"not loaded {name}")
    save(
        folder / "record.json",
        dict(**fields, loaded=mapped, requests=requests, raw_sha256=sha(folder / "raw.tsv")),
    )
    print(fields, mapped)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("lab", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument(
        "variant", choices=["initial", "newline", "letter", "repeat", "other", "restore-main"]
    )
    a = p.parse_args()
    os.umask(0o077)
    record(a.lab.resolve(), a.folder.resolve(), a.variant)
