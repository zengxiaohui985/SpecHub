# SpecHub 接入 OpenCode 1.x（≥1.18, <2.0）评估与核查清单

> **写给谁**：负责核实与修改代码的实现 Agent。本文档自包含，结论基于 OpenCode 官方源码 tag **`v1.18.35`** 与 **`v1.19.6`**（1.x 系列最终版为 `v1.19.6`，1.18 最高补丁为 `v1.18.35`，其后直接跨入 2.0）逐文件核对得出，**不基于 1.1 或 2.x 经验推测**。
> **版本范围约定**：用户明确要求接入 **OpenCode `>=1.18` 且 `<2.0`**（主要是 `1.18.x` 与 `1.19.x`）。经源码核对，`v1.18.35` 与 `v1.19.6` 在本文涉及的关键文件（`task.ts`、`subagent-permissions.ts`、`agent.ts`、`mcp.ts`、`session/sql.ts`）上**完全一致**。
> **对比基准**：SpecHub 现有编译器针对本机 `opencode v2.6.7`（OpenCode 2.x）。
> **作者边界**：本清单由审计 Agent 编写，仅提供证据、改造规格与验收标准；业务代码修改由实现 Agent 执行。修改前请先重读最新代码（隔壁实现 Agent 正在推进 V1–V5 整改，函数行号可能漂移）。

---

## 0. 结论速览：比接 Codex 容易得多，但不能直接复用 2.x 产物

- **完全不用改的部分**：`spechub-server`（状态机、4 门禁、CAS、鉴权）、Bridge 的 23 个 MCP 工具实现、规范 Diff-Hunk 引擎、本地 Git 执行器、产物/回执落盘机制——全部与 OpenCode 版本无关，**1.18/1.19 可原样复用**。
- **比 Codex 简单的原因**：1.18/1.19 与 2.x 有相同的工具体系（`bash`/`skill`/`question` 工具存在）、相同的 SQLite 存储与 MCP stdio 模式，且 `agents/*.md` 目录与 `skills/` 目录都被原生识别。
- **仍需专门适配的 5 个点**：
  1. **frontmatter 权限字段不兼容**（1.x 用 `permission` 单数对象；若把 2.x 的 `permissions` 复数数组写进配置文件会直接抛错，写进 `.md` 则权限被静默丢弃）。
  2. **子代理工具叫 `task`，不叫 `subagent`**，入参是 `subagent_type` + `task_id`（不是 `agent` + `sessionID`），返回 XML 标签是 `<task>`（不是 `<background-result>`），且后台模式需实验环境变量。
  3. **MCP 默认超时远小于 `gate_wait` 的 90 秒**（源码运行时默认 30s，Schema 注释写 5s），且 1.x 配置结构为顶层 `mcp.<name>`（`enabled` 字段）而非 `mcp.servers`（`disabled` 字段）。
  4. **CLI 差异**：1.x `mcp add` 不带 `--global` 参数（非交互式本身即写全局配置），且**没有 `opencode reload` 子命令**（TUI 热重载靠 `SIGUSR2` 信号）。
  5. **用量采集表名与 `engine` 枚举**：1.x 汇总表是 `session`（非 `session_v2`）；当前 MCP 工具 `engine` 参数被 `Literal["opencode2", "codex"]` 限制，会拒绝 `"opencode1"`。

---

## 1. 已核实的源码级事实（实现 Agent 可直接信赖的证据）

### 1.1 权限配置：必须用 V1 `permission`，不能用 V2 `permissions`

- **配置文件层面**（`packages/opencode/src/config/v2-compat.ts` `lower()`，约 95–114 行）：
  只要 `opencode.json` 顶层或 `agent`/`agents`/`mode` 映射里出现 `permissions` 键，**直接抛 `InvalidError`**，错误原文：
  `V2 permissions are not supported by OpenCode V1. Use V1 "permission" rules or run opencode2.`
