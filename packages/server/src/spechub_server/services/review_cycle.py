"""Freeze independent review scope, keep adjudications on immutable runs."""
from sqlalchemy import select

from spechub_content import review, review_report
from spechub_content.quality import evidence_id
from spechub_content.requirements import source_hash
from spechub_server.models import Artifact, Run
from spechub_server.services.handoff import _note
from spechub_server.services.state_machine import DomainError


async def latest(db, track, role):
    return await db.scalar(select(Run).where(
        Run.track_id == track.id, Run.role == role, Run.status == "succeeded",
        Run.output_json["outcome"].as_string().is_distinct_from("need_human")
    ).order_by(Run.started_at.desc()).limit(1))


async def prepare(db, track, h, design):
    if h["role"] not in ("development", "code-review", "design"):
        return
    prior = await latest(db, track, "code-review")
    scope = (prior.input_scope or {}) if prior else {}
    old = scope.get("_handoff", {})
    state = scope.get("_review_state", {})
    if not state or any(old.get(k) != h.get(k) for k in
                        ("req_snapshot_sha", "design_snapshot_sha", "contract_version")):
        state = {}
    role = h["role"]
    if role == "design":
        if state.get("next") == "DESIGN_RUNNING":
            h["design_conflicts"] = [dict(id=a["id"], observation=_note(a["observation"]), basis=_note(a["basis"]))
                for a in prior.output_json["review"]["investigations"] if a["decision"] == "redesign"]
            h["design_conflicts"].extend(dict(id=i["id"], observation=_note(i["observed"]), basis=_note(i["basis"]))
                for i in prior.output_json["sql_open_findings"] if any(e["repo"] == "@design" for e in i["evidence"]))
        return
    if (old.get("design_execution_id") != h.get("design_execution_id")
            or old.get("workspace", {}).get("allowed_repos") != h["workspace"]["allowed_repos"]
            or old.get("workspace", {}).get("branch") != h["workspace"]["branch"]):
        state = {}
    if role == "development":
        if state.get("next") == "DEVELOPMENT_RUNNING" and prior.output_json["code_tree_sha"] == track.code_tree_sha:
            if (h.get("specialist") or {}).get("development_template") != 2:
                raise DomainError("REVIEW_UPGRADE_REQUIRED", "定向整改需使用支持 V2 的开发客户端")
            h["fixes"] = [dict(id=i["id"], title=i["title"], action="fix", reason=i["basis"],
                               targets=[dict(origin="review", source=i["id"], cases=[], acceptance=i["acceptance"], locations=i["evidence"],
                                             trigger=i["trigger"], suggestion=i["suggestion"], premise=i["premise"])])
                          for i in state["issues"] if i["severity"] in ("Blocker", "Major")]
            h["sources"] = {}
        return
    pending = state.get("next") == "REVIEW_RUNNING"
    if not review.enabled(h):
        if pending or state.get("next") == "DEVELOPMENT_RUNNING":
            raise DomainError("REVIEW_UPGRADE_REQUIRED", "前提复核需要 V2 评审客户端")
        return
    dev = await latest(db, track, "development")
    if not dev or not track.code_tree_sha or (dev.output_json or {}).get("code_tree_sha") != track.code_tree_sha:
        raise DomainError("REVIEW_SNAPSHOT_STALE", "缺少本轮开发快照，无法确定评审基线")
    index = dev.input_scope.get("_file_index")
    if index is None:
        raise DomainError("REVIEW_INDEX_MISSING", "旧开发任务缺少文件索引，请使用原协议完成")
    old_index = scope.get("_file_index", {})
    same_base = state and old["workspace"]["git_bases"] == h["workspace"]["git_bases"]
    incremental = bool(same_base and old_index and index and all(old_index.values()) and all(index.values()))
    delta = {p for p in set(index) | set(old_index) if index.get(p) != old_index.get(p)}
    issues = [dict(i) for i in state.get("issues", [])]
    if issues and not pending and dev.started_at > prior.started_at:
        challenges = {x["id"]: x.get("counterevidence") for x in
                      (dev.output_json.get("development") or {}).get("fixes", []) if x.get("counterevidence")}
        for i in issues:
            if i["id"] in challenges:
                i.update(pending=True, counterevidence=_note(challenges[i["id"]]))
    if pending and prior.output_json["code_tree_sha"] != track.code_tree_sha:
        raise DomainError("REVIEW_SNAPSHOT_STALE", "复核前代码已变化")
    if pending:
        files = state["files"]
    elif incremental and delta and delta <= index.keys():
        files = sorted(delta)
    else:
        incremental = False
        files = sorted(index)
    h.pop("review_delta", None)
    if incremental or pending:
        h["review_delta"] = files
    pending = any(i["pending"] for i in issues)
    attempts = {}
    if (issues and same_base and dev.started_at > prior.started_at
            and dev.output_json["code_tree_sha"] != prior.output_json["code_tree_sha"]):
        fixed = {f["id"]: f for f in (dev.output_json.get("development") or {}).get("fixes", [])}
        for f in dev.input_scope.get("_handoff", {}).get("fixes", []):
            if f["id"] in fixed:
                for target in f.get("targets", []):
                    original = next((i for i in issues if i["id"] == target["source"]), None)
                    if (original and not original["pending"]
                            and fixed[f["id"]].get("premise") == original["premise"]):
                        attempts[target["source"]] = dev.execution_id
                        original["history"] = [*original.get("history", []),
                            dict(execution=dev.execution_id, action=_note(fixed[f["id"]]["action"]))][-2:]
    plan = dict(mode="premise" if pending else "delta" if incremental else "full",
                repos=track.change_repos, files=files, previous=issues, attempts=attempts,
                excluded=state.get("excluded", {}), round=state.get("round", 0) + 1,
                automatic=state.get("automatic", 0), side=track.track_type,
                directory=f"tracks/{track.track_key}/03-review/{h['execution_id']}/",
                scope_changed=not incremental and "planned_files" in design and
                    set(design.get("planned_files") or []) != set(files),
                instructions=review.instructions(track.track_type))
    plan["design_sql"] = {a["path"]: a["sha256"] for a in h["artifacts"] if
                          "/02-design/" in a["path"] and a["path"].lower().endswith(".sql")}
    plan["actions"] = {p: dev.output_json.get("file_actions", {}).get(p, "待核对") for p in files}
    plan["references"] = [f"{a['path']} · v{a['version']}" for a in h["artifacts"]]
    plan["references"].extend(f"{d['gate']} · {d['gate_id']}" for d in h["decisions"])
    return plan


