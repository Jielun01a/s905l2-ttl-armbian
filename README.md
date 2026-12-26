# S905L2-B 电视盒子（gxlx p261）TTL 串口救砖刷 Armbian 全记录

> 一台变砖的 S905L2-B 电视盒子（Amlogic **S905L2-B**，2G RAM + 8G eMMC），
> **不拆字库、不短接、不用 USB 烧录工具**，只靠 3 根 TTL 串口线，在原厂 U-Boot 命令行下
> 把救援内核灌进 RAM → 网络流式把 Armbian 写进 eMMC → 改写 U-Boot env 实现断电自动进 Armbian。
> 最终得到一个可 SSH 运行的 Armbian 轻 NAS，接上 HDMI 还能直接在电视上看控制台。

- 原厂 U-Boot 提示符：`gxl_p211_v1#`（Amlogic U-Boot v2015.01）
- 刷入系统：`Armbian_27.02.0_amlogic_s905l2_bookworm_6.18.68_server_2026.12.16.img`（ophub 构建，Debian bookworm，内核 6.18.68-ophub，aarch64）
- 结果：eMMC 引导、断电重启自动进 Armbian、SSH + Web 面板（Cockpit）+ Wi-Fi + **HDMI 电视输出**均可用
- HDMI 输出：**已修复可用**。dtb 里 HDMI 控制器 compatible 改成 `amlogic,meson-gxl-dw-hdmi`，bootargs 加 `video=HDMI-A-1:1920x1080@60e` 强制点亮连接器，实测 1080p 出画面（可看到 tty1 登录控制台），详见 [docs/M302A-HDMI输出修复.md](docs/M302A-HDMI输出修复.md)
- 后续补丁：① 板载 MT7668（Wi-Fi + 蓝牙）开机偶发同时失效的根因定位与确定性修复，见 [docs/M302A-WiFi蓝牙开机修复踩坑记录.md](docs/M302A-WiFi蓝牙开机修复踩坑记录.md)；② HDMI 输出修复，见 [docs/M302A-HDMI输出修复.md](docs/M302A-HDMI输出修复.md)

---

## 项目简介

家里有一台闲置的 S905L2-B 电视盒子（Amlogic S905L2-B，2G RAM + 8G eMMC），本来想废物利用，
照着网上教程自己用 U 盘刷机，结果刷砖了。后来查资料摸索出一套 TTL 串口救砖流程，把盒子救了回来，
刷上 Armbian（Debian 12 bookworm），并改造成一台轻 NAS：SSH 管理、Samba 共享、OpenList 下载机、
Cockpit 后台，以及一个手机友好的自建控制台；HDMI 也调通了，接电视就能看到登录控制台。
整个过程不拆字库、不短接、不用 USB 烧录工具，
只靠 3 根 TTL 串口线。

## 为什么做这个项目

- 盒子闲置着，网上学着自己用 U 盘刷机结果失败变砖，扔了可惜，干脆研究怎么把它救回来并变成低功耗的 Linux 小服务器/NAS；
- 不想拆字库、短接闪存或专门买 USB 烧录工具，于是选择了“原厂 U-Boot 串口 + RAM 救援系统”的救砖路线；
- 网上同类资料比较零散，把自己的踩坑和脚本整理成一套可复现的流程，方便同型号玩家参考。

## 配件清单（本项目实际使用）

| 配件 | 数量 | 说明 |
|---|---|---|
| S905L2-B 电视盒子 | 1 | Amlogic S905L2-B，2G RAM + 8G eMMC，12V 供电 |
| 3.3V USB-TTL 串口适配器 | 1 | 本项目用的是 STLink 的 VCP 串口（Windows 识别为 COM7） |
| 杜邦线 / 飞线 | 3 根 | GND、盒子 TX、盒子 RX，接 TTL 焊盘 |
| 电烙铁 + 焊锡 | 1 套 | 在 TTL 焊盘上飞线；焊完用万用表确认 GND 导通 |
| 万用表（通断档） | 1 | 排查虚焊/接线，本项目第一次失败就是 GND 虚焊 |
| 网线 | 1 | 救援系统阶段 PC 与盒子直连传镜像（百兆即可） |
| 12V 电源适配器 | 1 | 机顶盒原装电源 |
| Windows 电脑 | 1 | 跑 U-Boot 灌写脚本、HTTP 文件和 SSH 脚本（Python 3 + pyserial + paramiko） |
| 可选：WiFi / 手机 / 另一台电脑 | —— | 刷好后用于无线接入和访问手机控制台、Samba、OpenList |

> 总成本基本为零：利用闲置机顶盒和手头已有的串口/焊接工具即可。

---

## 0. 原理总览

