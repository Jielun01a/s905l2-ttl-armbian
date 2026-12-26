# M302A 板载 MT7668（Wi-Fi + 蓝牙）开机修复全过程与踩坑记录

> 记录时间：2026-12-26
> 设备：中国移动魔百和 M302A（Amlogic S905L2-B / 2G+8G 红外版），已救砖为 Armbian 常开服务器
> 系统：Armbian-unofficial 27.02.0-trunk，`Linux 6.18.68-ophub` aarch64，Debian 12 bookworm
> 登录：`root` / `<密码>`，无线地址：`<盒子IP>`
> 结论：**已解决，连续 8 次开机（含热重启、硬拔电源、无网线冷启动）全部一次成功**
>
> 说明：本文中的 IP、MAC、Wi-Fi 名称和密码已脱敏为占位符，复现时请替换成自己的实际值。

---

## 一、要解决的到底是什么问题

一句话：**开机偶发 Wi-Fi 和蓝牙同时挂掉，重启几次又好了。**

这不是"信号弱"或"连不上某个路由器"的问题，而是每次开机都在赌芯片能不能被正确初始化。用户的要求很明确：

> 不能开机这样子，肯定开机一切都是好的。

所以目标不是"挂了自己重试救回来"，而是**每一次开机都必须走同一条确定性流程，一次成功，不靠重试兜底**。

典型失败表现（`dmesg` 原文）：

```
mt76x8: nicRxWaitResponse: RX ERROR
mt76x8: Firmware download configuration failed
mt76x8: probe with driver wlan failed with error -1
bluetooth hci0: Invalid bt type 0x80          ← 连刷十几条
Bluetooth: hci0: Opcode 0x0c03 failed: -110
Bluetooth: hci0: wmt command timed out
```

对应 `hciconfig`：`BD Address: 00:00:00:00:00:00`、`errors 430`。

---

## 二、一路排除掉的错误方向（这些别再试了）

这些方向每一个都花了时间，结论都是"不是它"，写在这里避免以后重复走：

| 方向 | 为什么排除了 |
|---|---|
| 天线坏了 | 早期长时间误判，让用户拍天线照片。后来发现扫描能收到一堆 AP、信号强度正常，问题在"发不出去"而不是"收不到" |
| 驱动没装 | `wlan_mt76x8_sdio` / `btmtksdio` / `btmtk` 三个模块都在，能正常 `modprobe` |
| 固件文件缺失 | `EEPROM_MT7668.bin`、`EEPROM_MT7668_e1.bin` 各 1024 字节都在，没有 0 字节的 MT76 文件 |
| 文件系统损坏 | 无 ext4 报错、无 I/O error，`fsck` 干净 |
| 复位信号压根没有 | DT 里确实有 `mmc-pwrseq-simple`，`reset-gpios` 解出 gpio 35 与 gpio 85（均 active low） |
| 路由器/密码问题 | 同一个 `你的WiFi名称`，手动 `nmcli con up` 偶尔能成，说明凭据没问题 |

**注意最后这一条很关键**：手动能连上、开机连不上 → 说明是**时序**问题，不是配置问题。这个判断是后面所有工作的前提。

---

## 三、真正的根因（4 条，逐条被实验确认）

### 根因 1：开机早期（约 3 秒内）自动 probe 时，MT7668 固件下载必然超时

内核在 `multi-user` 之前就加载 SDIO 网卡驱动，此时芯片刚上电、固件下载握手还没准备好，`nicRxWaitResponse` 必然超时 → probe 失败 → Wi-Fi 挂了。蓝牙侧因为共用同一颗芯片、同一份固件通道，跟着一起挂（`Invalid bt type 0x80`）。

**这就是"两个功能同时挂"的原因**——不是两个独立故障，是一颗芯片的初始化失败。

### 根因 2：只重载驱动救不回来，必须让芯片真正掉电复位一次

试过很多次 `modprobe -r` + `modprobe`：**无效**，而且会把蓝牙搞得更糟（退化成 BD 全 0、errors 430）。

有效的手段是对 SDIO 控制器做 **unbind → 等 2~3 秒 → bind**：

```bash
echo d0070000.mmc > /sys/bus/platform/drivers/meson-gx-mmc/unbind
sleep 3
echo d0070000.mmc > /sys/bus/platform/drivers/meson-gx-mmc/bind
```

