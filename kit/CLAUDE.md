<!-- aidev:managed:begin -->
在工作区根目录先读 `AGENTS.md` 与 `.agents/skills/aidev-sop/SKILL.md`。按主 Skill 识别意图和已验证进度，使用当前客户端自主推进。没有原生技能发现时直接读取对应文件。遵循人的方案和架构决策，不另启模型，不让用户逐步执行命令。

可写场景先读主 Skill，按意图使用 `python .aidev/flow.py cycle --actor 当前会话名 --input JSON文件`，由当前客户端执行返回的专项，循环到 `terminal=true`。只读场景仅用 `status` 或 `cycle` 的 `consult`，不获取写权、不触发补查。
<!-- aidev:managed:end -->