```
 [Windows 笔记本]                                   [S905L2-B 盒子]
  py uboot_feed.py ──TTL 115200──► 原厂 U-Boot (gxl_p211_v1#)
                                     │  mm <addr>  逐字写入 RAM（每 64KB 用 crc32 校验）
                                     │  0x05000000 ← dtb
                                     │  0x06000000 ← uInitrd.custom（救援 initramfs）
                                     │  0x07000000 ← uImage.kernel（压缩数据，见坑点）
                                     ▼
                                   bootm 0x07000000 0x06000000 0x05000000
                                     │  启动救援 Linux（跑在内存里，不动 eMMC）
                                     │  insmod mdio-mux-meson-gxl.ko → eth0 通
                                     │  IP 192.168.1.250/24（静态）
 python -m http.server 8000  ◄──HTTP──  wget -O - http://<PC>:8000/armbian.img | dd of=/dev/mmcblk2
                                     │  回读 md5 校验 → 还原原厂 bootloader head / MPT
                                     ▼
                                   断电重启
                                     │
                                   原厂 U-Boot：读 eMMC 628MiB 处被改写的 env
                                     │  bootcmd: setenv bootargs ${ba}; run s_boot
                                     │  s_boot: fatload zImage/uInitrd/dtb → booti
                                     ▼
                                   Armbian (eMMC) → SSH / Cockpit / Wi-Fi / HDMI 控制台 …
```

核心思想：
1. 原厂 U-Boot 自带 `mm`（内存修改）和 `bootm`/`booti`，即使系统全砖，只要 U-Boot 和串口还活着就能救。
2. 不用动 eMMC 上任何东西，先用 RAM 里的救援系统跑起来，再通过网络把完整镜像写进 eMMC——写入过程可校验、可重来。
3. 最后改 U-Boot 环境变量（eMMC 固定偏移 628MiB 处的 64KB env 区），让原厂 U-Boot 以后开机直接 `booti` 启动 eMMC FAT 分区里的 Armbian 内核。

---

## 1. 硬件准备

| 项目 | 说明 |
|---|---|
| TTL 串口线 | 3.3V 电平 USB-TTL（本项目用的是 STLink 的 VCP，Windows 识别为 COM7） |
| 接线 | **交叉接**：GND↔GND、盒子 TX↔适配器 RX、盒子 RX↔适配器 TX。本项目飞线颜色：黄=GND、蓝=盒子 TX、绿=盒子 RX |
| 焊点 | 板子上的 TTL 焊盘（靠近 USB 口一侧，3 个孔）。**焊完一定用万用表/通断档确认 GND 真的通到板子地**——本项目第一次失败就是 GND 虚焊 |
| 串口参数 | 115200 8N1，无流控（pyserial 里 `dtr=False, rts=False`） |
| 网线 | 救援 initramfs 阶段要用有线网从 PC 下载镜像（百兆即可，实测 ~11MB/s） |
| 注意 | 串口同一时间只能被一个进程占用；传输前关掉一切串口终端工具 |

> 供电：机顶盒 12V 原装电源；传输期间别碰电源（本项目中途碰掉过电，好在 U-Boot 里 RAM 数据没丢，重来即可）。

---

## 2. 准备镜像与“救援三件套”

以 ophub 的 Armbian 镜像（`.img.gz`）为例，解压得到 `armbian.img`
（本例：3,686,793,216 字节，md5 `278b66eba4f26bbfc7585d3f2157ef86`）。

从镜像里取出三项：

| 文件 | 来源 | 大小（本例） | 用途 |
|---|---|---|---|
| `dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb` | FAT 分区 `/boot/dtb/amlogic/` | 41,110 B | 设备树（X7 5G 盒子 dtb，S905L2 通用） |
| `zImage` → 打包成 `uImage.kernel` | FAT 分区 `/boot/zImage` | 17,071,959 B | 内核（uImage 包装，`ih_load=0x01080000`） |
| `uInitrd` → 改造成 `uInitrd.custom` | FAT 分区 `/boot/uInitrd` | 1,019,624 B | 救援 initramfs（见下） |

### 2.1 救援 initramfs（uInitrd.custom）改了什么

原版 uInitrd 是 ophub 的普通开机 initrd，直接拿来救援有两个问题：
1. 没有网卡驱动模块 `mdio-mux-meson-gxl.ko`，GXL 内部 PHY 的 `eth0` 起不来；
2. 没有可交互 shell 和烧写脚本。

所以用 `scripts/repack_initrd.py` 解开 cpio，把下面三样塞进去重新打包（保留原内核/uImage 包装头）：

- `bin/busybox`（静态 busybox，提供 sh/wget/dd/md5sum/ip/insmod…）
- `init`（见 `rescue/init`）：挂 proc/sys/dev，`insmod /mdio-mux-meson-gxl.ko`，拉起 `eth0`
  静态 IP `192.168.1.250/24`、默认路由 `192.168.1.1`，打印提示后 `exec sh` 进入交互 shell。
- `flash.sh`（见 `rescue/flash.sh`）：烧写脚本（见第 5 节）。
- `mdio-mux-meson-gxl.ko`：从 armbian.img 的 ext4 分区
  `/lib/modules/6.18.68-ophub/kernel/drivers/net/mdio/mdio-mux-meson-gxl.ko` 提取。

> `repack_initrd.py` 里的 `KO/INIT_NEW/FLASH_NEW/TTL` 路径改成自己的即可。

