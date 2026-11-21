# 当前状态与下一步

## Agent 建模

- 主入口为 `agent_start.py`，`--stage all` 依次执行 step1、step2、step3，前一阶段失败即停止。
- step1 确定第一条 PCI ID 和 BAR，完整使用 id_table/io 摘要，缺口通过源码查询补齐。BAR 大小按最大访问末端向上取2的整数次幂，已确认事实由宿主渲染到 realize 初始化。
- step1 仍保留 result.json 供程序处理，内容不传给任何下阶段模型；Step2 仅从 Step1 读取 C，Step3/Step4 的上一阶段输入也仅为 C，另附相关失败/诊断。Step2/Step3 不生成 result.json，修复说明合并至 run.json，失败原因保存 failure.json；Step4 按相同规则规划。
- step2 基于 step1 骨架实现设备行为，只输出完整 C 的 JSON；直接接收新的完整阶段摘要，必要时按使用点查询 Linux 源码中的寄存器、结构和静态表。提示词移除旧 analysis/read_nodes 检索协议及重复读节点索引。宿主仅解析并提取非空 code 为 C，不做模板/占位符/API/语法输出检查，run.json 标明 structure_checked=false、syntax_checked=false。
- step3 使用真实 QEMU 编译数据库进行 clangd 检查，不加载静态分析 summary/truman_format.md、不注册 analysis；失败才启动一次修复会话，以小补丁反复检查，只有最终代码哈希匹配已通过的检查才发布。输入包括上一版 C、当前 clangd 诊断及已有 Step3 失败记录；历史记录不代表当前代码状态。step3不进行链接或probe验证。
- Step3 初检通过零 query；初检失败后只调用一次 query，同一会话内允许多次 repair_check，最终返回已验证哈希或 blocked_reason。blocked_reason/缺失符号写入失败原因，不自动开启第二次会话。Step4 的同一会话修复协议已写好，执行闭环仍待实现。
- 独立 --stage step3 的 prepare 已跳过 model.json 加载、schema/hash 检查和 Step1 prompt 组装；execute_step3 不接收原始 model。即使 analysis-dir 不存在，也能准备 Step3；编译数据库、clangd、模板和上一版 C 仍是必要输入。
- 提示词在 `prompt_builder.py`，证据/修复工具在 `evidence.py`。step1/step2 仅开放 read_source/search_source；step3 仅保留源码查询和 repair_check，不使用 analysis，不注册 qemu_read/qemu_search。
- 所有阶段发送完整 pci_template.txt，模板注释已更新为当前四阶段；共享约束在 prompts/template_rules.md，要求沿用模板/上一版实现、只改当前阶段相关部分。Step1 仍返回 ID/BAR replacements/facts，不要求生成完整 C。
- prompts/step4_agent.md 与 compose_step4 已准备：沿用旧 Step4 定向诊断、最小修复逻辑，发送完整模板、上一版 C、相关失败记录和静态摘要；计划使用源码工具及 repair_probe 小补丁/真实验证。本轮没有实现工具或执行 Step4。

## 静态证据

- 原始 model.json 保留完整证据；extract_mmio_reads.py、extract_step4_summary.py 已移到 new_devgen/，由 truman_loader.build_summary_step2/build_summary_step4 统一在内存提取，不经 CLI 或摘要文件中转。
- step2 摘要开头为 device、原始 probe，删除 schema_version/summary_type，其余提取内容保持原样。格式说明移至 prompts/static_summary/step2.md；不额外增加字段、裁剪 CFG 或候选读。
- step4 摘要删除 schema_version/summary_type，其余内容不变，提供 probe 可达调用链、函数 CFG、操作节点和未解析调用；格式说明移至 prompts/static_summary/step4.md。摘要和提示词已封装，尚未接入运行时修复 agent。
- 本次只做离线验证，未调用付费模型、编译或启动 QEMU。历史建模产物没有重跑。run.json 新增 Step2 提示词/摘要字符数及提取代码来源哈希；字符预算只约束源码工具返回，不代表总上下文或 token 上限。
- 三个现有设备已逐项核对：Step2 仅指定字段变更，Step4 仅删除指定两个字段，输入 model 未被修改；原位更新已有 Step2/Step4 导出 JSON，生产流程不依赖这些文件。Python 语法、包/脚本导入、四阶段完整模板/输入记录组装和 Step1/Step3 检索回归、模拟模型的 Step1 result 保存、Step2 不读取上阶段 JSON、Step3 单次 query 连续两次修复/检查及 blocked 原因保留均通过；实际 Claude CLI 初始化/get_mcp_status 确认只显示 read_source/search_source，未发送模型请求，临时检查产物已清理。
- 本次 Step3 去静态分析回归通过：不存在 analysis-dir 的独立准备、无 summary/字段手册的 prompt、一次 query 连续两次修复/复检及最终哈希均已离线验证。实际 Claude CLI 初始化/get_mcp_status 仅显示 evidence 的 read_source/search_source 与 repair 的 repair_check，未发送模型请求。提示词字符数与摘要内容、上下文风险记录在 docs/FLOW.md；未实测付费模型效果。
- 函数指针/间接调用不受当前静态分析完整支持，须按需回查具体变体和源码；静态可达不等于实际执行过。

