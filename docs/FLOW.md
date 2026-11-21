# step1 / step2 的真实运行流程

## 一次命令与一次模型请求的区别

`python -m new_devgen.agent_start amdxdna` 启动一次 step1 agent 会话。
宿主只调用一次 Claude Agent SDK `query()`；SDK 内部执行“模型分析 → 工具调用 → 返回证据 → 继续分析”的多轮交互，最后输出一个结构结果。这些内部交互仍属于同一次 step1，不是再次执行 step1。

之前两次 amdxdna 是开发期间主动复跑，不是生产流程的要求。本轮按用户要求在 `--case step1p1 --stage all` 对应目录重新运行了 step1 和 step2。`all` 依次执行一次结构会话、一次行为会话；仅 clangd 未通过时追加修复会话，不会重复执行 step1。未指定 case 的旧结构结果与本轮结果分开，当前状态见 PROGRESS.md。

## 加载与初始输入

main → prepare（只在内存工作）→ execute → parse_result/render_result → 保存最终结果。

step1/step2/all 的 prepare 读取完整 `new_staticAnalyze/<driver>/model.json`，检查 device 和 schema；run.json 用于核对 model_sha256。独立 --stage step3 跳过静态分析加载和 Step1 prompt 组装，不要求 model.json 存在。analysis.log、model.status.txt、旧 SQLite/JSONL 符号库不加载。

初始摘要：step1 仅发送 device/id_table/io；不发送函数、操作、入口、未解调用或派生统计。schema_version 仅供宿主读取时校验，不进入模型摘要。Step2/Step4 的 build_summary_step2/build_summary_step4 委托根目录提取模块在内存生成，Step3 不生成或发送静态摘要；truman_loader 中旧 build_summary_step3 接口目前没有运行时调用。

step1 不注入 entries、funcs CFG 或 ops；step2 直接注入选取的完整 CFG 和读写记录，缺口查源码；step3 的 EvidenceStore 使用空 model，只注册源码工具，不建立原始分析查询入口。

## Prompt 拼接与模型调用

prompt_builder.compose()：

- system：旧 DevGen_Core/prompts/system.txt 原文。
- user：简短 ID/BAR 任务、源码补缺和输出规则 → 旧 step0 PCI 规则 → 旧 step1 ID/BAR 提取规则 → INPUTS（精简 format、summary、完整 PCI 模板和共享阶段范围规则、source_root）。step1 不加载后续阶段的 evidence_retrieval.md。
- id_table/io 类别记录已在摘要中完整提供，直接使用已解析事实；缺失、未解析、冲突或模型判断信息不足时，可沿 source、行号、符号及 references 查源码。step1 不注册 analysis，只用源码工具补缺；step2 直接使用阶段摘要，必要时查源码；step3 不查询相关分析条目。
- 不加载其他静态类别收集任务、后续阶段任务、示例、独立 iteration、完整行为字段手册或 OK/needed_sources 旧协议。
- 模板仅更新四阶段说明注释，代码骨架不变。BAR 以 facts 中 item=bars、value=[{index,type,size}] 保存，并在表完整确认时由宿主渲染为 realize 内的 num_bars/bar_info 初始化，位于现有注册循环前；Field_Init_Real 留给 step2 的其他状态。未知值为 null，不生成虚假的 BAR 初始化。status=ok 要求两个 PCI ID、确认且有效的 BAR 元数据和无未决项，可选静态槽及运行时槽不阻塞完成。

system/user 文本直接从内存传入 ClaudeAgentOptions.system_prompt 和 query(prompt=...)，不写快照。manifest 的 adaptations 来源说明保留在程序内部，不发送给模型；run.json 只记录来源哈希、prompt 版本等必要元信息。step1 的 SDK 只提供 read_source/search_source 两个工具定义，工具结果仅在查询后进入会话。

同一次回复可提交多个独立工具请求；step1 按需分组源码查询，step2 的独立源码请求尽量分组，step3 的源码诊断请求按需分组，不强制组数。依赖前一结果的请求及 step3 修改/复检顺序执行。宿主不限制一轮一个工具，日志显示收到的消息ID及本消息工具数量，SDK 若分片发送则可结合ID辨认，不能将工具日志条数视为 turns。step1 默认18轮，耗尽返回失败并停止 all；可通过 --max-turns 显式调整，不自动新建付费会话。

