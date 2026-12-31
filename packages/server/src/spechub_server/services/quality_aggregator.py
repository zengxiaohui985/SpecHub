"""Deterministic projection of role receipts. No text similarity, majority vote or automatic waiver."""
from collections import Counter

from spechub_content.case_suite import digest
from spechub_content.quality import coordinates, evidence_id

ACTIONS = {"revise", "fix", "manual", "accepted", "covered", "valid", "false_positive", "defer", "resolved"}
CLOSED = {"covered", "valid", "false_positive", "resolved"}
LEVEL = {"blocker": 0, "critical": 0, "major": 1, "high": 1, "medium": 2, "minor": 3, "low": 3}


def text(value):
    return value.strip()[:1000] if isinstance(value, str) else ""


def references(item, probes):
    result = []
    for ref in item.get("evidence") or [item]:
        if not isinstance(ref, dict) or not text(ref.get("file")):
            continue
        repo = text(ref.get("repo") or item.get("repo"))
        path = text(ref["file"])
        line = ref.get("line", ref.get("lines"))
        symbol = ref.get("symbol", item.get("symbol"))
        verified = probes.get(evidence_id(repo, path, line, symbol), {})
        result.append(dict(repo=verified.get("repo", repo), file=verified.get("path", path),
                           line=str(line or "")[:90], symbol=text(symbol),
                           status=verified.get("status", "reported"), sha256=verified.get("sha256")))
    return result


def aggregate(dev, review, test, catalog, *, stale=(), probes=None):
    groups = {}
    checks = {}
    gaps = []
    probes = probes or {}
    cases = {c["id"]: c for c in test.get("cases", [])}
    covered = set()

    def add(role, row, key, verdict, *, issue=True, refs=None, case_ids=None, kind=None):
        item = row if isinstance(row, dict) else {"title": text(row)}
        check = coordinates(item, catalog)
        key = text(key) or str(len(groups) + 1)
        refs = references(item, probes.get(role, {})) if refs is None else refs
        current = role not in stale
        source = dict(role=role, id=key, execution_id=text({"development": dev, "code-review": review,
                      "test-analysis": test}[role].get("execution_id")), verdict=verdict,
                      stale=not current, evidence=refs, case_ids=case_ids or [],
                      observed=text(item.get("observed") or item.get("question") or item.get("inferred") or item.get("trigger")
                                    or item.get("reason") or item.get("message") or item.get("title")),
                      impact=text(item.get("impact")), suggestion=text(item.get("suggestion")),
                      rule_code=text(item.get("rule_code")), severity=text(item.get("severity")),
                      acceptance=text(item.get("acceptance")))
        if check and current:
            checks.setdefault(check["check_id"], []).append(source)
        if not issue:
            return
        label = text(item.get("title")) or source["observed"] or source["suggestion"] or key
        identity = (["check", check] if check and current else
                    ["local", role, key, label, source["suggestion"], source["impact"], case_ids,
                     [(r["repo"], r["file"], r["symbol"], r["line"]) for r in refs], current])
        uid = digest(identity)[:24]
        group = groups.setdefault(uid, dict(id=uid, check=check, title=check["expected"] if check else label,
                                            sources=[], kind=kind or "risk", priority=3, conflict=False))
        group["sources"].append(source)
        group["priority"] = min(group["priority"], LEVEL.get(source["severity"].lower(), 2))
        if kind == "deviation" or (kind == "risk" and group["kind"] == "suggestion"):
            group["kind"] = kind

    for i, item in enumerate(dev.get("spec_compliance") or []):
        if not isinstance(item, dict):
            continue
        status = text(item.get("status"))
        add("development", item, item.get("rule_code") or str(i), status,
            issue=status not in ("compliant", "not_applicable", "exempted"))
    for idx, item in enumerate([*(review.get("open_findings") or []), *(review.get("sql_open_findings") or [])]):
        fields = item if isinstance(item, dict) else {}
        add("code-review", item, fields.get("id") or fields.get("issue_id") or f"R{idx+1}", "open",
            kind="suggestion" if text(fields.get("severity")).lower() in ("minor", "low") else "risk")
    for item in review.get("quality_verifications") or []:
        add("code-review", item, item["check_id"], "verified", issue=False)
    for idx, item in enumerate(test.get("findings") or []):
        ids = item.get("case_ids") or []
        linked = [cases[k] for k in ids if k in cases]
        mismatch = any(c["status"] == "MISMATCH" for c in linked)
        if mismatch and len(linked) == 1 and "check_id" not in item and linked[0].get("check_id"):
            item = dict(item, check_id=linked[0]["check_id"])
        covered.update(ids)
        refs = [r for c in linked for r in references(c, {})]
        add("test-analysis", item, item.get("id") or f"F{idx+1}", "MISMATCH" if mismatch else "risk",
            refs=refs, case_ids=ids, kind="deviation" if mismatch else "risk")
    for key, case in cases.items():
        status = case["status"]
        add("test-analysis", case, key, status, case_ids=[key],
            issue=status in ("NEEDS_CONFIRMATION", "UNVERIFIED") or (status == "MISMATCH" and key not in covered),
            kind={"NEEDS_CONFIRMATION": "question", "UNVERIFIED": "unverified"}.get(status, "deviation"))
    for key in catalog:
        if key not in checks:
            gaps.append(key)
    for group in groups.values():
        if group["check"] and not group["sources"][0]["stale"]:
            group["sources"] = checks[group["check"]["check_id"]]
        positive = {s["role"] for s in group["sources"] if s["verdict"] in ("compliant", "verified", "MATCH")}
        negative = {s["role"] for s in group["sources"] if s["verdict"] in ("open", "MISMATCH")}
        group["conflict"] = any(a != b for a in positive for b in negative)
        if group["conflict"]:
            group["priority"] = min(group["priority"], 1)
        group["evidence_gap"] = any(not s["evidence"] or any(
            r["status"] not in ("located", "reported") for r in s["evidence"]) for s in group["sources"])
        for src in group["sources"]:
            if src["role"] != "test-analysis" or src["stale"]:
                continue
            for cid in src["case_ids"]:
                case = cases[cid]
                if not case.get("revision") or test.get("schema_version") != "3.0":
                    continue
                proposed = case["revision"]
                basis = {r["id"]: r["basis"] for r in case["premise_reviews"]}
                group.setdefault("revisions", {})[cid] = {
                    x["id"]: dict(before=x["expected"], after=proposed[x["id"]], basis=basis[x["id"]],
                                  former_check_id=case.get("check_id") if x["kind"] == "result" else None)
                    for x in case["expectations"] if x["id"] in proposed}
        group["fingerprint"] = digest([{k: v for k, v in src.items() if k != "execution_id"}
                                       for src in group["sources"]])
    return dict(issues=sorted(groups.values(), key=lambda x: (x["priority"], x["id"])),
                checks=checks, gaps=gaps, stale=sorted(stale), catalog=catalog,
                development=dev.get("spec_compliance", []), compile_status=text(dev.get("compile_status")),
                review=text(review.get("review_conclusion")), review_count=len(review.get("open_findings") or []),
                finding_count=len(test.get("findings") or []),
                counts=dict(Counter(c["status"] for c in cases.values())), executed_count=0)