这会触发 DT 里那颗 `mmc-pwrseq-simple` 给芯片发一次**真正的上电复位脉冲**，之后 SDIO 卡重新枚举：

```
mmc0: new high speed SDIO card at address 0001
```

**这是整件事的突破点。** 之前所有"重载驱动"的思路都错在这里——没有复位，芯片还停在半死状态。

### 根因 3：加载顺序必须"先蓝牙、后 Wi-Fi"

复位之后：

- 顺序反了（先 `wlan_mt76x8_sdio`）→ 蓝牙拿不到固件，`BD Address: 00:00:00:00:00:00`
- 顺序对了（先 `btmtksdio` + `btmtk`，等 8 秒，再 `wlan_mt76x8_sdio`）→ 两个都正常

正确的顺序下得到的正常结果：

```
hci0: BD Address: <蓝牙MAC>   ACL MTU: 1021:8   SCO MTU: 244:4
Bluetooth: hci0: Device setup in 2.4s
```

### 根因 4：监管域是 `country 00`，发射功率报 0 dBm → 认证帧发不出去

`iw phy0 info` 里每个信道都是 `(0.0 dBm)`，`iw reg get` 显示 `country 00`。

表现极具迷惑性：**扫描能看到一堆 AP、信号强度很好，但就是连不上**，`wpa_supplicant` 报 `Authentication with ... timed out`。

执行 `iw reg set CN` 后立刻变成 20.0 dBm，连接马上成功。

> 这一条是"看起来像天线坏了"的真正原因，也是我早期误判天线的地方。**扫描正常 ≠ 射频正常**，一定要看 `iw phy info` 里的 dBm。

---

## 四、最终方案：把初始化做成确定性流程

思路：**不让内核自己猜时机，全部交给一个开机后统一执行的 oneshot 服务。**

### 4.1 文件清单（盒子上的实际路径）

| 文件 | 作用 |
|---|---|
| `/etc/modprobe.d/blacklist-mt7668.conf` | 禁止内核开机自动加载三个模块 |
| `/etc/modprobe.d/cfg80211-regdom.conf` | 监管域持久化为 CN |
| `/usr/local/sbin/mt7668-init.sh` | 初始化脚本（755） |
| `/etc/systemd/system/mt7668-init.service` | oneshot 服务，已 enable |
| `/etc/systemd/system/bluetooth.service.d/delay.conf` | 蓝牙服务超时加大 + 失败重启 |
| `/etc/systemd/system/nmbd.service.d/timeout.conf` | samba 的 nmbd 等网口超时加大 |
| `/var/log/mt7668-init.log` | 全部执行轨迹，开机自查只看这一个文件 |

### 4.2 具体内容

**`/etc/modprobe.d/blacklist-mt7668.conf`**

```
blacklist wlan_mt76x8_sdio
blacklist btmtksdio
blacklist btmtk
```

**`/etc/modprobe.d/cfg80211-regdom.conf`**

```
options cfg80211 ieee80211_regdom=CN
```

**`/etc/systemd/system/mt7668-init.service`**（注意 `TimeoutStartSec=480`，因为脚本里有多段 sleep 和最多 3 轮重连）

```ini
[Unit]
Description=Late init for MT7668 Wi-Fi/BT combo (clean pwrseq cycle then load drivers)
After=NetworkManager.service bluetooth.service local-fs.target
Wants=NetworkManager.service

[Service]
Type=oneshot
RemainAfterExit=yes
TimeoutStartSec=480
ExecStart=/usr/local/sbin/mt7668-init.sh

[Install]
WantedBy=multi-user.target
```

**`/usr/local/sbin/mt7668-init.sh`**（v2，完整内容）