与旧流程对应：system.txt 原文仍作为实际系统提示传入 SDK；旧的初始源码输入改为 format/summary，needed_sources 最多三次宿主补全改为同一会话内按需工具查询；旧模型返回整份 C 改为宿主将 replacements 和已确认 BAR facts 写入完整模板。Step1 result.json 由程序保留，不传给 Step2；后续只交接 C。示例与 OK 历史不再加载。旧寄存器宏、结构体、静态表提取不属于当前 ID/BAR 阶段范围。partial/blocked 是未完成信息的中间产物，当前宿主仍可保存其 C 并交给 step2，只有 status=ok 才表示 ID/BAR 信息完整。

execute 构造两个源码 MCP 工具，配置本次环境和模型，执行一次 query。默认通过 Claude Agent SDK harness 调用 DeepSeek Anthropic-compatible 服务。密钥不进入 prompt/结果文件。

## 工具

- analysis：当前阶段未注册；Step2/Step3/Step4 均不通过 MCP 查询静态分析。
- 工具参数 schema 保持简单；function/site 必须带 key 且禁止 offset/limit 的组合限制由 Python 校验。当前 Claude Code 会在 schema 含 oneOf/not 组合时丢弃 analysis 工具，Python/MCP 直接查询通过也不足以证明模型可见；离线回归额外验证实际 CLI 初始化及 get_mcp_status 工具列表。
- read_source：按路径行号读取 source_root 内 C/头文件，最多160行。
- search_source：指定驱动/头文件范围的 rg 字面搜索，最多60条；不允许整源码根目录搜索。
- 默认每次返回最多12000字符，累计90000字符；完整工具结果只用于会话，不额外落盘。run.json 保存调用数和字符数。

函数指针传递仍未由分析器解决；agent 通过当前 PCI 变体初始化表与调用点恢复必要绑定，不声称完整指针分析。

## 最终文件与失败行为

成功后仅写 results/<driver>/step1 下的三个文件：<driver>_pci.c、result.json、run.json。后续成功替换同目录内容。result.json 保留事实证据引用与未决项，run.json 包含结构校验和 usage。

失败保留旧成功结果，仅写一份 failure.json 标明本次失败。SDK 会话/中间状态位于 new_devgen 内的临时目录，退出时清理。prepare 只打印输入检查结果，零文件、零 API。

没有重复时间戳结果、完整聊天日志、原始响应、工具全文、prompt/模板快照或重放副本。进度及后续任务集中在 PROGRESS.md。

## step2 行为建模

实际 system 是旧 system.txt 原文；user 依次由旧 step2.txt 的开头至 REQUIRED IMPLEMENTATIONS、step2_agent.md、共享模板规则、完整模板、设备示例、阶段 format、完整 summary、step1 完整 C 和源码工具预算组成。运行时替换 DRIVER_PATH，并适配“初始行为实现、Step4 定向修复”的阶段边界；不加载 Step3 的 evidence_retrieval.md 或重复读节点索引。

truman_loader.build_summary_step2 调用 extract_mmio_reads.extract_summary(model)，不生成或读取摘要副本。开头为 device、原始 probe，移除 schema_version/summary_type，其余提取逻辑不变；格式说明来自 prompts/static_summary/step2.md。prompt_builder.compose_step2 将完整摘要和 step1 C发送给模型，并提供 two_examples.txt 的设备示例（去除末尾 OK 握手）。仅注册 read_source/search_source，必要时或证据不足时按 Linux 路径、行号、符号补缺；不注册 analysis/modeling/read_nodes。probe 未被收录或遇到间接调用时，按当前变体查询源码和操作表。

execute_step2 只执行一次 query，模型仅返回 {"code":"完整虚拟设备 C 源码"}。code 必须是使用 step1 模板骨架的整份实现；edu/sii3112 示例仅参考状态、DMA、IRQ、BAR 映射和生命周期实现方式，不替代当前模板或设备事实。step2_agent.md 明确要求保留设备类型、确认 ID/BAR facts、host 渲染的 BAR 初始化与注册流程、核心结构和函数；允许添加定义/状态/辅助函数并对模板 API/config/BAR 分发等做必要修正。

