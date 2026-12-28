"""Package an ordered, local TVKB capture log as one offline HTML document."""

from __future__ import annotations

import argparse
import base64
import html
import json
from pathlib import Path

SCOPE = "Linux GStreamer 1.26.2 + Tizen 10.1 공개 audiotp · 실험용 입력 · TV 실기기 미검증"
ACTORS = {"A": "개발자 A 역할", "B": "개발자 B 역할", "팀": "팀"}


def esc(s):
    return html.escape(str(s), quote=True)


def scene(root, record, i):
    actor = record["actor"]
    person = ACTORS[actor]
    key = {"A": "a", "B": "b", "팀": "team"}[actor]
    path = (root / record["image"]).resolve()
    if not path.is_relative_to(root):
        raise ValueError("입력 디렉터리 밖의 캡처를 사용할 수 없습니다.")
    png = path.read_bytes()
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"PNG 캡처가 아닙니다. {path.name}")
    source = base64.b64encode(png).decode("ascii")
    stage, title, note, metric = (esc(record[k]) for k in ("stage", "title", "note", "metric"))
    revision = int(record["revision"])
    return f"""
    <article id="step-{i}" class="scene {key}" aria-label="{i}단계 · {person} · {stage}">
      <div class="story">
        <div class="byline">
          <span class="avatar">{actor}</span>
          <span>{person if actor != "팀" else "팀 지식"}</span>
          <span class="sep"></span><span class="stage">{stage}</span>
        </div>
        <h2>{title}</h2>
        <p class="note">{note}</p>
        <div class="metric">{metric}</div>
      </div>
      <figure>
        <figcaption>
          <span><svg><use href="#camera"/></svg>실행 캡처 <b>·</b> 변경 번호 {revision}</span>
          <button class="enlarge" title="원본 화면 열기 (F)"><svg><use href="#expand"/></svg>크게 보기</button>
        </figcaption>
        <img class="capture" src="data:image/png;base64,{source}" alt="{i}단계 · {person} · {title}" />
      </figure>
    </article>"""


HEADER = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<title>개발 지식 인계 · 실행 기록 다시보기</title>
<style>
:root {
  --ink:#122236; --dim:#566579; --border:#d4dce5; --canvas:#f4f6f9;
  --gap:clamp(24px,3.1vw,64px); --col:clamp(310px,24.5vw,430px);
  --rail:#116c61; --accent:#126455; --tint:#e1efe9;
  font-family:"Pretendard","Noto Sans KR","Noto Sans CJK KR","Apple SD Gothic Neo","Malgun Gothic",sans-serif;
  color:var(--ink); background:var(--canvas); font-size:16px; word-break:keep-all; overflow-wrap:anywhere;
  font-synthesis:none;
}
*{box-sizing:border-box}
body{margin:0;padding:0 3.25vw}
button{color:inherit;display:inline-flex;align-items:center;justify-content:center;gap:7px;padding:0;
  border:none;background:none;font:inherit;cursor:pointer;touch-action:manipulation;}
