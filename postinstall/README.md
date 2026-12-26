# postinstall —— 刷好 Armbian 之后的可选扩展

这套脚本/配置是我在这台 **S905L2-B 电视盒子（2G+8G）** 跑通后整理的，系统为
`Armbian OS 27.02.0 bookworm`（内核 `6.18.68-ophub`）。盒子没有可用 HDMI 输出，所以全部功能都围绕
**SSH + 局域网 Web** 使用。

> 前提：已按根目录 README 刷好 Armbian 并 SSH 登录；建议先 `sudo apt update`，并把默认密码 `1234` 改成自己的密码。

## 包含的功能

| 功能 | 端口 | 说明 |
|---|---|---|
| Samba 文件共享 | 445 / 139 | 局域网共享 `/srv/nas`，Windows 访问 `\\<盒子IP>\nas` |
| OpenList 下载机 | 5244 | 网盘/离线下载与文件管理，本地存储挂 `/srv/nas/downloads` |
| 手机控制台 portal | 80 | 手机友好的状态页：温度/负载/内存/磁盘/IP、服务手动启停、蓝牙开关与“临时可配对”、按 4W 估算耗电 |
| 蒲公英 pgyvpn（可选） | —— | 异地组网后手机在外网也能访问盒子 |

## 一键部署顺序

```bash
# 1) Samba 共享（会提示为 Samba 账号设置密码）
sudo bash samba/install_samba.sh

# 2) OpenList：先从 OpenList 官方 GitHub Release 下载 linux-arm64 压缩包并解压出 openlist 可执行文件
sudo bash openlist/install_openlist.sh /path/to/openlist

# 3) 手机控制台
sudo bash portal/install_portal.sh

# 4) 蒲公英（可选）：按官网 Linux arm64 安装包说明安装并加入组网，服务名 pgyvpn
```

都装完后，手机浏览器打开 `http://<盒子IP>/` 就是手机控制台，页面上的按钮可以直接对
`openlist / smbd / nmbd / pgyvpn / cockpit / ssh` 做启动、停止、重启，蓝牙卡片还能开关蓝牙和临时开放配对。

---

## 1. Samba（局域网共享）

文件：`samba/smb.conf.example`、`samba/install_samba.sh`

- 共享目录：`/srv/nas`（脚本会自动建 `/srv/nas/downloads`），共享名 `nas`，只允许系统用户 `root` 登录。
- Windows 资源管理器地址栏输入：`\\<盒子IP>\nas`，用户名 `root`，密码是运行 `smbpasswd -a root` 时设置的密码。
- 需要临时关闭/开启时：

```bash
sudo systemctl stop smbd nmbd      # 关闭共享
sudo systemctl start smbd nmbd     # 重新打开
sudo smbpasswd -a root             # 修改 Samba 密码
```

- 脚本会先备份原 `/etc/samba/smb.conf` 为 `/etc/samba/smb.conf.bak.<时间戳>` 再覆盖。

## 2. OpenList（下载机 / 文件列表）

文件：`openlist/openlist.service`、`openlist/install_openlist.sh`

- 安装：到 OpenList 的 GitHub Release 页面下载 `linux-arm64` 包，解压后把可执行文件路径传给脚本：

```bash
tar -xzf openlist-linux-arm64.tar.gz -C /tmp
sudo bash openlist/install_openlist.sh /tmp/openlist
```

- 服务：systemd 单元名 `openlist`，程序目录 `/opt/openlist`，开机自启。
- 访问：`http://<盒子IP>:5244`，第一次打开按页面提示设置管理员账号密码。
- 推荐把“本地存储”挂到 `/srv/nas/downloads`，这样下载的文件同时会出现在 Samba 共享里。
- 常用命令：`sudo systemctl restart openlist` / `stop` / `start`。

## 3. 手机控制台 portal

文件：`portal/server.py`、`portal/index.html`、`portal/portal.service`、`portal/install_portal.sh`

- 仅用 Python 3 标准库，不需要装额外依赖，监听 80 端口。
- 安装：`sudo bash portal/install_portal.sh`，访问 `http://<盒子IP>/`。
- 功能：
  - 状态卡片：运行时间、温度、负载、内存、磁盘、局域网/蒲公英 IP；
  - 服务列表：每个服务后面有“启动 / 停止 / 重启”按钮；
  - 蓝牙卡片：一键开关蓝牙，卡片上直接显示当前蓝牙名称（默认 `armbian`）；
  - 临时可配对：点一下让盒子在 2 分钟内可被手机搜索并**自动接受配对**（盒子上不用点确认），页面实时倒计时，到点或点“提前关闭”都会自动恢复“不可发现、不可配对”；
  - 耗电估算：按 `4W` 平均功耗 × 开机时长估算“约用了多少度电”（页面显示值，不是实测功率）。
- 蓝牙临时配对的实现要点（`server.py`）：
  - 保持一个常驻的 `bluetoothctl` 交互进程，先 `agent NoInputNoOutput` + `default-agent`，这样配对请求会被自动接受；
  - 再 `discoverable on` / `pairable on` 打开窗口，默认 120 秒（`BT_PAIR_DEFAULT_SECONDS`，上限 900 秒）；
  - 一个守护线程每秒检查到期时间，到点执行 `pairable off` / `discoverable off` 并退出交互进程；
  - portal 启动时会先强制关闭一次，所以**重启后仍然是默认的不可发现、不可配对**。
  - 为什么要这样做：BlueZ 在无桌面环境下默认就是“能连出去、但自己不广播”，长期开机一直可配对反而容易被附近设备误连；需要配新设备时临时开一下更安全。
- API：
  - `GET /api/status` 返回全部状态（含 `bt_name`、`bt_pair.{on,remain}`）；
  - `POST /api/action`，JSON 体 `{"service":"openlist","action":"stop"}`，`action` 支持 `start/stop/restart`；
  - `POST /api/bt-pair`，JSON 体 `{"action":"open","seconds":120}` 开窗口（`seconds` 会被夹到 30~900），`{"action":"close"}` 立即关闭；
  - 允许操作的服务在 `server.py` 的 `SERVICES` 里配置。
- 安全提醒：**控制台没有登录鉴权**，只适合局域网或蒲公英内网使用，不要直接把 80 端口映射到公网；页面也不会显示 SSH/Samba 密码；临时配对窗口开着时附近设备都能尝试配对，配完记得提前关闭。

## 4. 蒲公英 pgyvpn（可选，外网访问）

1. 到蒲公英官网下载 Linux `arm64` 版客户端（实测版本 `6.17.0`），安装并登录加入同一组网；
2. 盒子端出现 `pgyvpn` 服务（`sudo systemctl status pgyvpn` 查看）；
3. 手机装蒲公英 App 并登录同一账号后，用盒子的蒲公英虚拟 IP 访问控制台/OpenList/Samba。
4. 防火墙只需对 `wlan0`/`oray_vnc` 放行 80、5244、445 等所需端口即可。

> 注：在云主机里跑蒲公英客户端需要 `/dev/net/tun` 且常被限制出网 MQTT，实测不可行；用盒子 + 手机两端组网更简单。

---

## 服务管理速查

```bash
sudo systemctl status  openlist smbd nmbd pgyvpn portal
sudo systemctl restart openlist
sudo systemctl stop    portal
sudo systemctl start   portal
sudo journalctl -u portal -n 50 --no-pager
```
