"use strict";
// Same-origin, server-authorized reads. Untrusted source material is rendered as text only.
const $ = id => document.getElementById(id);
const kinds = {
  feature: "기능", spec: "사양", code: "코드", config: "설정", build: "빌드",
  change: "변경", issue: "이슈", log: "로그", test: "시험", review: "리뷰",
  decision: "판단", note: "메모",
};
const actions = {
  add: "추가", update: "갱신", delete: "삭제", remove: "제거",
  share: "공유", revoke: "철회", skip: "제외", error: "오류", scan: "수집",
};
const paths = {
  library:"M4 4v16m5-16v16M13 5l4-1 4 15-4 1z",
  people:"M15 21v-2a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v2M8.5 3a4 4 0 1 0 .01 8 4 4 0 1 0-.01-8M16 4a4 4 0 0 1 0 7m1 3a6 6 0 0 1 5 6",
  pulse:"M2 12h5l3-8 4 16 3-8h5",
  box:"M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10M7 5l9 5",
  help:"M12 2a10 10 0 1 0 .01 20A10 10 0 1 0 12 2M9 9a3 3 0 1 1 4 3c-1 .4-1 1-1 2m0 3v.2",
  out:"M10 4H4v16h6m6-13 5 5-5 5m5-5H8",
  menu:"M3 5h18M3 12h18M3 19h18",
  search:"M10.5 3a7.5 7.5 0 1 0 .01 15A7.5 7.5 0 0 0 10.5 3M16 16l5 5",
  close:"m6 6 12 12M6 18 18 6",
  sync:"M4 11a8 8 0 0 1 14-5l2 2V3m0 5h-5m5 5a8 8 0 0 1-14 5l-2-2v5m0-5h5",
  plus:"M12 4v16M4 12h16",
  left:"M15 5l-7 7 7 7",
  right:"M9 5l7 7-7 7",
  clock:"M12 3a9 9 0 1 0 .01 18A9 9 0 0 0 12 3M12 7v6l4 2",
  link:"M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2m3 6a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2",
  source:"M10 3H5v18h14V8l-5-5h-4m4 0v6h5M8 13h8M8 17h6",
  copy:"M8 8h12v13H8zM4 17V3h12",
  branch:"M6 3v12m0-4c8 0 12-1 12-5M6 15a3 3 0 1 0 .01 6A3 3 0 1 0 6 15M18 2a2 2 0 1 0 .01 4A2 2 0 1 0 18 2",
  target:"M12 3a9 9 0 1 0 .01 18A9 9 0 0 0 12 3M12 8a4 4 0 1 0 .01 8A4 4 0 0 0 12 8M12 1v4m0 14v4M1 12h4m14 0h4",
};
function el(name, cls="", value="") {
  const node = document.createElement(name);
  node.className = cls;
  node.textContent = value;
  return node;
}
function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg"), path = document.createElementNS(ns, "path");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "icon");
  path.setAttribute("d", paths[name]);
  svg.append(path);
  return svg;
}
document.querySelectorAll("[data-icon]").forEach(node => node.prepend(icon(node.dataset.icon)));
function button(label, cls, callback, glyph) {
  const b=el("button",cls,label);
  b.type="button";
  b.onclick=callback;
  if (glyph) b.prepend(icon(glyph));
  return b;
}
function empty(glyph, title, desc) {
  const e=el("div","empty");
  e.append(icon(glyph),el("h3","",title),el("p","",desc));
  return e;
}
function section(glyph, title) {
  const part=el("section","section"), h=el("h3","",title);
  h.prepend(icon(glyph)); part.append(h);
  return part;
}
function pill(text, tone="") {return el("span","tag "+tone,text)}
function count(n) {return Number(n||0).toLocaleString("ko-KR")}
function bytes(n) {
  if(n >= 1048576) return (n/1048576).toFixed(2)+" MB";
  if(n >= 1024) return (n/1024).toFixed(1)+" KB";
  return count(n)+" B";
}
function date(value) {
  if(!value) return "기록 없음";
  const d=new Date(value);
  return Number.isNaN(+d) ? String(value) : d.toLocaleString("ko-KR", {
    month:"short",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false,
  });
}
function fillOptions(id, pairs) {
  $(id).replaceChildren(...pairs.map(([value,label])=>new Option(label,value)));
}
fillOptions("kind",[["","전체 유형"],...Object.entries(kinds)]);
fillOptions("new-kind",Object.entries(kinds));

