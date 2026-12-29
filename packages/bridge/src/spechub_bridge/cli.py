"""`spechub` CLI: `init`, `sync`, `doctor`, and `test-adapter`."""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from spechub_bridge import opencode1
from spechub_bridge.adapters.base import (
    ApiPlatformAdapter,
    GitHostAdapter,
    LinterRulePlugin,
    RequirementSourceAdapter,
    UsageCollectorAdapter,
)
from spechub_bridge.config import (
    AdapterConfig,
    LocalBridgeConfig,
    config_file_path,
    load_local_config,
    save_local_config,
    set_development_auto,
)
from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from spechub_bridge.executors.git_exec import resolve_repo_path
from spechub_bridge.opencode_wake import BRIDGE_CODE_VERSION
from spechub_bridge.remote_client import ServerApiClient
from spechub_bridge.repo_locks import reconcile, release_confirmed
from spechub_bridge.server import SpecHubBridgeRuntime, create_mcp_server
from spechub_content.compiler import compile_codex_target, compile_opencode_target


def cmd_init(args: argparse.Namespace) -> int:
    cfg = load_local_config()
    if args.server_url:
        cfg.server_url = args.server_url.strip()
    if args.key is not None:
        cfg.personal_key = args.key.strip()
    if args.workspace_root:
        cfg.workspace_root = str(Path(args.workspace_root).expanduser().resolve())
    if args.code_root:
        merged = list(dict.fromkeys([*cfg.code_roots, *(str(Path(p).expanduser().resolve()) for p in args.code_root)]))
        cfg.code_roots = merged
    if args.knowledge_root:
        cfg.knowledge_root = str(Path(args.knowledge_root).expanduser().resolve())
    if args.pack:
        merged_packs = list(dict.fromkeys([*cfg.pack_paths, *(str(Path(p).expanduser().resolve()) for p in args.pack)]))
        cfg.pack_paths = merged_packs
    if args.stack_profile:
        cfg.default_stack_profile = args.stack_profile
    if args.api_adapter:
        cfg.api_platform = AdapterConfig(adapter=args.api_adapter, options=cfg.api_platform.options)
    if args.git_adapter:
        cfg.git_host = AdapterConfig(adapter=args.git_adapter, options=cfg.git_host.options)

    saved_path = save_local_config(cfg)
    print(f"✅ SpecHub 本地配置已保存 (权限 0600): {saved_path}")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    cfg = load_local_config()
    auto = getattr(args, "development_auto", None)
    if auto is not None and args.client == "codex":
        raise SystemExit("开发命令预授权仅支持 OpenCode。")
    stack_prof = args.stack_profile or cfg.default_stack_profile
    proj_dir = Path(args.project_dir).expanduser().resolve() if args.project_dir else None
    results: list[dict[str, Any]] = []

    if args.client in ("opencode1", "opencode", "both"):
        v1 = args.client == "opencode1"
        oc_dir = opencode1.config_dir(args.opencode_dir) if v1 else (
            Path(args.opencode_dir).expanduser().resolve() if args.opencode_dir else Path.home() / ".config" / "opencode"
        )
        version = None if v1 and args.opencode_dir else opencode1.detect_version()
        if not v1 and version and version.startswith("1."):
            print("检测到 OpenCode 1.x，请改用 --client opencode1 并使用独立配置目录。", file=sys.stderr)
            return 2
        conflicting_key = "permissions" if v1 else "permission"
        if any(f"\n{conflicting_key}:" in f.read_text(encoding="utf-8").split("\n---", 1)[0]
               for f in (oc_dir / "agents").glob("spechub*.md")):
            print("检测到另一主版本的 SpecHub 角色，拒绝覆盖。请使用独立配置目录。", file=sys.stderr)
            return 2
        registration = {}
        if v1:
            if not args.opencode_dir and not opencode1.supported(version):
                print("默认目录需要 PATH 中的 OpenCode >=1.18 且 <2。离线生成请指定 --opencode-dir。", file=sys.stderr)
                return 2
            if not args.skip_mcp_register:
                try:
                    registration = opencode1.register(oc_dir)
                except (ValueError, OSError) as exc:
                    print(f"OpenCode 1.x 注册失败 {exc}", file=sys.stderr)
                    return 2
        res_oc = compile_opencode_target(
            target_opencode_dir=oc_dir,
            config_path=config_file_path(),
            version=1 if v1 else 2,
            development_auto=cfg.development_auto if auto is None else auto,
            stack_profile=stack_prof,
            pack_paths=cfg.pack_paths,
            project_dir=proj_dir,
            personal_override=cfg.role_skills_override,
        )
        if v1:
            res_oc.update(registration, restart="请从相同环境新开 OpenCode 1.x 会话以加载配置")
        if auto is not None and not args.opencode_dir:
            set_development_auto(auto)
        res_oc["development_auto"] = cfg.development_auto if auto is None else auto
        results.append(res_oc)

        if not v1 and not args.skip_mcp_register and shutil.which("opencode"):
            # Mount via official `opencode mcp add --global` CLI & reload config
            add_cmd = [
                "opencode",
                "mcp",
                "add",
                "--global",
                "spechub",
                "--",
                sys.executable,
                "-m",
                "spechub_bridge",
            ]
            proc = subprocess.run(add_cmd, capture_output=True, text=True, check=False)
            res_oc["mcp_registered"] = proc.returncode == 0
            if proc.returncode != 0:
                res_oc["mcp_register_note"] = (proc.stderr or proc.stdout).strip()
            subprocess.run(["opencode", "reload"], capture_output=True, check=False)

    if args.client in ("codex", "both"):
        cx_dir = Path(args.codex_dir).expanduser().resolve() if args.codex_dir else (Path.home() / ".codex")
        res_cx = compile_codex_target(
            target_codex_dir=cx_dir,
            stack_profile=stack_prof,
            pack_paths=cfg.pack_paths,
            project_dir=proj_dir,
            personal_override=cfg.role_skills_override,
        )
        results.append(res_cx)

    print(json.dumps({"ok": True, "synced": results}, ensure_ascii=False, indent=2))
    return 0


