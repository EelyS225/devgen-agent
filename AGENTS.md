# new_devgen 开发准则

- 目标：建模 QEMU 虚拟设备，通过真实驱动 probe，并尽量还原功能，同时节省 token。
- 提示词优先复用 DevGen_Core/prompts 的建模约束；仅针对 agent 工具、新静态分析与必要协议适配。不得修改旧流程。
- **不记录不必要的中间文件。** 默认只保留每个设备最近一次成功 step1 的 C 产物、结构化结果和精简运行信息，不保存时间戳实验副本、完整对话、原始响应、工具全文、摘要副本、prompt/模板快照、重放副本或重复索引。
- 离线准备只在内存中检查并打印摘要，不创建结果目录。SDK 的临时会话数据运行结束后清理。
- 一次正常命令只执行一次 step1 agent 会话；会话内按需调用模型和工具。不要为展示或重复验证自动追加第二次付费运行。
- 新结果成功后替换同设备旧结果；失败保留原成功产物，只记录一份精简 failure.json，成功后删除该失败记录。不得把失败状态与旧代码混称为新成功结果。
- 只有用户明确要求排错日志或实验对比时，才额外保留必要的诊断资料；结束时按需清理。
- step1 的事实依据和未决问题保留在 result.json；step2 仅输出完整代码，不要求模型附报告。进度及下一步统一写 PROGRESS.md，不为每次运行复制 NEXT/REVIEW 文档。
- 不把结构阶段 C 中间产物称为可编译、已通过 probe 的最终设备。验证状态必须真实。
- 编码尽量简洁可读，不添加不必要的防御性代码。

## 阶段与模块约束

- step1/step2/step3/step4 主流程统一在 agent_start.py；提示词组合放 prompt_builder.py，MCP/证据工具放 evidence.py，复用已有实现。保留用户已有注释，每个新增函数附说明注释。
- 用户明确请求重新运行或修复时可执行对应阶段；step3 初检报错才启动一次修复会话，会话内用工具完成修改和检查，不按失败次数新建会话。禁止为展示额外重复运行。
- step1 保留 C、result.json、run.json，result 仅供本阶段程序处理，不传给下一阶段模型；step2/step3 只保留 C 和程序生成的 run.json，成功替换时移除旧 result.json，step4 同样不生成模型报告文件。clangd/修复中间代码与临时编译数据库退出清理。真实 QEMU 构建缓存属于必要检查依赖，放 .qemu-build 并忽略。
- step2 模型只返回 {"code":"完整虚拟设备 C 源码"}，程序提取 C；必须沿用 pci_template.txt 渲染的 step1 骨架。two_examples.txt 仅为实现参考，不发送末尾 OK 握手，不替换当前模板或移植无关设备事实。
- 每阶段提示词发送完整 pci_template.txt，使用 prompts/template_rules.md 约束阶段范围；后续阶段同时提供上一版代码并在其上修改，不从空模板重建，不改无关部分。step2 仅提取非空 code 字符串保存 C，不做模板、占位符、API 或语法检查；真实检查交给 step3/step4。
- step3/step4 的上一阶段产物只输入 .c 文件，另提供当前及相关历史失败诊断，不读取/传递上一阶段 result.json 或 run.json。step3 不发送静态分析 summary、truman_format.md，也不注册 analysis；主要依据 C 和 clangd/编译失败修复，源码工具只在诊断需要时使用。当前诊断与历史失败分开标注，不把旧哈希的检查结果当作当前代码状态。step3/step4 一次 query 内可多次修复/复检，最终返回成功或具体 blocked_reason；step4 使用 run_qemu 的真实链接/guest 验证，只发布最终哈希与预期驱动匹配的完整设备。
- step2 以 probe 成功和功能还原为目标；step3 仅做 clangd 诊断驱动的最小修复，必须将 probe_verified 保持 false。
- step1 只确定 PCI ID/BAR；step2 结合使用代码按需提取寄存器宏、硬件结构和静态表，不假定 step1 已收集这些定义。已有静态摘要先复用，缺失或未解析时再回查源码。
- step1 的已确认 BAR facts 必须由宿主写入 realize 中的 bar_info/num_bars 初始化，供模板现有循环逐个注册，不能仅留在 JSON。保留 Field_Init_Real 给 step2 其他字段初始化，不允许模型通过静态 replacements 注入任意运行时代码；未知 BAR 表不得伪造注册。
- step1 BAR 大小按各 BAR 的最大访问末端 max(offset + 访问字节数) 向上取整到2的整数次幂；有界索引/窗口和明确资源长度须覆盖。缺失偏移、宽度或动态上界时保持未知，不能把 io.offsets/bytes 当寄存器偏移。旧提示词文件不变，拼接时省略冲突的“只允许显式大小”段落。
- 暂不注册或使用 qemu_read/qemu_search。step2 直接接收静态摘要，仅使用 read_source/search_source；step3 不使用静态分析，仅使用 read_source/search_source 和 repair_check。clangd 与真实 QEMU 编译数据库检查继续保留。

- 只为当前建模缺口查询证据；step1/step2/step4 先用已提供静态事实，step3 先用 C 和 clangd 诊断，不遍历无关变体/全部源码。重复请求和重叠源码由工具去重；各阶段独立模型会话使用独立去重索引，step3 内反复检查不重置，预算拒绝的内容不得标为已交付。
- step1 直接使用完整 id_table/io 摘要，step2 直接使用含 probe、MMIO 读写、调用链和 CFG 的阶段摘要；二者缺失或不足时沿 source/行号/符号查源码，仅注册 read_source/search_source。step2 检索规则在 prompts/step2_agent.md；step3 使用 prompts/evidence_retrieval.md 仅按 clangd 诊断查源码，不加载静态摘要或相关 analysis 条目。
- 独立证据查询尽量在同一次模型回复中分组提交，不为凑组增加查询；依赖前一结果的查询及 step3 repair_check 必须顺序执行。工具调用数、收到的模型消息数与 SDK turns 不混称；日志显示消息ID及本消息工具数。不得为绕过轮数上限自动重启付费会话。
- MCP 工具使用当前 Claude Code 能转换的简单参数 schema；analysis 的 function/site 参数组合由 Python 校验。不能仅凭 Python 注册成功认定模型可见，需验证 CLI init/get_mcp_status 的实际工具列表，避免 oneOf/not 组合使工具被丢弃。
- 新统计写入既有 run.json，不新增缓存正文、证据日志或中间文件。节省效果以实测用量为准，不能将字符预算当总 token 上限。
- clangd/构建工具必须在 .qemu-build 下运行；不得在 new_devgen 根目录散落 QEMU 构建目录。清理无用空目录和 Python 缓存，但保留 .venv/.qemu-build/.deps 内必要依赖、包标记和配置，以及用户输入/最终结果。

- step3 只发布真实 clangd 通过且最终代码哈希一致的结果；一次 agent 调用内可多次工具检查，预算耗尽必须失败，禁止将未检查/模型自称成功作为检查通过。修复使用小补丁，临时候选由宿主保存，不重复传输完整 C。
