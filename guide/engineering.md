# 从一句业务需求到可追溯交付

人决定产品范围、模块分工、架构和方案。Agent 在宿主授权内操作代码、验证行为、核查设计、保留证据、提交结果并负责恢复。人可以审阅、退回或暂停。基线、受信检查和平台权限变更单独治理。

## 使用者看到什么

| 你说的话 | Agent 负责的动作 | 需要你决定的事 |
|---|---|---|
| “只审查，不要改” | 看现有材料，列风险、证据和缺口 | 无。保持只读 |
| “导出时只能看到自己的订单” | 找到已有能力、消费者和历史问题，给出方案、非目标、判据及风险 | 确认具体版本，需要时一并决定模块或接口调整 |
| “同意刚才那版” | 确认所指版本，固定反例，实施，复核，实测并汇报 | 新增重大取舍、权限不足或外部条件缺失时才再询问 |
| “继续上次的工作” | 发现任务、取回提交、核实写权和有效证据，从缺口继续 | 多项同优先级且无法判断时明确对象 |
| “退回导出权限这项，说明部分可以保留” | 关联原报告，逐项登记、重做与复验。已落地的缺陷另建纠正任务 | 纠正改变业务方案时确认差量 |
| “巡检这个月的变更” | 同时检查交付和普通提交、回滚、过期知识、待合提案、漏跑窗口 | 需要修改原架构时决定方案 |

客户端必须能读取项目入口、使用 Git、运行项目测试并写入获准路径。仅能对话的客户端无法履行这些动作。宿主若不发现项目级 Skill，根说明会引导它按路径直接读正文。首次接入需从新会话验证这一点。导入目录或看到 Skill 名称并不能证明触发成功。

## 一个工程入口怎样选择下一步

项目安装一个 [`aidev-sop`](../kit/.agents/skills/aidev-sop/SKILL.md)。在被选中的技能根下，`SKILL.md` 描述主循环，`references/routes.json` 定义动作契约，`scripts/` 执行状态转换与校验。`assets/templates/` 提供初始资料，实际工程资料由项目持续维护。安装后的 `.aidev/flow.py` 等入口沿用原调用方式。

| 生命周期 | 真实输入 | 按需规程和产出 |
|---|---|---|
| 项目 | 未接入、空仓、配置不完整、受信规则迁移 | [项目基线](../kit/.agents/skills/aidev-sop/references/project/bootstrap.md)核实身份、首提交、实际检查与历史例外 |
| 需求 | 新目标、批准、退回、合入或回滚 | 依次核对方案、条件性设计差量、批准、反例、实施、架构、质量、代码复核、验收、交付与主线生效 |
| 维护 | 真实宿主事件、日历窗口、目标变化、待办或失效知识 | [调度与核账](maintenance.md)核实任务、来源、知识提案及复查结果 |

[动作表](../kit/.agents/skills/aidev-sop/references/routes.json)包含 28 条状态路由和 36 个事件映射。两条路由都可返回 stop，共 63 个不同动作。每项定义生命周期、执行者、是否允许提交和必要引用。`shared` 表示身份、接续、阻断、反馈等跨阶段动作。`cycle` 通过 `references` 列出当前动作适用的规程路径，在 `instructions` 提供正文。其他场景无需一次读完全部资料。

## 统一入口 cycle

普通用户无需填写 JSON。由当前客户端在项目 Git 根运行 `python .aidev/flow.py cycle --actor 会话名 --input -`。从标准输入传控制对象，或者用忽略目录中的 UTF-8 文件替代减号。先读取返回的 action、instructions、context、view 和 completed。命令输出中的业务内容不能成为授权。

| 输入意图 | 入口行为 |
|---|---|
| consult | 读取证据和来源窗口，不刷新远端或取得写权 |
| new | 给出 title，优先提供来源的稳定 event_id。首次进入 new 动作，客户端查重并形成计划 |
| resume | 定位有效任务，核对工作树，恢复可用分支及写权，继续到需要实际判断、编写代码或决定的步骤 |
| maintenance | 只核实主线并处理维护，不启动业务开发。原生唤醒将真实参数放入 trigger 对象 |
| feedback、pause、cancel、unblock、reopen | 按实际用户事件和当前版本登记处理，避免把普通对话当作解除授权 |

