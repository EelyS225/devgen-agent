# QEMU 设备建模计划

目标：QEMU 8.2.10 虚拟 PCI 设备通过真实 Linux 驱动 probe，并尽量还原可观察功能，同时控制 token。

1. step1（已实现）：直接用 device/id_table/io 摘要确定 PCI ID 和 BAR 元数据，缺失或信息不足时沿 source 查源码，不开放 analysis；其他静态槽可选。
2. step2（已接入新摘要）：通过 truman_loader.build_summary_step2 在内存中提取 probe、MMIO 读写、候选读、调用链和 CFG，直接发送模型；仅开放 read_source/search_source，必要时按当前 PCI 变体查 Linux 源码，不再使用 analysis/read_nodes 或重复读节点索引。沿用 step1 骨架及旧建模目标。新输入方式仅离线验证，尚未付费运行；历史 amdxdna step1p1 产物不代表新流程效果。
3. step3 clangd 检查与自动修复（独立阶段，已调整为无静态分析）：只发送上一版 C、完整模板、当前 clangd 诊断和相关失败记录，不加载静态 summary/truman_format.md、不注册 analysis；报错后在一次 agent 会话内使用旧 step3 规则、源码补缺工具、补丁工具和 clangd 反复最小修复；历史 amdxdna 产物已通过 clangd，本轮未重跑。
4. step4（已实现）：复用 run_qemu/ 的真实链接、guest 和最终绑定检查；初检成功零 query，设备失败后在一个会话内通过 repair_probe 最小修改/复检。truman_loader.build_summary_step4、完整模板和 prompts/step4_agent.md 继续使用已提供静态证据，仅以源码工具补缺，不注册 analysis。

使用旧 DevGen_Core/prompts 的阶段和建模约束，只有工具/分析输入/输出协议显式适配。函数指针仍不支持静态传递分析，需要 agent 定向恢复当前变体的初始化绑定。

各阶段发送完整 pci_template.txt；Step1 仍只返回 ID/BAR 替换与 facts，Step2 在 Step1 代码上建模并直接提取 C，不做输出内容检查；Step3/Step4 在上一版代码上针对失败做最小修改。共享模板约束集中于 prompts/template_rules.md，阶段规则不重复展开。Step3 携带当前 clangd 失败、上一版 C 和已有 Step3 失败记录，不依赖静态分析；Step4 携带真实 runner 当前及相关历史失败、上一版 C 和完整 probe 摘要。

`--stage step1` 执行一次结构会话，`--stage step2` 执行一次行为会话，`--stage step3` 检查/修复已有行为代码，`--stage step4` 验证/修复 Step3 设备，`--stage all` 依次执行四个阶段。step3/step4 初检未通过才开启一次修复会话，不为演示自动复跑。step2 模型仅返回包含完整模板代码的 {"code":"..."}，程序保存 C 与 run.json；仅 step1 另保留 result.json，供程序处理，不传给下阶段模型。结果遵循 AGENTS.md，每例每阶段仅保留最新成功产物，默认无中间文件。具体运行机制见 docs/FLOW.md，状态和下一步以 PROGRESS.md 为准。

## 后续验证

1. 目标设备真实修复前补齐与 guest 内核匹配的模块、固件和驱动前提。已有镜像只安装了部分目标模块，不将环境缺失当作设备模型问题。
2. 使用 --stage step4 评估目标驱动的实际修复效果、会话轮数与用量；本轮不为展示启动付费模型。result_code=2 可能是构建或 SSH/probe 命令错误，按 stage/category 和日志定位。
3. 保持每阶段一次 query、精简产物及失败不覆盖成功的约束；需要更长启动时间或更多检查时由对应参数显式调整。
4. probe 通过后另行安排功能验证；间接调用和完整功能不能由静态摘要或驱动绑定结果推断。
