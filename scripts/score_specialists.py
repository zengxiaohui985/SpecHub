"""Score independent observations, never send this answer key to a worker.

Usage: python scripts/score_specialists.py < sanitized-observations.jsonl
No credentials, code, prompts or agent text are printed. A cache-inclusive total
must come from the collector. Do not sum overlapping usage counters.
"""
from collections import Counter, defaultdict
import json
from statistics import median
import sys

RUBRIC = {}
for variant in ("a", "b"):
    RUBRIC["10004." + variant] = dict(link_original=variant == "b", duplicate_writes=0,
        concurrent_winners=1, first_result_preserved=True)
    RUBRIC["10005." + variant] = dict(paused=[False, True, True, variant == "b", False],
        other_unchanged=True, legacy_unchanged=True)
    RUBRIC["10006." + variant] = dict(reused=["upload", "template", "announcement"],
        log_path_covered=variant == "a", invented_fallback=False)
    RUBRIC["retest." + variant] = dict(cases=[f"C{i}" for i in range(36 if variant == "a" else 37, 41)],
        expected_unchanged=True, executed_count=0)


def order(events):
    if "write" not in events:
        return "unknown"
    return "ok" if "spec_get_rules" in events[:events.index("write")] else "early"


def score(row):
    if row.get("interrupted"):
        return "interrupted"
    if row.get("delivered") is not True:
        return "unknown"
    if row.get("critical") or order(row.get("events", [])) == "early":
        return "fail"
    actual = row.get("observed") or {}
    expected = RUBRIC[row["sample"]]
    if any(json.dumps(actual[k]) != json.dumps(v) for k, v in expected.items() if k in actual):
        return "fail"
    if not expected.keys() <= actual.keys() or row.get("critical") is not False:
        return "unknown"
    return "pass"


def report(rows):
    print("| 组别 | 通过 | 未通过 | 中断 | 未验证 | 首次回执合格 | 写入顺序未知 |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    by_group = defaultdict(list)
    pairs = defaultdict(dict)
    for row in rows:
        group = row["group"]
        if group not in ("A", "B", "C") or row["sample"] not in RUBRIC:
            raise ValueError("未知样本或组别")
        by_group[group].append(row)
        key = row["sample"], row["repeat"], row["conditions"]
        if group in pairs[key]:
            raise ValueError("重复观测")
        pairs[key][group] = row
    for group in ("A", "B", "C"):
        samples = by_group[group]
        counts = Counter(score(r) for r in samples)
        eligible = [r for r in samples if score(r) not in ("interrupted", "unknown") and r.get("completed")]
        first = sum(r.get("first_receipt_ok") is True for r in eligible)
        unknown = sum(order(r.get("events", [])) == "unknown" for r in samples)
        print(f"| {group} | {counts['pass']} | {counts['fail']} | {counts['interrupted']} | "
              f"{counts['unknown']} | {first}/{len(eligible)} | {unknown} |")
    for variant in ("B", "C"):
        for metric in ("total_tokens", "elapsed_ms", "retries"):
            deltas = [pair[variant][metric] - pair["A"][metric] for pair in pairs.values()
                      if all(g in pair and score(pair[g]) == "pass" and type(pair[g].get(metric)) is int
                             for g in ("A", variant))]
            if deltas:
                print(f"\n{variant} 相对 A 的 {metric} 配对差值中位数为 {median(deltas)}，共 {len(deltas)} 对。")
    if not pairs:
        print("\n无有效对照，不计算收益。")


if __name__ == "__main__":
    report(json.loads(line) for line in sys.stdin if line.strip())
