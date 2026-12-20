#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch / analyse the Amlogic U-Boot env area at eMMC offset 0x27400000 (628MiB) from the box over SSH.
Usage:  env_tool.py fetch      -> saves env_orig.bin (65536 bytes from 628MiB), analyses layout & CRC
"""
import sys, os, zlib, base64, gzip, struct, paramiko

HOST = os.environ.get("BOX_IP", "192.168.1.100")
USER = os.environ.get("BOX_USER", "root")
PW = os.environ.get("BOX_PW", "your-password")
HERE = os.path.dirname(os.path.abspath(__file__))
ENV_SIZE = 0x10000
OFFSET_SECTORS = 628 * 1024 * 1024 // 512


def ssh():
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(HOST, port=22, username=USER, password=PW, timeout=8, look_for_keys=False, allow_agent=False)
    return cli


def run(cli, cmd, timeout=60):
    tr = cli.get_transport()
    ch = tr.open_session(); ch.settimeout(timeout)
    ch.exec_command(cmd)
    out = b""
    import time
    t0 = time.time()
    while True:
        if ch.recv_ready():
            out += ch.recv(1 << 20)
        if ch.exit_status_ready() and not ch.recv_ready():
            break
        if time.time() - t0 > timeout:
            break
        time.sleep(0.02)
    return out


def fetch():
    cli = ssh()
    # read 64 KiB at 628 MiB, gzip+base64 to keep transfer small
    cmd = "dd if=/dev/mmcblk2 bs=512 skip=%d count=%d 2>/dev/null | gzip -9 | base64 -w0" % (
        OFFSET_SECTORS, ENV_SIZE // 512)
    b64 = run(cli, cmd)
    cli.close()
    raw = gzip.decompress(base64.b64decode(b64))
    print("fetched bytes:", len(raw))
    open(os.path.join(HERE, "env_orig.bin"), "wb").write(raw)
    return raw


def analyse(raw):
    crc_stored = struct.unpack("<I", raw[:4])[0]
    # locate env strings: printable region ending with \0\0
    i = 4
    end = raw.rfind(b"\x00")
    # find first double NUL from offset 4
    dbl = raw.find(b"\x00\x00", 4)
    print("stored crc = 0x%08x, first double-NUL at 0x%x, last nonzero byte at 0x%x" % (
        crc_stored, dbl, len(raw.rstrip(b"\x00"))))
    # also try treating first 4 bytes as BE
    print("stored crc BE = 0x%08x" % struct.unpack(">I", raw[:4])[0])
    cands = set()
    L = len(raw) - 4
    cands.add(4 + L)
    for k in (0x10000 - 4, 0x10000 - 5, 0x8000 - 4, 0x4000 - 4, 0x2000 - 4):
        pass
    found = []
    # try crc over raw[4:4+n] for n in common sizes and data-terminated sizes
    for n in (0xFFFC, 0xFFFB, 0x7FFC, 0x3FFC, 0x1FFC, dbl + 2 - 4, dbl + 2, dbl + 1, dbl):
        if 0 < n <= len(raw) - 4:
            c = zlib.crc32(raw[4:4 + n]) & 0xffffffff
            if c == crc_stored:
                found.append(("crc32(raw[4:4+%d])" % n, n))
    print("CRC candidates:", found if found else "NONE of simple sizes")
    # show env string keys
    seg = raw[4:dbl if dbl > 0 else len(raw)]
    items = seg.split(b"\x00")
    keys = [it.split(b"=", 1)[0].decode("latin1") for it in items if it]
    print("num items:", len(items), "keys:", keys[:80])
    return found


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "fetch":
        raw = fetch()
        analyse(raw)
    elif len(sys.argv) > 1 and sys.argv[1] == "analyse":
        raw = open(os.path.join(HERE, "env_orig.bin"), "rb").read()
        analyse(raw)
