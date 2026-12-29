# 工程资料责任表

本文路径以仓库根为准。不要手改协调数据来跳过阶段。业务源码、部署、构建和原有规范继续沿用项目约定。没有发生的需求、审批、知识和报告不提前造空文件。

## 受信入口与基线

| 文件 | 初始建立和更新权限 |
|---|---|
| `AGENTS.md`、`CLAUDE.md`、`GEMINI.md`、`.github/copilot-instructions.md` | 安装器追加受管理的短引用。保留用户原规则。更换技能根、工具版本或宿主时检查解析顺序 |
| `.agents/skills/aidev-*/SKILL.md` 或 `.aidev/skills/aidev-*/SKILL.md` | 一套 13 个正文。主 Skill 的 `references/routes.json` 定义动作优先级、条件、责任和恢复策略。治理升级单独部署 |
| `.aidev/project.json` | 安装时生成项目标识。S02 维护真实主仓、目标分支、模块、时区、检查、审批、认领和共享能力。不得写令牌 |
| `.aidev/product.md`、`architecture/current.md`、`architecture/modules.md` | S02 用真实范围和经人决定的架构替换接入提示，未完成不能建立基线。后续设计差量经确认，由 S06 更新受影响现行文档，S07 复核 |
| `.aidev/architecture/decisions/日期-描述.md` | 设计改变时按需求目录名新增决定，保留备选、影响与回退。后续决定引用旧决定 |
| `.aidev/specs/*.md` | 由 Agent 对照已确认行为初始化。也能按计划引用已有规格。功能变化和规格修正与代码一并提交 |
| `.aidev/standards/*.md` | 开发、测试、验收底线。S02 与已有规范合并。强制约束需映射到检查、模块边界或明确的人工依据 |
| `.aidev/policy/maintenance.json` | 周期策略、批次和静默行为。修改后重新核实宿主主端和下一次触发 |
| `.aidev/baseline.json` | 在人确定的接入范围内由 baseline 写入真实历史检查、环境与受信配置指纹。强制规则、工具链和历史例外变化需独立治理 |
| `.aidev/migration-v5.json` | 仅在迁移时存在。保留旧目录、分支、活动工作和反馈处理依据，逐项复查，不自动沿用旧批准和通过状态 |

## 动态业务内容

`.aidev/changes/YYYYMMDD-需求描述/` 使用日期和可读短标题。稳定身份保存在文件中。

| 文件 | 产生者 | 何时修改 |
|---|---|---|
| `plan.json` | S04 通过 new 建立草稿 | 获批版本保存在协调记录。目标、判据、风险或权限有实质变化时产生新提案 |
| `design.md` | S05 在存在设计差量时建立 | 当前备选和决定，随规范性变化重新确认。纯工程执行状态不写在这里 |
| `evidence/vN.json` | S10 关闭时从实际过程封装 | 包含批准、原反例、任务结果、架构、检查、复核和验收。新版本追加，不覆盖 |
| `delivery.json` | S10 生成当前交付清单 | 绑定版本、候选及材料摘要。未合入的修订保留历史证据，已合入问题另建纠正任务 |
| `.aidev/reports/delivery/需求名/vN.md` | S10 关闭生成，S13 核实并汇报 | 结果有变化追加新版本，禁止把原报告重新解释为已发布 |
| `.aidev/knowledge/cards/*.md`、`.aidev/reports/maintenance/来源/v1.md` | S12 生成来源明确的独立维护提案 | 复核并落地前不作为生效知识。更新、替代和退役保留历史及关联依据 |

## 协调、缓存与工具

- `aidev-meta:state.json` 独立 Git 引用。每次成功写入生成单父版本。work 保存认领、暂停、检查点、批准和证据。care 保存调度回读、巡检范围、未处置项、知识来源与提案。reports、receipts、issues 和 effects 分别保存报告、回执、逐条意见及送达对账。工作进度由有效证据计算，不用手工编辑阶段表。读取最新情况优先使用 status、reports、care-status 与 care-audit。
- `.aidev/local/` 为当前工作树的忽略目录，存检查日志、待输入草稿和本地认领资料。交接先同步实际业务文件。建议每 30 天检查日志的可清理性，关键凭据、未办任务和有效写权不得误删。已读、无挂起问题的报告默认 180 天后从活跃视图归档。归档不删除版本库历史。
- `.aidev/flow.py` 是统一入口。flow.sh、flow.ps1 及 tools/python 包装选择解释器。common 处理文件、Git 和锁。engine 计算事实并维护业务证据。verify、checks_run 和 tests 报告适配器负责实际运行。gates、guard、forge 对应目标树、受信策略和托管平台。care、tools/knowledge 与 reports 维护沉淀与汇报。上述工具变化均应单独评审。
