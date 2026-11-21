# 静态分析优先的 QEMU 设备建模

目标：建模 QEMU 8.2.10 虚拟 PCI 设备，使 Linux 驱动通过真实 probe，并尽量还原功能，同时节省 token。agent 实现 step1 结构阶段、step2 行为建模、step3 clangd 检查/修复，以及 step4 真实 QEMU 链接、guest/probe 检查与会话内修复。step4 复用 [run_qemu](run_qemu/README.md) 的本机流程；完整功能验证另行进行。

本目录是独立 Git 仓库。上传、克隆和外部依赖准备见 [docs/GITHUB.md](docs/GITHUB.md)。运行所需旧提示词已内置到 `prompts/legacy/`，无需仓库外的 DevGen_Core；QEMU/Linux 源码、镜像、固件、静态分析输入、运行结果和密钥均不随代码提交。本文历史示例中的绝对路径是原工作站配置，新机器应通过参数指定。

## 使用

从项目根目录运行：

```bash
# 一次 step1 agent 会话
new_devgen/.venv/bin/python -m new_devgen.agent_start amdxdna

# 仅在内存中检查输入；不调用模型、不写文件
new_devgen/.venv/bin/python -m new_devgen.agent_start amdxdna --prepare

# 离线测试
new_devgen/.venv/bin/python -m unittest discover -s new_devgen/tests -v
```

可将驱动名换成 aic94xx 或 rtw88_8822be。默认读取 `new_staticAnalyze/.env` 的 DEEPSEEK_API_KEY，通过 Claude Agent SDK 使用 DeepSeek Anthropic-compatible 接口及代码默认的 deepseek-flash，可用 --model 指定；没有自动追加第二次 step1。

参数：`--source-root`、`--analysis-dir`、`--env-file`、`--provider deepseek|anthropic`、`--model`、`--timeout`（默认600秒）、`--evidence-chars`（默认90000字符）、`--max-turns`（默认18）、`--max-budget-usd`。
SDK max_turns 在已有运行中与返回统计不一致，不当作严格费用上限；宿主另有时间/证据字符限制。费用字段是 SDK 返回值，不是已核对账单。

`Reached maximum number of turns (18)` 表示 step1 会话耗尽轮数，all 会停在该阶段。可用 `--max-turns 32` 显式增加 step1 额度，step2/step3 仍用各自限制。工具调用次数不等于模型轮数：共用提示词要求独立查询尽量在同一回复内提交2～4个调用，依赖前一结果的查询继续按顺序进行；step3 的修改/检查始终顺序执行。日志按收到的模型消息显示 message ID、tool_calls 和工具名，不能将日志条数直接当 SDK turns。批量提交能减少不必要往返，实际收益需真实运行验证，不能保证18轮一定完成。

## 结果保存

每个设备仅保留一份成功的 step1 结果：

```text
results/amdxdna/step1/
  amdxdna_pci.c   # 静态结构 C 中间产物
  result.json    # 替换、事实/证据引用、未决项、下一步
  run.json       # 模型、输入哈希、校验、usage、运行状态
```

新成功结果替换该设备旧结果。失败不会覆盖成功产物，只更新精简 `failure.json`；下次成功删除该文件。没有历史时间戳副本、完整对话、原始响应、工具全文、prompt/模板/摘要快照、重放文件。SDK 临时目录退出时清理。`--prepare` 不产生目录。

本轮按要求在 `results/amdxdna/step1p1/` 重新完成 step1 和 step2；step2 C 已通过 clangd，未验证链接与 probe。未指定 case 的 `results/amdxdna/step1/` 是先前保留的结构结果，不能代替本轮行为模型。aic94xx 和 rtw88_8822be 尚未真实调用模型。

## 提示词与取证