程序仅解析 JSON、提取非空 code 字符串，保存 C 和 run.json；不检查模板结构、占位符、设备类型、禁用 API 或语法。成功时移除旧 result.json，structure_checked=false、syntax_checked=false；按模板实现的要求由提示词约束。后续 Step3 进行 clangd 与候选约束检查，Step4 负责实际 probe 验证。

## step3 单会话编译修复

需要修复时，实际 system 是旧 system.txt 原文；user 使用旧 step3.txt 的最小编译修复范围、共享模板规则、evidence_retrieval.md（当前仅为按诊断查源码）、agent 修复协议、完整模板、上一版 C、当前初检诊断和已有 Step3 失败记录。不加载静态分析 summary、truman_format.md 或 analysis 工具。旧段落在 MISSING DRIVER SYMBOLS RULE 前截断，避免“省略定义”与 agent 补缺/blocked 规则冲突；运行时替换 DRIVER_PATH。取证仅针对诊断缺口；不要求为修复纯语法错误调用证据工具。

execute_step3 只读取 step2 C，不读取上一阶段 result.json/run.json，先由程序用真实 QEMU 编译参数执行 clangd。如果通过，零 query 调用保存 step3 结果。如果失败，compose_step3 组合旧 step3 最小修改规则、源码补缺说明、完整模板、Step2 C、相关历史失败和当前初始 clangd 诊断；不加载静态分析 summary 或 truman_format.md。

一次 query 内注册 evidence 查询工具及 RepairWorkspace.repair_check；不注册 modeling。后者接收 edits=[{old,new}]，顺序精确匹配并原子应用；拒绝删除原注释和改变设备类型，然后由工具执行 clangd，返回诊断和候选代码哈希。agent 根据诊断在当前会话继续修改/检查，通过后停止修改/检查；最终仅返回 status、code_sha256、repairs、needed_sources，不重复整份代码。宿主不通过循环重启 query。

宿主要求 SDK 成功、status=ok、needed_sources为空、工具检查通过，并核对模型返回哈希/检查哈希/当前候选哈希三者一致；才能保存 step3 C 和 run.json。失败只记录 failure.json，旧成功结果不覆盖。候选和临时编译数据库退出清理；工具只有固定候选写权限，无任意 shell。预算限制不能保证模型必然修复成功，但确保失败不被发布为成功。

## 会话内取证去重

EvidenceStore.invoke 抑制重复请求，源码重叠读取仅返回新增行，预算拒绝的内容不登记。step3 内多轮编辑/检查共用同一去重记录；各阶段独立会话使用各自记录。step2 默认120000字符 Linux 源码工具返回预算，step3 为40000字符 Linux 源码补缺预算，不包含静态分析。初始摘要与生成代码不计入工具字符预算；run.json 记录 Step2 的提示词和摘要字符数，不能据此声称限制了总 token。qemu_read/qemu_search 已从工具定义、允许列表和所有阶段注册中移除，QEMU 查询预算及 --qemu-source 参数一并移除；clangd 检查仍使用 --qemu-build 的真实编译数据库。默认片段40行、分页5条、搜索15条、单次响应12000字符。clangd 工作目录固定为 .qemu-build。

`--stage all` 顺序执行四个阶段，前一步失败即停止。step3 默认6次工具检查、25 turns、900秒，可分别调整 step3-checks/turns/timeout。step3 的 probe_verified 和 linked_build_verified 仍为 false；只有 step4 能完成真实链接与绑定验证。

## step4 真实验证和修复

execute_step4 只读取 step3 C，先调用现有 run_qemu.py 的 transient 模式：真实注册候选、ninja 构建/链接、启动 snapshot guest、等待 SSH、检查/重载驱动及触发 probe，再刷新最终 lspci。初检成功直接保存完整 C/run.json，模型 query 次数为零，静态分析也无需加载。预期绑定驱动由 --pci-driver 指定，模块由 --module 指定，二者默认 driver。

初检失败后，明确的宿主配置、构建锁冲突和 guest 缺模块会阻塞并记录；其他失败进入一次修复会话。truman_loader.build_summary_step4(model, model_path) 委托 extract_step4_summary.extract_summary 在内存提取 probe 可达调用链、完整 CFG、ops、unresolved_calls 等，不裁剪已提供静态证据。compose_step4 发送 prompts/step4_agent.md、共享模板规则、完整模板、prompts/static_summary/step4.md 格式说明、摘要、上一版 C 和当前/历史失败记录；不读取上一阶段 result.json/run.json。

