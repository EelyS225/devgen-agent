#!/usr/bin/env bash
# Build Linux from the supplied base.config without modifying the source tree.
set -euo pipefail
source "$(dirname "$0")/paths.sh"
mkdir -p "$LINUX_BUILD" "$IMAGE_DIR/rootfs"
if [[ ! -f "$LINUX_BUILD/.config" ]]; then
    cp "$RUN_DIR/base.config" "$LINUX_BUILD/.config"
fi
# Linux 7.3.1's PCI Loongson I2S Kconfig omits the generic PCM dependency.
# Keep every supplied module enabled and select the platform sibling to retain
# the SND_SOC_GENERIC_DMAENGINE_PCM/SND_DMAENGINE_PCM support from base.config.
if grep -q '^CONFIG_SND_SOC_LOONGSON_I2S_PCI=[my]$' "$LINUX_BUILD/.config" &&
   ! grep -q '^CONFIG_SND_SOC_LOONGSON_I2S_PLATFORM=[my]$' "$LINUX_BUILD/.config"; then
    "$LINUX_SOURCE/scripts/config" --file "$LINUX_BUILD/.config" --module SND_SOC_LOONGSON_I2S_PLATFORM
fi
make -C "$LINUX_SOURCE" O="$LINUX_BUILD" ARCH=x86_64 CC=gcc AR=ar LD=ld OBJCOPY=objcopy olddefconfig
if [[ -z ${MODULE_TARGETS:-} ]]; then
    make -C "$LINUX_SOURCE" O="$LINUX_BUILD" ARCH=x86_64 CC=gcc AR=ar LD=ld OBJCOPY=objcopy -j"$JOBS" bzImage modules
    make -C "$LINUX_SOURCE" O="$LINUX_BUILD" ARCH=x86_64 INSTALL_MOD_STRIP=1 INSTALL_MOD_PATH="$IMAGE_DIR/rootfs" modules_install
else
    # Build scope only: keep the complete base configuration unchanged.
    read -r -a targets <<< "$MODULE_TARGETS"
    for target in "${targets[@]}"; do
        [[ "$target" == *.ko && "$target" != /* && "$target" != *..* ]] || exit 1
    done
    make -C "$LINUX_SOURCE" O="$LINUX_BUILD" ARCH=x86_64 CC=gcc AR=ar LD=ld OBJCOPY=objcopy -j"$JOBS" bzImage
    make -C "$LINUX_SOURCE" O="$LINUX_BUILD" ARCH=x86_64 CC=gcc AR=ar LD=ld OBJCOPY=objcopy -j"$JOBS" "${targets[@]}"
    release=$(make -s -C "$LINUX_SOURCE" O="$LINUX_BUILD" ARCH=x86_64 kernelrelease)
    dest="$IMAGE_DIR/rootfs/lib/modules/$release"
    mkdir -p "$dest"
    for target in "${targets[@]}"; do
        install -D "$LINUX_BUILD/$target" "$dest/kernel/$target"
        strip --strip-debug "$dest/kernel/$target"
    done
    cp "$LINUX_BUILD/modules.builtin" "$LINUX_BUILD/modules.builtin.modinfo" "$dest/"
    # Keep previously installed modules in the order index when adding a new target.
    (cd "$dest" && find kernel -type f -name '*.ko' | sort) > "$dest/modules.order"
    depmod -b "$IMAGE_DIR/rootfs" "$release"
fi
printf 'Kernel: %s\nModules: %s\n' "$LINUX_BUILD/arch/x86/boot/bzImage" "$IMAGE_DIR/rootfs/lib/modules"
