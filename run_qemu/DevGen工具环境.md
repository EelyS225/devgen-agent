# 目录结构
```text
.
├── image
│   ├── bullseye
│   ├── bullseye.id_rsa
│   ├── bullseye.id_rsa.pub
│   ├── bullseye.img
│   ├── create-image.sh
│   ├── nohup.out
│   ├── run.sh
│   ├── start_qemu_smtcfb_pci.sh
│   └── start_qemu_smtcfb.sh
├── image1
│   ├── bullseye
│   ├── bullseye.id_rsa
│   ├── bullseye.id_rsa.pub
│   ├── bullseye.img
│   ├── create-image.sh
│   └── run.sh
├── src
│   ├── linux
│   ├── linux-6.18
│   ├── linux-6.18-defconfig
│   ├── linux-6.18-defconfig-1
│   ├── linux-6.18.zip
│   ├── mount
│   ├── out
│   ├── qemu-stable-8.2
│   └── qemu-stable-8.2.zip
├── test
│   ├── linux-6.18
│   └── linux-6.18.zip
└── test.py
```
# 编译内核
> 最终结果，获得bzImage
1. 下载内核源码（以7.0为例）
   - 创建目录`~/qemu_8.2_linux_7.0/src/`
   - 进入目录`~/qemu_8.2_linux_7.0/src/`，把内核源码下载到`~/qemu_8.2_linux_7.0/src/`。命令`wget https://mirrors.tuna.tsinghua.edu.cn/kernel/v7.x/linux-7.0.tar.gz`
   - 在目录`~/qemu_8.2_linux_7.0/src/`下解压下载的内核压缩包。命令`tar -xzvf `
2. 安装必要的工具依赖
    ```bash
    sudo apt install bc binutils bison dwarves flex gcc git gnupg2 gzip libelf-dev libncurses5-dev libssl-dev make openssl pahole perl-base rsync tar xz-utils
    ```
3. 开始编译内核
    - 创建目录`~/qemu_8.2_linux_7.0/src/linux-7.0-defconfig/`
    - 在目录`/qemu_8.2_linux_7.0/src/linux-7.0-defconfig/`下添加`.config`文件
    - 在源码目录下执行（linxu内核解压后的文件夹下面，`/home/lwj/qemu_8.2_linux_7.0/src/linux-7.0/`），O为指定的存放编译结果的目录（需要自己创建。`/home/lwj/qemu_8.2_linux_7.0/src/linux-7.0-defconfig/`目录下面）
    ```sh
    make ARCH=x86_64 O=/home/lwj/qemu_8.2_linux_7.0/src/linux-7.0-defconfig/ CC=gcc AR=ar LD=ld OBJCOPY=objcopy olddefconfig
    make ARCH=x86_64 O=/home/lwj/qemu_8.2_linux_7.0/src/linux-7.0-defconfig/ CC=gcc AR=ar LD=ld OBJCOPY=objcopy -j$(nproc)
    ```
4. 最终结果
   `/home/lwj/qemu_8.2_linux_6.18/src/linux-6.18-defconfig/arch/x86_64/boot/bzImage`
# 制作磁盘镜像
- 安装debootstrap，`sudo apt install debootstrap`
- 在`~/qemu_8.2_linux_7.0/image`目录中下载create-image.sh，`wget https://raw.githubusercontent.com/google/syzkaller/master/tools/create-image.sh -O create-image.sh`
- 运行`create-image.sh`前，运行下面的命令
    ```sh
    sudo apt update
    sudo apt install --reinstall debian-archive-keyring
    chmod +x create-image.sh
    ```
