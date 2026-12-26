# 多级组织架构、标准 RBAC 角色权限与账号密码登录改动记录

- **日期**：2026-12-26
- **目标**：在系统管理中落地多级树形组织、标准 RBAC（成员 → 角色 → 权限，不再拆分 4 个日常研发确认步骤）、网页账号密码登录与 CLI Key 隔离，并在团队看板与效能度量中支持按组织层级筛选与统计对比。

---

## 一、数据模型升级（11 表 → 14 表）

- `packages/server/src/spechub_server/models.py`：
  - 新增 `organizations`：支持多级树形组织（`org_code`、`name`、`parent_id`、`leader_user_id`、`sort_order`、`status`）。
  - 新增 `roles`：标准 RBAC 角色表（`role_code`、`name`、`description`、`is_system`、`data_scope`、`permissions`、`status`）。
  - 新增 `user_sessions`：独立网页 HttpOnly 会话表（`token_hash`、`expires_at`、`revoked_at`），与 CLI 个人访问 Key（`sh_xxx`）彻底解耦。
  - 重构 `users`：移除行内 `allowed_gates` 与 `is_admin`，新增 `password_hash`、`must_change_password`、`org_id`、`role_id`、`last_login_at`；保留 `key_hash`/`key_prefix` 专供 Bridge CLI。
  - 扩展 `tracks`：新增 `org_id` 字段，创建 Track 时快照负责人所属组织，防止人员调岗造成历史组织统计漂移。

---

## 二、双凭据认证与标准 RBAC 权限体系

- `packages/server/src/spechub_server/auth.py`、`packages/server/src/spechub_server/db.py`、`packages/server/src/spechub_server/main.py`：
  - 基于 Python 标准库 `hashlib.scrypt` 实现加盐密码哈希与常量时间校验（零新增依赖）；
  - 空库启动自动初始化默认顶层组织「默认研发中心」、默认管理员账号 `admin`（初始密码取 `SPECHUB_ADMIN_PASSWORD`，默认 `spechub-admin`）及 **4 个内置角色**：
    - `admin`（**系统管理员**）：全部权限 + 全部组织数据
    - `director`（**总监**）：`workflow:participate` + `workflow:manage_others` + 全部组织数据
    - `team_lead`（**组长**）：`workflow:participate` + `workflow:manage_others` + 本组织及下级数据
    - `member`（**组员**）：`workflow:participate` + 本组织及下级数据
  - 精简 6 项权限码：`workflow:participate`（参与研发流程，默认含 4 步日常确认）、`workflow:manage_others`（管理他人需求）、`admin:orgs`、`admin:roles`、`admin:users`、`admin:projects`。
  - `csrf_origin_guard` 同时覆盖 `spechub_session` 与兼容 Cookie `spechub_key`。

---

## 三、后端 API 与按组织统计

- `packages/server/src/spechub_server/schemas.py`、`packages/server/src/spechub_server/api/routes.py`：
  - 认证与个人安全：`POST /api/v1/auth/login`（账号密码为主、兼容 CLI Key）、`POST /api/v1/auth/logout`（吊销会话）、`POST /api/v1/me/password`（本人改密并吊销旧会话）、`POST /api/v1/me/reset-key`（本人重置 CLI Key）。
  - 组织架构：`GET /api/v1/orgs`（可见组织树）、`GET/POST/PATCH/DELETE /api/v1/admin/orgs`（防自环/子孙成环，禁删含子组织/成员/历史需求的节点）。
  - 角色权限：`GET /api/v1/admin/permissions`、`GET/POST/PATCH/DELETE /api/v1/admin/roles`（内置角色禁删，`admin` 角色防自锁）。
  - 成员管理：`GET/POST/PATCH /api/v1/admin/users`（支持关键词/组织含下级/角色/状态筛选，创建与重置凭据一次性返回明文初始密码与 CLI Key，停用/改密自动吊销全部会话）。
  - 看板与度量按组织聚合：`GET /api/v1/board/stories` 与 `GET /api/v1/metrics/overview` 均支持按用户 `data_scope` 自动隔离与 `org_id`（含下级汇总）筛选，返回 Track 所属组织与 `orgs_summary` 各组织横向对比统计。

---

## 四、Web Console 页面重构

- `packages/server/src/spechub_server/web_ui.py`：
  - `/login` 升级为标准「账号 + 密码」登录页（保留 `auth_mode=off` 免密快捷入口与折叠 CLI Key 登录）；
  - 侧边栏新增「系统管理」分组，按权限动态显示 **组织架构 / 角色权限 / 成员管理 / 平台配置** 4 个独立页面；
  - 全面重构「成员管理」（筛选工具栏 + 精炼列表 + 新建/编辑弹窗含角色预览 + 重置凭据弹窗 + 一次性双凭据复制弹窗）；
  - 左下角新增「账号凭据」弹窗（修改密码 + 重置个人 CLI Key），支持首次登录强制改密弹窗；
  - 「团队看板」与「效能度量」新增多级组织下拉树筛选器与可点击下钻的「按组织统计对比」表。

---

## 五、验证结果

- `_LOGIN_HTML` / `_APP_HTML` `node --check`：`JS_OK`。
- `tests/test_spechub_e2e_pg.py` 适配新 14 表与 RBAC 断言并新增 `test_orgs_rbac_password_login_and_org_stats`；全量 `uv run pytest -v`：**16 passed in 22.26s**。