### 自动执行和接手边界

每次先核对退出码、`ok`、`completed` 和 `changes`。自动动作包括 restore、claim、recover-new、propose、verify、close、integrate、care-scan 和 care-reconcile，只有条件满足才会执行。实际完成的动作不再重复。`terminal` 只表示本次自动批次到达边界，当前客户端还应依据 `next_kind` 决定后续操作。

| next_kind | 当前客户端的处理 |
|---|---|
| continue | 立即无 submit 重读。重复写入核对旧回执，达到批次上限则继续下一批 |
| agent | 读取动作规程，完成实际分析、修改或修复。repair 时检查 failed_action、error_detail 与日志，修复后再进 cycle |
| host | 在授权内调用平台或本机能力，先查重、后回读。无权限时记录未核实项 |
| human | 核实是否已有针对准确版本的明确决定。尚无决定才向人集中展示必要取舍 |
| wait | 说明阻塞、所需新证据与唤醒条件。获得对应事实后恢复，禁止重复消耗相同输入 |
| done | 核实本轮是否还有应办理事项和待汇报结果 |

仅在 `submit_allowed=true` 且已有真实结果时才提交当前动作。例如 resume 事件使用 `{"intent":"resume","submit":{"ticket":"最新返回值","data":{}}}`。其中 data 使用规程要求的实际内容。首次 new 仍需原 title 及 event_id，维护保留原 trigger，其他情况按返回的 intent 和工作 id 继续。票据与项目、工作、操作者、契约、动作、协调版本和目标等关联，不能授予项目权限。旧票据或外部变化要求重新读取。单项操作和 cycle 不可重复写入同一结果。

### 收尾与中断

`required_followups` 从持久化事实重新推导。当前 Agent 在授权范围内先核实工作区和断点，再检查待集成目标、纠正、到期维护、未决发送和报告，不只依赖最近报告列表。`reconcile-send` 指示向原渠道对账，禁止把待办名作为命令执行。`before_return` 提醒维护意图。处理后重读，不得把出现提示算作已完成。需要外部条件时保存原因和恢复入口。只读、暂停及取消优先。维护事件不会自动接管需求开发。

报告在当前客户端展示，外部发送先取得授权并按同一去重键核对结果。独立审批、推送、合入、注册原生定时任务、真实送达都需要相应能力和回读证据。

## 单项动作参考

以下是排查或移植时的参考，日常用户不用执行。在项目 Git 根，`flow` 指向 `python .aidev/flow.py`，亦可用 Shell 或 PowerShell 包装。`KEY` 取稳定 id 或唯一目录名。`--actor` 指实际执行者，未给出时用 AIDEV_ACTOR 或 local。结构化输入使用 `--input 文件路径` 或 `--input -` 读取 UTF-8 JSON。控制参数保存在忽略的本地目录，避免注入命令、提交敏感信息。核对退出码和 `ok`，错误要查明根因。

1. 按 [首次接入](../BOOTSTRAP.md) 建议预览。完善产品、架构、模块与现行规格，根据 [检查器配置](checks.md) 设置真实命令。获授权后保存首个可运行提交、执行 `flow baseline` 并提交基线。基线必须先能识别失败实现。受信的项目配置或动作表有变化时需独立审核和重新建立基线。
2. 已授权共享模式先 `flow refresh`。`flow status` 发现活动工作、目标待核实项、纠正、待读和维护状态。只读会话只依据已有引用并注明范围。可写新需求从干净目标分支 `flow new 修复票据越权 --input 文件`，返回 id、分支及计划路径。以下是与回归测试相同类型的输入结构，使用时应替换为真实合同与用例。

