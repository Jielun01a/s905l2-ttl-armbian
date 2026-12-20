#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""After flash.sh runs finish (queued resends from boot_run), the toybox/busybox `reboot`
had no effect because PID 1 is the shell.  Wait until the last queued re-run prints
FLASH COMPLETE and the shell sits at the prompt, then send `reboot -f` (real syscall)
and capture the whole boot console into armbian_boot.log."""
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import uboot_feed as uf

LOG = os.path.join(uf.BASE, "armbian_boot.log")
WAIT_MAX = 1500.0     # 25 min max waiting for queued runs to finish
CAPTURE = 420.0       # keep capturing this long after `reboot -f`


def main():
    uf.keep_awake()
    con = uf.Console()
    logf = open(LOG, "ab", buffering=0)
    logf.write(("\n===== wait_and_reboot start %s =====\n" % time.strftime("%Y-%m-%d %H:%M:%S")).encode())
    print("[%s] console open, waiting for queued flash.sh re-runs to finish..." % time.strftime("%H:%M:%S"), flush=True)

    buf = b""
    t0 = time.time()
    sent = False
    sent_at = 0.0
    idle_since = None
    last_note = 0.0
    while True:
        with con.lock:
            d = bytes(con.buf)
            con.buf.clear()
        now = time.time()
        if d:
            logf.write(d)
            buf = (buf + d)[-30000:]
            idle_since = None
        if not sent:
            cnt = buf.count(b"FLASH COMPLETE")
            at_prompt = buf.rstrip().endswith(b"~ #")
            if cnt >= 2 and at_prompt:
                if idle_since is None:
                    idle_since = now
                elif now - idle_since > 5.0:
                    con.write(b"reboot -f\r")
                    sent = True
                    sent_at = now
                    msg = "\n[%s] >>> SENT: reboot -f  (after %d FLASH COMPLETE in this session)\n" % (
                        time.strftime("%H:%M:%S"), cnt)
                    logf.write(msg.encode())
                    print(msg.strip(), flush=True)
            if now - last_note > 60:
                last_note = now
                note = "\n[%s] (wait_and_reboot watching, FLASH COMPLETE seen=%d, elapsed %.1f min)\n" % (
                    time.strftime("%H:%M:%S"), cnt, (now - t0) / 60)
                logf.write(note.encode())
            if now - t0 > WAIT_MAX:
                logf.write(b"\n===== wait_and_reboot: WAIT TIMEOUT, no reboot sent =====\n")
                print("WAIT TIMEOUT", flush=True)
                break
        else:
            if now - sent_at > CAPTURE:
                logf.write(b"\n===== wait_and_reboot: capture window over, exit =====\n")
                print("[%s] capture window over" % time.strftime("%H:%M:%S"), flush=True)
                break
        time.sleep(0.2)
    logf.close()
    con.close()


if __name__ == "__main__":
    main()