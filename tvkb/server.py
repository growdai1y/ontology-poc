"""Loopback-only HTTP API. The operator owns the workspace and its local accounts."""

import hmac
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from . import query
from .workspace import check_user

STATIC = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}


def token(w, user):
    path = w.home / "members" / (check_user(user) + ".json")
    return json.loads(path.read_text(encoding="utf8"))["token"]


def authenticate(w, auth):
    if not auth.isascii() or not auth.startswith("Bearer "):
        return None
    for member in (w.home / "members").glob("*.json"):
        if hmac.compare_digest(auth[7:], token(w, member.stem)):
            return member.stem
    return None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body, mime="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self):
        host = "127.0.0.1:" + str(self.server.server_port)
        if (
            self.headers.get("Host") != host
            or self.headers.get("Origin", "http://" + host) != "http://" + host
        ):
            return self.reply(403, {"error": "로컬 주소를 확인하세요"})
        url = urlsplit(self.path)
        route = url.path
        post = self.command == "POST"
        if not post and route in STATIC:
            filename, mime = STATIC[route]
            return self.reply(200, (Path(__file__).parent / "web" / filename).read_bytes(), mime)
        if not route.startswith("/api/"):
            return self.reply(404, {"error": "경로가 없습니다"})
        w = self.server.workspace
        user = authenticate(w, self.headers.get("Authorization", ""))
        if user is None:
            return self.reply(401, {"error": "사용자 확인 필요"})
        if post:
            length = int(self.headers.get("Content-Length", "0"))
            if not (
                0 < length <= 16384
                and self.headers.get_content_type() == "application/json"
                and self.headers.get("X-TVKB") == "1"
            ):
                return self.reply(400, {"error": "요청 형식 오류"})
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("객체 형식이 필요합니다")
            result = {"ok": True}
            if route == "/api/scan":
                w.scan()
            elif route == "/api/add":
                result["id"] = w.add(user, data)
            elif route in ("/api/share", "/api/revoke"):
                if route == "/api/share" and not isinstance(data.get("statement"), str):
                    raise ValueError("공유할 문구가 필요합니다")
                w.grant(
                    user,
                    data["id"],
                    data["version"],
                    data["statement"] if route == "/api/share" else None,
                )
            else:
                return self.reply(404, {"error": "동작이 없습니다"})
        else:
            data = dict(parse_qsl(url.query, max_num_fields=12))
            if route == "/api/revision":
                result = {"revision": query.revision(w)}
            elif route == "/api/state":
                args = {
                    k: data[k]
                    for k in ("q", "package", "kind", "scope", "offset", "limit")
                    if k in data
                }
                result = query.state(w, user, interval=self.server.interval, **args)
            elif route == "/api/item":
                result = query.item(w, user, data["id"], data.get("scope", "personal"))
            elif route == "/api/inventory":
                result = query.inventory(w, user, data.get("q", ""), data.get("offset", 0))
            else:
                return self.reply(404, {"error": "조회 경로가 없습니다"})
        self.reply(200, result)

    def do_GET(self):
        self.connection.settimeout(15)
        try:
            self.dispatch()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (ValueError, KeyError, TypeError, OverflowError, UnicodeError) as ex:
            self.reply(
                400,
                {
                    "error": str(ex)[:130]
                    if type(ex) is ValueError
                    else "요청 또는 입력 자료를 확인하세요"
                },
            )
        except Exception:  # noqa: BLE001 - never echo internal or private error details
            self.reply(500, {"error": "로컬 설정과 자료원 상태를 확인하세요"})

    do_POST = do_GET


def httpd(w, port, interval):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.workspace = w
    server.interval = interval
    return server


def watch(w, interval, stop, verbose=False):
    while interval and not stop.wait(interval):
        try:
            result = w.scan()
            if verbose and any(result[k] for k in ("added", "changed", "removed", "errors")):
                print(json.dumps(result), flush=True)
        except Exception as exc:  # noqa: BLE001 - retry the next tick after a failed scan
            print(
                "수집 중단 · 설정과 자료원 확인 필요", type(exc).__name__, file=sys.stderr, flush=True
            )


def serve(w, user, port, interval):
    with httpd(w, port, interval) as server:
        stop = threading.Event()
        worker = threading.Thread(target=watch, args=(w, interval, stop), daemon=True)
        worker.start()
        print(f"사용자 {user} · 이 주소와 토큰은 공유하지 마세요. 종료 Ctrl+C", flush=True)
        print(f"http://127.0.0.1:{server.server_port}/#token={token(w, user)}", flush=True)
        try:
            server.serve_forever()
        finally:
            stop.set()
            worker.join()
