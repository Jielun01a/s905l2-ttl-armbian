#!/bin/bash
# 安装 OpenList 服务（需要先从 OpenList Release 下载 linux-arm64 包并解压出 openlist 可执行文件）
# 用法：sudo bash install_openlist.sh /path/to/openlist
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "请用 root 运行：sudo bash $0 <openlist可执行文件路径>"; exit 1; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="${1:-}"

if [ -z "$BIN" ] || [ ! -f "$BIN" ]; then
  echo "用法：sudo bash $0 /path/to/openlist"
  echo "请先在电脑/盒子上从 OpenList 的 GitHub Release 页面下载 linux-arm64 压缩包并解压。"
  exit 1
fi

echo "[1/4] 安装可执行文件到 /opt/openlist/openlist ..."
install -d -m 755 /opt/openlist
install -m 755 "$BIN" /opt/openlist/openlist

echo "[2/4] 创建本地下载目录 /srv/nas/downloads ..."
mkdir -p /srv/nas/downloads

echo "[3/4] 安装 systemd 服务 ..."
install -m 644 "$HERE/openlist.service" /etc/systemd/system/openlist.service
systemctl daemon-reload

echo "[4/4] 启动并设为开机自启 ..."
systemctl enable --now openlist
systemctl restart openlist
systemctl --no-pager --full status openlist | sed -n '1,15p' || true

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
echo "完成。浏览器打开：http://${IP:-<盒子IP>}:5244"
echo "首次打开请按页面提示设置管理员账号和密码。"
echo "在 OpenList 里可以把本地存储路径设为 /srv/nas/downloads。"