`prompt_builder.py` 复用旧 `system.txt`、`step0.txt` 的 PCI 规则和 `step1.txt` 的 PCI ID/BAR 提取规则，第一阶段只确定第一条 PCI ID 及其 BAR 编号、MMIO/PIO 类型、大小。`prompts/agent_adapter.md` 定义简短任务、补缺与输出规则，`prompts/static_summary/step1.md` 仅解释 ID/BAR 字段。每阶段发送完整 `prompts/pci_template.txt`，模板注释已更新为当前四阶段；共享规则在 prompts/template_rules.md，约束按模板及上一版实现修改、不改无关部分。Step1 的输出范围仍只限 ID/BAR。

step1 的 summary 只有 `device`、原始 `id_table`、原始 `io`，这两个类别的记录完整提供，保留源码路径、行号和符号引用，不包含函数、ops、未解析调用、统计或摘要元信息。step1 直接使用已解析事实，缺失、未解析、冲突或信息不足时沿 source、行号、符号及 references 查源码，只开放 read_source/search_source，不查询 analysis。step2 直接接收完整阶段摘要，按 `prompts/step2_agent.md` 规则在必要时查 Linux 源码；step3 只依据 C 和 clangd/编译失败修复，源码工具仅按诊断补缺，不使用静态分析 summary。原始 model.json 的 schema 校验保留在宿主。

发送内容为 system 角色提示、ID/BAR 任务/输出规则、精简 format、summary、完整模板及源码根目录；step1 的 SDK 只提供 read_source/search_source 定义。manifest 来源说明保留在程序内部，不发给模型。

第一阶段成功只要求 Vendor/Device ID、确认的 `facts[item=bars]`（每个 BAR 的 index/type/size）及无未决项。CLASS_ID 和其他静态插入槽为可选项，不再强制查找。未知 BAR 信息必须保持 partial/blocked，运行时占位符交给 step2。寄存器宏、硬件结构和静态表由 step2 结合使用代码按需提取；step1 只在 ID/BAR 定位需要时读取它们。

BAR 大小在 step1 按目标变体的各 BAR 分别计算：找到最大访问末端 `max(offset + access_width_bytes)`，再向上取整到2的整数次幂。例如偏移 `0x1000` 的4字节访问需要 `0x2000` 大小。覆盖有界索引、固定窗口和明确资源长度；大小缺失时查对应源码/宏，追踪实际 BAR 基址与访问地址；滑动窗口使用转换后的 BAR 相对偏移，不查询分析 ops，也不向初始 summary 增加 funcs/ops。无法确定偏移、宽度或动态边界时保持未知。计算依据随 bars fact 保存，程序拒绝非2的整数次幂大小。旧提示词文件不变，拼接时省略与该规则冲突的“只允许显式大小”段落。

模型返回静态 replacements/facts/unresolved/next_steps，由宿主渲染模板；证据引用随 Step1 result.json 保存，仅供本阶段程序处理，不向下阶段模型传递。结构校验不能证明 C 语法或设备语义正确。源码行号要求源码版本与分析匹配，尚无源码树全量校验。

确认完整的 BAR facts 同时由宿主写进 pcibase_realize：初始化 num_bars，并为每个已确认 BAR 填入 bar_info 的 index/type/size/name/sparse，然后由模板已有的 pcibase_register_bar 循环完成注册。Field_Init_Real 继续保留给 step2 其他状态初始化；不添加没有证据的可选 BAR，不把未知大小渲染为零。本轮模板仅更新阶段说明注释，注册 helper/循环本身未改。

详细流程见 [docs/FLOW.md](docs/FLOW.md)，进度见 [PROGRESS.md](PROGRESS.md)，开发时遵循 [AGENTS.md](AGENTS.md)。

## step2 行为建模与 step3 编译修复

主流程位于 `agent_start.py`，提示词组合复用 `prompt_builder.py`，MCP 工具与证据查询复用 `evidence.py`；原有注释保留，新函数附用途注释。支持 `--stage step1|step2|step3|step4|all`，默认仍是 step1。

```bash
# 同一例子依次执行四阶段，包含真实 guest/probe；准备好目标模块及固件后运行
new_devgen/.venv/bin/python -m new_devgen.agent_start amdxdna --case step1p1 --stage all

# 只基于该例子已完成的 step1 执行 step2
new_devgen/.venv/bin/python -m new_devgen.agent_start amdxdna --case step1p1 --stage step2
```

