# M302A（S905L2-B）HDMI 输出修复记录：让电视真的能出画面

> 记录时间：2026-12-26
> 设备：魔百和 M302A（Amlogic S905L2-B / 2G+8G），Armbian 27.02.0 / 内核 `6.18.68-ophub`
> 结论：**已修好**。现在 HDMI 接着电视，开机就能看到 `tty1` 登录控制台，实测 1920×1080。
> 说明：早期这份记录里写过“主线内核驱动不了这枚 HDMI、只能无头使用”，那个结论是**错的**（当时只改了 compatible、没改 bootargs）。本文是修正后的完整做法。

---

## 一、先看现在的真实状态（三条命令）

```bash
cat /proc/cmdline | tr ' ' '\n' | grep -E 'video=|nomodeset'
cat /sys/class/drm/card0-HDMI-A-1/status /sys/class/drm/card0-HDMI-A-1/enabled
fdtget /boot/dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb /soc/hdmi-tx@c883a000 compatible
```

这台盒子当前的实际输出：

```
video=HDMI-A-1:1920x1080@60e          # 没有 nomodeset
connected
enabled
amlogic,meson-gxl-dw-hdmi
```

`dmesg | grep -i -E 'hdmi|drm'` 对应会出现：

```
meson-drm d0100000.vpu: Queued 2 outputs on vpu
meson-dw-hdmi c883a000.hdmi-tx: Detected HDMI TX controller v2.01a with HDCP (meson_dw_hdmi_phy)
meson-dw-hdmi c883a000.hdmi-tx: registered DesignWare HDMI I2C bus driver
meson-drm d0100000.vpu: bound c883a000.hdmi-tx
[drm] forcing HDMI-A-1 connector on
[drm] Initialized meson 1.0.0 for d0100000.vpu on minor 0
```

再看 `/dev/fb0` 存在、`getty@tty1` 在跑，电视上就是登录界面。

---

## 二、根因：两件事必须同时满足

### 1）设备树里的 compatible 要是 `amlogic,meson-gxl-dw-hdmi`

S905L2-B 的 HDMI 控制器在 DT 里是 `/soc/hdmi-tx@c883a000`。内核 `meson-dw-hdmi` 只认它认识的那几个 compatible：

- 用镜像默认的 `amlogic,meson-g12a-dw-hdmi` → `Unsupported HDMI controller (0df0:ad:ba)`，驱动不绑。
- 改成 `amlogic,meson-gxl-dw-hdmi` → 正常识别成 `HDMI TX controller v2.01a`。

> 注意：只改这一项**还不够**。本项目最早就是只改了 DT，然后看到 `meson-drm: Queued 2 outputs on vpu` 之后没画面，于是误判成“这机器 HDMI 坏了”。真正缺的是下面第 2 条。

### 2）bootargs 里要 `video=HDMI-A-1:1920x1080@60e`，且不能有 `nomodeset`

- `nomodeset` 会让内核根本不初始化 KMS，自然没有 HDMI 输出；
- 没有 `video=` 时，连接器在早期探测阶段拿不到 EDID / 时序，`card0-HDMI-A-1` 一直停在 `disconnected`/`unknown`，`meson-drm` 只把 2 个 output 排进队列就没了下文；
- `video=HDMI-A-1:1920x1080@60e` 末尾那个 `e` 是 **force enable**，直接指定 1080p60 并强制点亮连接器。日志里那句 `[drm] forcing HDMI-A-1 connector on` 就是它。

这台盒子是走原厂 U-Boot 的 `ba` 变量传 bootargs 的，所以改的是 `ba`（不是 `armbianEnv.txt`）：

```
... plymouth.enable=0 video=HDMI-A-1:1920x1080@60e
```

---

## 三、一次性做法（可复用）

```bash
# ① 备份 dtb（已做过，备份名带上原因，别覆盖）
cp -a /boot/dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb \
      /boot/dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb.orig-hdmi

# ② 改 compatible
fdtput -t s /boot/dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb \
       /soc/hdmi-tx@c883a000 compatible amlogic,meson-gxl-dw-hdmi
fdtget /boot/dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb /soc/hdmi-tx@c883a000 compatible
sync
```

③ bootargs：在 PC 侧把 `config/bootargs.txt` 里 `ba` 的 `nomodeset` 去掉、末尾加 `video=HDMI-A-1:1920x1080@60e`，然后

```powershell
$env:BOX_IP="<盒子IP>"; $env:BOX_PW="<root密码>"
py scripts\env_craft.py write     # 生成 env → 固定占块 → 写入 → 校验
py scripts\env_check.py
```

④ **整机断电重启**（env 与 dtb 都在 FAT/eMMC 上，必须重启才生效）。开机后按第一节三条命令验收即可。

> 改完记得 `sync`：根分区是 `rootflags=data=writeback`，掉电会丢刚写的内容（见 Wi-Fi/蓝牙那份记录里的坑 #13）。

---

## 四、踩过的坑

1. **只改 DT 就下“HDMI 不支持”的结论** —— 错在这里。`Queued 2 outputs on vpu` 不是报错，只是说没有可用连接器；缺的是 `video=` 强制点亮。
2. **把 `video=HDMI-A-1:1920x1080@60e` 当成故障原因删掉** —— 恰恰相反，它是让画面出来的关键。当时还配着 `nomodeset`，两个错误互相掩盖。
3. **dtb 改了但没同步到生效的那一份** —— 用的是 `/boot/dtb/amlogic/meson-gxl-s905l2-x7-5g.dtb`；`fatload ... dtb/amlogic/...` 读的就是它，改别的文件没用。
4. **电视插口/信号源** —— 先把电视输入切到对应 HDMI 口、线插到底，再看 `status` 是不是 `connected`；`connected` 说明 EDID 已经读到，剩下的就是 KMS 有没有点亮（看 `enabled`）。
5. **重启后变成 `disconnected`** —— 多半是改 dtb 或 bootargs 时把那两处回退了，或者 `nomodeset` 又回来了；按第一节三条命令逐项对照。

---

## 五、当前实测状态（2026-12-26）

| 项目 | 值 |
|---|---|
| `/proc/cmdline` | `... plymouth.enable=0 video=HDMI-A-1:1920x1080@60e`（无 `nomodeset`） |
| DT compatible | `amlogic,meson-gxl-dw-hdmi`（原文件备份 `.orig-hdmi`） |
| `card0-HDMI-A-1` | `connected` / `enabled`，mode `1920x1080` |
| `/dev/fb0` | 存在，`virtual_size = 1920,2160` |
| 屏幕内容 | `tty1` getty 登录界面（`getty@tty1.service` running） |
| 串口 | `serial-getty@ttyAML0` 同时在跑，SSH/串口/电视三路都能进 |