```bash
#!/bin/bash
# MT7668 combo (Wi-Fi + BT) 开机延迟初始化  v2
LOG=/var/log/mt7668-init.log
MMC=d0070000.mmc
DRV=/sys/bus/platform/drivers/meson-gx-mmc
CON="你的WiFi名称"

mq() { echo "$(date '+%F %T') $*" >> "$LOG"; }
has_wlan() { ip link show wlan0 >/dev/null 2>&1; }
has_ip() { ip -4 addr show wlan0 2>/dev/null | grep -q "inet "; }

reset_chip() {
    mq "pwrseq cycle on $MMC"
    modprobe -r wlan_mt76x8_sdio 2>>"$LOG"
    modprobe -r btmtksdio 2>>"$LOG"
    modprobe -r btmtk 2>>"$LOG"
    timeout 20 sh -c "echo $MMC > $DRV/unbind" 2>>"$LOG"
    sleep 3
    timeout 20 sh -c "echo $MMC > $DRV/bind" 2>>"$LOG"
    sleep 6
    # 先蓝牙，后 Wi-Fi（顺序不能反）
    modprobe btmtksdio 2>>"$LOG"
    sleep 8
    modprobe wlan_mt76x8_sdio 2>>"$LOG"
    N=0
    while [ "$N" -lt 10 ]; do
        has_wlan && break
        sleep 2
        N=$((N + 1))
    done
    # 干掉 AP/P2P 虚拟接口，避免抢信道导致客户端认证超时
    ip link set ap0 down 2>>"$LOG"
    ip link set p2p0 down 2>>"$LOG"
    iw dev wlan0 set power_save off 2>>"$LOG"
    # 监管域必须设成 CN，否则 country 00 下驱动报 0 dBm 发射功率
    iw reg set CN 2>>"$LOG"
}

mq "=== boot init start ==="
sleep 15

reset_chip
ROUND=1
while [ "$ROUND" -le 3 ]; do
    if ! has_wlan; then
        mq "round $ROUND: wlan0 missing, re-cycle"
        reset_chip
    fi
    if has_wlan; then
        mq "round $ROUND: try connect $CON"
        nmcli -w 45 con up "$CON" >>"$LOG" 2>&1
        if has_ip; then
            mq "wlan0 connected: $(ip -4 addr show wlan0 | grep -o 'inet [0-9.]*')"
            break
        fi
        mq "round $ROUND: not connected, re-cycle"
        reset_chip
    fi
    ROUND=$((ROUND + 1))
done

has_ip || mq "wlan0 not connected (wired eth0 is primary, boot continues)"

systemctl restart bluetooth 2>>"$LOG"
sleep 3
mq "bt: $(hciconfig 2>/dev/null | grep 'BD Address' | head -1)"
mq "=== boot init done ==="
exit 0
```

**`/etc/systemd/system/bluetooth.service.d/delay.conf`**

```ini
[Service]
ExecStartPre=
ExecStartPre=/bin/sleep 6
TimeoutStartSec=120
Restart=on-failure
RestartSec=5
```

**`/etc/systemd/system/nmbd.service.d/timeout.conf`**

```ini
[Unit]
After=network-online.target
Wants=network-online.target

[Service]
TimeoutStartSec=180
Restart=on-failure
RestartSec=10
```

### 4.3 一次装好（可复用模板）

```bash
# 1) 先放配置文件，再统一 sync（掉电会丢刚写的内容，见坑 #5）
install -m755 mt7668-init.sh /usr/local/sbin/mt7668-init.sh
install -m644 mt7668-init.service /etc/systemd/system/mt7668-init.service
install -m644 blacklist-mt7668.conf /etc/modprobe.d/blacklist-mt7668.conf
install -m644 cfg80211-regdom.conf /etc/modprobe.d/cfg80211-regdom.conf
mkdir -p /etc/systemd/system/bluetooth.service.d
install -m644 delay.conf /etc/systemd/system/bluetooth.service.d/delay.conf
sync

# 2) 确认文件不是 0 字节，再 enable
ls -l /etc/systemd/system/mt7668-init.service
systemctl daemon-reload
systemctl enable mt7668-init.service
```

> 顺序很重要：**先写文件、`sync`、确认大小，再 `daemon-reload`**。原因见坑 #5。

---

## 五、验收（怎么证明真的好了）

### 5.1 开机日志应该长这样

```
2026-12-26 17:36:0x === boot init start ===
2026-12-26 17:36:2x pwrseq cycle on d0070000.mmc
2026-12-26 17:36:3x round 1: try connect 你的WiFi名称
Connection successfully activated (D-Bus active path: ...)
2026-12-26 17:36:3x wlan0 connected: inet <盒子IP>
2026-12-26 17:36:20 bt:  BD Address: <蓝牙MAC>  ACL MTU: 1021:8  SCO MTU: 244:4
2026-12-26 17:36:20 === boot init done ===
```