def attach(work, plan):
    pending = any(i["pending"] for i in plan["previous"])
    if pending:
        work.update(method="code-review.premise_review", reason="重复整改或存在反证",
                    steps="新会话独立验证共同前提，逐项提供预测、成败分布、直接观察与新依据，不得继续盲改。")
    elif plan["mode"] == "full":
        work.update(method="code-review.initial", reason="首次评审或差异不完整", steps="完整核查净变更、所有获批功能和历史影响。")
    plan["features"] = [f["name"] for f in work.get("design_brief", {}).get("features", [])] if (
        plan["mode"] == "full") else []
    if plan["mode"] == "full":
        plan["feature_index"] = work.get("design_brief", {}).get("features", [])
    work["review_plan"] = plan


def decide(plan, obj, states):
    issues = []
    excluded = dict(plan["excluded"])
    details = obj["review"]
    for item in details["recheck_results"]:
        if item["status"] == "excluded":
            old = next(x for x in plan["previous"] if x["id"] == item["id"])
            excluded[item["id"]] = dict(basis=old["basis"], trigger=old["trigger"], feature=old["feature"],
                                         evidence=item["evidence"])
    history = {i["id"]: i.get("history", []) for i in plan["previous"]}
    for i in obj["open_findings"] + obj["sql_open_findings"]:
        row = {k: i[k] for k in ("id", "feature", "title", "trigger", "premise", "suggestion", "acceptance",
                                  "severity", "evidence", "basis", "check_id") if k in i}
        row.update(states.get(i["id"], dict(attempts=[], pending=False)))
        excluded.pop(i["id"], None)
        row["history"] = history.get(i["id"], []) if row["attempts"] else []
        issues.append(row)
    auto = plan["automatic"]
    if any(i["pending"] for i in issues) and plan["mode"] == "premise":
        # A dispute about a second issue must not start a chain of unattended investigations.
        stage = "CODE_CONFIRMING"
    elif any(i["pending"] for i in issues):
        stage = "REVIEW_RUNNING"
    elif any(i["decision"] == "redesign" for i in details["investigations"]):
        stage = "DESIGN_RUNNING"
    elif any(i["severity"] in ("Blocker", "Major") and any(
            e["repo"] == "@design" for e in i["evidence"]) for i in issues):
        stage = "DESIGN_RUNNING"
    elif any(i["severity"] == "Needs manual confirmation" for i in issues):
        stage = "CODE_CONFIRMING"
    elif any(i["severity"] in ("Blocker", "Major") for i in issues):
        # No unattended fourth development cycle, even if identifiers change.
        stage = "DEVELOPMENT_RUNNING" if auto < 3 else "CODE_CONFIRMING"
        auto += int(stage == "DEVELOPMENT_RUNNING")
    else:
        stage = None
    return dict(issues=issues, excluded=excluded, round=plan["round"], files=plan["files"],
                automatic=auto, next=stage)