指定 `--case step1p1` 时，结果位于 `results/amdxdna/step1p1/{step1,step2,step3,step4}/`；step1 保留 C、result.json、run.json；后续阶段仅 C 和程序生成的 run.json，修复说明合并入 run.json。未指定 case 则使用 `results/<driver>/{step1,step2,step3,step4}`。step2 成功只代表生成行为代码；step3 成功才代表通过 clangd；step4 成功表示该代码真实链接且目标驱动绑定通过。

step2 复用旧 system.txt 和 step2.txt 的实现目标/必需行为清单，使用 prompts/step2_agent.md 规定摘要优先和源码补缺规则。truman_loader.build_summary_step2 直接调用根目录 extract_mmio_reads.py，在内存中提取 device、原始 probe、MMIO 读写、调用链、相关完整 CFG 和候选读；不发送 schema_version/summary_type，其余提取内容保持原样。格式说明使用 prompts/static_summary/step2.md，不再发送重复读节点索引或完整 truman_format.md。必要时通过 read_source/search_source 查 Linux 源码，包括宏、硬件结构、静态表和当前变体的间接调用绑定。名字只用于定位，不作为行为证据。

旧规则负责建模目标与功能边界，新增文字仅补充静态定义交接、工具取证、当前模板和输出协议；不重复完整实现/probe/正常运行等已有要求。step3 同样由旧规则负责最小修复及行为不变的约束，新增文字仅补充工具查询、小补丁检查循环和返回协议。旧文件不改；运行时替换 DRIVER_PATH，并将旧 Step2“仅此阶段实现运行行为”改为“初始实现，Step4 按实际失败修复”。Step3 不再拼接旧 needed_sources 的省略定义规则，以当前 agent 补缺/blocked 协议统一处理。

step2 仅返回 `{"code":"完整的 QEMU 虚拟设备 C 源码"}`，不附行为报告或其他字段。程序提取并保存 `<driver>_pci.c`，运行信息写入 run.json；成功替换时移除旧 step2 result.json。代码必须沿用 step1 的完整模板，保留设备类型、已确认 PCI ID/BAR facts、PCIBaseState/BARInfo、pcibase_* 函数、MMIO/PIO ops 和类型注册，填完占位符并实现完整设备。提示词明确允许增加状态/辅助函数/BAR 上下文，并按驱动证据和 QEMU 8.2.10 API 对 revision、BAR 分发、config 转发、reset、MSI-X 清理等做必要修正。保留有用注释的含义，允许改排版、删除过时模板示例和占位符说明；程序不再逐段比对注释，也不强制 TypeInfo 局部变量名。共享模板结构规则供各阶段使用；模板仅更新阶段说明注释。

Step2 宿主仅解析 JSON 并提取非空 code 字符串保存 C，不做模板结构、占位符、设备类型、禁用 API 或语法检查；这些生成要求由提示词约束。run.json 标记 structure_checked=false、syntax_checked=false。Step3 继续执行真实 clangd 检查和其候选约束，不能将生成完成当作编译或功能正确。

提示词同时提供旧 `two_examples.txt` 的完整设备示例，去除末尾“回复 OK”握手。示例仅用于 QEMU API/实现方式参考，必须使用当前设备模板和驱动证据。程序直接提取 C；编译检查交给 Step3，真实 probe 和功能还原仍需后续运行验证。

qemu_search / qemu_read 已从工具定义、允许列表和各阶段注册中移除。step2 仅开放 read_source/search_source，不注册 analysis 或 modeling/read_nodes；step3 仅开放 read_source/search_source/repair_check。step4 的 --qemu-source 指定真实构建的源码路径，不开放 QEMU 检索工具；clangd 检查和真实编译数据库继续保留。

