# 当前状态与下一步

## GitHub 发布准备

- 独立仓库位于 new_devgen，运行所需六个旧提示词已按原字节复制至 prompts/legacy，prompt_builder 和运行来源哈希统一读取该目录；无需上传完整 DevGen_Core。
- 保留 agent、提示词、模板、验证和镜像准备脚本、base.config、测试及文档；忽略源码依赖、构建缓存、镜像、固件、静态输入、结果和真实密钥配置。新增 .env.example 及 docs/GITHUB.md，说明独立克隆、路径配置和推送方式。
- 仅含 Git 提交文件的独立临时检出已通过13项离线测试及脚本 prepare，所在父目录没有 DevGen_Core；六个内置提示词与原文件字节一致。暂存文件及既有历史的常见密钥模式检查未发现匹配，未提交镜像/源码依赖或运行结果；未发送付费模型请求。

## Agent 建模

- 主入口为 `agent_start.py`，支持独立 `--stage step4`，`--stage all` 依次执行四阶段，前一阶段失败即停止；all 现在包含真实 guest/probe。
- step1 确定第一条 PCI ID 和 BAR，完整使用 id_table/io 摘要，缺口通过源码查询补齐。BAR 大小按最大访问末端向上取2的整数次幂，已确认事实由宿主渲染到 realize 初始化。
- step1 仍保留 result.json 供程序处理，内容不传给任何下阶段模型；Step2 仅从 Step1 读取 C，Step3/Step4 的上一阶段输入也仅为 C，另附相关失败/诊断。Step2/Step3/Step4 不生成 result.json，修复说明合并至 run.json，失败原因保存 failure.json。
- step2 基于 step1 骨架实现设备行为，只输出完整 C 的 JSON；直接接收新的完整阶段摘要，必要时按使用点查询 Linux 源码中的寄存器、结构和静态表。提示词移除旧 analysis/read_nodes 检索协议及重复读节点索引。宿主仅解析并提取非空 code 为 C，不做模板/占位符/API/语法输出检查，run.json 标明 structure_checked=false、syntax_checked=false。
- step3 使用真实 QEMU 编译数据库进行 clangd 检查，不加载静态分析 summary/truman_format.md、不注册 analysis；失败才启动一次修复会话，以小补丁反复检查，只有最终代码哈希匹配已通过的检查才发布。输入包括上一版 C、当前 clangd 诊断及已有 Step3 失败记录；历史记录不代表当前代码状态。step3不进行链接或probe验证。
- Step3 初检通过零 query；初检失败后只调用一次 query，同一会话内允许多次 repair_check，最终返回已验证哈希或 blocked_reason。Step4 同样初检通过零 query；失败后在一个会话内通过 repair_probe 小补丁和真实构建/guest/probe 复检，直至成功、环境阻塞或预算耗尽，不自动开启第二次会话。
- 独立 --stage step3 的 prepare 已跳过 model.json 加载、schema/hash 检查和 Step1 prompt 组装；execute_step3 不接收原始 model。即使 analysis-dir 不存在，也能准备 Step3；编译数据库、clangd、模板和上一版 C 仍是必要输入。
- 提示词在 `prompt_builder.py`，证据/修复工具在 `evidence.py`。step1/step2 仅开放 read_source/search_source；step3 仅保留源码查询和 repair_check，不使用 analysis，不注册 qemu_read/qemu_search。
- 所有阶段发送完整 pci_template.txt，模板注释已更新为当前四阶段；共享约束在 prompts/template_rules.md，要求沿用模板/上一版实现、只改当前阶段相关部分。Step1 仍返回 ID/BAR replacements/facts，不要求生成完整 C。
- Step4 已接入 prompts/step4_agent.md 与 compose_step4：沿用旧 Step4 定向诊断、最小修复逻辑，失败时发送完整模板、上一版 C、当前和历史失败及静态摘要。仅注册 read_source/search_source/repair_probe，未启用 analysis/analyze。真实构建已覆盖语法/API/链接，无重复 clangd。最终发布核对当前代码、验证和报告哈希及预期驱动；目录替换错误会恢复旧成功目录。

## 静态证据

- 原始 model.json 保留完整证据；extract_mmio_reads.py、extract_step4_summary.py 已移到 new_devgen/，由 truman_loader.build_summary_step2/build_summary_step4 统一在内存提取，不经 CLI 或摘要文件中转。
- step2 摘要开头为 device、原始 probe，删除 schema_version/summary_type，其余提取内容保持原样。格式说明移至 prompts/static_summary/step2.md；不额外增加字段、裁剪 CFG 或候选读。
- step4 摘要删除 schema_version/summary_type，其余内容不变，提供 probe 可达调用链、函数 CFG、操作节点和未解析调用；格式说明在 prompts/static_summary/step4.md。只在初检失败且需要修复会话时加载原始 model 并在内存提取，不保存副本。
- 新静态摘要之前仅做离线验证，未以付费模型重跑历史建模产物。run.json 保留 Step2 提示词/摘要字符数及提取代码来源哈希；字符预算只约束源码工具返回，不代表总上下文或 token 上限。
- 三个现有设备已逐项核对：Step2 仅指定字段变更，Step4 仅删除指定两个字段，输入 model 未被修改；原位更新已有 Step2/Step4 导出 JSON，生产流程不依赖这些文件。Python 语法、包/脚本导入、四阶段完整模板/输入记录组装和 Step1/Step3 检索回归、模拟模型的 Step1 result 保存、Step2 不读取上阶段 JSON、Step3 单次 query 连续两次修复/检查及 blocked 原因保留均通过；实际 Claude CLI 初始化/get_mcp_status 确认只显示 read_source/search_source，未发送模型请求，临时检查产物已清理。
- 本次 Step3 去静态分析回归通过：不存在 analysis-dir 的独立准备、无 summary/字段手册的 prompt、一次 query 连续两次修复/复检及最终哈希均已离线验证。实际 Claude CLI 初始化/get_mcp_status 仅显示 evidence 的 read_source/search_source 与 repair 的 repair_check，未发送模型请求。提示词字符数与摘要内容、上下文风险记录在 docs/FLOW.md；未实测付费模型效果。
- Step4 新增13项离线回归通过：初检零 query、同一 query 两次修复、拒绝虚假成功/错误哈希或驱动、保留旧成功产物和失败阶段/日志、blocked_reason/缺失符号、次数/轮数预算、临时日志清理、子进程取消、真实 Meson 注册回滚和发布失败恢复。实际 CLI init/get_mcp_status 确认 evidence 的 read_source/search_source 和 repair 的 repair_probe 均 connected；没有发送付费模型请求。独立 Step4 --prepare 通过。
- 函数指针/间接调用不受当前静态分析完整支持，须按需回查具体变体和源码；静态可达不等于实际执行过。

