# SpecHub

Spec-Driven Multi-Client Collaborative AI Engineering Platform (`OpenCode 1.18+ / 2.x` / `Codex` / extensible MCP clients).

> 📖 **新手配置与使用说明**：哪些账号/Token 必填、各自干什么用、如何获取与日常启动命令，请直接查看 **[docs/配置与使用指南.md](docs/配置与使用指南.md)**。

[V2 六角色协作与交付流程](docs/V2架构.md) · [Windows 客户端更新](scripts/windows/README.md)

升级 V2 时请先更新服务端，再退出 OpenCode 1.x，运行安装目录下的 `client\update.cmd`。看到 `SpecHub updated. Restart OpenCode 1.x.` 后重新启动 OpenCode，使用新会话发起需求。Windows 更新包的 `release.json` 中，`source` 对应构建时的 `main` 提交。

## Packages

- `packages/server` (`spechub-server`): FastAPI + PostgreSQL 11-table state machine, 4 confirmation gates, long-polling, spec governance, metrics & embedded Web portal (`/board`, `/admin`).
- `packages/bridge` (`spechub-bridge`): Local stdio MCP Server (27 unified tools), 5 pluggable SPI adapter registries (`requirement` / `api_platform` / `linter` / `git_host` / `usage`), Diff-Hunk compliance engine, local directory locks & `spechub` CLI.
- `packages/core-content` (`spechub-content`): Stack-agnostic 7 universal Agent role templates & 3-tier `profile.yaml` client compiler.

## Windows 客户端更新

已有 OpenCode 1.x 客户端可用 [Git 一键更新](scripts/windows/README.md)，保留原配置与本地规范包。

## Quick Start

OpenCode 1.18 / 1.19 用户请用 `uv run spechub sync --client opencode1`，详见 [1.x 隔离配置与验收记录](docs/optimization/28-OpenCode1.x接入与验收记录.md)。保留现有 2.x 环境时，可先运行 [1.x 隔离流程验证](docs/optimization/48-OpenCode1.x排查与隔离验证.md)。下方默认命令面向 2.x。

```bash
# 1. Start local server & Web board (http://127.0.0.1:8765/board)
uv run spechub-server

# 2. Configure local paths & adapters (~/.spechub/config.json, chmod 0600)
uv run spechub init --server-url http://127.0.0.1:8765 --code-root ~/IdeaProjects --pack ../tongban-java-pack

# 3. Compile & mount to OpenCode 2.x (or --client codex / both)
uv run spechub sync --client opencode

# 4. Run 30-second health check
uv run spechub doctor
```
