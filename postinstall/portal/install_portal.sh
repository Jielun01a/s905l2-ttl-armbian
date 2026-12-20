#!/bin/bash
# 在盒子上安装/更新手机控制台：拷贝页面与服务到 /opt/portal 并启动 systemd 服务
# 用法：sudo bash install_portal.sh
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "请用 root 运行：sudo bash $0"; exit 1; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

command -v python3 >/dev/null 2>&1 || { echo "缺少 python3，请先 apt install -y python3"; exit 1; }

echo "[1/4] 拷贝控制台文件到 /opt/portal ..."
install -d -m 755 /opt/portal
install -m 644 "$HERE/index.html" /opt/portal/index.html
install -m 755 "$HERE/server.py" /opt/portal/server.py

echo "[2/4] 安装 systemd 服务 ..."
install -m 644 "$HERE/portal.service" /etc/systemd/system/portal.service
systemctl daemon-reload

echo "[3/4] 启动并设为开机自启 ..."
systemctl enable portal
systemctl restart portal
systemctl --no-pager --full status portal | sed -n '1,15p' || true

echo "[4/4] 本机自检 ..."
sleep 1
if command -v curl >/dev/null 2>&1; then
  curl -fsS http://127.0.0.1/api/status >/dev/null && echo "API 正常" || echo "API 自检失败，请查看 journalctl -u portal -n 50"
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
echo "完成。手机/电脑浏览器打开：http://${IP:-<盒子IP>}/"
echo "注意：控制台没有登录密码，只适合在局域网或蒲公英内网使用，不要直接映射到公网。"