### 2.2 在 PC 上起 HTTP 服务

```powershell
# PC 的局域网 IP 假设是 192.168.1.100（脚本里对应位置要改成你自己的 IP）
py -u -m http.server 8000 --bind 0.0.0.0 --directory D:\armbian
```

### 2.3 修改脚本里的路径/地址

| 脚本 | 需要改的常量 |
|---|---|
| `scripts/uboot_feed.py` | `PORT`（COM 口）、`PAYLOAD`（三件套所在目录） |
| `scripts/boot_run.py` | 无（复用 uboot_feed 的串口） |
| `scripts/env_tool.py` / `env_craft.py` / `env_check.py` / `scripts/ssh_run.py` | 不用改文件：通过环境变量 `BOX_IP` / `BOX_USER` / `BOX_PW` 传入盒子地址、用户名、密码（默认占位 `192.168.1.100` / `root` / `your-password`） |
| `rescue/flash.sh` | `URL`（PC 上的 HTTP 地址）、`IMG_BYTES`、`IMG_MD5` |
| `rescue/init` | 静态 IP（默认 `192.168.1.250/24`，网关 `192.168.1.1`） |

---

## 3. 进入原厂 U-Boot

1. 接好 TTL，打开串口（115200）。
2. 给盒子上电，在启动过程中**按回车/Ctrl-C 打断**，看到 `gxl_p211_v1#` 即进入 U-Boot 命令行。
3. 常用检查命令：

```
gxl_p211_v1# version
gxl_p211_v1# mmc list          # 列出 mmc 设备（SDIO Port B:0 / SDIO Port C:1）
gxl_p211_v1# mmc dev 1         # 选中 eMMC（必须切换后 mmcinfo 才认识，默认 dev 0）
gxl_p211_v1# mmcinfo           # 应看到 7.3GiB eMMC
gxl_p211_v1# crc32 0x05000000 0x100   # 校验 RAM 数据
```

---

## 4. 串口把三件套灌进 RAM

U-Boot 里没有网络下载（原厂无 tftp/usb 可用），只能用自带的 `mm`（memory modify）走串口逐字写内存。

### 4.1 地址规划（**关键**）

| 载荷 | 地址 | 大小 |
|---|---|---|
| dtb | `0x05000000` | 41 KB |
| uInitrd.custom | `0x06000000` | 1.02 MB |
| uImage.kernel（压缩数据） | **`0x07000000`** | 17.07 MB |

> ⚠️ **坑：U-Boot v2015.01 的 zunzip 不能原地解压。** uImage 里的 `ih_load = 0x01080000` 是解压目标地址，
> 如果直接把 uImage 丢在 `0x01080000`，解压过程中压缩源和输出重叠会互相覆盖，报 `inflate() returned -3/-5`。
> 所以 uImage 的压缩数据放在 `0x07000000`（和 0x01080000~0x03a77000 的解压目标完全不重叠），`bootm` 照常从那里读 uImage 头。

### 4.2 `mm` 的喂数据协议（`scripts/uboot_feed.py` 实现）

```
mm 0x07000000\r
# U-Boot 回显当前地址提示： 07000000:
01234567\r            ← 每行一个 32 位小端字，8 位十六进制；必须是 \r 结尾（\r\n 里的空行会跳地址！）
# 每行后 U-Boot 打印下一个地址并等输入，以 `? ` 结尾 → 用它做流控（等一问一答）
...
q\r                   ← 非十六进制字符退出 mm
crc32 0x07000000 0x10000   ← 每块 64KB 写入后立刻校验，返回 `==> xxxxxxxx`
```

`uboot_feed.py` 的要点：
- 每块 64KB（32 位对齐），写一块 → `crc32` 校验 → 不符则自动重试并调大 word 间延迟（自适应）；
- 延迟保存在 `feed_delay.txt`，实测稳定在 ~1.8ms/word；
- 校验失败的 chunk 会 Ctrl-C 回提示符重来；整个过程可断点重参与；
- **速度很慢**：115200 下实测约 1 KB/s 出头，18 MB 载荷要跑 **4~5 小时**（建议挂机过夜，脚本会调用 `SetThreadExecutionState` 阻止 Windows 休眠）；
- 刷新 `feedall.log` 既有日志，断网/断电后先看日志确认已喂到哪，再 `feedone <name> <path> <addr>` 补喂单个区域。

```powershell
py uboot_feed.py probe                    # 探一下在不在 U-Boot 提示符
py uboot_feed.py speedtest 0x01080000 C:/tmp/test.bin 16 0.0018   # 小文件测速/测延迟
py uboot_feed.py feedone dtb    payload\meson-gxl-s905l2-x7-5g.dtb 0x05000000
py uboot_feed.py feedone initrd payload\uInitrd.custom             0x06000000
py uboot_feed.py feedone kernel payload\uImage.kernel              0x07000000
# 或者一次全喂（按 dtb → initrd → kernel 顺序）：
py uboot_feed.py feedall
```

三块喂完后：

