# SpecHub 接入 Codex：疑问与核查清单（交接实现 Agent）

> **写给谁**：负责核实缺陷并修改代码的实现 Agent（以及后续 Codex 联调 Agent）。本文档自包含，无需依赖其他对话上下文。
> **作者角色**：红队/审计 Agent（只读探索与找缺陷，不直接修改业务代码）。
> **核查基线**：
> - 本机 Codex 版本：`codex-cli 0.179.0`（路径 `/Users/zengxiaohui/.bun/bin/codex`，二进制位于 `@openai/codex-darwin-arm64/vendor/aarch64-apple-darwin/bin/codex`）。
> - SpecHub 代码快照时间：`2026-12-25 17:28`。注意：V1–V5 的整改可能正在并行进行，`compiler.py`、`server.py` 行号会漂移，**动手前先重读最新文件，按函数名/字段名定位**。
> - 相关既有文档：`docs/optimization/01-核心设计缺陷与优化方案.md`（V1–V5，OpenCode/通用底座问题）。

---

## 给实现 Agent 的作业红线（先读这个）

1. **严禁直接拿用户真实的 `~/.codex` 目录做实验或整文件重写**：
   - 用户真实 `~/.codex/config.toml` 约 8KB，由 ChatGPT 桌面端托管，包含大量现有关键配置：`[desktop]`、`[features] hooks/memories`、`[marketplaces.*]`、`[mcp_servers.node_repl]`、`[mcp_servers.scys-mcp]`（含 OAuth）、十几个 `[plugins.*]` 和 20 多个 `[projects.*]`（`trust_level`）。
   - 若用 `tomllib` 读入再序列化回写，会丢失注释/格式/嵌套顺序，甚至破坏桌面端管理的状态。
   - **正确做法**：MCP 挂载优先调用官方 CLI `codex mcp add`（支持 `CODEX_HOME` 环境变量隔离测试）；需要补 `[features]` / `[agents.*]` 等段落时，使用保留原文件的局部文本块合并（先备份原文件到 `.bak`）。
2. **测试一律使用隔离目录**：`compile_codex_target(target_codex_dir=...)` 已支持指定目录；CLI 支持 `--codex-dir`；运行 `codex` 实测时请用环境变量 `CODEX_HOME=/tmp/spechub-codex-test`（并在其中放置隔离的测试配置，或先做只读验证），避免污染用户日常 Codex 环境。
3. **每条事项请回填结论**：在文末「实现 Agent 回填区」或对应条目下填写：核实结论（属实/部分属实/已变更/不成立及原因）、实际改动文件与函数、验证证据（命令输出或测试名）。

### 本机 Codex 0.179.0 已实测确认的事实快照（可直接引用，不必重复猜测）
- 执行 `codex features list` 结果摘录：
  - `multi_agent` → `deprecated`, 默认 `true`
  - `multi_agent_v2` → `stable`, **默认 `false`（未默认开启）**
  - `multi_agent_mode` → `removed`, `false`
  - `tool_search` → **`removed`, `false`**（已被删除）
  - `tool_search_always_defer_mcp_tools` → `removed`, `true`
  - `wake_on_agent_messages` → **`under development`, `false`**
  - `mcp_lazy_stdio_startup` → `stable`, `true`；`code_mode` → `under development`, `false`；`code_mode_host` → `stable`, `true`
