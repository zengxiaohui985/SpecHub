"""Bridge side of the default per-execution specialist protocol."""
from collections import OrderedDict
from pathlib import Path
from threading import Lock

from spechub_content import delivery, design, development, review
from spechub_content.case_suite import digest
from spechub_content.receipts import specialist_errors
from spechub_bridge.executors.git_exec import build_review_snapshot, resolve_repo_path
from spechub_bridge.local_store import BridgeError
from spechub_bridge.quality import applicable_local, check_evidence, delta_index, design_probes


def local_tools(cfg):
    """Only report presence, never include paths, adapter settings or credentials."""
    adapter = cfg.api_platform.adapter
    fields = {"apifox": ("access_token", "project_id"), "yapi": ("base_url", "token")}.get(adapter)
    ready = all(str(cfg.api_platform.options.get(k) or "").strip() for k in fields) if fields else None
    try:
        knowledge = bool(cfg.knowledge_root and Path(cfg.knowledge_root).expanduser().is_dir())
    except (ValueError, OSError, RuntimeError):
        knowledge = False
    return dict(knowledge_read=knowledge, api_list=ready, api_get=ready)


def prepare(cfg, manager, track, role):
    repos = track.get("change_repos") or []
    stack = track["stack_profile"]
    # A repository-free requirement uses the stack defaults. Missing optional
    # profiles do not disable the role method or receipt validation.
    manager = manager.bind(repos, cfg.code_roots)
    profile = manager.load_profile(stack)
    rules = role in (profile.get("roles") or {})
    contract = dict(version=1, methods=True, rules=rules, preflight=True, knowledge=True, environment="")
    if role == "delivery" and track.get("delivery_template") == 2:
        contract["delivery_template"] = 2
    if role == "code-review" and track.get("review_template") == 2:
        contract["review_template"] = 2
    if role == "development" and track.get("development_template") == 2:
        contract["development_template"] = 2
    if role == "design" and track.get("design_template") == 2:
        contract["design_template"] = 2
    if role == "requirement" and track.get("requirement_template") == 2:
        contract["requirement_template"] = 2
    if role == "test-analysis":
        contract["case_template"] = 3 if track.get("case_template") == 3 else 2
    if rules:
        contract["manifest"] = manager.manifest(stack, role)
    return manager, contract


def bound(cfg, manager, ctx):
    contract = ctx.get("specialist") or {}
    if not contract.get("rules"):
        return manager
    current = manager.bind(ctx.get("change_repos") or [], cfg.code_roots)
    live = current.manifest(ctx["stack_profile"], ctx["role"])
    if live["content_sha256"] != contract["manifest"].get("content_sha256"):
        raise BridgeError("SPEC_CONTENT_STALE", "规范内容或工程配置已变化，请核实并以新一轮领取。")
    return current


def brief(handoff, rules):
    work = handoff.get("work") or {}
    result = dict(method=work.get("method"), steps=work.get("steps"),
                  rules=handoff["specialist"]["rules"],
                  preflight=handoff["specialist"]["preflight"] and handoff["role"] in
                  ("design", "development", "code-review"))
    if work.get("analysis_plan") or delivery.enabled(handoff):
        result["preflight"] = True
    if handoff["role"] == "development":
        result["first"] = "写入前 spec_get_rules → git_prepare_branch；改动后重新选规、扫描并逐项自检。"
    if rules:
        result["prepared"] = [dict(code=r["rule_code"], summary=r["summary"][:110]) for r in rules[:5]]
    return result


class RetryGuard:
    """Bounded per-process detector. Never cache receipts or credentials."""
    def __init__(self):
        self.previous = OrderedDict()
        self.lock = Lock()

    def reject(self, ctx, obj, errors, snapshot):
        key = ctx["run_id"]
        fingerprint = digest([obj, errors, snapshot, ctx.get("loaded_rule_codes"), ctx.get("lint_scan")])
        with self.lock:
            repeated = self.previous.pop(key, None) == fingerprint
            self.previous[key] = fingerprint
            if len(self.previous) > 128:
                self.previous.popitem(last=False)
        raise BridgeError("RECEIPT_STALLED" if repeated else "RECEIPT_INCOMPLETE",
            "相同回执无进展，请停止重试并报告具体阻塞。" if repeated else "请原角色一次修正以下问题后重提。",
            details={"errors": errors}, retryable=not repeated)


