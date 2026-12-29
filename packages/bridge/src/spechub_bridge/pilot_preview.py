"""Generate a local, read-only comparison. No MCP registration or model requests."""
from __future__ import annotations

import tempfile
from pathlib import Path

from spechub_bridge.compliance_engine import PackManager
from spechub_bridge.config import LocalBridgeConfig
from spechub_bridge.local_store import BridgeError
from spechub_content.compiler import UNIVERSAL_ROLE_META, compile_opencode_target
from spechub_content.specialists import METHODS


def _body(path):
    return path.read_text(encoding="utf-8").split("\n---\n", 1)[-1]


def preview(cfg: LocalBridgeConfig, *, version=1, stack=None, project=None, installed=None):
    stack = stack or cfg.default_stack_profile
    projects = {project.name: project} if project else {}
    manager = PackManager(cfg.pack_paths, cfg.role_skills_override, projects)
    lines = ["# SpecHub 七角色试点预览", "",
             f"OpenCode {version}.x · {stack} · 临时目录生成，未安装或派发任务。",
             "", "正文统计不含 YAML 权限头。方法清单供人工查看，派发时只选择本轮适用的一项。",
             "“已安装”列只比较本机角色正文与必读包，不代表已经传递给模型。",
             "", "| 角色 | 新版字符 | 本机字符 | 已安装 | 基础规则数 |",
             "|---|---:|---:|---|---:|"]
    sections = []
    with tempfile.TemporaryDirectory(prefix="spechub-preview-") as tmp:
        target = Path(tmp)
        compile_opencode_target(target_opencode_dir=target, version=version, stack_profile=stack,
            pack_paths=cfg.pack_paths, project_dir=project, personal_override=cfg.role_skills_override,
            development_auto=cfg.development_auto)
        for role, meta in UNIVERSAL_ROLE_META.items():
            name = meta["agent_name"] + ".md"
            body = _body(target / "agents" / name)
            old_size, status, count = "—", "未检查", "—"
            sections.extend(["", f"## {role}", ""])
            if role != "orchestrator":
                manifest = manager.manifest(stack, role, target / "agents")
                required = [v["native"] for v in manifest["skills"].values() if v["required"]]
                rules = manager.select_rules_for_context(stack_profile=stack, role=role)
                count = len(rules)
                sections += ["必读原生名称为 " + ("、".join(required) or "无"), "",
                             "基础规则为 " + ("、".join(r["rule_code"] for r in rules) or "无"), ""]
                sections.extend(f"- `{k}` {v}" for k, v in METHODS.items() if k.startswith(role + "."))
            if installed:
                old = installed / "agents" / name
                status = "缺失"
                if old.is_file():
                    prior = _body(old)
                    old_size = len(prior)
                    status = "一致" if prior == body else "正文不同"
                    if role != "orchestrator":
                        try:
                            manager.manifest(stack, role, installed / "agents")
                        except BridgeError as exc:
                            status = exc.code
            lines.append(f"| {role} | {len(body)} | {old_size} | {status} | {count} |")
            sections.extend(["", "~~~~text", body.strip(), "~~~~"])
    return "\n".join(lines + sections) + "\n"
