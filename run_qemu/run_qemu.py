#!/usr/bin/env python3
"""Run one real QEMU build, guest boot, probe and final binding check.

No model calls. Legacy result contract: (0, bound), (1, False), (2, False).
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
import time

try:
    from .qemu_build import ProbeError, digest, device_source, build
    from .guest_probe import verify
except ImportError:
    from qemu_build import ProbeError, digest, device_source, build
    from guest_probe import verify

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent.parent

def preflight(args):
    """Check dependencies and literal device identity without creating files."""
    for name in ('code', 'qemu_source', 'qemu_build', 'kernel', 'image', 'ssh_key', 'output'):
        if getattr(args, name) is not None:
            setattr(args, name, getattr(args, name).expanduser().resolve())
    if not args.code.is_file():
        raise ProbeError('configuration_error', f'C file missing: {args.code}')
    code = re.sub(r'/\*.*?\*/|//[^\n]*', '', args.code.read_text(), flags=re.S)
    match = re.search(r'^\s*#\s*define\s+TYPE_PCIBASE_DEVICE\s+"([A-Za-z0-9_-]+)"', code, re.M)
    args.device = args.device or (match[1] if match else None)
    if not args.device or not re.fullmatch(r'[A-Za-z0-9_-]+', args.device):
        raise ProbeError('configuration_error', 'Supply --device (QOM type)')
    args.output = args.output or HERE / 'out' / args.device
    for name, token in (('vendor_id', 'VENDOR'), ('device_id', 'DEVICE')):
        if getattr(args, name) is None:
            match = re.search(r'\bpci_set_word\s*\([^;]*?\bPCI_' + token + r'_ID\s*,\s*(0x[\da-fA-F]+|\d+)\s*\)', code)
            if match:
                setattr(args, name, int(match[1], 0))
        if getattr(args, name) is not None and not 0 <= getattr(args, name) <= 65535:
            raise ProbeError('configuration_error', f'Invalid --{name.replace("_", "-")}')
    if not (args.qemu_source / 'hw/misc/meson.build').is_file():
        raise ProbeError('configuration_error', 'QEMU source missing hw/misc/meson.build')
    if not args.qemu_build.is_relative_to(HERE.parent / '.qemu-build'):
        raise ProbeError('configuration_error', 'QEMU builds must stay under new_devgen/.qemu-build')
    if not (args.qemu_build / 'build.ninja').is_file():
        raise ProbeError('configuration_error', 'Configure x86_64-softmmu in --qemu-build first')
    database = args.qemu_build / 'compile_commands.json'
    if not database.is_file() or not any(str(args.qemu_source) in str(r.get('directory', '')) + str(r.get('file', ''))
                                        for r in json.loads(database.read_text())):
        raise ProbeError('configuration_error', 'QEMU compile database refers to a different source tree')
    if min(args.jobs, args.build_timeout, args.boot_timeout, args.probe_timeout, args.ssh_timeout, args.memory) <= 0:
        raise ProbeError('configuration_error', 'Jobs, memory and timeouts must be positive')
    if not shutil.which('ninja'):
        raise ProbeError('configuration_error', 'ninja missing')
    if args.output == HERE / 'out' or not args.output.is_relative_to(HERE / 'out'):
        raise ProbeError('configuration_error', 'Output must be a device directory below run_qemu/out')
    args.module = args.module or args.pci_driver
    if not args.build_only:
        for name in ('kernel', 'image', 'ssh_key'):
            if not getattr(args, name).is_file():
                raise ProbeError('configuration_error', f'Missing --{name.replace("_", "-")}: {getattr(args, name)}')
        for name in ('pci_driver', 'module', 'ssh_user'):
            if getattr(args, name) is not None and not re.fullmatch(r'[A-Za-z0-9_-]+', getattr(args, name)):
                raise ProbeError('configuration_error', f'Supply a valid --{name.replace("_", "-")}')
        if not shutil.which('ssh') or not 1 <= args.ssh_port <= 65535:
            raise ProbeError('configuration_error', 'ssh missing or forwarding port invalid')
        with socket.socket() as sock:
            try:
                sock.bind(('127.0.0.1', args.ssh_port))
            except OSError as exc:
                raise ProbeError('configuration_error', f'SSH port already occupied: {exc}') from exc
        if ',' in str(args.image):
            raise ProbeError('configuration_error', 'Image path cannot contain a comma')
    return dict(code_path=str(args.code), code_sha256=digest(args.code), qom_type=args.device,
                vendor_id=f'{args.vendor_id:04x}' if args.vendor_id is not None else None,
                device_id=f'{args.device_id:04x}' if args.device_id is not None else None,
                expected_driver=args.pci_driver, module=args.module, bdf='0000:00:04.0')


def publish(work, output, meta):
    """Replace latest diagnostics only; failed attempts do not overwrite prior success."""
    name = 'build' if meta.get('build_only') else 'success'
    if meta['state'] != 'completed':
        name = 'failure'
    (work / ('failure.json' if name == 'failure' else 'run.json')).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + '\n')
    output.mkdir(parents=True, exist_ok=True)
    target = output / name
    backup = output / ('.previous-' + name)
    if backup.exists() and not target.exists():
        backup.rename(target)
    with TemporaryDirectory(prefix='.publish-', dir=output) as tmp:
        staged = Path(tmp) / name
        shutil.copytree(work, staged)
        if backup.exists():
            shutil.rmtree(backup)
        if target.exists():
            target.rename(backup)
        try:
            staged.rename(target)
        except BaseException:
            if backup.exists() and not target.exists():
                backup.rename(target)
            raise
        shutil.rmtree(backup, ignore_errors=True)
    if name == 'success':
        shutil.rmtree(output / 'failure', ignore_errors=True)


def diagnostics(work, limit=36000):
    """Return bounded log excerpts before transient attempt files are removed."""
    result = {}
    for name in ('probe_commands.txt', 'load.txt', 'load_before.txt', 'build_fail.txt',
                 'err_msg.txt', 'dmesg_before.txt', 'vm.log', 'qemu.log', 'ssh_failed.txt',
                 'ssh_boot.txt', 'udev_settle.txt', 'shutdown.txt'):
        path = work / name
        if not path.is_file() or limit <= 0:
            continue
        size = path.stat().st_size
        budget = min(limit, 10000 if name == 'build_fail.txt' else 6000)
        with path.open('rb') as stream:
            if size > budget:
                head = stream.read(budget // 3)
                stream.seek(size - (budget - len(head)))
                content = head + b'\n... log excerpt omitted ...\n' + stream.read()
            else:
                content = stream.read()
        text = content.decode('utf-8', errors='replace')
        result[name] = dict(text=text, total_bytes=size, truncated=size > budget)
        limit -= len(content)
    return result


def run_probe(args):
    """Perform exactly one build/probe attempt and return a structured host-owned result."""
    identity = preflight(args)
    if args.prepare:
        return dict(state='prepared', **identity, linked_build_verified=False, probe_verified=False)
    started = time.monotonic()
    meta = dict(state='running', stage='preflight', **identity, linked_build_verified=False,
                probe_verified=False, functional_verified=False,
                started_at=datetime.now(timezone.utc).isoformat(), build_only=args.build_only)
    with (args.qemu_build / '.devgen-probe.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ProbeError('build_busy', 'Another attempt owns this build cache') from exc
        with TemporaryDirectory(prefix='probe-', dir=args.qemu_build) as tmp:
            work = Path(tmp)
            try:
                code = args.code.read_bytes()
                if hashlib.sha256(code).hexdigest() != identity['code_sha256']:
                    raise ProbeError('input_changed', 'Input C changed after preflight')
                with device_source(args, code):
                    binary = build(args, work, meta)
                    if not args.build_only:
                        verify(args, binary, work, meta)
                if digest(args.code) != identity['code_sha256']:
                    raise ProbeError('input_changed', 'Input C changed during verification')
                if meta.get('collection_failed'):
                    raise ProbeError('ssh_command_failed', 'Failed to collect: ' + ', '.join(meta['collection_failed']))
                if meta.get('shutdown', {}).get('timed_out'):
                    raise ProbeError('ssh_command_failed', 'Guest shutdown command timed out')
                meta.update(state='completed', stage='build_only' if args.build_only else 'verified')
            except (ProbeError, OSError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
                meta.update(state='failed', failure_category=getattr(exc, 'category',
                            'cancelled' if isinstance(exc, KeyboardInterrupt) else 'host_error'),
                            error=str(exc) or 'Verification interrupted; attempt resources cleaned up',
                            probe_verified=False, result_code=2, is_have_kernel_in_use=False)
            meta['result_code'] = legacy_result_code(meta)
            meta['is_have_kernel_in_use'] = bool(meta['result_code'] == 0 and meta['probe_verified'])
            meta['duration_seconds'] = round(time.monotonic() - started, 3)
            if getattr(args, 'transient', False):
                meta['diagnostics'] = diagnostics(work)
            else:
                publish(work, args.output, meta)
    return meta


def legacy_result_code(meta):
    """Use the old modify_compile_run codes: 0 completed, 1 boot/SSH, 2 build/command failure."""
    if meta.get('collection_failed') or meta.get('shutdown', {}).get('timed_out'):
        return 2
    if meta.get('state') == 'completed' or meta.get('failure_category') == 'probe_failed':
        return 0
    if meta.get('stage') == 'boot':
        return 1
    return 2


def modify_compile_run(args) -> tuple[int, bool]:
    """Expose the old tuple contract for a future agent caller using the configured paths."""
    try:
        result = run_probe(args)
    except (ProbeError, OSError, ValueError):
        return 2, False
    return result.get('result_code', 0), result.get('is_have_kernel_in_use', False)


def add_probe_arguments(p, include_build=True):
    """Share guest paths and verification limits with the Step4 agent entry point."""
    p.add_argument('--pci-driver', help='Expected Linux PCI driver name')
    p.add_argument('--module', help='modprobe name, defaults to --pci-driver')
    p.add_argument('--qemu-source', type=Path, default=PROJECT / 'qemu-8.2.10')
    if include_build:
        p.add_argument('--qemu-build', type=Path, default=HERE.parent / '.qemu-build')
    p.add_argument('--kernel', type=Path, default=HERE / '.linux-build/arch/x86/boot/bzImage')
    p.add_argument('--image', type=Path, default=HERE / 'image/bullseye.img')
    p.add_argument('--image-format', choices=('raw', 'qcow2'), default='raw')
    p.add_argument('--ssh-key', type=Path, default=HERE / 'image/bullseye.id_rsa')
    p.add_argument('--ssh-user', default='root')
    p.add_argument('--ssh-port', type=int, default=10021)
    p.add_argument('--accel', choices=('tcg', 'kvm'), default='tcg')
    p.add_argument('--memory', type=int, default=4096)
    p.add_argument('--append', default='console=ttyS0 root=/dev/sda rw earlyprintk=serial net.ifnames=0 panic=-1')
    p.add_argument('--jobs', type=int, default=8)
    p.add_argument('--build-timeout', type=float, default=1200)
    p.add_argument('--boot-timeout', type=float, default=240)
    p.add_argument('--probe-timeout', type=float, default=60)
    p.add_argument('--ssh-timeout', type=float, default=15)


def parser():
    """Expose standalone build/probe options, including transient agent diagnostics."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--code', type=Path, required=True)
    p.add_argument('--device', help='QOM type, defaults to TYPE_PCIBASE_DEVICE')
    p.add_argument('--vendor-id', type=lambda x: int(x, 0))
    p.add_argument('--device-id', type=lambda x: int(x, 0))
    add_probe_arguments(p)
    p.add_argument('--output', type=Path, help='Defaults to run_qemu/out/<QOM type>')
    p.add_argument('--build-only', action='store_true')
    p.add_argument('--prepare', action='store_true')
    p.add_argument('--transient', action='store_true', help='Return bounded diagnostics without publishing attempt files')
    return p


def main():
    """Report failures truthfully using a nonzero exit code and explicit verification fields."""
    args = parser().parse_args()
    try:
        result = run_probe(args)
    except (ProbeError, OSError, ValueError) as exc:
        result = dict(state='failed', stage='preflight', failure_category=getattr(exc, 'category', 'configuration_error'),
                      error=str(exc), linked_build_verified=False, probe_verified=False,
                      result_code=2, is_have_kernel_in_use=False,
                      code_sha256=digest(args.code) if args.code.is_file() else None,
                      expected_driver=args.pci_driver)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result.get('result_code', 0)


if __name__ == '__main__':
    raise SystemExit(main())