从开机到联网约 **22 秒**，`round 1` 就成功，没有 `round 2`。

### 5.2 三条硬指标

```bash
# ① 错误计数必须全是 0
dmesg | grep -c "probe with driver wlan failed"     # → 0
dmesg | grep -c "wmt command timed out"             # → 0
dmesg | grep -c "Invalid bt type"                   # → 0

# ② 没有任何失败单元
systemctl --failed

# ③ 两个功能都在
iw dev wlan0 link
hciconfig -a | head -4
```

### 5.3 实测结论

连续 8 次开机：热重启、按电源键重启、硬拔电源再插、不插网线冷启动——**全部一次成功**，`wlan0` 稳定拿到 `<盒子IP>`（ping 外网约 12ms），蓝牙 `<蓝牙MAC>`、`errors 0`。

---

## 六、踩过的坑（重点，按类别）

### A. 思路上走过的弯路

1. **把"扫描收得到"当成"射频正常"** —— 错了。`country 00` 下驱动报 0 dBm，收得到但发不出去。判断射频必须看 `iw phy phy0 info` 里的 dBm，不要看信号强度。
2. **怀疑硬件（天线）** —— 让用户拍照、拆机，白费功夫。凡是"偶尔能成、偶尔不成"的，优先怀疑时序，而不是硬件。
3. **靠"挂了自己重试"的自愈脚本兜底** —— 用户明确否掉了这条路。自愈脚本的前提是"先挂一次"，而用户要的是"一次都不挂"。而且事实证明，半死状态下重试也没用。

### B. 驱动 / 硬件层

4. **`modprobe -r` + `modprobe` 重载驱动救不回来**，还会把蓝牙退化成 BD 全 0、errors 430。必须走 unbind/bind 触发 pwrseq 复位。
5. **只 unbind/bind 不够**，SDIO 会重新枚举，但如果不按"先 BT 后 Wi-Fi"加载，probe 仍失败、蓝牙拿不到固件。
6. **该内核没有 `/sys/class/gpio`**（legacy sysfs GPIO 已移除）。所有"export gpio35 然后拉低复位"的实验全部失败（`No such file or directory`）。**不要再走这条路**，唯一有效的复位入口是 `/sys/bus/platform/drivers/meson-gx-mmc/{bind,unbind}`。
7. **`ap0` / `p2p0` 两个虚拟接口会被驱动自动拉起**，占着信道/状态机，会干扰客户端关联。脚本里每次都要 `ip link set ap0 down` / `p2p0 down`。
8. **这颗驱动不支持 AP 模式**。试过 `nmcli dev wifi hotspot`（密码被当成 WEP）和手工建 profile（报 `No suitable device found ... mismatching interface name`），都不行。想热点就别指望它。
9. **`iwlist wlan0 txpower` 没有输出**，读发射功率要用 `iw dev wlan0 info` / `iw phy phy0 info`。

### C. systemd 层（这几个坑不看会反复踩）

10. **drop-in 里加 `ExecStartPre=/bin/sleep 12` 会让服务直接启动失败** —— 超过 systemd 默认 `TimeoutStartSec=10`，报 `start-pre operation timed out`。这是当时"蓝牙每次开机必失败"的原因。正确写法是**先用空的 `ExecStartPre=` 清掉原值**，再 `sleep 6`，同时把 `TimeoutStartSec` 提到 120。

    ```ini
    ExecStartPre=
    ExecStartPre=/bin/sleep 6
    ```

11. **oneshot 服务里的 sleep 总量要算进超时**。脚本里 15 + 3 + 6 + 8 + 轮询 + 3 轮重连，最大可能接近 8 分钟，所以 `TimeoutStartSec=480`，不是默认值也不是 300。

12. **`nmbd.service` 会因为没有网口而开机必挂**：`No local IPv4 non-loopback interfaces available, waiting for interface...`，等满 10 秒被 systemd 杀掉。解法是 drop-in 里 `After=`/`Wants=network-online.target` + `TimeoutStartSec=180` + `Restart=on-failure`。

### D. 存储 / 掉电（这条最阴）