- 从二进制提取到的原生结构体与工具信息：
  - Agent 角色配置结构 `InputAgentRoleToml` 字段：`description`、`config_file`、`nickname_candidates`、`skills`。`config_file` 指向独立 TOML 配置，**必须包含非空 `developer_instructions`**（二进制含校验报错 `must define developer_instructions`、`cannot be blank`）。
  - 多智能体 v2 配置结构 `MultiAgentV2ConfigToml` 字段包含：`max_concurrent_threads_per_session`、`min_wait_timeout_ms`、`max_wait_timeout_ms`、`default_wait_timeout_ms`、`subagent_developer_instructions`、`disable_native_tools`、`disable_direct_message`、`wait_agent_enabled` 等。
  - v2 工具集：`spawn_agent`、`send_message`、`followup_task`、`wait_agent`（旧名 `wait`）、`interrupt_agent`、`stop_agent`、`close_agent`、`resume_agent`、`list_agents`。
  - `spawn_agent` 内置说明原文摘录：
    - *"Spawns an agent to work on the specified task... canonical task name `/root/task_3`"*
    - *"The spawned agent will have **the same tools as you** and the ability to **spawn its own subagents**."*（受角色/运行时配置覆盖控制）
  - `send_message` 内置说明原文：**"Does not trigger a new turn."**（发消息不触发新回合！触发新回合的是 `followup_task`）
  - `wait_agent` 返回字段说明含：*"Brief wait summary without the agent's final content"*（暗示存在不含最终正文内容的简报模式，具体返回结构需实测）。
  - `request_user_input`（`core/src/tools/handlers/request_user_input.rs`）内置规则原文：
    - *"Use the `request_user_input` tool **only when it is listed in the available tools for this turn**."*
    - *"If `request_user_input` returns no answers, **continue with best judgment** instead of asking again or treating the turn as blocked."*
    - *"Never use the `request_user_input` tool for permission requests or permission-related escalations."*
    - *"If explicit user input is required for another reason before progress can safely continue, do not use the `request_user_input` tool. **Ask the user directly with one concise plain-text question instead.**"*
  - MCP 工具审批配置字段：`[mcp_servers.<name>.tools.<tool>] approval_mode`（枚举字符串中出现 `auto`、`auto_review`、`prompt`、`writes`、`approve`）；MCP 服务器配置支持 `startup_timeout_sec`、`tool_timeout_sec`、`enabled_tools`、`disabled_tools`。

---

## A. 待实测核实的宿主行为疑问（Q1–Q7）

> 以下问题无法仅靠读 SpecHub 代码得出答案，必须由实现 Agent 在**隔离 CODEX_HOME** 下运行最小 Codex 会话实测并给出明确结论，再据此写 Codex 专用 Prompt 与编译器。

- [ ] **Q1：`multi_agent_v2` 的启用方式与工具暴露范围**
  - **疑问**：在 `config.toml` 写 `[features]\nmulti_agent_v2 = true`（或通过 `codex --enable multi_agent_v2`）后，TUI 和 `codex exec` 下出现的到底是 `spawn_agent`/`wait_agent` 新工具集，还是 `multi_agent`（deprecated）的旧工具集？两者同时存在时模型会优先用哪套？
  - **需回填**：准确开关写法；工具实际名称清单；如何防止模型误用已弃用的旧 `multi_agent` 工具（是否需设 `multi_agent` 关闭或仅保留 v2）。

- [ ] **Q2：主会话派生子代理后能否结束回合等唤醒？`wait_agent` 返回什么？**
  - **疑问**：由于 `wake_on_agent_messages` 为 `false`，主会话调用 `spawn_agent` 后直接结束本轮回复，子代理跑完能否自动唤醒主会话继续干活？还是必须主会话在当前回合内显式调用 `wait_agent` 阻塞等待？`wait_agent` 返回的终态对象里**是否包含子代理最后的文本消息**（`task_record` 需要的结构化摘要），还是只给状态、需要主会话再读本地 `.receipts/<execution_id>.json` 文件？
  - **需回填**：主会话调度协议（同步 `wait_agent` 阻塞 vs 异步唤醒）；`task_record` 的 `result_json` 从哪里可靠拿到（文件回执 vs 子代理消息），避免总指挥为了读回执把大段文档全文吞进上下文。

