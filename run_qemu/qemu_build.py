"""QEMU source registration, incremental build and bounded host commands."""
from __future__ import annotations
from contextlib import contextmanager
import fcntl
import hashlib
import os
import shutil
import signal
import subprocess
import time

class ProbeError(RuntimeError):
    """Identify the failing stage independently from the human-readable error."""

    def __init__(self, category, message):
        """Retain the machine-readable category for the future agent adapter."""
        super().__init__(message)
        self.category = category


def digest(path):
    """Hash large inputs without loading the complete file into memory."""
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def stop(proc):
    """Terminate only the process group owned by this attempt."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
    except ProcessLookupError:
        proc.wait()


def command(argv, log, timeout, cwd, text=None):
    """Execute without a host shell, retaining output even on error or timeout."""
    started = time.monotonic()
    with log.open('w') as stream:
        proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE if text is not None else subprocess.DEVNULL,
                                stdout=stream, stderr=subprocess.STDOUT, text=True, start_new_session=True)
        timed_out = False
        try:
            proc.communicate(input=text, timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            stop(proc)
        except BaseException:
            stop(proc)
            raise
    return dict(returncode=proc.returncode, timed_out=timed_out,
                duration_seconds=round(time.monotonic() - started, 3), log=log.name)


@contextmanager
def device_source(args, code):
    """Temporarily add the candidate to Meson, restoring original source on exit."""
    meson = args.qemu_source / 'hw/misc/meson.build'
    candidate = meson.parent / 'devgen_probe_candidate.c'
    with meson.open('r+b') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ProbeError('build_busy', 'Another probe owns the QEMU source tree') from exc
        original = meson.read_bytes()
        addition = b"\n# Temporary DevGen probe device\nsystem_ss.add(when: 'CONFIG_PCI', if_true: files('devgen_probe_candidate.c'))\n"
        with candidate.open('xb') as stream:
            stream.write(code)
        try:
            meson.write_bytes(original + addition)
            yield
        finally:
            current = meson.read_bytes()
            if current == original + addition:
                meson.write_bytes(original)
            elif addition in current:
                meson.write_bytes(current.replace(addition, b'', 1))
            candidate.unlink(missing_ok=True)


def build(args, work, meta):
    """Build and link QEMU, as in the legacy build stage, without extra device-list tests."""
    meta['stage'] = 'build'
    argv = ['ninja', '-C', str(args.qemu_build), '-j', str(args.jobs), 'qemu-system-x86_64']
    meta['build'] = command(argv, work / 'build.log', args.build_timeout, args.qemu_build)
    meta['build']['command'] = argv
    if meta['build']['returncode'] or meta['build']['timed_out']:
        shutil.copyfile(work / 'build.log', work / 'build_fail.txt')
        raise ProbeError('build_failed', 'Real QEMU build failed; inspect build_fail.txt')
    binary = args.qemu_build / 'qemu-system-x86_64'
    meta['binary'] = dict(path=str(binary), sha256=digest(binary))
    meta['linked_build_verified'] = True
    return binary
