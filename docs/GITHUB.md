# 发布与独立克隆

Git 仓库根目录是 `new_devgen/`，不是其父目录 `DevGen-main/`。

## 提交范围

提交 Python agent、证据/MCP 工具、静态摘要提取器、全部运行提示词、PCI 模板、依赖声明、测试、QEMU/guest 验证与镜像准备脚本、base.config 及文档。

`prompts/legacy/` 内置运行所需的六个旧提示词。运行时不再读取仓库外的 `DevGen_Core/prompts`，无需上传整个旧项目。

以下内容由 `.gitignore` 排除：QEMU/Linux 源码、构建目录、Python 虚拟环境、镜像、固件归档及暂存文件、静态分析输入、结果、日志、真实 `.env` 和 SSH 私钥。现有大型目录仍保留在本机。

## 推送 GitHub

先在 GitHub 建一个空仓库，不勾选初始化 README、许可证或 .gitignore。然后执行，替换远程 URL：

```bash
cd /home/eely/DevGen-main/new_devgen

git remote add origin git@github.com:YOUR_ACCOUNT/YOUR_REPOSITORY.git
git push -u origin main
```

若使用 HTTPS，远程地址改成 `https://github.com/YOUR_ACCOUNT/YOUR_REPOSITORY.git`，使用 GitHub 支持的凭据登录。已有 origin 时，使用 `git remote set-url origin ...`。不需要 force push。

发布前可检查：

```bash
git status --short
git show --stat --oneline HEAD
git ls-files
```

`.gitignore` 不会自动取消已跟踪文件；以后若误提交大文件或真实密钥，应先处理跟踪记录与历史，不能只添加忽略规则。

## 新机器克隆和运行

为沿用包名和测试入口，将仓库克隆到名为 `new_devgen` 的目录。推荐布局：

```text
workspace/
  new_devgen/                 # 此仓库
  qemu-8.2.10/                # 外部依赖，单独获取
```

```bash
git clone git@github.com:YOUR_ACCOUNT/YOUR_REPOSITORY.git new_devgen
cd new_devgen
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
# 在本机编辑 .env，填写 API key；不要提交真实值。
```

Python 需要 3.10 或更高版本。agent 使用 Claude Agent SDK；静态摘要由已有 Truman `truman-llm-v3` 格式的 model.json 提供，本仓库不包含分析器或 Linux 全量证据。

在本仓库内可直接使用脚本入口；所有非本机默认路径应显式指定：

```bash
.venv/bin/python agent_start.py rtw88_8822be \
  --stage all \
  --env-file .env \
  --analysis-dir /absolute/path/to/analysis \
  --source-root /absolute/path/to/matching-linux-source \
  --qemu-source /absolute/path/to/qemu-8.2.10 \
  --qemu-build "$PWD/.qemu-build" \
  --kernel /absolute/path/to/bzImage \
  --image /absolute/path/to/bullseye.img \
  --ssh-key /absolute/path/to/bullseye.id_rsa \
  --pci-driver rtw88_8822be --module rtw88_8822be --accel kvm
```

analysis 目录结构为 `<analysis-dir>/<driver>/model.json`。结果写入本仓库 `results/<driver>/`，该目录默认不提交。

运行 Step3/Step4 前，须按 [run_qemu/README.md](../run_qemu/README.md) 配置 QEMU 8.2.10 x86_64-softmmu 构建及 compile_commands.json，安装 clangd、ninja、rg、SSH 等工具，并单独准备匹配版本的 Linux 内核、模块、固件、guest 镜像与 SSH 密钥。QEMU 构建必须位于仓库 `.qemu-build` 下。`run_qemu/paths.sh` 中的 Linux 构建路径可用 LINUX_SOURCE/LINUX_BUILD 环境变量覆盖。源码查询应使用与静态分析对应的 Linux 树。

仅 Step1/Step2 建模不需要启动 guest；Step3 需要真实 QEMU 编译数据库和 clangd；Step4 还需要完整的 guest/probe 环境。仓库携带的是这些依赖的配置和准备脚本，克隆本身不会带入本机已经构建的环境。

离线测试从克隆目录的父目录运行：

```bash
new_devgen/.venv/bin/python -m unittest discover -s new_devgen/tests -v
```
