#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Send ONE line to the U-Boot console (COM7) and print everything that comes back.

Usage:
  py ttl_cmd.py "<command>" [-w SECONDS] [-q]
Does NOT try to sync / send any extra newline: just drains stale bytes, sends the
command line, then collects output for SECONDS (default 6).
Every exchange is appended to ttl_cmd.log.
"""
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import uboot_feed as uf

LOGPATH = os.path.join(uf.BASE, "ttl_cmd.log")


def main():
    args = sys.argv[1:]
    wait = 6.0
    quiet = False
    cmd = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-w":
            wait = float(args[i + 1]); i += 2; continue
        if a == "-q":
            quiet = True; i += 1; continue
        if cmd is None:
            cmd = a
        i += 1
    if cmd is None:
        print("usage: py ttl_cmd.py <command> [-w seconds]"); sys.exit(1)

    con = uf.Console()
    time.sleep(0.3)
    con.clear()
    con.write(cmd.encode("utf-8") + b"\r")   # U-Boot readline ends on \r
    t0 = time.time()
    while time.time() - t0 < wait:
        time.sleep(0.05)
    raw = con.snap()
    con.close()

    txt = raw.decode("utf-8", "replace").replace("\r", "\n")
    # collapse the echo of our own command at start if present
    with open(LOGPATH, "ab") as f:
        f.write(("\n===== [%s] cmd: %s (wait %ss) =====\n" % (time.strftime("%H:%M:%S"), cmd, wait)).encode("utf-8"))
        f.write(raw)
        f.write(b"\n")
    if not quiet:
        print("----- raw %d bytes -----" % len(raw))
        print(txt)
        tail = raw[-120:]
        print("----- tail-repr: %r" % tail)
        if b"gxl_p211_v1" in raw[-400:]:
            print(">>> prompt visible")


if __name__ == "__main__":
    main()