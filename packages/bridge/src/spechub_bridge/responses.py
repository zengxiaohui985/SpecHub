"""MCP projections. Internal runtime callers continue to receive complete results."""
from typing import Literal

Level = Literal["summary", "detail", "full"]


def pick(obj, fields):
    return {k: obj[k] for k in fields.split() if k in obj} if isinstance(obj, dict) else None


def inspection(data, level):
    if "tracks" in data:
        return {**data, "tracks": [inspection(t, level) for t in data["tracks"]]}
    out = dict(data)
    if level == "full":
        return out
    if out.get("last_completed_run"):
        out["last_completed_run"] = pick(out["last_completed_run"], "role status execution_id outcome summary questions finished_at")
    if level == "detail":
        return out
    out["story"] = pick(data.get("story"), "story_id story_key title status req_status api_contract_version")
    out["track"] = pick(data.get("track"), "track_id track_key track_type current_stage status version blocked_reason "
                        "consecutive_fail_count contract_drift_pending change_repos target_branch")
    out["pending_gate"] = pick(data.get("pending_gate"), "gate_id gate_type summary payload_sha256 choices")
    out["latest_gate"] = pick(data.get("latest_gate"), "gate_id gate_type decision status comment confirmed_options")
    out["test_analysis"] = pick(data.get("test_analysis"), "status depth conclusion progress counts last_error is_stale questions")
    active = data.get("active_run")
    if active:
        out["active_run"] = pick(active, "run_id execution_id role engine engine_session_id spec_acknowledged receipt_status local_receipt_ready "
                                 "local_receipt_outcome local_receipt_error handoff_status handoff_rel_path handoff_warning")
        if active.get("handoff_status") == "inline":
            out["active_run"]["handoff"] = active.get("handoff")
        if (out.get("next_action") or {}).get("type") == "wait_run":
            state = (active.get("receipt_status") or {}).get("state")
            if active.get("local_receipt_error") or state in ("record_failed", "invalid"):
                out["next_action"] = {"type": "check_receipt"}
            elif active.get("local_receipt_ready"):
                out["next_action"] = {"type": "record", "outcome": active["local_receipt_outcome"]}
    return out


def project(res, tool, level):
    if not res.get("ok") or level == "full":
        return res
    data = dict(res["data"])
    if tool == "task_inspect":
        data = inspection(data, level)
    elif tool == "artifact_commit":
        data["file_count"] = len(data.pop("committed", []))
    elif tool == "review_report_render":
        data.pop("report_path", None)
    elif tool == "gate_confirm":
        payload = data.pop("payload", {}) or {}
        data["confirmed_options"] = payload.get("confirmed_options") or {}
    elif tool == "task_dispatch" and level == "summary":
        data["scope"] = pick(data.get("scope"), "mode depth resume_plan suite_version selected_case_ids")
    elif tool == "task_record" and level == "summary":
        data.pop("usage_recorded", None)
        if data.get("test_analysis_decision"):
            data["test_analysis_decision"] = pick(data["test_analysis_decision"], "depth reason skip_code design_delta")
    elif tool == "test_plan_save" and level == "summary":
        data.pop("path", None)
    return {**res, "data": data}
