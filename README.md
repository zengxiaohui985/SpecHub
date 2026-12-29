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
