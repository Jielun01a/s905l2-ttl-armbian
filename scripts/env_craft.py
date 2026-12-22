#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Craft a modified Amlogic U-Boot env (64KiB @ 628MiB) in RAM: bootcmd auto-loads
zImage/uInitrd/dtb from eMMC FAT (mmc 1:1) and runs booti; bootargs embedded; original
bootcmd kept as old_bootcmd fallback.

`write` uploads the env and runs scripts/protect_uboot_env.py on the box. That tool pins
the 16 ext4 blocks containing the 628MiB env area with /uboot-env-reserved.bin and
d`chattr +i` before writing the raw env, so ext4 cannot allocate those blocks later and
overwrite the U-Boot env. On first use the box's root partition is left read-only and
must be power-cycled normally afterwards.

usage: env_craft.py craft   (local only, writes env_new.bin)
       env_craft.py write   (craft + upload + protect_uboot_env.py apply + verify)
"""
import sys, os, zlib, base64, gzip, struct, hashlib, time, paramiko

HOST = os.environ.get("BOX_IP", "192.168.1.100")
USER = os.environ.get("BOX_USER", "root")
PW = os.environ.get("BOX_PW", "your-password")
HERE = os.path.dirname(os.path.abspath(__file__))
ENV_SIZE = 0x10000
OFFSET_MB = 628

BOOTARGS = ("root=UUID=2b814415-879a-437f-a685-b7e2865e6ebf rootflags=data=writeback rw rootwait "
            "rootfstype=ext4 console=ttyAML0,115200n8 console=tty0 no_console_suspend consoleblank=0 "
            "fsck.fix=yes fsck.repair=yes net.ifnames=0 max_loop=128 cgroup_enable=cpuset "
            "cgroup_memory=1 cgroup_enable=memory swapaccount=1 plymouth.enable=0 nomodeset")
S_BOOT = ("if fatload mmc 1:1 0x11000000 zImage; then fatload mmc 1:1 0x15000000 uInitrd; "
          "fatload mmc 1:1 0x01000000 dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb; "
          "booti 0x11000000 0x15000000 0x01000000; else run old_bootcmd; fi")
NEW_BOOTCMD = "setenv bootargs ${ba}; run s_boot"


def craft():
    raw = open(os.path.join(HERE, "env_orig.bin"), "rb").read()
    assert len(raw) == ENV_SIZE
    crc_stored = struct.unpack("<I", raw[:4])[0]
    assert (zlib.crc32(raw[4:]) & 0xffffffff) == crc_stored, "orig crc mismatch"
    end = raw.find(b"\x00\x00", 4)
    items = [it for it in raw[4:end].split(b"\x00") if it]
    kv = {}
    order = []
    for it in items:
        k, _, v = it.partition(b"=")
        kv[k] = v
        order.append(k)
    old = kv[b"bootcmd"]
    print("old bootcmd:", old.decode())
    kv[b"old_bootcmd"] = old
    kv[b"bootcmd"] = NEW_BOOTCMD.encode()
    kv[b"ba"] = BOOTARGS.encode()
    kv[b"s_boot"] = S_BOOT.encode()
    kv[b"fdt_high"] = b"0xffffffffffffffff"
    kv[b"initrd_high"] = b"0xffffffffffffffff"
    kv[b"bootdelay"] = b"0"
    for k in (b"old_bootcmd", b"initrd_high", b"ba", b"s_boot"):
        if k not in order:
            order.append(k)
    body = b"".join(k + b"=" + kv[k] + b"\x00" for k in order) + b"\x00"
    print("new env data len:", len(body), " bootcmd len:", len(NEW_BOOTCMD))
    assert len(body) <= ENV_SIZE - 4
    data = body + b"\x00" * (ENV_SIZE - 4 - len(body))
    crc = zlib.crc32(data) & 0xffffffff
    blob = struct.pack("<I", crc) + data
    out = os.path.join(HERE, "env_new.bin")
    open(out, "wb").write(blob)
    print("wrote env_new.bin len=%d crc=0x%08x md5=%s" % (len(blob), crc, hashlib.md5(blob).hexdigest()))
    return blob


def ssh():
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(HOST, port=22, username=USER, password=PW, timeout=8, look_for_keys=False, allow_agent=False)
    return cli


def run(cli, cmd, timeout=90, stdin_data=None):
    tr = cli.get_transport()
    ch = tr.open_session(); ch.settimeout(timeout)
    ch.exec_command(cmd)
    if stdin_data:
        ch.sendall(stdin_data)
        ch.shutdown_write()
    out = b""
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


def write(blob):
    gz = gzip.compress(blob, 9)
    b64 = base64.b64encode(gz)
    cli = ssh()
    print("uploading", len(b64), "b64 bytes ...")
    cmd = "base64 -d | gunzip > /tmp/env_new.bin && md5sum /tmp/env_new.bin && ls -l /tmp/env_new.bin"
    out = run(cli, cmd, 60, stdin_data=b64)
    print(out.decode("latin1"))
    want = hashlib.md5(blob).hexdigest()
    if want not in out.decode("latin1"):
        print("UPLOAD MD5 MISMATCH"); return
    # extra safety: refuse if file size wrong
    out = run(cli, "stat -c %s /tmp/env_new.bin", 20).decode().strip()
    print("remote size:", out)
    if out != str(len(blob)):
        print("SIZE MISMATCH"); return
    # Upload the guard-aware writer and let it pin the ext4 blocks before writing env.
    guard_script = os.path.join(HERE, "protect_uboot_env.py")
    if not os.path.exists(guard_script):
        print("MISSING", guard_script)
        cli.close()
        return
    sftp = cli.open_sftp()
    sftp.put(guard_script, "/tmp/protect_uboot_env.py")
    sftp.close()
    out = run(cli, "python3 /tmp/protect_uboot_env.py apply /tmp/env_new.bin", 180).decode("latin1")
    print(out)
    if "RESERVE_OK" not in out and "ENV_UPDATE_OK" not in out:
        print("PROTECT/WRITE FAILED — inspect output above before rebooting")
    elif "ROOT_LEFT_READONLY_NEED_POWER_CYCLE" in out:
        print("Root is read-only; power-cycle the box normally to finish.")
    else:
        print("Env updated; new bootargs take effect on the next boot/power-cycle.")
    cli.close()


if __name__ == "__main__":
    blob = craft()
    if len(sys.argv) > 1 and sys.argv[1] == "write":
        write(blob)
