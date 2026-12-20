#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootm the already-fed kernel/initrd/dtb, stream the serial console to boot_run.log,
and auto-drive the rescue initramfs: send `sh /flash.sh` when the banner appears and
`reboot` when FLASH COMPLETE appears."""
import sys, os, time, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import uboot_feed as uf

LOGPATH = os.path.join(uf.BASE, "boot_run.log")


def drain(con):
    with con.lock:
        b = bytes(con.buf)
        con.buf.clear()
    return b


def main():
    dur = float(sys.argv[1]) if len(sys.argv) > 1 else 4 * 3600
    after = float(sys.argv[2]) if len(sys.argv) > 2 else 180.0   # keep capturing N sec after `reboot` is sent
    uf.keep_awake()
    con = uf.Console()
    if not uf.sync_to_prompt(con):
        print("NO PROMPT"); sys.exit(1)

    pre = [
        "setenv bootargs console=ttyAML0,115200n8 no_console_suspend",
        "setenv fdt_high 0xffffffffffffffff",
        "setenv initrd_high 0xffffffffffffffff",
    ]
    for c in pre:
        out = uf.run_cmd(con, c)
        print("[pre]", c, "->", repr(out[-80:]))
    # sanity: confirm the fed images' CRCs before booting
    # (initrd is 0x0f8660? -> use the known length 1017436; kernel 17071960 not /4 so skip)

    con.clear()
    con.write(("bootm 0x%08x 0x%08x 0x%08x\r" % (uf.KERNEL_ADDR, uf.INITRD_ADDR, uf.FDT_ADDR)).encode())

    logf = open(LOGPATH, "ab", buffering=0)
    hdr = ("\n===== boot_run start %s =====\n" % time.strftime("%Y-%m-%d %H:%M:%S")).encode()
    logf.write(hdr)
    print("[%s] bootm sent, streaming..." % time.strftime("%H:%M:%S"), flush=True)

    t0 = time.time()
    buf = b""
    flash_sent = 0
    flash_sent_at = 0.0
    reboot_sent = False
    reboot_at = 0.0
    saw_md5_ok = False
    last_status = 0.0
    while time.time() - t0 < dur:
        d = drain(con)
        if d:
            logf.write(d)
            buf = (buf + d)[-20000:]

        now = time.time()
        if flash_sent == 0 and b"Run:  sh /flash.sh" in buf:
            time.sleep(2.0)  # let `exec sh` settle
            drain(con)
            con.write(b"sh /flash.sh\r")
            flash_sent += 1
            flash_sent_at = time.time()
            m = ("\n[%s] >>> SENT: sh /flash.sh\n" % time.strftime("%H:%M:%S")).encode()
            logf.write(m)

        # verify the script actually started (set -x prints "URL=...")
        if flash_sent and flash_sent < 4 and now - flash_sent_at > 20 and b"flash.sh" not in buf[-6000:]:
            con.write(b"sh /flash.sh\r")
            flash_sent += 1
            flash_sent_at = time.time()
            logf.write(("\n[%s] >>> RESENT: sh /flash.sh\n" % time.strftime("%H:%M:%S")).encode())

        if b"MD5 OK" in buf:
            saw_md5_ok = True
        if saw_md5_ok and not reboot_sent and b"FLASH COMPLETE" in buf:
            time.sleep(3.0)
            drain(con)
            con.write(b"reboot\r")
            reboot_sent = True
            reboot_at = time.time()
            logf.write(("\n[%s] >>> SENT: reboot\n" % time.strftime("%H:%M:%S")).encode())
            buf = b""

        if reboot_sent and now - reboot_at > after:
            logf.write(("\n[%s] >>> post-reboot capture window (%ds) over, exit\n" % (
                time.strftime("%H:%M:%S"), int(after))).encode())
            break

        if now - last_status > 600:
            last_status = now
            logf.write(("\n[%s] (boot_run still watching, elapsed %d min)\n" % (
                time.strftime("%H:%M:%S"), (now - t0) / 60)).encode())
        time.sleep(0.2)

    logf.write(b"\n===== boot_run timeout exit =====\n")
    logf.close()
    con.close()


if __name__ == "__main__":
    main()