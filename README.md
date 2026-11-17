# 静态分析优先的 QEMU 设备建模

目标：建模 QEMU 8.2.10 虚拟 PCI 设备，使 Linux 驱动通过真实 probe，并尽量还原功能，同时节省 token。当前只实现 step1 结构阶段，尚未实现行为、编译与 guest 验证闭环。

## 使用

从项目根目录运行：

```bash
# 一次 step1 agent 会话
new_devgen/.venv/bin/python -m new_devgen.agent_step1 amdxdna

# 仅在内存中检查输入；不调用模型、不写文件
new_devgen/.venv/bin/python -m new_devgen.agent_step1 amdxdna --prepare

# 离线测试
new_devgen/.venv/bin/python -m unittest discover -s new_devgen/tests -v
```

可将驱动名换成 aic94xx 或 rtw88_8822be。默认读取 `new_staticAnalyze/.env` 的 DEEPSEEK_API_KEY，通过 Claude Agent SDK 使用 DeepSeek Anthropic-compatible 接口及 deepseek-v4-pro；没有自动追加第二次 step1。

参数：`--source-root`、`--analysis-dir`、`--env-file`、`--provider deepseek|anthropic`、`--model`、`--timeout`（默认600秒）、`--evidence-chars`（默认90000字符）、`--max-turns`（默认18）、`--max-budget-usd`。
SDK max_turns 在已有运行中与返回统计不一致，不当作严格费用上限；宿主另有时间/证据字符限制。费用字段是 SDK 返回值，不是已核对账单。

## 结果保存

每个设备仅保留一份成功的 step1 结果：

```text
results/amdxdna/step1/
  amdxdna_pci.c   # 静态结构 C 中间产物
  result.json    # 替换、事实/证据引用、未决项、下一步
  run.json       # 模型、输入哈希、校验、usage、运行状态
```

新成功结果替换该设备旧结果。失败不会覆盖成功产物，只更新精简 `failure.json`；下次成功删除该文件。没有历史时间戳副本、完整对话、原始响应、工具全文、prompt/模板/摘要快照、重放文件。SDK 临时目录退出时清理。`--prepare` 不产生目录。

当前保留的 amdxdna 结果来自历史第一轮成功会话；不是按新版提示词重跑的结果。result_status=partial，C 内仍有行为与未知静态占位符，不是可运行的最终设备。aic94xx 和 rtw88_8822be 尚未真实调用模型，原先的空准备目录已移除。

## 提示词与取证

`prompt_builder.py` 直接读取 `DevGen_Core/prompts/system.txt`、`step0.txt`、`step1.txt`、`step1_iteration.txt`，保留旧流程的静态提取与增量约束，仅显式适配 agent/新分析/输出协议。`prompts/agent_adapter.md` 描述工具及协议，`prompts/truman_format.md` 解释字段。模板是旧 pci_template.txt 的副本。

程序完整加载 model.json，模型初始只接收结构摘要及字段清单；完整 CFG/ops/read_uses/write_value 保留在内存，通过 analysis 查询。未知或解析失败时按路径行号 read_source，必要时在限定范围 search_source。只有这三个只读工具，无子 agent。

模型返回静态 replacements/facts/unresolved/next_steps，由宿主渲染模板；证据引用随 result.json 保存，不另存全文证据。结构校验不能证明 C 语法或设备语义正确。源码行号要求源码版本与分析匹配，尚无源码树全量校验。

详细流程见 [docs/FLOW.md](docs/FLOW.md)，进度见 [PROGRESS.md](PROGRESS.md)，开发时遵循 [AGENTS.md](AGENTS.md)。
