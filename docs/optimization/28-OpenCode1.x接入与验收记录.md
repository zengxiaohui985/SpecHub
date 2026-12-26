# OpenCode 1.x 接入与验收记录

适用于 SpecHub 的 `opencode1` 编译目标。目标版本范围为 `>=1.18.0,<2.0.0`，本轮在 macOS arm64 上验证了 1.18.35 和 1.19.6。原 [03 评估与核查清单](03-OpenCode1.18接入评估与核查清单.md) 保留作为设计依据。

## 1. 使用方法

服务端和 Bridge 都要更新至本次代码。服务端多登记了一个按会话累计的用量来源，不需要改表。已初始化过的用户可复用现有 SpecHub 配置和通办 Pack。首次使用按 [配置与使用指南](../配置与使用指南.md) 配置服务端、身份、工作区和 Pack。

### 1.1 本机已使用 1.x

在 SpecHub 仓库根目录执行。确认第一行显示 1.18.x 或 1.19.x。

```bash
opencode --version
uv run spechub sync --client opencode1
uv run spechub doctor --client opencode1
opencode mcp list
opencode --agent spechub
```

检查 `doctor` 中的 `checks.opencode1.ok` 和服务端健康状态，确认 MCP 列表中 `spechub` 为 connected。同步后新开会话，不执行 `reload`，也不向现有进程发送信号。模型服务需在当前 OpenCode 配置中可用。

### 1.2 本机还要保留 2.x

以下命令适用于 macOS 或 Linux 的独立终端，使用本地 npm 前缀安装固定版本。命令会在用户目录下创建专用目录，不覆盖全局可执行文件。若已有 1.x，可省略安装行，并把 PATH 首项换成实际的 1.x 所在目录。

```bash
export OC1_HOME="$HOME/.local/share/spechub-opencode1"
npm install --prefix "$OC1_HOME/client" opencode-ai@1.19.6
export PATH="$OC1_HOME/client/node_modules/.bin:$PATH"
export XDG_CONFIG_HOME="$OC1_HOME/config"
export XDG_DATA_HOME="$OC1_HOME/data"
export XDG_STATE_HOME="$OC1_HOME/state"
export XDG_CACHE_HOME="$OC1_HOME/cache"
unset OPENCODE_CONFIG OPENCODE_CONFIG_DIR OPENCODE_CONFIG_CONTENT OPENCODE_DB
opencode --version
uv run spechub sync --client opencode1
uv run spechub doctor --client opencode1
opencode mcp list
opencode --agent spechub
```

后续使用时在同一终端环境恢复上述变量，安装和同步按需执行。专用环境需自行配置可用模型，避免复制整个 2.x 配置。关闭此终端即可退出临时环境。测试时使用的是离线缓存的原生二进制，上述 npm 安装示例未在日常用户目录执行。

### 1.3 配置规则

- `--client opencode` 和 `both` 的 OpenCode 部分仍指向 2.x。检测到 PATH 为 1.x 时，阻止生成 2.x 产物。若目标目录含另一主版本的 SpecHub 角色，先改用独立配置目录。
- 1.x 默认输出到 `$XDG_CONFIG_HOME/opencode`，未指定时使用 `~/.config/opencode`。`--opencode-dir` 可用于离线生成，只改变生成位置，不能让已运行的 OpenCode 自动切换配置。
- 自动注册仅合并标准 JSON 的 `mcp.spechub`。首次改写已有文件时同目录备份并原子替换，相同配置重复同步不再重写。遇到 JSONC、无效 JSON、2.x 配置或者同名远端 MCP 时停止自动合并。手工管理可用 `--skip-mcp-register`，在已有 1.x 配置中加入下列项。路径应为能导入 `spechub_bridge` 的虚拟环境 Python 绝对路径。
- 手工 JSONC 模式可用 `opencode mcp list` 验证。专用 doctor 只核对自动注册的标准 JSON，JSONC 模式用普通 `spechub doctor` 检查服务端及工具。不要公开完整 `debug config`，其中可能含凭据。

```json
{
  "mcp": {
    "spechub": {
      "type": "local",
      "command": ["/absolute/path/to/spechub/.venv/bin/python", "-m", "spechub_bridge"],
      "enabled": true,
      "timeout": 180000,
      "environment": {"SPECHUB_CLIENT": "opencode1"}
    }
  }
}
```

环境标识用于切换前台模式、MCP 默认引擎并避免恢复其他客户端的后台监听器。超时单位为毫秒。生成值为 180000，doctor 兼容下限为 150000。

## 2. 实现对应 C1–C7