两个 MCP server 分别提供 Linux read_source/search_source 和 ProbeRepairWorkspace.repair_probe。没有 analysis/analyze 或 QEMU 源码检索工具。repair_probe 接收 edits=[{old,new}]，复用 Step3 的精确原子补丁事务，保持现有注释和设备类型/结构；在同一会话内执行真实 QEMU 构建及 guest 验证。Step4 用真实编译/链接覆盖 API 和语法错误，不重复 clangd。空 edits 用于复检。失败返回 stage/category、命令结果、带截断标志的必要日志、当前哈希和预期/实际绑定，agent 依据新失败继续修改。

检查成功或明确缺少前提后工具停止接受补丁。agent 最后仅返回 status、code_sha256、changes、needed_sources、blocked_reason；宿主保存的是候选完整 C，不要求模型重发全文。成功必须核对最终代码、真实验证和模型报告哈希一致，并确认预期驱动绑定。发布通过临时目录替换并在错误时恢复旧成功目录；probe 成功不等于完整功能验证。

失败只写 step4/failure.json，包含宿主阶段、真实失败阶段/类别、逐次候选哈希及相关命令/日志、最终 blocked_reason/缺失符号和用量，不覆盖旧成功 C/run.json。默认6次修复检查（不含初检）、35 turns、5400秒单会话限时、90000字符 Linux 证据预算，不按失败次数重启 query。runner 在临时日志删除前提取必要诊断，不重复发布 run_qemu/out；取消时先等待 runner 清理 VM、恢复 Meson 并删除临时候选。

## 当前提示词来源与职责

所有阶段使用 DevGen_Core/prompts/system.txt 作为 system，完整 PCI 模板和共享模板规则都发送给模型。下表为实际组装来源，旧文件只取所列段落，旧文件本身不改；MCP 工具定义由 evidence.py 注册，不属于磁盘提示词文件。

| 阶段 | 文件组成 | 动态输入与输出 |
|---|---|---|
| Step1 | prompts/agent_adapter.md（ID/BAR 范围、源码补缺、BAR 大小和 JSON 协议）；prompts/template_rules.md（共享模板约束）；旧 step0.txt 的 PCI Rules 段；旧 step1.txt 的 PCI Identification/BAR 段（省略冲突大小规则）；prompts/static_summary/step1.md（字段说明）；prompts/pci_template.txt（完整模板） | device/id_table/io 摘要及源码根。模型返回 replacements/facts，程序渲染 C 并保留 result.json/run.json；result 内容不传给下阶段。 |
| Step2 | 旧 step2.txt 在 STRICT PROHIBITIONS 前的目标及行为清单（适配 Step4 行为修复边界）；prompts/template_rules.md；prompts/step2_agent.md（摘要优先、源码补缺、模板实施与 code 输出）；旧 two_examples.txt（移除 OK 握手）；prompts/static_summary/step2.md；prompts/pci_template.txt | Step2 完整摘要、Step1 C、源码工具预算；不读取 Step1 result/run。模型返回 code，程序直接提取 C，保留 run.json，不检查代码内容。 |
| Step3 | 旧 step3.txt 在 MISSING DRIVER SYMBOLS RULE 前的最小编译修复规则；prompts/template_rules.md；prompts/evidence_retrieval.md（仅按诊断查源码）；prompt_builder.py 中 AGENT REPAIR PROTOCOL（单会话小补丁、检查、哈希、blocked 协议）；prompts/pci_template.txt | Step2 C、当前 clangd 失败及相关历史失败。无上一阶段 result/run。模型通过 repair_check 修改候选，最终返回已验证哈希/修复说明或具体失败原因；宿主仅保存 C/run.json 或 failure.json。 |
| Step4 | prompts/step4_agent.md（从旧 Step4 改编的故障诊断、最小修复、源码补缺和单会话验证协议）；prompts/template_rules.md；prompts/static_summary/step4.md；prompts/pci_template.txt；调用方可选提供修复示例，不自动重复拼接旧 step4.txt | 初检成功零 query；失败时提供 Step4 完整摘要、Step3 C、带哈希的当前/相关历史构建、guest、QEMU、dmesg/probe 失败记录；无上一阶段 result/run。一次会话内多次 repair_probe，最终返回已验证哈希或 blocked_reason；宿主保存完整 C/run.json 或 failure.json。 |

