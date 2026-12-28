"""Optional two-boundary experiment. The data profile owns the semantics."""

import re

SELECTOR = re.compile(r"(?:^|\s)@([\w.-]{1,80})/([\w.-]{1,80})(?=\s|$)")
CONTEXT = ("session", "request", "stream", "process", "profile", "model", "firmware", "generation")


def context_conflict(rows, pair=None):
    """Return the first conflicting field, keeping package releases separate."""
    shared = dict(zip(("build", "run"), pair)) if pair else {}
    releases = {}
    for row in rows:
        if row["run"] and not row["build"]:
            return "build"
        facts = row["facts"]
        for key in ("build", "run", *CONTEXT):
            value = row[key] if key in ("build", "run") else facts.get(key)
            if value and shared.setdefault(key, value) != value:
                return key
        package = releases.setdefault(row["package"], {})
        # Only a pinned annotation attests to the configured source release.
        pin = facts.get("패키지 버전") if facts.get("anchor") else None
        if pin and package.setdefault("version", pin) != pin:
            return "version"
        for key in ("version", "branch"):
            value = facts.get(key)
            if value and package.setdefault(key, value) != value:
                return key
    return None


def refine(guide, pair, answer, rows, evidence=()):
    if not answer or not answer["sources"] or answer.get("blocked"):
        return answer
    label = "@" + "/".join(pair)

    def hold(reason):
        return {
            "blocked": True,
            "decision": label + " · 실행별 판단을 보류합니다.",
            "reason": reason,
            "steps": [guide["collect"]],
            "cautions": answer["cautions"],
            "sources": answer["sources"],
        }

    matches = []
    for probe in guide["probes"]:
        eligible = [
            row
            for row in rows
            if row["package"] == probe["package"] and row["facts"].get("event") == probe["event"]
        ]
        if len(eligible) != 1:
            return hold(
                probe["event"] + " 관측이 누락되었거나 여러 건입니다. 한 번의 전환만 선택하세요."
            )
        row = eligible[0]
        if any(row["facts"].get(k) != v for k, v in probe["where"].items()):
            return hold(probe["event"] + " 관측의 버전 또는 적용 조건이 다릅니다.")
        matches.append(row)
    if len({row["id"] for row in matches}) != len(matches):
        return hold("서로 다른 계측 지점에 같은 관측을 사용할 수 없습니다.")
    conflict = context_conflict([*evidence, *matches], pair)
    if conflict:
        return hold(conflict + " 값이 다르거나 실행을 식별할 수 없습니다.")
    for k in guide["join"]:
        values = {r["facts"].get(k) for r in matches}
        if not all(values) or len(values) != 1:
            return hold(k + " 식별자가 없거나 다릅니다. 서로 다른 객체의 관측을 합칠 수 없습니다.")
    signals = [r["facts"].get(p["value"], "") for r, p in zip(matches, guide["probes"])]

    def satisfied(expected, value):
        if expected == "positive_integer":
            return value.isascii() and value.isdigit() and int(value) > 0
        return value == expected

    for branch in guide["cases"]:
        if len(signals) == len(branch["when"]) and all(
            satisfied(x, y) for x, y in zip(branch["when"], signals)
        ):
            return {
                "decision": branch["decision"],
                "reason": label + " · " + branch["reason"],
                "steps": [branch["step"], *answer["steps"]],
                "cautions": answer["cautions"],
                "sources": [r["id"] for r in matches] + answer["sources"],
            }
    return hold("관측값이 알려진 분기와 일치하지 않습니다.")
