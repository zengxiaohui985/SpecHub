"""SpecHub Local MCP Bridge Server exposing all 23 authoritative tools (aligned with docs/15)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import posixpath
import sqlite3
import tempfile
import time
import traceback
from contextvars import ContextVar
from uuid import uuid4
from pathlib import Path
from typing import Any, Callable, Literal

logger = logging.getLogger(__name__)

from pydantic import BaseModel, Field

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - fallback for mcp 1.x
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]


class ArtifactFileInput(BaseModel):
    """Single workspace file entry submitted via `artifact_commit`."""

    rel_path: str = Field(
        ...,
        description="相对工作区根目录的路径，例如 '01-requirement/req.md'、'tracks/<track_key>/02-design/design.md' 或 'tracks/<track_key>/.receipts/<execution_id>.json'",
    )
    kind: str = Field(
        default="doc",
        description="产物类别，如 'requirement_doc' | 'design_doc' | 'sql_script' | 'handoff_json' | 'release_checklist'",
    )
    content: str | None = Field(
        default=None,
        description="文件文本正文（推荐直接传入，由 Bridge 负责原子落盘并同步中心库）",
    )

# Import builtin SPI adapters so `__init_subclass__` auto-registers them on startup
import spechub_bridge.adapters.api_platform_builtin  # noqa: F401
import spechub_bridge.adapters.git_host_builtin  # noqa: F401
import spechub_bridge.adapters.requirement_builtin  # noqa: F401
from spechub_bridge.adapters.usage_builtin import OpenCode1UsageCollector
from spechub_bridge.adapters.base import (
    ApiPlatformAdapter,
    GitHostAdapter,
    RequirementSourceAdapter,
    UsageCollectorAdapter,
    load_external_plugin_dirs,
)
from spechub_bridge import specialists
from spechub_bridge.drafts import Drafts, template
from spechub_bridge.compliance_engine import PackManager, enforce_spec_admission_gate
from spechub_bridge.config import LocalBridgeConfig, config_file_path, load_local_config
from spechub_bridge.quality import check_evidence, delta_index, design_probes, java_layout_index
from spechub_bridge.handoff import in_workspace, materialize, receipt, write_json
from spechub_bridge.responses import Level, project
from spechub_content.receipts import ReceiptError, parse_receipt
from spechub_content import delivery, design as design_v2, development, requirements
from spechub_bridge.executors.code_search_exec import retest_focus, snapshot_view
from spechub_bridge.executors.repo_discovery import project_origins, request_indexes
from spechub_bridge.executors.git_exec import (
    build_review_snapshot,
    commit_and_push_repos,
    development_branch,
    inspect_repos_root,
    prepare_clean_branches,
    resolve_repo_path,
)
from spechub_bridge.executors.knowledge_exec import read_knowledge_file
from spechub_bridge.executors.review_report_exec import render_review_html_report
from spechub_bridge.executors.test_report_exec import (
    classify_snapshot_risk_signals,
    collect_snapshot_local_texts,
    normalize_plan,
    render_test_analysis_report,
    save_test_plan,
)
from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from spechub_bridge.opencode_wake import (
    BRIDGE_CODE_VERSION,
    GateWakeWatcher,
    discover_opencode_url,
    get_opencode_session_info,
    resolve_opencode_session_detailed,
)
from spechub_bridge.remote_client import ServerApiClient
from spechub_bridge.repo_locks import reconcile, track_operation, watch_locks

# 25 Tools x 7 Roles Whitelist Matrix (docs/15 Section 1.3 + docs/optimization/27)
WORKER_TOOL_ROLES: dict[str, set[str]] = {
    "spec_get_rules": {"requirement", "design", "development", "code-review", "test-analysis", "delivery"},
    "spec_lint_files": {"design", "development", "code-review"},
    "knowledge_read": {"requirement", "design", "development", "code-review", "test-analysis", "delivery"},
    "git_prepare_branch": {"development"},
    "git_review_snapshot": {"development", "code-review", "test-analysis", "delivery"},
    "git_commit_push": {"delivery", "orchestrator"},
    "git_create_mr": {"delivery", "orchestrator"},
    "requirement_fetch": {"requirement"},
    "artifact_commit": {"requirement", "design", "development", "code-review", "test-analysis", "delivery"},
    "review_report_render": {"code-review"},
    "test_plan_save": {"test-analysis"},
    "test_report_render": {"test-analysis"},
    "test_finalize": {"test-analysis"},
    "api_list": {"design", "development", "code-review", "test-analysis", "delivery"},
    "api_get": {"design", "development", "code-review", "test-analysis", "delivery"},
    "api_diff": {"design", "delivery"},
    "api_publish": {"design", "delivery", "orchestrator"},
}


def _error_site(exc: Exception) -> str:
    frames = traceback.extract_tb(exc.__traceback__, limit=-1)
    if not frames:
        return type(exc).__name__
    frame = frames[-1]
    return f"{type(exc).__name__}@{Path(frame.filename).name}:{frame.lineno}"


def _verified_branches(track, snapshot):
    branches = {row["repo"]: row["branch"] for row in snapshot["snapshots"]}
    expected = track.get("target_branch")
    if expected and branches != {repo: expected for repo in track["change_repos"]}:
        raise BridgeError("BRANCH_MISMATCH", "本地分支与任务绑定不一致，禁止记账或申请确认，请先同步分支。",
                          details={"expected": expected, "actual": branches})
    return branches


class SpecHubBridgeRuntime:
    """Core runtime backing all 23 MCP tools (directly testable in Python as well as over stdio JSON-RPC)."""

    def __init__(self, cfg: LocalBridgeConfig | None = None) -> None:
        self._receipt_guard = specialists.RetryGuard()
        self._foreground_v1 = os.getenv("SPECHUB_CLIENT") == "opencode1"
        self._cfg_from_disk = cfg is None
        self._cfg_mtime: float = self._read_cfg_mtime() if self._cfg_from_disk else 0.0
        self.cfg = cfg or load_local_config()
        self.store = LocalBridgeStore(self.cfg.local_db_path)
        self.api = ServerApiClient(self.cfg, self.store)
        self.pack_mgr = PackManager(self.cfg.pack_paths, self.cfg.role_skills_override)
        self.wake_watcher = GateWakeWatcher(self.store, self.api)
        # The receipt watcher and a worker may be using the same runtime concurrently.
        self._drafts = Drafts()
        self._failure_context = ContextVar("failure_context", default=None)
        self._call_id = ContextVar('call_id', default=None)
        self._audit_ctx: ContextVar[dict[str, str | None]] = ContextVar("audit_ctx", default={})
        self._orch_sessions: dict[str, str] = {}
        self._gate_tracks: dict[str, str] = {}  # Older servers omit track_id in gate_wait.
        # Scan user global & project external adapter directories (`~/.spechub/adapters/*.py`)
        load_external_plugin_dirs([self.cfg.home_dir / "adapters", Path.cwd() / ".spechub" / "adapters"])

    @staticmethod
    def _read_cfg_mtime() -> float:
        try:
            p = config_file_path()
            return p.stat().st_mtime if p.exists() else 0.0
        except OSError:
            return 0.0

    def _maybe_reload_config(self) -> None:
        """Hot-reload `~/.spechub/config.json` when modified on disk (no MCP restart needed)."""
        if not self._cfg_from_disk:
            return
        cur_mtime = self._read_cfg_mtime()
        if cur_mtime != self._cfg_mtime:
            self.cfg = load_local_config()
            self.api.cfg = self.cfg
            self.pack_mgr = PackManager(self.cfg.pack_paths, self.cfg.role_skills_override)
            self._cfg_mtime = cur_mtime

    # ---------- Gateway Auth & Audit Wrapper ----------

    def _track_info(self, track_id: str, **kwargs) -> dict[str, Any]:
        data = self.api.request("GET", f"/api/v1/tracks/{track_id}", **kwargs)
        if data.get("track", {}).get("track_id") == track_id:
            self._audit_ctx.set({**self._audit_ctx.get(), "track_id": track_id})
        project_origins.set(data.pop("_repo_origins", None))
        return data

    def _verify_worker_token(self, run_token: str, tool_name: str) -> dict[str, Any]:
        tok = (run_token or "").strip()
        if not tok:
            raise BridgeError(
                "RUN_TOKEN_REQUIRED",
                f"工具 {tool_name} 属于子角色执行工具，必须显式传入派发时获得的 run_token (rt_xxx)。",
            )
        ctx = self.api.request("POST", "/api/v1/runs/verify-token", json_body={"run_token": tok})
        project_origins.set(ctx.pop("_repo_origins", None))
        self._audit_ctx.set({
            "role": ctx.get("role") or "orchestrator",
            "track_id": ctx.get("track_id"),
            "run_id": ctx.get("run_id"),
        })
        allowed_roles = WORKER_TOOL_ROLES.get(tool_name, set())
        if ctx["role"] not in allowed_roles:
            raise BridgeError(
                "ROLE_FORBIDDEN",
                f"角色越权拦截：工具 {tool_name} 仅允许角色 {sorted(allowed_roles)} 调用，当前 run_token 绑定角色为 '{ctx['role']}'。",
            )
        return ctx

    def _forbid_worker_token_on_master(self, run_token: str | None, tool_name: str) -> None:
        if run_token and run_token.strip():
            raise BridgeError(
                "ROLE_FORBIDDEN",
                f"主控工具 {tool_name} 仅允许总指挥 (orchestrator) 在主会话调用，严禁子角色持 run_token 越权调用！",
            )

    def _ack_spec_on_server(
        self,
        run_id: str,
        bundle_id: str,
        rule_codes: list[str],
        *,
        test_evidence: dict[str, Any] | None = None,
        selection: dict[str, Any] | None = None,
    ) -> None:
        body: dict[str, Any] = {"spec_bundle_id": bundle_id, "rule_codes": rule_codes}
        if selection is not None:
            body["selection"] = selection
        if test_evidence is not None:
            body["test_evidence"] = test_evidence
        self.api.request(
            "POST",
            f"/api/v1/runs/{run_id}/spec-ack",
            json_body=body,
            is_write=True,
        )

    @staticmethod
    def _canonical_sha256(obj: Any) -> str:
        raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _compute_live_test_rules(
        self,
        *,
        stack_profile: str,
        role: str,
        change_repos: list[str],
        git_bases: dict[str, str] | None = None,
        manager: PackManager | None = None,
        snap: dict[str, Any] | None = None,
        extra_files: list[str] | None = None,
        extra_tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Re-evaluate current pack rules against live snapshot + untracked text bodies (Findings A & C)."""
        merged_tags = list(dict.fromkeys(str(t) for t in (extra_tags or []) if t))
        unreadable: list[str] = []
        eff_snap = snap
        if eff_snap is None and change_repos and self.cfg.code_roots:
            eff_snap = build_review_snapshot(
                git_bases=git_bases,
                repos=change_repos,
                code_roots=self.cfg.code_roots,
                extra_noise=self.cfg.extra_noise_patterns,
                include_untracked_texts=True,
            )
        if isinstance(eff_snap, dict):
            _, unreadable = collect_snapshot_local_texts(eff_snap)
            sig = classify_snapshot_risk_signals(eff_snap)
            for t in sig.get("risk_tags") or []:
                if t not in merged_tags:
                    merged_tags.append(t)

        manager = manager or self.pack_mgr
        prof = manager.load_profile(stack_profile)
        pack_missing = not bool(prof)
        rules = manager.select_snapshot(stack_profile, role, eff_snap, extra_files, extra_tags)
        codes = [r["rule_code"] for r in rules]
        rules_sha = self._canonical_sha256(rules)
        return {
            "rules": rules,
            "rule_codes": codes,
            "rules_sha256": rules_sha,
            "pack_missing": pack_missing,
            "unreadable_files": unreadable,
            "merged_tags": merged_tags,
            "snap": eff_snap,
        }

    def _probe_current_rules_for_track(
        self,
        *,
        story_key: str,
        track_key: str,
        stack_profile: str,
        change_repos: list[str],
        execution_id: str | None = None,
        git_bases: dict[str, str] | None = None,
    ) -> tuple[str | None, str]:
        """Compute live `rules_sha256` for Gate #3 / task_record drift detection without ever faking verification."""
        if not self.cfg.pack_paths:
            return None, "unknown"
        extra_files: list[str] = []
        extra_tags: list[str] = []
        bound_projects = False
        if execution_id:
            try:
                ws_dir = self.store.get_workspace_dir(Path(self.cfg.workspace_root), story_key, track_key)
                rl_p = ws_dir / "tracks" / track_key / "03-test" / execution_id / ".rules-lock.json"
                if rl_p.is_file():
                    rl = json.loads(rl_p.read_text(encoding="utf-8"))
                    extra_files = list(rl.get("extra_files") or [])
                    extra_tags = list(rl.get("extra_tags") or [])
                    bound_projects = bool(rl.get("bound_projects"))
            except Exception:  # noqa: BLE001
                pass
        if change_repos and not self.cfg.code_roots:
            return None, "unknown"
        try:
            live = self._compute_live_test_rules(
                git_bases=git_bases,
                manager=self.pack_mgr.bind(change_repos, self.cfg.code_roots) if bound_projects else self.pack_mgr,
                stack_profile=stack_profile,
                role="test-analysis",
                change_repos=change_repos,
                extra_files=extra_files,
                extra_tags=extra_tags,
            )
            return live["rules_sha256"], "verified"
        except Exception:  # noqa: BLE001
            return None, "unknown"

    def _execute_audited(
        self,
        tool_name: str,
        fn: Callable[[], tuple[str, str | None, str | None, dict[str, Any]]],
    ) -> dict[str, Any]:
        start = time.monotonic()
        self._maybe_reload_config()
        call = {"call_id": uuid4().hex, "bridge_code_version": BRIDGE_CODE_VERSION}
        if self._call_id.get():
            call["parent_call_id"] = self._call_id.get()
        call_token = self._call_id.set(call["call_id"])
        failure_token = self._failure_context.set(None)
        audit_token = self._audit_ctx.set({})
        origins_token = project_origins.set(None)
        indexes_token = request_indexes.set({})
        try:
            role, track_id, run_id, data = fn()
            if tool_name == "task_inspect":
                data["bridge_code_version"] = BRIDGE_CODE_VERSION
            elif tool_name == "task_dispatch":
                brief = data.get("work_brief") or {}
                call.update(specialist_enabled=data.get("specialist_enabled", False),
                            method=brief.get("method"), rules=brief.get("rules"), preflight=brief.get("preflight"),
                            local_tools=data.get("local_tools"), handoff_status=data.get("handoff_status"))
            elif tool_name == "task_record" and "orchestrator_usage" in data:
                call["orchestrator_usage"] = data["orchestrator_usage"]
            dur = int((time.monotonic() - start) * 1000)
            self.api.record_audit_best_effort(
                track_id=track_id,
                run_id=run_id,
                tool_name=tool_name,
                role=role,
                status="ok",
                error_code=None,
                duration_ms=dur,
                summary=call,
            )
            return {"ok": True, "data": data}
        except BridgeError as exc:
            dur = int((time.monotonic() - start) * 1000)
            st = "forbidden" if exc.code == "ROLE_FORBIDDEN" else "error"
            if context := self._failure_context.get():
                key = self._canonical_sha256([BRIDGE_CODE_VERSION, context, exc.code])[:20]
                call["blocker_id"] = exc.details["blocker_id"] = key
            self.api.record_audit_best_effort(
                track_id=self._audit_ctx.get().get("track_id"),
                run_id=self._audit_ctx.get().get("run_id"),
                tool_name=tool_name,
                role=self._audit_ctx.get().get("role") or "orchestrator",
                status=st,
                error_code=exc.code,
                duration_ms=dur,
                summary={**call, "message": exc.message[:200]},
            )
            return exc.to_envelope()
        except Exception as exc:  # noqa: BLE001
            dur = int((time.monotonic() - start) * 1000)
            details = {"source": _error_site(exc), "bridge_code_version": BRIDGE_CODE_VERSION}
            if context := self._failure_context.get():
                key = self._canonical_sha256([BRIDGE_CODE_VERSION, context, "INTERNAL_BRIDGE_ERROR", details["source"]])[:20]
                call["blocker_id"] = details["blocker_id"] = key
            self.api.record_audit_best_effort(
                track_id=self._audit_ctx.get().get("track_id"),
                run_id=self._audit_ctx.get().get("run_id"),
                tool_name=tool_name,
                role=self._audit_ctx.get().get("role") or "orchestrator",
                status="error",
                error_code="INTERNAL_BRIDGE_ERROR",
                duration_ms=dur,
                summary={**call, "exception": _error_site(exc)},
            )
            return {
                "ok": False,
                "code": "INTERNAL_BRIDGE_ERROR",
                "message": f"Bridge 内部执行异常: {type(exc).__name__}: {exc}",
                "details": details,
                "retryable": False,
            }
        finally:
            request_indexes.reset(indexes_token)
            project_origins.reset(origins_token)
            self._failure_context.reset(failure_token)
            self._call_id.reset(call_token)
            self._audit_ctx.reset(audit_token)

    # ==================== DOMAIN A: TASK & STATE MACHINE (5) ====================

    def task_init(
        self,
        *,
        track_type: str,
        story_key: str | None = None,
        project_key: str | None = None,
        external_source: str = "inline",
        external_ref: str | None = None,
        title: str | None = None,
        figma_url: str | None = None,
        track_key: str | None = None,
        stack_profile: str | None = None,
        test_analysis_policy: str | None = None,
        test_analysis_reason: str | None = None,
        run_token: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            self._forbid_worker_token_on_master(run_token, "task_init")
            ws_root = Path(self.cfg.workspace_root)
            res = self.api.request(
                "POST",
                "/api/v1/tasks/init",
                json_body={
                    "story_key": story_key,
                    "project_key": project_key,
                    "external_source": external_source,
                    "external_ref": external_ref,
                    "title": title,
                    "figma_url": figma_url,
                    "track_type": track_type,
                    "track_key": track_key,
                    "stack_profile": stack_profile,
                    "workspace_hint": str(ws_root),
                    "test_analysis_policy": test_analysis_policy,
                    "test_analysis_reason": test_analysis_reason,
                },
                is_write=True,
            )
            ws_dir = self.store.ensure_workspace_dir(ws_root, res["story_key"], res["track_key"])
            synced_files: list[str] = []
            # When joining an existing Story with confirmed requirements, auto-sync shared 01-requirement/*
            if story_key and res.get("req_status") == "confirmed":
                synced_files = self._sync_artifacts_to_disk(res["story_id"], res["track_id"], ws_dir)
            res["workspace_dir"] = str(ws_dir)
            res["synced_shared_files"] = synced_files
            return "orchestrator", res["track_id"], None, res

        return self._execute_audited("task_init", _run)

    def _prepare_handoff(self, data, ws_dir, baseline=None):
        # A dispatch already committed on the server. Preserve the only copy of
        # run_token in the response even if optional local enrichment crashes.
        original = data.get("handoff")
        if not original:
            return
        try:
            original["local_tools"] = specialists.local_tools(self.cfg)
            if original.get("role") == "test-analysis":
                original["test_template"] = template(original.get("quality_checks") or {}, (original.get("test") or {}).get("case_template"))
            if baseline is not None and original.get("specialist"):
                data["work_brief"] = specialists.brief(original, baseline)
            materialize(data, ws_dir, self.cfg.code_roots, self.cfg.extra_noise_patterns, self.cfg.knowledge_root)
        except Exception as exc:
            site = _error_site(exc)
            logger.warning("Local handoff unavailable: %s", site)
            data.update(handoff=original, handoff_status="inline",
                        handoff_warning=f"本地交接失败（{site}），请按本次执行的内联交接继续，禁止重派。")

    def task_inspect(
        self,
        *,
        track_id: str | None = None,
        story_key: str | None = None,
        run_token: str | None = None,
        sync_artifacts: bool = False,
        brief: bool = False,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            role = "orchestrator"
            r_id: str | None = None
            t_id = track_id
            if run_token and run_token.strip():
                ctx = self.api.request("POST", "/api/v1/runs/verify-token", json_body={"run_token": run_token.strip()})
                role = ctx["role"]
                r_id = ctx["run_id"]
                t_id = ctx["track_id"]

            if t_id:
                data = self._track_info(t_id)
                ws_dir = self.store.get_workspace_dir(
                    Path(self.cfg.workspace_root),
                    data["story"]["story_key"],
                    data["track"]["track_key"],
                )
                data["workspace_dir"] = str(ws_dir)
                if brief or run_token:
                    for key in ("last_completed_run", "latest_run"):
                        if isinstance(data.get(key), dict):
                            data[key].pop("output_json", None)
                # Zero-loss receipt check for OC2 async subagent recovery!
                active = data.get("active_run")
                if active:
                    self._prepare_handoff(active, ws_dir)
                    if run_token and role in ("code-review", "test-analysis"):
                        data.pop("test_analysis", None)
                        data.pop("last_completed_run", None)
                        data.pop("latest_run", None)
                        data.pop("latest_gate", None)
                    receipt_file = ws_dir / "tracks" / data["track"]["track_key"] / ".receipts" / f"{active['execution_id']}.json"
                    active["local_receipt_ready"] = False
                    if receipt_file.is_file():
                        try:
                            parsed = receipt(ws_dir, data["track"]["track_key"], active, active["run_id"],
                                             active["execution_id"], track_id=t_id)
                        except BridgeError as exc:
                            active["local_receipt_error"] = exc.code
                        else:
                            active.update(local_receipt_ready=True, local_receipt_path=str(receipt_file),
                                          local_receipt_outcome=parsed["outcome"])
                if self._foreground_v1 and data.get("pending_gate") and not run_token:
                    self._gate_tracks[t_id] = data["pending_gate"]["gate_id"]
                if sync_artifacts and role not in ("code-review", "test-analysis"):
                    data["synced_files"] = self._sync_artifacts_to_disk(data["story"]["story_id"], t_id, ws_dir)
                return role, t_id, r_id, data

            if story_key:
                data = self.api.request("GET", f"/api/v1/stories/{story_key}")
                return role, None, r_id, data

            raise BridgeError("INVALID_ARGUMENTS", "task_inspect 必须传入 track_id、story_key 或 run_token 之一。")

        return self._execute_audited("task_inspect", _run)

    def _sync_artifacts_to_disk(self, story_id: str, track_id: str, ws_dir: Path) -> list[str]:
        items = self.api.request("GET", f"/api/v1/stories/{story_id}/artifacts/latest", params={"track_id": track_id})
        written: list[str] = []
        for it in items:
            dest = (ws_dir / it["rel_path"]).resolve()
            if dest.is_relative_to(ws_dir):
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(it["content_text"], encoding="utf-8")
                written.append(it["rel_path"])
        return written

    def _check_and_bind_orchestrator_session(
        self,
        track_id: str,
        orchestrator_session_id: str | None,
        *,
        enforce_agent: bool,
    ) -> tuple[str | None, str]:
        """Verify `orchestrator_session_id` runs under `spechub` agent (O1) and persist binding in `track_sessions`."""
        explicit = (orchestrator_session_id or "").strip()
        if not self._cfg_from_disk:
            return (explicit or None), ""
        # Foreground 1.x must not reuse a 2.x watcher binding or discover a different server.
        if self._foreground_v1:
            sid = explicit or os.getenv("OPENCODE_SESSION_ID", "").strip()
            if sid and enforce_agent and OpenCode1UsageCollector().session_agent(sid) != "spechub":
                raise BridgeError("ORCHESTRATOR_AGENT_MISMATCH", "无法确认 OpenCode 1.x 会话为 spechub 总指挥。")
            return (sid or None), ""
        bound_row = self.store.get_track_session(track_id)
        sid = (
            explicit
            or (os.environ.get("OPENCODE_SESSION_ID") or "").strip()
            or (bound_row["session_id"] if bound_row else "")
            or self._orch_sessions.get(track_id)
            or ""
        )
        if not sid:
            return None, ""
        oc_url = discover_opencode_url(self.cfg.opencode_server_url)
        title = bound_row["session_title"] if bound_row else ""
        if oc_url:
            info = get_opencode_session_info(oc_url, sid)
            if info:
                title = str(info.get("title") or sid)
                agent = str(info.get("agent") or "").strip()
                if enforce_agent and agent and agent != "spechub":
                    raise BridgeError(
                        "ORCHESTRATOR_AGENT_MISMATCH",
                        f"当前 OpenCode 会话 '{title}' 使用的是 '{agent}' 角色，而非 SpecHub 总指挥 'spechub'！"
                        "请先在终端把会话切换为 `spechub` agent 后再继续编排派发。",
                        details={"session_id": sid, "actual_agent": agent, "expected_agent": "spechub"},
                    )
        self._orch_sessions[track_id] = sid
        self.store.bind_track_session(track_id, sid, title)
        return sid, title

    def task_dispatch(
        self,
        *,
        track_id: str,
        role: str,
        expected_version: int,
        engine: str = "opencode2",
        engine_session_id: str | None = None,
        orchestrator_session_id: str | None = None,
        scope: dict[str, Any] | None = None,
        run_token: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            self._forbid_worker_token_on_master(run_token, "task_dispatch")
            self._audit_ctx.set({"track_id": track_id, "role": "orchestrator"})
            orch_sid, orch_title = self._check_and_bind_orchestrator_session(
                track_id, orchestrator_session_id, enforce_agent=True
            )
            if engine == "opencode1":
                if orch_sid:
                    self._orch_sessions[track_id] = orch_sid
                else:
                    self._orch_sessions.pop(track_id, None)
            inspected = self._track_info(track_id)
            tr = inspected["track"]
            st = inspected["story"]
            active = inspected.get("active_run")
            if active and tr.get("version") == expected_version:
                raise BridgeError("TRACK_ALREADY_IN_FLIGHT", "已有在途任务，请先 task_inspect 检查回执，禁止重派。",
                                  details=dict(active_run_id=active.get("run_id"), execution_id=active.get("execution_id")))
            planned_branch = None
            self._failure_context.set([track_id, role, tr.get("change_repos"), tr.get("git_bases"),
                                       (scope or {}).get("base_ref")])
            if role == "development":
                planned_branch = tr.get("target_branch") or development_branch(st)
                if tr.get("git_protocol") != 1:
                    raise BridgeError("GIT_PROTOCOL_MISMATCH", "请先更新 SpecHub 服务端，当前版本不支持开发基线校验。")
                base = (scope or {}).get("base_ref")
                if base is not None and (not isinstance(base, str) or not base.strip()):
                    raise BridgeError("INVALID_BASE_REF", "scope.base_ref 必须是已确认的基线引用。")
                if tr.get("target_branch") and not tr.get("git_bases") and not base:
                    raise BridgeError("GIT_BASE_MISSING", "旧任务未保存基准，请在 scope.base_ref 指定原始提交。")
                paths = {str(resolve_repo_path(r, self.cfg.code_roots)[0].resolve()) for r in tr["change_repos"]}
                for lock in reconcile(self.store, self.api, paths=paths, release=False):
                    if lock["track_id"] != track_id and lock["state"] not in ("completed", "cancelled"):
                        raise BridgeError("LOCAL_REPO_LOCKED", f"工程由 {lock['story_key']} 占用，请核实后再派发。")
                preview = prepare_clean_branches(change_repos=tr["change_repos"], code_roots=self.cfg.code_roots,
                    branch_name=planned_branch, base_ref=base, story_key=st["story_key"], track_id=track_id,
                    existing_target_branch=tr.get("target_branch"), git_bases=tr.get("git_bases"),
                    store=self.store, extra_noise=self.cfg.extra_noise_patterns, preview=True)
            stack_prof = tr["stack_profile"]
            manager, contract = specialists.prepare(self.cfg, self.pack_mgr, tr, role)
            prof_cfg = manager.load_profile(stack_prof)
            baseline = (manager.select_rules_for_context(stack_profile=stack_prof, role=role)
                        if contract and contract["rules"] else [])
            req_packs = ((prof_cfg.get("roles") or {}).get(role) or {}).get("required") or []
            bundle_id = f"bundle_{stack_prof}_{role}_" + hashlib.sha256(",".join(req_packs).encode()).hexdigest()[:8]

            # A successful POST consumes the track version. Prove that the worker
            # can write its receipt before asking the server to create a Run.
            try:
                ws_dir = self.store.get_workspace_dir(Path(self.cfg.workspace_root), st["story_key"], tr["track_key"])
                receipts = ws_dir / "tracks" / tr["track_key"] / ".receipts"
                with tempfile.NamedTemporaryFile(dir=receipts, prefix=".dispatch-") as check:
                    check.write(b"ok")
                    check.flush()
            except (OSError, sqlite3.Error) as exc:
                raise BridgeError(
                    "WORKSPACE_NOT_READY",
                    f"未派发任务，工作区或回执目录不可写（{type(exc).__name__}）。请检查目录、权限及磁盘空间。",
                    retryable=True,
                ) from exc

            tools_available = specialists.local_tools(self.cfg)
            dispatch_scope = dict(scope or {})
            dispatch_scope["_lint_required"] = bool(prof_cfg.get("linter") or dispatch_scope.get("_lint_required"))
            data = self.api.request(
                "POST",
                f"/api/v1/tracks/{track_id}/dispatch",
                json_body={
                    "role": role,
                    "expected_version": expected_version,
                    "engine": engine,
                    "engine_session_id": engine_session_id,
                    "spec_bundle_id": bundle_id,
                    "scope": dispatch_scope,
                    **({"specialist": contract} if contract else {}),
                },
                is_write=True,
            )
            receipt_rel = f"tracks/{tr['track_key']}/.receipts/{data['execution_id']}.json"
            data["required_packs"] = req_packs
            data["workspace_dir"] = str(ws_dir)
            data["track_key"] = tr["track_key"]
            data["receipt_rel_path"] = receipt_rel
            data["change_repos"] = tr.get("change_repos") or []
            data["req_status"] = st.get("req_status") or "draft"
            data["target_branch"] = tr.get("target_branch") or ""
            handoff = data.get("handoff") or {}
            data["local_tools"] = tools_available
            data["specialist_enabled"] = bool(handoff.get("work"))
            if planned_branch:
                handoff["git_preflight"] = preview
                data["planned_branch"] = planned_branch
                workspace = (data.get("handoff") or {}).get("workspace")
                if isinstance(workspace, dict):
                    workspace["planned_branch"] = planned_branch
            data["bridge_code_version"] = BRIDGE_CODE_VERSION
            if engine == "opencode1":
                data["next_action"] = dict(type="start_subagent", tool="task",
                                           subagent_type=f"spechub-{role}", track_id=track_id)
            self._prepare_handoff(data, ws_dir, baseline if contract else None)

            # The Run is committed. An optional backfill watcher must never hide
            # its execution identity or turn a successful dispatch into a retry.
            if self._cfg_from_disk and engine != "opencode1" and not self._foreground_v1:
                try:
                    oc_url = discover_opencode_url(self.cfg.opencode_server_url) or ""
                    if not orch_sid and oc_url:
                        resolved = resolve_opencode_session_detailed(
                            oc_url,
                            story_key=st["story_key"],
                            exclude_session_ids=self.store.list_bound_session_ids(exclude_track_id=track_id),
                        )
                        if resolved:
                            orch_sid = resolved[0]
                    self.wake_watcher.start_receipt_backfill(
                        track_id=track_id,
                        run_id=data["run_id"],
                        execution_id=data["execution_id"],
                        story_key=st["story_key"],
                        role=role,
                        receipt_path=ws_dir / receipt_rel,
                        receipt_rel_path=receipt_rel,
                        session_id=orch_sid or "",
                        opencode_url=oc_url,
                        record_callback=self.task_record,
                    )
                except Exception as exc:
                    logger.warning("Receipt watcher unavailable for %s (%s)", data["execution_id"], type(exc).__name__)
                    data["receipt_watch_warning"] = "自动补记不可用。请按本次执行标识正常记账，不要重复派发。"
            return "orchestrator", track_id, data["run_id"], data

        return self._execute_audited("task_dispatch", _run)

    def _sync_orchestrator_usage_best_effort(
        self,
        track_id: str | None,
        engine: str = "opencode2",
        orchestrator_session_id: str | None = None,
    ) -> bool | None:
        """Best-effort sync of orchestrator (`spechub`) host session token usage, pinned per track_id."""
        if not self._cfg_from_disk or not track_id:
            return
        if self._foreground_v1:
            engine = "opencode1"
        if engine not in ("opencode1", "opencode2") or engine not in UsageCollectorAdapter.registered_names():
            return
        try:
            collector: UsageCollectorAdapter = UsageCollectorAdapter.create(engine)
            bound = (
                (orchestrator_session_id or "").strip()
                or (os.environ.get("OPENCODE_SESSION_ID") or "").strip()
                or self._orch_sessions.get(track_id)
                or None
            )
            if engine == "opencode1":
                if not bound or not collector.is_root_orchestrator(bound):
                    return False
            if bound:
                self._orch_sessions[track_id] = bound
                orch = collector.collect(bound, role="orchestrator")  # type: ignore[call-arg]
            else:
                other_bound = {sid for tid, sid in self._orch_sessions.items() if tid != track_id}
                orch = collector.collect(None, role="orchestrator", exclude_session_ids=other_bound)  # type: ignore[call-arg]
            sess_id = orch.pop("_resolved_session_id", None) or bound
            dur_ms = orch.pop("_resolved_duration_ms", None)
            if not sess_id or (orch.get("total_tokens", 0) <= 0 and not orch.get("model_name")):
                return
            self._orch_sessions[track_id] = str(sess_id)
            self.api.request(
                "POST",
                f"/api/v1/tracks/{track_id}/orchestrator-usage",
                json_body={
                    "engine": engine,
                    "engine_session_id": str(sess_id),
                    "duration_ms": dur_ms,
                    **orch,
                },
                is_write=True,
                timeout=3.0,
            )
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("orchestrator-usage sync failed for track %s: %s", track_id, exc)

    def task_record(
        self,
        *,
        track_id: str,
        run_id: str,
        execution_id: str,
        expected_version: int,
        outcome: str,
        result_json: dict[str, Any] | None = None,
        engine: str = "opencode2",
        engine_session_id: str | None = None,
        duration_ms: int | None = None,
        run_token: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            self._forbid_worker_token_on_master(run_token, "task_record")
            self._audit_ctx.set({"track_id": track_id, "role": "orchestrator", "run_id": run_id})

            inspected = self._track_info(track_id)
            active_role = (inspected.get("active_run") or {}).get("role")

            # Auto-collect host model & token usage via UsageCollector SPI
            usage: dict[str, Any] = {
                "model_name": None,
                "input_tokens": 0,
                "output_tokens": 0,
                "cached_tokens": 0,
                "total_tokens": 0,
                "usage_source": "unavailable",
                "usage_detail": None,
            }
            resolved_session_id = engine_session_id
            resolved_duration_ms = duration_ms
            # Never infer another Track's 1.x session from a coincidentally recent agent.
            if engine in UsageCollectorAdapter.registered_names() and (engine != "opencode1" or engine_session_id):
                collector: UsageCollectorAdapter = UsageCollectorAdapter.create(engine)
                if engine in ("opencode1", "opencode2"):
                    usage = collector.collect(engine_session_id, role=active_role)  # type: ignore[call-arg]
                else:
                    usage = collector.collect(engine_session_id)
                resolved_session_id = resolved_session_id or usage.pop("_resolved_session_id", None)
                # Keep session_duration_ms inside usage_detail; server computes exact single-run duration_ms!
                usage.pop("_resolved_session_id", None)
                usage.pop("_resolved_duration_ms", None)

            # Gather actual changed files & local risk signals when recording development / code-review / test-analysis
            repo_branches = {}
            payload_json = dict(result_json or {})
            file_index = {}
            layout_index = {}
            changed_files: list[str] | None = None
            test_signals: dict[str, Any] | None = None
            tr_info = inspected.get("track") or {}
            st_info = inspected.get("story") or {}
            active = inspected.get("active_run") or {}
            frozen_contract = (active.get("handoff") or {}).get("specialist") or {}
            protected = (frozen_contract.get("preflight") and outcome == "succeeded"
                         and (active_role in ("development", "design", "code-review")
                              or (active_role == "delivery" and frozen_contract.get("delivery_template") == 2)
                              or (active_role == "requirement" and frozen_contract.get("requirement_template") == 2)))
            if protected and result_json is not None:
                raise BridgeError("RECEIPT_REQUIRED", "请省略 result_json，按原角色回执记账。")
            if result_json is None:
                ws_dir = self.store.get_workspace_dir(Path(self.cfg.workspace_root), st_info["story_key"], tr_info["track_key"])
                payload_json = receipt(ws_dir, tr_info["track_key"], inspected.get("active_run") or {},
                                       run_id, execution_id, outcome, track_id=track_id)
            manager = self.pack_mgr
            if frozen_contract.get("rules") and outcome == "succeeded":
                manager = specialists.bound(self.cfg, manager, dict(tr_info, role=active_role, specialist=frozen_contract))
            prof_cfg = manager.load_profile(str(tr_info.get("stack_profile") or ""))
            stack_default_policy = prof_cfg.get("test_analysis_default_policy")
            change_repos = tr_info.get("change_repos") or []
            current_rules_sha: str | None = None
            rules_check_status: str | None = None
            if outcome == "succeeded" and active_role != "requirement" and change_repos and self.cfg.code_roots:
                try:
                    snap = build_review_snapshot(
                        git_bases=tr_info.get("git_bases"),
                        repos=change_repos,
                        code_roots=self.cfg.code_roots,
                        extra_noise=self.cfg.extra_noise_patterns,
                        include_untracked_texts=(active_role in ("code-review", "development", "test-analysis")),
                    )
                    if active_role in ("development", "code-review", "test-analysis", "delivery"):
                        repo_branches = _verified_branches(tr_info, snap)
                    flat_files: list[str] = []
                    for rs in snap["snapshots"]:
                        flat_files.extend(rs["changed_files"])
                        flat_files.extend(f"{rs['repo']}/{cf}" for cf in rs["changed_files"])
                    changed_files = flat_files
                    if protected and active_role == "development" and (
                            payload_json.get("code_tree_sha") != snap["code_tree_sha"] or
                            (tr_info.get("target_branch") and any(r["branch"] != tr_info["target_branch"] for r in snap["snapshots"]))):
                        raise BridgeError("DEVELOPMENT_SNAPSHOT_STALE", "回执后分支或代码已变化，请由开发重新核验。")
                    if protected and active_role == "delivery":
                        if payload_json.get("code_tree_sha") != snap["code_tree_sha"]:
                            raise BridgeError("DELIVERY_STALE", "交付后代码已变化，请重新核对。")
                        file_index = delta_index(snap)
                    if active_role in ("development", "code-review"):
                        file_index = delta_index(snap)
                        layout_index = java_layout_index(snap, self.cfg.code_roots)
                    if (active_role in ("code-review", "test-analysis") and tr_info.get("target_branch")
                            and any(r["branch"] != tr_info["target_branch"] for r in snap["snapshots"])):
                        raise BridgeError("BRANCH_MISMATCH", "本轮取证后仓库分支已变化。")
                    if active_role == "code-review":
                        frozen = (inspected.get("active_run") or {}).get("handoff") or {}
                        start = (frozen.get("workspace") or {}).get("start_snapshot")
                        supplied = payload_json.get("code_tree_sha")
                        if any(value and value != snap["code_tree_sha"] for value in (start, supplied)):
                            raise BridgeError("REVIEW_SNAPSHOT_STALE", "评审期间代码指纹已变化，请重新评审。")
                    if active_role == "test-analysis":
                        ws_dir = self.store.get_workspace_dir(
                            Path(self.cfg.workspace_root), str(st_info.get("story_key") or ""), str(tr_info.get("track_key") or "")
                        )
                        ta_dir = ws_dir / "tracks" / str(tr_info.get("track_key") or "") / "03-test" / execution_id
                        lock_p = ta_dir / ".snapshot-lock.json"
                        if lock_p.is_file():
                            lock_data = json.loads(lock_p.read_text(encoding="utf-8"))
                            if lock_data.get("code_tree_sha") and lock_data["code_tree_sha"] != snap["code_tree_sha"]:
                                raise BridgeError(
                                    "TEST_SNAPSHOT_STALE",
                                    "测试分析期间本地代码指纹（含 base_commit 与 diff_sha256）较第一步取证时已发生变化，拒绝登记旧证据。",
                                )
                        rec_sha = payload_json.get("code_tree_sha")
                        if isinstance(rec_sha, dict) and rec_sha and rec_sha != snap["code_tree_sha"]:
                            raise BridgeError(
                                "TEST_SNAPSHOT_STALE",
                                "测试分析期间本地代码指纹发生变化，拒绝将旧证据登记为当前结果，请重新执行测试分析。",
                            )
                        rl_p = ta_dir / ".rules-lock.json"
                        if rl_p.is_file():
                            rl = json.loads(rl_p.read_text(encoding="utf-8"))
                            live_rules = self._compute_live_test_rules(
                                manager=manager,
                                stack_profile=str(tr_info.get("stack_profile") or ""),
                                role="test-analysis",
                                change_repos=change_repos,
                                snap=snap,
                                extra_files=list(rl.get("extra_files") or []),
                                extra_tags=list(rl.get("extra_tags") or []),
                            )
                            current_rules_sha = live_rules["rules_sha256"]
                            rules_check_status = "verified"
                            if rl.get("rules_sha256") and current_rules_sha != rl.get("rules_sha256"):
                                raise BridgeError(
                                    "TEST_RULES_STALE",
                                    "规范规则自第二步选规后已发生变化（新增/修改/移除），拒绝登记过期测试分析结果。",
                                )
                    if active_role in ("code-review", "development"):
                        test_signals = classify_snapshot_risk_signals(snap)
                        current_rules_sha, rules_check_status = self._probe_current_rules_for_track(
                            git_bases=tr_info.get("git_bases"),
                            story_key=str(st_info.get("story_key") or ""),
                            track_key=str(tr_info.get("track_key") or ""),
                            stack_profile=str(tr_info.get("stack_profile") or ""),
                            change_repos=change_repos,
                        )
                    if active_role == "development" or (not protected and "code_tree_sha" not in payload_json):
                        payload_json = {**payload_json, "code_tree_sha": snap["code_tree_sha"]}
                except BridgeError as exc:
                    if protected or active_role in ("test-analysis", "code-review", "development", "delivery") or exc.code in ("TEST_SNAPSHOT_STALE", "TEST_RULES_STALE"):
                        raise
                    pass
            elif outcome == "succeeded" and active_role == "test-analysis" and not change_repos:
                current_rules_sha, rules_check_status = self._probe_current_rules_for_track(
                    story_key=str(st_info.get("story_key") or ""),
                    track_key=str(tr_info.get("track_key") or ""),
                    stack_profile=str(tr_info.get("stack_profile") or ""),
                    change_repos=[],
                    execution_id=execution_id,
                )

            evidence_probes = {}
            if outcome == "succeeded" and (active_role in ("development", "code-review")
                    or (active_role == "design" and frozen_contract.get("knowledge"))) and self.cfg.code_roots:
                evidence_probes = check_evidence(payload_json, self.cfg.code_roots, change_repos)
                if active_role == "design" and frozen_contract.get("design_template") == 2:
                    allowed = [*change_repos, *(tr_info.get("reference_repos") or [])]
                    evidence_probes.update(design_probes(payload_json, self.cfg.code_roots, allowed))

            data = self.api.request(
                "POST",
                f"/api/v1/tracks/{track_id}/record",
                json_body={
                    "run_id": run_id,
                    "execution_id": execution_id,
                    "expected_version": expected_version,
                    "outcome": outcome,
                    "engine_session_id": resolved_session_id,
                    "result_json": payload_json,
                    "changed_files": changed_files,
                    "file_index": file_index,
                    "layout_index": layout_index,
                    **({"repo_branches": repo_branches} if repo_branches else {}),
                    "evidence_probes": evidence_probes,
                    "test_analysis_signals": test_signals,
                    "stack_default_policy": stack_default_policy,
                    "current_rules_sha256": current_rules_sha,
                    "rules_check_status": rules_check_status,
                    "duration_ms": resolved_duration_ms,
                    **usage,
                },
                is_write=True,
            )
            self.wake_watcher.stop_receipt_watch(execution_id)
            if engine == "opencode1":
                parent = (OpenCode1UsageCollector().verified_parent(resolved_session_id, active_role)
                          if resolved_session_id and active_role else None)
                ok = self._sync_orchestrator_usage_best_effort(track_id, engine, parent)
                data["orchestrator_usage"] = "synced" if ok else "unavailable"
            else:
                self._sync_orchestrator_usage_best_effort(track_id, engine)
            return "orchestrator", track_id, run_id, data

        return self._execute_audited("task_record", _run)

    def task_user_event(
        self,
        *,
        track_id: str,
        expected_version: int,
        action: str,
        payload: dict[str, Any],
        run_token: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            self._forbid_worker_token_on_master(run_token, "task_user_event")
            data = self.api.request(
                "POST",
                f"/api/v1/tracks/{track_id}/user-events",
                json_body={"expected_version": expected_version, "action": action, "payload": payload},
                is_write=True,
            )
            if action in ("cancel_story", "cancel_track", "complete_delivery"):
                # Older servers omit cancelled_track_ids. Independently check each local owner.
                ids = data.get("cancelled_track_ids") if action == "cancel_story" else [track_id]
                try:
                    checked = reconcile(self.store, self.api, track_ids=set(ids) if ids else None)
                    data["local_locks_released"] = sum(row["released"] for row in checked)
                    data["locks_retained"] = [dict(track_id=r["track_id"], reason=r["state"])
                                              for r in checked if not r["released"]]
                except Exception:
                    # The remote user decision has committed. Never encourage a blind replay.
                    data["lock_warning"] = "服务端已处理，请用 spechub locks 核实本机锁。"

            return "orchestrator", track_id, None, data

        return self._execute_audited("task_user_event", _run)

    # ==================== DOMAIN B: CONFIRMATION GATES (3) ====================

    def gate_request(
        self,
        *,
        track_id: str,
        gate_type: str,
        expected_version: int,
        summary: str,
        payload: dict[str, Any],
        payload_sha256: str | None = None,
        orchestrator_session_id: str | None = None,
        run_token: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            self._forbid_worker_token_on_master(run_token, "gate_request")
            bound_orch_sid, _ = self._check_and_bind_orchestrator_session(
                track_id, orchestrator_session_id, enforce_agent=True
            )
            effective_payload = dict(payload or {})
            tr_info_prefetched: dict[str, Any] | None = None

            # O4: For confirm_code / git_authorize, force-snapshot real local `code_tree_sha` into the frozen gate payload!
            injected_sha = False
            if gate_type in ("confirm_code", "git_authorize") and self.cfg.code_roots:
                try:
                    tr_info_prefetched = self._track_info(track_id, timeout=4.0)
                    track = tr_info_prefetched.get("track") or {}
                    ch_repos = track.get("change_repos") or []
                    if ch_repos:
                        live_snap = build_review_snapshot(
                            git_bases=track.get("git_bases"),
                            repos=ch_repos,
                            code_roots=self.cfg.code_roots,
                            extra_noise=self.cfg.extra_noise_patterns,
                        )
                        branches = _verified_branches(track, live_snap)
                        if track.get("target_branch"):
                            for field in ("target_branch", "local_branch", "server_target_branch"):
                                if effective_payload.get(field) and effective_payload[field] != track["target_branch"]:
                                    raise BridgeError("BRANCH_MISMATCH", "确认内容含旧分支，请重新核对。")
                            effective_payload.update(repo_branches=branches, target_branch=track["target_branch"])
                            injected_sha = True
                        if gate_type == "git_authorize":
                            locked_sha = (tr_info_prefetched.get("track") or {}).get("code_tree_sha") or {}
                            if isinstance(locked_sha, dict) and locked_sha:
                                for rn, exp in locked_sha.items():
                                    act = live_snap["code_tree_sha"].get(rn) or {}
                                    if exp != act:
                                        raise BridgeError(
                                            "CODE_TREE_MISMATCH",
                                            f"仓库 {rn} 的本地代码指纹在确认点③之后发生变化（期望 {str(exp.get('diff_sha256'))[:10]}，实际 {str(act.get('diff_sha256'))[:10]}），请退回重新确认代码！",
                                            details={"repo": rn, "expected": exp, "actual": act},
                                        )
                        if track.get("git_bases") and track.get("target_branch"):
                            with track_operation(self.store, track_id):
                                paths = [resolve_repo_path(name, self.cfg.code_roots)[0] for name in ch_repos]
                                self.store.acquire_repo_locks(paths, tr_info_prefetched["story"]["story_key"],
                                                              track_id, track["target_branch"])
                        if effective_payload.get("code_tree_sha") != live_snap["code_tree_sha"]:
                            effective_payload["code_tree_sha"] = live_snap["code_tree_sha"]
                            injected_sha = True
                        all_cf = [
                            f"{s_item['repo']}/{cf}"
                            for s_item in live_snap["snapshots"]
                            for cf in s_item["changed_files"]
                        ]
                        if all_cf and not effective_payload.get("changed_files"):
                            effective_payload["changed_files"] = all_cf
                except BridgeError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    raise BridgeError(
                        "CODE_TREE_SNAPSHOT_FAILED",
                        f"发起 {gate_type} 门禁时计算本地代码指纹失败，拒绝跳过校验：{exc}",
                    ) from exc

            sha = (payload_sha256 or "").strip()
            if not sha or injected_sha:
                # Recompute canonical SHA when caller omitted it or Bridge injected authoritative code_tree_sha
                canonical = json.dumps(effective_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

            cur_rules_sha_gate: str | None = None
            rules_status_gate: str | None = None
            if gate_type == "confirm_code":
                tr_meta = tr_info_prefetched or self._track_info(track_id, timeout=4.0)
                st_meta = tr_meta.get("story") or {}
                tk_meta = tr_meta.get("track") or {}
                ta_meta = tr_meta.get("test_analysis") or {}
                cur_rules_sha_gate, rules_status_gate = self._probe_current_rules_for_track(
                    story_key=str(st_meta.get("story_key") or ""),
                    track_key=str(tk_meta.get("track_key") or ""),
                    stack_profile=str(tk_meta.get("stack_profile") or ""),
                    change_repos=list(tk_meta.get("change_repos") or []),
                    execution_id=ta_meta.get("execution_id"),
                    git_bases=tk_meta.get("git_bases"),
                )

            data = self.api.request(
                "POST",
                "/api/v1/gates",
                json_body={
                    "track_id": track_id,
                    "gate_type": gate_type,
                    "expected_version": expected_version,
                    "summary": summary,
                    "payload": effective_payload,
                    "payload_sha256": sha,
                    "current_rules_sha256": cur_rules_sha_gate,
                    "rules_check_status": rules_status_gate,
                },
                is_write=True,
            )
            data.setdefault("payload_sha256", sha)
            data["web_gate_url"] = f"{self.cfg.server_url.rstrip('/')}/board#/detail/{track_id}?tab=confirm"
            data["bridge_code_version"] = BRIDGE_CODE_VERSION
            resolved_sess_id: str | None = (orchestrator_session_id or bound_orch_sid or "").strip() or None
            if self._foreground_v1:
                self._gate_tracks[track_id] = data["gate_id"]
                data["auto_wake"] = {"enabled": False, "reason": "先调用一次 gate_wait，超时后由 1.x 本地插件继续监听"}
            elif self._cfg_from_disk:
                auto_wake_info: dict[str, Any] = {"enabled": False, "reason": "未检测到本地 OpenCode 后台服务"}
                oc_url = discover_opencode_url(self.cfg.opencode_server_url)
                if oc_url:
                    story_key = ""
                    expected_dirs: list[str] = []
                    try:
                        tr_info = tr_info_prefetched or self._track_info(track_id, timeout=3.0)
                        story_key = str((tr_info.get("story") or {}).get("story_key") or "")
                        ch_repos = (tr_info.get("track") or {}).get("change_repos") or []
                        for cr in self.cfg.code_roots or []:
                            expected_dirs.append(str(Path(cr).expanduser().resolve()))
                        for rn in ch_repos:
                            try:
                                expected_dirs.append(str(resolve_repo_path(rn, self.cfg.code_roots)[0]))
                            except BridgeError:
                                continue
                    except Exception:  # noqa: BLE001
                        story_key = ""
                    if story_key:
                        ws_row = self.store.find_workspace_dir(story_key) if hasattr(self.store, "find_workspace_dir") else None
                        if ws_row:
                            expected_dirs.append(str(Path(ws_row).resolve()))
                    other_bound = self.store.list_bound_session_ids(exclude_track_id=track_id) | {
                        sid for tid, sid in self._orch_sessions.items() if tid != track_id
                    }
                    resolved = resolve_opencode_session_detailed(
                        oc_url,
                        story_key=story_key,
                        preferred_session_id=resolved_sess_id or self._orch_sessions.get(track_id),
                        exclude_session_ids=other_bound,
                        expected_dirs=expected_dirs,
                    )
                    if resolved:
                        sid, stitle, verified_for_billing = resolved
                        # N3: Only bind orchestrator token billing when session identity is verified.
                        if verified_for_billing:
                            resolved_sess_id = sid
                            self._orch_sessions[track_id] = sid
                            self.store.bind_track_session(track_id, sid, stitle)
                        self.wake_watcher.start_watching(
                            gate_id=str(data["gate_id"]),
                            track_id=track_id,
                            story_key=story_key or track_id,
                            gate_type=gate_type,
                            engine="opencode2",
                            session_id=sid,
                            session_title=stitle,
                            opencode_url=oc_url,
                        )
                        auto_wake_info = {
                            "enabled": True,
                            "opencode_url": oc_url,
                            "session_id": sid,
                            "session_title": stitle,
                            "verified_for_billing": verified_for_billing,
                            "bridge_code_version": BRIDGE_CODE_VERSION,
                        }
                    else:
                        auto_wake_info = {"enabled": False, "reason": "未匹配到与当前需求单号/工作区匹配的 OpenCode 会话"}
                data["auto_wake"] = auto_wake_info
            self._sync_orchestrator_usage_best_effort(track_id, orchestrator_session_id=resolved_sess_id)
            return "orchestrator", track_id, None, data

        return self._execute_audited("gate_request", _run)

    def gate_confirm(
        self,
        *,
        gate_id: str,
        decision: str,
        payload_sha256: str,
        comment: str | None = None,
        options: dict[str, Any] | None = None,
        run_token: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            self._forbid_worker_token_on_master(run_token, "gate_confirm")
            data = self.api.request(
                "POST",
                f"/api/v1/gates/{gate_id}/confirm",
                json_body={
                    "decision": decision,
                    "payload_sha256": payload_sha256,
                    "comment": comment,
                    "channel": "terminal",
                    "options": options or {},
                },
                is_write=True,
            )
            self.wake_watcher.stop_gate_watch(gate_id, status="done")
            return "orchestrator", None, None, data

        return self._execute_audited("gate_confirm", _run)

    def gate_wait(
        self,
        *,
        gate_id: str,
        timeout_s: int = 90,
        run_token: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            self._forbid_worker_token_on_master(run_token, "gate_wait")
            bounded = min(max(1, int(timeout_s)), 120)
            data = self.api.request(
                "GET",
                f"/api/v1/gates/{gate_id}",
                params={"wait": bounded},
                timeout=float(bounded) + 10.0,
            )
            if self._foreground_v1:
                from spechub_bridge.gate_follow import current_gate
                track = data.get("track_id") or next(
                    (tid for tid, gid in self._gate_tracks.copy().items() if gid == gate_id), None
                )
                data = current_gate(data)
                if track:
                    data["track_id"] = track
                    if data.get("status") == "pending":
                        self._gate_tracks[track] = data["gate_id"]
                    elif self._gate_tracks.get(track) == gate_id:
                        self._gate_tracks.pop(track, None)
            return "orchestrator", data.get("track_id"), None, data

        return self._execute_audited("gate_wait", _run)

    # ==================== DOMAIN C: SPEC COMPLIANCE & KNOWLEDGE (3) ====================

    def spec_get_rules(
        self,
        *,
        run_token: str,
        changed_files: list[str] | None = None,
        extra_tags: list[str] | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "spec_get_rules")
            manager = specialists.bound(self.cfg, self.pack_mgr, ctx)
            merged_files = list(changed_files or [])
            merged_tags = list(extra_tags or []) + list((ctx.get("work") or {}).get("risk_tags", []))

            # Enrich rule selection with local diff content & risk tags so diff-regex rules
            # (e.g. file handling / third-party calls in Service-only edits) are never missed.
            change_repos = list(ctx.get("change_repos") or [])
            if ctx["role"] == "test-analysis":
                ws_dir = self.store.ensure_workspace_dir(
                    Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"]
                )
                ta_dir = ws_dir / "tracks" / ctx["track_key"] / "03-test" / ctx["execution_id"]
                plan_p = ta_dir / "test-plan.json"
                if plan_p.is_file():
                    self._verify_plan_lock(ctx, plan_p)
                if not plan_p.is_file():
                    # Step 1: read-only requirement baseline rules (NEVER marks Step-2 complete!)
                    live = self._compute_live_test_rules(
                        manager=manager,
                        stack_profile=ctx["stack_profile"],
                        role="test-analysis",
                        change_repos=[],
                        extra_files=merged_files,
                        extra_tags=merged_tags,
                    )
                    ta_dir.mkdir(parents=True, exist_ok=True)
                    (ta_dir / ".rules-step1.json").write_text(
                        json.dumps(
                            {
                                "phase": "step1",
                                "rules_sha256": live["rules_sha256"],
                                "rule_codes": live["rule_codes"],
                                "pack_missing": live["pack_missing"],
                            },
                            ensure_ascii=False,
                            indent=2,
                        ),
                        encoding="utf-8",
                    )
                    self._ack_spec_on_server(
                        ctx["run_id"],
                        ctx["spec_bundle_id"] or "",
                        live["rule_codes"],
                        test_evidence={
                            "phase": "step1",
                            "rules_sha256": live["rules_sha256"],
                            "rule_codes": live["rule_codes"],
                            "pack_missing": live["pack_missing"],
                        },
                    )
                    return (
                        ctx["role"],
                        ctx["track_id"],
                        ctx["run_id"],
                        {
                            "spec_bundle_id": ctx["spec_bundle_id"],
                            "phase": "step1",
                            "acknowledged": True,
                            "pack_missing": live["pack_missing"],
                            "rules_sha256": live["rules_sha256"],
                            "rule_count": len(live["rules"]),
                            "rules": live["rules"],
                        },
                    )

                # Step 2: test-plan.json exists -> MUST bind to verified full-repo snapshot (fail closed!)
                plan_obj = json.loads(plan_p.read_text(encoding="utf-8"))
                plan_sha = self._canonical_sha256(plan_obj)
                snap: dict[str, Any] | None = None
                snapshot_ok = False
                snap_code_tree: dict[str, Any] = {}
                if change_repos:
                    if not self.cfg.code_roots:
                        raise BridgeError(
                            "TEST_SNAPSHOT_FAILED",
                            "当前 Track 存在变更仓库但未配置 code_roots，无法完成第二步代码取证与规则装配。",
                        )
                    try:
                        snap = build_review_snapshot(
                            git_bases=ctx.get("git_bases"),
                            repos=change_repos,
                            code_roots=self.cfg.code_roots,
                            extra_noise=self.cfg.extra_noise_patterns,
                            include_untracked_texts=True,
                        )
                    except BridgeError as exc:
                        raise BridgeError(
                            "TEST_SNAPSHOT_FAILED",
                            f"第二步取证快照失败，拒绝退回首轮规则：{exc.message}",
                            details={"inner_code": exc.code},
                        ) from exc
                    lock_p = ta_dir / ".snapshot-lock.json"
                    if lock_p.is_file():
                        lock_data = json.loads(lock_p.read_text(encoding="utf-8"))
                        if lock_data.get("plan_sha256") and lock_data["plan_sha256"] != plan_sha:
                            raise BridgeError("TEST_BASELINE_MISMATCH", "快照锁定的 plan_sha256 与当前 test-plan.json 不一致。")
                        if lock_data.get("code_tree_sha") and lock_data["code_tree_sha"] != snap["code_tree_sha"]:
                            raise BridgeError("TEST_SNAPSHOT_STALE", "本地代码自首次快照取证后已发生变化，请重新执行测试分析。")
                    else:
                        ta_dir.mkdir(parents=True, exist_ok=True)
                        lock_p.write_text(
                            json.dumps(
                                {
                                    "plan_sha256": plan_sha,
                                    "code_tree_sha": snap["code_tree_sha"],
                                    "unreadable_files": [
                                        f"{rs.get('repo') or ''}/{uf}".lstrip("/")
                                        for rs in snap.get("snapshots") or []
                                        for uf in (rs.get("unreadable_untracked_files") or [])
                                    ],
                                },
                                ensure_ascii=False,
                                indent=2,
                            ),
                            encoding="utf-8",
                        )
                    snap_code_tree = snap["code_tree_sha"]
                    snapshot_ok = True

                live = self._compute_live_test_rules(
                    manager=manager,
                    stack_profile=ctx["stack_profile"],
                    role="test-analysis",
                    change_repos=change_repos,
                    snap=snap,
                    extra_files=merged_files,
                    extra_tags=merged_tags,
                )
                step2_lock = {
                    "bound_projects": bool(manager.projects),
                    "phase": "step2",
                    "plan_sha256": plan_sha,
                    "snapshot_ok": snapshot_ok,
                    "code_tree_sha": snap_code_tree,
                    "rules_sha256": live["rules_sha256"],
                    "rule_codes": live["rule_codes"],
                    "pack_missing": live["pack_missing"],
                    "unreadable_files": live["unreadable_files"],
                    "extra_files": list(merged_files),
                    "extra_tags": list(merged_tags),
                }
                ta_dir.mkdir(parents=True, exist_ok=True)
                (ta_dir / ".rules-lock.json").write_text(
                    json.dumps(step2_lock, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                self._ack_spec_on_server(
                    ctx["run_id"],
                    ctx["spec_bundle_id"] or "",
                    live["rule_codes"],
                    test_evidence=step2_lock,
                )
                return (
                    ctx["role"],
                    ctx["track_id"],
                    ctx["run_id"],
                    {
                        "spec_bundle_id": ctx["spec_bundle_id"],
                        "phase": "step2",
                        "acknowledged": True,
                        "snapshot_ok": snapshot_ok,
                        "required_rule_codes": sorted(set(ctx.get("loaded_rule_codes") or []) | set(live["rule_codes"])),
                        "pack_missing": live["pack_missing"],
                        "unreadable_files": live["unreadable_files"],
                        "rules_sha256": live["rules_sha256"],
                        "rule_count": len(live["rules"]),
                        "rules": live["rules"],
                    },
                )

            snap = None
            if change_repos and self.cfg.code_roots and ctx["role"] in ("code-review", "development"):
                try:
                    snap = build_review_snapshot(
                        git_bases=ctx.get("git_bases"),
                        repos=change_repos,
                        code_roots=self.cfg.code_roots,
                        extra_noise=self.cfg.extra_noise_patterns,
                        include_untracked_texts=True,
                    )
                except BridgeError:
                    if (ctx.get("specialist") or {}).get("rules"):
                        raise

            if manager.projects and ctx["role"] in ("design", "development", "code-review"):
                root = self.store.get_workspace_dir(Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"])
                sql_dir = root / "tracks" / ctx["track_key"] / "02-design"
                merged_files.extend("02-design/" + f.name for f in sorted(sql_dir.glob("*.sql")))
            prof = manager.load_profile(ctx["stack_profile"])
            pack_missing = not bool(prof)
            rules = manager.select_snapshot(ctx["stack_profile"], ctx["role"], snap, merged_files, merged_tags)
            codes = [r["rule_code"] for r in rules]
            rules_sha = self._canonical_sha256(rules)
            contract = ctx.get("specialist") or {}
            selection = None
            if contract.get("rules") and ctx["role"] == "development":
                selection = dict(content_sha256=contract["manifest"]["content_sha256"],
                                 rules_sha256=rules_sha, rule_codes=codes, code_tree_sha=(snap or {}).get("code_tree_sha", {}))
            self._ack_spec_on_server(ctx["run_id"], ctx["spec_bundle_id"] or "", codes, selection=selection)
            return (
                ctx["role"],
                ctx["track_id"],
                ctx["run_id"],
                {
                    "spec_bundle_id": ctx["spec_bundle_id"],
                    "acknowledged": True,
                    **({"incremental": True, "loaded_rule_codes": sorted(set(ctx.get("loaded_rule_codes") or []) | set(codes)),
                        "content_sha256": selection["content_sha256"]} if selection else {}),
                    "pack_missing": pack_missing,
                    "rules_sha256": rules_sha,
                    "rule_count": len(rules),
                    "rules": rules,
                },
            )

        return self._execute_audited("spec_get_rules", _run)

    def spec_lint_files(
        self,
        *,
        run_token: str,
        repos: list[str] | None = None,
        ack_spec_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "spec_lint_files")
            manager = specialists.bound(self.cfg, self.pack_mgr, ctx)
            enforce_spec_admission_gate(
                run_ctx=ctx,
                ack_spec_bundle_id=ack_spec_bundle_id,
                pack_mgr=manager,
                ack_callback=self._ack_spec_on_server,
            )
            ws_dir = self.store.get_workspace_dir(Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"])
            design_dir = ws_dir / "tracks" / ctx["track_key"] / "02-design"
            target_repos = repos if repos is not None else (ctx["change_repos"] if ctx["role"] != "design" else [])

            adapter_name, findings, triggered_codes, scan_meta = manager.run_diff_scoped_linters(
                stack_profile=ctx["stack_profile"],
                repos=target_repos,
                code_roots=self.cfg.code_roots,
                run_context=ctx,
                extra_sql_dir=design_dir if design_dir.exists() else None,
                extra_noise=self.cfg.extra_noise_patterns,
            )
            change_repos = ctx.get("change_repos") or []
            is_full_scan = set(change_repos).issubset(set(target_repos)) if change_repos else True
            synced = self.api.request(
                "POST",
                f"/api/v1/tracks/{ctx['track_id']}/lint-sync",
                json_body={
                    "run_id": ctx["run_id"],
                    "findings": findings,
                    "triggered_rule_codes": triggered_codes,
                    "scanned_repos": list(target_repos),
                    "scan_status": scan_meta.get("scan_status") or "ok",
                    "is_full_scan": is_full_scan,
                    "code_tree_sha": scan_meta.get("code_tree_sha"),
                    "linter_adapter": adapter_name,
                    "scanned_design_sql": bool(scan_meta.get("scanned_design_sql")),
                },
                is_write=True,
            )
            if (ctx.get("specialist") or {}).get("rules") and ctx["role"] == "development":
                synced["loaded_rule_codes"] = sorted(set(ctx.get("loaded_rule_codes") or []) | set(triggered_codes))
                selection = ctx.get("rule_selection") or {}
                synced["reselect_required"] = (selection.get("code_tree_sha") != scan_meta.get("code_tree_sha")
                                               or not set(triggered_codes) <= set(selection.get("rule_codes", [])))
            return ctx["role"], ctx["track_id"], ctx["run_id"], {"linter_adapter": adapter_name, **scan_meta, **synced}

        return self._execute_audited("spec_lint_files", _run)

    def knowledge_read(
        self,
        *,
        run_token: str,
        rel_path: str,
        offset: int = 1,
        limit: int = 80,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "knowledge_read")
            res = read_knowledge_file(self.cfg.knowledge_root, rel_path, offset=offset, limit=limit)
            return ctx["role"], ctx["track_id"], ctx["run_id"], res

        return self._execute_audited("knowledge_read", _run)

    # ==================== DOMAIN D: LOCAL REPO, GIT & MR/PR (5) ====================

    def repo_root(
        self,
        *,
        track_id: str | None = None,
        repo_names: list[str] | None = None,
        run_token: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            self._forbid_worker_token_on_master(run_token, "repo_root")
            if track_id:
                self._track_info(track_id)
            res = inspect_repos_root(
                code_roots=self.cfg.code_roots,
                workspace_root=self.cfg.workspace_root,
                store=self.store,
                repo_names=repo_names,
                extra_noise=self.cfg.extra_noise_patterns,
            )
            return "orchestrator", track_id, None, res

        return self._execute_audited("repo_root", _run)

    def git_prepare_branch(
        self,
        *,
        run_token: str,
        branch_name: str | None = None,
        base_ref: str | None = None,
        ack_spec_bundle_id: str | None = None,
        allow_rename: bool = False,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "git_prepare_branch")
            self._failure_context.set([ctx["track_id"], ctx["role"], ctx.get("change_repos"), ctx.get("git_bases"),
                                       ctx.get("dispatch_base_ref") or base_ref])
            manager = specialists.bound(self.cfg, self.pack_mgr, ctx)
            enforce_spec_admission_gate(
                run_ctx=ctx,
                ack_spec_bundle_id=ack_spec_bundle_id,
                pack_mgr=manager,
                ack_callback=self._ack_spec_on_server,
            )
            paths = {str(resolve_repo_path(name, self.cfg.code_roots)[0].resolve()) for name in ctx["change_repos"]}
            checked = reconcile(self.store, self.api, paths=paths)
            for owner in checked:
                if owner["track_id"] != ctx["track_id"] and not owner["released"]:
                    raise BridgeError(
                        "LOCAL_REPO_LOCKED",
                        f"仓库仍由 {owner['story_key']} 占用 ({owner['state']})。请由开发者运行 spechub locks 核实，禁止改库。",
                        details={"locked_by_story": owner["story_key"], "locked_by_track": owner["track_id"],
                                 "lock_state": owner["state"], "error": owner.get("error")},
                    )
            with track_operation(self.store, ctx["track_id"]):
                # An intervening web cancellation invalidates the original token.
                current = self._verify_worker_token(run_token, "git_prepare_branch")
                if current["change_repos"] != ctx["change_repos"]:
                    raise BridgeError("REPO_SCOPE_CHANGED", "可修改仓库已变更，请重新核对范围。")
                approved_base = current.get("dispatch_base_ref")
                if approved_base and base_ref and approved_base != base_ref:
                    raise BridgeError("GIT_BASE_MISMATCH", "本轮已指定开发基线，请省略 base_ref 或沿用派发引用。")
                effective_base = approved_base or base_ref
                bound = current.get("target_branch")
                bases = current.get("git_bases")
                if bound and not bases and not effective_base:
                    raise BridgeError("GIT_BASE_MISSING", "旧任务未锁定基线，请核实并传入原始基准提交 SHA。")
                target = bound
                if not bound or allow_rename:
                    target = development_branch(self._track_info(ctx["track_id"])["story"])
                res = prepare_clean_branches(
                    change_repos=ctx["change_repos"],
                    code_roots=self.cfg.code_roots,
                    branch_name=target,
                    base_ref=effective_base,
                    story_key=ctx["story_key"],
                    track_id=ctx["track_id"],
                    existing_target_branch=bound, git_bases=bases, allow_rename=allow_rename,
                    store=self.store,
                    extra_noise=self.cfg.extra_noise_patterns,
                )
                self.api.request(
                    "PATCH",
                    f"/api/v1/tracks/{ctx['track_id']}/git-meta",
                    json_body={"target_branch": res["target_branch"], "previous_branch": bound,
                               "run_id": current["run_id"],
                               "git_bases": {r["repo"]: r["base_commit"] for r in res["repos"]}},
                    is_write=True,
                )
            return ctx["role"], ctx["track_id"], ctx["run_id"], res

        return self._execute_audited("git_prepare_branch", _run)

    def git_review_snapshot(
        self,
        *,
        run_token: str,
        repos: list[str] | None = None,
        view: Literal["full", "summary", "files", "diff"] = "full",
        suffix: str = "", path: str = "", repo: str = "",
        offset: int = 0, limit: int | None = None, expected_sha: str = "",
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "git_review_snapshot")
            allowed_repos = list(ctx.get("change_repos") or [])
            if ctx["role"] == "test-analysis":
                ws_dir = self.store.get_workspace_dir(
                    Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"]
                )
                plan_p = ws_dir / "tracks" / ctx["track_key"] / "03-test" / ctx["execution_id"] / "test-plan.json"
                if not plan_p.is_file():
                    raise BridgeError(
                        "TEST_PLAN_REQUIRED",
                        "测试分析必须先完成第一步（根据需求基线调用 test_plan_save 保存 test-plan.json），"
                        "之后才开放 git_review_snapshot 读取代码实现！",
                    )
                self._verify_plan_lock(ctx, plan_p)
            if repos and not set(repos).issubset(allowed_repos):
                raise BridgeError("REPO_FORBIDDEN", "只能读取本轨道的授权变更仓库。")
            targets = repos or allowed_repos
            res = build_review_snapshot(
                git_bases=ctx.get("git_bases"),
                repos=targets,
                code_roots=self.cfg.code_roots,
                extra_noise=self.cfg.extra_noise_patterns,
            )
            if ctx["role"] in ("code-review", "test-analysis") and ctx.get("target_branch"):
                if any(r["branch"] != ctx["target_branch"] for r in res["snapshots"]):
                    raise BridgeError("BRANCH_MISMATCH", "当前仓库分支与本轮授权分支不一致。")
            if ctx["role"] == "test-analysis":
                ws_dir = self.store.get_workspace_dir(
                    Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"]
                )
                ta_dir = ws_dir / "tracks" / ctx["track_key"] / "03-test" / ctx["execution_id"]
                lock_p = ta_dir / ".snapshot-lock.json"
                if lock_p.is_file():
                    lock_data = json.loads(lock_p.read_text(encoding="utf-8"))
                    locked_sha = lock_data.get("code_tree_sha") or {}
                    for r_name, r_info in res["code_tree_sha"].items():
                        if r_name in locked_sha and locked_sha[r_name] != r_info:
                            raise BridgeError(
                                "TEST_SNAPSHOT_STALE",
                                f"仓库 {r_name} 在本轮测试分析取证后发生了变更，请重新执行测试分析。",
                            )
                else:
                    # Capture authoritative full-repo snapshot lock on first Step-2 read
                    plan_sha = self._canonical_sha256(json.loads(plan_p.read_text(encoding="utf-8")))
                    full_repos = allowed_repos or targets
                    full_snap = (
                        res
                        if set(full_repos) == set(targets)
                        else build_review_snapshot(
                            git_bases=ctx.get("git_bases"),
                            repos=full_repos,
                            code_roots=self.cfg.code_roots,
                            extra_noise=self.cfg.extra_noise_patterns,
                            include_untracked_texts=True,
                        )
                    )
                    if full_snap is res:
                        meta_snap = build_review_snapshot(
                            git_bases=ctx.get("git_bases"),
                            repos=full_repos,
                            code_roots=self.cfg.code_roots,
                            extra_noise=self.cfg.extra_noise_patterns,
                            include_untracked_texts=True,
                        )
                    else:
                        meta_snap = full_snap
                    lock_p.write_text(
                        json.dumps(
                            {
                                "plan_sha256": plan_sha,
                                "code_tree_sha": meta_snap["code_tree_sha"],
                                "unreadable_files": [
                                    f"{rs.get('repo') or ''}/{uf}".lstrip("/")
                                    for rs in meta_snap.get("snapshots") or []
                                    for uf in (rs.get("unreadable_untracked_files") or [])
                                ],
                            },
                            ensure_ascii=False,
                            indent=2,
                        ),
                        encoding="utf-8",
                    )
            focus = None
            if (ctx["role"] == "test-analysis" and view == "files" and not offset
                    and ctx.get("retest_locations") and set(targets) == set(allowed_repos)):
                focus = retest_focus(res, ctx["retest_locations"])
            res = snapshot_view(res, view, suffix=suffix, path=path, repo=repo,
                                offset=offset, limit=limit, expected_sha=expected_sha)
            if focus:
                res["retest_focus"] = focus
            return ctx["role"], ctx["track_id"], ctx["run_id"], res

        return self._execute_audited("git_review_snapshot", _run)

    def _resolve_gate_authorized_context(
        self,
        *,
        tool_name: str,
        gate_id: str,
        expected_gate_types: set[str],
        run_token: str | None,
        track_id: str | None,
    ) -> tuple[str, str, str | None, dict[str, Any], dict[str, Any]]:
        """Supports both worker `run_token` AND deterministic `orchestrator` direct execution after human approves gate!"""
        gate_data = self.api.request("GET", f"/api/v1/gates/{gate_id}")
        if gate_data["gate_type"] not in expected_gate_types or gate_data["status"] != "approved":
            raise BridgeError(
                "GATE_NOT_APPROVED",
                f"执行 {tool_name} 被拒绝：门禁 {gate_id} 状态为 '{gate_data['status']}' (类型 {gate_data['gate_type']})，尚未获批！",
            )
        if "delivery_plan" in (gate_data.get("payload") or {}):
            if run_token or not track_id or gate_data.get("track_id") != track_id:
                raise BridgeError("GATE_NOT_APPROVED", "仅原任务主控可执行已授权的交付计划。")
        if run_token and run_token.strip():
            ctx = self._verify_worker_token(run_token, tool_name)
            inspected = self._track_info(ctx['track_id'])
            return ctx["role"], ctx["track_id"], ctx["run_id"], gate_data, inspected

        if not track_id:
            raise BridgeError("INVALID_ARGUMENTS", f"总指挥直接触发 {tool_name} 时必须传入 track_id。")
        inspected = self._track_info(track_id)
        if "delivery_plan" in (gate_data.get("payload") or {}):
            latest = inspected.get("latest_gate") or {}
            if (latest.get("gate_id") != gate_id or latest.get("status") != "approved"
                    or inspected["track"]["status"] != "active" or inspected["track"]["current_stage"] != "COMMIT_CONFIRMING"
                    or inspected["story"]["status"] == "cancelled"):
                raise BridgeError("GATE_NOT_APPROVED", "交付授权已失效。")
        return "orchestrator", track_id, None, gate_data, inspected

    def git_commit_push(
        self,
        *,
        gate_id: str,
        commit_message: str = "",
        run_token: str | None = None,
        track_id: str | None = None,
        push_remote: bool = True,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            role, t_id, r_id, gate_data, _ = self._resolve_gate_authorized_context(
                tool_name="git_commit_push",
                gate_id=gate_id,
                expected_gate_types={"git_authorize"},
                run_token=run_token,
                track_id=track_id,
            )
            with track_operation(self.store, t_id):
                # Recheck under the same guard used by the lock reaper. A historical
                # approval cannot authorize writes to a now cancelled/reassigned Track.
                current = self._track_info(t_id)
                tr = current["track"]
                latest = current.get("latest_gate") or {}
                if (tr["status"] != "active" or tr["current_stage"] != "COMMIT_CONFIRMING"
                        or current["story"]["status"] == "cancelled"
                        or latest.get("gate_id") != gate_id or latest.get("status") != "approved"):
                    raise BridgeError("GATE_NOT_APPROVED", "原任务已失效或当前授权已变化，禁止提交。")
                payload = gate_data.get("payload") or {}
                if tr.get("git_bases") and payload.get("target_branch") != tr.get("target_branch"):
                    raise BridgeError("BRANCH_MISMATCH", "提交授权未绑定当前分支，请重新发起确认点④。")
                if "delivery_plan" not in payload and not commit_message.strip():
                    raise BridgeError("INVALID_ARGUMENTS", "旧版交付须提供提交说明。")
                binding = {}
                if "delivery_plan" in payload:
                    local = payload["delivery_plan"].get("commit_only", False)
                    if push_remote == local:
                        raise BridgeError("DELIVERY_SCOPE_MISMATCH", "推送参数与确认点④批准的提交方式不一致。")
                    if payload.get("code_tree_sha") != tr.get("code_tree_sha") or payload.get("target_branch") != tr.get("target_branch"):
                        raise BridgeError("DELIVERY_STALE", "提交授权与当前代码快照或分支不符。")
                    binding = {"binding": delivery.execution_binding(gate_id, payload)}
                gate_sha = payload.get("code_tree_sha")
                approved_sha = gate_sha if isinstance(gate_sha, dict) and gate_sha else (tr["code_tree_sha"] or {})
                res = commit_and_push_repos(
                    change_repos=tr["change_repos"],
                    code_roots=self.cfg.code_roots,
                    expected_branch=tr["target_branch"] or "", git_bases=tr.get("git_bases"),
                    approved_code_tree_sha=approved_sha,
                    plans=payload["delivery_plan"]["repos"] if "delivery_plan" in payload else None,
                    commit_message=commit_message,
                    track_id=t_id,
                    store=self.store,
                    push_remote=push_remote,
                    extra_noise=self.cfg.extra_noise_patterns,
                )
            self.api.request(
                "POST",
                f"/api/v1/gates/{gate_id}/delivery-receipt",
                json_body={
                    **binding,
                    "repos": res["pushed_repos"],
                    "commit_only": not push_remote,
                },
                is_write=True,
            )
            return role, t_id, r_id, res

        return self._execute_audited("git_commit_push", _run)

    def git_create_mr(
        self,
        *,
        gate_id: str,
        title: str,
        description_md: str = "",
        target_base_branch: str = "main",
        run_token: str | None = None,
        track_id: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            role, t_id, r_id, gate_data, inspected = self._resolve_gate_authorized_context(
                tool_name="git_create_mr",
                gate_id=gate_id,
                expected_gate_types={"git_authorize"},
                run_token=run_token,
                track_id=track_id,
            )
            tr = inspected["track"]
            if ((gate_data.get("payload") or {}).get("delivery_plan") or {}).get("commit_only"):
                raise BridgeError("DELIVERY_SCOPE_MISMATCH", "只授权本地提交，不能创建合并请求。")
            if "delivery_plan" not in (gate_data.get("payload") or {}) and not description_md.strip():
                raise BridgeError("INVALID_ARGUMENTS", "旧版交付须提供合并请求说明。")
            adapter: GitHostAdapter = GitHostAdapter.create(
                self.cfg.git_host.adapter,
                **(self.cfg.git_host.options or {}),
            )
            mr_links = []
            for r_name in tr["change_repos"]:
                _, remote_url = resolve_repo_path(r_name, self.cfg.code_roots)
                mr = adapter.create_or_get_mr(
                    remote_url=remote_url,
                    source_branch=tr["target_branch"] or "",
                    target_branch=target_base_branch,
                    title=title,
                    description_md=((gate_data.get("payload") or {}).get("delivery_plan") or {}).get("mr_description", description_md),
                )
                mr_links.append({"repo": r_name, **mr})

            self.api.request(
                "PATCH",
                f"/api/v1/tracks/{t_id}/git-meta",
                json_body={"mr_links": mr_links},
                is_write=True,
            )
            return role, t_id, r_id, {"mr_links": mr_links}

        return self._execute_audited("git_create_mr", _run)

    # ==================== DOMAIN E: REQUIREMENT, ARTIFACT & REPORT (3) ====================

    def requirement_fetch(
        self,
        *,
        run_token: str,
        source_type: str | None = None,
        source_ref: str | None = None,
        inline_content: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "requirement_fetch")
            s_type = source_type or ctx.get("external_source") or "inline"
            s_ref = source_ref or ctx.get("external_ref")
            opts = (self.cfg.requirement_sources or {}).get(s_type) or {}
            adapter: RequirementSourceAdapter = RequirementSourceAdapter.create(s_type, **opts)
            ws_dir = self.store.get_workspace_dir(Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"])
            res = adapter.fetch(source_ref=s_ref, inline_content=inline_content, target_dir=ws_dir / "01-requirement")
            if (ctx.get("specialist") or {}).get("requirement_template") == 2:
                raw = in_workspace(ws_dir, "01-requirement/raw-source.md")
                if raw.is_file():
                    res["analysis_focus"] = requirements.focus(raw.read_text(encoding="utf-8"))
            return ctx["role"], ctx["track_id"], ctx["run_id"], res

        return self._execute_audited("requirement_fetch", _run)

    def artifact_commit(
        self,
        *,
        run_token: str,
        files: list[dict[str, Any]],
        finalize_shas: dict[str, str] | None = None,
        story_title: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "artifact_commit")
            role = ctx["role"]
            track_key = ctx["track_key"]
            effective_title = story_title if role == "requirement" else None
            ws_dir = self.store.ensure_workspace_dir(
                Path(self.cfg.workspace_root),
                ctx["story_key"],
                track_key,
                final_title=effective_title,
            )
            if ws_dir.name.startswith(".pending-") and not effective_title:
                try:
                    tr_info = self._track_info(ctx['track_id'], timeout=3.0)
                    srv_title = str((tr_info.get("story") or {}).get("title") or "").strip()
                    if srv_title and not srv_title.startswith("需求-"):
                        ws_dir = self.store.ensure_workspace_dir(
                            Path(self.cfg.workspace_root),
                            ctx["story_key"],
                            track_key,
                            final_title=srv_title,
                        )
                except Exception:  # noqa: BLE001
                    pass

            shared_uploads: list[dict[str, Any]] = []
            track_uploads: list[dict[str, Any]] = []
            writes = {}
            receipt_dest = None

            for raw_item in files:
                f_item = raw_item.model_dump() if isinstance(raw_item, BaseModel) else dict(raw_item)
                raw_rel = f_item.get("rel_path") or f_item.get("path") or f_item.get("file_path") or ""
                rel = str(raw_rel).replace("\\", "/").lstrip("/")
                kind = str(f_item.get("kind") or "doc")
                if not rel or ".." in rel.split("/"):
                    raise BridgeError(
                        "INVALID_ARTIFACT_PATH",
                        f"非法的产物相对路径: {rel!r}（请使用 rel_path 字段传入如 '01-requirement/req.md' 或 '.receipts/<execution_id>.json'）",
                    )

                rel = posixpath.normpath(rel.replace("\\", "/").lstrip("/"))
                if rel in (".", "") or rel.startswith("../") or ".." in rel.split("/"):
                    raise BridgeError(
                        "INVALID_ARTIFACT_PATH",
                        f"非法的产物相对路径: {rel!r}",
                    )

                # Enforce strict role directory write isolation (docs/15 & docs/16), case-insensitive for APFS safety
                lower_rel = rel.lower()
                is_shared_req = lower_rel.startswith("01-requirement/")
                if is_shared_req:
                    if lower_rel in ("01-requirement/req.md", "01-requirement/raw-source.md"):
                        if ctx.get("req_status") == "confirmed":
                            raise BridgeError(
                                "REQ_IMMUTABLE",
                                f"共享需求原文 {rel} 在确认点①已锁定为只读基线，禁止覆盖篡改！"
                                "如需补充业务澄清，请追加至 01-requirement/clarifications.md；本端范围裁剪请记录在确认点① scope_notes 中。",
                            )
                        if rel != lower_rel:
                            raise BridgeError("INVALID_ARTIFACT_PATH", f"保留需求文件路径必须全小写: {lower_rel}")
                    if role == "requirement":
                        pass
                    elif role == "design" and lower_rel == "01-requirement/clarifications.md":
                        pass
                    else:
                        raise BridgeError("ROLE_FORBIDDEN", f"角色 {role} 无权写入共享需求目录: {rel}")
                else:
                    expected_prefix = f"tracks/{track_key}/"
                    if not rel.startswith(expected_prefix):
                        rel = f"{expected_prefix}{rel}"
                    rel_after_track = rel[len(expected_prefix) :]
                    if rel_after_track.lower().startswith("04-delivery/exec_"):
                        raise BridgeError("ROLE_FORBIDDEN", "分轮交付材料由系统生成。")
                    if delivery.enabled(ctx) and rel_after_track != f".receipts/{ctx['execution_id']}.json":
                        raise BridgeError("ROLE_FORBIDDEN", "交付文档由系统生成，请只提交本轮回执。")
                    if (rel_after_track.lower().startswith(development.DIRECTORY)
                            and rel_after_track.lower().endswith("/" + development.REPORT)):
                        raise BridgeError("ROLE_FORBIDDEN", "开发报告由系统生成，请提交本轮回执。")
                    if (rel_after_track.lower() == design_v2.REPORT or
                            (design_v2.enabled(ctx) and rel_after_track.lower() == design_v2.MD)):
                        raise BridgeError("ROLE_FORBIDDEN", "设计文档由系统生成，请仅交结构化回执和适用的附属文件。")
                    if rel_after_track.lower().startswith("01-analysis/"):
                        raise BridgeError("ROLE_FORBIDDEN", "需求分析报告由系统生成。")
                    if rel_after_track.lower().startswith("context/"):
                        raise BridgeError("ROLE_FORBIDDEN", "交接文件由系统生成，禁止通过产物接口改写。")
                    if (rel_after_track.lower().startswith(".receipts/")
                            and rel_after_track != f".receipts/{ctx['execution_id']}.json"):
                        raise BridgeError("ROLE_FORBIDDEN", "只能写入本轮执行的回执。")
                    if role == "test-analysis":
                        exec_id = ctx["execution_id"]
                        allowed_test_files = {
                            f"03-test/{exec_id}/test-plan.json",
                            f"03-test/{exec_id}/test-result.json",
                            f"03-test/{exec_id}/test-cases.html",
                            f"03-test/{exec_id}/test-report.html",
                        }
                        receipt_rel = f".receipts/{exec_id}.json"
                        if rel_after_track not in allowed_test_files and rel_after_track != receipt_rel:
                            raise BridgeError(
                                "ROLE_FORBIDDEN",
                                f"测试分析角色仅允许提交本执行 ({exec_id}) 下的 4 个测试产物和 1 个回执，禁止写入: {rel}",
                            )
                        if rel_after_track in allowed_test_files and f_item.get("content") is not None:
                            raise BridgeError(
                                "ROLE_FORBIDDEN",
                                f"测试产物 {rel_after_track} 必须由 test_plan_save / test_report_render 校验后生成，"
                                "禁止通过 artifact_commit.content 直接覆盖写入！",
                            )
                    elif rel_after_track.lower().startswith("03-test/"):
                        raise BridgeError("ROLE_FORBIDDEN", f"角色 {role} 无权写入测试分析产物目录: {rel}")

                dest = (ws_dir / rel).resolve()
                if not dest.is_relative_to(ws_dir):
                    raise BridgeError("INVALID_ARTIFACT_PATH", "产物路径越界。")
                if f_item.get("content") is not None:
                    text_body = str(f_item["content"])
                    writes[dest] = text_body
                elif dest.is_file():
                    text_body = dest.read_text(encoding="utf-8")
                else:
                    raise BridgeError("ARTIFACT_NOT_FOUND", f"本地工作区未找到待提交文件: {dest}，也可直接在 content 字段传入正文。")

                if not is_shared_req and rel_after_track.startswith(".receipts/"):
                    if receipt_dest is not None:
                        raise BridgeError("RECEIPT_DUPLICATE", "每批仅能提交一份本轮回执。")
                    if dest != ws_dir / rel:
                        raise BridgeError("INVALID_ARTIFACT_PATH", "回执路径不可重定向。")
                    receipt_dest = dest
                    rel_receipt = rel
                    kind = "handoff_json"
                    try:
                        obj = parse_receipt(text_body, **ctx)
                    except ReceiptError as exc:
                        raise BridgeError(exc.code, f"{exc} 请修正本轮回执后重新调用 artifact_commit。") from exc
                    if run_token in text_body:
                        raise BridgeError("RECEIPT_SECRET", "请移除回执中的执行凭证并重新提交。")
                    specialists.preflight(self.cfg, self.pack_mgr, ctx, obj, self._receipt_guard, self.store)
                    if ((ctx.get("specialist") or {}).get("preflight") and obj["outcome"] == "succeeded"
                            and (role == "development" or design_v2.enabled(ctx) or specialists.review.enabled(ctx) or delivery.enabled(ctx))):
                        text_body = json.dumps(obj, ensure_ascii=False, sort_keys=True)
                        writes[dest] = text_body
                sha = hashlib.sha256(text_body.encode("utf-8")).hexdigest()
                if finalize_shas is not None and dest != receipt_dest and finalize_shas.get(rel) != sha:
                    raise BridgeError("TEST_ARTIFACT_CHANGED", "已生成的测试文件发生变化，请重新核验。")
                entry = {"rel_path": rel, "kind": kind, "sha256": sha, "content_text": text_body}
                if is_shared_req:
                    shared_uploads.append(entry)
                else:
                    track_uploads.append(entry)

            if (role == "requirement" and receipt_dest is not None and obj["outcome"] == "succeeded"
                    and (ctx.get("specialist") or {}).get("requirement_template") == 2):
                docs = [item for item in shared_uploads if item["rel_path"] == requirements.REQ_PATH]
                source = docs[0]["content_text"] if len(docs) == 1 else ""
                errors = requirements.validate_analysis(obj.get("analysis"), source)
                if obj.get("execution_id") != ctx["execution_id"]:
                    errors.append(dict(field="execution_id", reason="缺少本轮执行标识"))
                if errors:
                    self._receipt_guard.reject(ctx, obj, errors, requirements.source_hash(source))
                obj["requirement_sha"] = requirements.source_hash(source)
                body = json.dumps(obj, ensure_ascii=False, sort_keys=True)
                writes[receipt_dest] = body
                row = next(item for item in track_uploads if item["rel_path"] == rel_receipt)
                row.update(content_text=body, sha256=requirements.source_hash(body))

            if delivery.enabled(ctx) and receipt_dest is not None and obj["outcome"] == "succeeded":
                docs = delivery.documents(obj, ctx["story_key"], track_key, ctx.get("target_branch"), ctx["delivery_title"])
                for name, text in docs.items():
                    rel = f"tracks/{track_key}/04-delivery/{ctx['execution_id']}/{name}"
                    writes[in_workspace(ws_dir, rel)] = text

            if design_v2.enabled(ctx) and receipt_dest is not None and obj["outcome"] == "succeeded":
                rel = f"tracks/{track_key}/{design_v2.MD}"
                text = design_v2.markdown(obj)
                writes[in_workspace(ws_dir, rel)] = text
                track_uploads.append(dict(rel_path=rel, kind="design_doc", content_text=text,
                                          sha256=requirements.source_hash(text)))

            # Validate the entire batch first. Publish the receipt last and atomically.
            for dest, content in writes.items():
                if dest != receipt_dest:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(content, encoding="utf-8")
            def publish_receipt():
                if receipt_dest not in writes:
                    return
                receipt_dest.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=receipt_dest.parent, delete=False) as fp:
                    tmp = Path(fp.name)
                try:
                    tmp.write_text(writes[receipt_dest], encoding="utf-8")
                    os.replace(tmp, receipt_dest)
                finally:
                    tmp.unlink(missing_ok=True)

            strict_receipt = receipt_dest is not None and (ctx.get("specialist") or {}).get("preflight")
            if finalize_shas is None and not strict_receipt:
                publish_receipt()

            manifest_entries = [f"{item['rel_path']}:{item['sha256']}" for item in shared_uploads + track_uploads]
            manifest_sha = hashlib.sha256("\n".join(sorted(manifest_entries)).encode("utf-8")).hexdigest()
            committed_list: list[dict[str, Any]] = []
            sync_status = "synced"

            for t_id_param, batch in ((None, shared_uploads), (ctx["track_id"], track_uploads)):
                if not batch:
                    continue
                payload = {"track_id": t_id_param, "story_title": story_title, "files": batch}
                try:
                    up_res = self.api.request(
                        "POST",
                        f"/api/v1/stories/{ctx['story_id']}/artifacts",
                        json_body=payload,
                        is_write=True,
                    )
                    if (finalize_shas is not None or strict_receipt) and (
                        {a["rel_path"]: a["sha256"] for a in up_res["committed"]}
                        != {a["rel_path"]: a["sha256"] for a in batch}
                    ):
                        if finalize_shas is None:
                            raise BridgeError("RECEIPT_SYNC_UNKNOWN", "回执或产物未获完整确认，请核实服务端状态。")
                        raise BridgeError("TEST_SYNC_INCOMPLETE", "服务端未确认全部产物，请重试 test_finalize。", retryable=True)
                    committed_list.extend(up_res["committed"])
                except BridgeError as exc:
                    if exc.code == "OFFLINE_OR_TIMEOUT":
                        if strict_receipt and finalize_shas is None:
                            raise BridgeError("RECEIPT_SYNC_UNKNOWN", "同步状态未知，请核对本轮服务端回执，禁止重复派发。") from exc
                        if finalize_shas is not None:
                            # Only the checkpoint may retry. A stale outbox must never overwrite a newer report.
                            raise BridgeError(exc.code, "测试报告已落盘，请仅用 run_token 重试 test_finalize。", retryable=True) from exc
                        self.store.enqueue_outbox(ctx["story_id"], payload)
                        sync_status = "queued_outbox"
                        committed_list.extend({"rel_path": b["rel_path"], "sha256": b["sha256"], "version": 0} for b in batch)
                    else:
                        raise

            if finalize_shas is not None or strict_receipt:
                publish_receipt()
            return (
                role,
                ctx["track_id"],
                ctx["run_id"],
                {
                    "workspace_dir": str(ws_dir),
                    "written_paths": [b["rel_path"] for b in (*shared_uploads, *track_uploads)],
                    "committed": committed_list,
                    "directory_manifest_sha256": manifest_sha,
                    "sync_status": sync_status,
                },
            )

        return self._execute_audited("artifact_commit", _run)

    def review_report_render(
        self,
        *,
        run_token: str,
        report_type: str,
        report: dict[str, Any],
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "review_report_render")
            if specialists.review.enabled(ctx):
                raise BridgeError("REVIEW_MANAGED", "V2 仅提交结构化回执，报告由服务端生成。")
            ws_dir = self.store.get_workspace_dir(Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"])
            review_dir = ws_dir / "tracks" / ctx["track_key"] / "03-review"
            rendered = render_review_html_report(report_type, report, review_dir)
            rel_path = f"tracks/{ctx['track_key']}/03-review/{rendered['filename']}"

            # Sync HTML replica to server artifacts for Web board preview
            self.api.request(
                "POST",
                f"/api/v1/stories/{ctx['story_id']}/artifacts",
                json_body={
                    "track_id": ctx["track_id"],
                    "files": [
                        {
                            "rel_path": rel_path,
                            "kind": "review_html",
                            "sha256": rendered["sha256"],
                            "content_text": rendered["html_content"],
                        }
                    ],
                },
                is_write=True,
            )
            return (
                ctx["role"],
                ctx["track_id"],
                ctx["run_id"],
                {
                    "report_path": rendered["report_path"],
                    "report_rel_path": rel_path,
                    "sha256": rendered["sha256"],
                    "issue_count": rendered["issue_count"],
                    "severity_counts": rendered["severity_counts"],
                    "review_conclusion": rendered["review_conclusion"],
                },
            )

        return self._execute_audited("review_report_render", _run)

    def _verify_plan_lock(self, ctx, path):
        if ctx.get("test_scope_locked"):
            sha = self._canonical_sha256(json.loads(path.read_text(encoding="utf-8")))
            if ctx.get("test_plan_sha") != sha:
                raise BridgeError("TEST_BASELINE_MISMATCH", "本地计划未锁定或与服务端基线不一致。")

    def test_plan_save(
        self,
        *,
        run_token: str,
        plan: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "test_plan_save")
            ws_dir = self.store.ensure_workspace_dir(
                Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"]
            )
            out_dir = ws_dir / "tracks" / ctx["track_key"] / "03-test" / ctx["execution_id"]
            eid = ctx["execution_id"]
            candidate = self._drafts.merge(eid, "plan", plan)
            if isinstance(candidate, dict):
                candidate = dict(candidate)
                if ctx.get("case_template"):
                    candidate["schema_version"] = str(ctx["case_template"]) + ".0"
                from spechub_content.testing import is_frontend
                prefix = "FE" if is_frontend(ctx) else "BE"
                if isinstance(candidate.get("cases"), list):
                    candidate["cases"] = [
                        {"id": f"{prefix}-{i:03}", **case} if isinstance(case, dict) else case
                        for i, case in enumerate(candidate["cases"], 1)
                    ]
            selected = candidate
            scope = {}
            try:
                if candidate is not None:
                    selected = normalize_plan(candidate)
                if ctx.get("test_scope_locked"):
                    body = {"run_token": run_token}
                    if ctx.get("compact_test_plan"):
                        body["compact"] = True
                    if selected is not None:
                        body["plan"] = selected
                    scope = self.api.request("POST", "/api/v1/runs/test-plan", json_body=body, is_write=True)
                    selected = scope.get("plan")
            except BridgeError as exc:
                if exc.code == "INVALID_TEST_PLAN":
                    self._drafts.rejected(exc, eid, "plan", candidate, ctx.get("allowed_check_ids") or [])
                raise
            if not selected:
                raise BridgeError("TEST_PLAN_REQUIRED", "首轮尚无已保存计划，请传入 plan。")
            res = save_test_plan(selected, out_dir)
            res["case_ids"] = [case["id"] for case in selected["cases"]]
            res["result_template"] = dict(case_results=[dict(id=selected["cases"][0]["id"], status="MATCH",
                inferred="推演结果", evidence=[dict(repo="仓库", file="相对路径", lines=[1])])],
                rules=[dict(rule_code="第二步返回的规则编号", case_ids=[selected["cases"][0]["id"]])])
            if scope:
                res.update(mode=scope["mode"], suite_version=scope["suite_version"])
                if scope.get("case_template") == 3:
                    first = selected["cases"][0]
                    res["result_template"]["case_results"][0]["assertion_results"] = [
                        dict(id=item["id"], status="MATCH", inferred="本项推演", evidence_ids=[1])
                        for item in first["expectations"]]
                    res["review_if_still_failing"] = {
                        row["id"]: [key for key, attempts in row.get("failures", {}).items() if attempts]
                        for row in scope.get("history", []) if row["id"] in scope.get("targeted", [])}
                    res["approved_revisions"] = scope.get("revisions", {})
                if plan is None or scope["mode"] == "supplement":
                    res.update(plan=selected, locations=scope.get("locations", {}))
                    if scope["mode"] == "retest":
                        res["previous_rule_codes"] = scope.get("rule_refs", {})
            res["rel_path"] = f"tracks/{ctx['track_key']}/03-test/{ctx['execution_id']}/test-plan.json"
            return ctx["role"], ctx["track_id"], ctx["run_id"], res

        return self._execute_audited("test_plan_save", _run)

    def test_report_render(self, *, run_token: str, result: dict[str, Any]) -> dict[str, Any]:
        return self._prepare_test_report(run_token=run_token, result=result)

    def _prepare_test_report(
        self,
        resume: dict[str, Any] | None = None,
        *,
        run_token: str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "test_report_render")
            ws_dir = self.store.ensure_workspace_dir(
                Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"]
            )
            exec_id = ctx["execution_id"]
            out_dir = ws_dir / "tracks" / ctx["track_key"] / "03-test" / exec_id

            # Inspect authoritative Track scope, MANDATORY Step-2 snapshot & rule locks, and LIVE rule re-selection!
            inspected = self._track_info(ctx['track_id'])
            active_run = inspected.get("active_run") or {}
            loaded_codes = list(active_run.get("loaded_rule_codes") or [])
            change_repos = list(ctx.get("change_repos") or [])

            plan_p = out_dir / "test-plan.json"
            if not plan_p.is_file():
                raise BridgeError("TEST_PLAN_REQUIRED", "尚未保存首轮业务预期基线 (test-plan.json)，请先调用 test_plan_save 后再生成测试报告。")
            plan_sha_cur = self._canonical_sha256(json.loads(plan_p.read_text(encoding="utf-8")))

            lock_p = out_dir / ".snapshot-lock.json"
            locked_sha: dict[str, Any] | None = None
            unreadable_files: list[str] = []
            if lock_p.is_file():
                lock_data = json.loads(lock_p.read_text(encoding="utf-8"))
                locked_sha = lock_data.get("code_tree_sha")
                unreadable_files = list(lock_data.get("unreadable_files") or [])
                if lock_data.get("plan_sha256") and lock_data["plan_sha256"] != plan_sha_cur:
                    raise BridgeError("TEST_BASELINE_MISMATCH", "快照锁定的 plan_sha256 与当前 test-plan.json 不一致。")
            elif change_repos:
                raise BridgeError(
                    "TEST_SNAPSHOT_REQUIRED",
                    "尚未调用 git_review_snapshot 或第二步 spec_get_rules 完成代码快照取证，禁止直接生成报告！",
                )

            rules_lock_p = out_dir / ".rules-lock.json"
            if not rules_lock_p.is_file():
                raise BridgeError(
                    "TEST_STEP2_RULES_REQUIRED",
                    "尚未在保存 test-plan.json 后完成第二步 spec_get_rules（基于真实代码与未跟踪文件正文装配规范），"
                    "首轮规则或零规则不能替代第二步！",
                )
            rl = json.loads(rules_lock_p.read_text(encoding="utf-8"))
            if rl.get("phase") != "step2":
                raise BridgeError("TEST_STEP2_RULES_REQUIRED", "规则锁非第二步有效记录，请重新执行第二步 spec_get_rules。")
            if rl.get("plan_sha256") != plan_sha_cur:
                raise BridgeError("TEST_BASELINE_MISMATCH", "第二步规则锁定的 plan_sha256 与当前 test-plan.json 不一致。")

            tr_obj = inspected.get("track") or {}
            st_obj = inspected.get("story") or {}

            live_snap: dict[str, Any] | None = None
            code_tree_sha: dict[str, Any] = {}
            if change_repos and self.cfg.code_roots:
                live_snap = build_review_snapshot(
                    git_bases=ctx.get("git_bases"),
                    repos=change_repos,
                    code_roots=self.cfg.code_roots,
                    extra_noise=self.cfg.extra_noise_patterns,
                    include_untracked_texts=True,
                )
                code_tree_sha = live_snap["code_tree_sha"]
                if locked_sha and code_tree_sha != locked_sha:
                    raise BridgeError("TEST_SNAPSHOT_STALE", "读取代码后本地快照发生变更，当前结果无法绑定到新代码版本，请重新执行测试分析。")
                if rl.get("code_tree_sha") and rl["code_tree_sha"] != code_tree_sha:
                    raise BridgeError("TEST_SNAPSHOT_STALE", "第二步选规快照与当前代码指纹不一致，请重新执行测试分析。")
            elif change_repos:
                raise BridgeError("TEST_SNAPSHOT_REQUIRED", "未配置 code_roots，无法校验本地代码快照。")
            elif isinstance(tr_obj.get("code_tree_sha"), dict):
                code_tree_sha = dict(tr_obj["code_tree_sha"])

            # Problem C: Re-select rules from LIVE Pack right now and verify zero drift since Step-2!
            live_rules = self._compute_live_test_rules(
                manager=specialists.bound(self.cfg, self.pack_mgr, ctx),
                stack_profile=ctx["stack_profile"],
                role="test-analysis",
                change_repos=change_repos,
                snap=live_snap,
                extra_files=list(rl.get("extra_files") or []),
                extra_tags=list(rl.get("extra_tags") or []),
            )
            if rl.get("rules_sha256") and live_rules["rules_sha256"] != rl.get("rules_sha256"):
                raise BridgeError(
                    "TEST_RULES_STALE",
                    "规范规则自第二步选规后已发生变化（新增/修改/移除），请重新调用第二步 spec_get_rules 并更新测试报告！",
                    details={"locked_rules_sha256": rl.get("rules_sha256"), "live_rules_sha256": live_rules["rules_sha256"]},
                )
            rules_sha256 = live_rules["rules_sha256"]
            pack_missing = bool(live_rules["pack_missing"])
            merged_unreadable = sorted(set(unreadable_files) | set(live_rules["unreadable_files"]))
            all_required_codes = list(dict.fromkeys([*loaded_codes, *live_rules["rule_codes"]]))

            req_snap_sha = st_obj.get("req_snapshot_sha")
            design_snap_sha = tr_obj.get("design_snapshot_sha")
            contract_ver = int(st_obj.get("api_contract_version") or 0)
            input_sha256 = self._canonical_sha256(
                {
                    "req_snapshot_sha": req_snap_sha,
                    "design_snapshot_sha": design_snap_sha,
                    "contract_version": contract_ver,
                    "rules_sha256": rules_sha256,
                }
            )

            dec_depth = str(((inspected.get("test_analysis") or {}).get("depth")) or "full")
            if dec_depth not in ("full", "light"):
                dec_depth = "full"

            scope = None
            if ctx.get("test_scope_locked"):
                scope = self.api.request("POST", "/api/v1/runs/test-plan", json_body={"run_token": run_token})
            if resume is not None:
                baseline = resume["baseline"]
                if (baseline.get("plan_sha256") != plan_sha_cur or baseline.get("input_sha256") != input_sha256
                        or resume["code_tree_sha"] != code_tree_sha or resume["depth"] != dec_depth
                        or resume["pack_missing"] != pack_missing
                        or (scope and (resume.get("progress") or {}).get("suite_version") != scope.get("suite_version"))):
                    raise BridgeError("TEST_BASELINE_MISMATCH", "续传时基线已变化，请重新核验。")
                return ctx["role"], ctx["track_id"], ctx["run_id"], resume
            candidate = self._drafts.merge(exec_id, "result", result)
            try:
                rendered = render_test_analysis_report(
                    result=candidate, test_scope=scope,
                    output_dir=out_dir,
                    story_key=ctx["story_key"],
                    track_key=ctx["track_key"],
                    execution_id=exec_id,
                    depth=dec_depth,
                    code_tree_sha=code_tree_sha,
                    code_roots=self.cfg.code_roots,
                    allowed_repos=change_repos,
                    required_rule_codes=all_required_codes,
                    locked_code_tree_sha=locked_sha,
                    rules_sha256=rules_sha256,
                    input_sha256=input_sha256,
                    req_snapshot_sha=req_snap_sha,
                    design_snapshot_sha=design_snap_sha,
                    contract_version=contract_ver,
                    pack_missing=pack_missing,
                    require_step2_lock=True,
                    step2_meta=rl,
                    unreadable_files=merged_unreadable,
                )
            except BridgeError as exc:
                self._drafts.rejected(exc, exec_id, "result", candidate, required=all_required_codes)
                raise
            # Attach canonical rel_paths for artifact_commit
            prefix = f"tracks/{ctx['track_key']}/03-test/{exec_id}"
            rendered["rel_paths"] = {
                name: f"{prefix}/{name}" for name in rendered["files"]
            }
            rendered["code_tree_sha"] = code_tree_sha
            return ctx["role"], ctx["track_id"], ctx["run_id"], rendered

        return self._execute_audited("test_report_render", _run)

    def test_finalize(self, *, run_token: str, result: dict[str, Any] | None = None) -> dict[str, Any]:
        """Keep validation and publication together. Only the orchestrator can record the outcome."""
        def checked(response):
            if not response["ok"]:
                raise BridgeError(response["code"], response["message"], details=response.get("details"),
                                  retryable=response.get("retryable", False), attached_rules=response.get("attached_rules"))
            return response["data"]

        def _run():
            ctx = self._verify_worker_token(run_token, "test_finalize")
            eid = ctx["execution_id"]
            ws = self.store.ensure_workspace_dir(Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"])
            prefix = f"tracks/{ctx['track_key']}/03-test/{eid}"
            checkpoint = in_workspace(ws, f"{prefix}/.finalize.json")
            receipt_keys = ("counts", "test_conclusion", "baseline", "depth", "artifact_shas", "code_tree_sha")
            summary_keys = ("test_conclusion", "counts", "progress", "method", "executed_count",
                            "has_rule_gap", "has_evidence_gap", "pack_missing", "depth")
            effective = self._drafts.merge(eid, "result", result)
            if checkpoint.exists():
                saved = json.loads(checkpoint.read_text(encoding="utf-8"))
                if saved["execution_id"] != eid or (
                    effective is not None and saved["result_digest"] != self._canonical_sha256(effective)
                ):
                    raise BridgeError("TEST_FINALIZE_CONFLICT", "本轮已有报告，请省略 result 续传原报告。")
                report = checked(self._prepare_test_report(run_token=run_token, result={}, resume=saved["report"]))
            else:
                if result is None:
                    raise BridgeError("TEST_RESULT_REQUIRED", "本轮暂无可续传报告，请传入 result。")
                rendered = checked(self.test_report_render(run_token=run_token, result=effective))
                report = {k: rendered[k] for k in (*receipt_keys, *summary_keys)}
                write_json(checkpoint, dict(execution_id=eid, result_digest=self._canonical_sha256(effective), report=report))

            names = ("test-plan.json", "test-result.json", "test-cases.html", "test-report.html")
            expected = {f"{prefix}/{name}": report["artifact_shas"][name] for name in names}
            handoff = {k: report[k] for k in receipt_keys}
            handoff.update(outcome="succeeded", execution_id=eid)
            files = [dict(rel_path=f"{prefix}/{name}", kind=name.replace("-", "_").replace(".", "_")) for name in names]
            files.append(dict(rel_path=f".receipts/{eid}.json", kind="handoff_json",
                              content=json.dumps(handoff, ensure_ascii=False, sort_keys=True)))
            synced = checked(self.artifact_commit(run_token=run_token, files=files, finalize_shas=expected))
            summary = {k: report[k] for k in summary_keys}
            summary.update(execution_id=eid, receipt_ready=True, sync_status=synced["sync_status"])
            return ctx["role"], ctx["track_id"], ctx["run_id"], summary

        return self._execute_audited("test_finalize", _run)

    # ==================== DOMAIN F: API CONTRACT PLATFORM (4) ====================

    def _get_api_adapter(self) -> ApiPlatformAdapter:
        return ApiPlatformAdapter.create(self.cfg.api_platform.adapter, **(self.cfg.api_platform.options or {}))

    def api_list(self, *, run_token: str, keyword: str = "", group: str = "") -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "api_list")
            res = self._get_api_adapter().api_list(keyword=keyword, group=group)
            return ctx["role"], ctx["track_id"], ctx["run_id"], res

        return self._execute_audited("api_list", _run)

    def api_get(self, *, run_token: str, api_id: str = "", method: str = "", path: str = "") -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "api_get")
            res = self._get_api_adapter().api_get(api_id=api_id, method=method, path=path)
            return ctx["role"], ctx["track_id"], ctx["run_id"], res

        return self._execute_audited("api_get", _run)

    def api_diff(
        self,
        *,
        run_token: str,
        target_group: str,
        publish_mode: str,
        apis: list[dict[str, Any]],
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "api_diff")
            res = self._get_api_adapter().api_diff(apis=apis, target_group=target_group, publish_mode=publish_mode)
            return ctx["role"], ctx["track_id"], ctx["run_id"], res

        return self._execute_audited("api_diff", _run)

    def api_publish(
        self,
        *,
        gate_id: str,
        target_group: str,
        publish_mode: str,
        apis: list[dict[str, Any]],
        preview_hash: str,
        drift_summary: list[dict[str, Any]] | None = None,
        run_token: str | None = None,
        track_id: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            allowed_gates = {"confirm_design"} if publish_mode == "draft_mock" else {"git_authorize"}
            role, t_id, r_id, gate_data, inspected = self._resolve_gate_authorized_context(
                tool_name="api_publish",
                gate_id=gate_id,
                expected_gate_types=allowed_gates,
                run_token=run_token,
                track_id=track_id,
            )
            expected_hash = (gate_data.get("payload") or {}).get("api_preview_hash")
            if "delivery_plan" in (gate_data.get("payload") or {}):
                if not expected_hash or publish_mode != "published" or delivery.preview_hash(target_group, publish_mode, apis) != expected_hash:
                    raise BridgeError("SNAPSHOT_MISMATCH", "确认点④未授权同步此接口版本或目标分组。")
            if expected_hash and expected_hash != preview_hash:
                raise BridgeError("SNAPSHOT_MISMATCH", "传入的 preview_hash 与确认门禁锁定的 api_preview_hash 不匹配！")

            pub_res = self._get_api_adapter().api_publish(
                apis=apis,
                target_group=target_group,
                publish_mode=publish_mode,
                preview_hash=preview_hash,
            )
            api_refs = [
                {"api_id": f"{str(a['method']).upper()}:{a['path']}", "method": str(a["method"]).upper(), "path": a["path"], "name": a["name"]}
                for a in apis
            ]
            cb_res = self.api.request(
                "POST",
                f"/api/v1/stories/{inspected['story']['story_id']}/contracts/publish-callback",
                json_body={
                    "gate_id": gate_id,
                    "target_group": target_group,
                    "publish_mode": publish_mode,
                    "preview_hash": preview_hash,
                    "api_refs": api_refs,
                    "drift_summary": drift_summary or [],
                },
                is_write=True,
            )
            return role, t_id, r_id, {**pub_res, **cb_res}

        return self._execute_audited("api_publish", _run)


def create_mcp_server(runtime: SpecHubBridgeRuntime | None = None) -> MCPServer:
    """Register all 23 tools onto an official MCPServer instance."""
    rt = runtime or SpecHubBridgeRuntime()
    if rt._cfg_from_disk:
        watch_locks(rt.store, rt.api)
    if rt._cfg_from_disk and not rt._foreground_v1:
        rt.wake_watcher.resume_persisted_watches()
        rt.wake_watcher.resume_persisted_receipt_watches(rt.task_record)
    mcp = MCPServer("spechub")
    default_engine = "opencode1" if rt._foreground_v1 else "opencode2"

    def _wrap(res: dict[str, Any]) -> str:
        return json.dumps(res, ensure_ascii=False, separators=(",", ":"))

    # A. Task & State Machine (5)
    @mcp.tool()
    def task_init(
        track_type: str,
        story_key: str | None = None,
        project_key: str | None = None,
        external_source: str = "inline",
        external_ref: str | None = None,
        title: str | None = None,
        figma_url: str | None = None,
        track_key: str | None = None,
        stack_profile: str | None = None,
        test_analysis_policy: Literal["inherit", "full", "light", "skip"] | None = None,
        test_analysis_reason: str | None = None,
    ) -> str:
        """Create a new Story + initial Track, or join an existing Story with a new Track (e.g. backend / frontend)."""
        return _wrap(
            rt.task_init(
                track_type=track_type,
                story_key=story_key,
                project_key=project_key,
                external_source=external_source,
                external_ref=external_ref,
                title=title,
                figma_url=figma_url,
                track_key=track_key,
                stack_profile=stack_profile,
                test_analysis_policy=test_analysis_policy,
                test_analysis_reason=test_analysis_reason,
            )
        )

    @mcp.tool()
    def workflow_next(track_id: str) -> str:
        """总指挥恢复时查本轮状态与下一步。返回建议，不代替人工确认或授权。"""
        return _wrap(project(rt.task_inspect(track_id=track_id, brief=True), "task_inspect", "summary"))

    @mcp.tool()
    def task_inspect(
        track_id: str | None = None,
        story_key: str | None = None,
        run_token: str | None = None,
        sync_artifacts: bool = False,
        brief: bool = False,
        level: Level = "summary",
    ) -> str:
        """Inspect authoritative Story/Track state, active run, local receipt status, and pending confirmation gates."""
        return _wrap(project(rt.task_inspect(
                track_id=track_id,
                story_key=story_key,
                run_token=run_token,
                sync_artifacts=sync_artifacts, brief=brief or level != "full",
            ), "task_inspect", level))

    @mcp.tool()
    def task_dispatch(
        track_id: str,
        role: Literal["requirement", "design", "development", "code-review", "test-analysis", "delivery"],
        expected_version: int,
        engine: Literal["opencode1", "opencode2", "codex"] = default_engine,
        engine_session_id: str | None = None,
        orchestrator_session_id: str | None = None,
        scope: dict[str, Any] | None = None,
        level: Level = "summary",
    ) -> str:
        """Reserve a Run and receive execution_id, run_token, workspace_dir and receipt_rel_path. For opencode1 immediately invoke native task once. Never print its arguments or run_token."""
        return _wrap(project(rt.task_dispatch(
                track_id=track_id,
                role=role,
                expected_version=expected_version,
                engine=engine,
                engine_session_id=engine_session_id,
                orchestrator_session_id=orchestrator_session_id,
                scope=scope,
            ), "task_dispatch", level))

    @mcp.tool()
    def task_record(
        track_id: str,
        run_id: str,
        execution_id: str,
        expected_version: int,
        outcome: Literal["succeeded", "failed", "need_human"],
        result_json: dict[str, Any] | None = None,
        engine: Literal["opencode1", "opencode2", "codex"] = default_engine,
        engine_session_id: str | None = None,
        duration_ms: int | None = None,
        level: Level = "summary",
    ) -> str:
        """省略 result_json 直接读取当前在途执行的本地回执，校验后记账。"""
        return _wrap(project(rt.task_record(
                track_id=track_id,
                run_id=run_id,
                execution_id=execution_id,
                expected_version=expected_version,
                outcome=outcome,
                result_json=result_json,
                engine=engine,
                engine_session_id=engine_session_id,
                duration_ms=duration_ms,
            ), "task_record", level))

    @mcp.tool()
    def task_user_event(
        track_id: str,
        expected_version: int,
        action: Literal[
            "cancel_story",
            "cancel_track",
            "approve_lint_exemption",
            "reset_circuit_breaker",
            "ack_contract_sync",
            "complete_delivery",
        ],
        payload: dict[str, Any],
    ) -> str:
        """Record human intervention (`cancel_story` | `cancel_track` | `approve_lint_exemption` | `reset_circuit_breaker` | `ack_contract_sync` | `complete_delivery`)."""
        return _wrap(rt.task_user_event(track_id=track_id, expected_version=expected_version, action=action, payload=payload))

    # B. Confirmation Gates (3)
    @mcp.tool()
    def gate_request(
        track_id: str,
        gate_type: Literal["confirm_design_scope", "confirm_design", "confirm_code", "git_authorize"],
        expected_version: int,
        summary: str,
        payload: dict[str, Any],
        payload_sha256: str | None = None,
        orchestrator_session_id: str | None = None,
    ) -> str:
        """Freeze current artifact/code snapshot SHA256 and open one of the 4 human confirmation gates.

        Render returned choices in index order, including disabled_reason. Do not invent extra actions.
        `payload_sha256` is optional: pass `directory_manifest_sha256` / `aggregate_code_sha256` if already available,
        or omit it and Bridge will compute the canonical SHA256 automatically (NEVER compute SHA256 manually in JS!).
        """
        return _wrap(
            rt.gate_request(
                track_id=track_id,
                gate_type=gate_type,
                expected_version=expected_version,
                summary=summary,
                payload=payload,
                payload_sha256=payload_sha256,
                orchestrator_session_id=orchestrator_session_id,
            )
        )

    @mcp.tool()
    def gate_confirm(
        gate_id: str,
        decision: Literal["approve", "reject", "tweak", "defer"],
        payload_sha256: str,
        comment: str | None = None,
        options: dict[str, Any] | None = None,
        level: Level = "summary",
    ) -> str:
        """Submit human confirmation decision (`approve` | `reject` | `tweak` | `defer`) with SHA256 snapshot verification.

        For a numbered selection include the matching one-based `options.choice_index` from this gate.
        For `confirm_design_scope` (Gate 1):
        - When original requirement facts are accurate and user adds Track scope tailoring / clarifications (e.g. "don't change X, only do Y"),
          MUST use `decision="approve"` with `options={"scope_notes": "...", "change_repos": [...]}` — NEVER `reject` to rewrite shared `req.md`!
        - Only use `decision="reject"` when extraction missed attachments/comments or misread the source requirement.
        """
        return _wrap(project(rt.gate_confirm(
                gate_id=gate_id,
                decision=decision,
                payload_sha256=payload_sha256,
                comment=comment,
                options=options,
            ), "gate_confirm", level))

    @mcp.tool()
    def gate_wait(gate_id: str, timeout_s: int = 90) -> str:
        """Long-poll (<=120s) waiting for human confirmation from Web board or terminal."""
        return _wrap(rt.gate_wait(gate_id=gate_id, timeout_s=timeout_s))

    # C. Spec Compliance & Knowledge (3)
    seen_rules: dict[bytes, tuple] = {}

    @mcp.tool()
    def spec_get_rules(
        run_token: str,
        changed_files: list[str] | None = None,
        extra_tags: list[str] | None = None,
        known_rules_sha256: str = "",
    ) -> str:
        """每次重新选规并核验。仅在本轮已读全文时传 known_rules_sha256，未变只返回编号。"""
        res = rt.spec_get_rules(run_token=run_token, changed_files=changed_files, extra_tags=extra_tags)
        data = res.get("data") or {}
        key = hashlib.sha256(run_token.encode()).digest()
        latest = specialists.compact_rules(data, seen_rules.get(key), known_rules_sha256)
        if latest:
            if len(seen_rules) >= 128:
                seen_rules.pop(next(iter(seen_rules)), None)
            seen_rules[key] = latest
        return _wrap(res)

    @mcp.tool()
    def spec_lint_files(
        run_token: str,
        repos: list[str] | None = None,
        ack_spec_bundle_id: str | None = None,
    ) -> str:
        """Run Diff-Hunk scoped stack linters (protecting untouched historical code) and sync findings/exemptions."""
        return _wrap(rt.spec_lint_files(run_token=run_token, repos=repos, ack_spec_bundle_id=ack_spec_bundle_id))

    @mcp.tool()
    def knowledge_read(run_token: str, rel_path: str, offset: int = 1, limit: int = 80) -> str:
        """Read paginated lines from local knowledge Git repository (`INDEX.md` -> category -> article)."""
        return _wrap(rt.knowledge_read(run_token=run_token, rel_path=rel_path, offset=offset, limit=limit))

    # D. Local Repo, Git & MR/PR (5)
    @mcp.tool()
    def repo_root(track_id: str | None = None, repo_names: list[str] | None = None) -> str:
        """Find Git repositories recursively under configured roots. Pass directory names only, never paths.

        For REPO_AMBIGUOUS ask which local checkout to select. Do not alter change_repos."""
        return _wrap(rt.repo_root(track_id=track_id, repo_names=repo_names))

    @mcp.tool()
    def git_prepare_branch(
        run_token: str,
        branch_name: str | None = None,
        base_ref: str | None = None,
        ack_spec_bundle_id: str | None = None,
        allow_rename: bool = False,
    ) -> str:
        """准备并锁定改动仓库。仅传已确认的 base_ref，自动按 story_编号_原始标题建分支或复用绑定。忽略 branch_name。仅用户要求改名时传 allow_rename=true，保留原基线并改为规范名。"""
        return _wrap(
            rt.git_prepare_branch(
                run_token=run_token,
                branch_name=branch_name,
                base_ref=base_ref,
                ack_spec_bundle_id=ack_spec_bundle_id,
                allow_rename=allow_rename,
            )
        )

    @mcp.tool()
    def git_review_snapshot(
        run_token: str, repos: list[str] | None = None,
        view: Literal["full", "summary", "files", "diff"] = "files",
        suffix: str = "", path: str = "", repo: str = "",
        offset: int = 0, limit: int | None = None, expected_sha: str = "",
    ) -> str:
        """summary 统计，files 按 suffix 筛选，diff 按 repo/path 取正文，full 完整快照。
        offset/limit 按文件条数或差异字符数分页，续页传 expected_sha=aggregate_code_sha256。"""
        return _wrap(rt.git_review_snapshot(run_token=run_token, repos=repos, view=view, suffix=suffix,
                                            path=path, repo=repo, offset=offset, limit=limit, expected_sha=expected_sha))

    @mcp.tool()
    def git_commit_push(
        gate_id: str,
        commit_message: str = "",
        run_token: str | None = None,
        track_id: str | None = None,
        push_remote: bool = True,
    ) -> str:
        """确认点④批准后核对快照并逐仓执行。V2 省略 commit_message，使用已授权的逐仓说明。"""
        return _wrap(
            rt.git_commit_push(
                gate_id=gate_id,
                commit_message=commit_message,
                run_token=run_token,
                track_id=track_id,
                push_remote=push_remote,
            )
        )

    @mcp.tool()
    def git_create_mr(
        gate_id: str,
        title: str,
        description_md: str = "",
        target_base_branch: str = "main",
        run_token: str | None = None,
        track_id: str | None = None,
    ) -> str:
        """创建或复用 GitHub PR / GitLab MR。V2 省略 description_md，使用已批准的合并请求说明。"""
        return _wrap(
            rt.git_create_mr(
                gate_id=gate_id,
                title=title,
                description_md=description_md,
                target_base_branch=target_base_branch,
                run_token=run_token,
                track_id=track_id,
            )
        )

    # E. Requirement, Artifact & Review Report (3)
    @mcp.tool()
    def requirement_fetch(
        run_token: str,
        source_type: str | None = None,
        source_ref: str | None = None,
        inline_content: str | None = None,
    ) -> str:
        """Fetch raw requirement facts read-only via pluggable adapter (`zentao` | `file` | `inline`)."""
        return _wrap(
            rt.requirement_fetch(
                run_token=run_token,
                source_type=source_type,
                source_ref=source_ref,
                inline_content=inline_content,
            )
        )

    @mcp.tool()
    def artifact_commit(
        run_token: str,
        files: list[ArtifactFileInput],
        story_title: str | None = None,
        level: Level = "summary",
    ) -> str:
        """Write workspace artifacts (and `tracks/<track_key>/.receipts/<execution_id>.json`), compute manifest SHA256, and sync replica.

        Receipts require outcome (succeeded, failed, need_human). Never include run_token. Fix rejected receipts before returning.
        Each item in `files` MUST have `rel_path`, `kind` (e.g. 'requirement_doc' / 'handoff_json'), and `content` (UTF-8 text).
        Returns `written_paths` with canonical `tracks/<track_key>/` prefixes.
        """
        return _wrap(project(rt.artifact_commit(
                run_token=run_token,
                files=[f.model_dump() if isinstance(f, BaseModel) else f for f in files],
                story_title=story_title,
            ), "artifact_commit", level))

    @mcp.tool()
    def review_report_render(
        run_token: str,
        report_type: Literal["code", "sql"],
        report: dict[str, Any],
        level: Level = "summary",
    ) -> str:
        """Validate conclusion priority rules and render HTML code/SQL review report (`code-review` role exclusive)."""
        return _wrap(project(rt.review_report_render(run_token=run_token, report_type=report_type, report=report), "review_report_render", level))

    @mcp.tool()
    def test_plan_save(
        run_token: str,
        plan: dict[str, Any] | None = None,
        level: Level = "summary",
    ) -> str:
        """首轮传 plan 锁定预期，校验失败可在 plan 内传 draft_id 和按 ID 修正的行，复测或中断恢复省略 plan，自动装载已锁定范围。"""
        return _wrap(project(rt.test_plan_save(run_token=run_token, plan=plan), "test_plan_save", level))

    @mcp.tool()
    def test_report_render(
        run_token: str,
        result: dict[str, Any],
    ) -> str:
        """Step-2 of `test-analysis`: strictly verify evidence/baseline/rules and render `test-result.json`, `test-cases.html`, `test-report.html`."""
        return _wrap(rt.test_report_render(run_token=run_token, result=result))

    @mcp.tool()
    def test_finalize(run_token: str, result: dict[str, Any] | None = None) -> str:
        """提交测试分析结果，校验并生成四份产物，同步成功后发布回执。校验失败可在 result 内传 draft_id 与修正行，上传中断省略 result 续传。"""
        return _wrap(rt.test_finalize(run_token=run_token, result=result))

    # F. API Contract Platform (4)
    @mcp.tool()
    def api_list(run_token: str, keyword: str = "", group: str = "") -> str:
        """List API contracts on configured platform (Apifox / YApi)."""
        return _wrap(rt.api_list(run_token=run_token, keyword=keyword, group=group))

    @mcp.tool()
    def api_get(run_token: str, api_id: str = "", method: str = "", path: str = "") -> str:
        """Read a single API contract in platform-neutral JSON format."""
        return _wrap(rt.api_get(run_token=run_token, api_id=api_id, method=method, path=path))

    @mcp.tool()
    def api_diff(
        run_token: str,
        target_group: str,
        publish_mode: Literal["draft_mock", "published"],
        apis: list[dict[str, Any]],
    ) -> str:
        """Read-only preflight diff of neutral API contracts against platform, enforcing redlines & returning `preview_hash`."""
        return _wrap(rt.api_diff(run_token=run_token, target_group=target_group, publish_mode=publish_mode, apis=apis))

    @mcp.tool()
    def api_publish(
        gate_id: str,
        target_group: str,
        publish_mode: Literal["draft_mock", "published"],
        apis: list[dict[str, Any]],
        preview_hash: str,
        drift_summary: list[dict[str, Any]] | None = None,
        run_token: str | None = None,
        track_id: str | None = None,
    ) -> str:
        """Publish verified API contracts (`draft_mock` or `published`) after human gate confirmation & notify frontend tracks."""
        return _wrap(
            rt.api_publish(
                gate_id=gate_id,
                target_group=target_group,
                publish_mode=publish_mode,
                apis=apis,
                preview_hash=preview_hash,
                drift_summary=drift_summary,
                run_token=run_token,
                track_id=track_id,
            )
        )

    return mcp
