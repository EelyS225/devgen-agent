# 本机真实构建、启动、probe 与绑定验证

入口为本目录run_qemu.py。agent_start.py 的 Step4 已复用同一 runner 完成真实链接、guest/probe 及单会话内修复；初检成功不调用模型。旧DevGen_Core未修改。

## 镜像制作方式

已有image/bullseye.img已完成Linux 7.3.1 guest启动、SSH及wdt_pci绑定验证，可直接复用。Docker只是制作环境，运行guest不依赖Docker。mkfs.ext4 -d从rootfs填充ext4，与loop挂载后cp -a均可制作镜像；关键是权限、设备节点、网络、SSH和内核模块正确。无需修改主机sudoers，手动方式在需要时输入sudo密码。

在宿主机手动制作时，以下命令使用新目录image-manual，避免覆盖现有镜像和密钥：

```bash
sudo apt update
sudo apt install debootstrap debian-archive-keyring ca-certificates \
  openssh-client e2fsprogs curl python3

cd /home/eely/DevGen-main
IMAGE_DIR=/home/eely/DevGen-main/new_devgen/run_qemu/image-manual \
  bash new_devgen/run_qemu/prepare_image_manual.sh
```

prepare_image_manual.sh下载官方syzkaller create-image.sh，显式指定-a x86_64 -d bullseye -s 4096；沿用其debootstrap、SSH、网络、ext4格式化、loop挂载及cp -a。仅调整probe所需包列表（SSH、kmod、pciutils、tree、udev、网络工具）并显式指定Debian源。原文保留为create-image.sh，适配版为create-image-host.sh。新上游默认trixie，与旧说明不同，故固定bullseye。存在rootfs、磁盘或密钥时拒绝覆盖。

制作后安装与当前bzImage匹配的模块。在同一个终端执行：

```bash
PROBE_DIR=/home/eely/DevGen-main/new_devgen/run_qemu
IMAGE_DIR="$PROBE_DIR/image-manual"
MODULE_ROOT="$PROBE_DIR/image/rootfs"
MOUNT_DIR="$IMAGE_DIR/mount"

test -d "$MODULE_ROOT/lib/modules/7.3.1"
mkdir -p "$MOUNT_DIR"
sudo mount -o loop "$IMAGE_DIR/bullseye.img" "$MOUNT_DIR"
trap 'sudo umount "$MOUNT_DIR"' EXIT
sudo mkdir -p "$MOUNT_DIR/lib/modules"
sudo cp -a "$MODULE_ROOT/lib/modules/." "$MOUNT_DIR/lib/modules/"
sudo depmod -b "$MOUNT_DIR" 7.3.1
sudo umount "$MOUNT_DIR"
trap - EXIT
chmod 600 "$IMAGE_DIR/bullseye.id_rsa"
```

先确认没有 guest 使用待修改镜像。当前默认镜像已安装完整模块集合与用户提供的 linux-firmware-20260410.tar.gz 全部内容，详见下方记录。新制作的镜像仍需按上面步骤安装模块及固件；本次未重新制作 Debian 系统。

运行时切换手动镜像，追加：

```bash
--image /home/eely/DevGen-main/new_devgen/run_qemu/image-manual/bullseye.img \
--ssh-key /home/eely/DevGen-main/new_devgen/run_qemu/image-manual/bullseye.id_rsa
```

现有已验证镜像无需重做。install_modules.sh 使用 debugfs 将 image/rootfs/lib/modules 和存在时的 image/rootfs/lib/firmware 安装进现有 ext4 镜像，不需要 Docker、sudo 或 loop 挂载。它保留固件符号链接，识别 guest 的 /lib → /usr/lib 布局；空间不足时扩展临时镜像，逐文件读回核对 SHA256、链接目标并执行 e2fsck，通过后才替换原镜像。重复的 Docker 制作入口和一键准备入口已清理，重新制镜像统一使用上述手动入口。

## 本机路径

运行代码按功能分为三个文件：

| 文件 | 职责 |
|---|---|
| run_qemu.py | CLI、输入配置、流程编排、旧返回码、保存结果 |
| qemu_build.py | 命令执行、进程清理、临时Meson注册及真实QEMU构建 |
| guest_probe.py | guest启动、SSH、驱动加载/probe、最终绑定和日志采集 |

保留的准备脚本只有build_linux.sh、install_modules.sh、prepare_image_manual.sh和共用paths.sh。没有测试脚本、重复构建入口或目录根部的历史运行日志。base.config和用户原始环境说明保留；image、out和构建缓存保留且忽略Git。