- **Markdown Agent frontmatter 层面**（`packages/opencode/src/config/agent.ts` → `packages/core/src/v1/config/agent.ts`）：
  - 扫描目录：`{agent,agents}/**/*.md`（所以 `~/.config/opencode/agents/spechub*.md` 能被找到，目录无需改）。
  - 解析 Schema 是 `ConfigAgentV1.Info`（V1 Schema）。其 `normalize` 把不在 `KNOWN_KEYS` 里的字段（含 `permissions`）塞进 `options` 字段，`permission` 字段保持 `{}` 空对象！
  - **后果**：如果把现在 2.x 编译器产出的 `.md` 直接放到 1.18/1.19 下，6 个 Agent **能加载，但权限全部为空 `{}`（不设防）**，只保留 Prompt 里的口头禁令。
- **V1 `permission` 的合法格式**（`packages/core/src/v1/config/permission.ts`）：
  ```yaml
  permission:
    read: allow
    edit: deny
    bash:
      "*": ask
    task: deny
    skill:
      "*": allow
    question: allow            # 注意：question / todowrite 仅接受字符串动作（"allow"/"deny"/"ask"），不支持嵌套 map
    external_directory: allow
  ```
  - 支持的键：`read`, `edit`, `glob`, `grep`, `list`, `bash`, `task`, `external_directory`, `todowrite`(字符串), `question`(字符串), `webfetch`(字符串), `websearch`(字符串), `lsp`, `doom_loop`(字符串), `skill`。
  - 从 2.x 三元组 `{action, resource, effect}` 转换规则：
    - `shell` → `bash`；`subagent` → `task`。
    - `question` / `todowrite` → 直接合并为单个动作字符串（`deny` 优先，其次 `ask`，最后 `allow`），不能生成 `question: {"*": "allow"}`。
    - 其余键按 `{resource: effect}` 聚合成 map（`resource == "*"` 的条目在组内建议最后写或写外层以保 V1 优先级语义；V1 按 `propertyOrder: "original"` 保留键顺序，**后写的规则优先级更高**——参考 `permission.ts` 注释 `user key order is preserved for permission precedence`！因此 `{"*": "allow"}` 兜底必须放在前面，具体精细规则如 `"git push *": "ask"` 放后面）。

### 1.2 子代理权限在 1.18/1.19 是真实执行的（早期 1.x 的权限绕过问题已不存在）

- 源码：`packages/opencode/src/tool/task.ts`（约 139–168 行）创建子会话时写入 `permission` 列表，并在 `session/prompt.ts:346` 通过 `Permission.merge(taskAgent.permission, session.permission ?? [])` 合并执行。
- `packages/opencode/src/agent/subagent-permissions.ts`（`deriveSubagentSessionPermission`）逻辑：
  - 继承父会话 `permission` 中所有 `action == "deny"` 的规则以及 `external_directory` 规则（**注意：父代理的 `deny` 会传给所有子代理！**）。
  - 若子角色自身没有显式允许 `task`，默认给子会话追加 **`task: deny`**（同时默认拒绝 `todowrite`）——即 1.18/1.19 原生防止子代理再嵌套 spawn 子代理。
- `task.ts`（约 111–116 行）还有全局深度限制：`depth >= (cfg.subagent_depth ?? 1)` 直接报错 `Subagent depth limit reached (1)`——默认深度就是 1。
- **重要推论与坑**：因为**父代理的 `deny` 会继承给子代理**，总指挥 `orchestrator` 的 `bash`（或 `shell`）和 `edit` 如果用宽泛的 `deny` 规则，**必须验证子角色 `development` 的 `edit: allow` / `bash: ask` 能否覆盖父会话的 `deny`**！看 `merge` 顺序与 V1 评估规则（后写覆盖先写 / deny 优先）需实测确认——否则可能出现总指挥禁了 bash，导致子代理 development 也无法运行 git 或构建命令的情况。（`deriveSubagentSessionPermission` 把父 deny 放数组前面，`sessions.create` 存的是 `session.permission`，而 `prompt.ts:346` 是 `merge(taskAgent.permission, session.permission)` 先 agent 后 session——**session 的父 deny 可能排在 agent 规则后面而覆盖子角色的 allow！这是 1.x 最需要实测的第一风险点！**）

### 1.3 子代理工具：`task`（非 `subagent`），参数与标签均不同

