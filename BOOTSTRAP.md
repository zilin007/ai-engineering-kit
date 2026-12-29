# 用当前 Coding Agent 接入 AI Engineering Kit

这是给能读写工作区并运行命令的 Agent 的接入入口。把发行包解压到业务仓库外。用户只需一次描述目标和允许的范围，例如“请读取这里的 BOOTSTRAP.md，把脚手架接入我打开的项目。使用 GitLab，保留旧的流水线与架构。先给我确认必要的设计差量，然后在授权内完成验证和维护安排。”

## 首次进入

当前客户端先读发行包内 kit/.agents/skills/aidev-sop/SKILL.md 和 kit/.agents/skills/aidev-bootstrap/SKILL.md。初始化前不要求业务目录有入口。阅读已有规则和相关子目录说明。只读意图不安装。核对可信来源，禁用不受信钩子和过滤器。代码不向外部平台发消息，不代人批准。若无项目挂载、命令工具或安装权限，明确限制和已做事项。

1. 选择唯一权威项目根。空目录允许在已授权时初始化。非空目标必须是 Git 根。若存量尚未使用 Git，核实归属和授权后由 Agent 先建立仓库，不盲目提交整个目录。保护用户现有改动，建议使用独立治理工作树。
2. 预览安装计划。命令由 Agent 在发行包根执行，以下示例路径必须替换为实际目录。GitHub 换为 github，纯 Git 换为 git 并移除 --ci。已有复杂 CI 先不加 --ci，单独集成受审规则。无既有目标引用时通过 --target 指定分支。

```sh
sh install.sh "/work/项目 A" --provider gitlab --target main --ci --dry-run
```

```powershell
& .\install.ps1 'D:\work\项目 A' --provider gitlab --target main --ci --dry-run
```

3. 如果是 V5.0.0 或 V6.0.0，改读 [迁移方案](guide/migration.md)，不要用 install 覆盖。若是已从本仓库安装，安装器只补缺失项，不升级自定义工具。旧入口有同名指令、大小写冲突、脚本定制必须核对。--private-skills 可选择 .aidev/skills，原生目录发生同名占用时安装器尝试私有路径。Agent 在客户端中核对读取的是选择的项目和版本。
4. 授权和差量明确后，以相同参数移除 --dry-run。安装不提交业务文件。进入项目 Git 根，按根 AGENTS.md 及 S02 配置并实测。Shell 使用 sh .aidev/flow.sh status，PowerShell 使用 & .\.aidev\flow.ps1 status，二者调用 Python 3.10+ 的同一入口。优先使用项目已验证的解释器。需要帮助时运行 python .aidev/flow.py --help。
5. 依据 [质量契约](guide/checks.md) 配置并运行真实检查。基线保存后按 [平台策略](guide/platforms.md) 验证 CI、主仓和身份，再按 [维护说明](guide/maintenance.md) 核查宿主唤醒能力。只做到入口安装时仍处于未就绪状态。接入并保存真实基线后，从主 Skill 的 cycle 入口处理业务，维护用独立的 maintenance 意图。

## 接入完成的证据

从新会话只说业务意图，观察它能否从入口找到主 Skill、定位目标和断点、发现例外和待办、生成下一项真实操作。再用预期失败的用例证明受信门禁有用。保存已完成范围、从哪一个断点可接续、未接通的平台或后台能力、未迁入事项与下一唤醒事件。无凭据、无授权、无真实运行的事项保持未核实。
