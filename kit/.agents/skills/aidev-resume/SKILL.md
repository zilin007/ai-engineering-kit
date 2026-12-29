---
name: aidev-resume
description: "新会话继续开发、初始化现场、接手任务、保存断点、暂停、解除或取消时定位并保护原始工作。"
---

# 核实现场并接续

遵循主 Skill 的信任、权限及只读规则。读 `flow status` 与 Git 的实际分支、工作树和可见引用。共享模式在授权内 `flow refresh`。核对项目身份与权威目标，依次用明确指派、当前分支、唯一活动任务选择。相同日期标题可能不是同一版本，优先使用稳定 id。多个候选无法区分才询问。旧版迁移任务按清单还原，不沿用其绿色结论。

## 取得写入权

1. `flow status KEY` 后核对 working_branch、checkpoint、epoch、holder 和实际目标。必要时 `flow restore KEY`，它只对干净工作树切换或快进。存在不明改动或另有任务时，在获授权路径创建独立 git worktree，禁止 reset、清理用户文件或覆盖未提交内容。
2. `flow claim KEY --actor NAME`。先前会话有有效认领时不替换。取得新代次后核对有效批准、反例、已完成修改和报告。失败测试可在隔离版本重放。更新操作者时不要修改业务批准。核对上次是否已完成外部副作用，尤其是分支推送、消息和定时任务。
3. 按 `flow status KEY` 继续；不需要人再说继续。每次提交前核对差异及保护范围，重要步骤先在授权内明确选择任务相关文件提交。`flow checkpoint KEY` 可附 `{"note":"实际结果和待办"}`。它保存说明和当前提交位置，未提交改动仅原工作区可见。
4. 若项目 coord_remote 已授权，先保存任务提交，执行 `flow sync KEY`，检查 shared 与远端实际版本。明确交接前运行 `flow release KEY`。突然中断要核对最后成功位置，已到期的写权可重新认领。没有远端的本机模式不得承诺跨机恢复。

## 停止与恢复

- 用户叫停使用 `pause`，输入 kind=user、reason、wake。环境阻塞用 kind=environment。普通 checkpoint 不解除。`unblock` 必须匹配原 kind 和具体 proof。用户暂停还要 human=true 和真实 source。环境必须实测恢复。重试阻塞 kind=retry 需变化后的输入或 new_evidence，不能凭新会话清空重试预算。
- 取消 `cancel` 和明确重开未合入工作 `reopen` 均提供 source。主线前移先核对增量和原约束，在任务分支按授权安全纳入新基线，`rebase-plan` 提交 proof，并重新固定反例和复验。涉及实质变化走新方案。已生效交付发生问题单独关联纠正任务。
- 核实无法恢复的未同步部分，记录可恢复的最后提交、环境和缺口；不得伪造旧会话的操作。将工作 id 和下一步返回主流程。

会话内在认领到期前使用 flow renew KEY 延长有效写权，不改变原批准。流程会在重要写动作后自动记录当时的 HEAD 和工作区是否干净。未提交部分需在授权内选择文件保存。对照 checkpoint、last_shared 与实际远端，发现已前移就先核对和接续。环境类 unblock 必须附实测 check、result=passed 和 proof。重试解除不能再次使用同一份 new_evidence。
