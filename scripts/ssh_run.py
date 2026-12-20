#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run a command on the Armbian box over SSH (paramiko).  usage: ssh_run.py "<cmd>" [timeout]"""
import sys, os, paramiko

HOST = os.environ.get("BOX_IP", "192.168.1.100")
USER = os.environ.get("BOX_USER", "root")
PW = os.environ.get("BOX_PW", "your-password")
CMD = sys.argv[1]
TIMEOUT = float(sys.argv[2]) if len(sys.argv) > 2 else 25.0

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
try:
    cli.connect(HOST, port=22, username=USER, password=PW, timeout=8, banner_timeout=8, auth_timeout=8,
                look_for_keys=False, allow_agent=False)
except Exception as e:
    print("CONNECT/AUTH FAIL:", repr(e))
    sys.exit(2)
tr = cli.get_transport()
ch = tr.open_session()
ch.settimeout(TIMEOUT)
ch.exec_command(CMD)
out = b""
err = b""
import time
t0 = time.time()
while True:
    if ch.recv_ready():
        out += ch.recv(65536)
    if ch.recv_stderr_ready():
        err += ch.recv_stderr(65536)
    if ch.exit_status_ready() and not ch.recv_ready() and not ch.recv_stderr_ready():
        break
    if time.time() - t0 > TIMEOUT:
        print("TIMEOUT after", TIMEOUT)
        break
    time.sleep(0.05)
print("rc=", ch.recv_exit_status() if ch.exit_status_ready() else "n/a")
print("---- stdout ----")
print(out.decode("utf-8", "replace"))
if err:
    print("---- stderr ----")
    print(err.decode("utf-8", "replace"))
cli.close()