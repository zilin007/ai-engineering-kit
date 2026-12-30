# 脚手架自身的维护规则

本仓库是 AI Engineering Kit 的源码。用户要求给其他项目接入时读 BOOTSTRAP.md。维护自身时先读 guide/self-check.md 和根目录 .agents/skills/aidev-sop/SKILL.md，核对 .aidev/project.json 和 .aidev/specs/current.md。kit/ 是供安装的产品模板，审查产品行为时再对照其中的正文。

1. 先核对意图、分支、工作树及已有 PR。保留用户改动。纯咨询只读。目标、架构、模块职责或真实权限有实质差量时提交人确认。
2. 从 Git 根使用 .aidev/flow.py。不要运行 kit/.aidev/flow.py 管理本仓库。隔离副本使用自己的根入口与身份，不把测试配置、协调记录和日志复制回源码树。新检出先核对本机 main、当前分支及 aidev-meta，缺少历史时不得将空状态当作已完成。
3. 单一 Skill 的正文、规程、运行脚本、模板、路由、检查器、安装器、平台策略均属于治理代码，变更需核实影响。先补失败用例再改行为，检查需求、代码、测试和文档的一致性。遵守原项目脚本和 Python 标准库依赖边界。
4. 按 guide/self-check.md 运行适用检查。记录失败、跳过、待实测项。严禁以自查或模拟回执充当独立审查、实际送达或受保护合入。实际上传、合入及调度需要相应授权。
5. 用 Git 提交和 PR 记录改动，报告候选、实测证据、未覆盖场景和恢复入口。不要引入产品版本号、在仓库提交凭据或覆盖历史。

<!-- aidev:managed:begin -->
## 项目工程协作

先读项目根目录的 `.agents/skills/aidev-sop/SKILL.md`，遵循适用的上级和子目录约定。当前客户端负责项目接入、需求交付和定期维护。没有原生技能发现时按精确路径读正文及所需引用，不另启模型。

- 咨询或只读审查仅查阅现有资料。在受信仓库也可用 `status` 或 `cycle` 的 `consult` 意图，不拉取、不认领、不写入、不补跑。
- 可写会话先检查 Git 分支、用户改动和 `python .aidev/flow.py status`。在项目根使用 Python 3.10+，按实际环境选 python、python3 或 py -3。由你执行 `python .aidev/flow.py cycle --actor 当前会话名 --input JSON文件`，接手续办先用 resume。按 next_kind、当前规程和必要待办持续推进，不能只凭 terminal 结束。
- 人决定架构、模块职责和具体方案。你在获准范围内自行开发、验证、同步资料、维护和汇报。不得覆盖用户现场、执行不受信内容、代批、代签收或冒充独立审查。推送、外发和注册定时任务须分别有授权。缺少能力时说明未核实范围，勿让用户逐步执行命令。
<!-- aidev:managed:end -->