源码：`packages/opencode/src/tool/task.ts`（`v1.18.35` 与 `v1.19.6` 完全一致）：
- 工具名：`task`（全局源码中无名为 `"subagent"` 的内置工具 id）。
- 入参 Schema（`Parameters`）：
  - `description` (string, 必填)
  - `prompt` (string, 必填)
  - `subagent_type` (string, 必填，目标 agent 名，如 `"spechub-development"`)
  - `task_id` (string, 可选——**续接会话用此参数**，传入上一轮返回的子任务 session id 即可在原会话继续)
  - `command` (string, 可选)
  - `background` (boolean, 可选)
- **默认是前台同步执行**（不传 `background` 或 `background=false`），同步等待子代理跑完并返回：
  `<task id="<child_session_id>" state="completed"><summary>...</summary><task_result>子代理最终文本</task_result></task>`（出错时标签为 `<task_error>`）。
- **后台模式（`background: true`）限制**：
  - 必须同时设置环境变量 **`OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS=true`**，否则直接抛错 `Background subagents require OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS=true`。
  - 后台完成时通过 `injectBackgroundResult` 注入父会话的 XML 标签是 **`<task id="..." state="completed">`**（不是 2.x Prompt 里写的 `<background-result>`）。

### 1.4 MCP 配置与超时（1.18/1.19）

- **V1 原生配置格式**（`packages/core/src/v1/config/mcp.ts`）：
  ```json
  {
    "mcp": {
      "spechub": {
        "type": "local",
        "command": ["/abs/path/to/python", "-m", "spechub_bridge"],
        "enabled": true,
        "timeout": 180000
      }
    }
  }
  ```
  - 启用字段是 **`enabled` (boolean)**（不是 V2 的 `disabled`）。
  - `timeout` 是 **整数毫秒**（`PositiveInt`），且是单个数字（不是 V2 的 `{startup, request}` 对象）。
  - 虽然 `v2-compat.ts` 的 `normalizeMcp` 对部分 V2 `mcp.servers` 做了降级兼容，但对 `timeout` 对象的键判断存在不一致（`core` 里是 `startup/request`，compat 判断 `startup/catalog/execution`），**建议直接写纯 V1 扁平格式最稳**。
- **默认超时太小**：
  - 运行时源码 `packages/opencode/src/mcp/index.ts:38`：`const DEFAULT_TIMEOUT = 30_000`（30 秒）。
  - 但 `ConfigMCPV1` 的 Schema description 写的是 `"Defaults to 5000 (5 seconds)"`。
  - 无论实际生效是 5s 还是 30s，都**撑不住 `gate_wait`（默认 90 秒）和 `git_commit_push`（git push 自身超时 60 秒）**，必须显式设 `timeout: 180000`（或至少 150000+）。

### 1.5 CLI 命令差异（`packages/opencode/src/cli/cmd/mcp.ts` 与 `tui.ts`）

- **`mcp add` 不支持 `--global` 选项**：
  - `McpAddCommand` 的 yargs builder 只声明了位置参数 `[name]` 和选项 `--url`、`--env`、`--header`，**没有 `--global`**。
  - 非交互分支：`if (args.name)` 且传了 `-- <command>` 时，直接写 `resolveConfigPath(Global.Path.config, true)`——**本身就已经写全局配置了，不需要 `--global`**！
  - `cli.py` 现在传的 `["opencode", "mcp", "add", "--global", "spechub", "--", ...]` 在 1.x 下 `--global` 属于未知参数，可能干扰 yargs 位置参数解析，应去掉（或直接幂等合并写 `~/.config/opencode/opencode.json` 的 `mcp` 字段，方便同时写入 `timeout: 180000` 和 `enabled: true`——注意 `mcp add` CLI 本身不会帮你写 `timeout`，生成默认条目后再改文件更稳）。
- **没有 `opencode reload` 子命令**：
  - 全局搜索 `cli/cmd` 无 `reload` 命令；TUI 热加载在 `packages/opencode/src/cli/cmd/tui.ts:255` 通过 **`process.on("SIGUSR2", reload)`** 监听 `SIGUSR2` 信号实现（另有 TUI 内 `client.call("reload")`）。
  - 因此 `subprocess.run(["opencode", "reload"])` 在 1.x 会静默失败（当前代码忽略返回码），已打开的 TUI 不会自动加载新 Agent 和新 MCP。需要提示用户重启 TUI（或由安装脚本向运行中的 1.x TUI 进程发 `SIGUSR2` 实测验证是否连 MCP 一起热挂载）。