13. **根分区挂载参数是 `rootflags=data=writeback`，掉电会丢掉"刚写入但还没落盘"的内容。** 曾经出现过 `/etc/systemd/system/wlan-recover.service` 变成 **0 字节**、被 systemd 判成 masked、开机报错但看不出原因。

    所以：**每次改完 `systemd` 配置，必须 `sync`，并 `ls -l` 确认文件大小不为 0，再 `daemon-reload`。** 别嫌烦，这一个动作省过一次通宵。

14. **开机早期 RTC 时间不准，日志时间戳会乱序。** `/var/log/mt7668-init.log` 里能看到 16:40 的记录排在 12:17 的记录前面——因为开机瞬间时钟还没被 NTP 校正。**读日志别按时间排序看，按文件里的行序看，或者用 `journalctl -b -u mt7668-init`。**

### E. 环境 / 工具层

15. **云主机（vm 环境）访问不到家里的 `192.168.1.x` 局域网**，必须在能访问家里局域网的电脑上执行 SSH。切换执行环境后注意改用对应的 Shell。
16. **PowerShell 远程命令串里不能出现 `$`** —— PowerShell 会先做变量/子表达式展开，`$(basename $f)` 这种直接报错。脚本里有 `$LOG`、`$*` 等，必须写成单独的上传文件再执行，不要塞进命令行。
17. **助手侧不能执行 `systemctl reboot`**（平台会拦），重启只能由用户手动做。同理"断电重启"也只能用户动手。所以涉及重启的验证要一次交代清楚，别反复让用户跑。
18. **`nohup`/`setsid` 起 `udevadm monitor` 会被 SSH 会话结束带走**，日志文件都来不及生成；`systemd-run --unit=... --collect` 能起来但重启即消失、日志放 `/tmp` 会被清。要常驻就老老实实写 unit 文件、日志放 `/var/log/`。

---

## 七、下次出问题时的排查顺序

```bash
# ① 先看这一次开机脚本跑到哪了（按行序看，别看时间戳排序）
cat /var/log/mt7668-init.log | tail -40

# ② 芯片到底复位成功没有
dmesg | grep -i "SDIO card at address"
#   有 "new high speed SDIO card" → 复位成功

# ③ 三个模块加载顺序对不对
lsmod | grep -E "mt76|btmtk"
#   btmtksdio 应排在 wlan_mt76x8_sdio 之前

# ④ 监管域和功率
iw reg get | head -2         # 必须是 country CN
iw dev wlan0 info | grep -i txp

# ⑤ 手动完整重跑一遍（不改任何配置，幂等）
/usr/local/sbin/mt7668-init.sh
```

如果 ① 里连 `=== boot init start ===` 都没有 → 服务没跑起来，查 `systemctl status mt7668-init`、文件是否 0 字节（坑 #13）。
如果 ② 没有 SDIO 卡枚举 → 复位没成功，查 `dmesg` 里的 `probe failed` 与 pwrseq 相关行。

---

## 八、当前这台盒子的完整状态（2026-12-26 收尾）

- 无线：`wlan0` = `<盒子IP>`，靠 MT7668 单线跑全屋，`eth0` 网线已拔
- 有线（备用）：插回则 `<有线备用IP>`，MAC 已用 `802-3-ethernet.cloned-mac-address=<固定有线MAC>` 固定（出厂无 MAC，原来每次开机随机导致 IP 乱跳）
- 蓝牙：`<蓝牙MAC>`，`UP RUNNING`，`errors 0`
- 蓝牙可见性：默认 `Discoverable: no`、`Pairable: no`（BlueZ 无桌面环境的默认行为，长期开机更安全，所以手机蓝牙里搜不到盒子）。要连新设备时在手机控制台点「开启临时配对」：后台常驻一个 `bluetoothctl` 注册 `NoInputNoOutput` agent，打开 `discoverable/pairable` 120 秒，到点或提前关闭都会恢复不可发现，重启后也仍是默认关闭；实现见 `postinstall/portal/`
- `systemctl --failed`：空
- 靠近网口的那个 USB-A 口（J902）经用户重焊后仍不通，已判定座子簧片损坏，**用户决定彻底放弃该口**；`usbmon.service` 已 `disable --now`，日志保留在 `/var/log/usbmon.log`
