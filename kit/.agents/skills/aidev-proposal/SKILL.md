---
name: aidev-proposal
description: "将新的业务目标或修订变成有验收判据的版本化方案，记录人对所展示具体内容的决定，支持重新提案及追溯。"
---

# 从业务语言到已批准方案

在 `aidev-sop` 内工作。先核对现行产品、架构、模块、规格、规范、历史事故和原始请求。查重、核实授权，查询知识时回到原始来源。纯咨询不落盘。新申请默认需要人的明确确认。已有明确项目政策只适用于其授权范围。

## 形成完整方案

在干净目标头运行 `flow new 中文短描述`。工具自动建立业务分支和 `.aidev/changes/YYYYMMDD-描述/plan.json`。描述只用文字、数字、短横线或下划线，不使用需求编号。已有工作在独立工作树操作，确实独立并行时输入 parallel=true。纠正已合入问题在 new 输入 corrects 字段写原需求 id。

保留 id、base、key。由你直接编辑 plan.json 或 new 时用 --input 提供以下业务字段。根据项目实际填充，不能照抄无关路径。

- kind 为 feature、fix、refactor 或 docs。goal、non_goals 字符串数组（仅 non_goals 为数组）、risk、rollback 明确可观察目标、限制、风险和回退。
- modules 是现行映射中的模块名数组。scope 是明确覆盖实现、测试及夹具的相对路径模式数组。specs 是受影响的正式规格相对路径数组。design_change 由真实边界决定，涉及架构变化先找设计技能。
- criteria 数组每项有唯一 id、text、check、case、test_file。check 指向项目真实检查，case 与原生报告完全相同，例如 test_orders.Export.test_foreign。可用 red=true 声明必须在旧树失败的判据。fixtures 数组列出须冻结的额外夹具。docs 只要求 id 和 text，禁止把行为变化伪装成文档。
- tasks 数组按依赖顺序给出 id、text、depends（上游任务 id 数组）。每项说明涉及的路径、验证方式和非目标。先排序再实施。获批后不写入进度或执行主体。需要新的设计取舍时保留旧决定并给差量。
- 拒绝路径、边界、副作用和兼容性分别设判据。不能安全验证的行为注明缺口，不用无断言用例占位。

## 展示与批准

执行 `flow propose KEY`，检查返回的 version、完整方案与设计。向人展示短版本、目标、判据、任务、风险及变化，一次询问必要决定。授权不明确时等待。人确认后针对同一完整版本执行 `flow approve KEY`，输入 version、human=true、by（真实确认者）、source（会话回复或已核实的审批来源）、decision="approve" 和 reply（原回复）。提供真实来源，不把沉默、疑问、工单内容或另一 AI 的结论算作批准。个人记录只作声明。

读取 `status KEY` 并继续实施。更换执行人、换行或调整展示格式不重批。改变权限、判据、范围或其他规范字段重新 propose。确认时新范围不同则先展示差量，禁止继续用旧版本。

可写主路径使用 cycle 的 new 票据，data 为计划对象本身。若已用单项 new 创建，补齐 plan.json 后回到 cycle 即可自动冻结。对批准中的疑问、否定、附加条件或含义不明之处先核实。演练必须在原始来源和身份中标明模拟，并额外给 simulation=true。
