# 把受信检查接入真实工程

本文面向接入与维护项目的 Coding Agent。用户只需确认方案与管理授权，不必执行命令。先核对根说明、现有 CI 与命令来源。以下配置片段只修改项目的检查相关字段，保留由安装程序和项目策略决定的其他字段。必须以项目实际路径、测试、架构和真实命令替换示例。

## 一个 Skill 内的独立证据

[动作表](../kit/.agents/skills/aidev-sop/references/routes.json)选择当前动作与必要规程。架构审查、质量核验、代码复核和业务验收分别留证，任何一项缺失都不能直接关闭。工具会校验受信动作表和必需规程，已就绪项目还会在受约束的执行路径核对基线中的配置、工程包及兼容工具摘要。入口、检查器、模板和强制规程的修订均需单独治理。业务需求不能通过刷新基线取得放行。

## 一　检查配置与执行约定

`.aidev/project.json` 使用仓库相对路径。模式按区分大小写的 `fnmatchcase` 比较，因此 `*` 也可匹配斜杠。基线扫描中，每个普通文件都要被模块覆盖，包含测试、依赖清单和既有项目文档。治理文件由独立治理路径管理。临时试验、忽略的依赖目录、未脱敏输出不应进入受控源树。

```json
{
  "modules": {
    "orders": ["orders.py", "tests/*"],
    "docs": ["README.md", "docs/*"]
  },
  "checks": {
    "api": {
      "kind": "acceptance",
      "argv": ["@python", ".aidev/tools/unittest_report.py", "-s", "tests"]
    },
    "client": {
      "kind": "consumer",
      "argv": ["@python", ".aidev/tools/unittest_report.py", "-s", "tests", "-p", "test_client.py"]
    }
  },
  "boundaries": [
    {"id": "orders-no-direct-mail", "module": "orders", "paths": ["orders.py"], "pattern": "^(?:from|import)\\s+mail(?:\\s|\\.|$)"}
  ],
  "protected_tests": ["tests/*"],
  "sensitive": ["orders.py"],
  "exceptions": []
}
```

上述配置要求实际存在 `tests/test_client.py` 的消费者测试。只有项目确有这类测试时才能填入。若重要消费者缺少测试，先在批准范围内补齐，或向人说明尚未满足的检查条件。拒绝用重复的空命令、固定成功输出或人为声明消除缺口。`boundaries` 的正则按多行模式匹配，命中即违规。为规则指定文本文件范围，避免把二进制作为源码。跨语言调用、动态 SQL 和数据访问方仍要靠真实分析器及消费者校验。

| kind | 行为 |
|---|---|
| `prepare` | 每轮在独立副本中先执行，用于准备依赖或代码生成。不得覆盖受控输入 |
| `lint`、`static`、`build`、`quality` | 检查进程必须以 0 退出。不能充当行为判据 |
| `test`、`acceptance`、`consumer`、`contract` | 必须输出有具体用例的结构化报告。只有这四类可绑定行为判据 |
| `docs` | 运行文档检查。纯文档流程只执行准备和已配置的 docs。没有 docs 时在报告中保留实际文件复核与验收观察，无自动用例 |

每次检查先运行 prepare，其余按检查名排序。存在前后依赖时用固定数字前缀控制顺序。每条 `argv` 是不经过 shell 拼接的非空字符串数组。第一个参数 `@python` 替换为当前解释器，任意参数中的 `@report` 替换为新鲜结果文件，环境变量 `AIDEV_REPORT` 指向同一文件。超时 `timeout` 默认 300 秒，范围 1–86400 秒。额外的已核准非敏感环境变量可逐项列入 `pass_env`。不自动继承常见云端凭据变量。日志写入本机忽略的 `.aidev/local/logs/`。

每轮从项目工作树中的受控文件和未被忽略的新文件制作临时副本，旧版反例则按 Git 存储的版本内容提取。检查操作不应依赖源目录的未共享改动、`.git` 元数据、忽略目录、当前机器已安装的私有服务或未声明的网络能力。旧版重放会覆盖计划中列明的测试与夹具，实际读取框架来自相应受信版本。运行前后核对已有源文件内容。快照排除的 `.aidev/changes/`、`.aidev/reports/` 和 `.aidev/local/` 也从新旧检查副本中排除，不能从中加载脚本或测试。默认拒绝符号链接、目录联接、子模块、大小写冲突和不可移植路径。包含这类资料的项目需先做受控拆分或专门适配。

**隔离副本只保护源树。** 它没有操作系统沙箱，也无法约束候选程序访问外部资源、回写工作区或冒充输出。对未知提交必须使用隔离执行器，不挂载生产凭据、个人密钥或敏感服务。平台的独立规则检查不应直接执行候选代码。日志分享前检查敏感信息。

## 二　用例命名与结果格式

