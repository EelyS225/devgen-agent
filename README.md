# DevGen Agent

根据 Linux 驱动的静态分析结果，生成 QEMU PCI 虚拟设备，并通过真实驱动 probe 检查设备能否正常绑定。验证失败时，agent 会根据日志修改设备代码，在同一次会话中继续构建和验证。

目标环境为 **QEMU 8.2.10 / x86_64**。通过 probe 表示驱动初始化和绑定成功，完整设备功能仍需进一步测试。

## 工作流程

| 阶段 | 做什么 |
|---|---|
| Step1 | 确定 PCI ID、BAR 等设备结构 |
| Step2 | 根据驱动证据实现寄存器和设备行为，生成完整 C 源码 |
| Step3 | 使用 clangd 检查代码，报错时自动修复 |
| Step4 | 编译并链接 QEMU，启动 guest、验证驱动绑定，失败时继续修复 |

## 安装与准备

需要 Python 3.10+。克隆后，在仓库目录中安装依赖：

```bash
git clone https://github.com/EelyS225/devgen-agent.git new_devgen
cd new_devgen
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
```

编辑 `.env`，填写 `DEEPSEEK_API_KEY`。默认通过 Claude Agent SDK 调用 DeepSeek，模型为 `deepseek-flash`；可用 `--model` 指定其他模型。使用 Anthropic 时，设置对应密钥并传入 `--provider anthropic`。

运行前还需准备：

- **静态分析输入**：Truman `truman-llm-v3` 格式，放在 `<analysis-dir>/<driver>/model.json`。
- **Linux 源码**：与静态分析对应的版本，供 agent 按需查询。
- **Step3 检查环境**：clangd、已配置的 QEMU 构建目录及 `compile_commands.json`。
- **Step4 运行环境**：Linux 内核、guest 镜像、SSH 密钥，以及镜像内匹配的驱动模块和固件。

QEMU 构建目录须放在仓库的 `.qemu-build/` 下。详细准备方法见 [QEMU 与 guest 环境说明](run_qemu/README.md)。源码依赖、镜像、固件、静态分析输入和真实密钥需要单独准备，不随仓库提供。

## 运行完整流程

以下命令均在仓库目录执行。将 `/path/to/...` 换成本机实际路径；驱动名以 `rtw88_8822be` 为例：

```bash
.venv/bin/python agent_start.py rtw88_8822be \
  --stage all \
  --env-file .env \
  --analysis-dir /path/to/new_staticAnalyze \
  --source-root /path/to/linux-source \
  --qemu-source /path/to/qemu-8.2.10 \
  --qemu-build "$PWD/.qemu-build" \
  --kernel /path/to/bzImage \
  --image /path/to/bullseye.img \
  --ssh-key /path/to/bullseye.id_rsa \
  --pci-driver rtw88_8822be \
  --module rtw88_8822be \
  --accel kvm
```

`--stage all` 从 Step1 开始顺序执行，某一步失败后停止。默认仅执行 Step1。主机不能使用 KVM 时，可改为 `--accel tcg`。

如果环境已经按默认目录准备好，可以省略 QEMU、内核、镜像和 SSH 路径参数。`.env` 放在仓库根目录时仍需传入 `--env-file .env`。

常用选项：

| 参数 | 用途 |
|---|---|
| `--stage step1\|step2\|step3\|step4\|all` | 选择执行阶段 |
| `--prepare` | 检查输入，不调用模型、不构建或启动 guest |
| `--case NAME` | 将结果放到该设备的独立 case 目录 |
| `--model NAME` | 指定模型 |
| `--pci-driver NAME` / `--module NAME` | 指定预期绑定的驱动名和 modprobe 模块名 |
| `--step4-checks N` | Step4 修复验证次数，默认 6 次，不含初检 |
| `--step4-evidence-chars N` | Step4 源码查询字符预算，默认 90000 |

使用 `--help` 查看全部参数。Step4 初检成功时直接保存，不调用修复模型；失败后会在一次会话内反复修改和验证，直到成功、遇到阻塞或预算耗尽。

## 结果与重试

结果写入仓库内的 `results/<driver>/`：

```text
results/rtw88_8822be/
├── step1/     # 设备骨架、result.json、run.json
├── step2/     # 完整 C 源码、run.json
├── step3/     # 检查通过的 C 源码、run.json
└── step4/     # probe 通过的完整 C 源码、run.json
```

失败时查看对应阶段的 `failure.json`，其中记录错误阶段、日志和阻塞原因。失败不会覆盖已有成功产物。

已有 Step3 结果时，将运行命令中的 `--stage all` 改成 `--stage step4` 即可重试，无需重新建模前三阶段。若使用过 `--case`，重试时保持相同值。当前失败候选退出时会清理，重跑 Step4 会从 Step3 代码开始，并参考已有失败记录。

## 更多说明

- [流程与实现细节](docs/FLOW.md)
- [QEMU、内核、镜像与固件准备](run_qemu/README.md)
- [独立克隆与 GitHub 提交](docs/GITHUB.md)
- [开发进度](PROGRESS.md)