const limit=60, secretKey="tvkb-access";
let token="", page="personal", scope="personal", pkg="", query="", kind="", offset=0;
let data=null, current=null, focusID=null, trail=[], formRecord=null, editMode="";
let version=0, itemVersion=0, invVersion=0, timer, scanBusy=false, polling=false;
let inventoryQuery="", inventoryStart=0;
const suggestionID=Symbol("answer");
function notify(message) {
  $("toast").textContent=message;
  $("toast").hidden=false;
  clearTimeout(timer);timer=setTimeout(()=>$("toast").hidden=true,3500);
}
function remember(v) {
  token=v;
  try {if (v) sessionStorage.setItem(secretKey,v); else sessionStorage.removeItem(secretKey)} catch {}
}
function closeEditor() {
  $("edit").close();
  $("editor").reset();
  $("draft-notice").hidden=true;
  for(const id of ["target","edit-error","new-package"]) $(id).replaceChildren();
  formRecord=null;
}
function lock(message="") {
  ++version; ++itemVersion; ++invVersion;
  remember(""); closeEditor(); $("guide").close(); hideMenu();
  data=null; current=null; focusID=null; trail=[];
  page=scope="personal"; pkg=query=kind=inventoryQuery=""; offset=inventoryStart=0;
  for (const id of ["detail","results","coverage","suggest","packages","user","team","target","toast","filter-info","page-error","avatar"]) $(id).replaceChildren();
  $("toast").hidden=true;
  $("q").value=$("kind").value=$("token").value="";
  $("workspace").hidden=true;
  $("gate").hidden=false;
  $("login-error").textContent=message;
  $("token").focus();
}
async function api(path,params={},post=false) {
  const auth=token;
  const options={headers:{"Content-Type":"application/json",Authorization:"Bearer "+auth,"X-TVKB":"1"},cache:"no-store",redirect:"error"};
  if(post) {
    options.method="POST";
    options.body=JSON.stringify(params);
  }
  const suffix=post ? "" : "?"+new URLSearchParams(params);
  const res=await fetch("/api/"+path+suffix,options);
  if (res.status===401 && token===auth) {
    lock("접속 토큰이 올바르지 않거나 만료됐습니다.");
    throw Error("인증 필요");
  }
  const json=await res.json();
  if(!res.ok || json.error) throw Error(json.error||"요청에 실패했습니다.");
  if(!token || token!==auth) throw Error("접속이 종료됐습니다.");
  return json;
}
function onError(err) {
  if(!token) return;
  ++version; ++itemVersion; ++invVersion;
  $("page-error").textContent="자료를 확인할 수 없습니다. "+err.message;
  $("workspace").hidden=false; $("gate").hidden=true;
  $("explore").hidden=$("coverage").hidden=true;
  $("error-panel").hidden=false;
  for (const id of ["results","detail","coverage","packages","suggest"]) $(id).replaceChildren();
  $("scan").hidden=$("add").hidden=true;
  current=data=null;
  if(editMode!=="add") closeEditor();
}
function labelOf(name) {return data?.packages?.find(p=>p.name===name)?.label||name}
function active(btn,yes) {
  btn.classList.toggle("active",yes);
  btn.setAttribute("aria-pressed",String(yes));
}
function packageButtons() {
  const box=$("packages");
  box.replaceChildren();
  const all=button("전체 패키지","",()=>selectPackage(""),"box");
  active(all,!pkg);box.append(all);
  data.packages.forEach((p,i)=>{
    const b=button(p.label||p.name,"",()=>selectPackage(p.name));
    b.prepend(el("span","dot c"+i%4)); b.title=p.status||p.name;
    active(b,p.name===pkg); box.append(b);
  });
}
function renderShell() {
  const status=page==="status", team=scope==="team";
  $("workspace").hidden=false; $("gate").hidden=true;
  $("error-panel").hidden=true;
  $("explore").hidden=status; $("coverage").hidden=!status;
  $("package-nav").hidden=status;
  $("scan").hidden=team; $("add").hidden=team||!data.packages.length;
  $("team").textContent=data.team;
  $("user").textContent=data.user;
  $("avatar").textContent=(data.user||"?").charAt(0).toUpperCase();
  $("mode").textContent=({demo:"시연 자료",public:"공개 자료",local:"로컬"})[data.mode]||data.mode;
  $("mode").classList.toggle("demo",data.mode==="demo");
  for (const [id,p] of [["personal","personal"],["team-view","team"],["status","status"]]) active($(id),page===p);
  $("scope-title").textContent=team?"팀 지식":"개인 지식";
  $("q").placeholder=team ? "승인된 문구 검색":"증상, 함수명, 이슈 번호로 검색";
  $("kind").hidden=team;
  $("kind").value=kind;
  $("clear").hidden=!$("q").value;
  packageButtons();
  const examples=data.suggestions||[];
  $("suggest").hidden=true;
  $("suggest").replaceChildren(el("span","","검색 예시"),...examples.map(q=>button(q,"",()=>search(q))));
}
function pathFor(rec) {
  if(!rec.path) return "";
  const relative=rec.facts?.["위치"]==="최근 구간 기준 상대 행" ? " · 최근 구간 상대 행 " : ":";
  const line=rec.line ? relative+rec.line+(rec.end_line>rec.line?"–"+rec.end_line:""):"";
  return rec.path+line;
}
function kindTag(item) {
  return scope==="team" ? pill("승인 문구","good"):pill(kinds[item.kind]||item.kind||"기록",item.kind||"");
}
function titleOf(item) {
  return scope==="team" ? item.statement||item.body||item.title : item.title||item.body;
}
function entry(item,id,answer=false) {
  const b=button("","entry",()=>{trail=[];openItem(id,true)});
  const head=el("span","entry-header");
  if(answer) {
    head.append(pill("다음 조사","answer"));
    head.prepend(icon("target"));
  } else {
    head.append(kindTag(item),el("span","",labelOf(item.package)));
    if(scope==="personal"&&item.shared) head.append(icon("people"));
  }
  const text=el("span","entry-title",answer?item.decision:titleOf(item));
  b.append(head,text);
  const path=!answer && scope==="personal" && pathFor(item);
  const sub=path || (answer ? item.reason:scope==="team" ? date(item.updated) : item.body);
  if (sub) {
    const d=el("span","entry-sub"+(path?"":" prose"));
    d.append(el("bdi","",sub));
    b.append(d);
  }
  b.recordId=id;
  return b;
}
function renderResults() {
  const total=data.total;
  $("total").textContent=count(total)+"건";
  const info=$("filter-info");
  info.replaceChildren();
  if(pkg) info.append(pill(labelOf(pkg)));
  if(query) info.append(el("span","","‘"+query+"’"));
  if(pkg||query||kind) info.append(button("초기화","",resetFilters,"close"));
  else info.append(el("span","",scope==="team"?"승인된 문구만 표시":"선택한 기록의 근거와 연결을 확인하세요."));
  const rows=[];
  if (data.answer?.decision) rows.push(entry(data.answer,suggestionID,true));
  data.items.forEach(item=>rows.push(entry(item,item.id)));
  if(!rows.length) {
    const filtered=!!(pkg||query||kind);
    const blank=empty(filtered?"search":"library",filtered?"검색 결과가 없습니다":"표시할 기록이 없습니다",
      filtered?"다른 조건으로 검색해 보세요.":scope==="team"?"현재 팀에 공개된 승인 문구가 없습니다.":"자료원을 연결하거나 활동을 기록해 보세요.");
    if(filtered) blank.append(button("검색 조건 초기화","secondary",resetFilters));
    rows.push(blank);
  }
  $("results").replaceChildren(...rows);
  $("page-info").textContent=total?count(offset+1)+"–"+count(offset+data.items.length)+" / "+count(total)+"건":"0건";
  $("prev").disabled=offset===0;
  $("next").disabled=offset+limit>=total;
}
function highlight() {
  for(const b of $("results").querySelectorAll(".entry")) active(b,b.recordId===focusID);
}
function toolbar() {
  const t=el("div","tools");
  const back=button("목록","quiet back",goBack,"left");
  if(trail.length) {back.classList.remove("back");back.lastChild.textContent="이전"}
  t.append(back);
  return t;
}
function goBack() {
  if(trail.length) openItem(trail.pop(),false);
  else {$("explore").classList.remove("selected");$("results").focus()}
}
function relatedEntry(item) {
  const b=button("","related",()=>{
    trail.push(focusID); openItem(item.id,true);
  });
  b.append(kindTag(item),el("span","",titleOf(item)),icon("right"));
  return b;
}
function renderAnswer(answer) {
  const box=el("div","detail-inner"), t=toolbar();
  t.append(pill("다음 조사","answer"),el("small","","근거 기반 제안"));
  box.append(t);
  if(answer.question) box.append(el("p","prompt",answer.question));
  box.append(el("h2","",answer.decision),el("div","info",answer.reason||""));
  for(const [values,glyph,label,tag] of [[answer.steps,"target","확인할 순서","ol"],[answer.cautions,"help","판단을 유보할 조건","ul"]]) {
    if(!values?.length) continue;
    const part=section(glyph,label),list=el(tag);
    for(const text of values) list.append(el("li","",text));
    part.append(list);box.append(part);
  }
  if(data.suggestions?.length && answer.question) {
    const options=section("search","다른 조사 질문");
    data.suggestions.filter(q=>q!==answer.question).forEach(q=>options.append(button(q,"related",()=>search(q),"right")));
    box.append(options);
  }
  const refs=answer.sources||[];
  if(refs.length) {
    const part=section("link","사용한 근거");
    refs.forEach(id=>{
      const item=data.items.find(it=>it.id===id);
      if(item) part.append(relatedEntry(item));
      else part.append(button("근거 열기 · "+id.slice(0,10),"related",()=>{trail.push(focusID);openItem(id,true)},"source"));
    });
    box.append(part);
  }
  return box;
}
function metaText(glyph,text) {
  const e=el("span","",text); e.prepend(icon(glyph)); return e;
}
function renderDetail({item,related=[],excerpt=""}) {
  const box=el("div","detail-inner"),t=toolbar();
  t.append(kindTag(item),el("small","",labelOf(item.package)),el("span","spacer"));
  if(scope==="personal") {
    if (item.shared) t.append(button("공유 철회","quiet",()=>edit("revoke")));
    t.append(button(item.shared?"공유 수정":"팀에 공유","secondary",()=>edit("share"),"people"));
  }
  box.append(t,el("h2","",scope==="team"?"팀 공유 기록":item.title));
  const meta=el("div","meta");
  if(item.updated) meta.append(metaText("clock",date(item.updated)));
  const status=data.packages.find(p=>p.name===item.package)?.status;
  if(scope==="personal"&&status) meta.append(pill(status, /시연|미확인/.test(status)?"warn":""));
  if(scope==="personal"&&item.build) meta.append(metaText("box","빌드 "+item.build));
  if(scope==="personal"&&item.run) meta.append(metaText("pulse","실행 "+item.run));
  box.append(meta,el("p","lead",scope==="team"?titleOf(item):item.body));
  if(scope==="personal") {
    const chips=el("div","token-list");
    for(const ref of item.refs||[]) chips.append(button(ref,"",()=>search(ref),"link"));
    for(const tag of item.tags||[]) chips.append(el("span","","#"+tag));
    if(chips.childElementCount) box.append(chips);
    if(item.shared && item.statement) {
      const dest=el("div","info",item.statement);
      dest.prepend(el("h3","","팀에 공개 중인 문구"));box.append(dest);
    }
    if(item.path||excerpt) {
      const part=section("source","출처"),source=el("div","source");
      if(item.path) {
        const label=pathFor(item), head=el("div","source-head",label);
        const copy=button("","icon-btn",async()=>{
          try {await navigator.clipboard.writeText(label);notify("출처 위치를 복사했습니다.")}
          catch {notify("클립보드 접근이 차단되었습니다. 경로를 직접 선택해 복사하세요.")}
        },"copy");
        copy.title="출처 위치 복사"; copy.setAttribute("aria-label",copy.title);
        head.append(copy);source.append(head);
      }
      if(excerpt) source.append(el("pre","",excerpt));
      part.append(source);box.append(part);
    }
    const facts=Object.entries(item.facts||{});
    if(facts.length) {
      const part=section("branch","추출된 항목"),dl=el("dl");
      facts.forEach(([k,v])=>dl.append(el("dt","mono",k),el("dd","",String(v))));
      part.append(dl); box.append(part);
    }
  }
  if(related.length) {
    const part=section("link","연결된 기록 · "+related.length);
    related.forEach(r=>part.append(relatedEntry(r)));box.append(part);
  }
  return box;
}
async function openItem(id,manual,keepScroll=false) {
  const v=++itemVersion, detail=$("detail"), scroll=keepScroll?detail.scrollTop:0;
  if(manual) {
    $("explore").classList.add("selected");
  }
  focusID=id;
  highlight();
  current=null;
  detail.replaceChildren();
  if(!id) {
    $("explore").classList.remove("selected");
    detail.append(empty("source","기록을 선택하세요","기록의 내용과 적용 범위가 여기에 표시됩니다."));
    return;
  }
  try {
    if(id===suggestionID) {
      if(!data.answer) return openItem(data.items[0]?.id,false);
      detail.replaceChildren(renderAnswer(data.answer));
    } else {
      const result=await api("item",{id,scope});
      if(v!==itemVersion) return;
      current=result.item;
      detail.replaceChildren(renderDetail(result));
    }
  } catch(err) {
    if(v!==itemVersion) return;
    detail.replaceChildren(toolbar(),empty("source","기록을 열 수 없습니다",err.message));
    detail.append(button("목록 갱신","secondary",()=>refresh()));
  }
  if(manual) detail.focus({preventScroll:true});
  detail.scrollTop=scroll;
}

