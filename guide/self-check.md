# 用脚手架验证自身

## 验证流程

1. 从干净的源码提交运行 `sh test.sh` 或 `& .\test.ps1`。核对失败和跳过数量。Python、Git、Node、Shell 及 PowerShell 用于不同适配器与集成用例。
2. 运行 `python -B tests/validate_self.py`。脚本在全新临时仓库沿用来源仓库的 Git 对象格式，只取本机 HEAD，保留原有项目入口，先预览再安装，使用 [项目配置](self/config.json)、[产品范围](self/product.md)、[架构](self/architecture/current.md)、[模块](self/architecture/modules.md) 和 [规格](self/specs/current.md) 初始化真实基线。核对流程与平台检查、一个 Skill、三个生命周期和按需加载的规程、59 个安装文件、18 个控制项及干净工作树，保留来源的浅克隆边界，不将缺失的历史当成完整。输出来源 SHA、目标 SHA、维护策略与审计结果。副本不设置推送远端。
3. 需要中断接续或调度演练时，附加 `--keep` 和一个全新的仓库外目录。可用 `--test-window HH:MM` 设置副本的日巡检时间，按副本项目时区解释。该脚本不创建定时任务、不代批需求、不向托管平台写入。
4. Linux 环境运行 `python -B tests/exercise_ci.py`，验证本地文件协议下的四套平台作业。用 `python -I -B tests/probe_delivery.py` 验证脱敏的访问控制样本。该探针执行已入库的示例源码，只在受信环境使用。
5. 在 GitHub 检查 [Actions](../.github/workflows/check.yml) 的真实提交、各作业、系统版本及失败日志。Windows 验收需查看真实 Windows 作业。审批、退回和保护规则在获授权的仓库与分支独立验证。PR 中不能凭自行编写的候选工作流证明受保护合入。

## 验收边界

[49 项要求](acceptance.csv)中的编号用于测试追踪。自动化用例名包含对应编号。回放测试不代表生产身份或调度。对实际环境单独记录下列证据。

| 条目 | 还需核实的来源 |
|---|---|
| V05、V19、V29 | GitHub 与 GitLab 上实际身份、普通与组合合入、受保护规则、目标前移、审批撤销与退回时序 |
| V12、V36、V42 | 两种客户端在两台机器上，从已同步的任务分支和协调引用双向接续。记录每次是否需要额外提示 |
| V20、V21、V38、V41 | 任务登记回读、原生唤醒、仓库访问和通知。换主端、时区变化、失权时排查重复及遗漏 |
| V28 | Windows 上实际运行 PowerShell 测试，核对路径、锁、换行、中断恢复和结果 |