### 1.6 Skill 与数据库 Token 用量

- **Skill 完整支持**：`packages/core/src/skill.ts` 扫描 `{*.md, **/SKILL.md}`，`skill` 工具存在（`packages/opencode/src/tool/skill.ts`），`permission` 中有 `skill` 规则键（用于 `deny` 过滤）。`skills/` 目录同步逻辑可直接复用。
- **数据库表结构**（`packages/core/src/session/sql.ts`）：
  - 1.18/1.19 的会话表叫 **`session`**（不是 `session_v2`），已直接带有汇总列：`tokens_input`、`tokens_output`、`tokens_reasoning`、`tokens_cache_read`、`tokens_cache_write`、`cost`、`agent`、`model`（JSON：`{id, providerID, variant}`）。
  - 消息表为 `message`（列 `session_id`、`data` JSON）。
  - `debug paths` 命令存在（`cli/cmd/debug/index.ts:80`）。
  - **现有 `OpenCode2UsageCollector` 在 1.18/1.19 上的表现**：查不到 `session_v2` → 若未传 `engine_session_id` 直接返回 `_unavailable()`（第 126 行早退，没有走按 role 查最新会话的逻辑）→ 若传了 `engine_session_id` 走 `message` 表 `data` JSON 逐条累加兜底（可能可用，但不如直接查 `session` 表汇总列准确干净）。

---

## 2. 实现 Agent 改造清单（C1–C7）

- [ ] **C1. 新增 `compile_opencode1_target`（或给 `compile_opencode_target` 加显式 `version` 参数）并转换权限为 V1 `permission`**
  - 目录沿用 `agents/*.md` 与 `skills/`。
  - 将每个角色的 `base_permissions` 三元组转换为 1.x `permission` 对象：`shell`→`bash`、`subagent`→`task`，`question`/`todowrite` 压成单字符串，其余按 `resource: effect` 输出（注意键顺序保证精确规则覆盖 `*` 兜底）。
  - 绝不向 1.x 的 `.md` frontmatter 输出 `permissions`（复数），绝不向 `opencode.json` 的 `agent`/`agents` 输出 `permissions`（会触发 `InvalidError` 导致整个配置加载失败）。

- [ ] **C2. 实测验证“父会话 deny 不压死子角色 allow”（重点安全验证）**
  - 根据 1.2 节源码线索，父代理（`orchestrator`）的 `deny` 规则会被 `deriveSubagentSessionPermission` 放进子会话 `session.permission`，并在 `prompt.ts` 里与 `agent.permission` 合并。
  - **必须实测**：当总指挥配置 `bash: deny`、`edit: deny` 时，派发出的 `spechub-development`（配置了 `edit: allow`、`bash: ask`）能否真正成功执行文件编辑与 git/构建命令？
  - 若发现父 `bash: deny` 压过子角色，解决方向（实现 Agent 验证后选）：给总指挥改用精细资源拒绝（如 `bash: {"*": "deny"}` 改为不依赖继承的方式，或在 Prompt 中仅允许总指挥禁 `task` 以外的特定 bash 命令），或确认 V1 `Permission.evaluate` 优先级规则后调整顺序/结构。结论必须写进回填区。

- [ ] **C3. 编写 OpenCode 1.x 专属编排与子角色 Prompt（不要改 2.x Prompt）**
  - 总指挥派发子角色用 **`task`** 工具：`subagent_type="spechub-<role>"`、`description`、`prompt`（首行带 `run_token`、`execution_id`、工作区目录）。
  - **明确推荐前台同步模式（默认不传 `background`）**：1.x `task` 前台会阻塞至子角色结束并直接返回 `<task id="..." state="completed"><task_result>...`，总指挥在同一轮内拿到结果立刻 `task_record`（返回的 `<task id="...">` 中的 `id` 就是子会话 session id）。这样彻底避开后台实验开关与异步唤醒标签差异，比 2.x 编排还稳。
  - 若坚持后台并行多 Track，需同时：① 配置 Bridge/MCP 启动环境或指导用户设置 `OPENCODE_EXPERIMENTAL_BACKGROUND_SUBAGENTS=true`；② 在 Prompt 里将唤醒标签改为 `<task ... state="completed">`，并实测 1.18/1.19 后台通知注入的稳定性。**建议首版只支持前台同步模式。**
  - **续接/返工**：同角色返工（`reject` 重设、开发返工、`need_human` 后澄清）时，用 `task` 的 **`task_id`** 参数传入上一轮 `<task id="...">` 返回的 ID（也就是 `resume_engine_session_id` 的值），而不是 OpenCode 2.x 的 `sessionID` 参数。注意确认服务端 `dispatch_role` 返回的 `resume_engine_session_id` 在 1.x 下能正确映射到 `task_id`。
  - 角色 `engine` 参数统一传 `engine="opencode1"`（若实现上决定复用 `"opencode2"` 名字也可以，但需保证与 Codex/2.x 的续接查找不串，建议独立标识 `"opencode1"`）。

