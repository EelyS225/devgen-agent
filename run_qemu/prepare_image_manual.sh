#!/usr/bin/env bash
# Execute the syzkaller rootfs and loop-mount recipe on the host with interactive sudo.
set -euo pipefail
source "$(dirname "$0")/paths.sh"
mkdir -p "$IMAGE_DIR"
cd "$IMAGE_DIR"
if [[ -e bullseye || -e bullseye.img || -e bullseye.id_rsa ]]; then
    echo 'Existing rootfs/image/key found. Choose a new IMAGE_DIR to avoid replacing them.' >&2
    exit 1
fi
curl --fail --location --retry 2 --output create-image.sh \
    https://raw.githubusercontent.com/google/syzkaller/master/tools/create-image.sh
# Explicitly select the same probe packages used by the working local image.
python3 - <<'PY'
from pathlib import Path
import re
source = Path('create-image.sh').read_text()
source, count = re.subn(r'^PREINSTALL_PKGS=.*$',
    'PREINSTALL_PKGS=openssh-server,ca-certificates,kmod,pciutils,tree,udev,systemd-sysv,ifupdown,isc-dhcp-client,iproute2,procps',
    source, count=1, flags=re.M)
if count != 1:
    raise SystemExit('Upstream script changed; review PREINSTALL_PKGS before running')
source = source.replace('debootstrap $DEBOOTSTRAP_PARAMS || RET=$?',
                        'debootstrap $DEBOOTSTRAP_PARAMS https://deb.debian.org/debian/ || RET=$?')
Path('create-image-host.sh').write_text(source)
PY
bash create-image-host.sh -a x86_64 -d bullseye -s 4096
chmod 600 bullseye.id_rsa
echo "Image and key created under $IMAGE_DIR. Install the matching kernel modules next."
