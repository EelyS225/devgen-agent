# QEMU 设备建模计划

目标：QEMU 8.2.10 虚拟 PCI 设备通过真实 Linux 驱动 probe，并尽量还原可观察功能，同时控制 token。

1. step1（已实现）：直接用 device/id_table/io 摘要确定 PCI ID 和 BAR 元数据，缺失或信息不足时沿 source 查源码，不开放 analysis；其他静态槽可选。
2. step2（已接入新摘要）：通过 truman_loader.build_summary_step2 在内存中提取 probe、MMIO 读写、候选读、调用链和 CFG，直接发送模型；仅开放 read_source/search_source，必要时按当前 PCI 变体查 Linux 源码，不再使用 analysis/read_nodes 或重复读节点索引。沿用 step1 骨架及旧建模目标。新输入方式仅离线验证，尚未付费运行；历史 amdxdna step1p1 产物不代表新流程效果。
3. step3 clangd 检查与自动修复（独立阶段，已调整为无静态分析）：只发送上一版 C、完整模板、当前 clangd 诊断和相关失败记录，不加载静态 summary/truman_format.md、不注册 analysis；报错后在一次 agent 会话内使用旧 step3 规则、源码补缺工具、补丁工具和 clangd 反复最小修复；历史 amdxdna 产物已通过 clangd，本轮未重跑。
4. step4（摘要和提示词已封装，运行时修复待实现）：truman_loader.build_summary_step4 提供 probe 可达证据，删除 schema_version/summary_type，其余内容不变。prompts/step4_agent.md 复用旧 Step4 的定向诊断与最小修复逻辑；compose_step4 已支持完整模板、上一版 C、相关失败记录和摘要。后续复用 run_qemu/ 完成真实验证闭环。

使用旧 DevGen_Core/prompts 的阶段和建模约束，只有工具/分析输入/输出协议显式适配。函数指针仍不支持静态传递分析，需要 agent 定向恢复当前变体的初始化绑定。

各阶段发送完整 pci_template.txt；Step1 仍只返回 ID/BAR 替换与 facts，Step2 在 Step1 代码上建模并直接提取 C，不做输出内容检查；Step3/Step4 在上一版代码上针对失败做最小修改。共享模板约束集中于 prompts/template_rules.md，阶段规则不重复展开。Step3 已携带当前 clangd 失败、上一版 C 和已有 Step3 失败记录，不依赖静态分析；Step4 相同输入契约已写入提示词，但未执行。

`--stage step1` 执行一次结构会话，`--stage step2` 执行一次行为会话，`--stage step3` 检查/修复已有行为代码，`--stage all` 依次执行三个阶段；step3 初检未通过才开启一次修复会话，不为演示自动复跑。step2 模型仅返回包含完整模板代码的 {"code":"..."}，程序保存 C 与 run.json；仅 step1 另保留 result.json，供程序处理，不传给下阶段模型。结果遵循 AGENTS.md，每例每阶段仅保留最新成功产物，默认无中间文件。具体运行机制见 docs/FLOW.md，状态和下一步以 PROGRESS.md 为准。

## step4 后续实现方案（本轮仅规划）

1. 在 agent_start.py 接入独立 step4，复用 run_qemu.run_probe 对 step3 C 做一次真实构建、guest 启动和最终驱动绑定检查。初检成功直接保存验证结果，不启动修复会话；不在本轮改变 --stage all 的含义。
2. 按 stage、failure_category 和命令结果区分编译、环境/模块/固件、启动及设备行为失败；result_code=2 也可能是 SSH/probe 命令错误，不能一律判为编译错误。只对有设备代码证据的可修复问题启动一次修复会话，环境缺口明确返回。
3. 使用 compose_step4 发送完整模板、上一版 C、带代码哈希的当前及相关历史失败记录（构建/VM/QEMU/dmesg/probe 日志）、格式说明及摘要。直接使用静态证据，仅开放 Linux read_source/search_source 补缺；遇到间接调用沿变体操作表查实际目标，不使用 analysis MCP。
4. 实现提示词中约定的 repair_probe 固定候选工具，在同一会话内顺序应用小补丁、clangd 检查和真实 run_probe 复检；设置检查次数/时间/证据预算，不按失败次数重启付费会话。复用 run_qemu 现有构建锁、临时注册与 VM 清理；每次返回候选哈希和相关诊断供下一次修复。工具尚未实现，当前只准备提示词协议。
5. 发布时核对最终 C 哈希与真实验证输入一致、绑定到预期驱动，才置 probe_verified=true；失败保留旧成功产物。沿用现有精简产物规则，不额外保存摘要或完整对话。probe 成功后再另行安排功能验证。
