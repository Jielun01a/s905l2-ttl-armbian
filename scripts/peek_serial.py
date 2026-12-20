#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only peek at COM7 serial console for N seconds, then exit."""
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import uboot_feed as uf

N = float(sys.argv[1]) if len(sys.argv) > 1 else 4.0
send = sys.argv[2].encode().decode("unicode_escape").encode("latin1") if len(sys.argv) > 2 else b""

con = uf.Console()
time.sleep(0.3)
with con.lock:
    con.buf.clear()
if send:
    con.write(send)
t0 = time.time()
data = b""
while time.time() - t0 < N:
    with con.lock:
        d = bytes(con.buf)
        con.buf.clear()
    data += d
    time.sleep(0.1)
con.close()
txt = data.decode("utf-8", "replace")
print("==== len=%d ====" % len(data))
print(txt[-4000:])
print("==== tailrepr ====")
print(repr(data[-200:]))