- [ ] **Q3：4 道门禁的人工提问在 Codex 里到底怎么触发最可靠？**
  - **疑问**：`request_user_input` 在非 Plan 模式（默认 Default 模式）、`codex exec` 非交互模式、以及子代理上下文里，是否真的出现在可用工具列表中？如果不可用（或返回空 answers），Codex 内置规则允许它"按最佳判断继续"或"纯文本问一句结束回合"。对于 SpecHub 确认①②③④，哪种方式能保证**100% 停下来等人、绝不自批**？
  - **候选方向供实测**：统一禁止依赖 `request_user_input`，要求总指挥直接输出一段简洁纯文本审批摘要并结束本轮回复（等用户在 TUI 输入"同意/驳回"），下一轮第一步先 `task_inspect` 再调 `gate_confirm`；或在网页审批补齐后用 `gate_wait`（需先解决 `V4` 网页审批缺失）。请验证纯文本提问结束后，用户在 TUI 回复能否顺利接上断点。
  - **需回填**：确定采用的门禁交互协议；对应 Prompt 中必须包含哪些"禁止 best judgment 替代审批"的硬约束。

- [ ] **Q4：去掉 `tool_search` 后，23 个 MCP 工具在 Codex 0.179 中如何被发现与调用？**
  - **疑问**：0.179 已删除 `tool_search`。默认配置下，`mcp_servers.spechub` 挂载的 23 个工具是**全部直接（direct）暴露给模型**，还是部分走 `deferred`（延迟加载）？如果走 deferred，模型通过什么原生机制发现并加载它们（是 `code_mode` 内的 TS 调用、`prefer_search_mcp`、还是宿主内置检索工具）？能否在 `[mcp_servers.spechub]` 上配置让这 23 个工具直接暴露或固定加载策略？
  - **需回填**：默认暴露行为；是否需要配置项保证 `spechub` 工具可直接调用；每个角色是否需要用 `enabled_tools`/`disabled_tools` 做 MCP 工具可见性裁剪（注意 `mcp_servers` 配置是全局还是支持 per-agent `config_file` 覆盖）。

- [ ] **Q5：`spawn_agent` 返回标识与 `resume_agent` / 用量采集日志的对应关系**
  - **疑问**：`spawn_agent` 工具返回的字段具体有哪些（`agent_id`？`thread_id`？`task_name` 如 `/root/xxx`）？哪些能用于：① `followup_task` 派后续任务；② `resume_agent` 恢复已关闭 agent；③ 定位磁盘上的会话记录以统计 Token？Codex 0.179 存在 `codex migrate-rollouts`（迁移到分页 SQLite `thread_history.sqlite`）和 `.jsonl.zst` 压缩归档，`~/.codex/sessions/**/*.jsonl` 还是唯一可靠的数据源吗？
  - **需回填**：`Run.engine_session_id` 应该存哪个 ID；`CodexUsageCollector` 应改为读哪个存储（SQLite 表名/字段，或兼容 `.jsonl` + `.zst` + 迁移后存储），以及子代理线程用量与父会话用量如何区分（不要把主会话所有 Token 重复记到每个子角色头上）。

- [ ] **Q6：子代理只读沙箱（`sandbox_mode="read-only"`）能否真正防住越权写文件？**
  - **疑问**：在 `spawn_agent` 默认"继承父代理工具"的前提下，角色 `config_file` 中配置 `sandbox_mode = "read-only"` 是否同时约束该子代理的 `apply_patch` 和 `exec_command` shell 写操作？父代理（总指挥）本身应该是什么 `sandbox_mode`？`MultiAgentV2ConfigToml` 的 `disable_native_tools` 具体禁用哪些工具（会不会把 MCP 工具也禁掉）？
  - **需回填**：角色 `config_file` 的推荐完整字段模板；确认只读角色在沙箱内确实无法修改业务仓库文件（用最小测试验证 `touch` 或写文件被拒绝）。

- [ ] **Q7：MCP 工具在子代理线程里的审批归属与超时**
  - **疑问**：子代理调用 SpecHub MCP 工具时，如果命中 `approval_mode` 审批策略，审批弹窗是出现在用户当前 TUI 会话，还是会因子代理无交互上下文而被自动拒绝？`task_dispatch`/`gate_request`/`artifact_commit` 这类工具设为哪一档 `approval_mode` 最合适？`gate_wait`（最长 120s）在 Codex `tool_timeout_sec` 下的安全阈值是多少？
  - **需回填**：各工具推荐 `approval_mode` 矩阵（注意：**安全红线应由 SpecHub 服务端状态机守，尽量降低不必要的客户端弹窗，但不能让危险工具失控**）；`mcp_servers.spechub.tool_timeout_sec` 推荐值（建议 ≥ 150 秒）。