step2 不再嵌套修复循环。step3 只读取 step2 C，不读取上一阶段 result.json 或 run.json。程序先以真实 QEMU 编译数据库执行 `clangd --check`，通过则直接保存结果，query 次数为零；失败才启动一次 agent query。提示词复用旧 step3.txt，并附完整模板、上一版 C、当前 clangd 初检及已有 Step3 失败记录；不发送静态分析 summary 或 truman_format.md。上一阶段 run.json/result.json 均不读取、不发给模型；成功仅保存 C/run.json，修复说明写入 run.json，阻塞时在 failure.json 保留具体 blocked_reason 和诊断。历史失败标明为旧尝试，按代码哈希区分；会话内新失败由 repair_check 直接返回。同一会话由 agent 决定修改和复检，通过 repair_check 提交精确小补丁，工具实际执行 clangd；失败继续在该会话修复，通过后停止修改/检查并返回已检查代码的哈希和修改说明。宿主不按失败次数重启 query，只发布真实检查通过且哈希一致的候选文件；失败保留旧成功结果。

```bash
# 仅检查/修复已有 step2，不重新建模
new_devgen/.venv/bin/python -m new_devgen.agent_start amdxdna --case step1p1 --stage step3
```

Step4 的实际流程和调用方式见下节。build_summary_step4 和 compose_step4 继续使用已有静态提取规则，旧 DevGen_Core 流程不变。

step3 默认最多6次工具检查（不含宿主初检）、25 turns、900秒、40000字符 Linux 源码补缺预算；不加载静态分析 summary。参数为 `--step3-checks/--step3-turns/--step3-timeout/--step3-evidence-chars`。移除旧 `--repair-attempts`，不再按错误次数开启新会话。检查次数/时间/模型预算耗尽时失败，不自动换会话重试，也不假报编译成功。step2 仍默认120000字符 Linux 源码工具返回预算、1500秒、65 turns；初始摘要、提示词和生成代码不计入该字符预算。run.json 记录 prompt_chars、system_prompt_chars、summary_chars 及提取代码来源哈希，不保存摘要副本。


检查需要 `--qemu-build`（默认 new_devgen/.qemu-build，须有 compile_commands.json 和生成头文件）、`--clangd`（自动找 clangd 或 clangd-16）。本机已配置 x86_64-softmmu 并生成 EDU 编译依赖。检查器复用 hw/misc/edu.c 的真实编译参数，为候选文件构建临时数据库；不会改写 QEMU 源码或冒用无 include 的 fallback 检查。

## step4 真实 probe 与会话内修复

```bash
# 只检查已有 Step3 设备及 QEMU/guest 路径，不构建、不启动 guest、不调用模型
new_devgen/.venv/bin/python -m new_devgen.agent_start amdxdna --case step1p1 --stage step4 --prepare

# 真实验证；初检失败时在一次会话内修复和复检
new_devgen/.venv/bin/python -m new_devgen.agent_start amdxdna --case step1p1 --stage step4 \
  --pci-driver amdxdna --module amdxdna
```

本机已用旧 wdt_pci 样本通过 Step4 的真实 KVM 链接/启动/绑定集成检查，零模型调用。默认 TCG 曾在240秒启动期限内未等到网络服务就绪；可用 `--accel kvm`（本机具备权限）或调整 `--boot-timeout`。这项检查不代表 amdxdna 等其他设备已有模块/固件或已通过 probe，也未评估付费模型的实际修复质量。

Step4 只从上一阶段读取 `<driver>_pci.c`。首先真实编译/链接 QEMU、启动 snapshot guest、等待 SSH、加载/重载模块并触发 probe，最后刷新 `lspci -k -s 00:04.0`；必须绑定到预期驱动。初检通过直接保存完整 C 和 run.json，不调用模型，也不加载静态分析。默认预期驱动和模块名都取 driver；若 Linux 驱动名、模块名与建模名称不同，通过 `--pci-driver`、`--module` 明确指定。

设备失败时仅启动一次 SDK query，发送完整 pci_template.txt、Step3 C、当前及相关历史失败记录、prompts/static_summary/step4.md 格式说明，以及 truman_loader.build_summary_step4 在内存提取的完整 probe 摘要。沿用 prompts/step4_agent.md 的最小修复规则，只开放两个 MCP server：evidence 提供 read_source/search_source；repair 提供 repair_probe。没有 analysis/analyze 工具。

