"""Standalone live replay driver. Requires the unmodified TVKB repository and public sources."""

import json, time, sys, os, subprocess, shutil, copy, threading, contextlib, hashlib, signal
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from pathlib import Path
from datetime import datetime, UTC
from playwright.sync_api import sync_playwright, expect

HERE = Path(__file__).resolve().parent
R = Path(os.getenv("RUN_HOME", HERE / "session")).resolve()
REPO = Path(os.getenv("TVKB_REPO", HERE.parent)).resolve()
SRC = Path(os.getenv("TVKB_TIZEN_ROOT", REPO.parent / "tizen-input")).resolve()
sys.path.insert(0, str(REPO))
from tvkb import server, workspace
from tvkb.db import Workspace
from tvkb.workspace import save

home = R / "home"
out = R / "record"
os.umask(0o077)
A, B = "dev-a", "dev-b"
TOPIC = "#역재생복귀"
ISSUE_A = "TV-241"
ISSUE_B = "TV-392"
AG = "gstreamer"
TP = "gst-plugins-tizen"


def getjson(f, fallback=None):
    return json.loads(f.read_text()) if f.exists() else fallback


def git(dir, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.check_output(
        [
            "git",
            "-c",
            "user.name=Lab",
            "-c",
            "user.email=lab@example.invalid",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=dir,
        env=env,
        text=True,
    ).strip()


def event(what, **args):
    with (out / "events.jsonl").open("a") as f:
        print(
            json.dumps(
                dict(at=datetime.now(UTC).isoformat(timespec="milliseconds"), activity=what, **args),
                ensure_ascii=False,
            ),
            file=f,
        )


def repo(user):
    return R / user / "lab-player"


def exports(user):
    return R / user / "exports"


def commit(user, name, body, msg):
    d = repo(user)
    (d / name).write_text(body)
    git(d, "add", name)
    git(d, "commit", "-q", "-m", msg)
    sha = git(d, "rev-parse", "HEAD")
    event("local_git", user=user, sha=sha, message=msg)
    return sha


def runprobe(mode, run):
    proc = subprocess.run(
        [HERE / "probe/probe", mode],
        env={**os.environ, "PROBE_TRACE": "1"},
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    d = json.loads(proc.stdout)
    save(out / (run + ".json"), d)
    (out / (run + ".stderr.txt")).write_text(proc.stderr)
    assert (
        d["pcm_equal"]
        and d["input_bytes"] == d["output_bytes"] == 1920
        and d["input_pts_ms"] == d["output_pts_ms"] == 5000
    )
    event("gst_harness", run=run, measured=d)
    return d


def launch():
    runtime = json.loads(
        subprocess.check_output([HERE / "probe/probe", "plain"], stderr=subprocess.PIPE, timeout=15)
    )["runtime"]
    if not sys.platform.startswith("linux") or runtime != "1.26.2":
        raise RuntimeError(
            "이 고정 시연에는 Linux GStreamer 1.26.2가 필요합니다. 별도 측정은 compare.py를 사용하세요."
        )
    if R.exists():
        raise ValueError("Use a fresh RUN_HOME")
    out.mkdir(parents=True)
    save(R / "empty.json", [])
    workspace.init(
        home,
        dict(
            mode="local",
            team="TV 재생 · 실험실",
            inventory=str(R / "empty.json"),
            packages=[dict(name=k, sources=[]) for k in (AG, TP)],
        ),
    )
    cfg = workspace.config(REPO / "examples/tizen10.1.json", SRC)
    cfg["inventory"] = str(SRC / "inventory.json")
    cfg.update(mode="local", team="TV 재생 · 실험실", guide_owner=A, start=cfg["suggestions"][0])
    for rule in cfg["rules"]:
        rule["pinned"] = True
    for u in (A, B):
        workspace.register(home, u)
        exports(u).mkdir(parents=True)
        repo(u).mkdir()
        git(repo(u), "init", "-q")
        commit(u, "ABOUT.md", "Local test player only. No vendor files.\n", "실험용 플레이어 준비")
    for pkg in cfg["packages"]:
        code = pkg["sources"][0]
        pkg["sources"] = []
        key = pkg["name"]
        pkg["status"] = (
            "실행 Linux 1.26.2 · Tizen 코어 미실행"
            if key == AG
            else "공개 audiotp 1.24.11-69 · 실험 입력"
        )
        for u in (A, B):
            pkg["sources"].append(dict(copy.deepcopy(code), owner=u, id=code["id"] + "-" + u))
            dir = exports(u) / key
            dir.mkdir()
            pkg["sources"].append(
                dict(id=u + "-feed-" + key, root=str(dir), owner=u, include=["*.json"])
            )
            if key == AG:
                pkg["sources"].append(
                    dict(id=u + "-git", root=str(repo(u)), owner=u, include=["*.py"], git=True)
                )
    save(R / "reviewed.json", cfg)
    w = Workspace(home)
    count = w.scan()
    assert not count["errors"], count
    port = server.httpd(w, 0, 1)
    stop = threading.Event()
    poll = threading.Thread(target=server.watch, args=(w, 1, stop), daemon=True)
    poll.start()
    save(R / "connection.json", {"base": "http://127.0.0.1:" + str(port.server_port)})
    event(
        "start",
        version=git(REPO, "rev-parse", "HEAD") if (REPO / ".git").exists() else "archive",
        worker_seconds=1,
        profile=cfg["mode"],
        counts=count,
        public_sha256=hashlib.sha256((SRC / TP / "audiotp/src/gstaudiotp.c").read_bytes()).hexdigest(),
    )
    # A background shell can inherit an ignored SIGINT. Always close on parent termination.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    print("PoC server ready", count, flush=True)
    try:
        port.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        poll.join()
        port.server_close()


def base():
    return getjson(R / "connection.json")["base"]


def token(u):
    return getjson(home / "members" / (u + ".json"))["token"]


def api(u, kind="state", **kwargs):
    req = Request(
        base() + "/api/" + kind + "?" + urlencode(kwargs),
        headers={"Authorization": "Bearer " + token(u)},
    )
    with urlopen(req, timeout=10) as fd:
        return json.load(fd)


def state(u, q="", scope="personal"):
    return api(u, q=q, scope=scope, limit=100)


def pick(u, q, title):
    return next(x for x in state(u, q)["items"] if x["title"] == title)


def feed(u, pkg, name, record):
    path = exports(u) / pkg / (name + ".json")
    save(path, record)
    event("export", user=u, source=str(path.relative_to(R)), record=record)


def wait(u, q, predicate, label):
    t = time.monotonic()
    while time.monotonic() - t < 16:
        d = state(u, q)
        if predicate(d):
            event(
                "watch_observed",
                user=u,
                point=label,
                q=q,
                revision=d["revision"],
                records=d["total"],
                files=d["stats"]["files"],
                elapsed_ms=round(1000 * (time.monotonic() - t)),
            )
            return d
        time.sleep(0.13)
    raise RuntimeError((label, q, d["total"], [r["title"] for r in d["items"]]))


@contextlib.contextmanager
def browsers():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"), args=["--no-sandbox"])
        expect.set_options(timeout=16000)
        pages = {}
        for u in (A, B):
            ctx = browser.new_context(
                viewport={"width": 1420, "height": 840}, locale="ko-KR", timezone_id="Asia/Seoul"
            )
            p = ctx.new_page()
            p.set_default_timeout(16000)
            p.goto(base() + "/#token=" + token(u))
            expect(p.locator("#user")).to_have_text(u)
            assert "#" not in p.url
            pages[u] = p
        try:
            yield pages[A], pages[B]
        finally:
            browser.close()


def search(p, q, team=False):
    p.bring_to_front()
    wanted = "팀 지식" if team else "개인 지식"
    if p.locator("#scope-title").inner_text() != wanted:
        p.locator("#team-view" if team else "#personal").click()
        expect(p.locator("#scope-title")).to_have_text(wanted)
    p.locator("#q").fill(q)
    p.locator("#q").press("Enter")
    expect(p.locator("#filter-info")).to_contain_text(q)


def choose(p, title):
    p.locator("#results").get_by_text(title, exact=True).first.click()
    expect(p.locator("#detail h2")).to_have_text(title)


def approve(p, title, text, issue, *, draft=False, preview=False):
    search(p, issue)
    choose(p, title)
    p.get_by_role("button", name="팀에 공유", exact=True).click()
    if draft:
        expect(p.locator("#draft-notice")).to_be_visible()
        expect(p.locator("#statement")).to_have_value(text)
        if preview:
            assert state(B, TOPIC, "team")["total"] == 0
            shot(
                p,
                "사람 · 공개 범위",
                "자동 초안은 승인 전까지 개인에게만 보인다",
                "시험에서 내보낸 조건과 관측 필드로 초안을 만들었다. A는 공개할 수치, 적용 범위, 민감 정보 유무를 확인하고 수정하거나 취소할 수 있다. 화면의 승인은 시연용으로 재생한다.",
                "초안 생성 · 팀 공개 0건",
                editor=True,
            )
    elif p.locator("#statement").input_value() != text:
        p.locator("#statement").fill(text)
    p.locator("#save").click()
    expect(p.locator("#detail .info")).to_contain_text(text)
    event(
        "explicit_approval", actor=p.locator("#user").inner_text(), statement=text, source_title=title
    )


def shot(p, stage, title, note, metric, editor=False):
    u = p.locator("#user").inner_text()
    team = p.locator("#scope-title").inner_text() == "팀 지식"
    q = p.locator("#q").input_value()
    p.mouse.move(10, 600)
    p.wait_for_timeout(330)
    assert editor == p.locator("#edit").is_visible()
    path = out / "scenes.json"
    scenes = getjson(path, [])
    i = len(scenes) + 1
    snap = state(u, q, "team" if team else "personal")
    text = p.locator("#coverage" if p.locator("#coverage").is_visible() else "#explore").inner_text()
    if editor:
        text += "\n" + p.locator("#edit").inner_text() + "\n" + p.locator("#statement").input_value()
    assert token(u) not in text
    if team:
        assert "PRIVATE-" not in text + str(snap)
        assert not any("path" in r or "body" in r for r in snap["items"])
    p.screenshot(path=out / f"{i:02}.png")
    record = dict(
        actor="A" if u == A else "B",
        stage=stage,
        title=title,
        note=note,
        metric=metric,
        image=f"{i:02}.png",
        revision=snap["revision"],
    )
    scenes.append(record)
    save(path, scenes)
    event(
        "browser",
        user=u,
        team=team,
        revision=snap["revision"],
        hits=snap["total"],
        q=q,
        screen=i,
        title=title,
    )
    save(
        out / f"{i:02}-query.json",
        dict(
            user=u,
            scope="team" if team else "personal",
            q=q,
            revision=snap["revision"],
            total=snap["total"],
            items=[
                {
                    k: v
                    for k, v in r.items()
                    if k in ("package", "id", "title", "kind", "run", "build", "statement")
                }
                for r in snap["items"]
            ],
            answer=snap["answer"],
            screen_text=text,
        ),
    )
    print(f"{i:02} · {u} · rev {snap['revision']} · {title}", flush=True)


if __name__ == "__main__":
    launch()
