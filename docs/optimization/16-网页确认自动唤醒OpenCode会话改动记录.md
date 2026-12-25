# 16 - 网页确认自动唤醒 OpenCode 会话改动记录

## 背景与根因
真实狗粮需求 `SH-20261225-03` 中，3 次网页端代码确认实际等待耗时分别为：
- 第 1 次（退回）：`218.5s`（3m 38s）
- 第 2 次（微调）：`158.5s`（2m 38s）
- 第 3 次（通过）：`223.1s`（3m 43s）

由于原 `gate_wait` 上限为 `120s`，且超时后总指挥立即结束回合，导致用户在网页点下「通过/微调/退回」时已无进程监听，页面转为「等待 OpenCode 终端接手」，被迫再切回终端输入「继续」。

## 解决方案
利用 OpenCode 2.x 本地常驻 HTTP API（`opencode service status` → `http://127.0.0.1:<port>`）暴露的 `POST /api/session/{sessionID}/prompt`（支持 `id` 幂等键 + `resume: true`），改为**本地 Bridge 静默守护监听 + 网页拍板即时推送唤醒**：
- **零 LLM Token 消耗**：后台守护线程长轮询 `GET /api/v1/gates/{gate_id}?wait=55`，不阻塞终端、不卡转圈。
- **任意时长与中断可恢复**：即使审阅 30 分钟或曾按 `ESC`，网页一点即可直接唤醒原 OpenCode 会话续跑；`local_state.db` 持久化 `gate_watches`，Bridge 重启后自动恢复监听。
- **多端兼容**：监听器运行在开发者本机 `spechub-bridge` 中，未来中心 `spechub-server` 部署远端同样生效；本地环回调用强制 `trust_env=False`，避免误走代理。
- **幂等防重与竞态保护**：OpenCode 侧使用固定 `msg_spechub_gate_<gate_id>` 幂等键；仅 `channel == "web"` 触发唤醒，终端确认静默退出；`update-scope` 替换门禁①时支持 `latest_gate` 无缝交接与心跳转移。

## 主要变更文件
1. `packages/bridge/src/spechub_bridge/config.py`
   - 新增可选字段 `opencode_server_url: str = ""`（默认留空，自动通过 `opencode service status` 发现）。
2. `packages/bridge/src/spechub_bridge/local_store.py`
   - 新增 `gate_watches` 表及 `upsert_gate_watch` / `supersede_track_watches` / `update_gate_watch_status` / `list_active_gate_watches`。
3. `packages/bridge/src/spechub_bridge/opencode_wake.py`（新增）
   - 实现 `discover_opencode_url`、`resolve_opencode_session`（优先标题含 `story_key` 且 `agent == "spechub"`，其次标题匹配 `story_key` 兼容误切 `Build` 的会话，再次最新空闲 `spechub` 会话）、`wake_opencode_session`、`GateWakeWatcher`。
   - 实机验证发现本机 OpenCode 2.x 后台 API 直连返回 `401 Authentication required`，因此内置自动回退至官方 `opencode api GET/POST` CLI（自动解析 `opencode` 可执行路径，使用其自带鉴权，不读取或绕过任何私有凭据），环回 HTTP 调用同时禁用代理（`trust_env=False`）。
4. `packages/bridge/src/spechub_bridge/server.py`
   - `gate_request` 新增可选 `orchestrator_session_id`，自动挂载后台监听并返回 `auto_wake` 状态，同时复用解析出的 `session_id` 对齐总指挥 Token 绑定。
   - `gate_confirm` 主动停止当前门禁监听。
   - `create_mcp_server` 启动时自动恢复磁盘模式下的未完结监听。
5. `packages/server/src/spechub_server/services/gate_waiter.py`（零 DDL）
   - 新增内存态监听器心跳注册与 45s 唤醒提示窗（`record_watcher` / `transfer_watcher` / `get_watcher_for_gate` / `mark_wake_triggered` / `get_wake_state`）。
6. `packages/server/src/spechub_server/api/routes.py`
   - `GET /api/v1/gates/{gate_id}` 支持 `watcher_session` / `watcher_title` 心跳上报，长轮询等待前先执行 `await db.rollback()` 归还 PG 连接池避免占满连接，返回 `channel`；当门禁已 `expired` 时附带 `latest_gate` 支持 `update-scope` 无缝交接。
   - `POST /api/v1/gates/{gate_id}/confirm` 返回 `channel`、`auto_wake_active`、`auto_wake_session_title`，并在网页确认且有监听在线时标记 `just_triggered`。
   - `POST /api/v1/gates`、`update-scope`、`cancel_story`/`cancel_track` 在门禁过期时立即调用 `gate_waiter.notify` 唤醒等待线程。
   - `GET /api/v1/board/stories` 每个 Track 增加 `auto_wake` 状态对象。
7. `packages/server/src/spechub_server/web_ui.py`
   - 确认面板显示「自动唤醒已连接 · 会话名」或离线降级提示。
   - 网页确认后 toast 明确反馈自动唤醒状态，并在 3.5s 后自动刷新一次详情态。
   - 新增 `isAutoWaking` 过渡状态（45s 窗口内显示蓝色「已自动唤醒 OpenCode 会话」而非橙色「等待 OpenCode 终端接手」，并保留备用指令按钮）。
8. `packages/core-content/src/spechub_content/compiler.py`
   - 总指挥指令更新：当 `gate_request` 返回 `auto_wake.enabled == true` 时无需调用 `gate_wait` 阻塞等待，直接结束本轮；仅在离线未连上 OpenCode 后台服务时回退 `gate_wait(timeout_s=120)`。已同步至 `~/.config/opencode/agents/`。
9. `tests/test_auto_wake.py`（新增）
   - 覆盖 `gate_watches` 持久化、会话解析优先级、`session.prompt` 协议字段、真实 PG17 + Mock OpenCode 端到端自动唤醒、`update-scope` 交接与终端确认不重复唤醒。

## 验证说明
- `node --check`（`_LOGIN_HTML` / `_APP_HTML`）：均返回 `JS_OK`。
- `uv run pytest tests/test_auto_wake.py -v`：验证通过（另既有 6 项回归测试均通过）。
- `uv run spechub sync --client opencode --skip-mcp-register`：已同步 6 个角色定义。
- 实机服务 `http://127.0.0.1:8765` 已重启加载最新代码。

> 提示：已经启动中的旧 OpenCode MCP 子进程（`spechub_bridge`）需在 OpenCode 执行一次 `reload` 或重启 OpenCode 新会话后，才会加载新版 `opencode_wake` 监听逻辑。
