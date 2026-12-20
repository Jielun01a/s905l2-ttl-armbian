#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rebuild uInitrd.custom (v2): same kernel/initrd uImage wrapper, new cpio payload:
   - ./init       -> scratch/initrd2/init.new   (insmod mdio-mux-meson-gxl.ko before ip link up)
   - ./flash.sh   -> scratch/initrd2/flash.sh.new (keep /tmp head backup on retry)
   - ./mdio-mux-meson-gxl.ko  (extracted from armbian.img ext4 /lib/modules/6.18.68-ophub/kernel/drivers/net/mdio/)
"""
import os, sys, gzip, struct, zlib, time

BASE = os.path.dirname(os.path.abspath(__file__))
TTL = r"D:\机顶盒刷机-未完成\Armbian-S905L2\ttl-boot"
SRC = os.path.join(TTL, "uInitrd.custom")
OUT = os.path.join(TTL, "uInitrd.custom.v2")
KO = os.path.join(BASE, "scratch", "ko", "mdio-mux-meson-gxl.ko")
INIT_NEW = os.path.join(BASE, "scratch", "initrd2", "init.new")
FLASH_NEW = os.path.join(BASE, "scratch", "initrd2", "flash.sh.new")


def parse_uimage(b):
    f = struct.unpack(">7I4B32s", b[:64])
    keys = ["magic", "hcrc", "time", "size", "load", "ep", "dcrc", "os", "arch", "type", "comp", "name"]
    d = dict(zip(keys, f))
    return d


def pack_uimage(h):
    b = struct.pack(">7I4B32s", h["magic"], h["hcrc"], h["time"], h["size"], h["load"], h["ep"],
                    h["dcrc"], h["os"], h["arch"], h["type"], h["comp"], h["name"])
    return b


def parse_cpio(data):
    out = []
    p = 0
    while True:
        assert data[p:p + 6] == b"070701", ("bad magic", data[p:p + 6], p)
        hdr = data[p:p + 110]
        f = [int(hdr[6 + 8 * i: 6 + 8 * (i + 1)], 16) for i in range(13)]
        ino, mode, uid, gid, nlink, mtime, fsize, dmaj, dmin, rmaj, rmin, nsize, chk = f
        name = data[p + 110: p + 110 + nsize - 1].decode("latin1")
        q = p + 110 + nsize
        q = (q + 3) & ~3
        body = data[q:q + fsize]
        q2 = (q + fsize + 3) & ~3
        if name == "TRAILER!!!":
            break
        out.append(dict(name=name, ino=ino, mode=mode, uid=uid, gid=gid, nlink=nlink, mtime=mtime, body=body))
        p = q2
    return out


def build_cpio(entries):
    parts = []
    ino_ctr = max(e["ino"] for e in entries) + 1
    for e in entries:
        hdr = "070701" + "".join("%08x" % x for x in (
            e["ino"], e["mode"], e["uid"], e["gid"], e["nlink"], e["mtime"], len(e["body"]),
            0, 0, 0, 0, len(e["name"]) + 1, 0))
        nm = e["name"].encode("latin1") + b"\0"
        chunk = hdr.encode() + nm
        chunk += b"\0" * ((-len(chunk)) % 4)
        chunk += e["body"]
        chunk += b"\0" * ((-len(chunk)) % 4)
        parts.append(chunk)
    tr = ("070701" + "".join("%08x" % x for x in (0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 11, 0))).encode() + b"TRAILER!!!\0"
    tr += b"\0" * ((-len(tr)) % 4)
    parts.append(tr)
    return b"".join(parts)


def main():
    raw = open(SRC, "rb").read()
    h = parse_uimage(raw)
    print("orig header:", {k: (hex(v) if isinstance(v, int) and k in ("magic", "hcrc", "dcrc", "load", "ep") else v) for k, v in h.items()})
    # verify hcrc understanding
    hz = dict(h); hz["hcrc"] = 0
    calc = zlib.crc32(pack_uimage(hz)) & 0xffffffff
    print("orig hcrc=%08x calc=%08x match=%s" % (h["hcrc"], calc, calc == h["hcrc"]))
    gz = raw[64:64 + h["size"]]
    print("gz head:", gz[:4].hex(), "gz len:", len(gz))
    dc = zlib.crc32(gz) & 0xffffffff
    print("orig dcrc=%08x calc=%08x match=%s" % (h["dcrc"], dc, dc == h["dcrc"]))
    cpio = gzip.decompress(gz)
    print("cpio len:", len(cpio))
    ents = parse_cpio(cpio)
    for e in ents:
        print("  entry %-16r ino=%-4d mode=%o uid=%d gid=%d nlink=%d mtime=%d size=%d" % (
            e["name"], e["ino"], e["mode"], e["uid"], e["gid"], e["nlink"], e["mtime"], len(e["body"])))
    prefix = "./" if ents[0]["name"].startswith("./") else ""

    init_new = open(INIT_NEW, "rb").read()
    flash_new = open(FLASH_NEW, "rb").read()
    ko = open(KO, "rb").read()
    now = int(time.time())
    found_init = found_flash = False
    for e in ents:
        base = e["name"].split("/")[-1]
        if base == "init" and e["name"] in (prefix + "init", "init"):
            e["body"] = init_new; e["mtime"] = now; found_init = True
        elif base == "flash.sh":
            e["body"] = flash_new; e["mtime"] = now; found_flash = True
    assert found_init and found_flash, (found_init, found_flash)
    # add module at root
    newino = max(e["ino"] for e in ents) + 1
    ents.append(dict(name=prefix + "mdio-mux-meson-gxl.ko", ino=newino, mode=0o100644, uid=0, gid=0,
                     nlink=1, mtime=now, body=ko))

    newcpio = build_cpio(ents)
    newgz = gzip.compress(newcpio, compresslevel=9, mtime=0)
    print("new cpio len:", len(newcpio), "new gz len:", len(newgz))
    nh = dict(h)
    nh["time"] = now
    nh["size"] = len(newgz)
    nh["dcrc"] = zlib.crc32(newgz) & 0xffffffff
    nh["hcrc"] = 0
    nh["hcrc"] = zlib.crc32(pack_uimage(nh)) & 0xffffffff
    outb = pack_uimage(nh) + newgz
    open(OUT, "wb").write(outb)
    print("wrote", OUT, len(outb), "bytes")
    print("new header:", {k: (hex(v) if isinstance(v, int) and k in ("magic", "hcrc", "dcrc") else v) for k, v in nh.items()})
    # also a workspace copy
    open(os.path.join(BASE, "scratch", "uInitrd.custom.v2"), "wb").write(outb)


if __name__ == "__main__":
    main()