“一个 agent 会话”指一次 SDK query 调用，内部可有多轮模型回复和多次工具调用，并非只有一次模型回复。Step3/Step4 宿主初检通过时不调用 query；失败后只启动一次 query，不按检查失败次数另开会话。

## 动态摘要的内容与提示词长度（当前离线测量）

动态摘要是 Python 从当前设备 model.json 确定性提取的 JSON，不是模型生成的自然语言摘要，不读取 summary/ 下的导出副本，也不包含 Step1 result.json。

| 阶段 | 动态摘要字段 |
|---|---|
| Step1 | device、id_table、io。完整提供 PCI 身份表与 BAR/I/O 证据，不含函数和操作节点。 |
| Step2 | device、原始 probe、mmio_read、mmio_read_chains、funcs、candidate_read、mmio_write，以及存在时的 recursive_calls。funcs 保留确定 MMIO 读函数及其上游的完整 CFG；候选 read 只作线索。 |
| Step3 | 无静态摘要。动态输入为上一版 C、当前 clangd 结果、相关历史失败记录。 |
| Step4 | device、io、id_table、probe、probe_call_chains、funcs、ops、unresolved_calls、unavailable_funcs，以及存在时的 recursive_calls；只覆盖 probe 已解析可达部分。 |

以下均为 Unicode 字符数，不是 token 数。共同 system.txt 为438字符，完整 PCI 模板约13,018字符，Step2 设备示例约19,799字符。表中“固定输入”是当前规则/完整模板/格式说明加该设备摘要，Step2/3/4 未加上一版 C；Step3/4 使用空诊断/失败对象，实际需再加相应 C 和失败日志。

| 设备 | Step1 user 总长 | Step2 固定输入 | Step3 固定输入 | Step4 固定输入 |
|---|---:|---:|---:|---:|
| aic94xx | 20,483 | 277,891 | 18,806 | 306,220 |
| amdxdna | 19,989 | 284,446 | 18,806 | 28,110 |
| rtw88_8822be | 20,439 | 99,163 | 18,811 | 236,480 |

现有产物示例：aic94xx Step2 加 Step1 C 后为291,736字符；amdxdna step1p1 Step2 为300,019字符。amdxdna step1p1 Step3 加已有27,548字符 C 和历史初检对象后约46,648字符；Step4 加其 Step3 C、不加失败日志为55,658字符。rtw88 目前没有 C 产物，因此只报告其固定部分。以上不含工具定义、SDK 隐含指令、工具返回、模型推理、后续会话与生成代码。

Step1/Step3 提示词体积相对适中；Step2 aic94xx/amdxdna 与 Step4 aic94xx/rtw88 需要特别关注。单纯精简几段规则只能省下少量字符，主要体积来自完整 CFG、操作和重复调用链，不能通过工具字符预算限制初始摘要。当前按用户要求保留摘要与完整模板，不进行自动裁剪。后续若需降低成本，先评估 Step2 示例和调用链重复，再讨论保留证据的压缩方式。

当前没有本地目标模型 tokenizer 的精确计数，也没有自动上下文预检；不能将字符数除以固定常数当作模型 token 数。若仅用于量级判断，30万字符按每 token 2～4字符可约为7.5～15万 token，具体取决于目标 tokenizer、LLVM/JSON/代码和中文比例；工具、推理与完整 C 输出还需额外空间。运行前应针对实际 --model 的上下文和输出上限测量/留量，不能据此宣称某模型一定容纳得下。

Step4 的执行入口、真实 runner 复用和 repair_probe 已接入；一次 query 多次修复/复检、失败证据、哈希与驱动约束及取消清理已离线回归。真实 CLI init/get_mcp_status 确认仅有 read_source/search_source/repair_probe，未发送模型请求。旧 wdt_pci 样本已通过真实 KVM 构建/启动/绑定及零 query 保存集成检查；默认 TCG 的240秒启动超时也按 boot 类别保留诊断。本轮未用付费模型验证修复质量。Step2 完整 C 输出可能触及输出上限；Step3 的 clangd 成功不证明链接或 probe。函数指针造成的摘要缺口仍要查源码，例如 amdxdna Step4 仅收录3个函数体、rtw88 Step2 仅收录6个底层读函数；长上下文本身不会补齐这些关系。