---

## B. 代码层已实锤的 Codex 适配缺陷（C1–C9）

> 以下均已在 SpecHub 现有代码中定位确认，不依赖实测即可确认需要修改。行号以 17:28 快照为参考，**以函数/字段名为准**。

### C1. `compile_codex_target` 只生成了 Skill，没有生成真正的 Codex Agent，权限层全部丢失
- **证据**：`packages/core-content/src/spechub_content/compiler.py` → `compile_codex_target`（约 329–387 行）仅写入 `skills/spechub-<role>/SKILL.md`（frontmatter 只有 `name`、`description`）。完全未使用 `UNIVERSAL_ROLE_META[role]["base_permissions"]` 和 `mode`，也未在 `config.toml` 生成 `[agents.spechub*]` 或 `config_file`。
- **影响**：6 个角色在 Codex 中不是可 spawn 的命名角色；只读角色的 edit/shell 禁止约束没有落地到 Codex 沙箱层。
- **改造要求**：
  - 生成 `config.toml` 的 `[agents.spechub]` 与 `[agents."spechub-<role>"]` 映射项（含 `description`、`config_file`、`nickname_candidates`）。
  - 为每个角色生成独立 TOML `config_file`，写入 `developer_instructions`（角色 Prompt 正文）、对应的 `sandbox_mode`（除 `development` 外一律 `read-only`；`development` 用 `workspace-write`）、以及必要的工具/子代理嵌套限制（禁止子代理再 spawn 子代理，可由 Q1/Q6 实测确认具体配置键）。
  - 明确用户进入 Codex 后**如何激活 `spechub` 总指挥**（Codex 无 OpenCode 的 Tab primary agent 切换；可通过 `~/.codex/AGENTS.md` 路由说明、项目 `AGENTS.md` 片段或启动 profile 提示词实现，选定一种并写进文档）。

### C2. 角色 Prompt 正文未做宿主分叉，硬编码了 Codex 不存在的 OpenCode 工具和参数
- **证据**：`compile_codex_target` 直接拼接 `meta["body"].strip()`，而 `UNIVERSAL_ROLE_META` 各 body 含大量 OpenCode 专属指令：
  - `orchestrator` body：`engine="opencode2"`、`subagent` 工具、目标 agent `spechub-<role>`、`sessionID` 续接、`等待 <background-result> 唤醒`、`question` 工具、`gate_wait`。
  - 多个子角色 body：`用 skill 工具加载...`、写入 `02-design/design.md` 等路径（未强调禁止用原生文件工具写业务仓）。
- **改造要求**：
  - 将角色正文拆分为**宿主无关公共部分** + **宿主专属执行协议段**（`opencode` / `codex` 两套 adapter prompt，或在编译时做结构化替换，避免字符串硬替换误伤正文）。
  - **Codex 版正文严禁出现**：`subagent`、`sessionID`、`question` 工具、`skill` 工具、`tool_search`、`engine="opencode2"`、`<background-result>`。
  - **Codex 版正文必须明确**：`spawn_agent` 派发与 `wait_agent` 等待协议（以 Q2 实测结论为准）；续接返工用 `followup_task`（若目标已关闭则先 `resume_agent`），严禁用 `send_message` 给空闲代理派活；显式传 `engine="codex"` 与正确的 `engine_session_id`；把 `run_token`、`execution_id`、`workspace_dir` 写入子代理任务 prompt 首行。

### C3. 硬编码了已被删除的 `tool_search` 工具引导
- **证据**：`compile_codex_target` 中的 `codex_note`（约 366–369 行）：`"SpecHub MCP 工具在 Codex 中默认延迟加载，首次调用前请先使用 tool_search 搜索 \"spechub\" 加载工具列表"`。
- **改造要求**：删除该 `tool_search` 指引；根据 Q4 实测结果写准确的 MCP 工具发现/加载说明（若默认已直接暴露，直接写"直接调用 `spechub` MCP 工具，无需预先搜索工具"）。同时同步修正函数 docstring（`Render Codex skills directory (with tool_search deferred-MCP guidance)...`）。

