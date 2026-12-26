# SpecHub

Spec-Driven Multi-Client Collaborative AI Engineering Platform (`OpenCode 1.18+ / 2.x` / `Codex` / extensible MCP clients).

> 📖 **新手配置与使用说明**：哪些账号/Token 必填、各自干什么用、如何获取与日常启动命令，请直接查看 **[docs/配置与使用指南.md](docs/配置与使用指南.md)**。

## Packages

- `packages/server` (`spechub-server`): FastAPI + PostgreSQL 11-table state machine, 4 confirmation gates, long-polling, spec governance, metrics & embedded Web portal (`/board`, `/admin`).
- `packages/bridge` (`spechub-bridge`): Local stdio MCP Server (23 unified tools), 5 pluggable SPI adapter registries (`requirement` / `api_platform` / `linter` / `git_host` / `usage`), Diff-Hunk compliance engine, local directory locks & `spechub` CLI.
- `packages/core-content` (`spechub-content`): Stack-agnostic 6 universal Agent role templates & 3-tier `profile.yaml` client compiler.

## Quick Start

OpenCode 1.18 / 1.19 用户请用 `uv run spechub sync --client opencode1`，详见 [1.x 隔离配置与验收记录](docs/optimization/28-OpenCode1.x接入与验收记录.md)。下方默认命令面向 2.x。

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
