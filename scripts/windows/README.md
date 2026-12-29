# Windows 客户端更新

本脚本适用于已安装 SpecHub 的 OpenCode 1.x 用户，要求 OpenCode 1.18 及以上的 1.x、Git 和现有 Python 虚拟环境。Mac 服务端需在线。请等工具执行完毕并退出 OpenCode。手工编辑过 SpecHub 生成的角色或同名 Skill 时，请先另存，成功同步会刷新这些文件。

首次在 PowerShell 中执行以下命令。安装目录如有不同，只需替换第一行。

```powershell
Set-Location D:\SpecHub
git clone --single-branch --branch windows-client https://github.com/zengxiaohui985/SpecHub.git client
.\client\update.cmd
```

以后只需退出 OpenCode，执行以下命令，然后重新打开 OpenCode。

```powershell
D:\SpecHub\client\update.cmd
```

更新脚本只快进拉取 windows-client 分支，校验本地安装包，离线替换两个 Python 包，检测依赖、中文 Git 分支及文件名，同步角色和本机配置的 Skills，最后运行 doctor。保留已有的 SpecHub 配置、账号、工作区和规范包。此分支不包含服务端、业务代码、数据库或公司规范包。

显示 `SpecHub <提交号>` 表示安装包已通过校验。只有最后出现 `SpecHub updated. Restart OpenCode 1.x.` 才表示更新成功。中间的 `Bridge ... handoff check passed.` 显示本次自检加载的版本。

若旧版更新器一直停在提交号后，先按一次 Ctrl+C 并等待返回 PowerShell 提示符。若正在还原文件，请等还原结束。退出 OpenCode 后重新执行上面的更新命令。新版会打印每个步骤，离线安装限时 120 秒，依赖检查、Git 自检、预览、同步和诊断各限时 60 秒。Windows 更新子进程会跳过 Python 可选的 WMI 查询，不更改系统服务。遇到超时请保留最后一个 `[SpecHub]` 步骤和错误信息，不要同时运行多个更新器。

网络、依赖或诊断失败时请查看第一条报错。安装或同步失败会尝试还原原程序和被同步的文件，Git 下载目录仍保留新版本。若提示 Restore incomplete，请先查看提示中的备份目录。解决原因后可直接重新运行更新命令。不要在 client 中编辑发布文件。

## 开发阶段的分支和授权

新分支由 Bridge 按 `story_需求编号_需求标题` 生成。标题保留中文，清理不兼容字符并限制长度。首次建分支时以登记标题为准，已绑定的分支保持不变。返工复用原分支和工程锁。首次用 `base_ref` 指定基线，随后各仓库按锁定的提交 SHA 做增量扫描、评审、测试和交付，基准分支移动不会改变范围。

请先更新服务端，再更新客户端。旧任务已有绑定但没有保存基线时，需要核对建分支时的提交 SHA 后再调用 `git_prepare_branch`。如明确要求将已绑定的分支改为规范名，开发角色可传 `allow_rename=true`。工具核实本地锁、基线与分支冲突并同步绑定。请勿手工改名后沿用旧提交授权。确认点③和④使用本轮 `gate_request` 返回的 `payload_sha256`。

更新成功后，如需开发 Agent 自主执行常规命令，在退出 OpenCode 的状态下运行一次以下命令。

```powershell
D:\SpecHub\.venv\Scripts\spechub.exe sync --client opencode1 --development-auto
```

该选项将本机 SpecHub 配置中的 `development_auto` 设为 true，以后同步或更新会沿用。恢复默认询问可把参数换成 `--no-development-auto`。指定 `--opencode-dir` 时只影响该次生成。项目文件和规范包不能开启此开关。

只在可信工程中启用。该模式将开发角色的普通 Shell 命令设为自动允许，包含本地增量构建与测试。常见的直接提交、推送、删除分支、强制重置等命令直接拒绝。建分支和切分支走 SpecHub 工具，交付仍须单独确认。OpenCode 命令匹配无法隔离脚本内部行为、别名或任意程序，组织和宿主的额外权限限制仍可能生效。未开启时仅对列出的常用只读 Git 命令免询问。

## 2026-12-29.5 流程更新

先升级服务端再更新 Bridge。运行 `spechub doctor` 核对 `bridge_code_version`。服务端和 Bridge 的开发基线协议不兼容时会在派发前停止。

- **开发前检查**。Bridge 在创建开发任务前检查仓库唯一性、基线、工作区和本地锁归属。首次使用非默认基线时，在派发的 `scope.base_ref` 传已确认的引用，优先使用提交 SHA。预检不会切分支或加锁，正式建分支仍会检查远端冲突。相同的 `blocker_id` 表示阻塞条件相似，先排查再恢复。遇到网络错误，先用 `task_inspect` 确认是否已派发、是否有待记账回执。
- **微调后的评审**。对比上次独立评审的代码指纹。仅改分支名、Markdown 或 RST 文档、可识别的 Java 缩进与单行注释时可沿用原评审。业务变更先复评相关文件，基线不同或证据不足时复评完整需求差异。复测仍只取未通过用例，质量报告列出微调后需人工验证的范围。不会补改历史报告或审批记录。
- **测试分析**。按交接中的 `test_template` 和允许的检查项编写计划。保存后用 `result_template` 和第二步规则清单填报本轮用例。校验失败时，查看 `details.errors`，在原工具的 `plan` 或 `result` 里携带 `draft_id`，按 `id` 或 `rule_code` 补交更正行。缺少或重复 ID 的数组须整体重传。草稿仅在同一 Bridge 进程、同一次执行、同一阶段有效，最多保留 16 份，单份上限 1 MiB。草稿失效后重传完整对象。冻结计划不可改写，报告上传中断仍省略 result 续传。
- **诊断和用量**。派发返回本机知识库与接口工具的配置状态。配置存在不保证网络或账号可用。日志中的 `parent_call_id` 用于区分内部调用和外层重试。OpenCode 1.x 在记账时核实总指挥会话，按同一会话累计值更新，重复上报不累加。无法可靠归属时返回 `orchestrator_usage=unavailable`。同一主会话跨任务复用时不向第二条任务重复记账，建议一项需求单独使用一个主会话。最后一次同步后的消耗可能尚未统计。

### 单仓库专业化试点

更新后，在 PowerShell 中将 sample 替换成已配置代码根目录下的唯一 Git 仓库名。

```powershell
Set-Location D:\SpecHub
.\.venv\Scripts\spechub.exe pilot --repo sample
.\.venv\Scripts\spechub.exe doctor
```

命令校验本机角色文件和必读规范包后再保存。只影响默认技术栈中修改范围恰好为该仓库的后续派发，包括设计、开发、评审、测试分析和交付。需求分析阶段可能尚未确定仓库，沿用原流程。通过 `specialist_enabled` 和 `work_brief` 核对方法、规则与回执预检是否生效。专项回执预检用于设计、开发和评审。关闭试点使用 `spechub pilot --repo sample --disable`，已派发任务仍按原约定执行。