agent 的 Step4 使用 `--transient`：实际构建、启动和 probe 流程不变，退出前将必要日志片段嵌入 JSON，并清理临时日志；不向 out 重复发布。独立 CLI 默认仍保存 success/failure 目录。共同路径和超时参数由 add_probe_arguments 提供；Step4 使用 --pci-driver 校验预期绑定，具体入口和修复预算见上级 README。收到取消信号时恢复临时 Meson 注册并清理所启动的 VM。

| 内容 | 路径 |
|---|---|
| Linux源码 | /home/eely/linux-7.3/linux-7.3.1 |
| 初始配置 | 本目录base.config，经olddefconfig从7.3.0适配7.3.1 |
| bzImage | 本目录.linux-build/arch/x86/boot/bzImage |
| 暂存模块 | 本目录image/rootfs/lib/modules/7.3.1 |
| 暂存固件 | 本目录image/rootfs/lib/firmware |
| QEMU源码 | /home/eely/DevGen-main/qemu-8.2.10 |
| QEMU构建 | /home/eely/DevGen-main/new_devgen/.qemu-build |
| 现有磁盘与密钥 | 本目录image/bullseye.img、image/bullseye.id_rsa |
| 结果 | 本目录out/<QOM类型>/success或failure |

已完成完整 bzImage 和 2732 个模块，base.config 原有 2663 个 =m 选项全部保留。Linux 7.3.1 的 Loongson PCI I2S Kconfig 未选择所需 generic DMAengine PCM，首次 modpost 出现未定义符号；构建脚本额外启用 CONFIG_SND_SOC_LOONGSON_I2S_PLATFORM=m，由它选择 PCM 支持，保留全部原模块且未修改 base.config 或 Linux 源码。需要补编时：

```bash
MODULE_TARGETS=drivers/watchdog/wdt_pci.ko \
  bash new_devgen/run_qemu/build_linux.sh
bash new_devgen/run_qemu/install_modules.sh
# 全部模块：不设置MODULE_TARGETS运行build_linux.sh。
```

默认 image/bullseye.img 已写入全部 2732 个模块及 depmod 索引，并安装用户提供的 /home/eely/DevGen-main/linux-firmware-20260410.tar.gz 全部 4599 个文件；通过包内 copy-firmware.sh 额外生成 WHENCE 声明的 1967 个固件别名链接，无断链。完整原包内容包含许可证及辅助文件，原 tar.gz 保留。镜像仍为 4 GiB，空间足够，没有扩容。

写入时在临时镜像中操作，7344 个模块/固件/索引文件逐一读回核对 SHA256，1967 个链接逐一核对目标，并通过 e2fsck。真实 KVM snapshot guest 已启动并确认 uname -r=7.3.1、2732 个模块、4599 个固件文件和1967 个链接；aic94xx、amdxdna、rtw88_8822be 的 modinfo/vermagic 与 modprobe --show-depends 均可用。这是模块及固件安装验证，不表示虚拟设备 probe 或全部功能通过。

包内没有 aic94xx-seq.fw，因此该固件仍缺失，需要另行提供。rtw88/rtw8822b_fw.bin 以及 amdnpu/1502_00/npu.sbin、npu_7.sbin 已可访问；amdxdna 的虚拟化检测和 IOMMU 环境要求仍需另行处理，不能由安装模块/固件解决。

## 与旧流程的对应

| 步骤 | 旧DevGen_Core | 当前run_qemu.py |
|---|---|---|
| 加入设备C | hw/fake_pci及Meson条目 | 临时hw/misc及Meson条目，退出恢复 |
| 真实构建 | 删除build重建，运行构建脚本 | .qemu-build增量编译链接 |
| -device help | 没有 | 已移除 |
| 启动 | run.sh，保存vm.log | 参数启动，保存vm.log |
| 等待 | syzkaller login后SSH | 相同登录标记后SSH |
| 初始绑定 | lspci -k -s 00:04.0的Kernel driver in use | 相同，显式指定驱动名时要求匹配 |
| 未绑定 | dmesg -C、modprobe、卸载、再加载、drivers_probe | 相同顺序，逐命令记录返回码 |
| 最终验证 | 旧实现未刷新第一次绑定结果 | 刷新最终lspci，返回实际绑定结果 |
| 额外同步bind | 没有 | 已移除 |
| 日志取回 | 9p共享目录 | SSH直接取回，文件名沿用旧流程 |
| 关机 | init 0 | init 0，再清理本次进程 |

未复制旧实现的两个误报：&&中断导致后面的错误日志丢失，以及异常返回False被当成0。当前逐命令记录，独立采集dmesg；异常按失败返回。启动时用udevadm settle等待自动模块加载完成，不进行额外设备功能测试。

