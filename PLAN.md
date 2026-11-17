# QEMU 设备建模计划

目标：QEMU 8.2.10 虚拟 PCI 设备通过真实 Linux 驱动 probe，并尽量还原可观察功能，同时控制 token。

1. step1（已实现）：新静态分析字段解释、结构摘要、按需回查源码、结构模板补全、事实与未知项。
2. step2（下一阶段）：按目标 PCI 变体的证据实现 BAR、MMIO/PIO、IRQ、DMA、reset、固件/mailbox 协议；修复模板中有证据的配置冲突。
3. step3：QEMU 编译/clangd 诊断与修复。
4. step4：guest 绑定/probe 日志闭环，之后增加功能验证。

使用旧 DevGen_Core/prompts 的阶段和建模约束，只有工具/分析输入/输出协议显式适配。函数指针仍不支持静态传递分析，需要 agent 定向恢复当前变体的初始化绑定。

每次命令只执行一次 step1 agent 会话，不为演示自动复跑。结果遵循 AGENTS.md：仅保留最新成功产物、结构化证据与精简元信息，默认无中间文件。具体运行机制见 docs/FLOW.md，状态和下一步以 PROGRESS.md 为准。
