# 复核候选与人批准的边界

依据 `.aidev/standards/development.md` 的 DEV-01 至 DEV-05 核对路径、接口、数据边界、依赖及恢复策略，对照 TST-04 复查消费者。证据以真实路径或用例 ID 开头，再注明适用编号及结论。记录实际观察，勿以编号代替核查。

先遵守项目入口和 `aidev-sop`。只读审查只读取现有文件、Git 和已授权的只读证据，直接返回结论，不生成输入、运行有副作用的检查或触发巡检。正式 architecture 动作需确认对象、授权及有效认领。复核期间不得直接修改候选。给出有依据的判定，不能为完成阶段伪造同意。

## 从代码推回约束

1. 从 `.aidev/changes/KEY/plan.json` 和批准记录定位唯一基线 BASE，核对标题、规范范围、模块、判据、规格、设计影响和执行资格。读 `.aidev/project.json`、`.aidev/architecture/`、相关现行决定、受影响规格及适用规范。遇到目标前移、分支错误或权限改变，先返回 cycle 重算。
2. 查 `git diff --name-status --no-renames BASE --`、`git diff --no-ext-diff --no-textconv BASE --`、`git ls-files --others --exclude-standard`。检查新文件正文、删改、依赖、映射、子目录指令、配置和迁移。将受影响路径对应到模块、批准范围及真实写入目标，注明漏报、未知归属和缺失的外部消费者。跳出业务范围的规则修改必须单独治理。
3. 沿真实调用链抽查上下游、拒绝路径和副作用。逐条对照数据所有权、依赖方向、身份来源、写入权、幂等性、API 和序列化、回退及旧消费者行为。关键约束列出“原约束 → 当前证据 → 影响 → 判定”，附实际相对路径、符号、用例 ID 或已核实的外部证据。不能仅引用“代码已读”“测试通过”。
4. 从实际接口比较出发验证兼容性。例如旧函数使用关键字调用，须重放原参数名，不能只测位置参数。工具会识别部分 Python 公共签名删除、改名和强制参数变化。动态调用、数据库权限及其他语言依赖真实消费者检查。sensitive、跨业务模块或已批准不兼容变更需要配置 `kind=consumer` 或 `kind=contract` 并在记录里列明。相关检查将由 verify 自动执行，不可用已有故障例外豁免。没有可靠证据时不得写通过。
5. 对照受影响规格逐份核实内容。新增行为、设计变更的 `specs` 必须逐项真实更新。获批设计变化要更新至少一份受影响的 `.aidev/architecture/current.md` 或 `modules.md`，新增 `.aidev/architecture/decisions/KEY.md`（路径中 KEY 用需求目录名），交代选择、影响、备选及迁移回退。若批准的规范改变，应先评估是否须重新展示方案。旧实现偏离原规则时优先纠正实现，不能擅改规则迎合现状。

## 登记并返回

仅在核对通过后，按以下字段生成实际结果。如需本地输入文件，只写入忽略目录，例如 `.aidev/local/architecture.json`。字段 `decision` 固定为 `passed`，`boundaries` 和 `consumers` 写实质性结论，`evidence` 为非空字符串数组。至少一条从实际变更相对路径或判据的真实用例 ID 开始，后续说明用冒号、空格或 # 分隔。`consumer_checks` 列出项目配置中真实适用的 consumer 或 contract 检查名。获批不兼容变化另填 `migration`。当 `design_change=true`，另填 `materials` 对象。每个已改的架构文件、决定和正式规格逐一填写，以完整相对路径为键，以该文件内实际新增且不见于旧版的正文连续摘录为值。只改标题、隐藏注释、空行与标点不能代替设计同步。下列片段只展示字段，须完全替换为当前项目事实。

```json
{
  "decision": "passed",
  "boundaries": "订单模块仍独占票据读取，拒绝发生在序列化之前，未新增存储依赖。",
  "consumers": "旧 HTTP 入口仍用 owner 和 viewer 两个命名参数，未改变拒绝异常。",
  "evidence": ["src/orders.py / export", "web/download.py / get", "test_client.Download.test_keyword"],
  "consumer_checks": ["client"]
}
```

将真实记录作为当前 architecture 票据的 data 提交。核对退出码、差异清单及后续自动检查，产物只适用当前候选。发现越界、记录缺口或命令失败时停止放行，记录依据及需修复的路径。批准内的实现问题按[实施规程](../change/implementation.md)修复，设计变化按[设计规程](../change/design.md)重新确认，测试证据不足按[质量规程](quality.md)补验。通过 cycle 重算。