### C4. 动态装配在 Codex 编译时漏掉了 `optional`、`triggers` 和 `compile_policy`
- **证据**：`compile_codex_target`（约 374–375 行）仅输出 `必载 (required)` 与 `禁用 (deny)`。对比 `compile_opencode_target`（约 305–320 行）有 `compile_policy`（`ask_first`）、`optional`、`triggers`（`when_files` → `require` 文件动态触发）。
- **影响**：团队规范包中要求按文件触发的额外规范在 Codex 下静默丢失；开发角色失去了"默认不擅自运行 Maven/Gradle/npm 高开销构建、须先征得同意"的编译策略约束。
- **改造要求**：Codex 角色正文（或 config_file 的 `developer_instructions`）必须完整渲染 `compile_policy`、`required`、`optional`、`deny` 和 `triggers`，并给出 Codex 下加载具体 Skill 的正确方式（例如告知规范包的绝对路径让其用只读文件工具阅读对应 `SKILL.md`，而不是调用不存在的 `skill` 工具；注意 `~/.codex/skills/` 下的路径要让子代理知道去哪里读）。
- **额外注意**：当前 Skill 同步逻辑在角色 `deny` 时只把名字写进文本列表，没有删除已同步的 `skills/<deny_name>` 目录。OpenCode 有 `permissions` 的 `skill deny` 强制拦截，Codex 只有文本"禁用"，建议在文档中注明这一强度差异，或按 Q4/Q6 结论评估是否可通过工具/路径权限加强。

### C5. Codex 沙箱下原生写文件污染业务仓库风险未在正文中彻底封堵
- **证据**：`codex_note` 虽提到了通过 `artifact_commit(files=[{rel_path, content}])` 落盘，但各角色 `body` 原文仍写"编写 `02-design/design.md`"、"输出 `02-design/ddl.sql`"、"写入回执"等表述，且未明确禁止用 `apply_patch`/shell 写到当前 CWD。
- **影响**：子代理若用 Codex 原生 `apply_patch` 在当前业务仓建 `.md`/`.sql`/`.json` 文件，会触发 `prepare_clean_branches` 的 `DIRTY_WORKING_TREE` 拒绝切分支，或污染 `build_review_snapshot` 的 `code_tree_sha` 代码指纹。
- **改造要求**：Codex 版所有子角色正文中将"落盘文件"统一改为"**严禁使用 `apply_patch` 或 shell 重定向写入业务仓库目录；所有文档、SQL、契约 JSON、评审报告参数、`.receipts/<execution_id>.json` 回执，一律作为 `content` 文本通过 `artifact_commit` 工具传给 Bridge 落盘**"。

### C6. `engine` 默认值与用量采集器对 Codex 支持链路断裂
- **证据**：
  - `packages/bridge/src/spechub_bridge/server.py` → `task_dispatch`（约 311 行）与 `task_record`（约 348 行）参数默认 `engine: str = "opencode2"`。
  - 服务端 `packages/server/src/spechub_server/api/routes.py` → `dispatch_role`（约 505 行）用 `Run.engine == req.engine` 匹配上一轮的 `engine_session_id` 做 `resume_engine_session_id` 续接。
  - `packages/bridge/src/spechub_bridge/adapters/usage_builtin.py` → `CodexUsageCollector.collect` 仅按 `sessions_dir.rglob(f"*{engine_session_id}*.jsonl")` 查找文件，读取文本行里的 `obj["usage"]` 或 `obj["payload"]["info"]["total_token_usage"]` 取 `max`。