## 返回值

modify_compile_run(args)返回旧接口同类型tuple[int, bool]，args为本模块parser解析的配置；run_probe(args)返回详细字典，其中result_code和is_have_kernel_in_use对应此元组。

| 元组 | 含义 |
|---|---|
| (0, true) | 构建、启动、远程命令完成，最终已绑定 |
| (0, false) | 运行检查完成，但未绑定，供后续probe修复 |
| (1, false) | QEMU启动失败、提前退出，或登录/SSH就绪超时 |
| (2, false) | 构建失败，或远程命令、日志采集、关机命令失败/超时 |

与旧execute_ssh_commands_and_get_files一样，远程命令错误也用2；不能只凭2判断为编译错误，具体看stage、failure_category及原始命令结果。配置/锁忙错误打印原因并返回2。

CLI退出码同样为0/1/2；未绑定仍为0，调用者必须同时读取绑定布尔值。build-only仅构建，返回0不表示probe通过。prepare只读不落盘。

## 完整运行

从项目根目录执行；现有内核和磁盘可直接使用：

```bash
python3 -B new_devgen/run_qemu/run_qemu.py \
  --code result/GPT-5.1/wdt_pci_pci.c \
  --pci-driver wdt_pci --accel kvm
```

实际经过未绑定、重载和probe分支：

```bash
python3 -B new_devgen/run_qemu/run_qemu.py \
  --code result/GPT-5.1/wdt_pci_pci.c --pci-driver wdt_pci --accel kvm \
  --append 'console=ttyS0 root=/dev/sda rw earlyprintk=serial net.ifnames=0 panic=-1 modprobe.blacklist=wdt_pci'
```

默认TCG；本机KVM可用。SSH仅监听127.0.0.1:10021；目标PCI槽00:04.0，管理网卡00:03.0；镜像snapshot运行。主流程只有真实构建、启动、probe与最终绑定验证，不再保留额外离线测试文件。

## 记录内容

| 文件 | 内容 |
|---|---|
| run.json / failure.json | result_code、绑定布尔值、失败阶段/原因、命令状态、代码/内核/二进制哈希和耗时 |
| build.log / build_fail.txt | 构建输出；失败时另存build_fail.txt |
| vm.log | QEMU输出和guest串口 |
| qemu.log | unimp、guest_errors日志，内容取决于模型 |
| ssh_boot.txt / ssh_failed.txt | SSH就绪或失败信息 |
| udev_settle.txt | 自动模块加载等待结果 |
| load_before.txt / load.txt | 初始与最终lspci |
| probe_commands.txt | 未绑定分支的各命令返回码和输出 |
| dmesg_before.txt | 未绑定时清空dmesg前的启动日志 |
| err_msg.txt | 最终dmesg，成功失败均采集 |
| dev.txt | /dev树 |
| shutdown.txt | init 0的输出与连接结果 |

每设备只保留最近成功和失败；失败保留旧成功，build-only另存。退出只清理本次VM，恢复Meson及临时候选。probe通过不表示watchdog超时、喂狗、中断或完整功能通过。base.config启用OF等内核自测，启动日志包含相关WARNING，不把它们直接当作目标设备故障。

## Python职责与目录

```text
run_qemu/
  run_qemu.py              # 参数、预检、主流程、结果码和结果保存
  qemu_build.py            # 子进程、构建、临时Meson注册及恢复
  guest_probe.py           # guest启动、SSH、驱动probe、绑定与日志采集
  build_linux.sh          # 构建内核/指定模块
  install_modules.sh      # 将暂存模块及固件写入现有镜像，不依赖Docker
  prepare_image_manual.sh # 可选：宿主机手动重做镜像
  paths.sh                # 准备脚本共用路径
  base.config             # 用户提供的内核配置
  DevGen工具环境.md        # 用户提供的原说明，保留
  README.md
  .linux-build/           # 必要构建缓存，git忽略
  image/                  # 运行磁盘、密钥及暂存模块，git忽略
  out/                    # 当前设备运行资料，git忽略
```

没有额外测试文件、重复prepare入口、Docker制镜像脚本、顶层实验日志和单独的build_qemu.sh。真实QEMU构建由run_qemu.py调度qemu_build.py完成。支持原python路径直接执行，也可作为包导入供后续agent使用。

## 验证状态

GPT-5.1的wdt_pci、pcwd_pci、hpilo、phantom、8139too、ie31200_edac六个原始模型已在Linux 7.3.1 guest中完成probe并绑定预期驱动，未验证完整功能。本批运行结果及日志已按用户要求删除，不再提供现存日志路径。后续运行会自动创建out目录。
