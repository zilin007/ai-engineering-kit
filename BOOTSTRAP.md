# 用当前 Coding Agent 接入 AI Engineering Kit

这是给能读写工作区并运行命令的 Agent 的接入入口。把发行包解压到业务仓库外。用户只需一次描述目标和允许的范围，例如“请读取这里的 BOOTSTRAP.md，把脚手架接入我打开的项目。使用 GitLab，保留旧的流水线与架构。先给我确认必要的设计差量，然后在授权内完成验证和维护安排。”

## 首次进入

当前客户端先读发行包内唯一的 [aidev-sop](kit/.agents/skills/aidev-sop/SKILL.md) 和[项目基线规程](kit/.agents/skills/aidev-sop/references/project/bootstrap.md)。初始化前不要求业务目录有入口。阅读已有规则和相关子目录说明。只读意图不安装。核对可信来源，禁用不受信钩子和过滤器。代码不向外部平台发消息，不代人批准。若无项目挂载、命令工具或安装权限，明确限制和已做事项。

1. 选择唯一权威项目根。空目录允许在已授权时初始化。非空目标必须是 Git 根。若存量尚未使用 Git，核实归属和授权后由 Agent 先建立仓库，不盲目提交整个目录。保护用户现有改动，建议使用独立治理工作树。
2. **先识别已有安装**。从旧 Git 安装或早期试验包升级时，先按[迁移规程](guide/migration.md)使用 `upgrade.sh` 或 `upgrade.ps1` 预览。已有安装未完成的工作、暂停、未生效交付、未决创建及已开启的维护窗口要先按原授权核实。保留原工作树，不用取消或伪造完成来强行切换。旧任务切换需按原 job、native_id 查重，授权更新原生任务并回读新正文和代次。
3. 仅首次接入或同一布局补缺时预览安装计划。命令由 Agent 在发行包根执行，以下示例路径必须替换为实际目录。GitHub 换为 github，纯 Git 换为 git 并移除 --ci。已有复杂 CI 先不加 --ci，单独集成受审规则。无既有目标引用时通过 --target 指定分支。

```sh
sh install.sh "/work/项目 A" --provider gitlab --target main --ci --dry-run
```

```powershell
& .\install.ps1 'D:\work\项目 A' --provider gitlab --target main --ci --dry-run
```

4. 核对冲突、实际路径及团队入口的受管理段。默认使用 `.agents/skills/aidev-sop/`。同名占用时安装器尝试私有根，也可主动指定 `--private-skills` 使用 `.aidev/skills/aidev-sop/`。不要并排维护两套正文。检查客户端读取的工程包、`project.json` 中的 skills 根和兼容启动器是否一致。
5. 差量与权限明确后用相同参数移除 `--dry-run`。安装器不创建业务提交。它将 `assets/templates/` 的初始资料放入 `.aidev/`，保留既有团队资料。项目根的 `AGENTS.md` 等入口指向唯一工程包。首次安装后仍需建立基线。
6. 在业务 Git 根运行 `sh .aidev/flow.sh status` 或 `& .\.aidev\flow.ps1 status`。二者沿用 `python .aidev/flow.py` 兼容入口并加载包内运行时，需 Python 3.10+。先确认架构与模块分工，再按[质量契约](guide/checks.md)设置真实检查、验证拒绝路径并保存获准文件。空仓先创建最小可运行的首提交。执行 `python .aidev/flow.py baseline`，核实结果、基线文件和未通过项，按授权保存治理变更。
7. 按[平台策略](guide/platforms.md)验证 CI、权威目标及身份。按[维护说明](guide/maintenance.md)核实宿主能力。回到 [cycle](guide/engineering.md) 恢复原业务意图。到期维护使用 maintenance 意图，维护唤醒不自动接手其他需求。

## 文件与规范验收

先核对 [文件责任表](kit/.aidev/FILES.md)，再把企业开发、测试、验收要求合并到项目的三份规范。按[检查与复核说明](guide/checks.md#如何逐项管理工程资料)关联已有命令和需要逐条判断的规则。基线前核实所有安装文件均已纳入 Git，本机目录保持忽略。通过只读审计检查规范是否仍沿用通用模板。报告组织能力缺口，不把接入成功解释为生产授权。

## 接入完成的证据

从新会话只说业务意图，观察它能否从入口找到单个工程 Skill、定位目标和断点、发现例外和待办、生成下一项真实操作。再用预期失败的用例证明受信门禁有用。保存已完成范围、从哪一个断点可接续、未接通的平台或后台能力、未迁入事项与下一唤醒事件。无凭据、无授权、无真实运行的事项保持未核实。