- [ ] **C4. 放宽 MCP `engine` 枚举并新增/扩展 1.x 用量采集器**
  - `packages/bridge/src/spechub_bridge/server.py` 中 `task_dispatch`、`task_record` 的 MCP 包装函数签名里目前是 `engine: Literal["opencode2", "codex"]`——**必须加上 `"opencode1"` 或放宽为 `str`**（runtime 内部 `if engine == "opencode2": collector.collect(..., role=active_role)` 也要对应适配 `opencode1`）。
  - 在 `UsageCollectorAdapter` 中新增 `OpenCode1UsageCollector`（`name = "opencode1"`）：
    - 优先直接查 `session` 表的 `tokens_input, tokens_output, tokens_reasoning, tokens_cache_read, tokens_cache_write, cost, agent, model`（`model` 是 JSON 文本或对象，含 `id`/`providerID`），按 `engine_session_id` 精确查，未传时按 `agent = 'spechub-<role>' ORDER BY time_updated DESC LIMIT 1` 兜底。
    - 保留 `message` 表 `data` JSON 聚合作为兜底（若 `session` 汇总列在该小版本未回填）。
    - 保留只读 SQLite 打开方式（`mode=ro`）与异常隔离（失败不影响 `task_record` 主流程）。

- [ ] **C5. CLI `sync --client opencode1` 与 `doctor` 适配**
  - `cli.py` 增加 `--client opencode1` 选项（保留 `--client opencode` 默认指向 2.x，避免破坏现有 2.x 用户）。
  - 全局配置目录默认 `~/.config/opencode`（支持 `--opencode-dir` 覆盖用于测试隔离）。
  - 挂载 MCP 推荐直接幂等合并写入 `opencode.json` 的 `mcp.spechub`（纯 V1 格式，含 `type: "local"`、`command: [sys.executable, "-m", "spechub_bridge"]`、`enabled: true`、`timeout: 180000`），**不要只调 `opencode mcp add`**（因为它不带 `timeout` 参数，写进去的条目仍是默认 30s/5s 超时，会导致 `gate_wait` 超时）。
  - 若仍调 CLI，1.x 命令为 `opencode mcp add spechub -- <python> -m spechub_bridge`（去掉 `--global`），随后仍需编辑配置文件补上 `timeout`。
  - **删除 1.x 分支里的 `opencode reload` 调用**；改为提示用户重启 OpenCode 会话（或实测验证向 1.x TUI 进程发送 `SIGUSR2` 是否能热加载新 MCP 和新 agent 文件，把实测结论写入文档）。
  - 修改任何现有 `opencode.json` 前做备份并保留原有键；当 `opencode --version` 返回主版本 `<2` 且用户执行 `--client opencode`（2.x 编译目标）时给出明显警告，提示改用 `--client opencode1`。
  - `doctor` 增加当前 PATH 上 `opencode` 版本号检测、目标 `opencode.json` 中 `mcp.spechub` 存在性与 `timeout >= 150000` 检查。

- [ ] **C6. `AGENTS.md` 规则优先级与权限兜底说明**
  - 在 1.x 角色 Prompt 中加入与 Codex 类似的纪律优先声明：本角色流程纪律优先于目标业务仓库 `AGENTS.md` 中的直接提交/自动构建等一般性惯例。
  - 文档中如实写明 1.x 下权限模型的边界：子角色 `permission` 已由 1.18/1.19 原生执行，但“总指挥不传 `run_token` 自批门禁”属于 MCP 客户端共享身份层面的通用风险（即 `01-核心设计缺陷与优化方案.md` 中的 V1 问题），仍需服务端整改兜底，不能以为在 1.x 上就没这个问题。