- **改造要求**：
  - Codex 编译产物的 Prompt 强制传 `engine="codex"`（`task_dispatch` 和 `task_record` 都要传，否则 `Run.engine` 记错会串扰 OpenCode 的续接查找，且 `UsageCollectorAdapter` 永远不会选 `codex`）。评估在 Bridge 增加环境变量 `SPECHUB_DEFAULT_ENGINE` 或配置项兜底，防止模型漏传 `engine`。
  - 按 Q5 实测结论修复 `CodexUsageCollector`：适配 Codex 0.179 真实的会话存储位置与格式（`.jsonl` 未迁移场景 + SQLite/压缩归档场景），确保能从子代理会话日志中提取 `model_name`、`input_tokens`、`output_tokens`、`cached_input_tokens`（注意字段可能含 reasoning tokens 或嵌套在 `payload.info` 里，需实测打印一条真实 `token_usage` 记录核对字段名）。
  - 核对子代理会话 ID 与日志文件的匹配：若子代理是独立线程日志，验证 `engine_session_id` 传子代理 ID 能精确匹配到**该子代理独占的日志文件**，而不是父会话日志。

### C7. CLI `sync --client codex` 不挂载 MCP、不开启 `multi_agent_v2`，`doctor` 无 Codex 检查
- **证据**：`packages/bridge/src/spechub_bridge/cli.py` → `cmd_sync`（约 96–107 行）在 `args.client in ("codex", "both")` 分支只调用了 `compile_codex_target`，没有任何 MCP 注册或 `config.toml` 配置写入（对比 OpenCode 分支有 `opencode mcp add --global`）。`--skip-mcp-register` 参数对 Codex 分支无效。`cmd_doctor` 完全不检查 Codex 配置。
- **改造要求**：
  - 在 `cmd_sync` 的 Codex 分支实现安全挂载：
    - 优先调用官方 `codex mcp add spechub -- <绝对路径 Python 解释器> -m spechub_bridge`（使用 `sys.executable` 绝对路径，确保在任何业务仓 CWD 下都能找到 `spechub_bridge`；支持环境变量 `CODEX_HOME` 指向 `--codex-dir` 以便测试与多实例隔离）。
    - 幂等处理已存在的 `mcp_servers.spechub`（重复执行 `sync` 不报错、不重复追加配置块）。
    - 开启 `[features] multi_agent_v2 = true`、写入 `[agents.*]` 配置与合理的 `tool_timeout_sec`（如 150 秒）、MCP 工具 `approval_mode`（依据 Q7 结论）。
  - 扩展 `cmd_doctor` 输出 Codex 检查区块：`mcp_servers.spechub` 是否已注册、命令路径是否可执行、`multi_agent_v2` 是否启用、6 个 `[agents.spechub*]` 及其 `config_file` 是否存在且含非空 `developer_instructions`、隔离 `CODEX_HOME` 下 `codex mcp list` 能否看到 `spechub`。

### C8. 缺少 Codex 与仓库 `AGENTS.md` 规则冲突的优先级声明，及子代理模型/并发成本控制
- **证据**：Codex 启动自动读取 CWD 至 git root 的 `AGENTS.md`；业务仓库 `AGENTS.md` 常见约定（如"完成后直接提交"、"自行运行测试"）与 SpecHub 开发角色纪律冲突。同时 Codex `spawn_agent` 默认继承主模型（本机为 `gpt-6.3-astra`），`MultiAgentV2ConfigToml` 官方提示子代理会增加大量用量。
- **改造要求**：
  - 在 Codex 版开发/子角色 Prompt 加显式优先级声明：*"本 SpecHub 角色的流程与权限纪律优先于业务仓库 `AGENTS.md` 中的一般性开发惯例（包括但不限于直接 commit、直接 push、未经询问运行构建命令）。"*
  - 支持从 `profile.yaml` 的 `roles.<role>` 读取可选 `model` / `model_reasoning_effort` 写入角色 `config_file`（未配置则继承默认）；支持配置合理的 `max_concurrent_threads_per_session`（建议默认 ≤ 4，因为 SpecHub 服务端限制单 Track 同时最多 1 个 `in_flight` Run，盲目并行 spawn 无收益）。

