"""Verify V2 completion against the approved gate, never against caller-supplied policy."""
import re

from spechub_content.delivery import execution_binding
from spechub_server.services.state_machine import DomainError


def _object_id(value):
    return isinstance(value, str) and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value)


def verify(track, gate, receipt):
    payload = gate.payload
    plan = payload["delivery_plan"]
    if not receipt:
        raise DomainError("DELIVERY_RECEIPT_MISSING", "缺少本轮授权的逐仓执行回执。", status_code=409)
    local = plan.get("commit_only", False)
    repos = set(track.change_repos or [])
    if (receipt.get("binding") != execution_binding(gate.id, payload)
            or payload["target_branch"] != track.target_branch
            or payload["code_tree_sha"] != track.code_tree_sha
            or repos != set(plan["repos"]) or receipt.get("commit_only") is not local):
        raise DomainError("DELIVERY_STALE", "回执与本轮授权、代码快照或提交方式不一致。", status_code=409)
    rows = receipt.get("repos") or []
    if len(rows) != len(repos):
        raise DomainError("DELIVERY_INCOMPLETE", "回执仓库数量与授权不符。", status_code=409)
    push = not local
    for row in rows:
        name = row.get("repo")
        if (not isinstance(name, str) or name not in repos or row.get("branch") != track.target_branch
                or not _object_id(row.get("commit_sha")) or not _object_id(row.get("tree_sha"))):
            raise DomainError("DELIVERY_INCOMPLETE", "请逐仓核对仓库、分支、提交和文件树编号。", status_code=409)
        repos.remove(name)
        if row.get("push_required") is not push or row.get("pushed") is not push:
            raise DomainError("DELIVERY_INCOMPLETE", "逐仓推送结果与本轮授权不一致。", status_code=409)


def completion(track, gate, request):
    receipt = gate.payload.get("_delivery_receipt")
    verify(track, gate, receipt)
    if ("execution_receipt" in request and request["execution_receipt"] != receipt
            or "commit_only" in request and request["commit_only"] is not receipt["commit_only"]):
        raise DomainError("DELIVERY_STALE", "完成操作不能改写已登记的执行记录或推送范围。", status_code=409)
    return receipt
