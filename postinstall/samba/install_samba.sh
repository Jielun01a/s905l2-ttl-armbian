#!/bin/bash
# 一键安装/覆盖 Samba 配置（在盒子上用 root 执行）
# 用法：sudo bash install_samba.sh [Samba账号，默认 root]
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "请用 root 运行：sudo bash $0"; exit 1; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SAMBA_USER="${1:-root}"

echo "[1/4] 安装 samba ..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y samba samba-common-bin

echo "[2/4] 创建共享目录 /srv/nas ..."
mkdir -p /srv/nas/downloads

echo "[3/4] 写入 /etc/samba/smb.conf（原配置先备份）..."
if [ -f /etc/samba/smb.conf ]; then
  cp -a /etc/samba/smb.conf "/etc/samba/smb.conf.bak.$(date +%Y%m%d%H%M%S)"
fi
install -m 644 "$HERE/smb.conf.example" /etc/samba/smb.conf

echo "[4/4] 设置 Samba 密码并启动服务 ..."
id "$SAMBA_USER" >/dev/null 2>&1 || { echo "系统里没有用户：$SAMBA_USER"; exit 1; }
echo "接下来为 Samba 账号 $SAMBA_USER 设置密码（输入时不会显示）："
smbpasswd -a "$SAMBA_USER"

systemctl enable smbd nmbd
systemctl restart smbd nmbd
systemctl --no-pager --full status smbd nmbd | sed -n '1,20p' || true

echo
echo "完成。Windows 访问：\\\\<盒子IP>\\nas"
echo "共享目录：/srv/nas（下载机子目录 /srv/nas/downloads）"