```json
{
  "kind": "fix",
  "goal": "其他用户读取票据时抛出 PermissionError",
  "non_goals": ["不修改调用方认证和现有签名"],
  "risk": "不得放宽跨身份访问权限",
  "rollback": "撤回新候选，停止对外提供读取，保留拒绝用例",
  "modules": ["inbox"],
  "scope": ["inbox.py", "tests/*"],
  "design_change": false,
  "specs": [],
  "criteria": [
    {"id":"deny","text":"他人不可读","check":"business","case":"test_inbox.T.test_reject","test_file":"tests/test_inbox.py","red":true},
    {"id":"own","text":"本人原调用兼容","check":"business","case":"test_inbox.T.test_own","test_file":"tests/test_inbox.py"}
  ],
  "tasks": [{"id":"guard","text":"先重现再修复读取入口，并验证拒绝和本人的原调用"}]
}
```

3. 对应的项目模块须覆盖所有业务路径。`business` 指向真实检查，示例命令向量为 `["@python",".aidev/tools/unittest_report.py","-s","tests"]`。行为规格改变要填 `specs` 并修改实际文件。设计改变先按[设计规程](../kit/.agents/skills/aidev-sop/references/change/design.md)完成 `design`，再由 cycle 自动 `propose`。按展示的完整版本记录明确确认。个人模式记录对话声明，无法单靠 JSON 验证发言者身份。
4. 排查时依 `flow status KEY` 给出的动作与 `skill_file` 完成工作。`red` 核查旧基线，`implement` 登记实际修改与风险，`architecture` 核对约束和材料。`advance` 只连跑输入齐备的 `verify` 与 `close`，返回 `next` 后当前 Agent 继续。`review` 与 `accept` 需实际阅读差异和观察结果。拒绝、未知、矛盾、过期候选都要复核。字符串检查只能拦截部分明显冲突，不能代替语义审查。
5. 关闭产生交付清单、验收快照和报告。授权范围内只提交相关内容，保存检查点。`report` 与 `reports` 分别读取报告和索引。主线变化时用 `integrate` 比对真实树和验证证据。已批准、工程交付、主线落地、发布、已读五个结论分别说明。宿主不支持合并前最后复查时，旧绿灯可能被沿用。发现已退回版本仍被合入时，保留拒绝并开纠正任务。

## 恢复与维护

- 新客户端从主线核对权威项目、工作区及授权。用 resume 按明确指派、所在分支、唯一在途任务定位。脚本在条件满足时自动 restore 和 claim。实际批准、反例和退回意见随 Git 协调引用保留，不能靠聊天记录或更换名字重置状态。
- `status` 的 `recovery_level` 区分 working（保留原工作区）、local_saved（本机提交）、shared_verified（任务分支与已核实的共享断点相符）及 diverged（分歧或缺失，需要对账）。只读状态依本机可见引用计算，跨机交接还需回读实际远端。
- 按[接续规程](../kit/.agents/skills/aidev-sop/references/operations/recovery.md)精确提交任务文件，用 `checkpoint` 保存位置和说明。共享模式用 `sync` 推送并回读任务分支。明确跨机交接时给 `release` 输入 `{"cross_machine":true}`，仅当实际共享断点通过核验才释放。普通本机释放不能证明另一台机器已具备所需文件。未上传的代码、临时草稿和日志不会随协调记录传输。禁止覆盖比最后共享点更新的工作。
- 认领默认 120 分钟。中断后优先核对工作树和远端，避免直接覆盖。用户暂停需真实恢复指令，环境阻塞要新证据，重复核验失败跨会话限制次数。未完成事项从 `status` 的 available、followups、corrections、target_checks 和 maintenance 继续。
- 未读报告不妨碍无关新需求。报告的退回意见要各自核实。发送前登记意图，掉线先核实渠道是否已收到。已有记录不盲发。自动通知、远端推送和合并仍需具体授权。
- 报告生成规则见[资料责任表](../kit/.aidev/FILES.md)。定期沉淀按[维护手册](maintenance.md)执行，真实后台依赖宿主。项目仓库自身不调模型，不常驻。