```
setenv bootargs console=ttyAML0,115200n8 no_console_suspend
setenv fdt_high 0xffffffffffffffff
setenv initrd_high 0xffffffffffffffff
bootm 0x07000000 0x06000000 0x05000000
```

（`scripts/boot_run.py` 会自动发上面这些 + `bootm`，并持续把串口输出存进 `boot_run.log`。）

---

## 5. 救援系统里烧写 eMMC

`bootm` 后串口看到救援 initramfs 的 banner（`GXLX S905L2-B RESCUE INITRAMFS v2`），
它已经 `insmod` 好网卡驱动、配好 `eth0 = 192.168.1.250/24`，并在 shell 里等你。

```sh
sh /flash.sh
```

`boot_run.py` 会自动检测 banner 并发 `sh /flash.sh`，看到 `MD5 OK` + `FLASH COMPLETE` 后自动发 `reboot`。

`rescue/flash.sh` 做了什么（完整脚本见文件）：

1. **找 eMMC**：遍历 `/sys/block/mmcblk*` 取容量最大的 → `/dev/mmcblk2`；
2. **备份**（只备份一次，存在 `/tmp`，防止重跑脚本时把已部分覆盖的盘当备份）：
   - `head.bin`：eMMC 前 1 MB（`dd bs=512 count=2048`）——原厂 bootloader 头部；
   - `mpt.bin`：偏移 36 MB 处 1 MB（`dd bs=1M skip=36 count=1`）——Amlogic 分区表 MPT；
3. **流式写入**：`wget -O - "$URL" | dd of=/dev/mmcblk2 bs=1M conv=fsync`
   （边下边写，不占内存；百兆网实测 ~11 MB/s，3.69 GB 约 7 分钟）；
4. **回读校验**：`dd if=$DEV bs=512 count=$IMG_BLOCKS | md5sum` 与镜像 md5 比对，
   不一致直接停机、**不还原 bootloader**（保证还能重来）；
5. **还原 head 和 MPT**：
   - `dd if=/tmp/head.bin of=$DEV bs=512 skip=1 seek=1 conv=notrunc` ← 注意 `skip=1`：**保留新镜像的 MBR（第 0 扇区）**，只还原 0x200 之后的原厂 bootloader 头；
   - `dd if=/tmp/mpt.bin of=$DEV bs=1M seek=36 conv=notrunc` ← 还原 Amlogic MPT；
6. `sync` + hexdump MBR + 打印 `FLASH COMPLETE`。

> 小坑：initramfs 里 pid 1 就是 `/bin/sh`，busybox 的 `reboot` 只发信号给 PID 1 并不真正重启，
> 要发 `reboot -f`（直接 reboot syscall）；本项目因此多触发了一次看门狗重跑 `flash.sh`，
> 因为脚本对 `/tmp` 备份做了“已存在就复用”的保护，重跑一遍完全无损，最后同样 MD5 OK。

---

## 6. 重启验证 + 写入持久自动引导

### 6.1 首次启动验证（手动）

断电重启（或 U-Boot 里 `reset`）回到 `gxl_p211_v1#`：

```
gxl_p211_v1# mmc dev 1
gxl_p211_v1# fatls mmc 1:1
  能看到 zImage、uInitrd、dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb
gxl_p211_v1# fatload mmc 1:1 0x11000000 zImage
gxl_p211_v1# fatload mmc 1:1 0x15000000 uInitrd
gxl_p211_v1# fatload mmc 1:1 0x01000000 dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb
gxl_p211_v1# booti 0x11000000 0x15000000 0x01000000
```

启动后首次登录会自动把根分区扩容到整个 eMMC（6.8G），eth0 走 DHCP，SSH 开在 22（Armbian 默认账号 `root`，默认密码 `1234`，首次登录后请立即修改）。
脚本 `scripts/booti_go.py` 可以一键发上面这条 `booti` 并把后续启动日志抓进 `armbian_go.log`。
若提示内核找不到根分区，可先 `setenv bootargs "root=UUID=<ext4-uuid> rootwait rw rootfstype=ext4 console=ttyAML0,115200n8 console=tty0"` 再 `booti`。

### 6.2 改写 U-Boot env 实现“断电自动进 Armbian”

原厂 U-Boot 的环境变量区在 **eMMC 偏移 0x27400000（628 MiB）**，大小 **64 KiB（128 扇区）**。
格式（Amlogic 老 U-Boot）：

```
偏移 0x00: uint32 小端 CRC32 —— 对随后 0xFFFC 字节（整块 64KB 去掉 4 字节头）算 zlib.crc32
偏移 0x04: NUL 分隔的 key=value 字符串（key=value\0key=value\0...）
结尾:      双 NUL（\0\0），其余补 0x00
```

`scripts/env_tool.py fetch` 先 dump 原 env 并确认 CRC 算法（`crc32(raw[4:65536]) == u32le(raw[:4])`）。

`scripts/env_craft.py` 在保留原变量（含原 `bootcmd`，另存为 `old_bootcmd`）的基础上改/加：

