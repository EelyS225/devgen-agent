#!/usr/bin/env bash
# Install all staged modules and firmware into the ext4 image without root or loop mounts.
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
import hashlib
import os
import re
import subprocess
import sys
root, work = map(Path, sys.argv[1:])
image = work / 'disk.img'
lib_stat = subprocess.run(['debugfs', '-R', 'stat /lib', str(image)],
                          capture_output=True, text=True, check=True).stdout
lib_link = re.search(r'Fast link dest: "([^"]+)"', lib_stat)
guest_lib = '/' + lib_link[1].lstrip('/') if lib_link else '/lib'

def guest_path(src):
    """Resolve the guest /lib usrmerge link before creating previously absent trees."""
    return guest_lib + '/' + str(src.relative_to(root / 'lib'))

trees = [root / 'lib/modules']
if (root / 'lib/firmware').is_dir():
    trees.append(root / 'lib/firmware')
# Keep module build/source links on the host; firmware aliases must reach the guest.
files = [src for tree in trees for src in [tree, *sorted(tree.rglob('*'))]
         if not (src.is_symlink() and src.name in ('build', 'source') and tree.name == 'modules')]
needed = sum(((src.stat().st_size + 4095) // 4096) * 4096
             for src in files if src.is_file() and not src.is_symlink())
# Reinstalling the same assets must not grow the image on every invocation.
previous = work / 'previous'
previous.mkdir()
with (work / 'previous.log').open('w') as log:
    for tree in trees:
        subprocess.run(['debugfs', '-R', f'rdump {guest_path(tree)} {previous}', str(image)],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
reclaimed = 0
for tree in trees:
    for src in [tree, *tree.rglob('*')]:
        old = previous / tree.name / src.relative_to(tree)
        if src.is_file() and not src.is_symlink() and old.is_file() and not old.is_symlink():
            reclaimed += ((old.stat().st_size + 4095) // 4096) * 4096
stats = subprocess.run(['dumpe2fs', '-h', str(image)], capture_output=True, text=True, check=True).stdout
block_size = int(re.search(r'^Block size:\s*(\d+)', stats, re.M)[1])
free = int(re.search(r'^Free blocks:\s*(\d+)', stats, re.M)[1]) * block_size
headroom = 512 * 1024 * 1024
if free + reclaimed < needed + headroom:
    gib = 1024 ** 3
    size = ((image.stat().st_size + needed + headroom - free - reclaimed + gib - 1) // gib) * gib
    subprocess.run(['e2fsck', '-f', '-p', str(image)], check=True)
    with image.open('r+b') as stream:
        stream.truncate(size)
    subprocess.run(['resize2fs', str(image)], check=True)
    print(f'Expanded image to {size // gib} GiB to fit all modules and firmware', flush=True)
commands = [] if 'Inode:' in lib_stat else [f'mkdir "{guest_lib}"']
for src in files:
    dst = guest_path(src)
    tree = next(tree for tree in trees if src == tree or tree in src.parents)
    old = previous / tree.name / src.relative_to(tree)
    if src.is_symlink():
        target = os.readlink(src)
        commands.extend([f'rm "{dst}"', f'symlink "{dst}" "{target}"'])
    elif src.is_dir():
        if not old.is_dir():
            commands.append(f'mkdir "{dst}"')
    elif src.is_file():
        commands.extend([f'rm "{dst}"', f'write "{src}" "{dst}"'])
    else:
        raise SystemExit(f'Unsupported guest asset: {src}')
    commands.extend([f'set_inode_field "{dst}" uid 0', f'set_inode_field "{dst}" gid 0'])
(work / 'commands').write_text('\n'.join(commands) + '\n')
with (work / 'debugfs.log').open('w') as log:
    subprocess.run(['debugfs', '-w', '-f', str(work / 'commands'), str(image)],
                   stdout=log, stderr=subprocess.STDOUT, check=True)
# debugfs can report success even when writes fail. Read every installed tree
# back and compare SHA256 and symlink targets before replacing the live image.
verify = work / 'verify'
verify.mkdir()

def sha256(path):
    """Hash firmware/module files in chunks without loading large blobs in memory."""
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.digest()

with (work / 'verify.log').open('w') as log:
    for tree in trees:
        subprocess.run(['debugfs', '-R', f'rdump {guest_path(tree)} {verify}', str(image)],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
checked = links = 0
for src in files:
    tree = next(tree for tree in trees if src == tree or tree in src.parents)
    copied = verify / tree.name / src.relative_to(tree)
    if src.is_symlink():
        if not copied.is_symlink() or os.readlink(src) != os.readlink(copied):
            raise SystemExit(f'Symlink verification failed: {src.relative_to(root)}')
        links += 1
    elif src.is_dir():
        if not copied.is_dir():
            raise SystemExit(f'Directory verification failed: {src.relative_to(root)}')
    elif not copied.is_file() or sha256(src) != sha256(copied):
        raise SystemExit(f'Content verification failed: {src.relative_to(root)}')
    else:
        checked += 1
subprocess.run(['e2fsck', '-f', '-n', str(image)], check=True)
print(f'Verified {checked} module/firmware files by SHA256 and {links} symlink targets', flush=True)
PY
mv "$work_dir/disk.img" "$IMAGE_DIR/bullseye.img"
