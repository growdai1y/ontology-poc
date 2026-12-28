"""Replay the observed sequence, including the recorded fix, in a new sandbox."""

import os, subprocess, sys, time
from pathlib import Path
from tempfile import mkdtemp

here = Path(__file__).resolve().parent
if not __debug__:
    raise RuntimeError("검증용 실행은 python -O를 지원하지 않습니다.")
if "RUN_HOME" not in os.environ:
    os.environ["RUN_HOME"] = str(Path(mkdtemp(prefix="tvkb-run-", dir=here)) / "session")
from lab import R, out, repo, B, api
from phase_a import main as a_flow
from finish import finish
import show_transfer, initial


def call(cmd, *args):
    subprocess.run([sys.executable, str(here / "case_b.py"), cmd, *args], check=True)


def play():
    if R.exists():
        raise RuntimeError("Select an unused RUN_HOME.")
    print("Run output:", out, flush=True)
    with subprocess.Popen([sys.executable, str(here / "lab.py")]) as worker:
        try:
            for i in range(100):
                if (R / "connection.json").exists():
                    break
                if worker.poll() is not None:
                    raise RuntimeError("Server did not start")
                time.sleep(0.1)
            assert api(B)["total"] == 0
            initial.run()
            a_flow()
            call("setup")
            call("personal", "TV-392")
            call("team")
            call("sample")
            call("trace")
            show_transfer.read()
            call("verify")
            (repo(B) / "controller.py").write_text((here / "controller.fixed.py").read_text())
            call("trace")
            call("sample")
            call("verify")
            finish()
            subprocess.run(
                [sys.executable, str(here / "viewer.py"), str(out), str(R / "review.html")], check=True
            )
        finally:
            if worker.poll() is None:
                worker.terminate()
                try:
                    worker.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait()
                    raise


if __name__ == "__main__":
    play()