function table(headings,rows) {
  const scroll=el("div","table"), matrix=el("table"),head=matrix.createTHead().insertRow();
  for(const name of headings) head.append(el("th","",name));
  const tb=matrix.createTBody();
  for (const row of rows) {
    const tr=tb.insertRow();
    for(const value of row) {
      const cell=tr.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent=value??"—";
    }
    tr.lastChild.className="wrap";
  }
  scroll.append(matrix);
  return scroll;
}
async function inventory() {
  const rev=++invVersion, box=$("inventory");
  if(!box || page!=="status") return;
  try {
    const {items,total}=await api("inventory",{q:inventoryQuery,offset:inventoryStart});
    if(rev!==invVersion) return;
    if(!items.length && inventoryStart>0) {inventoryStart=0;return inventory()}
    const controls=el("div","pagination");
    const prev=button("이전","quiet",()=>{inventoryStart-=50;inventory()},"left");
    const next=button("다음","quiet",()=>{inventoryStart+=50;inventory()},"right");
    prev.disabled=inventoryStart===0;
    next.disabled=inventoryStart+items.length>=total;
    controls.append(el("small","",total?count(inventoryStart+1)+"–"+count(inventoryStart+items.length)+" / "+count(total)+"개":"0개"),prev,next);
    box.replaceChildren(controls);
    if(items.length) box.append(table(["패키지","버전","분석 범위",data.mode==="public"?"소스 RPM 요구 항목":"의존 패키지"],items.map(p=>[
      p.active?button(p.name,"",()=>selectPackage(p.name)):p.name,p.version||"—",
      p.active?pill("선별 분석","good"):pill("목록만"),(p.depends||[]).join(", ")||"—",
    ])));
    else box.append(el("small","","일치하는 패키지가 없습니다."));
  } catch(err) {
    if(rev===invVersion) box.replaceChildren(el("p","error",err.message));
  }
}
function renderCoverage() {
  const {stats,changes,packages,interval}=data;
  const root=el("div","status-wrap"),panel=$("coverage"),y=panel.scrollTop;
  const schedule=interval>0?count(interval)+"초 간격으로 변경 확인":"수동 수집";
  root.append(el("h1","","수집 현황"),el("p","","최근 수집 "+date(stats.updated)+" · "+schedule),
    el("h2","","선별 분석"),el("p","","전체 패키지 목록에서 선택한 패키지의 관련 자료만 읽습니다. 읽은 양은 최근 수집 기준입니다."),
    table(["패키지 목록","색인 파일","미수집·보류","읽은 양","기록","오류"],[[
      count(stats.inventory)+"개",count(stats.files)+"개",count(stats.skipped)+"개",bytes(stats.bytes),
      count(stats.records)+"건",pill(count(stats.errors)+"건",stats.errors?"warn":"good"),
    ]]));
  if(stats.code_lines!=null) root.append(el("p","","최근 추출기에 전달한 코드 "+count(stats.code_lines)+"줄"));
  if(stats.missing?.length) root.append(el("p","error","누락 자료 · "+stats.missing.join(", ")));
  if(stats.problems?.length) root.append(el("p","error",stats.problems.join(" · ")));
  root.append(el("h2","","분석 대상"));
  if(packages.length) root.append(table(["패키지","색인 파일","기록","자료 구분"],packages.map(p=>[
    button(p.label||p.name,"",()=>selectPackage(p.name)),count(p.files),count(p.records),p.status,
  ])));
  else root.append(el("p","","분석 대상으로 등록된 패키지가 없습니다."));
  const log=el("div");
  log.append(el("h2","","최근 변경"));
  if(changes?.length) log.append(table(["시각","활동","패키지","출처"],changes.map(c=>[
    date(c.time),actions[c.action]||c.action,labelOf(c.package),el("span","mono",c.path),
  ])));
  else log.append(el("p","","최근 변경이 없습니다."));
  root.append(el("h2","","전체 패키지 목록 · L0"));
  if(stats.inventory) {
    const form=el("form"),input=el("input"),submit=el("button","secondary","목록 검색"),box=el("div");
    form.id="inventory-form"; box.id="inventory";
    input.type="search";input.maxLength=160;
    input.value=$("inventory-form")?.querySelector("input").value??inventoryQuery;
    input.placeholder="패키지 이름 검색";
    input.setAttribute("aria-label",input.placeholder);
    form.onsubmit=e=>{e.preventDefault();inventoryQuery=input.value.trim();inventoryStart=0;inventory()};
    form.append(input,submit);root.append(form,box);
  } else root.append(el("p","","전체 패키지 목록이 등록되지 않았습니다."));
  root.append(log);
  panel.replaceChildren(root);
  if(stats.inventory) inventory();
  panel.scrollTop=y;
}