### C9. 仓库缺少版本控制基线（协作保障，非 Codex 代码项）
- **现状**：`/Users/zengxiaohui/tongban/agent/spechub` 目录**未初始化 Git 仓库**（执行 `git status` 报 `fatal: not a git repository`）。
- **建议**：请用户确认后执行 `git init`、添加 `.gitignore`（忽略 `.venv/`、`__pycache__/`、`*.pyc`、`.workbuddy-ai/`、`.pytest_cache/` 等）并提交基线 commit。这样实现 Agent 每次改动都有 diff 可查、可回滚，审计 Agent 也能做精确的只读 diff 复审。

---

## C. 端到端联调验收标准（实现完成后必须逐项自测通过）

> 在临时隔离目录下执行（例如 `export CODEX_HOME=/tmp/spechub-codex-e2e`，在其中放好测试用 `config.toml`），**不触碰用户真实 `~/.codex`**。

- [ ] **AC1 挂载与发现**：执行 `uv run spechub sync --client codex` 后，隔离 `CODEX_HOME` 下 `codex mcp list` 能看到 `spechub` 为 `enabled`；`codex features list` 显示 `multi_agent_v2` 已启用；`codex doctor`（宿主自带命令）无因配置语法或未知字段引起的报错。
- [ ] **AC2 直接可用 MCP 工具**：在隔离 `CODEX_HOME` 下启动非交互 `codex exec` 简单指令调用一个只读工具（如 `repo_root` 或 `task_inspect`），模型**不需要调用任何已删除工具（`tool_search` 等）**即可成功拿到返回。
- [ ] **AC3 全流程跑到确认①并正确刹车**：用 Codex 发起一个最小需求（`inline` 口述，涉及一个测试用 `code_roots` 测试仓库）：
  - 子角色通过正确的多智能体工具派发，Prompt 首行携带 `run_token` 与 `execution_id`；
  - 子角色通过 `artifact_commit` 提交 `01-requirement/req.md` 与 `.receipts/<execution_id>.json`，业务仓库 `git status --porcelain` **零新增脏文件**；
  - 主会话在 `SCOPE_CONFIRMING` 发起 `confirm_design_scope` 门禁后**停下来等待人工**，绝不自行调用 `gate_confirm`、绝不以 `best judgment` 代替批准。
- [ ] **AC4 人工审批与断点恢复**：模拟用户回复批准确认① → 进入设计阶段；人为模拟一次设计 `reject` 或 `need_human` 续接 → 验证模型按约定机制续接原角色会话（不出现找不到 `sessionID` 或工具报错）；中断主会话后重启 Codex 会话，说"继续"，总指挥第一步调用 `task_inspect` 恢复现场。
- [ ] **AC5 用量与引擎字段落库正确**：走到至少完成一轮子角色 `task_record` 后，查数据库 `runs` 表：对应记录 `engine == "codex"`，且 `input_tokens` / `output_tokens` 非 0、`usage_source` 指向 Codex 采集器（或若有不可采集场景，说明明确的技术原因并经用户确认）。
- [ ] **AC6 用户真实配置零损伤回归**：在临时副本上模拟合并（复制真实 `~/.codex/config.toml` 到 `/tmp/config-test.toml` 走一遍写入逻辑），验证原有 `[mcp_servers.*]`、`[plugins.*]`、`[projects.*]`、`[desktop]` 等所有原有段落完整保留，无 TOML 解析错误（可用 Python `tomllib.loads` 校验结果合法且原有键集合是写入后键集合的子集）。

---

## 实现 Agent 回填区（模板）

> 请实现 Agent 完成核实/改造后在此填写汇总，方便审计 Agent 与用户复核。

```markdown
### 核实回填（日期 / Agent）
- Q1 结论与证据：
- Q2 结论与证据：
- Q3 结论与证据（门禁交互最终协议）：
- Q4 结论与证据（MCP 工具加载机制）：
- Q5 结论与证据（ID 对应与用量存储）：
- Q6 结论与证据（沙箱隔离效果）：
- Q7 结论与证据（审批与超时矩阵）：
- C1–C9 处理状态与改动文件列表：
- AC1–AC6 验收执行结果（附关键输出或测试命令）：
- 遗留风险/未解决项：
```
