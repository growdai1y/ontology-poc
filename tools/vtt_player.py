"""Loopback-only HLS. Keep the video, server and playlists identical while varying subtitle bytes."""

import argparse
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import threading

PROBE = Path(__file__).resolve().parents[1] / "showcase/probe"
MASTER = b"""#EXTM3U
#EXT-X-VERSION:4
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="en",DEFAULT=YES,AUTOSELECT=YES,LANGUAGE="en",URI="text.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=1500000,RESOLUTION=320x180,SUBTITLES="subs"
vid.m3u8
"""
PLAYLIST = b"""#EXTM3U
#EXT-X-VERSION:4
#EXT-X-TARGETDURATION:2
#EXT-X-MEDIA-SEQUENCE:1
#EXTINF:2.0,
%s
#EXT-X-ENDLIST
"""
CASES = {
    "header6": b"WEBVTT",
    "lf7": b"WEBVTT\n",
    "invalid7": b"WEBVTTX",
    "crlf8": b"WEBVTT\r\n",
    "cue": b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHello\n",
    "repeat6": b"WEBVTT",
}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def compile_client(folder):
    if (
        shutil.which("pkg-config")
        and not subprocess.run(["pkg-config", "--exists", "gstreamer-1.0"]).returncode
    ):
        args = shlex.split(
            subprocess.check_output(["pkg-config", "--cflags", "--libs", "gstreamer-1.0"], text=True)
        )
    else:
        hdr = PROBE / "headers/usr"
        if not hdr.is_dir():
            raise RuntimeError(
                "Install the matching GStreamer development headers or run sh showcase/probe/build.sh --headers-only"
            )
        args = [
            "-I" + str(hdr / d)
            for d in (
                "include/gstreamer-1.0",
                "include/glib-2.0",
                "lib/x86_64-linux-gnu/glib-2.0/include",
            )
        ]
        args += ["-l:lib" + lib + ".so.0" for lib in ("gstreamer-1.0", "gobject-2.0", "glib-2.0")]
    client = folder / "client"
    subprocess.run(
        ["cc", "-std=c11", "-Wall", str(PROBE / "vtt_player.c"), *args, "-o", str(client)], check=True
    )
    return client


def select_log(raw):
    records = []
    for line in raw.splitlines():
        if "gsthlsdemux-stream.c:" not in line:
            continue
        row = re.search(r"gsthlsdemux-stream.c:(\d+):(\w+):<([^>]+)> (.*)", line)
        if not row:
            continue
        no, fn, stream, msg = row.groups()
        track = "text" if "/text-" in stream else "media" if "variant" in stream else "demux"
        if not (
            msg.startswith("Not enough data to typefind")
            or "Typefind result:" in msg
            or "Could not determine type of stream" in msg
            or ("at_eos:" in msg and "do_typefind:1" in msg)
        ):
            continue
        msg = re.sub(r"http://127.0.0.1:\d+/", "/", re.sub("0x[0-9a-fA-F]+", "<ptr>", msg))
        records.append(
            dict(file="gsthlsdemux-stream.c", line=int(no), function=fn, track=track, text=msg)
        )
    return records


@contextmanager
def experiment(folder):
    folder = folder.resolve()
    folder.mkdir(mode=0o700)
    client = compile_client(folder)
    video = folder / "video.ts"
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
    common = {
        "/master.m3u8": MASTER,
        "/vid.m3u8": PLAYLIST % b"video.ts",
        "/text.m3u8": PLAYLIST % b"subtitle.vtt",
        "/video.ts": video.read_bytes(),
    }
    entries = {}
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            item = entries.get(self.path)
            if item is None:
                self.send_error(404)
                return
            types = {".ts": "video/mp2t", ".vtt": "text/vtt", ".m3u8": "application/vnd.apple.mpegurl"}
            self.send_response(200)
            self.send_header("Content-Type", types[Path(self.path).suffix])
            self.send_header("Content-Length", str(len(item)))
            self.end_headers()
            self.wfile.write(item)
            requests.append(dict(path=self.path, status=200, size=len(item), sha256=sha(item)))

    host = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=host.serve_forever, daemon=True)
    thread.start()

    def measure(key):
        nonlocal entries, requests
        entries = {**common, "/subtitle.vtt": CASES[key]}
        requests = []
        # A clean host runtime keeps the other, Tizen-built core and private proxy settings separate.
        env = dict(
            PATH="/usr/bin:/bin",
            HOME=str(folder),
            XDG_CACHE_HOME=str(folder),
            LC_ALL="C",
            GST_REGISTRY_1_0=str(folder / "registry.bin"),
            GST_DEBUG="*:1,hlsdemux2:7",
            GST_DEBUG_NO_COLOR="1",
        )
        run = subprocess.run(
            [str(client), f"http://127.0.0.1:{host.server_port}/master.m3u8"],
            cwd=folder,
            env=env,
            text=True,
            capture_output=True,
            timeout=18,
            check=True,
        )
        version, termination, count = run.stdout.strip().splitlines()
        status, *details = termination.split("\t")
        events = select_log(run.stderr)
        if status == "timeout" or set(entries) != {r["path"] for r in requests} or not events:
            raise RuntimeError(
                f"{key} 실행 또는 로그 불완전 · {status} · HLS 플러그인과 로컬 HTTP 요청 확인"
            )
        return dict(
            id=key,
            runtime=version,
            frames=int(count),
            status=status,
            details=details,
            events=events,
            requests=list(requests),
            subtitle_hex=CASES[key].hex(),
            client_sha256=sha(client.read_bytes()),
        )

    try:
        yield measure
    finally:
        host.shutdown()
        host.server_close()
        thread.join(2)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    a = cli.parse_args()
    os.umask(0o077)
    with experiment(a.out) as measure:
        for key in CASES:
            result = measure(key)
            (a.out / (key + ".json")).write_text(json.dumps(result, indent=2))
            print(
                key,
                result["runtime"],
                result["status"],
                result["frames"],
                result["details"],
                flush=True,
            )