def preflight(cfg, manager, ctx, obj, guard, store):
    role = ctx["role"]
    contract = ctx.get("specialist") or {}
    if (not contract.get("preflight") or obj["outcome"] != "succeeded"
            or (role not in ("development", "design", "code-review") and not delivery.enabled(ctx))):
        return
    repos = ctx.get("change_repos") or []
    errors, changed, probes, tree = [], None, None, None
    bound(cfg, manager, ctx)
    if obj.get("execution_id") != ctx["execution_id"]:
        errors.append(dict(field="execution_id", reason="缺少本轮执行标识"))
    if delivery.enabled(ctx):
        from spechub_bridge.handoff import delivery_files
        from spechub_bridge.adapters.api_platform_builtin import validate_contract_redlines

        snap = build_review_snapshot(repos=repos, git_bases=ctx.get("git_bases"), code_roots=cfg.code_roots,
                                     extra_noise=cfg.extra_noise_patterns, include_actions=True, include_untracked_texts=True)
        tree = snap["code_tree_sha"]
        if tree != ctx.get("code_tree_sha") or any(r["branch"] != ctx.get("target_branch") for r in snap["snapshots"]):
            errors.append(dict(field="code_tree_sha", reason="分支或代码与确认点③不一致"))
        obj.update(code_tree_sha=tree, delivery_files=delivery_files(snap))
        errors.extend(delivery.validate(obj, repos, set(delta_index(snap))))
        if errors:
            guard.reject(ctx, obj, errors, tree)
        if obj["delivery"]["apis"]:
            validate_contract_redlines(obj["delivery"]["apis"])
        return
    if role == "development":
        snap = build_review_snapshot(repos=repos, git_bases=ctx.get("git_bases"), code_roots=cfg.code_roots, extra_noise=cfg.extra_noise_patterns,
                                     include_untracked_texts=True, include_actions=development.enabled(ctx))
        tree = snap["code_tree_sha"]
        for row in snap["snapshots"]:
            lock = store.get_repo_lock(resolve_repo_path(row["repo"], cfg.code_roots)[0]) or {}
            if lock.get("track_id") != ctx["track_id"] or lock.get("branch_name") != row["branch"]:
                errors.append(dict(field="git_prepare_branch", reason="缺少当前任务与分支的工程锁", repo=row["repo"]))
        if any(r["branch"] != ctx.get("target_branch") for r in snap["snapshots"]):
            errors.append(dict(field="target_branch", reason="请核实绑定的开发分支"))
        if "code_tree_sha" in obj and obj["code_tree_sha"] != tree:
            errors.append(dict(field="code_tree_sha", reason="提交快照已变化"))
        obj["code_tree_sha"] = tree
        changed = set(delta_index(snap))
        if development.enabled(ctx):
            obj["file_actions"] = {row["repo"] + "/" + path: action for row in snap["snapshots"]
                                   for path, action in row["file_actions"].items()}
            errors.extend(development.validate(obj, ctx["work"], ctx.get("quality_checks") or {}, changed))
        probes = check_evidence(obj, cfg.code_roots, repos)
        registered = applicable_local(ctx.get("capabilities", []), cfg.code_roots, repos, contract.get("environment", ""))
        rows = obj.get("spec_compliance")
        for i, item in enumerate(rows if isinstance(rows, list) else []):
            if not isinstance(item, dict) or not isinstance(item.get("evidence"), list):
                continue
            for j, ref in enumerate(item["evidence"]):
                if not isinstance(ref, dict) or "capability_id" not in ref:
                    continue
                if not any(r["id"] == ref["capability_id"] and r["rule_code"] == item.get("rule_code")
                           and r["repo"] == (ref.get("repo") or item.get("repo"))
                           and r["file"] == ref.get("file") and r["line"] == ref.get("line")
                           and (not r.get("symbol") or r["symbol"] == ref.get("symbol", item.get("symbol")))
                           for r in registered):
                    errors.append(dict(field=f"spec_compliance[{i}].evidence[{j}].capability_id",
                                       reason="公共依据未登记、已撤销、环境不符或指纹已变"))
        if not ctx.get("spec_acknowledged") or (contract.get("rules") and
                (ctx.get("rule_selection") or {}).get("code_tree_sha") != tree):
            errors.append(dict(field="spec_get_rules", reason="请按当前代码重新选规"))
        scan = ctx.get("lint_scan") or {}
        if repos and ctx.get("lint_required") and (
                scan.get("scan_status") != "ok" or not scan.get("is_full_scan") or scan.get("code_tree_sha") != tree):
            errors.append(dict(field="spec_lint_files", reason="需要当前快照全仓扫描"))
        if contract.get("rules") and not set(scan.get("triggered_codes") or []) <= set(
                (ctx.get("rule_selection") or {}).get("rule_codes", [])):
            errors.append(dict(field="spec_get_rules", reason="扫描发现尚未领取的适用规则"))
        if ctx.get("blockers"):
            errors.append(dict(field="spec_lint_files", reason="仍有未解决的阻塞项", codes=ctx["blockers"]))
    if review.enabled(ctx):
        snap = build_review_snapshot(repos=repos, git_bases=ctx.get("git_bases"), code_roots=cfg.code_roots,
                                     extra_noise=cfg.extra_noise_patterns, include_untracked_texts=True)
        tree = snap["code_tree_sha"]
        if tree != ctx.get("code_tree_sha") or obj.setdefault("code_tree_sha", tree) != tree:
            errors.append(dict(field="code_tree_sha", reason="开发与评审快照不一致"))
        changed = set(delta_index(snap))
        probes = check_evidence(obj, cfg.code_roots, repos)
        errors.extend(review.validate(obj, ctx["work"]["review_plan"], ctx["quality_checks"], changed,
                                      probes, prepare=True))
        errors.extend(review.check_tools(ctx, ctx.get("spec_acknowledged"), tree))
        if errors:
            guard.reject(ctx, obj, errors, tree)
    errors.extend(specialist_errors(obj, role, review_v2=review.enabled(ctx), repos=repos, catalog=ctx.get("quality_checks"),
        loaded=ctx.get("loaded_rule_codes") or [], exempted=ctx.get("exempted", []),
        changed=changed, probes=probes, open_codes=ctx.get("open_codes", [])))
    if design.enabled(ctx):
        references = ctx.get("reference_repos") or []
        errors.extend(design.validate(obj, repos, references, work=ctx["work"]["design_plan"]))
        if not errors:
            proofs = design_probes(obj, cfg.code_roots, [*repos, *references])
            errors.extend(design.validate(obj, repos, references, proofs))
            obj["design_evidence_sha"] = design.fingerprint(obj, proofs)
            obj["design_layout"] = 2
            # JSON objects lose their order in both the receipt and PostgreSQL.
            # Preserve the author's section sequence as arrays, like logic steps.
            detail = obj["design"].get("detail") or {}
            obj.setdefault("design_section_order", [list(f["specifics"]) for f in detail.get("features", [])])
            try:
                design.ordered_view(obj)
            except ValueError as exc:
                errors.append(dict(field="design_section_order", reason=str(exc)))
    if errors:
        guard.reject(ctx, obj, errors, tree)


def compact_rules(data, previous, known):
    """Allow deltas only after a matching full response in this execution."""
    if not data.get("rules_sha256") or "rules" not in data:
        return previous
    hashes = {r["rule_code"]: digest(r) for r in data["rules"]}
    if known and previous and known == previous[0]:
        old = previous[1]
        data["rule_codes"] = list(hashes)
        if known == data["rules_sha256"]:
            data.pop("rules")
            data["unchanged"] = True
        elif data.get("incremental"):
            data["rules"] = [r for r in data["rules"] if old.get(r["rule_code"]) != hashes[r["rule_code"]]]
            data["removed_codes"] = sorted(set(old) - set(hashes))
            data["delta"] = True
    return data["rules_sha256"], hashes