def cmd_pilot(args: argparse.Namespace) -> int:
    """Activate only exact single-repo matches, after checking installed skills."""
    from spechub_bridge.config import SpecialistPilot, set_specialist_pilots
    from spechub_bridge.compliance_engine import PackManager

    cfg = load_local_config()
    repo = args.repo.strip()
    stack = cfg.default_stack_profile
    if not repo or repo in (".", "..") or any(ch in repo for ch in ("*", "/", "\\", ":")):
        print("请指定单个仓库目录名。", file=sys.stderr)
        return 2
    roles = ["design", "development", "code-review", "test-analysis", "delivery"]
    pilot = SpecialistPilot(stack_profile=stack, repos=[repo], roles=roles,
                            agents_dir=str(opencode1.config_dir(None) / "agents"))
    pilots = list(cfg.specialist_pilots)
    if any(p != pilot and p.stack_profile == stack and ("*" in p.repos or repo in p.repos) for p in pilots):
        print("已有自定义试点覆盖该仓库，已保留配置。", file=sys.stderr)
        return 2
    if args.disable:
        pilots = [p for p in pilots if p != pilot]
    else:
        try:
            resolve_repo_path(repo, cfg.code_roots)
            manager = PackManager(cfg.pack_paths, cfg.role_skills_override).bind([repo], cfg.code_roots)
            for role in roles:
                manager.manifest(stack, role, pilot.agents_dir)
        except (BridgeError, ValueError, OSError) as exc:
            print(f"试点预检失败，未写入配置。{exc}", file=sys.stderr)
            return 2
        if pilot not in pilots:
            pilots.append(pilot)
    if pilots != cfg.specialist_pilots:
        set_specialist_pilots(pilots)
    print(json.dumps(dict(repo=repo, enabled=not args.disable, roles=roles), ensure_ascii=False))
    return 0