| 变量 | 值 |
|---|---|
| `bootcmd` | `setenv bootargs ${ba}; run s_boot` |
| `old_bootcmd` | 原值 `run storeboot`（原厂内核引导，作回退） |
| `ba` | 完整 bootargs（`root=UUID=<ext4-uuid> rootflags=data=writeback rw rootwait rootfstype=ext4 console=ttyAML0,115200n8 console=tty0 no_console_suspend consoleblank=0 fsck.fix=yes fsck.repair=yes net.ifnames=0 max_loop=128 cgroup_enable=cpuset cgroup_memory=1 cgroup_enable=memory swapaccount=1 plymouth.enable=0 video=HDMI-A-1:1920x1080@60e`）<br>注意：**不要带 `nomodeset`**；`video=` 的作用见第 7 节 HDMI 行 |
| `s_boot` | `if fatload mmc 1:1 0x11000000 zImage; then fatload mmc 1:1 0x15000000 uInitrd; fatload mmc 1:1 0x01000000 dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb; booti 0x11000000 0x15000000 0x01000000; else run old_bootcmd; fi` |
| `bootdelay` | `0` |
| `fdt_high` / `initrd_high` | `0xffffffffffffffff` |

> ⚠️ 原厂 `preboot` 会 `run storeargs` 把 `bootargs` 重新覆盖回原厂值，所以 `bootcmd` 开头必须先
> `setenv bootargs ${ba}`，再 `run s_boot`。
> 完整示例见 `config/uboot-env.txt`、`config/bootargs.txt`。

写入流程（`env_craft.py write`）：

1. 本地生成 `env_new.bin`（65536 B，含正确 CRC），gzip+base64 经 SSH 传到盒子 `/tmp/env_new.bin`，md5 校验；
2. 上传并运行 `scripts/protect_uboot_env.py apply /tmp/env_new.bin`：
   - 628MiB 位于 ext4 根分区 `/dev/mmcblk2p2` 内部。该分区从 eMMC 扇区 1056768（516MiB）开始，
     换算到 4KiB block 后，628MiB 正好对应 **28672–28687 共 16 块（64KiB）**；
   - 这些块在镜像刚刷好时是**空闲块**。如果只把 env 裸写到 628MiB，之后系统运行/ext4 分配空闲块时，
     可能把这些块分配给普通文件并覆盖 env → U-Boot CRC 校验失败 → 回退到原厂默认 env
     （`bootcmd=run storeboot`）→ 电源灯亮但不再自动进 Armbian，TTL 停在 `gxl_p211_v1#`；
   - 所以保护脚本会：先把 ext4 中目标块之前的空闲块临时标记已用 → 用 `debugfs` 创建固定文件
     `/uboot-env-reserved.bin` 让它精确占用 28672–28687 → 恢复临时标记 → 给文件设置 `immutable`
     标志（首次离线预留直接写入 inode flag；后续原地更新用 `chattr -i` / `chattr +i`）→
     把 env 写入这 16 块，并回读校验原始 628MiB 区和文件 md5；
   - 首次预留需要根分区只读：脚本会自动卸载 `/boot`、停止常见写日志服务并 `mount -o remount,ro /`；
     完成后根分区保持只读，**必须整机断电重启一次**，重启后 `/boot` 和根分区会自动恢复读写；
   - 之后再次运行 `protect_uboot_env.py apply` 时（保护文件已存在），会直接在原文件上原地更新 env，
     不需要再改只读，也不需要手动 `dd` 裸写 `/dev/mmcblk2`；
3. 回读校验：`env_check.py` 解析 CRC 和键值，确认 `bootcmd/old_bootcmd/ba/s_boot` 均在；
   重启后运行 `python3 protect_uboot_env.py check`，应显示 `PROTECTION_OK`；
4. 之后**整机断电重启**验证：不接串口/不按键，盒子自动从 eMMC 进 Armbian（已多次验证）。

> ⚠️ 不要再按旧做法只执行 `dd if=env_new.bin of=/dev/mmcblk2 seek=1286144 ...` 就结束：那只是把 env 放进
> ext4 的空闲块里，等于把坑留给未来的自己。任何重装/重写 env 操作后都必须确认
> `/uboot-env-reserved.bin` 仍占用 28672–28687 且带 `immutable`（`lsattr /uboot-env-reserved.bin` 有 `i`）。
> 如果盒子已经出现“不自动启动、TTL 回到 `gxl_p211_v1#`、`printenv bootcmd=run storeboot`、但 FAT 里的
> `zImage/uInitrd/dtb` 都在”，就是踩了这个坑：按第 4 节重新进救援系统（或用 TTL `/boot` 文件引导），
> 再生成 env 并运行 `protect_uboot_env.py` 固定占块。

---

## 7. 装好后的收尾配置（可选）

