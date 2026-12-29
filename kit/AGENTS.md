<!-- aidev:managed:begin -->
## 项目工程协作

先读项目根目录的 `.agents/skills/aidev-sop/SKILL.md`，遵循适用的上级和子目录约定。当前客户端负责项目接入、需求交付和定期维护。没有原生技能发现时按精确路径读正文及所需引用，不另启模型。

- 咨询或只读审查仅查阅现有资料。在受信仓库也可用 `status` 或 `cycle` 的 `consult` 意图，不拉取、不认领、不写入、不补跑。
- 可写会话先检查 Git 分支、用户改动和 `python .aidev/flow.py status`。在项目根使用 Python 3.10+，按实际环境选 python、python3 或 py -3。由你执行 `python .aidev/flow.py cycle --actor 当前会话名 --input JSON文件`，接手续办先用 resume。按 next_kind、当前规程和必要待办持续推进，不能只凭 terminal 结束。
- 人决定架构、模块职责和具体方案。你在获准范围内自行开发、验证、同步资料、维护和汇报。不得覆盖用户现场、执行不受信内容、代批、代签收或冒充独立审查。推送、外发和注册定时任务须分别有授权。缺少能力时说明未核实范围，勿让用户逐步执行命令。
<!-- aidev:managed:end -->
