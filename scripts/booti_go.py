#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""zImage@0x11000000, uInitrd@0x15000000, dtb@0x01000000 already fatloaded.
Send `booti ...` and capture the whole console stream to arbmian_go.log."""
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import uboot_feed as uf

LOG = os.path.join(uf.BASE, "armbian_go.log")
CAPTURE = float(sys.argv[1]) if len(sys.argv) > 1 else 300.0
CMD = sys.argv[2] if len(sys.argv) > 2 else "booti 0x11000000 0x15000000 0x01000000"


def main():
    uf.keep_awake()
    con = uf.Console()
    time.sleep(0.4)
    con.clear()
    logf = open(LOG, "ab", buffering=0)
    logf.write(("\n===== booti_go start %s =====\n" % time.strftime("%Y-%m-%d %H:%M:%S")).encode())
    con.write((CMD + "\r").encode())
    logf.write(("\n[%s] >>> SENT: %s\n" % (time.strftime("%H:%M:%S"), CMD)).encode())
    print("[%s] sent: %s, capturing %.0fs ..." % (time.strftime("%H:%M:%S"), CMD, CAPTURE), flush=True)
    t0 = time.time()
    last = 0.0
    while time.time() - t0 < CAPTURE:
        with con.lock:
            d = bytes(con.buf)
            con.buf.clear()
        if d:
            logf.write(d)
        now = time.time()
        if now - last > 30:
            last = now
            logf.write(("\n[%s] (capturing, %.0fs elapsed, total %d bytes)\n" % (
                time.strftime("%H:%M:%S"), now - t0, logf.tell())).encode())
        time.sleep(0.15)
    logf.write(b"\n===== booti_go capture over =====\n")
    logf.close()
    con.close()
    print("done", flush=True)


if __name__ == "__main__":
    main()