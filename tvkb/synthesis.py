"""Build reusable, revocable topic summaries exclusively from approved statements."""

import re
from collections import defaultdict

from .db import topics


def summarize(items, topic):
    fields = defaultdict(list)
    seen = set()
    ambiguous = []
    for r in items:
        text = r["statement"]
        pairs = re.findall(r"(?:^|\s|\|)(조건|관측|다음|반례)\s*=\s*([^|\n]*)", text)
        values = {k: v.strip() for k, v in pairs if v.strip()}
        labels = re.findall(r"(?:^|\s|\|)(조건|관측|다음|반례)\s*[=:：]", text)
        if len(values) != len(labels) or len(topics(text)) != 1:
            ambiguous.append(r["id"])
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
    if ambiguous:
        answer.update(
            decision=topic + " · 승인 문구의 범위가 모호해 적용을 보류합니다.",
            reason="주제나 필드가 중복됐거나, 내용이나 구분자가 올바르지 않습니다.",
            cautions=["한 문구당 주제와 적용 조건을 하나씩 남기고 다시 승인하세요."],
            sources=ambiguous[:6],
        )
    elif blocked or len(seen) > 1 or len({v for v, _ in fields["다음"]}) > 1:
        # Keep the conflicting evidence reachable even when it is beyond the preview.
        conflicts = []
        for field in ("조건", "다음"):
            examples = {}
            for value, origin in fields[field]:
                examples.setdefault(value, origin)
            if len(examples) > 1:
                conflicts.extend(list(examples.values())[:2])
        answer.update(
            decision=topic + " · 적용을 보류하고 조건과 반례를 먼저 대조하세요.",
            reason="승인 문구에 반례 또는 서로 다른 조건·후속 제안이 있습니다.",
            cautions=[v for v, _ in blocked[:6]] or ["조건별로 분리해 다음 실험을 다시 선택하세요."],
            sources=list(dict.fromkeys(conflicts + [i for v, i in blocked[:6]] + ids[:6]))[:10],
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
