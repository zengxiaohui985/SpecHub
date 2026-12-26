"""SpecHub Local MCP Bridge Server exposing all 23 authoritative tools (aligned with docs/15)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import posixpath
import time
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
from spechub_bridge.compliance_engine import PackManager, enforce_spec_admission_gate
from spechub_bridge.config import LocalBridgeConfig, config_file_path, load_local_config
from spechub_bridge.executors.git_exec import (
    build_review_snapshot,
    commit_and_push_repos,
    inspect_repos_root,
    prepare_clean_branches,
    resolve_repo_path,
)
from spechub_bridge.executors.knowledge_exec import read_knowledge_file
from spechub_bridge.executors.review_report_exec import render_review_html_report
from spechub_bridge.executors.test_report_exec import (
    classify_snapshot_risk_signals,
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
    "api_list": {"design", "development", "code-review", "test-analysis", "delivery"},
    "api_get": {"design", "development", "code-review", "test-analysis", "delivery"},
    "api_diff": {"design", "delivery"},
    "api_publish": {"design", "delivery", "orchestrator"},
}


class SpecHubBridgeRuntime:
    """Core runtime backing all 23 MCP tools (directly testable in Python as well as over stdio JSON-RPC)."""

    def __init__(self, cfg: LocalBridgeConfig | None = None) -> None:
        self._foreground_v1 = os.getenv("SPECHUB_CLIENT") == "opencode1"
        self._cfg_from_disk = cfg is None
        self._cfg_mtime: float = self._read_cfg_mtime() if self._cfg_from_disk else 0.0
        self.cfg = cfg or load_local_config()
        self.store = LocalBridgeStore(self.cfg.local_db_path)
        self.api = ServerApiClient(self.cfg, self.store)
        self.pack_mgr = PackManager(self.cfg.pack_paths)
        self.wake_watcher = GateWakeWatcher(self.store, self.api)
        self._audit_ctx: dict[str, str | None] = {}
        self._orch_sessions: dict[str, str] = {}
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
            self.pack_mgr = PackManager(self.cfg.pack_paths)
            self._cfg_mtime = cur_mtime

    # ---------- Gateway Auth & Audit Wrapper ----------

    def _verify_worker_token(self, run_token: str, tool_name: str) -> dict[str, Any]:
        tok = (run_token or "").strip()
        if not tok:
            raise BridgeError(
                "RUN_TOKEN_REQUIRED",
                f"工具 {tool_name} 属于子角色执行工具，必须显式传入派发时获得的 run_token (rt_xxx)。",
            )
        ctx = self.api.request("POST", "/api/v1/runs/verify-token", json_body={"run_token": tok})
        self._audit_ctx = {
            "role": ctx.get("role") or "orchestrator",
            "track_id": ctx.get("track_id"),
            "run_id": ctx.get("run_id"),
        }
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

    def _ack_spec_on_server(self, run_id: str, bundle_id: str, rule_codes: list[str]) -> None:
        self.api.request(
            "POST",
            f"/api/v1/runs/{run_id}/spec-ack",
            json_body={"spec_bundle_id": bundle_id, "rule_codes": rule_codes},
            is_write=True,
        )

    def _execute_audited(
        self,
        tool_name: str,
        fn: Callable[[], tuple[str, str | None, str | None, dict[str, Any]]],
    ) -> dict[str, Any]:
        start = time.monotonic()
        self._maybe_reload_config()
        self._audit_ctx = {"role": "orchestrator", "track_id": None, "run_id": None}
        try:
            role, track_id, run_id, data = fn()
            dur = int((time.monotonic() - start) * 1000)
            self.api.record_audit_best_effort(
                track_id=track_id,
                run_id=run_id,
                tool_name=tool_name,
                role=role,
                status="ok",
                error_code=None,
                duration_ms=dur,
            )
            return {"ok": True, "data": data}
        except BridgeError as exc:
            dur = int((time.monotonic() - start) * 1000)
            st = "forbidden" if exc.code == "ROLE_FORBIDDEN" else "error"
            self.api.record_audit_best_effort(
                track_id=self._audit_ctx.get("track_id"),
                run_id=self._audit_ctx.get("run_id"),
                tool_name=tool_name,
                role=self._audit_ctx.get("role") or "orchestrator",
                status=st,
                error_code=exc.code,
                duration_ms=dur,
                summary={"message": exc.message[:200]},
            )
            return exc.to_envelope()
        except Exception as exc:  # noqa: BLE001
            dur = int((time.monotonic() - start) * 1000)
            self.api.record_audit_best_effort(
                track_id=self._audit_ctx.get("track_id"),
                run_id=self._audit_ctx.get("run_id"),
                tool_name=tool_name,
                role=self._audit_ctx.get("role") or "orchestrator",
                status="error",
                error_code="INTERNAL_BRIDGE_ERROR",
                duration_ms=dur,
                summary={"exception": f"{type(exc).__name__}: {exc}"[:200]},
            )
            return {
                "ok": False,
                "code": "INTERNAL_BRIDGE_ERROR",
                "message": f"Bridge 内部执行异常: {type(exc).__name__}: {exc}",
                "details": {},
                "retryable": False,
            }
        finally:
            self._audit_ctx = {}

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

    def task_inspect(
        self,
        *,
        track_id: str | None = None,
        story_key: str | None = None,
        run_token: str | None = None,
        sync_artifacts: bool = False,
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
                data = self.api.request("GET", f"/api/v1/tracks/{t_id}")
                ws_dir = self.store.get_workspace_dir(
                    Path(self.cfg.workspace_root),
                    data["story"]["story_key"],
                    data["track"]["track_key"],
                )
                data["workspace_dir"] = str(ws_dir)
                # Zero-loss receipt check for OC2 async subagent recovery!
                active = data.get("active_run")
                if active:
                    receipt_file = ws_dir / "tracks" / data["track"]["track_key"] / ".receipts" / f"{active['execution_id']}.json"
                    data["active_run"]["local_receipt_ready"] = receipt_file.is_file()
                    if receipt_file.is_file():
                        data["active_run"]["local_receipt_path"] = str(receipt_file)
                if sync_artifacts:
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
            orch_sid, orch_title = self._check_and_bind_orchestrator_session(
                track_id, orchestrator_session_id, enforce_agent=True
            )
            inspected = self.api.request("GET", f"/api/v1/tracks/{track_id}")
            tr = inspected["track"]
            st = inspected["story"]
            stack_prof = tr["stack_profile"]
            prof_cfg = self.pack_mgr.load_profile(stack_prof)
            req_packs = ((prof_cfg.get("roles") or {}).get(role) or {}).get("required") or []
            bundle_id = f"bundle_{stack_prof}_{role}_" + hashlib.sha256(",".join(req_packs).encode()).hexdigest()[:8]

            dispatch_scope = dict(scope or {})
            if "_lint_required" not in dispatch_scope:
                dispatch_scope["_lint_required"] = bool(prof_cfg.get("linter"))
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
                },
                is_write=True,
            )
            ws_dir = self.store.get_workspace_dir(Path(self.cfg.workspace_root), st["story_key"], tr["track_key"])
            receipt_rel = f"tracks/{tr['track_key']}/.receipts/{data['execution_id']}.json"
            data["required_packs"] = req_packs
            data["workspace_dir"] = str(ws_dir)
            data["track_key"] = tr["track_key"]
            data["receipt_rel_path"] = receipt_rel
            data["change_repos"] = tr.get("change_repos") or []
            data["req_status"] = st.get("req_status") or "draft"
            data["target_branch"] = tr.get("target_branch") or ""
            data["bridge_code_version"] = BRIDGE_CODE_VERSION
            # Provide prior run summary so cross-parent-session cold restarts don't re-read everything from scratch
            last_done = inspected.get("last_completed_run") or inspected.get("latest_run")
            if isinstance(last_done, dict) and last_done.get("execution_id") != data["execution_id"]:
                data["previous_run_summary"] = {
                    "role": last_done.get("role"),
                    "status": last_done.get("status"),
                    "summary": str(((last_done.get("output_json") or {}) if isinstance(last_done.get("output_json"), dict) else {}).get("summary") or "")[:300],
                }

            # Start O3 receipt auto-backfill daemon in real disk mode (recovers from orchestrator crashes!)
            if self._cfg_from_disk and engine != "opencode1" and not self._foreground_v1:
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
            return "orchestrator", track_id, data["run_id"], data

        return self._execute_audited("task_dispatch", _run)

    def _sync_orchestrator_usage_best_effort(
        self,
        track_id: str | None,
        engine: str = "opencode2",
        orchestrator_session_id: str | None = None,
    ) -> None:
        """Best-effort sync of orchestrator (`spechub`) host session token usage, pinned per track_id."""
        if self._foreground_v1 or not self._cfg_from_disk or not track_id:
            return
        if engine != "opencode2" or engine not in UsageCollectorAdapter.registered_names():
            return
        try:
            collector: UsageCollectorAdapter = UsageCollectorAdapter.create(engine)
            bound = (
                (orchestrator_session_id or "").strip()
                or (os.environ.get("OPENCODE_SESSION_ID") or "").strip()
                or self._orch_sessions.get(track_id)
                or None
            )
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
        result_json: dict[str, Any],
        engine: str = "opencode2",
        engine_session_id: str | None = None,
        duration_ms: int | None = None,
        run_token: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            self._forbid_worker_token_on_master(run_token, "task_record")

            inspected = self.api.request("GET", f"/api/v1/tracks/{track_id}")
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
            payload_json = dict(result_json or {})
            changed_files: list[str] | None = None
            test_signals: dict[str, Any] | None = None
            change_repos = inspected["track"].get("change_repos") or []
            if outcome == "succeeded" and change_repos and self.cfg.code_roots:
                try:
                    snap = build_review_snapshot(
                        repos=change_repos,
                        code_roots=self.cfg.code_roots,
                        extra_noise=self.cfg.extra_noise_patterns,
                    )
                    flat_files: list[str] = []
                    for rs in snap["snapshots"]:
                        flat_files.extend(rs["changed_files"])
                        flat_files.extend(f"{rs['repo']}/{cf}" for cf in rs["changed_files"])
                    changed_files = flat_files
                    if active_role == "test-analysis":
                        rec_sha = payload_json.get("code_tree_sha")
                        if isinstance(rec_sha, dict) and rec_sha and rec_sha != snap["code_tree_sha"]:
                            raise BridgeError(
                                "TEST_SNAPSHOT_STALE",
                                "测试分析期间本地代码指纹发生变化，拒绝将旧证据登记为当前结果，请重新执行测试分析。",
                            )
                    if active_role in ("code-review", "development"):
                        test_signals = classify_snapshot_risk_signals(snap)
                    if "code_tree_sha" not in payload_json:
                        payload_json = {**payload_json, "code_tree_sha": snap["code_tree_sha"]}
                except BridgeError as exc:
                    if exc.code == "TEST_SNAPSHOT_STALE":
                        raise
                    pass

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
                    "test_analysis_signals": test_signals,
                    "duration_ms": resolved_duration_ms,
                    **usage,
                },
                is_write=True,
            )
            self.wake_watcher.stop_receipt_watch(execution_id)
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
            if action in ("cancel_story", "cancel_track"):
                self.store.release_track_locks(track_id)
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
                    tr_info_prefetched = self.api.request("GET", f"/api/v1/tracks/{track_id}", timeout=4.0)
                    ch_repos = (tr_info_prefetched.get("track") or {}).get("change_repos") or []
                    if ch_repos:
                        live_snap = build_review_snapshot(
                            repos=ch_repos,
                            code_roots=self.cfg.code_roots,
                            extra_noise=self.cfg.extra_noise_patterns,
                        )
                        if gate_type == "git_authorize":
                            locked_sha = (tr_info_prefetched.get("track") or {}).get("code_tree_sha") or {}
                            if isinstance(locked_sha, dict) and locked_sha:
                                for rn, exp in locked_sha.items():
                                    act = live_snap["code_tree_sha"].get(rn) or {}
                                    if exp.get("diff_sha256") and act.get("diff_sha256") != exp.get("diff_sha256"):
                                        raise BridgeError(
                                            "CODE_TREE_MISMATCH",
                                            f"仓库 {rn} 的本地代码指纹在确认点③之后发生变化（期望 {str(exp.get('diff_sha256'))[:10]}，实际 {str(act.get('diff_sha256'))[:10]}），请退回重新确认代码！",
                                            details={"repo": rn, "expected": exp, "actual": act},
                                        )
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
                },
                is_write=True,
            )
            data["payload_sha256"] = sha
            data["web_gate_url"] = f"{self.cfg.server_url.rstrip('/')}/board"
            data["bridge_code_version"] = BRIDGE_CODE_VERSION
            resolved_sess_id: str | None = (orchestrator_session_id or bound_orch_sid or "").strip() or None
            if self._foreground_v1:
                data["auto_wake"] = {"enabled": False, "reason": "OpenCode 1.x 使用前台 task 和 gate_wait"}
            elif self._cfg_from_disk:
                auto_wake_info: dict[str, Any] = {"enabled": False, "reason": "未检测到本地 OpenCode 后台服务"}
                oc_url = discover_opencode_url(self.cfg.opencode_server_url)
                if oc_url:
                    story_key = ""
                    expected_dirs: list[str] = []
                    try:
                        tr_info = tr_info_prefetched or self.api.request("GET", f"/api/v1/tracks/{track_id}", timeout=3.0)
                        story_key = str((tr_info.get("story") or {}).get("story_key") or "")
                        ch_repos = (tr_info.get("track") or {}).get("change_repos") or []
                        for cr in self.cfg.code_roots or []:
                            expected_dirs.append(str(Path(cr).expanduser().resolve()))
                            for rn in ch_repos:
                                p_repo = (Path(cr).expanduser() / str(rn)).resolve()
                                if p_repo.is_dir():
                                    expected_dirs.append(str(p_repo))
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
            return "orchestrator", None, None, data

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
            merged_files = list(changed_files or [])
            merged_tags = list(extra_tags or [])
            diff_text = ""

            # Enrich rule selection with local diff content & risk tags so diff-regex rules
            # (e.g. file handling / third-party calls in Service-only edits) are never missed.
            change_repos = ctx.get("change_repos") or []
            if change_repos and self.cfg.code_roots and ctx["role"] in ("test-analysis", "code-review", "development"):
                # For test-analysis, only inspect local diff after Step-1 baseline is saved
                allow_snap = True
                if ctx["role"] == "test-analysis":
                    ws_dir = self.store.get_workspace_dir(
                        Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"]
                    )
                    plan_p = ws_dir / "tracks" / ctx["track_key"] / "03-test" / ctx["execution_id"] / "test-plan.json"
                    allow_snap = plan_p.is_file()
                if allow_snap:
                    try:
                        snap = build_review_snapshot(
                            repos=change_repos,
                            code_roots=self.cfg.code_roots,
                            extra_noise=self.cfg.extra_noise_patterns,
                        )
                        diff_chunks: list[str] = []
                        for rs in snap.get("snapshots") or []:
                            for cf in rs.get("changed_files") or []:
                                if cf not in merged_files:
                                    merged_files.append(cf)
                            d_txt = rs.get("diff_text") or rs.get("diff")
                            if d_txt:
                                diff_chunks.append(str(d_txt))
                        diff_text = "\n".join(diff_chunks)
                        sig = classify_snapshot_risk_signals(snap)
                        for t in sig.get("risk_tags") or []:
                            if t not in merged_tags:
                                merged_tags.append(t)
                    except BridgeError:
                        pass

            prof = self.pack_mgr.load_profile(ctx["stack_profile"])
            pack_missing = not bool(prof)
            rules = self.pack_mgr.select_rules_for_context(
                stack_profile=ctx["stack_profile"],
                role=ctx["role"],
                changed_files=merged_files or None,
                diff_text=diff_text,
                extra_tags=merged_tags or None,
            )
            codes = [r["rule_code"] for r in rules]
            self._ack_spec_on_server(ctx["run_id"], ctx["spec_bundle_id"] or "", codes)
            return (
                ctx["role"],
                ctx["track_id"],
                ctx["run_id"],
                {
                    "spec_bundle_id": ctx["spec_bundle_id"],
                    "acknowledged": True,
                    "pack_missing": pack_missing,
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
            enforce_spec_admission_gate(
                run_ctx=ctx,
                ack_spec_bundle_id=ack_spec_bundle_id,
                pack_mgr=self.pack_mgr,
                ack_callback=self._ack_spec_on_server,
            )
            ws_dir = self.store.get_workspace_dir(Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"])
            design_dir = ws_dir / "tracks" / ctx["track_key"] / "02-design"
            target_repos = repos if repos is not None else (ctx["change_repos"] if ctx["role"] != "design" else [])

            adapter_name, findings, triggered_codes, scan_meta = self.pack_mgr.run_diff_scoped_linters(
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
        branch_name: str,
        base_ref: str | None = None,
        ack_spec_bundle_id: str | None = None,
        allow_rename: bool = False,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "git_prepare_branch")
            enforce_spec_admission_gate(
                run_ctx=ctx,
                ack_spec_bundle_id=ack_spec_bundle_id,
                pack_mgr=self.pack_mgr,
                ack_callback=self._ack_spec_on_server,
            )
            res = prepare_clean_branches(
                change_repos=ctx["change_repos"],
                code_roots=self.cfg.code_roots,
                branch_name=branch_name,
                base_ref=base_ref,
                story_key=ctx["story_key"],
                track_id=ctx["track_id"],
                existing_target_branch=ctx.get("target_branch"),
                store=self.store,
                extra_noise=self.cfg.extra_noise_patterns,
                allow_rename=allow_rename,
            )
            self.api.request(
                "PATCH",
                f"/api/v1/tracks/{ctx['track_id']}/git-meta",
                json_body={"target_branch": branch_name},
                is_write=True,
            )
            return ctx["role"], ctx["track_id"], ctx["run_id"], res

        return self._execute_audited("git_prepare_branch", _run)

    def git_review_snapshot(
        self,
        *,
        run_token: str,
        repos: list[str] | None = None,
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
                if repos:
                    unauthorized = [r for r in repos if allowed_repos and r not in allowed_repos]
                    if unauthorized:
                        raise BridgeError(
                            "REPO_FORBIDDEN",
                            f"测试分析无权访问未授权仓库: {unauthorized}（本 Track 授权仓库: {allowed_repos}）。",
                        )
            targets = repos or allowed_repos
            res = build_review_snapshot(
                repos=targets,
                code_roots=self.cfg.code_roots,
                extra_noise=self.cfg.extra_noise_patterns,
            )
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
        if run_token and run_token.strip():
            ctx = self._verify_worker_token(run_token, tool_name)
            inspected = self.api.request("GET", f"/api/v1/tracks/{ctx['track_id']}")
            return ctx["role"], ctx["track_id"], ctx["run_id"], gate_data, inspected

        if not track_id:
            raise BridgeError("INVALID_ARGUMENTS", f"总指挥直接触发 {tool_name} 时必须传入 track_id。")
        inspected = self.api.request("GET", f"/api/v1/tracks/{track_id}")
        return "orchestrator", track_id, None, gate_data, inspected

    def git_commit_push(
        self,
        *,
        gate_id: str,
        commit_message: str,
        run_token: str | None = None,
        track_id: str | None = None,
        push_remote: bool = True,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            role, t_id, r_id, gate_data, inspected = self._resolve_gate_authorized_context(
                tool_name="git_commit_push",
                gate_id=gate_id,
                expected_gate_types={"git_authorize"},
                run_token=run_token,
                track_id=track_id,
            )
            tr = inspected["track"]
            gate_sha = ((gate_data.get("payload") or {}).get("code_tree_sha")) if isinstance(gate_data.get("payload"), dict) else None
            approved_sha = gate_sha if isinstance(gate_sha, dict) and gate_sha else (tr["code_tree_sha"] or {})
            res = commit_and_push_repos(
                change_repos=tr["change_repos"],
                code_roots=self.cfg.code_roots,
                expected_branch=tr["target_branch"] or "",
                approved_code_tree_sha=approved_sha,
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
        description_md: str,
        target_base_branch: str = "main",
        run_token: str | None = None,
        track_id: str | None = None,
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            role, t_id, r_id, _, inspected = self._resolve_gate_authorized_context(
                tool_name="git_create_mr",
                gate_id=gate_id,
                expected_gate_types={"git_authorize"},
                run_token=run_token,
                track_id=track_id,
            )
            tr = inspected["track"]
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
                    description_md=description_md,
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
            return ctx["role"], ctx["track_id"], ctx["run_id"], res

        return self._execute_audited("requirement_fetch", _run)

    def artifact_commit(
        self,
        *,
        run_token: str,
        files: list[dict[str, Any]],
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
                    tr_info = self.api.request("GET", f"/api/v1/tracks/{ctx['track_id']}", timeout=3.0)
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
            manifest_entries: list[str] = []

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
                dest.parent.mkdir(parents=True, exist_ok=True)

                if "content" in f_item and f_item["content"] is not None:
                    dest.write_text(str(f_item["content"]), encoding="utf-8")
                elif not dest.is_file():
                    raise BridgeError("ARTIFACT_NOT_FOUND", f"本地工作区未找到待提交文件: {dest}，也可直接在 content 字段传入正文。")

                text_body = dest.read_text(encoding="utf-8")
                sha = hashlib.sha256(text_body.encode("utf-8")).hexdigest()
                manifest_entries.append(f"{rel}:{sha}")
                entry = {"rel_path": rel, "kind": kind, "sha256": sha, "content_text": text_body}
                if is_shared_req:
                    shared_uploads.append(entry)
                else:
                    track_uploads.append(entry)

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
                    committed_list.extend(up_res["committed"])
                except BridgeError as exc:
                    if exc.code == "OFFLINE_OR_TIMEOUT":
                        self.store.enqueue_outbox(ctx["story_id"], payload)
                        sync_status = "queued_outbox"
                        committed_list.extend({"rel_path": b["rel_path"], "sha256": b["sha256"], "version": 0} for b in batch)
                    else:
                        raise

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

    def test_plan_save(
        self,
        *,
        run_token: str,
        plan: dict[str, Any],
    ) -> dict[str, Any]:
        def _run() -> tuple[str, str | None, str | None, dict[str, Any]]:
            ctx = self._verify_worker_token(run_token, "test_plan_save")
            ws_dir = self.store.ensure_workspace_dir(
                Path(self.cfg.workspace_root), ctx["story_key"], ctx["track_key"]
            )
            out_dir = ws_dir / "tracks" / ctx["track_key"] / "03-test" / ctx["execution_id"]
            res = save_test_plan(plan, out_dir)
            res["rel_path"] = f"tracks/{ctx['track_key']}/03-test/{ctx['execution_id']}/test-plan.json"
            return ctx["role"], ctx["track_id"], ctx["run_id"], res

        return self._execute_audited("test_plan_save", _run)

    def test_report_render(
        self,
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

            # Inspect authoritative Track scope & current local code_tree_sha before rendering
            inspected = self.api.request("GET", f"/api/v1/tracks/{ctx['track_id']}")
            active_run = inspected.get("active_run") or {}
            loaded_codes = list(active_run.get("loaded_rule_codes") or [])
            change_repos = list(ctx.get("change_repos") or [])

            code_tree_sha: dict[str, Any] = {}
            if change_repos and self.cfg.code_roots:
                snap = build_review_snapshot(
                    repos=change_repos,
                    code_roots=self.cfg.code_roots,
                    extra_noise=self.cfg.extra_noise_patterns,
                )
                code_tree_sha = snap["code_tree_sha"]
            elif isinstance(inspected.get("track", {}).get("code_tree_sha"), dict):
                code_tree_sha = dict(inspected["track"]["code_tree_sha"])

            dec_depth = str(((inspected.get("test_analysis") or {}).get("depth")) or "full")
            if dec_depth not in ("full", "light"):
                dec_depth = "full"

            rendered = render_test_analysis_report(
                result=result,
                output_dir=out_dir,
                story_key=ctx["story_key"],
                track_key=ctx["track_key"],
                execution_id=exec_id,
                depth=dec_depth,
                code_tree_sha=code_tree_sha,
                code_roots=self.cfg.code_roots,
                allowed_repos=change_repos,
                required_rule_codes=loaded_codes,
            )
            # Attach canonical rel_paths for artifact_commit
            prefix = f"tracks/{ctx['track_key']}/03-test/{exec_id}"
            rendered["rel_paths"] = {
                name: f"{prefix}/{name}" for name in rendered["files"]
            }
            rendered["code_tree_sha"] = code_tree_sha
            return ctx["role"], ctx["track_id"], ctx["run_id"], rendered

        return self._execute_audited("test_report_render", _run)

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
    if rt._cfg_from_disk and not rt._foreground_v1:
        rt.wake_watcher.resume_persisted_watches()
        rt.wake_watcher.resume_persisted_receipt_watches(rt.task_record)
    mcp = MCPServer("spechub")
    default_engine = "opencode1" if rt._foreground_v1 else "opencode2"

    def _wrap(res: dict[str, Any]) -> str:
        return json.dumps(res, ensure_ascii=False, indent=2)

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
            )
        )

    @mcp.tool()
    def task_inspect(
        track_id: str | None = None,
        story_key: str | None = None,
        run_token: str | None = None,
        sync_artifacts: bool = False,
    ) -> str:
        """Inspect authoritative Story/Track state, active run, local receipt status, and pending confirmation gates."""
        return _wrap(
            rt.task_inspect(
                track_id=track_id,
                story_key=story_key,
                run_token=run_token,
                sync_artifacts=sync_artifacts,
            )
        )

    @mcp.tool()
    def task_dispatch(
        track_id: str,
        role: Literal["requirement", "design", "development", "code-review", "test-analysis", "delivery"],
        expected_version: int,
        engine: Literal["opencode1", "opencode2", "codex"] = default_engine,
        engine_session_id: str | None = None,
        orchestrator_session_id: str | None = None,
        scope: dict[str, Any] | None = None,
    ) -> str:
        """Dispatch a sub-agent role with CAS version check and receive `execution_id`, `run_token`, `workspace_dir`, and `receipt_rel_path`."""
        return _wrap(
            rt.task_dispatch(
                track_id=track_id,
                role=role,
                expected_version=expected_version,
                engine=engine,
                engine_session_id=engine_session_id,
                orchestrator_session_id=orchestrator_session_id,
                scope=scope,
            )
        )

    @mcp.tool()
    def task_record(
        track_id: str,
        run_id: str,
        execution_id: str,
        expected_version: int,
        outcome: Literal["succeeded", "failed", "need_human"],
        result_json: dict[str, Any],
        engine: Literal["opencode1", "opencode2", "codex"] = default_engine,
        engine_session_id: str | None = None,
        duration_ms: int | None = None,
    ) -> str:
        """Record sub-agent structured result (`succeeded` | `failed` | `need_human`), verify compliance & collect token usage."""
        return _wrap(
            rt.task_record(
                track_id=track_id,
                run_id=run_id,
                execution_id=execution_id,
                expected_version=expected_version,
                outcome=outcome,
                result_json=result_json,
                engine=engine,
                engine_session_id=engine_session_id,
                duration_ms=duration_ms,
            )
        )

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
    ) -> str:
        """Submit human confirmation decision (`approve` | `reject` | `tweak` | `defer`) with SHA256 snapshot verification.

        For `confirm_design_scope` (Gate 1):
        - When original requirement facts are accurate and user adds Track scope tailoring / clarifications (e.g. "don't change X, only do Y"),
          MUST use `decision="approve"` with `options={"scope_notes": "...", "change_repos": [...]}` — NEVER `reject` to rewrite shared `req.md`!
        - Only use `decision="reject"` when extraction missed attachments/comments or misread the source requirement.
        """
        return _wrap(
            rt.gate_confirm(
                gate_id=gate_id,
                decision=decision,
                payload_sha256=payload_sha256,
                comment=comment,
                options=options,
            )
        )

    @mcp.tool()
    def gate_wait(gate_id: str, timeout_s: int = 90) -> str:
        """Long-poll (<=120s) waiting for human confirmation from Web board or terminal."""
        return _wrap(rt.gate_wait(gate_id=gate_id, timeout_s=timeout_s))

    # C. Spec Compliance & Knowledge (3)
    @mcp.tool()
    def spec_get_rules(
        run_token: str,
        changed_files: list[str] | None = None,
        extra_tags: list[str] | None = None,
    ) -> str:
        """Fetch active scenario spec rules for this run and acknowledge spec admission gate."""
        return _wrap(rt.spec_get_rules(run_token=run_token, changed_files=changed_files, extra_tags=extra_tags))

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
        """Resolve local workspace root and trusted IDEA repository paths with git remote verification."""
        return _wrap(rt.repo_root(track_id=track_id, repo_names=repo_names))

    @mcp.tool()
    def git_prepare_branch(
        run_token: str,
        branch_name: str,
        base_ref: str | None = None,
        ack_spec_bundle_id: str | None = None,
        allow_rename: bool = False,
    ) -> str:
        """Create clean feature branches across `change_repos` and acquire single-machine local directory lock."""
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
    def git_review_snapshot(run_token: str, repos: list[str] | None = None) -> str:
        """Read-only git diff snapshot and cryptographic `code_tree_sha` fingerprint (diff never uploaded to server)."""
        return _wrap(rt.git_review_snapshot(run_token=run_token, repos=repos))

    @mcp.tool()
    def git_commit_push(
        gate_id: str,
        commit_message: str,
        run_token: str | None = None,
        track_id: str | None = None,
        push_remote: bool = True,
    ) -> str:
        """Verify approved `git_authorize` gate & untampered `code_tree_sha`, commit & push repos, and release local locks."""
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
        description_md: str,
        target_base_branch: str = "main",
        run_token: str | None = None,
        track_id: str | None = None,
    ) -> str:
        """Create or reuse GitHub PR / GitLab MR via pluggable GitHostAdapter and attach links to Track."""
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
    ) -> str:
        """Write workspace artifacts (and `tracks/<track_key>/.receipts/<execution_id>.json`), compute manifest SHA256, and sync replica.

        Each item in `files` MUST have `rel_path`, `kind` (e.g. 'requirement_doc' / 'handoff_json'), and `content` (UTF-8 text).
        Returns `written_paths` with canonical `tracks/<track_key>/` prefixes.
        """
        return _wrap(
            rt.artifact_commit(
                run_token=run_token,
                files=[f.model_dump() if isinstance(f, BaseModel) else f for f in files],
                story_title=story_title,
            )
        )

    @mcp.tool()
    def review_report_render(
        run_token: str,
        report_type: Literal["code", "sql"],
        report: dict[str, Any],
    ) -> str:
        """Validate conclusion priority rules and render HTML code/SQL review report (`code-review` role exclusive)."""
        return _wrap(rt.review_report_render(run_token=run_token, report_type=report_type, report=report))

    @mcp.tool()
    def test_plan_save(
        run_token: str,
        plan: dict[str, Any],
    ) -> str:
        """Step-1 of `test-analysis`: validate and persist requirement-first test baseline (`test-plan.json`) before reading code."""
        return _wrap(rt.test_plan_save(run_token=run_token, plan=plan))

    @mcp.tool()
    def test_report_render(
        run_token: str,
        result: dict[str, Any],
    ) -> str:
        """Step-2 of `test-analysis`: strictly verify evidence/baseline/rules and render `test-result.json`, `test-cases.html`, `test-report.html`."""
        return _wrap(rt.test_report_render(run_token=run_token, result=result))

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
