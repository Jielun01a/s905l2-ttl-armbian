#!/usr/bin/env python3
"""Pin the 64KiB U-Boot env area inside the ext4 root partition.

Background:
  The Amlogic U-Boot env lives at eMMC offset 628MiB (0x27400000). On the
  Armbian layout used by this project that address is inside /dev/mmcblk2p2
  (ext4 root), at filesystem blocks 28672..28687 for a 4KiB block size.
  Those blocks are initially free, so ext4 can hand them to an ordinary file
  later and overwrite the U-Boot env. U-Boot then fails its CRC check, falls
  back to the factory env (`bootcmd=run storeboot`) and the box no longer
  boots Armbian automatically.

This tool reserves those exact blocks with an immutable file
`/uboot-env-reserved.bin`, writes the supplied 64KiB env blob into its data
blocks, and verifies the raw eMMC bytes.

Usage on the box (as root):
  python3 protect_uboot_env.py check
  python3 protect_uboot_env.py apply /tmp/env_new.bin

`apply` when the guard file does not exist yet needs the root filesystem
read-only while debugfs edits the ext4 metadata. The script stops common
writers, unmounts /boot, remounts / ro, and leaves / read-only; power-cycle
the box normally afterwards. If the guard file already exists, `apply`
updates it in place without remounting or stopping services.
"""
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib

ENV_OFFSET = 628 * 1024 * 1024
ENV_SIZE = 0x10000
PART = os.environ.get("ENV_PART", "/dev/mmcblk2p2")
GUARD_PATH = "/uboot-env-reserved.bin"
GUARD_SOURCE = "/tmp/uboot-env-guard-source.bin"
DEBUGFS = shutil.which("debugfs") or "/usr/sbin/debugfs"
DUMPE2FS = shutil.which("dumpe2fs") or "/usr/sbin/dumpe2fs"


def fail(msg, code=1):
    print("ERROR:", msg)
    raise SystemExit(code)


def run(cmd, check=False, timeout=120):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
    if check and p.returncode != 0:
        fail("%s failed (rc=%d): %s" % (" ".join(cmd), p.returncode, (p.stderr or p.stdout).strip()))
    return p


def block_device_name():
    return os.path.basename(os.path.realpath(PART))


def partition_start_bytes():
    name = block_device_name()
    start_file = "/sys/class/block/%s/start" % name
    try:
        return int(open(start_file).read().strip()) * 512
    except Exception:
        p = run(["lsblk", "-nro", "START", PART])
        toks = p.stdout.split()
        if toks and toks[0].isdigit():
            return int(toks[0]) * 512
    fail("cannot determine partition start for %s" % PART)


def fs_block_size():
    p = run([DUMPE2FS, "-h", PART])
    m = re.search(r"^Block size:\s*(\d+)", p.stdout, re.M)
    if not m:
        fail("cannot read ext4 block size from %s" % PART)
    return int(m.group(1))


def target_range(bs):
    rel = ENV_OFFSET - partition_start_bytes()
    if rel < 0 or rel % bs != 0 or ENV_SIZE % bs != 0:
        fail("628MiB offset is not aligned to ext4 blocksize %d" % bs)
    start = rel // bs
    return start, start + ENV_SIZE // bs - 1


