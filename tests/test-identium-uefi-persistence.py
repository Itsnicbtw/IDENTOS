#!/usr/bin/env python3
"""Verify a disposable IDENTIUM UEFI disk boots twice and retains guest-written data."""
import argparse
import os
from pathlib import Path
import selectors
import subprocess
import sys
import time

BANNER = b"IDENT OS | independent minimal rootfs | experimental"
PERSIST = b"IDENTIUM: persistent storage available at /persist"
TOKEN = b"identium-persistence-check-2026"
FILE = "/persist/.identium-vm-ci-marker"

def boot(command, expect, logfile, timeout):
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, bufsize=0)
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    output = bytearray()
    sent = False
    deadline = time.monotonic() + timeout
    try:
        with open(logfile, "wb") as log:
            while time.monotonic() < deadline and process.poll() is None:
                for key, _ in selector.select(timeout=0.5):
                    chunk = os.read(key.fileobj.fileno(), 65536)
                    if not chunk:
                        continue
                    output.extend(chunk)
                    log.write(chunk)
                    log.flush()
                    if len(output) > 2_000_000:
                        del output[:-100000]
                if not sent and BANNER in output and PERSIST in output:
                    process.stdin.write(command_to_send.encode("ascii") if False else b"")
                    # Actual command is supplied as a function argument below.
                    sent = True
            return bytes(output), sent
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        selector.close()

def boot_once(args, guest_command, expected, logfile):
    proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, bufsize=0)
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ)
    buffer = bytearray()
    sent = False
    deadline = time.monotonic() + 70
    try:
        with open(logfile, "wb") as log:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                for key, _ in sel.select(timeout=.5):
                    data = os.read(key.fileobj.fileno(), 65536)
                    if data:
                        log.write(data)
                        log.flush()
                        buffer += data
                        if len(buffer) > 1_000_000:
                            buffer = buffer[-200000:]
                if not sent and BANNER in buffer and PERSIST in buffer:
                    proc.stdin.write(guest_command.encode("ascii") + b"\n")
                    proc.stdin.flush()
                    sent = True
                if sent and expected in buffer:
                    return True, bytes(buffer)
            return False, bytes(buffer)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        sel.close()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--disk", required=True, type=Path)
    parser.add_argument("--ovmf-code", required=True, type=Path)
    parser.add_argument("--ovmf-vars", required=True, type=Path)
    parser.add_argument("--log-dir", type=Path, default=Path("build"))
    a = parser.parse_args()
    if not a.disk.is_file() or not a.ovmf_code.is_file() or not a.ovmf_vars.is_file():
        parser.error("missing disk or OVMF firmware")
    a.log_dir.mkdir(parents=True, exist_ok=True)
    base = ["qemu-system-x86_64", "-machine", "q35", "-m", "1024", "-smp", "2",
            "-display", "none", "-monitor", "none", "-serial", "stdio",
            "-no-reboot", "-nic", "none", "-drive",
            f"if=pflash,format=raw,readonly=on,file={a.ovmf_code}",
            "-drive", f"if=pflash,format=raw,file={a.ovmf_vars}",
            "-drive", f"file={a.disk},format=raw,if=virtio"]
    for number, guest, marker in [
        (1, f"echo {TOKEN.decode()} >{FILE}; sync; echo IDENTIUM_WRITE_COMPLETE", b"IDENTIUM_WRITE_COMPLETE"),
        (2, f"cat {FILE}", TOKEN),
    ]:
        ok, output = boot_once(base, guest, marker, a.log_dir / f"uefi-boot-{number}.log")
        if not ok or BANNER not in output or PERSIST not in output:
            print(f"FAIL: boot {number}; banner/persistence/marker missing. See log.", file=sys.stderr)
            print(output[-3000:].decode("utf-8", errors="replace"), file=sys.stderr)
            return 1
        print(f"PASS: guest boot {number} and persistence check")
    return 0

if __name__ == "__main__":
    sys.exit(main())