| 项目 | 做法 |
|---|---|
| 固定有线 MAC（原厂没有 MAC，每次开机随机 → DHCP 换 IP） | `nmcli con mod "Wired connection 1" 802-3-ethernet.cloned-mac-address <MAC>`，再 `nmcli con up ...` |
| 无线 Wi-Fi | 板载 MT76x8（`wlan0`）：`nmcli dev wifi connect "<SSID>" password "<pass>" ifname wlan0`；NM 默认有线 priority -999、Wi-Fi 0，即 Wi-Fi 优先、有线兜底 |
| 板载 MT7668 开机初始化（Wi-Fi + 蓝牙） | 不要依赖内核开机早期自动 probe：用 `mt7668-init.service` 延迟初始化，先通过 `d0070000.mmc` 的 unbind/bind 做一次 pwrseq 复位，再按“先蓝牙、后 Wi-Fi”加载驱动，并把监管域设为 `CN`；完整根因、配置和验收方法见 [docs/M302A-WiFi蓝牙开机修复踩坑记录.md](docs/M302A-WiFi蓝牙开机修复踩坑记录.md) |
| 手机连盒子蓝牙（临时可配对） | 盒子蓝牙默认 `Discoverable: no / Pairable: no`（BlueZ 无桌面默认，长期开机更安全，所以手机搜不到它）。要连新设备时在手机控制台 `http://<盒子IP>/` 的蓝牙卡片点「开启临时配对」：后台用常驻 `bluetoothctl` 注册 `NoInputNoOutput` agent 自动接受配对，并打开 `discoverable/pairable` 120 秒，页面倒计时，到点或点「提前关闭」自动恢复不可发现；重启后同样默认关闭。实现见 `postinstall/portal/` |
| Web 管理面板 | `apt install cockpit cockpit-system cockpit-storaged`；Debian 版默认禁 root：把 `/etc/cockpit/disallowed-users` 里的 `root` 注释掉；访问 `https://<IP>:9090` |
| Debian apt 源慢 | `/etc/apt/sources.list.d/debian.sources` 中 `deb.debian.org` → 国内镜像（如 `mirrors.nju.edu.cn`） |
| SSH 单命令执行 | `scripts/ssh_run.py "<cmd>"`（paramiko；地址/密码用环境变量 `BOX_IP`、`BOX_PW` 指定，默认是占位值 `192.168.1.100` / `your-password`） |
| HDMI 接电视看控制台 | dtb 用 `fdtput` 把 `/soc/hdmi-tx@c883a000` 的 compatible 改成 `amlogic,meson-gxl-dw-hdmi`（原文件备份成 `.orig-hdmi`），bootargs 末尾加 `video=HDMI-A-1:1920x1080@60e` 并去掉 `nomodeset`；重启后 `card0-HDMI-A-1` 为 `connected`、`enabled`，`fb0` 出现，tty1 登录界面直接显示在电视上。完整过程见 [docs/M302A-HDMI输出修复.md](docs/M302A-HDMI输出修复.md) |
| 串口只读偷看 | `scripts/peek_serial.py <秒>` |
| 轻 NAS 扩展（Samba / OpenList / 蒲公英 / 手机控制台） | 见 `postinstall/`，含配置示例、服务单元和一键安装脚本，详见 `postinstall/README.md` |

> 另外 4 个 SSH 脚本（`env_tool.py` / `env_craft.py` / `env_check.py` / `ssh_run.py`）已统一改为读取 `BOX_IP`、`BOX_USER`、`BOX_PW`（默认 `192.168.1.100` / `root` / `your-password`），不修改脚本也能用环境变量运行。

---

## 8. 已知问题 / 踩坑清单