- 在`~/qemu_8.2_linux_7.0/image`目录中，运行`create-image.sh`获得ext4格式的磁盘镜像
`create-image.sh`内容
```sh
#!/usr/bin/env bash
# Copyright 2016 syzkaller project authors. All rights reserved.
# Use of this source code is governed by Apache 2 LICENSE that can be found in the LICENSE file.

# create-image.sh creates a minimal Debian Linux image suitable for syzkaller.

set -eux

# Create a minimal Debian distribution in a directory.
PREINSTALL_PKGS=openssh-server,curl,tar,gcc,libc6-dev,time,strace,sudo,less,psmisc,selinux-utils,policycoreutils,checkpolicy,selinux-policy-default,firmware-atheros,debian-ports-archive-keyring

# If ADD_PACKAGE is not defined as an external environment variable, use our default packages
if [ -z ${ADD_PACKAGE+x} ]; then
    ADD_PACKAGE="make,sysbench,git,vim,tmux,usbutils,tcpdump,pciutils,tree"
fi

# Variables affected by options
ARCH=$(uname -m)
RELEASE=bullseye
FEATURE=minimal
SEEK=8191
PERF=false

# Display help function
display_help() {
    echo "Usage: $0 [option...] " >&2
    echo
    echo "   -a, --arch                 Set architecture"
    echo "   -d, --distribution         Set on which debian distribution to create"
    echo "   -f, --feature              Check what packages to install in the image, options are minimal, full"
    echo "   -s, --seek                 Image size (MB), default 2048 (2G)"
    echo "   -h, --help                 Display help message"
    echo "   -p, --add-perf             Add perf support with this option enabled. Please set envrionment variable \$KERNEL at first"
    echo
}

while true; do
    if [ $# -eq 0 ];then
	echo $#
	break
    fi
    case "$1" in
        -h | --help)
            display_help
            exit 0
            ;;
        -a | --arch)
	    ARCH=$2
            shift 2
            ;;
        -d | --distribution)
	    RELEASE=$2
            shift 2
            ;;
        -f | --feature)
	    FEATURE=$2
            shift 2
            ;;
        -s | --seek)
	    SEEK=$(($2 - 1))
            shift 2
            ;;
        -p | --add-perf)
	    PERF=true
            shift 1
            ;;
        -*)
            echo "Error: Unknown option: $1" >&2
            exit 1
            ;;
        *)  # No more options
            break
            ;;
    esac
done

# Handle cases where qemu and Debian use different arch names
case "$ARCH" in
    ppc64le)
        DEBARCH=ppc64el
        ;;
    aarch64)
        DEBARCH=arm64
        ;;
    arm)
        DEBARCH=armel
        ;;
    x86_64)
        DEBARCH=amd64
        ;;
    *)
        DEBARCH=$ARCH
        ;;
esac

# Foreign architecture

FOREIGN=false
if [ $ARCH != $(uname -m) ]; then
    # i386 on an x86_64 host is exempted, as we can run i386 binaries natively
    if [ $ARCH != "i386" -o $(uname -m) != "x86_64" ]; then
        FOREIGN=true
    fi
fi

if [ $FOREIGN = "true" ]; then
    # Check for according qemu static binary
    if ! which qemu-$ARCH-static; then
        echo "Please install qemu static binary for architecture $ARCH (package 'qemu-user-static' on Debian/Ubuntu/Fedora)"
        exit 1
    fi
    # Check for according binfmt entry
    if [ ! -r /proc/sys/fs/binfmt_misc/qemu-$ARCH ]; then
        echo "binfmt entry /proc/sys/fs/binfmt_misc/qemu-$ARCH does not exist"
        exit 1
    fi
fi

# Double check KERNEL when PERF is enabled
if [ $PERF = "true" ] && [ -z ${KERNEL+x} ]; then
    echo "Please set KERNEL environment variable when PERF is enabled"
    exit 1
fi

# If full feature is chosen, install more packages
if [ $FEATURE = "full" ]; then
    PREINSTALL_PKGS=$PREINSTALL_PKGS","$ADD_PACKAGE
fi

DIR=$RELEASE
sudo rm -rf $DIR
sudo mkdir -p $DIR
sudo chmod 0755 $DIR

# --- 修改后的代码 ---
# 1. debootstrap stage

# 定义国内镜像源，避免下载失败导致触发错误的回退逻辑
MIRROR="https://mirrors.tuna.tsinghua.edu.cn/debian/"

# 统一使用标准的 debian-archive-keyring.gpg
KEYRING="--keyring /usr/share/keyrings/debian-archive-keyring.gpg"

DEBOOTSTRAP_PARAMS="$KEYRING --arch=$DEBARCH --include=$PREINSTALL_PKGS --components=main,contrib,non-free,non-free-firmware $RELEASE $DIR"

if [ $FOREIGN = "true" ]; then
    DEBOOTSTRAP_PARAMS="--foreign $DEBOOTSTRAP_PARAMS"
fi

# riscv64 的特殊处理
if [ $DEBARCH == "riscv64" ]; then
    DEBOOTSTRAP_PARAMS="--keyring /usr/share/keyrings/debian-ports-archive-keyring.gpg --exclude firmware-atheros $DEBOOTSTRAP_PARAMS http://deb.debian.org/debian-ports"
    MIRROR="" # riscv64 使用参数中指定的 ports 源
fi

# 执行 debootstrap，显式指定 MIRROR
sudo --preserve-env=http_proxy,https_proxy,ftp_proxy,no_proxy debootstrap $DEBOOTSTRAP_PARAMS $MIRROR

# 2. debootstrap stage: only necessary if target != host architecture

if [ $FOREIGN = "true" ]; then
    sudo cp $(which qemu-$ARCH-static) $DIR/$(which qemu-$ARCH-static)
    sudo chroot $DIR /bin/bash -c "/debootstrap/debootstrap --second-stage"
fi

# Set some defaults and enable promtless ssh to the machine for root.
sudo sed -i '/^root/ { s/:x:/::/ }' $DIR/etc/passwd
echo 'T0:23:respawn:/sbin/getty -L ttyS0 115200 vt100' | sudo tee -a $DIR/etc/inittab
printf '\nauto eth0\niface eth0 inet dhcp\n' | sudo tee -a $DIR/etc/network/interfaces
echo '/dev/root / ext4 defaults 0 0' | sudo tee -a $DIR/etc/fstab
echo 'debugfs /sys/kernel/debug debugfs defaults 0 0' | sudo tee -a $DIR/etc/fstab
echo 'securityfs /sys/kernel/security securityfs defaults 0 0' | sudo tee -a $DIR/etc/fstab
echo 'configfs /sys/kernel/config/ configfs defaults 0 0' | sudo tee -a $DIR/etc/fstab
echo 'binfmt_misc /proc/sys/fs/binfmt_misc binfmt_misc defaults 0 0' | sudo tee -a $DIR/etc/fstab
echo -en "127.0.0.1\tlocalhost\n" | sudo tee $DIR/etc/hosts
echo "nameserver 8.8.8.8" | sudo tee -a $DIR/etc/resolv.conf
echo "syzkaller" | sudo tee $DIR/etc/hostname
ssh-keygen -f $RELEASE.id_rsa -t rsa -N ''
sudo mkdir -p $DIR/root/.ssh/
cat $RELEASE.id_rsa.pub | sudo tee $DIR/root/.ssh/authorized_keys

# Add perf support
if [ $PERF = "true" ]; then
    cp -r $KERNEL $DIR/tmp/
    BASENAME=$(basename $KERNEL)
    sudo chroot $DIR /bin/bash -c "apt-get update; apt-get install -y flex bison python-dev libelf-dev libunwind8-dev libaudit-dev libslang2-dev libperl-dev binutils-dev liblzma-dev libnuma-dev"
    sudo chroot $DIR /bin/bash -c "apt-get install -y make pkg-config systemtap-sdt-dev libssl-dev libdw-dev libpfm4-dev libtraceevent-dev"
    sudo chroot $DIR /bin/bash -c "apt-get install -y python3-setuptools python3-nitime"
    sudo chroot $DIR /bin/bash -c "cd /tmp/$BASENAME/tools/perf/; make"
    sudo chroot $DIR /bin/bash -c "cp /tmp/$BASENAME/tools/perf/perf /usr/bin/"
    rm -r $DIR/tmp/$BASENAME
fi

# Add udev rules for custom drivers.
# Create a /dev/vim2m symlink for the device managed by the vim2m driver
echo 'ATTR{name}=="vim2m", SYMLINK+="vim2m"' | sudo tee -a $DIR/etc/udev/rules.d/50-udev-default.rules

# Build a disk image
dd if=/dev/zero of=$RELEASE.img bs=32M seek=$SEEK count=1
sudo mkfs.ext4 -F $RELEASE.img
sudo mkdir -p /mnt/$DIR
sudo mount -o loop $RELEASE.img /mnt/$DIR
sudo cp -a $DIR/. /mnt/$DIR/.
sudo umount /mnt/$DIR

```
# 安装内核模块，固件写入磁盘镜像
- 创建`out`目录（`~/qemu_8.2_linux_7.0/src/out`）,之后在该目录下创建`share`、`shares`和`rootfs`
- 安装模块，在源码目录下执行（linxu内核解压后的文件夹下面，`/home/lwj/qemu_8.2_linux_7.0/src/linux-7.0/`）执行。
    ```sh
    sudo make ARCH=x86_64 O=/home/lwj/qemu_8.2_linux_7.0/src/linux-7.0-defconfig modules_install INSTALL_MOD_PATH=/home/lwj/qemu_8.2_linux_7.0/src/out/rootfs
    ```
