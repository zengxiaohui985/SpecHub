# 15 · 门禁动态选项 `payload.choices` 同步渲染改动记录

> **日期**：2026-12-25  
> **动机**：此前网页确认区底部仅展示状态机固定的 `确认通过` / `轻量微调` / `退回修改` / `作废该需求` 按钮，而 AI 在终端提出的定制选项（如 `1. 回滚该处改动` / `2. 保留并修正注释`）并未写入 `gate_request.payload.choices`，导致两边选项不对齐。

---

## 1. 改动明细
1. **`packages/core-content/src/spechub_content/compiler.py`**（同步至 `~/.config/opencode/agents/spechub.md`）：
   - 新增 **动态选项同步（`payload.choices`）** 协议：发起或刷新门禁时同步传入 `payload.choices` 数组，每项含 `label` / `description` / `decision`（`approve` | `tweak` | `reject` | `cancel`）/ `comment`，与终端门禁卡选项表格 1:1 对应。
2. **`packages/server/src/spechub_server/web_ui.py`**：
   - 确认页新增 `可选处置方案（与终端实时同步）` 区块：当 `payload.choices` 存在时，按序号渲染带决策徽标（`通过` / `微调` / `退回` / `作废`）的可点击选项卡片。
   - 点击任一选项自动填入默认 `comment`（保留用户已手写的补充意见）并直接映射调用 `submitGateDecision(decision)` 或 `submitCancelStory()`。
   - 无 `choices` 时回退显示标准按钮，保持 100% 向后兼容；并将 `choices` 加入 `handledKeys` 避免重复展示原始 JSON。

## 2. 验证结果
- `spechub sync --client opencode --skip-mcp-register`：成功同步 6 个 Agent，`~/.config/opencode/agents/spechub.md` 第 54 行已含 `payload.choices` 规范。
- 内联 JS：`LOGIN RC: 0 JS_OK`、`APP RC: 0 JS_OK`
- 回归测试：`uv run pytest -v` → **`6 passed in 7.83s`**
- 线上验证：重启 `spechub-server`（`http://127.0.0.1:8765`）并核验 `/board` HTTP `200`。