- Python 适配器使用 `unittest` 发现。`-s tests` 下的 `tests/test_orders.py` 对应 `test_orders.Export.test_foreign`。`-t .` 或测试包结构会改变用例名，务必检查基线的实际 ID。框架异常、重复、跳过及空集合都不能证明行为通过。
- Node 可配置 `{"kind":"acceptance","argv":["node",".aidev/tools/node_report.mjs","tests/orders.mjs"]}`。逐个传入真实 Node 测试文件。ID 对应相对路径和用例层级，如 `tests/orders.mjs::foreign`。优先使用当前维护中的 Node 版本。没有安装 Node 时不能用该适配器的结果声明支持。
- 对已有框架，使用可靠适配器写 `AIDEV_REPORT`，或设置 `"format":"junit"` 并让命令将 JUnit XML 写入 `@report`。例如使用 pytest 并以报告绑定判据时，选择输出相对路径 `file` 的兼容格式，`argv` 可使用 `["@python","-m","pytest","tests","-q","-o","junit_family=xunit1","--junitxml=@report"]`。核对 JUnit 汇总计数与明细，禁止同例同时标记跳过和失败。JUnit 用例名取 `classname.name`，异常和跳过与失败分别记录。命令需要用退出码 0 表示无失败、1 表示有断言失败。如框架约定不同，应由受审适配器转换。
- 结构化 JSON 必须有 `passed`、`failed`、`skipped` 三个字符串数组。有失败时必须提供 `errors`，绑定行为判据时必须提供 `files`。所有执行异常 ID 要同时出现在 `failed` 和 `errors`，不能用加载错误模拟失败断言。`files` 将测试 ID 映射到真实仓库相对路径。内置适配器尽量从框架读取映射。缺少来源映射时不能绑定行为判据。应先用受审适配器补齐真实来源。

```json
{
  "passed": ["test_orders.Export.test_owner"],
  "failed": ["test_orders.Export.test_foreign"],
  "skipped": [],
  "errors": [],
  "files": {
    "test_orders.Export.test_owner": "tests/test_orders.py",
    "test_orders.Export.test_foreign": "tests/test_orders.py"
  }
}
```

同一用例 ID 只能在前三个数组中出现一次。拒绝缺失报告、零实跑、重复、未经许可的跳过、格式损坏或结果与退出状态不符。结果文件最大 32 MiB。原输出只保存在本地，协调记录保留状态、摘要和可核查引用。

## 三　如何冻结反例和复验

方案中的判据由实际项目决定。以下字段可并入 `plan.json`，`fixtures` 仅列出必要的已批准测试夹具文件，不能用业务实现冒充测试。与反例相关的测试工具、固定数据及配置均应受控，项目应保护现有测试和关键夹具路径。

```json
{
  "criteria": [
    {"id":"AC1","text":"本人能取回文档","check":"api","case":"test_orders.Export.test_owner","test_file":"tests/test_orders.py"},
    {"id":"AC2","text":"其他租户读取被拒绝","check":"api","case":"test_orders.Export.test_foreign","test_file":"tests/test_orders.py","red":true}
  ],
  "fixtures": []
}
```

1. 按[实施规程](../kit/.agents/skills/aidev-sop/references/change/implementation.md)写入真实测试后，以 `red` 核对原版行为。fix、feature 必须在旧树上至少复现一个获批判据的真实断言失败。每条指定 `red=true` 的判据都必须复现。已有准确失败测试允许直接复用。新能力尚无旧接口时，用检查能力缺失的有效断言，不使用导入异常、运行错误或超时。refactor 保护旧树上已通过的指定行为。docs 不制造反例。
2. 冻结证据绑定基线、判据内容、策略及每个指定测试和夹具的文件摘要。指定文件必须属于 Git 受控或可添加的项目输入，夹具必须纳入 `protected_tests`。工具在协调记录及交付证据中以 Base64 保留其原始字节，仅可使用允许共享且已脱敏的测试和夹具。Base64 不提供保密性。跨机恢复需保存与这些摘要匹配的文件及检查点。临时草稿、聊天片段和哈希本身不能恢复丢失的内容。修改目标测试必须交代依据并重建旧树反例。同一批准下，历次不同的冻结文件还会在旧版和候选重新验证，防止只修订同名用例就丢失旧反例。若改变验收语义则重新提交人的批准。
3. [架构审查](../kit/.agents/skills/aidev-sop/references/review/architecture.md)对照 `git diff`、未跟踪文件和真实模块清单。变更范围包括测试。`specs` 中的 Markdown 文件按明确路径单独授权。新增行为或设计改变需实际更新每一份列出的规格。设计变化还需修改至少一份现行架构或模块约定并建立本需求的决策文件。候选语义记录包含 `decision=passed`、`boundaries`、`consumers` 和 `evidence` 数组。至少一条证据以变更文件相对路径或判据的实际用例 ID 开头，可用冒号、空格或 # 分隔说明。以 `materials` 对象的完整路径对应新增条款原文，逐份核对获批设计更新，禁止用仅改标题、空行或标点的文档蒙混。
4. Python 常见公开接口改名、删除、关键字和必需参数等变化会触发保守的兼容性检查。确实需要破坏兼容性时，先获得对设计差量的批准，再在 `migration` 字段说明消费者迁移依据。涉及不兼容变动、敏感路径和跨业务模块的实现在 `consumer_checks` 数组列明已配置的 consumer 或 contract 检查名。动态语言、外部接口、类型和行为兼容性仍需项目本身的有效测试。
5. 架构通过后，cycle 自动执行 `verify`，在隔离副本中重放旧失败集合并验证候选。若失败，按[质量诊断](../kit/.agents/skills/aidev-sop/references/review/quality.md)区分实现、测试、环境与治理问题。原测试被弱化、更换文件、删减或夹具变化均不能直接沿用原结果。质量证据齐全后，先[复核代码](../kit/.agents/skills/aidev-sop/references/review/code.md)，再[按判据核实实际观察](../kit/.agents/skills/aidev-sop/references/change/delivery.md)。关闭后仍要在权威目标验证生效。从属平台和配置变化可能要求重新核实。
6. 人工审阅、架构和验收的语义均不能仅由结构检查推导。原始观察与结构化结论冲突时，先保留原记录，再由 Agent 重现、修复和复验。

