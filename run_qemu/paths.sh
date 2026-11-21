#!/usr/bin/env bash
# Shared local paths; environment overrides are supported for other checkouts.
RUN_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
PROJECT_DIR=$(cd "$RUN_DIR/../.." && pwd)
LINUX_SOURCE=${LINUX_SOURCE:-/home/eely/linux-7.3/linux-7.3.1}
LINUX_BUILD=${LINUX_BUILD:-$RUN_DIR/.linux-build}
QEMU_SOURCE=${QEMU_SOURCE:-$PROJECT_DIR/qemu-8.2.10}
QEMU_BUILD=${QEMU_BUILD:-$PROJECT_DIR/new_devgen/.qemu-build}
IMAGE_DIR=${IMAGE_DIR:-$RUN_DIR/image}
JOBS=${JOBS:-8}