async function refresh(keep=false,select=null) {
  if(!token) return;
  const v=++version;
  ++itemVersion; ++invVersion;
  const results=$("results"),pos=keep?results.scrollTop:0;
  $("suggest").hidden=true;
  if(!keep) {
    data=null;current=null;focusID=null;trail=[];
    $("explore").classList.remove("selected");
    for(const id of ["results","detail","coverage","packages","filter-info","suggest"]) $(id).replaceChildren();
  }
  try {
    const result=await api("state",{q:query,package:pkg,kind,scope,limit,offset});
    if(v!==version) return;
    if(offset>0 && !result.items.length) {offset=0;return refresh()}
    data=result;
    renderShell();
    if(page==="status") {renderCoverage();return}
    renderResults();
    results.scrollTop=pos;
    const first=data.answer?.decision ? suggestionID : data.items[0]?.id;
    const prior=keep && (trail.length||data.items.some(item=>item.id===focusID)||
      (focusID===suggestionID&&data.answer)) ? focusID : null;
    await openItem(select||prior||first,!!select,!!prior);
  } catch(err) {
    if(v===version) onError(err);
  }
}
function hideMenu() {
  $("sidebar").classList.remove("open");
  $("overlay").hidden=true;
  $("menu").setAttribute("aria-expanded","false");
}
function navigate(to,select=null) {
  page=to;scope=page==="team"?"team":"personal";hideMenu();
  pkg=query=kind=$("q").value="";offset=0;
  return refresh(false,select);
}
function resetFilters() {return navigate(scope)}
function selectPackage(name) {
  page=scope;pkg=name;offset=0;
  hideMenu();refresh();
}
function search(text) {
  query=text.trim();$("q").value=query;
  page=scope;offset=0;
  $("q").blur();refresh();
}
function suggest() {
  $("clear").hidden=!$("q").value;
  $("suggest").hidden=!!$("q").value||!data?.suggestions?.length;
}
$("personal").onclick=()=>navigate("personal");
$("team-view").onclick=()=>navigate("team");
$("status").onclick=()=>navigate("status");
$("prev").onclick=()=>{offset=Math.max(0,offset-limit);refresh()};
$("next").onclick=()=>{offset+=limit;refresh()};
$("retry").onclick=()=>refresh();
$("kind").onchange=()=>{kind=$("kind").value;offset=0;refresh()};
$("search").onsubmit=e=>{e.preventDefault();search($("q").value)};
$("clear").onclick=()=>search("");
$("q").onfocus=$("q").oninput=suggest;
document.addEventListener("pointerdown",e=>{if(!e.target.closest(".search")) $("suggest").hidden=true});
document.addEventListener("focusin",e=>{if(!e.target.closest(".search")) $("suggest").hidden=true});
$("overlay").onclick=hideMenu;
$("menu").onclick=()=>{
  $("sidebar").classList.add("open");
  $("overlay").hidden=false;
  $("menu").setAttribute("aria-expanded","true");
  $("personal").focus();
};
window.matchMedia("(max-width:950px)").addEventListener("change",hideMenu);
$("help-button").onclick=()=>{hideMenu();$("guide").showModal()};
document.addEventListener("keydown",e=>{
  if(e.key==="Escape") {hideMenu();$("suggest").hidden=true}
  if(e.key==="/" && data && !document.querySelector("dialog[open]") && !e.target.closest("input,select,textarea")) {
    e.preventDefault();hideMenu();$("q").focus();$("q").select();
  }
});
$("scan").onclick=async()=>{
  if(scanBusy||scope!=="personal") return;
  scanBusy=$("scan").disabled=true;
  $("scan").classList.add("busy");
  try {
    await api("scan",{},true);
    await refresh(true);
    if(data) notify(data.stats?.errors?"수집 오류가 있습니다. 수집 현황을 확인하세요.":"변경분 수집을 마쳤습니다.");
  } catch(err) {
    if(token) onError(err);
  } finally {
    scanBusy=$("scan").disabled=false;
    $("scan").classList.remove("busy");
  }
};

