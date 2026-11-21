#!/usr/bin/env bash
# Install staged modules into the existing ext4 image without sudo, Docker or loop mounts.
set -euo pipefail
source "$(dirname "$0")/paths.sh"
test -d "$IMAGE_DIR/rootfs/lib/modules"
test -f "$IMAGE_DIR/bullseye.img"
if fuser "$IMAGE_DIR/bullseye.img" >/dev/null 2>&1; then
    echo 'Stop the guest before updating its image.' >&2
    exit 1
fi
work_dir=$(mktemp -d "$IMAGE_DIR/.modules-XXXXXX")
trap 'rm -rf "$work_dir"' EXIT
cp --sparse=always --reflink=auto "$IMAGE_DIR/bullseye.img" "$work_dir/disk.img"
python3 - "$IMAGE_DIR/rootfs" "$work_dir" <<'PY'
from pathlib import Path
import subprocess
import sys
root, work = map(Path, sys.argv[1:])
files = sorted((root / 'lib/modules').rglob('*'))
commands = ['mkdir /lib', 'mkdir /lib/modules']
expected = []
for src in files:
    dst = '/' + str(src.relative_to(root))
    if src.is_dir():
        commands.append(f'mkdir "{dst}"')
    elif src.is_file() and not src.is_symlink():
        commands.extend([f'rm "{dst}"', f'write "{src}" "{dst}"'])
        expected.append((dst, src.stat().st_size))
(work / 'commands').write_text('\n'.join(commands) + '\n')
subprocess.run(['debugfs', '-w', '-f', str(work / 'commands'), str(work / 'disk.img')], check=True)
# debugfs may return zero for a failed command; inspect every written file's size.
for dst, size in expected:
    proc = subprocess.run(['debugfs', '-R', f'stat "{dst}"', str(work / 'disk.img')],
                          capture_output=True, text=True, check=True)
    import re
    match = re.search(r'\bSize:\s*(\d+)', proc.stdout)
    if not match or int(match[1]) != size:
        raise SystemExit(f'Module installation verification failed: {dst}')
print(f'Installed {len(expected)} module files and indexes')
PY
mv "$work_dir/disk.img" "$IMAGE_DIR/bullseye.img"
