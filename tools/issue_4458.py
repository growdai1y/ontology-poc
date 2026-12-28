"""Retrospective evidence from the pinned Tizen SRPM. No ticket text or runtime is inferred."""

import hashlib
import re
from pathlib import Path

if __package__:
    from .seed_patch import _metadata
else:
    from seed_patch import _metadata

# Pin complete inputs, including follow-on edits. A matching filename or patch subject is insufficient.
SPEC = "srpm/gstreamer.spec"
SDP = "subprojects/gst-plugins-base/gst-libs/gst/sdp/gstsdpmessage.c"
RTC = "subprojects/gst-plugins-bad/ext/webrtc/gstwebrtcbin.c"
PINS = {
    SPEC: "22a82e650c9b994c373b5fea8f88a573494e5c4450bfcb4604df8008e8ac8344",
    SDP: "43ba8bad95d63217381d3e5c4a923ec85cb0829955574b1b3def67427a51adb7",
    RTC: "2980be0cce0d351604ffe456422746c7082002246af1c91dcbcdfc360112c652",
    21: "a58652274e3f0744547cbe5e799e6939c224b6e4ac65454a7afb2c21422cd5d0",
    22: "30522a7c9abe76313eaeacd367ece912089b70c3646ddf488b3d85ff5fdcb092",
    25: "a847d016d00022f3f0ac0e1dcdca0fd1e4920a0276aabcd2a77f29c3a33dbe4e",
}


def _check(ok, reason):
    if not ok:
        raise ValueError(f"#4458 연결 보류 · {reason}")


def _load(base, name, key):
    file = base / name
    _check(file.resolve() == file and file.is_file() and file.stat().st_size <= 2_000_000, name)
    raw = file.read_bytes()
    _check(hashlib.sha256(raw).hexdigest() == PINS[key], f"SHA-256 불일치 {name}")
    return ["", *raw.decode("utf-8").splitlines()]  # physical line numbers start at one


def _match(lines, pattern):
    rows = [(i, m) for i, s in enumerate(lines) if (m := re.fullmatch(pattern, s))]
    _check(len(rows) == 1, "근거가 없거나 중복됨")
    return rows[0]


def _applied(patch, source, lo, hi):
    """Locate an exact surviving block. Later patches changed other lines of this hunk."""
    block = patch[lo : hi + 1]
    _check(len(block) == hi - lo + 1 and all(s.startswith("+") for s in block), "추가 행 불일치")
    values = [s[1:] for s in block]
    matches = [
        i for i, s in enumerate(source) if s == values[0] and source[i : i + len(block)] == values
    ]
    _check(len(matches) == 1, "최종 소스에서 추가 행을 식별할 수 없음")
    return matches[0]


def collect(root: Path) -> dict:
    """Use only an exported tizen-input root. All summaries describe post-fix evidence."""
    base = root.resolve(strict=True) / "gstreamer"
    spec = _load(base, SPEC, SPEC)
    sdp = _load(base, SDP, SDP)
    rtc = _load(base, RTC, RTC)
    patches = {}
    names = {}
    refs = []
    facts = []
    previous = 0
    for n, target in [(21, SDP), (22, RTC), (25, RTC)]:
        name, declared, applied, version = _metadata(base / SPEC, n)
        _check(previous < applied and version == "1.24.11-40", "적용 순서 또는 버전 불일치")
        previous = applied
        names[n] = "srpm/" + name
        patch = patches[n] = _load(base, names[n], n)
        _match(patch, re.escape("+++ b/" + target))
        refs.append(
            f"Patch{n} · {SPEC} {declared}행 {' '.join(spec[declared].split())} · {applied}행 {spec[applied]}"
        )
        facts.append([f"gstreamer-{version}", "included", f"Patch{n}"])

    api, fix, later = (patches[n] for n in (21, 22, 25))
    defined, method = _match(api, r"\+(gst_sdp_media_\w+) \(const GstStructure \* structure,")
    provided = method[1]
    definition = _applied(api, sdp, defined, defined + 2)
    first = _applied(api, sdp, 212, 218)
    old_line, old = _match(fix, r"-\s*if \((\w+) \(answer_caps, media\) != GST_SDP_OK\) \{")
    _check(old[1] in sdp[first] and "0), media);" in sdp[first + 6], "기존 API의 첫 구조체 확인 필요")
    issue_line, issue = _match(fix, r"Fixes (#4458)")
    _, commit = _match(fix, r"\(cherry picked from commit ([0-9a-f]{40})\)")
    _, mr = _match(
        fix, r"Part-of: <https://gitlab.freedesktop.org/gstreamer/gstreamer/-/merge_requests/(\d+)>"
    )
    _, target = _match(fix, r"@@ .+ @@ (\w+) \(.+")
    _match(later, rf"@@ .+ @@ {target[1]} \(.+")
    loop = _applied(fix, rtc, 34, 35)
    use_line, use = _match(fix, r"\+\s*if \((\w+) \(s, media\) != GST_SDP_OK\) \{")
    used = _applied(fix, rtc, use_line, use_line + 6)
    excludes = re.findall(r'"(\w+)"', fix[30])
    exclusion = _applied(fix, rtc, 30, 33)
    _applied(fix, rtc, 38, 42)
    guard = _applied(later, rtc, 36, 42)
    _, field = _match(later, r'\+\s*enc_name = gst_structure_get_string \(s, "([^"]+)"\);')
    _check(
        provided == use[1] and loop < guard < used and len(excludes) == 3, "의존 API 또는 예외 불일치"
    )
    facts.extend(
        [
            ["Patch21", "provides", provided],
            ["Patch22", "uses", use[1]],
            ["Patch22", "fixes", issue[1]],
            ["Patch22", "follow_up", "Patch25"],
            ["Patch25", "guard", field[1]],
            ["Patch22", "excludes", ",".join(excludes)],
        ]
    )
    refs.extend(
        [
            f"Patch21 · {names[21]} 205·{defined}행 {api[205].lstrip('+ *')} · {SDP} {first + 5}~{first + 6}행, {definition}행 {provided}",
            f"Patch22 · {names[22]} 5·{issue_line}행 {fix[5]} {fix[issue_line]} · MR !{mr[1]} · 10행 {commit[1]}",
            f"Patch22 · {names[22]} {old_line}행 {fix[old_line].strip()} · 34행 {fix[34].strip()} · {use_line}행 {fix[use_line].strip()}",
            f"Patch22 · {RTC} {target[1]} {loop}~{loop + 1}행 순회 · {used}행 {rtc[used].strip()} · {exclusion}행 {rtc[exclusion].strip()}",
            f"Patch25 · {names[25]} 36~39행 {later[36].lstrip('+ ')} … {later[39].lstrip('+ ')} · {RTC} {guard}~{guard + 3}행",
        ]
    )
    refs.sort(key=lambda r: r.split()[0])
    return {
        "refs": refs,
        "before": f"수정 패치의 사후 설명에 따르면 {target[1]} 함수는 {old[1]} 호출로 SDP 응답에 첫 형식만 넣었다. 이슈 제보 원문은 포함되지 않았다.",
        "after": f"Patch22는 수락한 형식을 순회하며 Patch21에서 추가한 {provided} 함수를 호출한다. {', '.join(excludes)}는 이 루프에서 제외하며 {field[1]} 누락 시 건너뛰기는 후속 Patch25의 변경이다.",
        "artifact": f"gstreamer {version}의 패치 선언과 적용 지시, 최종 소스에 남은 변경 구간을 대조했다. 실제 제품 빌드와 SDP 응답은 검증하지 않았다.",
        "facts": facts,
    }