- 切换到`out`目录(`/home/lwj/qemu_8.2_linux_7.0/src/out`)下面，执行下面的命令
    ```sh
    sudo mount -o loop /home/lwj/qemu_8.2_linux_7.0/image/bullseye.img ./mount/
    sudo cp -a /home/lwj/qemu_8.2_linux_7.0/src/out/rootfs/lib/modules ./mount/lib
    sudo umount ./mount/
    ```
- 按顺序执行上面的命令后，模块正常安装。
- 写入固件
  - 挂载磁盘。执行`sudo mount -o loop /home/lwj/qemu_8.2_linux_7.0/image/bullseye.img ./mount/`
  - 把固件文件解压并放入`./mount/lib/firmware`
  - 命令
  ```sh
    sudo cp -a 本机保存固件地址/. ./mount/lib/firmware
    sudo umount ./mount/
  ```
# 下载、修改并编译QEMU
1. 在`/home/lwj/qemu_8.2_linux_7.0/src/`解压`qemu-stable-8.2.zip`
2. 在`qemu`目录下创建`build`目录。
3. 安装python库，`sudo apt install python3-venv`
4. 安装依赖，`sudo apt install ninja-build sphinx-common python3-sphinx pkg-config libglib2.0-dev`
5. 在`build`目录执行，下面的编译命令
```sh
../configure     --target-list=x86_64-softmmu     --enable-debug     --enable-virtfs     --enable-kvm     --enable-slirp     --disable-werror && make -j$(nproc)
```

