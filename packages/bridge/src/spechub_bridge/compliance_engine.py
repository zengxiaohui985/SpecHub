"""Spec compliance engine:
1. Gate #1 (Spec Admission): Rejects write/lint actions when `spec_acknowledged == False` and attaches baseline rules inline!
2. Gate #2 (Scenario Slice Injection): Matches changed files & diff regexes against `spec_index.yaml` across active packs.
3. Diff-Hunk Scoped Linter Dispatch: Runs pluggable LinterRulePlugin adapters strictly inside modified/added diff lines.
"""

from __future__ import annotations

import fnmatch
import hashlib
import re
from pathlib import Path
from typing import Any
import yaml

from spechub_content.compiler import merge_three_tier_profile, _deep_merge_profile
from spechub_bridge.adapters.base import LinterRulePlugin, load_external_plugin_dirs
from spechub_bridge.diff_filter import DiffScope, parse_unified_diff_hunks
from spechub_bridge.executors.git_exec import build_review_snapshot, resolve_repo_path
from spechub_bridge.local_store import BridgeError


def _matches(path, pattern):
    return fnmatch.fnmatchcase(path, pattern) or (
        pattern.startswith("**/") and fnmatch.fnmatchcase(path, pattern[3:]))


class PackManager:
    """Loads pluggable Stack / Company Packs (`profile.yaml` + `skills/*/spec_index.yaml` + `linter_rules/*.py`)."""

    def __init__(self, pack_paths: list[str], personal=None, projects=None) -> None:
        self.personal = personal
        self.projects = projects or {}
        self.pack_dirs = [Path(p).expanduser().resolve() for p in pack_paths if p.strip()]
        self._loaded_plugins = False

    def ensure_linter_plugins_loaded(self) -> None:
        if self._loaded_plugins:
            return
        rule_dirs = [d / "linter_rules" for d in self.pack_dirs if (d / "linter_rules").is_dir()]
        load_external_plugin_dirs(rule_dirs)
        self._loaded_plugins = True

    def bind(self, repos, roots):
        projects = {}
        for name in repos:
            if not name or "/" in name or "\\" in name or name in (".", ".."):
                raise BridgeError("REPO_OUTSIDE_ROOT", "请指定已授权的工程名称。")
            root = resolve_repo_path(name, roots)[0].resolve()
            if not any(root.is_relative_to(Path(p).expanduser().resolve()) for p in roots):
                raise BridgeError("REPO_OUTSIDE_ROOT", "工程目录超出已配置根目录。")
            projects[name] = root
        return PackManager([str(d) for d in self.pack_dirs], self.personal, projects)

    def profiles(self, stack):
        return {name: merge_three_tier_profile(
            stack_profile=stack, pack_paths=[str(d) for d in self.pack_dirs],
            project_dir=root, personal_override=self.personal)
            for name, root in (self.projects or {"@default": None}).items()}

    def load_profile(self, stack_profile: str) -> dict[str, Any]:
        merged = {}
        for prof in self.profiles(stack_profile).values():
            if merged and prof.get("linter") != merged.get("linter"):
                raise BridgeError("PROFILE_CONFLICT", "绑定仓库指定了不同扫描器，请统一配置后再派发。")
            merged = _deep_merge_profile(merged, prof)
        return merged if merged.get("roles") or merged.get("linter") else {}

    def manifest(self, stack, role, agents_dir=""):
        """No source/config text in the persisted manifest. Include complete references in the digest."""
        from spechub_content.case_suite import digest
        from spechub_content.specialists import DUTIES
        profiles = self.profiles(stack)
        profile = self.load_profile(stack)
        cfg = profile.get("roles", {}).get(role)
        if cfg is None:
            raise BridgeError("PROFILE_MISSING", f"缺少 {stack}/{role} 配置，请检查绑定工程和规范包。")
        required = cfg.get("required", [])
        for p in profiles.values():
            if set(p.get("roles", {}).get(role, {}).get("required", [])) & set(cfg.get("deny", [])):
                raise BridgeError("PROFILE_CONFLICT", "必读包与其他工程的禁用包冲突。")
        skills, fingerprints, definitions = {}, {}, {}
        triggered = [n for t in cfg.get("triggers", []) for n in t.get("require", []) if n not in cfg.get("deny", [])]
        for name in dict.fromkeys(required + cfg.get("optional", []) + triggered):
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in (".", ".."):
                raise BridgeError("PACK_INVALID", "规范包名称非法。")
            for d in self.pack_dirs:
                folder = (d / "skills" if (d / "skills").is_dir() else d) / name
                md = folder / "SKILL.md"
                if not md.is_file():
                    continue
                raw = md.read_text(encoding="utf-8")
                header = (yaml.safe_load(raw[4:].split("\n---", 1)[0]) or {}) if raw.startswith("---\n") else {}
                native = header.get("name")
                if not isinstance(native, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", native):
                    raise BridgeError("SKILL_NAME_MISSING", f"{name} 缺少原生 Skill 名称。")
                index = folder / "spec_index.yaml"
                refs = {"SKILL.md"}
                if index.is_file():
                    refs.add("spec_index.yaml")
                    obj = yaml.safe_load(index.read_text(encoding="utf-8")) or {}
                    if not isinstance(obj, dict) or obj.get("pack", name) != name:
                        raise BridgeError("PACK_INVALID", f"{name} 索引与包名不一致。")
                    for group in [{"rules": obj.get("baseline_rules", [])}, *obj.get("triggers", [])]:
                        if group.get("match_diff_regex"):
                            try:
                                re.compile(group["match_diff_regex"])
                            except re.error as exc:
                                raise BridgeError("PACK_INVALID", f"{name} 触发规则格式错误。") from exc
                        refs.update(group.get("inject_files", []))
                        for rule in group.get("rules", []):
                            if rule.get("file"):
                                refs.add(rule["file"])
                            code = rule["rule_code"]
                            identity = digest([rule, group.get("inject_files", [])])
                            if definitions.setdefault(code, identity) != identity:
                                raise BridgeError("RULE_CONFLICT", f"规范 {code} 在多个位置定义不一致。")
                elif name in cfg.get("indexed", []):
                    raise BridgeError("PACK_INDEX_MISSING", f"{name} 缺少必需的规则索引。")
                parts = {}
                for ref in sorted(refs):
                    fp = (folder / ref).resolve()
                    if not fp.is_relative_to(folder.resolve()) or not fp.is_file():
                        raise BridgeError("PACK_REFERENCE_MISSING", f"{name} 缺少规范引用，请重新安装。")
                    parts[ref] = hashlib.sha256(fp.read_bytes()).hexdigest()
                if fingerprints.setdefault(name, digest(parts)) != digest(parts):
                    raise BridgeError("RULE_CONFLICT", f"同名规范包 {name} 内容不一致。")
                if any(n != name and row["native"] == native for n, row in skills.items()):
                    raise BridgeError("SKILL_NAME_CONFLICT", f"{name} 存在重复的原生 Skill 名称。")
                if agents_dir and name in required:
                    installed = Path(agents_dir).expanduser().parent / "skills" / name
                    if any(not (installed / f).is_file() or hashlib.sha256((installed / f).read_bytes()).hexdigest() != sha
                           for f, sha in parts.items()):
                        raise BridgeError("SKILL_OUTDATED", f"请重新同步 {name} 及其索引和引用。")
                skills[name] = dict(native=native, indexed=index.is_file(), required=name in required)
            if name in required and name not in skills:
                raise BridgeError("PACK_MISSING", f"缺少 {role} 必读包 {name}，请安装并同步角色。")
        if agents_dir:
            file = Path(agents_dir).expanduser() / f"spechub-{role}.md"
            body = file.read_text(encoding="utf-8") if file.is_file() else ""
            expected = digest([stack, role, cfg, profile["compile_policy"]])
            if (f"spec-policy:{expected}" not in body or DUTIES[role] not in body or f"Profile: `{stack}`" not in body
                    or any(skills[name]["native"] not in body for name in required)
                    or f"**：`{profile['compile_policy']}`" not in body):
                raise BridgeError("ROLE_OUTDATED", f"请按当前绑定工程重新同步 {role} 角色和规范。")
        return dict(profiles={n: digest(p) for n, p in profiles.items()}, skills=skills,
                    content_sha256=digest([role, 1, DUTIES[role], profiles, fingerprints]))

    def load_spec_indices(self, pack_names: list[str] | None = None) -> list[tuple[Path, dict[str, Any]]]:
        indices: list[tuple[Path, dict[str, Any]]] = []
        for d in self.pack_dirs:
            skills_root = d / "skills"
            search_roots = [skills_root] if skills_root.is_dir() else [d]
            for sr in search_roots:
                for idx_file in sorted(sr.glob("*/spec_index.yaml")):
                    data = yaml.safe_load(idx_file.read_text(encoding="utf-8")) or {}
                    p_name = str(data.get("pack") or idx_file.parent.name)
                    if pack_names and p_name not in pack_names:
                        continue
                    indices.append((idx_file.parent, data))
        return indices

    def select_snapshot(self, stack, role, snapshot, files=(), tags=()):
        """Evaluate a repo's triggers only on its own diff, then union by rule id."""
        from spechub_bridge.executors.test_report_exec import collect_snapshot_local_texts, classify_snapshot_risk_signals
        by_code = {}
        parts = (snapshot or {}).get("snapshots", [])
        groups = [(self, parts)]
        if len(self.projects) > 1:
            groups = [(PackManager([str(d) for d in self.pack_dirs], self.personal, {name: path}),
                       [r for r in parts if r["repo"] == name]) for name, path in self.projects.items()]
        for manager, rows in groups:
            local = {"snapshots": rows}
            paths = list(files or []) + [f for r in rows for f in r.get("changed_files", [])]
            signals = classify_snapshot_risk_signals(local)
            rules = manager.select_rules_for_context(stack_profile=stack, role=role, changed_files=paths,
                diff_text=collect_snapshot_local_texts(local)[0],
                extra_tags=[*(tags or []), *signals.get("risk_tags", [])])
            for rule in rules:
                code = rule["rule_code"]
                if by_code.setdefault(code, rule) != rule:
                    raise BridgeError("RULE_CONFLICT", f"工程间规则 {code} 正文不一致。")
        return list(by_code.values())

    def select_rules_for_context(
        self,
        *,
        stack_profile: str,
        role: str,
        changed_files: list[str] | None = None,
        diff_text: str = "",
        extra_tags: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        prof = self.load_profile(stack_profile)
        role_cfg = (prof.get("roles") or {}).get(role) or {}
        required_packs: list[str] = list(role_cfg.get("required") or [])
        optional_packs: list[str] = list(role_cfg.get("optional") or [])
        denied_packs: set[str] = set(role_cfg.get("deny") or [])

        files = [f.replace("\\", "/") for f in (changed_files or [])]
        # Dynamic file triggers in profile.yaml (e.g. `**/*.sql` -> require `database-standards`)
        for trig in role_cfg.get("triggers") or []:
            patterns = trig.get("when_files") or []
            if any(_matches(f, pat) for f in files for pat in patterns):
                for p in trig.get("require") or []:
                    if p not in required_packs:
                        required_packs.append(p)

        active_packs = [p for p in dict.fromkeys([*required_packs, *optional_packs]) if p not in denied_packs]
        # Never accidentally load rules from unrelated stack packs when profile/role has no configured packs
        if not prof or (not active_packs and role_cfg):
            return []
        if not active_packs:
            return []
        indices = self.load_spec_indices(active_packs)
        if self.projects:
            for name in set(required_packs) - denied_packs:
                if not any(((d / "skills" if (d / "skills").is_dir() else d) / name / "SKILL.md").is_file()
                           for d in self.pack_dirs):
                    raise BridgeError("PACK_MISSING", f"缺少本轮触发的必读包 {name}。")

        selected: list[dict[str, Any]] = []
        seen_codes: set[str] = set()
        tag_set = set(extra_tags or [])

        for pack_dir, idx_data in indices:
            p_name = str(idx_data.get("pack") or pack_dir.name)
            if p_name in denied_packs:
                continue

            # 1. Baseline rules (always injected for required packs)
            if not active_packs or p_name in required_packs:
                for br in idx_data.get("baseline_rules") or []:
                    code = str(br.get("rule_code") or "")
                    if code and code not in seen_codes:
                        seen_codes.add(code)
                        selected.append(self._enrich_rule(pack_dir, p_name, br))

            # 2. Scenario-triggered rules (by changed file glob, diff regex, or extra_tags)
            for trig in idx_data.get("triggers") or []:
                matched = False
                for pat in trig.get("match_files") or []:
                    if any(_matches(f, pat) for f in files):
                        matched = True
                        break
                if not matched and diff_text and trig.get("match_diff_regex"):
                    if re.search(str(trig["match_diff_regex"]), diff_text):
                        matched = True
                if not matched and tag_set and set(trig.get("tags") or []) & tag_set:
                    matched = True

                if matched:
                    snippet = self._read_snippet(pack_dir, trig.get("inject_files") or [])
                    for r_item in trig.get("rules") or []:
                        code = str(r_item.get("rule_code") or "")
                        if code and code not in seen_codes:
                            seen_codes.add(code)
                            enriched = self._enrich_rule(pack_dir, p_name, r_item)
                            if snippet and not enriched.get("reference_excerpt"):
                                enriched["reference_excerpt"] = snippet
                            selected.append(enriched)

        return selected

    def _enrich_rule(self, pack_dir: Path, pack_name: str, rule_dict: dict[str, Any]) -> dict[str, Any]:
        excerpt = ""
        if rel_f := rule_dict.get("file"):
            excerpt = self._read_snippet(pack_dir, [str(rel_f)], max_chars=900)
        return {
            "pack_name": pack_name,
            "rule_code": rule_dict["rule_code"],
            "severity": rule_dict.get("severity", "major"),
            "title": rule_dict.get("title") or rule_dict.get("summary") or rule_dict["rule_code"],
            "summary": rule_dict.get("summary") or rule_dict.get("title") or "",
            "reference_excerpt": excerpt,
        }

    def _read_snippet(self, pack_dir: Path, rel_files: list[str], max_chars: int = 1200) -> str:
        chunks = []
        for rf in rel_files:
            fp = (pack_dir / rf).resolve()
            if fp.is_relative_to(pack_dir) and fp.is_file():
                txt = fp.read_text(encoding="utf-8", errors="replace").strip()
                chunks.append(f"[{rf}]\n{txt[:max_chars]}")
        return "\n\n".join(chunks)

    def run_diff_scoped_linters(
        self,
        *,
        stack_profile: str,
        repos: list[str],
        code_roots: list[str],
        run_context: dict[str, Any],
        extra_sql_dir: Path | None = None,
        extra_noise: list[str] | None = None,
    ) -> tuple[str, list[dict[str, Any]], list[str], dict[str, Any]]:
        self.ensure_linter_plugins_loaded()
        prof = self.load_profile(stack_profile)
        adapter_name = str(prof.get("linter") or "")
        if not adapter_name:
            return (
                "none",
                [],
                [],
                {
                    "scan_status": "unconfigured",
                    "scanned_repos": list(repos),
                    "scanned_files": [],
                    "scanned_hunks": 0,
                    "scanned_added_lines": 0,
                    "scanned_design_sql": False,
                    "code_tree_sha": None,
                    "skipped_reason": "当前 stack_profile 未配置 linter 插件",
                },
            )
        if adapter_name not in LinterRulePlugin.registered_names():
            return (
                adapter_name,
                [],
                [],
                {
                    "scan_status": "plugin_missing",
                    "scanned_repos": list(repos),
                    "scanned_files": [],
                    "scanned_hunks": 0,
                    "scanned_added_lines": 0,
                    "scanned_design_sql": False,
                    "code_tree_sha": None,
                    "skipped_reason": f"未注册 linter 插件: {adapter_name}",
                },
            )

        linter: LinterRulePlugin = LinterRulePlugin.create(adapter_name)
        all_findings: list[dict[str, Any]] = []
        all_changed_files: list[str] = []
        combined_diff = ""
        snap = None
        scanned_hunks = 0
        scanned_added_lines = 0
        code_tree_sha: dict[str, Any] | None = None

        if repos:
            snap = build_review_snapshot(repos=repos, git_bases=run_context.get("git_bases"), code_roots=code_roots, extra_noise=extra_noise)
            target = run_context.get("target_branch")
            if target and any(row["branch"] != target for row in snap["snapshots"]):
                raise BridgeError("BRANCH_MISMATCH", "当前仓库分支与任务不符，禁止覆盖扫描结果。")
            code_tree_sha = snap["code_tree_sha"]
            for repo_snap in snap["snapshots"]:
                r_name = repo_snap["repo"]
                r_path, _ = resolve_repo_path(r_name, code_roots)
                diff_scope = parse_unified_diff_hunks(repo_snap["diff_text"], repo_snap["untracked_files"])
                scanned_hunks += diff_scope.hunk_count
                scanned_added_lines += sum(len(lines) for lines in diff_scope.added_lines_by_file.values())
                combined_diff += "\n" + repo_snap["diff_text"]
                all_changed_files.extend(f"{r_name}/{cf}" for cf in repo_snap["changed_files"])

                raw_list = linter.scan_repo(
                    repo_dir=r_path,
                    diff_scope=diff_scope,
                    context={**run_context, "repo_name": r_name, "full_diff_text": repo_snap["diff_text"]},
                )
                for f in raw_list:
                    # Double guarantee: drop any finding outside DiffScope!
                    if not diff_scope.includes(f["file_path"], f.get("line_no")):
                        continue
                    fp = _compute_finding_fp(
                        run_context["track_id"],
                        f["pack_name"],
                        f["rule_code"],
                        f"{r_name}/{f['file_path']}",
                        f.get("anchor") or str(f.get("line_no") or 0),
                    )
                    all_findings.append({**f, "file_path": f"{r_name}/{f['file_path']}", "finding_fingerprint": fp})

        # Also support scanning standalone design `.sql` files in `02-design/`
        scanned_design_sql = False
        if extra_sql_dir and extra_sql_dir.is_dir():
            sql_files = [p.name for p in sorted(extra_sql_dir.glob("*.sql"))]
            if sql_files:
                scanned_design_sql = True
                sql_scope = DiffScope(added_lines_by_file={fn: set() for fn in sql_files}, new_files=set(sql_files))
                all_changed_files.extend(f"02-design/{fn}" for fn in sql_files)
                for f in linter.scan_repo(repo_dir=extra_sql_dir, diff_scope=sql_scope, context={**run_context, "design_sql_only": True}):
                    fp = _compute_finding_fp(
                        run_context["track_id"],
                        f["pack_name"],
                        f["rule_code"],
                        f"02-design/{f['file_path']}",
                        f.get("anchor") or str(f.get("line_no") or 0),
                    )
                    all_findings.append({**f, "file_path": f"02-design/{f['file_path']}", "finding_fingerprint": fp})

        if self.projects:
            design_files = [f for f in all_changed_files if f.startswith("02-design/")]
            applicable = self.select_snapshot(stack_profile, run_context.get("role", "development"), snap, design_files)
        else:
            applicable = self.select_rules_for_context(stack_profile=stack_profile,
                role=run_context.get("role", "development"), changed_files=all_changed_files, diff_text=combined_diff)
        triggered = [r["rule_code"] for r in applicable]
        # Deduplicate by fingerprint
        dedup = {item["finding_fingerprint"]: item for item in all_findings}
        cleaned = [{k: v for k, v in val.items() if k != "anchor"} for val in dedup.values()]
        scan_meta: dict[str, Any] = {
            "scan_status": "ok",
            "scanned_repos": list(repos),
            "scanned_files": list(dict.fromkeys(all_changed_files)),
            "scanned_hunks": scanned_hunks,
            "scanned_added_lines": scanned_added_lines,
            "scanned_design_sql": scanned_design_sql,
            "code_tree_sha": code_tree_sha,
            "skipped_reason": None if all_changed_files else "当前目标仓库无有效变更文件或设计 SQL",
        }
        return adapter_name, cleaned, triggered, scan_meta


def enforce_spec_admission_gate(
    *,
    run_ctx: dict[str, Any],
    ack_spec_bundle_id: str | None,
    pack_mgr: PackManager,
    ack_callback: Any,
) -> None:
    """Gate #1: If sub-agent hasn't loaded required specs yet, block execution and attach baseline rules right inside the error!"""
    if run_ctx.get("spec_acknowledged"):
        return
    expected_bundle = run_ctx.get("spec_bundle_id") or ""
    if (run_ctx.get("specialist") or {}).get("rules"):
        raise BridgeError("SPEC_NOT_LOADED", "请先调用本轮 spec_get_rules，不能用包名摘要代替正文。", retryable=True)
    if ack_spec_bundle_id and ack_spec_bundle_id == expected_bundle:
        rules = pack_mgr.select_rules_for_context(
            stack_profile=run_ctx.get("stack_profile", "java-backend"),
            role=run_ctx["role"],
        )
        ack_callback(run_ctx["run_id"], expected_bundle, [r["rule_code"] for r in rules])
        run_ctx["spec_acknowledged"] = True
        return

    rules = pack_mgr.select_rules_for_context(
        stack_profile=run_ctx.get("stack_profile", "java-backend"),
        role=run_ctx["role"],
    )
    raise BridgeError(
        "SPEC_NOT_LOADED",
        f"规范准入拦截：本任务要求先加载 {run_ctx['role']} 必读规范 (bundle: {expected_bundle})。"
        f"本次操作尚未执行；下方 attached_rules 已直接为你附上必读规范切片，请阅读后带上 ack_spec_bundle_id='{expected_bundle}' 重试原操作。",
        details={"expected_spec_bundle_id": expected_bundle},
        attached_rules=rules,
        retryable=True,
    )


def _compute_finding_fp(track_id: str, pack_name: str, rule_code: str, file_path: str, anchor: str) -> str:
    raw = f"{track_id}|{pack_name}|{rule_code}|{file_path}|{anchor}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
