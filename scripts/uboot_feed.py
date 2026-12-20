#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
U-Boot (stock Amlogic gxl_p211_v1) memory feeder via TTL serial.
Feeds uImage kernel / uInitrd / dtb into RAM with `mm` and verifies each
chunk with U-Boot `crc32`, then issues `bootm`.

Usage examples:
  py uboot_feed.py probe
  py uboot_feed.py speedtest 0x01080000 C:/tmp/test.bin 16 0.0018
  py uboot_feed.py feedall
  py uboot_feed.py boot
"""
import sys, os, time, zlib, struct, threading, re, json

PORT = "COM7"
BAUD = 115200
PROMPT_RE = rb'gxl_p211_v1\s*#\s*$'
BASE = os.path.dirname(os.path.abspath(__file__))
PAYLOAD = r"D:\机顶盒刷机-未完成\Armbian-S905L2\ttl-boot"

# 注意：U-Boot v2015.01 的 zunzip 不支持 in-place 解压（压缩源与输出重叠会互相覆盖，
# 报 inflate() returned -3/-5）。kernel uImage 的 ih_load=0x01080000 是解压目标地址，
# 所以压缩数据本身必须放在别处：改放 0x07000000（0x07000000..0x08049c97）不与
# 输出 0x01080000..0x03a77000、dtb 0x05000000、initrd 0x06000000 冲突。
KERNEL_ADDR = 0x07000000   # uImage.kernel 压缩数据存放处（bootm 从那读头；ih_load 仍 0x01080000）
FDT_ADDR    = 0x05000000
INITRD_ADDR = 0x06000000
CHUNK = 64 * 1024          # bytes per mm session (must be multiple of 4)
DELAY_FILE = os.path.join(BASE, "feed_delay.txt")


def log(*a):
    print("[%s]" % time.strftime("%H:%M:%S"), *a, flush=True)


def keep_awake():
    """stop Windows from sleeping while a long feed runs"""
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    except Exception:
        pass


class Console:
    def __init__(self, port=PORT, baud=BAUD):
        import serial
        self.ser = serial.Serial(port, baud, timeout=0.05, write_timeout=10)
        try:
            self.ser.dtr = False
            self.ser.rts = False
        except Exception:
            pass
        self.buf = bytearray()
        self.lock = threading.Lock()
        self.running = True
        self.rx_total = 0
        self.t = threading.Thread(target=self._reader, daemon=True)
        self.t.start()

    def _reader(self):
        while self.running:
            try:
                n = self.ser.in_waiting
                data = self.ser.read(max(1, min(n if n else 1, 8192)))
            except Exception:
                time.sleep(0.05)
                continue
            if data:
                with self.lock:
                    self.buf += data
                    self.rx_total += len(data)
                    if len(self.buf) > 2_000_000:
                        self.buf = self.buf[-400_000:]

    def clear(self):
        with self.lock:
            self.buf = bytearray()

    def snap(self):
        with self.lock:
            return bytes(self.buf)

    def tail(self, n=64):
        with self.lock:
            return bytes(self.buf[-n:])

    def write(self, b):
        self.ser.write(b)

    def close(self):
        self.running = False
        try:
            self.ser.close()
        except Exception:
            pass

    def wait_re(self, regex, timeout=10.0, since=0):
        t0 = time.time()
        rx = re.compile(regex)
        while time.time() - t0 < timeout:
            s = self.snap()
            m = rx.search(s, since)
            if m:
                return m
            time.sleep(0.02)
        return None

    def wait_prompt(self, timeout=15.0):
        # find prompt at tail of buffer after last newline-ish
        t0 = time.time()
        while time.time() - t0 < timeout:
            s = self.snap()
            tail = s[-200:]
            if re.search(rb'gxl_p211_v1\s*#\s*$', tail) or re.search(rb'gxl_p211_v1\s*#\s*\r?\n?$', s[-300:]):
                return True
            time.sleep(0.02)
        return False


def sync_to_prompt(con, tries=3):
    """bring U-Boot to a clean command prompt"""
    for i in range(tries):
        con.clear()
        con.write(b"\r\n")
        if con.wait_prompt(3.0):
            log("at U-Boot prompt")
            return True
        time.sleep(0.5)
        con.write(b"\x03")
        if con.wait_prompt(2.0):
            log("at U-Boot prompt (after Ctrl-C)")
            return True
    return False


def run_cmd(con, cmd, timeout=8.0, tail=600):
    """send a line command, wait for prompt, return text output"""
    con.clear()
    con.write(cmd.encode() + b"\r\n")
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = con.snap()
        if re.search(rb'gxl_p211_v1\s*#\s*$', s[-300:]):
            txt = s.decode("utf-8", "replace")
            return txt
        time.sleep(0.03)
    return con.snap().decode("utf-8", "replace")


def crc32_uboot(con, addr, length):
    """ask U-Boot crc32 and parse result (retry a couple times)"""
    for attempt in range(3):
        out = run_cmd(con, "crc32 0x%08x 0x%x" % (addr, length), timeout=20.0)
        m = re.search(r'==>\s*([0-9a-fA-F]{8})', out)
        if m:
            return int(m.group(1), 16)
        log("crc32 parse retry:", repr(out[-200:]))
        time.sleep(0.5)
    return None


def feed_chunk(con, addr, data, delay):
    """feed one chunk via interactive `mm`, return True on success"""
    assert len(data) % 4 == 0
    nwords = len(data) // 4
    con.clear()
    con.write(("mm 0x%08x\r\n" % addr).encode())
    # wait for first address prompt e.g. "01080000:" (mm prints %08lx:)
    pat = rb'%08x\s*:' % addr
    if not con.wait_re(pat, timeout=8.0):
        log("  no mm prompt! got:", repr(con.snap()[-300:]))
        return False
    vals = struct.unpack("<%dI" % nwords, data)
    w = con.write
    buf = bytearray()
    t_next = time.perf_counter()
    for v in vals:
        buf += b"%08x\r\n" % v
        if len(buf) >= 512:
            w(bytes(buf)); buf.clear()
            t_next += delay * (len(buf) and 0 or 0)
        # pacing happens below in aggregate
    # simpler pacing loop: we send line by line using a deadline schedule
    return True  # replaced by feed_chunk_paced below


def _wait_mm_prompt(con, timeout=5.0):
    """wait until the U-Boot `mm` prompt (which ends with '? ') is the newest output"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if con.tail(8).rstrip().endswith(b'?'):
            return True
        time.sleep(0.001)
    return False