## 真实构建与 probe

- `run_qemu/` 独立可用且已接入 agent_start.py 的 Step4。代码按职责拆为 run_qemu.py、qemu_build.py、guest_probe.py；共用 guest 路径/超时参数和原有构建锁/清理。Step4 transient 模式返回必要日志片段，不重复落盘到 out。
- 运行过程为真实构建QEMU、启动snapshot guest、SSH检查、必要时加载/卸载/再加载驱动并触发drivers_probe、刷新最终lspci、采集诊断和关机。没有额外设备列表或同步bind测试。
- 保留旧返回契约：(0,true)=完成并绑定，(0,false)=完成但未绑定，(1,false)=启动/SSH就绪失败，(2,false)=构建或远程命令失败；具体原因保存在运行信息中。
- 本机使用 QEMU 8.2.10、Linux 7.3.1 及 Debian bullseye。已按用户请求完成 base.config 的完整模块构建：保留原 2663 个 =m 选项，额外启用 Loongson I2S platform 来补齐 Linux Kconfig 遗漏的 PCM 依赖；2732 个实际模块及依赖索引全部写入默认镜像，depmod 未解析符号检查通过。base.config 和 Linux 源码未修改。
- 用户提供的 linux-firmware-20260410.tar.gz 全部 4599 个文件及 WHENCE 的1967 个固件别名链接已写入 image/bullseye.img，保留暂存 rootfs/lib/firmware 供重装。7344 个模块/固件/索引文件逐一读回核对 SHA256、链接目标核对和 e2fsck 全部通过。镜像4 GiB，未扩容；真实 KVM guest 确认2732 个模块、4599 个固件文件、1967 个链接及目标驱动依赖解析，内核版本7.3.1。无付费模型调用。
- 包内不含 aic94xx-seq.fw，该固件仍需补充；Realtek rtw8822b 及 AMD NPU 1502 固件已在 guest 中可访问。amdxdna 的虚拟化检测和 IOMMU 前提仍存在，安装完备不代表设备 probe 成功。
- GPT-5.1的wdt_pci、pcwd_pci、hpilo、phantom、8139too、ie31200_edac六个原始模型已实际完成probe并绑定到预期驱动。未验证完整功能，六个样本也不代表全体模型正确率。
- 本批运行结果及日志已按用户要求删除。后续运行将重新创建out目录；环境准备和运行方法见 `run_qemu/README.md`。
- 本次 Step4 使用旧 GPT-5.1 的 wdt_pci 样本进行临时集成检查：默认 TCG 下真实链接成功，但 guest 网络服务未在240秒内就绪，按 boot/boot_or_ssh_timeout 记录失败。改用现有 --accel kvm 后真实构建、启动和最终 wdt_pci 绑定成功，agent_calls=0，保存 C 与验证输入一致；Meson 注册恢复且临时测试结果已清理，没有覆盖正式 results。未调用付费模型，实际模型的设备修复质量仍待评估。

## 保留产物与边界

- `results/amdxdna/step1p1/` 保留已有三个阶段产物，记录为clangd通过、链接及probe未验证；不能混同上述GPT-5.1旧模型的probe结果。
- `results/aic94xx/` 保留step1产物及step2失败记录；rtw88_8822be尚无正式建模产物。
- 正式结果按阶段保留；失败不覆盖已有成功，不保存完整对话、重复证据或临时代码。无用的两个.step1会话残留已清理。
- `.qemu-build`、`run_qemu/.linux-build`、镜像和模块属于必要依赖，保留且Git忽略。源码、用户base.config与原环境说明保留。

## 下一步

1. 评估目标设备真实 Step4 修复质量前先补齐 guest 模块、固件和驱动前提；amdxdna 等设备不能仅凭已有 clangd 结果推断可直接 probe。
2. 后续按需调用付费模型评估实际修复轮数、用量与成功率。本轮不为展示重复建模或另开付费会话。
3. 检查通过的设备再做完整功能验证；Step4 的 probe_verified=true 不等于 functional_verified=true。失败详情集中在该阶段 failure.json，原成功产物保留。
4. 新摘要可能较大（aic94xx/amdxdna Step2 约 24 万字符，完整 user prompt 约29～30万字符）；Step1 约2万，amdxdna Step3 加已有 C/诊断约4.7万。固定部分/实例长度和动态字段已记录于 docs/FLOW.md。后续真实运行前确认实际 --model 的上下文、输出和工具余量，再实测轮次、用量和建模效果；当前没有目标 tokenizer 精确计数或自动上下文预检，本轮不承诺 token 节省比例。