// Only the owner's authorized JSON activity can supply the validated fields.
// Keep this local until the owner explicitly submits the edited statement.
function privateDraft(facts={}) {
  if(!facts.share_topic || !facts.share_condition || facts["효력"]) return "";
  const parts=["#"+facts.share_topic+" 조건="+facts.share_condition];
  for(const [key,label] of [["share_observation","관측"],["share_next","다음"],["share_counterexample","반례"]]) {
    if(facts[key]) parts.push(label+"="+facts[key]);
  }
  const draft=parts.join(" | ");
  return parts.length>1 && draft.length<=500 && !draft.includes("[가림]") ? draft : "";
}

function edit(mode) {
  if(!data||scope!=="personal"||$("save").disabled) return;
  const adding=mode==="add", revoking=mode==="revoke";
  formRecord=adding?null:current;
  if(!adding&&!formRecord) return;
  editMode=mode;
  $("editor").reset();$("edit-error").textContent="";
  $("add-fields").hidden=!adding; $("share-fields").hidden=adding;
  $("statement-field").hidden=revoking;
  $("draft-notice").hidden=true;
  $("save").className=revoking?"danger":"primary";
  $("save").textContent=adding?"개인 기록 저장":revoking?"공유 철회":"문구 승인 및 공유";
  $("editor-heading").textContent=adding?"활동 기록":revoking?"공유 철회":"팀에 공유";
  if(adding) {
    fillOptions("new-package",data.packages.map(p=>[p.name,p.label||p.name]));
    if(pkg) $("new-package").value=pkg;
    $("new-kind").value="note";
  } else {
    $("target").textContent=labelOf(formRecord.package)+" · "+formRecord.title;
    const draft=revoking||formRecord.statement ? "" : privateDraft(formRecord.facts);
    $("draft-notice").hidden=!draft;
    $("statement").value=formRecord.statement||draft;
    $("share-help").textContent=revoking
      ?"팀 지식에서 이 문구를 내립니다. 개인 기록은 유지됩니다."
      :"팀에 패키지 이름, 승인 시각과 이 문구를 공개합니다. #주제 조건=… | 관측=… | 다음=… 형식으로 쓰면 같은 주제의 승인 문구와 함께 볼 수 있습니다. 비공개 내용은 제외하세요.";
  }
  $("edit").showModal();
  $("edit").scrollTop=0;
  if(!revoking) $(adding?"new-title":"statement").focus();
}
$("add").onclick=()=>edit("add");
for(const b of document.querySelectorAll(".dismiss")) b.onclick=()=>{
  if(b.closest("dialog")===$("edit")) closeEditor();
  else $("guide").close();
};
$("edit").oncancel=e=>{e.preventDefault();if(!$("save").disabled) closeEditor()};
$("editor").onsubmit=async e=>{
  e.preventDefault();
  if($("save").disabled || scope!=="personal") return;
  const mode=editMode;
  $("edit-error").textContent="";
  try {
    let payload;
    if(mode==="add") {
      const val=k=>$("new-"+k).value.trim();
      const refs=val("refs").split(/[,\s]+/).filter(Boolean);
      if(!val("package")||!val("title")||!val("body")) throw Error("패키지, 제목과 업무 기록을 입력하세요.");
      if(refs.length>12||refs.some(v=>v.length>80)) throw Error("참조 ID는 80자 이내로 12개까지 입력하세요.");
      payload={package:val("package"),kind:val("kind"),title:val("title"),body:val("body"),
        run:val("run"),build:val("build"),refs};
    } else {
      if(!formRecord) return;
      payload={id:formRecord.id,version:formRecord.version};
      if(mode==="share") {
        if(e.submitter!==$("save")) return;
        payload.statement=$("statement").value.trim();
        if(!payload.statement) throw Error("승인할 문구를 입력하세요.");
      }
    }
    for(const b of $("editor").querySelectorAll("button")) b.disabled=true;
    const saved=await api(mode,payload,true);
    closeEditor();
    if(mode==="add") await navigate("personal",saved.id);
    else await refresh(true,payload.id);
    if(token) notify(({add:"개인 기록을 저장했습니다.",share:"승인 문구를 팀에 공유했습니다.",revoke:"공유를 철회했습니다."})[mode]);
  } catch(err) {
    if(token) $("edit-error").textContent=err.message;
  } finally {
    for(const b of $("editor").querySelectorAll("button")) b.disabled=false;
  }
};
async function checkUpdates() {
  if(!data || polling || scanBusy || !token || document.hidden || $("save").disabled) return;
  polling=true;
  const v=version;
  try {
    const status=await api("revision");
    if(v===version && data && status.revision!==data.revision) {
      await refresh(true);
      if(formRecord && $("edit").open && current?.version!==formRecord.version) {
        closeEditor();
        notify("선택한 기록이 변경됐습니다. 내용을 확인하고 다시 승인하세요.");
      }
    }
  } catch(err) {
    if(v===version) onError(err);
  } finally {polling=false}
}
setInterval(checkUpdates,5000);
document.addEventListener("visibilitychange",checkUpdates);
$("logout").onclick=()=>lock();
$("login").onsubmit=e=>{
  e.preventDefault();
  const entered=$("token").value.trim();
  $("token").value="";
  if(!entered) return lock("토큰을 입력하세요.");
  remember(entered);refresh();
};
const fragment=new URLSearchParams(location.hash.slice(1));
if(fragment.has("token")) {
  remember(fragment.get("token"));
  fragment.delete("token");
  history.replaceState(null,"",location.pathname+location.search);
} else {
  try {token=sessionStorage.getItem(secretKey)||""} catch {}
}
if(token) refresh();
else lock();