# 启动QEMU，安装pciutils和tree，验证需要的内容是否存在
1. 把`run.sh`保存在`~/qemu_8.2_linux_7.0/image`，并`chmod +x run.sh`
2. 执行`./run.sh`
3. 通过`ssh`连接`qemu`，`ssh -i /home/lwj/qemu_8.2_linux_7.0/image/bullseye.id_rsa root@127.0.0.1 -p 10021`
4. 安装`pciutils`和`tree`，先关闭`run.sh`中的`-snapshot \`，这个参数表示启动虚拟机后进行的操作不写入磁盘镜像，每次启动qemu使用的都是全新的磁盘镜像（不受之前启动qemu进行的操作影响）。启动qemu后，执行`sudo apt install pciutils tree`
5. 在`qemu`中创建`fake_pci`目录(`/home/lwj/qemu_8.2_linux_7.0/src/qemu-stable-8.2/hw/fake_pci`)，并添加`Kconfig`和`meson.build`两个文件。并修改父目录的`Kconfig`和`meson.build`。在父目录的`Kconfig`中添加`source fake_pci/Kconfig`，在父目录的`meson.build`中添加`subdir('fake_pci')`
6.
# 创建data目录，配置好静态分析内容
- 创建`~/data`目录
- 在`~/data`目录下，创建`driver_info`、`device_code`、`logs`、`qemu_config`、`step4_examples`
- `driver_info`目录保存静态分析内容，该目录下包含`json`和`jsonl`两个文件夹。`json`目录下包括`detail`目录，`detail`是每个驱动的原始静态分析内容。`json`目录下是经过处理后的每个驱动的静态分析内容（去除了一些不必要的内容）

# 按需创建需要的其他目录

# 从gitee下载VDM源码，修改好配置文件开始运行
- 安装uv环境
- 使用`load_db.py`加载数据库


# 配置 sudo 免密码（最安全、最规范）
工具需要执行bash命令，有些命令需要root权限，这里把权限放开，所有用户拥有最高权限
### 步骤：
1. 以 root 或具有 sudo 权限的用户运行：
   ```bash
   sudo visudo
   ```

2. 在文件末尾添加一行（假设你的用户名是 `your_user`，要执行的命令是 `/bin/kill`）：
   ```text
   your_user ALL=(ALL) NOPASSWD: /bin/kill
   ```
   或者更宽松（不推荐）：
   ```text
   your_user ALL=(ALL) NOPASSWD: ALL
   ```

3. 保存退出。

# vdm工具运行
工具使用`python`编写，库管理使用`uv`，安装`uv`后执行`run`命令自动安装依赖(https://uv.doczh.com/getting-started/installation/)。
1. 配置`config/default.yaml`
2. 运行`load_db.py`加载数据库
3. 在`main.py`中指定`DEFAULT_DRIVERS`
4. 运行主程序，命令`uv run src/vdm/main.py`