## 真实构建与 probe

- `run_qemu/` 已独立可用，尚未接入agent_start.py。代码按职责拆为run_qemu.py、qemu_build.py、guest_probe.py。
- 运行过程为真实构建QEMU、启动snapshot guest、SSH检查、必要时加载/卸载/再加载驱动并触发drivers_probe、刷新最终lspci、采集诊断和关机。没有额外设备列表或同步bind测试。
- 保留旧返回契约：(0,true)=完成并绑定，(0,false)=完成但未绑定，(1,false)=启动/SSH就绪失败，(2,false)=构建或远程命令失败；具体原因保存在运行信息中。
- 本机使用QEMU 8.2.10、Linux 7.3.1及Debian bullseye。Linux由用户base.config适配构建；内核、磁盘、SSH密钥和六个目标模块已就绪，启动和安装模块不依赖Docker。
- GPT-5.1的wdt_pci、pcwd_pci、hpilo、phantom、8139too、ie31200_edac六个原始模型已实际完成probe并绑定到预期驱动。未验证完整功能，六个样本也不代表全体模型正确率。
- 本批运行结果及日志已按用户要求删除。后续运行将重新创建out目录；环境准备和运行方法见 `run_qemu/README.md`。

## 保留产物与边界

- `results/amdxdna/step1p1/` 保留已有三个阶段产物，记录为clangd通过、链接及probe未验证；不能混同上述GPT-5.1旧模型的probe结果。
- `results/aic94xx/` 保留step1产物及step2失败记录；rtw88_8822be尚无正式建模产物。
- 正式结果按阶段保留；失败不覆盖已有成功，不保存完整对话、重复证据或临时代码。无用的两个.step1会话残留已清理。
- `.qemu-build`、`run_qemu/.linux-build`、镜像和模块属于必要依赖，保留且Git忽略。源码、用户base.config与原环境说明保留。

## 下一步

1. 按 PLAN.md 的 step4 方案接入现有 run_qemu.run_probe：初检通过零修复会话，设备代码问题才开启一次会话，通过小补丁和真实复检完成闭环；本轮尚未实现。
2. Step4 通过已准备的 compose_step4 输入完整模板、上一版 C、带哈希的相关运行失败记录、完整 probe 摘要，仅用 Linux 源码工具补缺。按失败阶段/类别处理环境和依赖问题，不把返回码 2 一律归为编译错误。
3. 对最终代码与验证哈希一致且绑定预期驱动的候选发布成功；次数/时间/证据预算耗尽则失败并保留旧成功产物。后续验证 amdxdna 等设备前先补齐模块、固件和驱动要求；probe 通过后另做功能验证。
4. 新摘要可能较大（aic94xx/amdxdna Step2 约 24 万字符，完整 user prompt 约29～30万字符）；Step1 约2万，amdxdna Step3 加已有 C/诊断约4.7万。固定部分/实例长度和动态字段已记录于 docs/FLOW.md。后续真实运行前确认实际 --model 的上下文、输出和工具余量，再实测轮次、用量和建模效果；当前没有目标 tokenizer 精确计数或自动上下文预检，本轮不承诺 token 节省比例。