def feed_chunk_paced(con, addr, data, delay=0.0, progress_hook=None):
    """feed one chunk via interactive `mm`, one word per round-trip (flow controlled)"""
    assert len(data) % 4 == 0
    nwords = len(data) // 4
    con.clear()
    con.write(("mm 0x%08x\r" % addr).encode())
    if not _wait_mm_prompt(con, 8.0):
        log("  no mm prompt! got:", repr(con.snap()[-300:]))
        return False
    vals = struct.unpack("<%dI" % nwords, data)
    w = con.write
    for i, v in enumerate(vals):
        con.clear()
        w(b"%08x\r" % v)   # U-Boot readline ends a line on '\r'; a following '\n' would become an empty line and skip an address!
        if not _wait_mm_prompt(con, 5.0):
            log("  word %d/%d no prompt! tail=%r" % (i, nwords, con.tail(120)))
            return False
    # leave mm with a junk (non-hex) line
    con.clear()
    w(b"q\r")
    if not con.wait_prompt(8.0):
        log("  prompt not returned after mm! tail:", repr(con.snap()[-300:]))
        return False
    return True


def feed_region(con, name, path, addr, delay, chunk=CHUNK):
    data = open(path, "rb").read()
    pad = (-len(data)) % 4
    if pad:
        data += b"\x00" * pad
    total = len(data)
    log("feed %s: %s -> 0x%08x  %d bytes (%d chunks)" % (name, os.path.basename(path), addr, total, (total + chunk - 1) // chunk))
    # sanity: check first chunk written BEFORE (already fed?) - skip; just feed.
    pos = 0
    ci = 0
    while pos < total:
        part = data[pos:pos + chunk]
        c = zlib.crc32(part) & 0xffffffff
        for attempt in range(4):
            ok = feed_chunk_paced(con, addr + pos, part, delay)
            if not ok:
                log("  chunk %d: mm failed, resync" % ci)
                if not sync_to_prompt(con):
                    log("  LOST PROMPT")
                    return False
                continue
            got = crc32_uboot(con, addr + pos, len(part))
            if got == c:
                break
            log("  chunk %d mismatch: got %s want %08x (attempt %d) -> slowing down" % (ci, ("%08x" % got) if got is not None else None, c, attempt))
            delay *= 1.35
            save_delay(delay)
            con.clear()
            con.write(b"\x03"); time.sleep(0.2)
            if not sync_to_prompt(con):
                return False
        else:
            log("  chunk %d FAILED after retries" % ci)
            return False
        ci += 1
        pos += chunk
        if ci % 8 == 0 or pos >= total:
            log("  %s: %d/%d bytes (%.1f%%)  delay=%.4f ms/word" % (name, pos, total, 100.0 * pos / total, delay * 1000))
    log("feed %s DONE (delay %.4f ms/word)" % (name, delay * 1000))
    return True


def save_delay(d):
    try:
        open(DELAY_FILE, "w").write("%.6f" % d)
    except Exception:
        pass


def load_delay(default=0.0018):
    try:
        return float(open(DELAY_FILE).read().strip())
    except Exception:
        return default


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "probe"
    if cmd == "probe":
        con = Console()
        ok = sync_to_prompt(con)
        print("PROMPT:", ok)
        if ok:
            print(run_cmd(con, "version")[-300:])
        else:
            print("tail:", repr(con.snap()[-300:]))
        con.close()
        return

    if cmd == "speedtest":
        addr = int(sys.argv[2], 0)
        path = sys.argv[3]
        kb = int(sys.argv[4]) if len(sys.argv) > 4 else 16
        delay = float(sys.argv[5]) if len(sys.argv) > 5 else 0.0018
        data = open(path, "rb").read()[: kb * 1024]
        data += b"\x00" * ((-len(data)) % 4)
        con = Console()
        if not sync_to_prompt(con):
            print("NO PROMPT"); con.close(); return
        t0 = time.time()
        ok = feed_chunk_paced(con, addr, data, delay)
        t1 = time.time()
        c = zlib.crc32(data) & 0xffffffff
        got = crc32_uboot(con, addr, len(data)) if ok else None
        print("speedtest: ok=%s time=%.1fs  got=%s want=%08x  match=%s  delay=%.4fms" % (
            ok, t1 - t0, ("%08x" % got) if got is not None else None, c, got == c, delay * 1000))
        con.close()
        return

    if cmd == "feedall":
        keep_awake()
        delay = load_delay()
        con = Console()
        if not sync_to_prompt(con):
            print("NO PROMPT - abort"); con.close(); sys.exit(1)
        jobs = [
            ("dtb",    os.path.join(PAYLOAD, "meson-gxl-s905l2-x7-5g.dtb"), FDT_ADDR),
            ("initrd", os.path.join(PAYLOAD, "uInitrd.custom"),               INITRD_ADDR),
            ("kernel", os.path.join(PAYLOAD, "uImage.kernel"),                KERNEL_ADDR),
        ]
        for name, path, addr in jobs:
            ok = feed_region(con, name, path, addr, delay)
            if not ok:
                print("FEED FAILED at", name); con.close(); sys.exit(2)
        log("ALL REGIONS FED OK - ready to boot")
        con.close()
        return

    if cmd == "feedone":
        # py uboot_feed.py feedone <name> <path> <addr>   e.g. re-feed only initrd
        keep_awake()
        delay = load_delay()
        name, path, addr = sys.argv[2], sys.argv[3], int(sys.argv[4], 0)
        con = Console()
        if not sync_to_prompt(con):
            print("NO PROMPT - abort"); con.close(); sys.exit(1)
        ok = feed_region(con, name, path, addr, delay)
        con.close()
        print("FEEDONE %s %s" % (name, "OK" if ok else "FAILED"), flush=True)
        sys.exit(0 if ok else 2)

    if cmd == "boot":
        con = Console()
        if not sync_to_prompt(con):
            print("NO PROMPT - abort"); con.close(); sys.exit(1)
        print(run_cmd(con, "setenv bootargs console=ttyAML0,115200n8 no_console_suspend")[-200:])
        print(run_cmd(con, "setenv fdt_high 0xffffffffffffffff")[-200:])
        print(run_cmd(con, "setenv initrd_high 0xffffffffffffffff")[-200:])
        con.clear()
        con.write(("bootm 0x%08x 0x%08x 0x%08x\r\n" % (KERNEL_ADDR, INITRD_ADDR, FDT_ADDR)).encode())
        # stream output for 90s
        t0 = time.time()
        while time.time() - t0 < 90:
            s = con.snap()
            print(s[-4000:].decode("utf-8", "replace")[-800:], end="", flush=True)
            time.sleep(2)
            if b"INITRAMFS" in s:
                break
        con.close()
        return

    print("unknown cmd")


if __name__ == "__main__":
    main()
