"""Guest startup, SSH diagnostics, driver probe and final lspci binding."""
from __future__ import annotations
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import time

try:
    from .qemu_build import ProbeError, command, digest, stop
except ImportError:
    from qemu_build import ProbeError, command, digest, stop

HERE = Path(__file__).resolve().parent

def ssh(args, script, work, name, timeout=None):
    """Send a guest script over isolated loopback SSH; preserve failures separately."""
    argv = ['ssh', '-F', '/dev/null', '-i', str(args.ssh_key), '-p', str(args.ssh_port),
            '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no',
            '-o', 'UserKnownHostsFile=/dev/null', '-o', 'LogLevel=ERROR', '-o', 'ConnectTimeout=3',
            '-o', 'ServerAliveInterval=2', '-o', 'ServerAliveCountMax=2',
            f'{args.ssh_user}@127.0.0.1', 'sh -s']
    return command(argv, work / name, timeout or args.ssh_timeout, work, script)


def read_binding(args, work, name):
    """Use the legacy lspci success marker and refresh it after the probe commands."""
    result = ssh(args, 'lspci -k -s 00:04.0', work, name)
    if result['returncode'] or result['timed_out']:
        raise ProbeError('ssh_command_failed', 'lspci failed; inspect ' + name)
    content = (work / name).read_text(errors='replace')
    match = re.search(r'Kernel driver in use:\s*(\S+)', content)
    driver = match[1] if match else None
    # An explicitly requested driver must match; otherwise preserve the old marker check.
    return bool(driver and (not args.pci_driver or driver == args.pci_driver)), driver, content


def collect(args, work, meta):
    """Always collect diagnostics independently, including after a failed modprobe."""
    scripts = {
        'load.txt': 'lspci -nnk -s 00:04.0',
        'dev.txt': 'if command -v tree >/dev/null; then tree /dev; else find /dev -maxdepth 3; fi',
        'err_msg.txt': 'dmesg',
    }
    meta['collection'] = {}
    for name, script in scripts.items():
        try:
            meta['collection'][name] = ssh(args, script, work, name)
        except OSError as exc:
            meta['collection'][name] = dict(error=str(exc))


def launch_command(args, binary, work):
    """Keep the image read-only using a disposable snapshot and expose SSH only locally."""
    return [str(binary), '-machine', f'pc,accel={args.accel}', '-m', str(args.memory), '-smp', '2',
            '-kernel', str(args.kernel), '-append', args.append,
            '-drive', f'file={args.image},format={args.image_format},snapshot=on',
            '-netdev', f'user,id=net0,hostfwd=tcp:127.0.0.1:{args.ssh_port}-:22',
            '-device', 'e1000,netdev=net0,addr=03.0', '-device', f'{args.device},addr=04.0',
            '-display', 'none', '-serial', 'stdio', '-monitor', 'none', '-no-reboot',
            '-d', 'unimp,guest_errors', '-D', str(work / 'qemu.log')]