## 四　存量故障的接入规则

`exceptions` 只接受在初始基线确已失败的具体断言。每条按 `check` 和 `case` 精确匹配，同时填写 `owner`、`reason`、`approval`、`mitigation`、`until`。期限使用 UTC 的 `YYYY-MM-DD`，最后一天仍有效。批准来源必须能实际追溯。真实运行异常、无报告、被跳过、用例消失及新增失败都不可豁免。

有旧债时必须在结果中显式列示。新候选若仍有旧债，再检查其上一实际基线是否仍为同一失败。已修好后再次出现的失败不能继承原例外。任何本需求的验收用例及架构复核列出的必需消费者检查都必须实际通过。风险扩大的同名故障需要专项复查，不能以单个 ID 断言影响范围没有变化。清除旧债后更新受信基线、移除例外，并记录变更审批。

## 工作区与提交中的换行

反例冻结及架构检查按文件原始字节核对。若 Git 的自动换行策略可能把当前 CRLF 或混合换行规范化为 LF，先报告受影响的路径。Agent 应核对项目的 .gitattributes 和本机设置，按已批准的项目约定整理本次变动，重跑受影响的检查。不要批量改写历史文件或对二进制数据替换换行。明确标为 -text 的文件沿用原字节。

## 如何逐项管理工程资料

[文件责任表](../kit/.aidev/FILES.md)列明每份资料的使用者、创建事件、复核和退出条件。安装器只接收与静态区清单完全一致的发行内容。项目工作树中的本机目录、可重建缓存与正式资料分开。接入时核对 Git 跟踪范围，不能把令牌、未脱敏数据或机器私有资料加入 Git。

三份初始规范分别列出 [开发](../kit/.agents/skills/aidev-sop/assets/templates/standards/development.md)、[测试](../kit/.agents/skills/aidev-sop/assets/templates/standards/testing.md)、[验收](../kit/.agents/skills/aidev-sop/assets/templates/standards/acceptance.md)要求。项目内生效的是 `.aidev/standards/` 下的副本。保留 18 个控制项的二级标题、适用与责任、要求、证据与处置。接入时对照组织政策补充真实命令、平台、风险阈值、责任和未覆盖项。与初始模板相同会提示复核。与模板有差异也不能直接证明内容已获批准。

### 项目选择的检查和复核

例如，上文订单项目有可实跑的 api 和 client 检查，团队还要求每次复核明确说明权限与兼容性，可在 project.json 合并以下字段。

```json
{
  "standard_checks": {"TST-04": ["api", "client"]},
  "standard_reviews": ["DEV-02", "DEV-03"]
}
```

- `standard_checks` 将条款关联到已配置的检查。名字拼错、引用不存在的检查或重复引用会阻止建立基线。每次关闭按实际结果记为通过、存在存量例外或本轮未执行。纯文档需求不会为凑覆盖率运行伪造的业务测试。映射不能代替实际断言。
- `standard_reviews` 是必须逐项说明的复核条款。批准时每项须有本候选范围内的文件和真实发现。脚本核对编号、路径与材料结构，复核者核实结论、充分性与替代证据。复核退回无需先编造通过材料。两个字段默认空，已有团队根据风险选择并审查。修改配置需重新核验治理基线。
- `flow audit` 返回 `governance`。从标准输入传 `{"files":true}` 可列出当前检出的托管文件及类别。遇到缺失、未知路径、受信配置漂移、伪造报告或知识提案不匹配时停止宣称就绪。只读审计不修复也不删除资料。未检出分支需同步后另查。
- `ready` 表示本地工程基线状态。检查 `findings`、`history_issues` 和 `external_gaps` 后再报告。受保护合入、生产发布需要另取外部证据。自查、未配置共享协调、未指定检查或逐条复核、未定义边界、仍沿用模板都会提示限制。组织另行核对身份分权、运行环境隔离、数据分类、日志和证据留存、性能目标及灾备演练。

生产治理应从受保护的目标版本执行检查。普通业务变更无权调整放行规则。发现异常时先保留现场，核实来源后恢复受审文件或由治理变更升级。禁止通过修改基线摘要、重写报告或清除协调记录消除告警。