- [ ] **C7. 与 `docs/optimization/01-...` P0 整改的兼容性核对**
  - 实现 Agent 正在修 V1/V2/V4（如 `run_token` 强制、Gate 票据核销等）。1.x 适配 Prompt 中关于门禁审批（`gate_confirm`、`question` 工具）和交付完成的指引，必须与最新服务端接口参数保持一致（尤其是 V1 修复后如果主控工具强校验真人身份或 `personal_key`，1.x 总指挥 Prompt 也要同步使用新参数）。

---

## 3. 端到端验收标准（必须在隔离环境实测通过）

> 测试使用本机独立安装的 OpenCode 1.19.6（不要覆盖用户 `/opt/homebrew/bin/opencode` v2.6.7，可在 `/tmp` 用 npm/bun 安装隔离二进制并加入测试 PATH）+ 独立 `XDG_CONFIG_HOME=/tmp/oc1-test/.config`、`XDG_DATA_HOME=/tmp/oc1-test/.local/share`，确保不污染用户日常 2.x 配置和数据库。

- [ ] **AC1 配置解析零报错**：运行 1.19.6 的 `opencode debug config`（或启动 TUI 不报错），确认生成的 `agents/*.md` 和 `opencode.json` 被正常加载；执行 `opencode agent list`（或 debug 命令）能看到 6 个 `spechub*` agent，且检查解析后的 `permission` 字段**非空且值正确**（`edit`/`bash`/`task` 符合预期）。
- [ ] **AC2 权限真实生效测试**：
  - 以 `spechub` 总指挥直接尝试编辑文件或跑 bash，被权限规则拦截（deny/ask）。
  - 以 `task` 派发 `spechub-development`，验证它确实能编辑业务测试仓库代码（即通过 C2 验证，未被总指挥的 deny 压死）。
  - 以 `task` 派发 `spechub-design`（`edit: deny`），验证它尝试写文件时被拦截；同时验证它不能调用 `task` 再嵌套 spawn。
- [ ] **AC3 MCP 挂载与超时**：`opencode.json` 中 `mcp.spechub.timeout >= 180000`；在 1.19.6 中调用 `gate_wait` 能持续等待超过 30 秒不被 MCP 客户端超时掐断（可通过模拟延迟或临时代理验证，不必真等 90s 全流程）。
- [ ] **AC4 同步前台完整闭环**：发起最小需求 → 总指挥用 `task(subagent_type=..., prompt=...)` 前台跑完需求子角色 → 拿到 `<task id="..." state="completed">` 返回并立刻调 `task_record` → 成功进入 `SCOPE_CONFIRMING` 并停下等确认① → 确认①驳回重走需求时，正确把 `<task id="...">` 的 ID 作为 `task_id` 传入以续接上下文（检查子会话没有新建无关 session 或 context 丢失）。
- [ ] **AC5 Token 用量落库**：完成上述流程后查 `runs` 表，`engine` 字段为约定的 1.x 标识，至少子角色 Run 的 `input_tokens` / `output_tokens` 非 0 且 `model_name` 有值；验证数值与 `session` 表对应行一致（无误累加）。
- [ ] **AC6 不污染 2.x**：同一台机器保留 2.x 默认环境时，`--client opencode`（2.x）产物仍与改造前一致，回归测试 `tests/` 全部通过。

---

## 4. 实现 Agent 回填区（模板）

```markdown
### 核实与改造回填（日期 / Agent）
- C2 实测结论（总指挥 bash/edit deny 是否压过 development 子角色；最终解决方案）：
- C3 会话续接参数映射（resume_engine_session_id <-> task id 的实际取值）：
- C5 SIGUSR2 热重载实测结论（可用/不可用，最终采用哪种生效方式）：
- C6 是否需与 V1/V2/V4 服务端整改同步调整的 Prompt 参数：
- C1–C7 修改的文件清单与关键 diff 说明：
- AC1–AC6 执行结果（附关键命令输出摘要）：
- 遗留风险：
```