async def sql_probes(db, track, obj, plan):
    proofs = {}
    for path, sha in plan["design_sql"].items():
        doc = await db.scalar(select(Artifact).where(
            Artifact.track_id == track.id, Artifact.rel_path == path
        ).order_by(Artifact.version.desc()).limit(1))
        if not doc or doc.sha256 != sha or source_hash(doc.content_text) != sha:
            raise DomainError("REVIEW_SQL_STALE", "设计 SQL 已变化，请重新确认")
        lines = doc.content_text.splitlines()
        rows = obj.get("sql_open_findings")
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or not isinstance(row.get("evidence"), list):
                continue
            for e in row.get("evidence", []):
                if not isinstance(e, dict) or not isinstance(e.get("symbol", ""), str):
                    continue
                line = e.get("line")
                if (e.get("repo") == "@design" and e.get("file") == path and type(line) is int
                        and 1 <= line <= len(lines) and (e.get("symbol") or "") in lines[line-1]):
                    key = evidence_id("@design", path, line, e.get("symbol"))
                    proofs[key] = dict(status="located", repo="@design", path=path)
    return proofs


def publish(db, story, track, run, req, handoff, user_id):
    obj = req.result_json
    plan = handoff["work"]["review_plan"]
    states = review.failure_state(plan, review.Review.model_validate(obj["review"]))
    state = decide(plan, obj, states)
    run.input_scope = {**run.input_scope, "_review_state": state}
    plan = dict(plan, next_label={
        "DESIGN_RUNNING": "返回方案设计，修订后重新确认",
        "REVIEW_RUNNING": "暂停整改，先独立复核共同前提",
        "DEVELOPMENT_RUNNING": "按问题编号定向整改",
        "CODE_CONFIRMING": "存在关键争议或达到自动整改上限，交人工裁定",
        None: "按测试策略继续，交付仍需人工确认",
    }[state["next"]])
    for j, path in enumerate(obj["report_paths"]):
        html = review_report.render(title=story.title, story_key=story.story_key, track=track.track_key,
            execution_id=run.execution_id, report_name="SQL 评审报告" if j else "代码评审报告",
            sections=review.sections(obj, plan, req.repo_branches, sql=bool(j)))
        db.add(Artifact(story_id=story.id, track_id=track.id, kind="sql_review" if j else "code_review",
                        rel_path=path, version=1, sha256=source_hash(html), content_text=html, uploaded_by=user_id))
    return state["next"]
