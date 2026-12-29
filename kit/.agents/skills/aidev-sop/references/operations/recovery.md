# 从实际断点接手

## 先定位，再认领

1. 只读咨询不切换分支。可写会话核对项目身份、权威目标、可见引用及用户工作区，授权共享时刷新协调记录。依次用明确指派、当前分支、唯一活动工作定位。标题与日期相同也可能属于不同工作，无法唯一确定才询问。
2. 从 `flow status KEY` 核对 working_branch、checkpoint、last_shared、epoch、holder 和当前目标。resume 可自动 restore 与 claim。仅在干净工作树切换或快进。未提交修改或分支分歧时保留现场，按授权使用独立 worktree 排查。禁止 reset、删除用户文件或抢占有效写权。本机未决新建草稿只能在原工作树和相同基线核实。
3. 确认新的 actor、有效写权和代次后，重读批准、反例、已做修改、失败、反馈及报告。换端不改变原批准、暂停或重试预算。核实上次推送、消息、提案和定时任务是否实际完成，结果未知先对账。按有效证据从首个缺口继续，不能靠旧聊天重建虚假成功。

## 保存与交接

会话内在认领到期前由你执行 `flow renew KEY --actor NAME`。重要写动作记录当时的 HEAD 和工作树状态。方案冻结、反例成立、分步实施、审查验收、关闭及交接前检查现场，按授权精确选择本任务文件提交。执行 `flow checkpoint KEY --actor NAME` 可附 `{"note":"实际进度和剩余事项"}`。更动协调记录后须重新读取 cycle 获取当前票据。

| recovery_level | 实际可恢复范围 |
|---|---|
| working | 有未保存修改，需保留原工作区 |
| local_saved | 已有本机提交，不能承诺跨机器恢复 |
| shared_verified | 同一任务分支及提交已共享并回读核实 |
| diverged | 版本分歧或不一致，先保留双方内容再对账 |

已有共享授权时执行 `flow sync KEY --actor NAME`，复核远端正确分支及提交。交给另一台机器时，在完成提交和同步后用 `flow release KEY --actor NAME --input -` 输入 `{"cross_machine":true}` 强制核实。普通本机 release 仅释放写权。无共享权限或中断时报告最后核实的共享提交、更新的本机进度和缺口。不能用旧 last_shared 静默覆盖更新现场。等待旧认领失效或正常释放后才可接手。

## 暂停、取消和变更

- `pause` 输入 kind、reason、wake，用户暂停用 user，环境阻塞用 environment。`unblock` 必须匹配原 kind 和具体 proof。用户暂停还要 `human=true` 与真实 source。环境恢复要提供实测 check、`result="passed"`。重试阻塞 retry 要有改变的输入或未曾用过的 new_evidence。断点、普通说明或换端都不能解锁。
- `cancel` 和明确重开尚未合入工作的 `reopen` 均提供真实 source。已生效的问题另建关联纠正需求。
- 目标前移时先核对差异及原约束。在授权内把新基线安全纳入任务分支，`rebase-plan` 提交 proof，重新固定反例并复验。出现实质设计或范围变化时先提交人确认。
