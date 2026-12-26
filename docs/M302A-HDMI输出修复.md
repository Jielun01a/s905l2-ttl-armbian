# M302A HDMI 输出配置

> 设备：魔百和 M302A（S905L2-B / 2G+8G），Armbian 27.02.0，内核 6.18.68-ophub
> 结论：HDMI 正常输出 1920×1080，电视上直接显示 tty1 登录界面。盒子不再是纯无头设备。

## 一、需要改动的两处

| 位置 | 值 |
|---|---|
| dtb `/soc/hdmi-tx@c883a000` 的 compatible | `amlogic,meson-gxl-dw-hdmi` |
| U-Boot env 变量 `ba` 末尾 | `video=HDMI-A-1:1920x1080@60e`，且不带 `nomodeset` |

## 二、操作

```bash
cp -a /boot/dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb /boot/dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb.orig-hdmi
fdtput -t s /boot/dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb /soc/hdmi-tx@c883a000 compatible amlogic,meson-gxl-dw-hdmi
sync
```

bootargs：把 `config/bootargs.txt` 里 `ba` 的值末尾加 `video=HDMI-A-1:1920x1080@60e`、去掉 `nomodeset`，然后

```powershell
$env:BOX_IP="<盒子IP>"; $env:BOX_PW="<root密码>"
py scripts\env_craft.py write
py scripts\env_check.py
```

改完**整机断电重启**。

## 三、验收

```bash
grep -o 'video=[^ ]*' /proc/cmdline
cat /sys/class/drm/card0-HDMI-A-1/status /sys/class/drm/card0-HDMI-A-1/enabled
ls /dev/fb0
```

期望：`video=HDMI-A-1:1920x1080@60e`、`connected`、`enabled`、`/dev/fb0` 存在。`dmesg | grep -i hdmi` 能看到 `Detected HDMI TX controller v2.01a` 与 `[drm] forcing HDMI-A-1 connector on`。

## 四、注意事项

- 改完必须 `sync`：根分区是 `rootflags=data=writeback`，掉电会丢未同步的写入。
- `nomodeset` 必须去掉，否则内核不初始化 KMS，电视没有画面。
- 改的是 `/boot/dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb`（U-Boot 的 `fatload` 读的就是它），保留 `.orig-hdmi` 备份可回退。
