# 当前一次 step1 的真实运行流程

## 一次命令与一次模型请求的区别

`python -m new_devgen.agent_step1 amdxdna` 启动一次 step1 agent 会话。
宿主只调用一次 Claude Agent SDK `query()`；SDK 内部执行“模型分析 → 工具调用 → 返回证据 → 继续分析”的多轮交互，最后输出一个结构结果。这些内部交互仍属于同一次 step1，不是再次执行 step1。

之前两次 amdxdna 是开发期间主动复跑，不是生产流程的要求。现在只保留第一轮直接成功的结果；没有再次花 token 生成一份。结果来自旧 v1 prompt，当前代码使用 legacy-step1-agent-v2，不能据此宣称新 prompt 已真实验证。

## 加载与初始输入

main → prepare（只在内存工作）→ execute → parse_result/render_result → 保存最终结果。

prepare 读取完整 `new_staticAnalyze/<driver>/model.json`，检查 device 和 schema；run.json 用于核对 model_sha256。analysis.log、model.status.txt、旧 SQLite/JSONL 符号库不加载。

初始摘要：device/schema_version/status/probe/interrupt/id_table/io/missing；value_scope/write_value_format；函数/操作/入口/未解调用数量；probe 定义位置；I/O accessor/type/rw 与未知 offset 计数；直接位于 probe 内的未解析调用；查询说明和未知字段名。

完整 entries、funcs CFG、全部 ops/read_uses/write_value、非 probe unresolved_calls 不直接注入，但完整 model 字典交给 EvidenceStore，可随时分页查。

## Prompt 拼接与模型调用

prompt_builder.compose()：

- system：旧 DevGen_Core/prompts/system.txt 原文。
- user：旧 step0 阶段/全局规则 → 旧 step1 静态提取规则 → 旧 step1_iteration 开头与 delta-only 约束 → agent_adapter.md → truman_format.md → 摘要 JSON → 模板静态片段 → source_root。
- 不加载旧 two_examples.txt 的其他设备完整行为，不伪造 assistant OK 历史。
- 明确适配：partial 的缺失不代表不存在；未知静态值保留；行为槽由 step2 处理；工具回查替换旧数据库 needed_sources 循环；补丁传输替换反复输出整份 C。
- 保留旧 literal-only 寄存器约束，禁止猜 BAR、生成运行时行为和改非占位符；派生值只能先作为带证据的事实交接。

system/user 文本直接从内存传入 ClaudeAgentOptions.system_prompt 和 query(prompt=...)，不写快照。run.json 只记录来源哈希、prompt 版本等必要元信息。

execute 构造三个 MCP 工具，配置本次环境和模型，执行一次 query。默认通过 Claude Agent SDK harness 调用 DeepSeek Anthropic-compatible 服务。密钥不进入 prompt/结果文件。

## 工具

- analysis：完整 model 内存分页；function 查 CFG，site 联结 ops/未解调用/函数；其他 section 查原始字段。
- read_source：按路径行号读取 source_root 内 C/头文件，最多160行。
- search_source：指定驱动/头文件范围的 rg 字面搜索，最多60条；不允许整源码根目录搜索。
- 默认每次返回最多18000字符，累计90000字符；完整工具结果只用于会话，不额外落盘。run.json 保存调用数和字符数。

函数指针传递仍未由分析器解决；agent 通过当前 PCI 变体初始化表与调用点恢复必要绑定，不声称完整指针分析。

## 最终文件与失败行为

成功后仅写 results/<driver>/step1 下的三个文件：<driver>_pci.c、result.json、run.json。后续成功替换同目录内容。result.json 保留事实证据引用与未决项，run.json 包含结构校验和 usage。

失败保留旧成功结果，仅写一份 failure.json 标明本次失败。SDK 会话/中间状态位于 new_devgen 内的临时目录，退出时清理。prepare 只打印输入检查结果，零文件、零 API。

没有重复时间戳结果、完整聊天日志、原始响应、工具全文、prompt/模板快照或重放副本。进度及后续任务集中在 PROGRESS.md。
