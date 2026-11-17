# 当前进度与下一步

## 已完成

- 当前三个 truman-llm-v3 分析样本字段清单；摘要、分页分析查询和按行源码读取。
- Claude Agent SDK step1，默认使用用户既有 DeepSeek 配置；旧 system/step0/step1/iteration 提示词复用与显式适配。
- 静态占位符渲染、事实/证据引用与未决项输出。
- 输出精简：每设备仅保留一份结果；prepare 不写文件，SDK 临时会话退出清理。准则见 AGENTS.md。

## 当前保留的实测结果

`results/amdxdna/step1/` 只保留原先第一轮成功的 agent step1：19 次工具调用，result_status=partial，SDK success。使用 v1 prompt；并非当前 v2 prompt 的模型效果验证。第二轮及所有离线副本和全文日志已清理，没有再次调用模型。

C 为结构阶段产物，未编译、未验证 probe。aic94xx/rtw88_8822be 尚未实际调用模型。

## 必须保留的复核结论

- NPU1 为 0x1022:0x1502，revision 应为 0x00，旧模板固定0x01会导致匹配失败。见 amdxdna_pci_drv.c:65、344-380。
- aie2_pci.c:489-497 拒绝已识别的 hypervisor 环境并要求 IOMMU group；后续 guest 方案必须处理，单靠寄存器实现不够。
- aie2_pci.c:506-523 的固件由 guest Linux 请求；QEMU 应模拟上传与设备响应协议，不是把 guest 固件请求直接变成主机文件加载。
- MSI-X 向量数需要覆盖协议索引，不能仅因 nvec>0 就认定一个够用。见 aie2_pci.c:112、380、559-570 和 aie2_message.c:250。
- 保留结果中的派生寄存器宏由旧 prompt 生成；当前 v2 恢复旧 literal-only 约束，后续使用时必须审查。

## 下一步

1. 在确实需要模型验证时仅运行一次当前 v2 step1；成功替换现存结果，不额外复跑或留历史副本。
2. 基于 facts/unresolved 实现 step2，处理 revision、BAR、PSP/SMU/mailbox、IRQ/DMA 和环境前提。
3. 接入 QEMU 编译及 guest probe，再验证功能。不得把结构代码当最终可运行设备。
4. 需要日志诊断/实验比较时按用户需求临时启用，避免默认保存不必要中间文件。

## 本轮验证

12 项离线测试通过，包括模拟一次 query 只写三个结果文件、失败保留旧成功产物。prepare 验证通过且不落盘。本轮无 API 调用。