button:focus-visible,img:focus-visible{outline:3px solid #0868d3;outline-offset:4px}
button:disabled{opacity:.3;cursor:default}
button:not(:disabled):hover{color:#146bca}
svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex:none}
.symbols{position:absolute;width:0;height:0;overflow:hidden}
.shell{max-width:min(1760px,max(966px,calc((100dvh - 262px)*1.69 + var(--col) + var(--gap))));margin:auto;
  min-height:100vh;min-height:100dvh;display:flex;flex-direction:column;justify-content:center}
header{display:flex;justify-content:space-between;align-items:center;padding:18px 0 15px;gap:14px;
  border-bottom:1px solid var(--border)}
h1{font-size:18px;margin:0;display:flex;align-items:center;gap:13px;letter-spacing:-.5px}
.mark{width:30px;height:30px}
.brand{font-family:Arial,sans-serif;font-size:19px;letter-spacing:-.6px}
.sep{height:14px;width:1px;display:inline-block;background:var(--border);flex:none}
.replay{font-size:13px;color:#415368;display:flex;align-items:center;gap:7px}
.replay svg{width:16px;height:16px}
.scene{display:grid;grid-template-columns:var(--col) minmax(0,1fr);gap:var(--gap);
  align-items:center;padding:12px 0 22px}
.a{--accent:#1957ad;--tint:#e3edfc}
.b{--accent:#00695c;--tint:#d8f0e9}
.team{--accent:#7043a3;--tint:#efe6fa}
.story{padding-top:14px}
.byline,.byline>span,figcaption,figcaption span,.metric{display:flex;align-items:center}
.byline{gap:10px;font-size:14px;font-weight:700;color:var(--accent)}
.byline .stage{color:var(--dim);font-weight:500}
.avatar{background:var(--accent);color:white;width:29px;height:29px;border-radius:50%;
  font-size:14px;justify-content:center;flex:none}
h2{font-size:clamp(25px,2.13vw,40px);line-height:1.4;font-weight:700;
  letter-spacing:-.04em;margin:22px 0 16px;text-wrap:balance}
.note{font-size:clamp(15px,1.11vw,20px);white-space:pre-line;line-height:1.8;margin:0;
  color:#405168;letter-spacing:-.018em}
.metric{font-size:clamp(16px,1.16vw,21px);font-weight:700;color:var(--accent);letter-spacing:-.01em;
  padding:15px 18px;margin-top:24px;background:var(--tint);border-radius:10px;line-height:1.55}
figure{margin:0;min-width:0}
figcaption{color:var(--dim);font-size:13px;justify-content:space-between;gap:12px;min-height:37px}
figcaption span{gap:8px}
figcaption b{font-weight:400;color:#8c99a9}
figcaption svg{width:16px;height:16px}
.enlarge{font-size:13px;font-weight:600;color:#33475d;padding:6px 0 6px 6px}
.capture{display:block;width:100%;height:auto;aspect-ratio:1420/840;object-fit:contain;background:white;
  box-shadow:0 0 0 1px #d9e1ea,0 5px 15px #1f3d6314;cursor:zoom-in}
.transport{display:grid;grid-template-columns:auto 1fr auto;gap:12px 24px;align-items:center}
.rail{display:flex;gap:4px;grid-column:1/-1}
.tick{height:21px;flex:1;position:relative;border-radius:5px}
.tick:before{content:"";width:100%;height:5px;background:#cfd8e3;border-radius:3px}
.tick.done:before{background:var(--accent);opacity:.6}
.tick[aria-current]:before{background:var(--accent);height:8px;border-radius:4px}
.tick:hover:before{background:var(--accent)}
.index{display:flex;align-items:baseline;gap:7px;font-family:Arial,sans-serif;font-size:14px;
  color:var(--dim);font-variant-numeric:tabular-nums}
.index strong{font-size:24px;color:var(--ink);font-weight:700}
.steps{display:flex;gap:18px;align-items:center;justify-content:center}
.step{font-size:14px;padding:9px 4px;font-weight:600}
.play{border-radius:24px;background:#132841;color:white;font-size:14px;font-weight:600;padding:11px 17px;min-width:125px}
.play:not(:disabled):hover{background:#214568;color:white}
.play svg{width:16px;height:16px}
.hint{font-size:12px;color:var(--dim);display:flex;gap:5px;align-items:center}
kbd{padding:1px 5px;border:1px solid var(--border);border-radius:4px;background:white;font:inherit}
footer{display:flex;align-items:center;justify-content:space-between;gap:6px 20px;flex-wrap:wrap;
  padding:13px 0 16px;margin-top:14px;color:var(--dim);font-size:12px;line-height:1.6;border-top:1px solid var(--border)}
dialog{width:98vw;height:98dvh;max-width:none;max-height:none;background:#101e31;color:white;padding:0;
  border-radius:10px;border:none;overflow:hidden}
dialog[open]{display:flex;flex-direction:column}
dialog::backdrop{background:#091526e8}
.dialog-bar{display:flex;align-items:center;justify-content:space-between;padding:8px 16px;font-size:14px;gap:10px}
.dialog-bar button{color:white;font-size:14px;padding:8px;white-space:nowrap}
.dialog-bar button:hover{color:#96d9ff}
.dialog-bar strong{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-right:auto}
.viewport{flex:1;min-height:0;overflow:auto;display:flex;align-items:flex-start}
.viewport img{width:100%;height:100%;object-fit:contain;cursor:zoom-in;margin:auto;flex:none}
.viewport.actual img{width:auto;height:auto;cursor:zoom-out}
body:has(dialog[open]){overflow:hidden}
[hidden]{display:none!important}
.sr{position:absolute;left:-10000px;width:1px;height:1px;overflow:hidden}
@media(max-height:780px) and (min-width:961px){
  .shell{max-width:max(930px,calc((100dvh - 232px)*1.69 + var(--col) + var(--gap)))}
  header{padding:11px 0 10px}.scene{padding:7px 0 14px}.transport{row-gap:6px}
  h2{font-size:clamp(24px,1.98vw,32px);margin:14px 0}
  .note{line-height:1.65;font-size:15px}.metric{margin-top:17px;padding:12px}
  footer{margin-top:10px;padding:9px 0}
}
@media(max-width:960px){
  body{padding:0 4vw}.shell{max-width:790px;justify-content:flex-start}
  .scene{grid-template-columns:1fr;gap:10px;padding:14px 0 10px}
  .story{padding:0}h2{margin:10px 0;line-height:1.36;font-size:24px}
  .note{font-size:15px;line-height:1.6}
  .metric{font-size:15px;padding:10px 13px;margin-top:12px}
  .hint{display:none}.transport{grid-template-columns:auto 1fr;gap:6px}
  .steps{justify-content:flex-end;gap:14px}.transport{position:sticky;bottom:0;background:var(--canvas);padding:9px 0}
  footer{margin-top:3px}.index{font-size:13px}.index strong{font-size:20px}
}
@media(max-width:580px){
  .brand,h1 .sep{display:none}h1{font-size:16px;gap:8px}
  .mark{width:24px;height:24px}header{padding:13px 0}.replay{font-size:12px}
  .steps{gap:6px}.step{font-size:13px;gap:0}.play{font-size:13px;min-width:auto;padding:10px}
  .rail{gap:3px}.index{gap:4px}.byline{font-size:13px}.avatar{width:25px;height:25px}
  .dialog-bar{gap:0;padding:6px 8px}.dialog-bar button{font-size:12px}
}
@media print{
  .scene[hidden]{display:grid!important}.transport,.enlarge,.replay{display:none}
  .scene{break-inside:avoid;grid-template-columns:1fr}.shell{max-width:100%}
  body{background:white}
}
</style>
<noscript><style>.transport,.enlarge{display:none}.capture{cursor:default}</style></noscript>
</head>
<body>
<svg class="symbols" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
<symbol id="camera" viewBox="0 0 24 24"><rect x="3" y="6" width="18" height="14" rx="2"/><path d="M8 6l2-3h4l2 3"/><circle cx="12" cy="13" r="3.5"/></symbol>
<symbol id="expand" viewBox="0 0 24 24"><path d="M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5"/></symbol>
<symbol id="previous" viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></symbol>
<symbol id="next" viewBox="0 0 24 24"><path d="M9 5l7 7-7 7"/></symbol>
<symbol id="play" viewBox="0 0 24 24"><path d="M6 4l14 8-14 8z" fill="currentColor"/></symbol>
<symbol id="pause" viewBox="0 0 24 24"><path stroke-width="4" d="M7 5v14m10-14v14"/></symbol>
<symbol id="close" viewBox="0 0 24 24"><path d="M5 5l14 14M19 5L5 19"/></symbol>
<symbol id="clock" viewBox="0 0 24 24"><path d="M3 12a9 9 0 1 0 2-5M3 3v5h5M12 7v5l4 2"/></symbol>
</svg>
<div class="shell">
<header>
  <h1><svg class="mark" viewBox="0 0 32 32" aria-hidden="true">
    <rect x="2" y="2" width="20" height="20" rx="5" stroke="none" fill="#245dbe"/>
    <rect x="10" y="10" width="20" height="20" rx="5" stroke="none" fill="#0b8277"/>
    <path d="M9 12h7v7m-7 0 7-7" stroke="white" stroke-width="2"/>
  </svg><span class="brand">TV Knowledge</span><span class="sep"></span>최초 수집부터 팀 인계까지</h1>
  <div class="replay"><svg><use href="#clock"/></svg>역할·승인 재연 · 실행 기록</div>
</header>
<main>"""

FOOT = (
    """
</main>
<nav class="transport" aria-label="기록 이동">
  <div id="rail" class="rail" aria-label="단계 선택"></div>
  <div class="index"><strong id="current"></strong> / <span id="count"></span></div>
  <div class="steps">
    <button class="step" id="prev" title="이전 단계 (←)"><svg><use href="#previous"/></svg>이전</button>
    <button class="play" id="auto" title="장면당 8초씩 재생 (스페이스)"><svg><use href="#play"/></svg><span>자동 재생</span></button>
    <button class="step" id="forward" title="다음 단계 (→)">다음<svg><use href="#next"/></svg></button>
  </div>
  <div class="hint"><kbd>←</kbd><kbd>→</kbd> 단계 이동</div>
  <span class="sr" id="status" aria-live="polite"></span>
</nav>
<footer><span>"""
    + SCOPE
    + """</span><span>실험용 플레이어와 두 개발자 역할을 재연했습니다.</span></footer>
</div>
<dialog id="zoom" aria-label="실행 화면 크게 보기">
<div class="dialog-bar"><strong id="zoomtitle"></strong>
<button id="fit">원본 크기</button><button id="close">닫기<svg><use href="#close"/></svg></button></div>
<div class="viewport"><img id="full" alt=""></div>
</dialog>
<script>
const $ = id => document.getElementById(id);
const scenes = [...document.querySelectorAll(".scene")];
const digits = i => String(i).padStart(2,"0");
let index = 0, timer = null;
$("count").textContent = digits(scenes.length);
const ticks = scenes.map((scene,i) => {
  const tick = document.createElement("button");
  tick.className = "tick " + scene.classList[1];
  tick.title = scene.getAttribute("aria-label");
  tick.setAttribute("aria-label",tick.title);
  tick.addEventListener("click",()=>jump(i));
  $("rail").append(tick);
  scene.querySelector(".enlarge").onclick = () => enlarge(i);
  scene.querySelector(".capture").onclick = () => enlarge(i);
  return tick;
});
function show(i) {
  index = Math.max(0,Math.min(i,scenes.length-1));
  scenes.forEach((scene,k) => {
    scene.hidden = k!==index;
    ticks[k].classList.toggle("done",k<index);
    if(k===index) ticks[k].setAttribute("aria-current","step");
    else ticks[k].removeAttribute("aria-current");
  });
  $("current").textContent = digits(index+1);
  $("prev").disabled = index===0;
  $("forward").disabled = index===scenes.length-1;
  $("status").textContent = scenes[index].getAttribute("aria-label") + " · " + scenes[index].querySelector("h2").textContent;
  if(index===scenes.length-1) stop();
}
function stop() {
  clearInterval(timer); timer=null;
  $("auto").querySelector("span").textContent = "자동 재생";
  $("auto").querySelector("use").setAttribute("href","#play");
}
function jump(i) {
  stop(); show(i);
  if(window.scrollY>0) window.scrollTo(0,0);
}
function toggle() {
  if(timer!==null) return stop();
  if(index===scenes.length-1) show(0);
  $("auto").querySelector("span").textContent = "일시정지";
  $("auto").querySelector("use").setAttribute("href","#pause");
  timer = setInterval(()=>show(index+1),8000);
}
function enlarge(i) {
  stop();
  const img = scenes[i].querySelector(".capture");
  $("full").src=img.src; $("full").alt=img.alt;
  $("zoomtitle").textContent=img.alt;
  $("full").parentNode.classList.remove("actual");
  $("fit").textContent="원본 크기";
  $("zoom").showModal();
}
$("fit").onclick = $("full").onclick = () => {
  $("fit").textContent = $("full").parentNode.classList.toggle("actual") ? "화면 맞춤":"원본 크기";
};
$("close").onclick = ()=>$("zoom").close();
$("auto").onclick = toggle;
$("auto").disabled=scenes.length<2;
$("prev").onclick = ()=>jump(index-1);
$("forward").onclick = ()=>jump(index+1);
document.addEventListener("visibilitychange",()=>{if(document.hidden) stop()});
document.addEventListener("keydown",e=>{
  if(e.altKey||e.ctrlKey||e.metaKey||$("zoom").open) return;
  if(e.key==="ArrowLeft") jump(index-1);
  else if(e.key==="ArrowRight") jump(index+1);
  else if(e.key==="Home") jump(0);
  else if(e.key==="End") jump(scenes.length-1);
  else if(e.key.toLowerCase()==="f") enlarge(index);
  else if(e.key===" " && e.target.tagName!=="BUTTON" && scenes.length>1) toggle();
  else return;
  e.preventDefault();
});
show(0);
</script>
</body></html>"""
)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    root = args.input.resolve()
    records = json.loads((root / "scenes.json").read_text(encoding="utf-8"))
    if not isinstance(records, list) or not records:
        cli.error("최소 한 개의 장면이 필요합니다.")
    content = "".join(scene(root, row, i) for i, row in enumerate(records, 1))
    args.output.write_text(HEADER + content + FOOT, encoding="utf-8")
    print(f"{len(records)}개 장면 · {args.output}")


if __name__ == "__main__":
    main()
