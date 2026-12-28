"""Build reusable, revocable topic summaries exclusively from approved statements."""

import re
from collections import defaultdict

from .db import topics


def summarize(items, topic):
    fields = defaultdict(list)
    seen = set()
    for r in items:
        values = {
            k: v.strip()
            for k, v in re.findall(r"(?:^|\s|\|)(조건|관측|다음|반례)\s*=\s*([^|\n]+)", r["statement"])
            if v.strip()
        }
        key = values.get("조건")
        if key:
            seen.add(key)
        for label, value in values.items():
            fields[label].append((value, r["id"]))
    ids = [r["id"] for r in items]
    answer = {
        "decision": topic + " · 승인된 기록을 함께 비교하세요",
        "reason": "같은 주제를 명시한 공유 문구입니다. 관측과 제안을 구분해 확인하세요.",
        "steps": [r["package"] + " · " + r["statement"] for r in items[:6]],
        "cautions": ["승인된 적용 조건과 새 실행이 일치하는지 확인하세요."],
        "sources": ids[:6],
    }
    blocked = fields["반례"]
    if blocked or len(seen) > 1 or len({v for v, _ in fields["다음"]}) > 1:
        answer.update(
            decision=topic + " · 적용을 보류하고 조건과 반례를 먼저 대조하세요.",
            reason="승인 문구에 반례 또는 서로 다른 조건·후속 제안이 있습니다.",
            cautions=[v for v, _ in blocked[:6]] or ["조건별로 분리해 다음 실험을 다시 선택하세요."],
            sources=list(dict.fromkeys([i for v, i in blocked[:6]] + ids[:6])),
        )
    elif len(fields["조건"]) == len(items) and fields["관측"] and fields["다음"]:
        action, source = fields["다음"][0]
        answer.update(
            decision=action,
            reason=topic + " · 승인된 공통 조건 · " + next(iter(seen)),
            steps=["관측 · " + v for v, i in fields["관측"][:6]] + ["다음 조사 · " + action],
            sources=list(dict.fromkeys([i for v, i in fields["관측"][:6]] + [source])),
        )
    return answer


def combine(items, requested):
    groups = defaultdict(list)
    for r in items:
        for topic in topics(r["statement"]):
            groups[topic].append(r)
    if not groups:
        return None
    topic, group = max(sorted(groups.items()), key=lambda p: (p[0] in requested, len(p[1])))
    if len(group) > 1:
        return summarize(group, topic)