| 现象 | 原因 / 解决 |
|---|---|
| 串口完全没输出 | TX/RX 没交叉、GND 虚焊（本项目真实踩过：GND 线是通的但焊接点没接到板上）、波特率不对 |
| `mmcinfo` 认不到 eMMC | 必须先 `mmc dev 1`；`mmc list` 里的 SDIO Port C 才是 eMMC |
| `mm` 灌数据偶尔错位/报错 | 每行必须只跟 `\r`，不能 `\r\n`（空行会让 mm 跳地址）；靠 crc32 每块校验 + 自适应延迟重试 |
| `bootm` 后 `inflate() returned -3/-5` | U-Boot v2015.01 zunzip 不支持原地解压，kernel 压缩数据必须放 `0x07000000` 而非 `0x01080000` |
| 救援系统里没有 eth0 | 缺 `mdio-mux-meson-gxl.ko`（GXL 内部 PHY mux 驱动），打进 initramfs 并 `insmod` |
| 写完 eMMC 后卡住/重复烧 | 救援 initramfs 的 pid 1 是 sh，busybox `reboot` 无效，用 `reboot -f`；flash.sh 复用 `/tmp` 备份所以重跑也无损 |
| 改完 env 重启没生效 / bootargs 被改回 | 原厂 `preboot` 会 `run storeargs` 覆盖 bootargs，bootcmd 里先 `setenv bootargs ${ba}` |
| 运行一段时间或断电后不自动进 Armbian，电源灯亮，TTL 停在 `gxl_p211_v1#`，`printenv bootcmd` 变成 `run storeboot` | **628MiB 的 U-Boot env 区落在 ext4 根分区内部（4KiB block 28672–28687），这些块最初是空闲块**；系统写盘/ext4 分配空闲块时覆盖了 env，CRC 失效后 U-Boot 回退原厂默认 env。解决：按第 6.2 节用 `scripts/protect_uboot_env.py` 让 `/uboot-env-reserved.bin` 永久占住这 16 块并设置 `immutable`，再重写 env |
| 电视上一直没有画面，`/sys/class/drm` 只有 `card0-Composite-1`（unknown）+ `renderD128`，看不到 `HDMI-A 1` 被点亮 | 两件事要同时满足：① DT 里 `/soc/hdmi-tx@c883a000` 的 compatible 必须是 `amlogic,meson-gxl-dw-hdmi`（用 `amlogic,meson-g12a-dw-hdmi` 会报 `Unsupported HDMI controller (0df0:ad:ba)`）；② bootargs 里要有 `video=HDMI-A-1:1920x1080@60e`，且**不能**带 `nomodeset`。改对后 dmesg 出现 `Detected HDMI TX controller v2.01a` + `bound c883a000.hdmi-tx` + `[drm] forcing HDMI-A-1 connector on`，`card0-HDMI-A-1` 变 `connected`/`enabled`、`/dev/fb0` 出现，电视直接显示 tty1 登录界面。做法见 [docs/M302A-HDMI输出修复.md](docs/M302A-HDMI输出修复.md) |
| 已修好 HDMI 后又动过 dtb / bootargs，画面再次消失 | 改完 dtb 必须确认 `fdtget <dtb> /soc/hdmi-tx@c883a000 compatible` 返回值、`/proc/cmdline` 里 `video=` 还在且没有 `nomodeset`；这三项任一项丢了都会回到“无画面”，排查命令见 `docs/M302A-HDMI输出修复.md` |
| 开机偶发 Wi-Fi 和蓝牙同时挂掉（`mt76x8: nicRxWaitResponse: RX ERROR`、`Invalid bt type 0x80`、`Opcode 0x0c03 failed: -110`） | 根因不是天线/固件/驱动缺失，而是 MT7668 开机早期 probe 时序不对 + 驱动重载不能给芯片真正掉电复位 + Wi-Fi/蓝牙加载顺序不对 + 默认 `country 00`（发射功率 0 dBm）。修复：延迟初始化、`d0070000.mmc` unbind/bind 触发 pwrseq 复位、先 BT 后 Wi-Fi、`iw reg set CN`；详见 [docs/M302A-WiFi蓝牙开机修复踩坑记录.md](docs/M302A-WiFi蓝牙开机修复踩坑记录.md) |
| 每次开机 IP 都变 | 无出厂 MAC 随机生成，用 NetworkManager `cloned-mac-address` 固定 |
| Cockpit 用 root 登录报“用户名或密码错误” | Debian 默认把 root 写进 `/etc/cockpit/disallowed-users`，删掉该行 |
| 盒子上 `reboot` 在某些自动化工具里被拦 | 若用带安全策略的 Agent/终端，重启命令可能被平台拦截，需手动断电或换普通终端 |

---

## 9. 仓库文件说明

```
s905l2-ttl-armbian/
├── README.md                  # 本文
├── LICENSE                    # MIT 许可证
├── docs/
│   ├── M302A-WiFi蓝牙开机修复踩坑记录.md  # 板载 MT7668 Wi-Fi/蓝牙开机修复全过程与踩坑
│   └── M302A-HDMI输出修复.md              # HDMI 出画面的完整做法（compatible + video= 参数）
├── config/
│   ├── bootargs.txt           # 救援阶段 & 持久 bootargs
│   └── uboot-env.txt          # 写入 U-Boot env 的变量（bootcmd/ba/s_boot/...）
├── rescue/
│   ├── init                   # 救援 initramfs 的 /init（insmod mdio-mux、配静态 IP、exec sh）
│   └── flash.sh               # 救援系统里的 eMMC 烧写脚本（备份 head/MPT → wget|dd → md5 → 还原）
├── scripts/
│   ├── uboot_feed.py          # 核心：TTL 经 U-Boot `mm` 灌 dtb/initrd/kernel 到 RAM + crc32 校验 + bootm
│   ├── boot_run.py            # bootm 后持续抓串口，自动发 sh /flash.sh、FLASH COMPLETE 后发 reboot
│   ├── booti_go.py            # 发一条 booti（zImage/uInitrd/dtb 从 eMMC FAT 加载后）并抓启动日志
│   ├── ttl_cmd.py             # 向 U-Boot 串口发一条命令并打印回显
│   ├── peek_serial.py         # 只读监听串口 N 秒
│   ├── wait_and_reboot.py     # 兜底：等排队的 flash.sh 跑完后发 reboot -f 并抓启动日志
│   ├── repack_initrd.py       # 把 busybox/init/flash.sh/mdio-mux ko 打进 uInitrd → uInitrd.custom
│   ├── env_tool.py            # 经 SSH dump eMMC 628MiB 处 64KB env、分析 CRC/键值
│   ├── env_craft.py           # 生成新 env（bootcmd/ba/s_boot/old_bootcmd）→ 上传 → 调用 protect_uboot_env.py
│   ├── protect_uboot_env.py   # 在 ext4 中用 immutable 文件固定占用 28672–28687 块，安全写入 env 并校验
│   ├── env_check.py           # 回读校验 env CRC 与键值
│   └── ssh_run.py             # 经 SSH 在盒子上跑单条命令（paramiko）
└── postinstall/               # 刷好 Armbian 之后的可选扩展（轻 NAS 四件套）
    ├── README.md              # Samba / OpenList / 蒲公英 / 手机控制台 安装说明
    ├── samba/
    │   ├── smb.conf.example   # Samba 共享配置示例（/srv/nas → 共享名 nas）
    │   └── install_samba.sh   # 一键安装 Samba + 共享目录
    ├── openlist/
    │   ├── openlist.service   # systemd 服务单元（端口 5244）
    │   └── install_openlist.sh
    └── portal/                # 手机友好的自建控制台（状态查看 + 服务启停 + 蓝牙开关/临时配对 + 耗电估算）
        ├── server.py          # Python 标准库 HTTP 服务（默认端口 80）
        ├── index.html         # 手机端页面
        ├── portal.service     # systemd 服务单元
        └── install_portal.sh  # 在盒子上执行的一键部署脚本
```