def cmd_pilot_preview(args: argparse.Namespace) -> int:
    from spechub_bridge.pilot_preview import preview
    from yaml import YAMLError

    try:
        project = Path(args.project_dir).expanduser().resolve(strict=True) if args.project_dir else None
        if project and not project.is_dir():
            raise ValueError("project-dir")
        report = preview(load_local_config(), version=1 if args.client == "opencode1" else 2,
                         stack=args.stack_profile, project=project,
                         installed=Path(args.compare_dir).expanduser() if args.compare_dir else None)
        if args.output:
            with Path(args.output).expanduser().open("x", encoding="utf-8") as out:
                out.write(report)
        else:
            print(report, end="")
    except BridgeError as exc:
        print(f"{exc.code} {exc.message}", file=sys.stderr)
        return 2
    except FileExistsError:
        print("目标已存在，请使用新的预览文件名。", file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, KeyError, YAMLError) as exc:
        print(f"预览失败（{type(exc).__name__}），请核对工程、规范包和输出路径。", file=sys.stderr)
        return 2
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    cfg = load_local_config()
    rt = SpecHubBridgeRuntime(cfg)
    rt.pack_mgr.ensure_linter_plugins_loaded()
    mcp = create_mcp_server(rt)

    tools = asyncio.run(mcp.list_tools())
    tool_names = sorted(t.name for t in tools)

    checks: dict[str, Any] = {
        "config_path": str(config_file_path()),
        "bridge_code_version": BRIDGE_CODE_VERSION,
        "specialist_pilots": [dict(stack=p.stack_profile, repos=p.repos, roles=p.roles,
                                    methods=p.methods, rules=p.rules, preflight=p.preflight)
                              for p in cfg.specialist_pilots],
        "mcp_tool_count": len(tool_names),
        "mcp_tools_expected_27": len(tool_names) == 27,
        "registered_spi_plugins": {
            "requirement_sources": RequirementSourceAdapter.registered_names(),
            "api_platforms": ApiPlatformAdapter.registered_names(),
            "linters": LinterRulePlugin.registered_names(),
            "git_hosts": GitHostAdapter.registered_names(),
            "usage_collectors": UsageCollectorAdapter.registered_names(),
        },
        "pack_paths": [
            {"path": p, "exists": Path(p).expanduser().exists()} for p in cfg.pack_paths
        ],
        "knowledge_root": {
            "path": cfg.knowledge_root,
            "exists": bool(cfg.knowledge_root and Path(cfg.knowledge_root).expanduser().is_dir()),
        },
    }

    # Check server connectivity
    try:
        health = rt.api.request("GET", "/api/v1/health", timeout=5.0, flush_outbox=False)
        me = rt.api.request("GET", "/api/v1/me", timeout=5.0, flush_outbox=False)
        checks["server"] = {"reachable": True, "url": cfg.server_url, "health": health, "user": me}
    except Exception as exc:  # noqa: BLE001
        checks["server"] = {"reachable": False, "url": cfg.server_url, "error": str(exc)}

    ok = checks["mcp_tools_expected_27"] and checks["server"]["reachable"]
    if getattr(args, "repo", None):
        try:
            path, _ = resolve_repo_path(args.repo, cfg.code_roots)
            checks["repo"] = {"name": args.repo, "path": str(path)}
        except BridgeError as exc:
            checks["repo"] = {"name": args.repo, "error": exc.code, "message": exc.message, **exc.details}
            ok = False
    if args.client == "opencode1":
        checks["opencode1"] = opencode1.diagnose(opencode1.config_dir(args.opencode_dir), opencode1.detect_version())
        ok = ok and checks["opencode1"]["ok"]
    print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def cmd_test_adapter(args: argparse.Namespace) -> int:
    cfg = load_local_config()
    rt = SpecHubBridgeRuntime(cfg)
    rt.pack_mgr.ensure_linter_plugins_loaded()
    opts = json.loads(args.options_json) if args.options_json else {}

    cat_map = {
        "requirement": RequirementSourceAdapter,
        "api_platform": ApiPlatformAdapter,
        "linter": LinterRulePlugin,
        "git_host": GitHostAdapter,
        "usage": UsageCollectorAdapter,
    }
    base_cls = cat_map[args.category]
    instance = base_cls.create(args.name, **opts)
    methods = [m for m in dir(instance) if not m.startswith("_") and callable(getattr(instance, m))]
    print(
        json.dumps(
            {
                "ok": True,
                "category": args.category,
                "adapter_name": args.name,
                "class": instance.__class__.__name__,
                "public_methods": methods,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_locks(args: argparse.Namespace) -> int:
    cfg = load_local_config()
    store = LocalBridgeStore(cfg.local_db_path)
    api = ServerApiClient(cfg, store)
    if not args.release and args.stash:
        print("--stash 须与 --release TRACK_ID 一起使用。", file=sys.stderr)
        return 2
    check = reconcile(store, api, release=False, track_ids={args.release} if args.release else None)
    print(json.dumps({"server": api.base_url, "owners": check}, ensure_ascii=False, indent=2))
    if not args.release:
        return 0
    if not check:
        print("本机没有该任务持有的锁。", file=sys.stderr)
        return 1
    item = check[0]
    if item["state"] not in ("missing", "verify_writer_stopped", "deferred", "completed", "cancelled"):
        print("无法核实、仍在执行或未结束的任务不能人工解锁。", file=sys.stderr)
        return 1
    if not sys.stdin.isatty():
        print("必须在交互式终端由开发者确认。", file=sys.stderr)
        return 1
    print("请核实服务地址、原任务、分支和全部工作目录，确认旧执行已停止。", file=sys.stderr)
    if args.stash:
        print("将暂存该任务全部仓库的改动，包含未跟踪文件。请保留输出的 stash 提交号。", file=sys.stderr)
    phrase = ("STASH " if args.stash else "RELEASE ") + item["story_key"]
    try:
        if input(f"确认请输入 {phrase} ，其他输入退出 ").strip() != phrase:
            return 1
        count = release_confirmed(store, api, item, stash=args.stash,
                                  notify=lambda msg: print(msg, file=sys.stderr, flush=True))
    except (BridgeError, EOFError, KeyboardInterrupt) as exc:
        print(str(exc) or "已取消", file=sys.stderr)
        return 1
    print(f"已释放 {count} 个本机目录锁。")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="spechub", description="SpecHub CLI (init / sync / doctor / locks / test-adapter)")
    sub = parser.add_subparsers(dest="subcmd", required=True)

    locks = sub.add_parser("locks", help="核实本机工程锁，默认仅读取")
    locks.add_argument("--release", metavar="TRACK_ID", help="人工核实后释放指定 Track 的本机锁")
    locks.add_argument("--stash", action="store_true", help="仅暂缓提交时，先按仓库执行 git stash push -u")
    locks.set_defaults(func=cmd_locks)

    p_init = sub.add_parser("init", help="Initialize or update ~/.spechub/config.json (0600)")
    p_init.add_argument("--server-url")
    p_init.add_argument("--key")
    p_init.add_argument("--workspace-root")
    p_init.add_argument("--code-root", action="append")
    p_init.add_argument("--knowledge-root")
    p_init.add_argument("--pack", action="append")
    p_init.add_argument("--stack-profile")
    p_init.add_argument("--api-adapter", choices=["apifox", "yapi"])
    p_init.add_argument("--git-adapter", choices=["github", "gitlab"])
    p_init.set_defaults(func=cmd_init)

    p_sync = sub.add_parser("sync", help="Compile 3-tier Profile & mount agents/skills/MCP to OpenCode 1.x/2.x or Codex")
    p_sync.add_argument("--client", choices=["opencode", "opencode1", "codex", "both"], default="opencode")
    p_sync.add_argument("--stack-profile")
    p_sync.add_argument("--project-dir")
    p_sync.add_argument("--opencode-dir")
    p_sync.add_argument("--codex-dir")
    p_sync.add_argument("--skip-mcp-register", action="store_true")
    p_sync.add_argument("--development-auto", action=argparse.BooleanOptionalAction, default=None,
                        help="预授权 OpenCode 开发角色的常规命令和本地构建。默认目录同步时记住设置。")
    p_sync.set_defaults(func=cmd_sync)

    setup = sub.add_parser("pilot", help="按单个仓库启用或关闭 OpenCode 1.x 专业化试点")
    setup.add_argument("--repo", required=True)
    setup.add_argument("--disable", action="store_true")
    setup.set_defaults(func=cmd_pilot)

    pilot = sub.add_parser("pilot-preview", help="在临时目录核验新版角色，可只读比较已安装目录")
    pilot.add_argument("--client", choices=["opencode1", "opencode"], default="opencode1")
    pilot.add_argument("--stack-profile")
    pilot.add_argument("--project-dir")
    pilot.add_argument("--compare-dir", help="现有 OpenCode 配置目录，只读")
    pilot.add_argument("--output", help="新建 Markdown 文件，默认输出到终端")
    pilot.set_defaults(func=cmd_pilot_preview)

    p_doc = sub.add_parser("doctor", help="Run 30-second health check across Server, PG, 27 MCP tools & SPI plugins")
    p_doc.add_argument("--client", choices=["opencode1"])
    p_doc.add_argument("--opencode-dir")
    p_doc.add_argument("--repo", help="Check local repository discovery by directory name without switching branches")
    p_doc.set_defaults(func=cmd_doctor)

    p_test = sub.add_parser("test-adapter", help="Verify custom SPI adapter registration and interface")
    p_test.add_argument("--category", choices=["requirement", "api_platform", "linter", "git_host", "usage"], required=True)
    p_test.add_argument("--name", required=True)
    p_test.add_argument("--options-json")
    p_test.set_defaults(func=cmd_test_adapter)

    args = parser.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