| 清单 | 实施结果 |
|---|---|
| C1 | [编译器](../../packages/core-content/src/spechub_content/compiler.py) 复用六角色与三层 Profile，按版本生成 `permission`、`bash`、`task`，标量权限按严格程度合并，通配符在前。同步读取 Skill 原生名称，兼容通办 Pack 目录名与元数据不同的情况 |
| C2 | 总指挥实际看不到写入和 Bash 工具，开发者角色可写，执行命令仍需授权。设计角色无法写入或嵌套派发。1.x 子角色额外禁用主控记账、审批、提交和发布工具 |
| C3 | 调用前台 `task(description, prompt, subagent_type, task_id?)`。解析返回的子会话 ID，立即使用该 ID 调用 `task_record`。同角色返工使用 `resume_engine_session_id` 作为 `task_id`，不依赖实验后台模式 |
| C4 | [Bridge](../../packages/bridge/src/spechub_bridge/server.py) 支持 `opencode1`。[用量采集器](../../packages/bridge/src/spechub_bridge/adapters/usage_builtin.py) 只读 1.x 的 session，汇总为空时回退 message。支持 OPENCODE_DB 和 XDG_DATA_HOME。[服务端](../../packages/server/src/spechub_server/api/routes.py) 将 `oc1_session` 纳入累计用量差分 |
| C5 | [命令入口](../../packages/bridge/src/spechub_bridge/cli.py) 和 [配置合并](../../packages/bridge/src/spechub_bridge/opencode1.py) 提供版本、配置和超时检查。采用新开会话方式，未测试 SIGUSR2 |
| C6 | 对业务仓 AGENTS.md 的自动构建、提交惯例声明审批边界。客户端权限只能减少误操作，不能将共享的 MCP 身份当作真人批准证明 |
| C7 | 沿用现有门禁及 CAS 版本协议。1.x 不启动 2.x 自动唤醒和回执后台补录，避免先于 task 返回时抢记账。等待超时后回复“继续”，总指挥先读取最新状态。主控会话自动用量采集未启用 |

子会话用量采集器具备按角色查找最近记录的能力。由于同一角色可能同时服务多条 Track，正式记账只在有明确会话 ID 时采集，缺失则显示 unavailable。恢复中断任务时先核对 active_run 和落盘回执，不可把其他需求的最近会话作为续接对象。

## 3. 验收记录

验证环境为两个独立的 XDG 目录、OpenCode 原生 CLI、stdio MCP、SpecHub FastAPI 和临时 PostgreSQL 17。模型端通过回环地址提供脚本化工具调用和固定用量。审批驳回仅作用于临时测试需求，不涉及真实项目。下表验证运行协议和权限，模型自主规划质量需要另行验证。

| 项目 | 1.18.35 | 1.19.6 |
|---|---|---|
| AC1 角色及 MCP | 6 个角色，单数权限可解析，MCP connected | 同左 |
| AC2 权限 | 主控写文件及命令不可用，开发写入成功，设计写入和嵌套任务不可用 | 同左 |
| AC3 长等待 | `gate_wait(timeout_s=32)` 正常返回 pending | 同左 |
| AC4 需求闭环 | 初始化、派发、写需求及回执、记账进入 SCOPE_CONFIRMING、驳回、同 ID 续接、再次进入 SCOPE_CONFIRMING | 同左 |
| AC5 子会话计量 | 两轮输入各 246、输出各 60，累计 612 | 同左 |
| AC6 兼容性 | 对比改动前后 2.x 六角色和通办 Skills 的生成目录，内容一致 | 共用同一回归结果 |

AC2 额外验证了开发角色调用 `pwd` 触发 `ask`，非交互 CLI 自动拒绝。没有放宽权限来模拟同意。未验证 TUI 人工同意后的命令执行、真实模型自主完成四个确认点、Windows 或 Desktop 客户端。

[新增自动化测试](../../tests/test_opencode1.py) 只需临时目录即可运行。完整回归中的原有 PG 测试会重建测试表，务必指向独立测试库。

```bash
uv run python -m pytest -q tests/test_opencode1.py
```

**最终回归**　2026-12-26，两个版本的 `doctor --client opencode1` 均返回 0。原 16 项回归与新增 12 项测试共 28 项通过。运行时把已有测试模块的 `PG_TEST_URL` 指向临时 PostgreSQL 端口，OpenCode 接入验证另用独立数据库。两个版本在 32 秒等待后都成功收到了 pending，驳回后返回原子会话 ID。读取 SQLite 的累计值为输入 492、输出 120，分别与 PostgreSQL 两轮增量之和相等。临时实例与测试目录已清理，未部署或替换用户的 OpenCode 2.x。
