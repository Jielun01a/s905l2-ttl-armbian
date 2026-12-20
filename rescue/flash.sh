#!/bin/busybox sh
# ---- S905L2-B (gxlx p261) eMMC Armbian installer ----
set -x
URL=http://192.168.1.100:8000/armbian.img
IMG_BYTES=3686793216
IMG_MD5=278b66eba4f26bbfc7585d3f2157ef86
IMG_BLOCKS=$((IMG_BYTES / 512))

# locate eMMC: largest /dev/mmcblk* with size > 4 GB
DEV=""
BEST=0
for s in /sys/block/mmcblk*; do
  [ -r "$s/size" ] || continue
  n=${s##*/}
  sz=$(cat "$s/size")
  if [ "$sz" -gt "$BEST" ]; then BEST=$sz; DEV=/dev/$n; fi
done
echo ">>> eMMC device: $DEV  sectors=$BEST ($((BEST/2048)) MiB)"
[ -n "$DEV" ] || { echo "NO EMMC FOUND"; exit 1; }

# NOTE: keep existing /tmp backups if this script is re-run in the same boot
# (a retry after a failed download must NOT overwrite the good head.bin with eMMC data that is already partially overwritten)
if [ -s /tmp/head.bin ] && [ -s /tmp/mpt.bin ]; then
  echo ">>> STEP 1: reusing existing /tmp/head.bin + /tmp/mpt.bin from this boot"
else
  echo ">>> STEP 1: backup bootloader head (1MB) and MPT (1MB @36MB)"
  dd if=$DEV of=/tmp/head.bin bs=512 count=2048 || exit 1
  dd if=$DEV of=/tmp/mpt.bin bs=1M skip=36 count=1 || exit 1
fi
ls -la /tmp/head.bin /tmp/mpt.bin

echo ">>> STEP 2: download image and stream-write to $DEV  (this takes a few minutes)"
wget -O - "$URL" 2>/tmp/wget.log | dd of=$DEV bs=1M conv=fsync 2>/tmp/dd.log
RC=$?
echo ">>> download+dd finished rc=$RC"
tail -c 200 /tmp/dd.log
echo

echo ">>> STEP 3: verify md5 of written area"
M=$(dd if=$DEV bs=512 count=$IMG_BLOCKS 2>/dev/null | md5sum | cut -d' ' -f1)
echo ">>> md5 readback = $M   (expected $IMG_MD5)"
if [ "$M" = "$IMG_MD5" ]; then echo ">>> MD5 OK !!!"; else echo ">>> MD5 MISMATCH !!! NOT restoring bootloader, STOP."; exit 1; fi

echo ">>> STEP 4: restore bootloader head (0x200..1MB) and MPT"
dd if=/tmp/head.bin of=$DEV bs=512 skip=1 seek=1 conv=notrunc || exit 1
dd if=/tmp/mpt.bin of=$DEV bs=1M seek=36 conv=notrunc || exit 1
sync
echo ">>> STEP 5: show new MBR sector"
dd if=$DEV bs=512 count=1 2>/dev/null | hexdump -C | tail -4

echo "=============================================="
echo "  FLASH COMPLETE - type:  reboot"
echo "=============================================="