`repair_probe(edits=[{"old":"唯一旧片段","new":"新片段"}])` 原子应用小补丁并执行真实构建及 guest/probe 检查。工具返回当前哈希、失败阶段/类别、命令结果、日志片段及预期/实际绑定；失败后继续在原会话定向修改。空 edits 可复检当前代码。保留已有注释、设备类型及已有模板结构；历史按 BAR 分发实现可沿用，不要求为匹配当前回调命名而重构。Step4 使用真实构建检查语法/API/链接，不额外重复 clangd。

成功后工具拒绝继续修改；模型最终仅返回已验证哈希、changes 和状态，宿主从候选文件保存完整设备。最终代码、验证输入和模型报告的哈希必须一致，且绑定到预期驱动。成功结果为 `step4/<driver>_pci.c`、`step4/run.json`，不生成模型报告文件；发布失败时恢复旧成功目录。

配置/依赖明确缺失时停止并记录原因；其他构建、启动和 probe 失败由 agent 结合日志判断。默认最多6次修复复检（不含初检）、35 turns、5400秒单会话期限和90000字符源码证据预算，参数为 `--step4-checks/--step4-turns/--step4-timeout/--step4-evidence-chars`。预算耗尽不另开会话。最终失败只写 `step4/failure.json`，保留原成功 C/run.json；记录宿主 stage、真实 failure_stage/failure_category、每次候选哈希与命令/日志片段、blocked_reason、缺失符号和 SDK 用量。日志片段有长度限制，截断会显式标记；不保存完整对话或中间候选。

guest/QEMU 参数与独立 run_qemu 共用：`--qemu-source`、`--qemu-build`、`--kernel`、`--image`、`--ssh-key`、`--ssh-port`、`--accel`、`--build-timeout`、`--boot-timeout`、`--probe-timeout` 等。默认使用现有 Linux 7.3.1 内核和 bullseye 镜像。Step4 使用 transient 运行模式，在临时日志删除前提取必要诊断，不在 run_qemu/out 重复发布产物；超时取消会等待 runner 清理其 VM 和临时 Meson 注册。probe 通过后的 `functional_verified` 仍为 false。

## 控制 token 与目录清理

优先使用静态分析与已有 step1 C，只查询会影响当前代码的缺失信息。初始 step2 不重复发送已经渲染进 C 的 replacements 或读节点索引；完整阶段摘要直接发送，缺口按源码定位查询。Step1 的 result.json 只由本阶段程序保存，不传给 Step2；后续阶段只交接 C，修复阶段另附失败记录。摘要可能较大，需为后续源码与完整 C 输出预留模型上下文。

EvidenceStore 在同一模型会话内抑制相同请求，重复搜索不再执行 rg；同文件重叠范围只返回未交付的行。默认读取40行、分页5条、搜索15条；单次响应上限12000字符。预算拒绝的结果不会登记为已读取。step3 是独立会话，拥有自己的证据记录；其内部多次修复不会重置去重记录。run.json 的 evidence_dedup 记录重复次数、省略行数和返回字符数，不保存额外正文。

这些限制减少新证据及后续上下文，但字符预算不是总 token 上限；模型思考、生成 C 和多轮重发历史仍有成本。需要更低预算时可传 `--step2-evidence-chars 80000 --step2-turns 40`，代价是复杂设备可能留下更多未决项或因会话上限失败。当前优化只做离线验证，尚无新的付费运行对比，不能承诺节省比例。

根目录的 QEMU 空构建目录已清理；clangd 子进程固定在 `.qemu-build` 下运行。`.venv` 是 SDK 依赖，`.qemu-build` 是真实编译数据库及生成头文件，`.deps` 是本地 libfdt 依赖，均保留且忽略提交。依赖包中的空 `__init__.py` / `py.typed` 等具有用途，不按文件大小删除。
