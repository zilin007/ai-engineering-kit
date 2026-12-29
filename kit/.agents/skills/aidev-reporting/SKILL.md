---
name: aidev-reporting
description: "向用户报告验收、交付、合入和巡检结果，按版本跟踪真实阅读、退回、纠正验证及归档。"
---

# 汇报与反馈

先遵循主技能的授权范围。`flow reports` 查看版本、送达记录和逐项问题，`flow report KEY` 获取需求结果，也可在 --input 指定 rid 读取对应维护报告。人提出疑问只解释，明确指出漏项或拒绝才登记退回。绝不能假设用户同意发布、已读或批准方案。

1. 向用户先给结果，逐项判据和实际依据、跳过项、模块或规格变化、复核等级及未完成项。说明本地交付、平台合入、上线各自证据。维护结果报告扫描范围、覆盖缺口、落地与尚在提案的知识、定时健康。无变化且健康时静默，不让用户再执行命令。
2. 对授权的真实发送只提交一次 `send-intent`，输入 rid、channel（准确目标及渠道）。仅返回 send=true 才在真实渠道发送。查看 result.operation.key 对应的去重键。发送前先复核版本、授权及目标；发生中断先回读。`send-result` 输入同一 rid、channel、key、proof 和 state（shown、confirmed 或 unknown）。明确未发出才提供 not-sent 与 verified_absent=true，按原键补发。仅在当前会话答复时以实际展示为准，禁止提前登记已送达。读者明确签收后才用 receipt，提交 rid、reader、proof。上述动作均由当前宿主执行。
3. 每个独立问题分别执行 `feedback`，输入 rid、text、source（具体意见出处）、blocking（布尔值）。原判据未完成或误报是阻断，普通建议不阻断，新范围交 S04。按返回的 issue.id 追踪。业务阻断使用 `triage KEY` 输入 id、plan 分派，修复回 S06。重验后 `resolve KEY` 输入对应 id、fix、proof，原问题确有撤销依据才允许 withdrawn=true 并提供 source。另一个问题不随之消失。
4. 已生效交付保留历史，由 S04 以 corrects 关联新工作。纠正任务重新验收后以 `link-correction 新KEY` 提交原问题 id 和 proof，核实新提交在目标生效才结清。普通意见或维护项用 `resolve-comment` 提交 id、fix 和实际 proof。不得用新的报告编号绕过阻断。
5. 用户未读不妨碍下一需求。已读、无挂起意见且满足保留期才从活跃视图归档。保留原文和证据，清理前确认保留要求。反馈处理完成将剩余问题及下一唤醒事件交回主技能。

## 保留与日志复查

定期巡检或查询保留要求时读取 `flow reports` 的 active、archived 以及 log_review.due。项目配置 archive_days 默认 180，log_review_days 默认 30。逾期日志按实际证据保留与组织规则处理，先核实已有可复验记录，禁止仅按日期删除。未决争议、事故调查或另有保留要求时，在授权内执行 `flow report-hold`，输入 rid、hold 布尔值、source 与 reason。解除也必须说明来源与理由，回读 history。报告及 Git 历史保持原样。

反馈可提供 criteria 数组关联原报告的具体判据。核实一致性后逐项 triage 和 resolve。纠正工作用 link-correction 关联每项已专门复验的问题，再关闭，原问题仅在目标实际通过后结清。主线效力变化有独立 integration 报告，版本不替换原交付。

## 已有 GitLab MR 时收到阻断意见

每项阻断先在项目内登记并停止合入。若已获外发授权，核实目标项目强制解决全部讨论，查重复后将每个问题关联到可解决且未解决的讨论或受信强制检查，并回读实际状态。普通留言、撤回批准及旧绿灯都不能证明平台已阻断。没有权限或无法验证时向用户报告仍可能合入的风险。仅在取得复验证据及授权后解决对应讨论，最后回读其余问题、目标和头提交。误合入立即进入纠正流程。核实项目策略是否启用 `only_allow_merge_if_all_discussions_are_resolved`。
