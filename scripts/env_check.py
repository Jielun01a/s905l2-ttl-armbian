#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os, paramiko, zlib, struct, base64, time

HOST = os.environ.get("BOX_IP", "192.168.1.100")
USER = os.environ.get("BOX_USER", "root")
PW = os.environ.get("BOX_PW", "your-password")


def main():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, 22, username=USER, password=PW, timeout=8, look_for_keys=False, allow_agent=False)

    def run(cmd, timeout=30):
        ch = c.get_transport().open_session(); ch.settimeout(timeout)
        ch.exec_command(cmd)
        o = b""
        t0 = time.time()
        while True:
            if ch.recv_ready():
                o += ch.recv(65536)
            if ch.exit_status_ready() and not ch.recv_ready():
                break
            if time.time() - t0 > timeout:
                break
            time.sleep(0.02)
        return o

    b = run("dd if=/dev/mmcblk2 bs=512 skip=1286144 count=128 2>/dev/null | base64 -w0")
    raw = base64.b64decode(b.strip())
    print('len', len(raw), 'crc_ok', (zlib.crc32(raw[4:]) & 0xffffffff) == struct.unpack('<I', raw[:4])[0])
    seg = raw[4:raw.find(b'\x00\x00', 4)]
    kv = dict(x.split(b'=', 1) for x in seg.split(b'\x00') if x)
    for k in (b'bootcmd', b'old_bootcmd', b'bootdelay', b'fdt_high', b'initrd_high'):
        print(k.decode(), '=', kv.get(k, b'').decode('latin1'))
    print('ba len', len(kv.get(b'ba', b'')), '\ns_boot =', kv.get(b's_boot', b'').decode('latin1'))
    print('ba =', kv.get(b'ba', b'').decode('latin1'))
    print('--- health ---')
    print(run('uptime; dmesg | grep -ci "I/O error"; ls -l /tmp/env_new.bin; ip -4 -br a').decode('latin1'))
    c.close()


if __name__ == '__main__':
    main()