def raw_read(start_block, bs, count):
    try:
        p = subprocess.run(
            ["dd", "if=%s" % PART, "bs=%d" % bs, "skip=%d" % start_block,
             "count=%d" % count, "iflag=direct", "status=none"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        if p.returncode == 0 and len(p.stdout) == bs * count:
            return p.stdout
    except Exception:
        pass
    with open(PART, "rb") as f:
        f.seek(start_block * bs)
        return f.read(bs * count)


def raw_write(start_block, bs, data):
    with open(PART, "r+b") as f:
        f.seek(start_block * bs)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def parse_env(blob):
    if len(blob) != ENV_SIZE:
        return None, "size is %d, expected %d" % (len(blob), ENV_SIZE)
    crc_stored = struct.unpack_from("<I", blob, 0)[0]
    crc_calc = zlib.crc32(blob[4:]) & 0xFFFFFFFF
    if crc_stored != crc_calc:
        return None, "CRC mismatch stored=0x%08x calc=0x%08x" % (crc_stored, crc_calc)
    body = blob[4:].split(b"\x00\x00", 1)[0]
    kv = {}
    for item in body.split(b"\x00"):
        if not item or b"=" not in item:
            continue
        k, _, v = item.partition(b"=")
        kv[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
    return kv, None


def debugfs_out(args):
    p = subprocess.run([DEBUGFS] + args + [PART], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return p.returncode, p.stdout, p.stderr


def guard_exists():
    rc, out, err = debugfs_out(["-R", "stat %s" % GUARD_PATH])
    return ("Inode:" in out) or ("Inode:" in err)


def guard_blocks():
    rc, out, err = debugfs_out(["-R", "blocks %s" % GUARD_PATH])
    nums = [int(x) for x in re.findall(r"\b\d+\b", out)]
    return nums


def expected_blocks(start, end):
    return list(range(start, end + 1))


def inode_flags():
    rc, out, err = debugfs_out(["-R", "stat %s" % GUARD_PATH])
    m = re.search(r"Flags:\s*(0x[0-9a-fA-F]+)", out + "\n" + err)
    return int(m.group(1), 16) if m else None


def set_guard_immutable_offline():
    flags = inode_flags()
    if flags is None:
        fail("cannot read inode flags for %s" % GUARD_PATH)
    p = run([DEBUGFS, "-w", "-R", "set_inode_field %s flags 0x%x" % (GUARD_PATH, flags | 0x10), PART])
    if p.returncode != 0:
        fail("debugfs set immutable flag failed: %s" % (p.stderr or p.stdout).strip())
    flags2 = inode_flags()
    if flags2 is None or not (flags2 & 0x10):
        fail("immutable flag was not written (flags=%r)" % flags2)
    print("inode_flags=0x%x (immutable set)" % flags2)


def disk_written_guard_ok(bs, start, end):
    return guard_exists() and guard_blocks() == expected_blocks(start, end)


def root_mounted_readonly():
    with open("/proc/mounts") as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 4 and parts[1] == "/":
                return "ro" in parts[3].split(",")
    return False


def stop_writers():
    svcs = ("portal", "openlist", "smbd", "nmbd", "pgyvpn", "cockpit", "cockpit.socket",
            "rsyslog", "syslog.socket", "vnstat", "unattended-upgrades", "cron",
            "chrony", "rng-tools-debian")
    for s in svcs:
        run(["systemctl", "stop", s], timeout=20)
    run(["sync"])


def remount_readonly():
    if root_mounted_readonly():
        return
    run(["umount", "/boot"])
    stop_writers()
    p = run(["mount", "-o", "remount,ro", "/"])
    if p.returncode != 0:
        # Leave the system usable if remount failed; nothing was edited yet.
        run(["mount", "/boot"])
        fail("remount / read-only failed: %s" % (p.stderr or p.stdout).strip())


def free_ranges_for_group(dump_text):
    groups = {}
    cur = None
    collecting = False
    for line in dump_text.splitlines():
        m = re.match(r"^Group (\d+): \(Blocks (\d+)-(\d+)\)", line)
        if m:
            cur = (int(m.group(2)), int(m.group(3)))
            groups[cur] = []
            collecting = False
            continue
        if cur is None:
            continue
        if "Free blocks:" in line:
            collecting = True
            part = line.split("Free blocks:", 1)[1]
        elif collecting:
            if "Free inodes:" in line:
                collecting = False
                continue
            if not line.strip():
                collecting = False
                continue
            part = line
        else:
            continue
        for tok in part.split(","):
            tok = tok.strip()
            if not tok:
                continue
            if "-" in tok:
                a, b = tok.split("-", 1)
                if a.strip().isdigit() and b.strip().isdigit():
                    groups[cur].extend(range(int(a), int(b) + 1))
            elif tok.isdigit():
                groups[cur].append(int(tok))
    return groups


def make_guard_source_file():
    data = os.urandom(ENV_SIZE)
    # debugfs preserves sparse holes for all-zero blocks; make sure no block is zero.
    for i in range(0, ENV_SIZE, 4096):
        if not any(data[i:i + 4096]):
            data = data[:i] + b"\xAA" * 4096 + data[i + 4096:]
    with open(GUARD_SOURCE, "wb") as f:
        f.write(data)


def allocate_guard_offline(bs, start, end, blob):
    """Create /uboot-env-reserved.bin on the read-only root filesystem so that
    it owns exactly [start, end], then write the env blob into those blocks."""
    expected = expected_blocks(start, end)
    dump = run([DUMPE2FS, PART], check=True).stdout
    groups = free_ranges_for_group(dump)
    target_group = None
    for (ga, gb), free in groups.items():
        if ga <= start and end <= gb:
            target_group = (ga, gb, free)
            break
    if target_group is None:
        fail("cannot find ext4 block group containing blocks %d..%d" % (start, end))
    ga, gb, free = target_group
    free_set = set(free)
    missing = [b for b in expected if b not in free_set]
    if missing:
        fail("target blocks are not free in ext4: %s" % missing[:8])

    lower = sorted(b for b in free_set if b < start)
    setb_cmd = "/tmp/uboot-env-setb.cmd"
    freeb_cmd = "/tmp/uboot-env-freeb.cmd"
    with open(setb_cmd, "w") as f:
        f.write("".join("setb %d\n" % b for b in lower))
    with open(freeb_cmd, "w") as f:
        f.write("".join("freeb %d\n" % b for b in lower))
    make_guard_source_file()
    print("group=%d..%d free=%d lower_marked=%d target=%d..%d" %
          (ga, gb, len(free), len(lower), start, end))

    p = run([DEBUGFS, "-w", "-f", setb_cmd, PART], timeout=120)
    if p.returncode != 0:
        fail("debugfs setb failed: %s" % (p.stderr or p.stdout).strip())
    p = run([DEBUGFS, "-w", "-R", "write %s %s" % (GUARD_SOURCE, GUARD_PATH), PART], timeout=120)
    out = (p.stdout or "") + (p.stderr or "")
    print(out.strip())
    if p.returncode != 0:
        fail("debugfs write guard file failed")
    got = guard_blocks()
    if got != expected:
        # Best-effort rollback before aborting; root is left read-only.
        run([DEBUGFS, "-w", "-R", "rm %s" % GUARD_PATH, PART], timeout=120)
        run([DEBUGFS, "-w", "-f", freeb_cmd, PART], timeout=120)
        fail("allocator returned blocks %s, expected %d..%d" % (got, start, end))
    p = run([DEBUGFS, "-w", "-f", freeb_cmd, PART], timeout=120)
    if p.returncode != 0:
        fail("debugfs freeb restore failed: %s" % (p.stderr or p.stdout).strip())
    got2 = guard_blocks()
    if got2 != expected:
        fail("guard file blocks changed after restore: %s" % got2)
    set_guard_immutable_offline()
    raw_write(start, bs, blob)
    os.sync()
    check = raw_read(start, bs, ENV_SIZE // bs)
    if check != blob:
        fail("raw readback mismatch md5=%s expected=%s" %
             (hashlib.md5(check).hexdigest(), hashlib.md5(blob).hexdigest()))
    print("RESERVE_OK blocks=%d..%d md5=%s" % (start, end, hashlib.md5(blob).hexdigest()))
    print("ROOT_LEFT_READONLY_NEED_POWER_CYCLE")


def update_existing_guard(path, bs, start, end, blob):
    if guard_blocks() != expected_blocks(start, end):
        fail("guard file does not own blocks %d..%d: %s" % (start, end, guard_blocks()))
    if not os.path.exists(path):
        fail("guard file exists in ext4 but path %s is not visible; reboot first" % path)
    if os.path.getsize(path) != ENV_SIZE:
        fail("guard file size mismatch: %d" % os.path.getsize(path))
    run(["chattr", "-i", path])
    with open(path, "r+b") as f:
        f.seek(0)
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())
    os.sync()
    if guard_blocks() != expected_blocks(start, end):
        fail("guard blocks changed while updating: %s" % guard_blocks())
    check = raw_read(start, bs, ENV_SIZE // bs)
    if check != blob:
        fail("raw readback mismatch md5=%s" % hashlib.md5(check).hexdigest())
    run(["chattr", "+i", path])
    print("ENV_UPDATE_OK blocks=%d..%d md5=%s" % (start, end, hashlib.md5(blob).hexdigest()))
    print("NO_REMOUNT_NEEDED; new env will be used on next boot/power-cycle")


def immutable_status(path):
    if not os.path.exists(path):
        return "NO"
    p = run(["lsattr", path])
    toks = p.stdout.strip().split()
    return "YES" if toks and "i" in toks[0] else "NO"


def cmd_check(bs, start, end):
    print("partition=%s start_bytes=%d blocksize=%d env_offset=%d target=%d..%d" %
          (PART, partition_start_bytes(), bs, ENV_OFFSET, start, end))
    exists = guard_exists()
    blocks = guard_blocks() if exists else []
    flags = inode_flags() if exists else None
    print("guard_exists=%s guard_blocks=%s immutable=%s inode_flags=%s" %
          (exists, blocks, immutable_status(GUARD_PATH),
           ("0x%x" % flags) if flags is not None else "N/A"))
    raw = raw_read(start, bs, ENV_SIZE // bs)
    kv, err = parse_env(raw)
    print("raw_md5=%s" % hashlib.md5(raw).hexdigest())
    if kv is None:
        print("ENV_ERROR:", err)
        return 1
    print("CRC_OK bootcmd=%s" % kv.get("bootcmd", ""))
    print("ba=%s" % kv.get("ba", ""))
    if not exists or blocks != expected_blocks(start, end):
        print("PROTECTION_NOT_ACTIVE")
        return 1
    print("PROTECTION_OK")
    return 0


def main():
    if os.geteuid() != 0:
        fail("must run as root")
    if not os.path.exists(PART):
        fail("partition %s not found" % PART)
    bs = fs_block_size()
    start, end = target_range(bs)
    if len(sys.argv) < 2 or sys.argv[1] not in ("check", "apply"):
        print(__doc__)
        raise SystemExit(2)
    if sys.argv[1] == "check":
        raise SystemExit(cmd_check(bs, start, end))
    if len(sys.argv) != 3:
        fail("usage: %s apply /path/to/env_new.bin" % sys.argv[0])
    env_path = sys.argv[2]
    blob = open(env_path, "rb").read()
    kv, err = parse_env(blob)
    if kv is None:
        fail("invalid env blob: %s" % err)
    print("env_blob_ok size=%d crc_ok=1 md5=%s" % (len(blob), hashlib.md5(blob).hexdigest()))
    if "/dev/%s" % block_device_name() not in open("/proc/mounts").read():
        fail("root filesystem is not backed by %s" % PART)

    if guard_exists():
        update_existing_guard(GUARD_PATH, bs, start, end, blob)
        return

    print("guard file not found; reserving blocks offline (root will become read-only)")
    remount_readonly()
    allocate_guard_offline(bs, start, end, blob)


if __name__ == "__main__":
    main()