def verify(args, binary, work, meta):
    """Boot, trigger probe if necessary, then re-read binding before declaring success."""
    meta['stage'] = 'boot'
    argv = launch_command(args, binary, work)
    meta['qemu_command'] = argv
    meta['guest_inputs'] = dict(kernel=str(args.kernel), kernel_sha256=digest(args.kernel),
                               image=str(args.image), image_size=args.image.stat().st_size,
                               image_mtime_ns=args.image.stat().st_mtime_ns, snapshot=True)
    if len(args.kernel.parents) > 3:
        config = args.kernel.parents[3] / '.config'
        if config.is_file():
            meta['guest_inputs']['kernel_config_sha256'] = digest(config)
    meta['guest_inputs']['base_config_sha256'] = digest(HERE / 'base.config')
    ready = False
    with (work / 'vm.log').open('w') as log:
        proc = subprocess.Popen(argv, cwd=args.qemu_build, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        meta['qemu_pid'] = proc.pid
        try:
            deadline = time.monotonic() + args.boot_timeout
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise ProbeError('qemu_exited', f'QEMU exited during boot: {proc.returncode}')
                if 'syzkaller login:' not in (work / 'vm.log').read_text(errors='replace'):
                    time.sleep(min(1, max(0, deadline - time.monotonic())))
                    continue
                result = ssh(args, 'uname -r', work, 'ssh_boot.txt',
                             min(5, max(.1, deadline - time.monotonic())))
                if result['returncode'] == 0 and not result['timed_out']:
                    ready = True
                    break
                time.sleep(min(1, max(0, deadline - time.monotonic())))
            if not ready:
                if (work / 'ssh_boot.txt').exists():
                    shutil.copyfile(work / 'ssh_boot.txt', work / 'ssh_failed.txt')
                else:
                    (work / 'ssh_failed.txt').write_text('Guest did not reach syzkaller login before deadline\n')
                raise ProbeError('boot_or_ssh_timeout', 'Guest unreachable before boot deadline; inspect vm.log')
            meta['guest_kernel_release'] = (work / 'ssh_boot.txt').read_text().strip()
            meta['stage'] = 'probe'
            # Wait for boot-time udev module loading before interpreting lspci.
            meta['udev_settle'] = ssh(args, 'udevadm settle --timeout=30', work, 'udev_settle.txt', 35)
            if meta['udev_settle']['returncode'] or meta['udev_settle']['timed_out']:
                raise ProbeError('ssh_command_failed', 'udev module loading did not settle')
            bound, driver, content = read_binding(args, work, 'load_before.txt')
            meta['initial_driver'] = driver
            meta['initial_is_have_kernel_in_use'] = bound
            if not bound:
                ssh(args, 'dmesg', work, 'dmesg_before.txt')
                match = re.search(r'Kernel modules:\s*(\S+)', content)
                module = args.module or (match[1].split(',')[0] if match else None)
                meta['probe_module'] = module
                if module:
                    # Preserve the legacy reload/probe order. Record failures without skipping dmesg.
                    module = shlex.quote(module)
                    script = f"""failed=0
run_step() {{
  label=$1; shift
  "$@"
  r=$?; echo "$label=$r"
  if [ "$r" -ne 0 ]; then failed=1; fi
}}
run_step dmesg_clear_returncode dmesg -C
run_step modprobe_returncode modprobe {module}
run_step modprobe_remove_returncode modprobe -r {module}
run_step modprobe_reload_returncode modprobe {module}
printf '0000:00:04.0\\n' > /sys/bus/pci/drivers_probe
r=$?; echo "drivers_probe_returncode=$r"
if [ "$r" -ne 0 ]; then failed=1; fi
exit "$failed"
"""
                    meta['probe_command'] = ssh(args, script, work, 'probe_commands.txt', args.probe_timeout)
                    if meta['probe_command']['returncode'] or meta['probe_command']['timed_out']:
                        raise ProbeError('ssh_command_failed', 'Driver reload/probe command failed; inspect probe_commands.txt')
            # Unlike the old implementation, return the refreshed final binding result.
            bound, driver, _ = read_binding(args, work, 'load.txt')
            meta['final_driver'] = driver
            meta['probe_verified'] = bound
            if not bound:
                raise ProbeError('probe_failed', 'No Kernel driver in use for the target at 00:04.0')

        finally:
            try:
                if ready:
                    collect(args, work, meta)
                    failures = [name for name, result in meta['collection'].items()
                                if result.get('returncode') or result.get('timed_out') or result.get('error')]
                    if failures:
                        meta['collection_failed'] = failures
                    # init 0 normally disconnects SSH; preserve the raw result, then reap our own VM.
                    meta['shutdown'] = ssh(args, 'init 0', work, 'shutdown.txt', 30)
            finally:
                stop(proc)
                meta['qemu_returncode_after_cleanup'] = proc.returncode
