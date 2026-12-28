"""Make the viewer and a silent, time-compressed MP4 of the captured UI and captions."""

import json, sys, shutil, subprocess
from pathlib import Path
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parent
captures = Path(sys.argv[1]).resolve()
folder = Path(sys.argv[2]).resolve()
folder.mkdir(parents=True, exist_ok=True)
html = folder / "tvkb-walkthrough.html"
frames = captures.parent / "frames"
frames.mkdir(exist_ok=True)
scenes = json.loads((captures / "scenes.json").read_text())
assert len(scenes) > 16
subprocess.run([sys.executable, str(root / "viewer.py"), str(captures), str(html)], check=True)
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=shutil.which("chromium"), args=["--no-sandbox"])
    screen = b.new_page(viewport={"width": 1920, "height": 1080})
    screen.set_content(html.read_text(), wait_until="load")
    assert screen.locator(".capture").count() == len(scenes)
    assert screen.evaluate(
        'Array.from(document.querySelectorAll(".capture")).every(i=>i.naturalWidth===1420)'
    )
    for i in range(len(scenes)):
        if i:
            screen.keyboard.press("ArrowRight")
        assert screen.locator("#current").inner_text() == str(i + 1).zfill(2)
        assert screen.locator(".scene:visible h2").inner_text() == scenes[i]["title"]
        assert screen.evaluate("document.documentElement.scrollHeight") <= 1080
        screen.mouse.move(2, 2)
        screen.screenshot(path=frames / f"{i + 1:02}.png")
    screen.keyboard.press("Home")
    screen.locator("#forward").click()
    screen.locator(".scene:visible .enlarge").click()
    assert screen.locator("#zoom").is_visible()
    screen.keyboard.press("Escape")
    screen.set_viewport_size({"width": 390, "height": 844})
    assert screen.evaluate("document.documentElement.scrollWidth") <= 390
    b.close()
print(len(scenes), "steps, zoom, keys, narrow view verified", flush=True)
subprocess.run(
    [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-framerate",
        "1/6",
        "-i",
        str(frames / "%02d.png"),
        "-r",
        "12",
        "-vf",
        "fps=12,format=yuv420p",
        "-c:v",
        "libx264",
        "-threads",
        "4",
        "-preset",
        "veryfast",
        "-crf",
        "12",
        "-movflags",
        "+faststart",
        "-an",
        str(folder / "tvkb-walkthrough.mp4"),
    ],
    check=True,
)