### 脚本使用顺序（完整重放）

```powershell
# 0) 准备：armbian.img 解出的三件套 + uInitrd.custom，修改脚本里的路径/COM 口/HTTP 地址
# 1) 接 TTL、开机打断进 U-Boot
py scripts\uboot_feed.py probe
py scripts\uboot_feed.py feedall          # 约 4~5 小时，挂机
# 2) PC 上起 HTTP 服务（另一个窗口）
py -u -m http.server 8000 --bind 0.0.0.0 --directory D:\armbian
# 3) bootm 启动救援系统 → 自动 sh /flash.sh → MD5 OK → reboot
py scripts\boot_run.py
# 4) 首次进入 Armbian 后（Armbian 默认 root/1234，请先改密码）：
$env:BOX_IP="<盒子IP>"
$env:BOX_PW="<你的root密码>"
$env:BOX_USER="root"                      # 可选，默认 root
py scripts\env_tool.py fetch              # 备份并分析原 env
py scripts\env_craft.py write             # 生成 env + 固定占块 + 写入（完成后根分区只读）
py scripts\env_check.py                   # 回读校验 env CRC 与键值
# 5) 整机断电重启 → 自动进入 Armbian（首次占块后必须断电重启让新 env 生效）
# 6) 重启后验证保护文件并确认自动启动：
#    scp scripts\protect_uboot_env.py root@<盒子IP>:/tmp/
py scripts\ssh_run.py "python3 /tmp/protect_uboot_env.py check"
#    应看到 PROTECTION_OK、guard_blocks=28672..28687、immutable=YES
```

依赖：Python 3 + `pyserial` + `paramiko`（Windows/Linux/macOS 均可）。

---

## 10. 资源

- Armbian 构建：ophub/amlogic-s9xxx-armbian（GitHub）——本项目使用
  `Armbian_27.02.0_amlogic_s905l2_bookworm_6.18.68_server_2026.12.16.img.gz`，解压后 3,686,793,216 字节，md5 `278b66eba4f26bbfc7585d3f2157ef86`
- 设备树：镜像内 `dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb`（model: *Amlogic Meson GXL (S905L2) X7 5G Tv Box*）
- 内核模块：镜像内 `/lib/modules/6.18.68-ophub/kernel/drivers/net/mdio/mdio-mux-meson-gxl.ko`
- 工具：U-Boot 自带 `mm` / `crc32` / `bootm` / `booti` / `fatload`；Linux 侧 `fdtget`/`fdtput`、`dd`、`md5sum`

## 致谢与参考

- **Armbian / ophub**：系统镜像构建（`ophub/amlogic-s9xxx-armbian`）
- **OpenList / AList**：下载机与文件列表服务（仅提供 systemd 单元与安装说明，未分发其二进制）
- **Samba**：局域网文件共享
- **Cockpit**：电脑端 Web 管理后台
- **蒲公英（Oray PgyVisitor）**：异地组网（仅提供官方安装指引，未分发安装包）
- **Python 生态**：`pyserial`、`paramiko`（仅作为依赖使用，未内嵌源码）

## 免责声明（非官方）

- 本项目是个人折腾记录，**非官方项目**，与盒子厂商、网络运营商及相关软件厂商均无关联，也未获其授权或认可。
- 文中提及的设备型号、商标和软件名称仅用于说明兼容性与操作步骤，相关权利归各自所有者。
- 刷机有风险，不同批次/板型（S905L2-B、S905L3、S905L3-B 等）的 eMMC 布局、env 偏移、dtb 可能不同，请先备份、核对再操作；因操作不当造成的硬件损坏或数据丢失由操作者自行承担。

## 许可证

本项目中的脚本、配置和文档以 **MIT License** 开源，详见仓库根目录的 `LICENSE` 文件。
第三方软件与镜像遵循其各自许可证。
