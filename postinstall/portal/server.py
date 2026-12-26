#!/usr/bin/env python3
"""Tiny mobile-friendly dashboard server for Armbian box (port 80)."""
import json
import mimetypes
import os
import re
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path("/opt/portal")
HOST, PORT = "0.0.0.0", 80

SERVICES = [
    {"id": "smbd", "name": "Samba 文件共享", "desc": "局域网共享 nas 文件夹", "action": True},
    {"id": "nmbd", "name": "Samba 名称广播", "desc": "让 Windows 能发现盒子", "action": True},
    {"id": "pgyvpn", "name": "蒲公英组网", "desc": "外网访问（蒲公英虚拟 IP）", "action": True},
    {"id": "cockpit", "name": "Cockpit 管理", "desc": "电脑端高级管理后台", "action": True},
    {"id": "ssh", "name": "SSH 远程登录", "desc": "Termius / 电脑终端", "action": True},
    {"id": "bluetooth", "name": "蓝牙", "desc": "手机、音箱连接", "action": True},
]
ALLOWED_SERVICES = {s["id"] for s in SERVICES if s["action"]}
ALLOWED_ACTIONS = {"start", "stop", "restart"}

# ---- 蓝牙“临时可配对”窗口 ----
BT_PAIR_DEFAULT_SECONDS = 120
BT_PAIR_MAX_SECONDS = 900
BT_PAIR = {"proc": None, "until": 0.0, "lock": threading.Lock()}


def _drain(proc):
    """Keep the interactive bluetoothctl pipe empty so it never blocks."""
    try:
        for _ in proc.stdout:
            pass
    except Exception:
        pass


def _bt_send(proc, cmd, pause=0.5):
    try:
        proc.stdin.write(cmd + "\n")
        proc.stdin.flush()
        time.sleep(pause)
        return True
    except Exception:
        return False


def bt_pair_state():
    remain = int(round(BT_PAIR["until"] - time.time()))
    return {"on": remain > 0, "remain": max(0, remain)}


def bt_pair_close():
    """Close the pairing window and turn discoverable/pairable back off."""
    with BT_PAIR["lock"]:
        proc = BT_PAIR["proc"]
        BT_PAIR["proc"] = None
        BT_PAIR["until"] = 0.0
        if proc is not None:
            for cmd in ("pairable off", "discoverable off"):
                _bt_send(proc, cmd, 0.4)
            try:
                proc.stdin.write("quit\n")
                proc.stdin.flush()
            except Exception:
                pass
            try:
                proc.terminate()
            except Exception:
                pass
    # 兜底：即使交互进程丢了也确保对外不可见
    run("bluetoothctl pairable off", timeout=4)
    run("bluetoothctl discoverable off", timeout=4)
    return True


def bt_pair_open(seconds=BT_PAIR_DEFAULT_SECONDS):
    """Open a short window where the box is discoverable + auto-accepts pairing."""
    seconds = max(30, min(int(seconds), BT_PAIR_MAX_SECONDS))
    bt_pair_close()
    if "Powered: yes" not in run("bluetoothctl show", timeout=3):
        run("systemctl start bluetooth", timeout=20)
    run("bluetoothctl power on", timeout=10)
    try:
        proc = subprocess.Popen(
            ["bluetoothctl"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
    except Exception as e:
        return False, f"无法启动蓝牙控制进程：{e}"
    threading.Thread(target=_drain, args=(proc,), daemon=True).start()
    _bt_send(proc, "power on", 0.6)
    # 无人值守配对：不需要在盒子上点确认，手机发起即接受
    _bt_send(proc, "agent NoInputNoOutput", 0.4)
    _bt_send(proc, "default-agent", 0.4)
    _bt_send(proc, "discoverable on", 0.8)
    _bt_send(proc, "pairable on", 0.8)
    with BT_PAIR["lock"]:
        BT_PAIR["proc"] = proc
        BT_PAIR["until"] = time.time() + seconds
    show = run("bluetoothctl show", timeout=4)
    ok = "Discoverable: yes" in show
    return ok, show


def bt_pair_watchdog():
    while True:
        time.sleep(1)
        try:
            if BT_PAIR["until"] and time.time() >= BT_PAIR["until"]:
                bt_pair_close()
        except Exception:
            pass



def run(cmd, timeout=4):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return p.stdout.strip()
    except Exception:
        return ""


def read_file(path, default=""):
    try:
        return Path(path).read_text()
    except Exception:
        return default


def svc_active(name):
    out = run(f"systemctl is-active {name}", timeout=2)
    return out.splitlines()[0].strip() if out else "unknown"


def bluetooth_status():
    """Return (powered, name) for the Bluetooth controller."""
    out = run("bluetoothctl show", timeout=2)
    powered = False
    name = ""
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("Powered:"):
            powered = line.split(":", 1)[1].strip().lower() == "yes"
        elif line.startswith("Name:"):
            name = line.split(":", 1)[1].strip()
    if not out:
        # bluetoothd may be unavailable; fall back to the HCI device state.
        hci = run("hciconfig hci0", timeout=2)
        powered = "UP RUNNING" in hci
    return powered, name


def pretty_uptime(seconds):
    seconds = int(seconds)
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes = seconds // 60
    parts = []
    if days:
        parts.append(f"{days}天")
    if hours:
        parts.append(f"{hours}小时")
    parts.append(f"{minutes}分")
    return "".join(parts)


def get_status():
    # memory
    meminfo = {}
    for line in read_file("/proc/meminfo").splitlines():
        m = re.match(r"(\w+):\s+(\d+)", line)
        if m:
            meminfo[m.group(1)] = int(m.group(2)) * 1024
    mem_total = meminfo.get("MemTotal", 0)
    mem_avail = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
    mem_used = max(mem_total - mem_avail, 0)

    # disk /
    try:
        st = os.statvfs("/")
        disk_total = st.f_blocks * st.f_frsize
        disk_free = st.f_bavail * st.f_frsize
        disk_used = disk_total - disk_free
    except Exception:
        disk_total = disk_free = disk_used = 0

    # uptime
    try:
        uptime_sec = float(read_file("/proc/uptime", "0").split()[0])
    except Exception:
        uptime_sec = 0

    # load
    try:
        load1, load5, load15 = os.getloadavg()
    except Exception:
        load1 = load5 = load15 = 0.0

    # temperature
    temp_c = None
    try:
        tz = sorted(Path("/sys/class/thermal").glob("thermal_zone*/temp"))
        for p in tz:
            raw = int(read_file(str(p), "0").strip() or 0)
            if raw > 0:
                temp_c = round(raw / 1000.0, 1)
                break
    except Exception:
        pass

    # IPs
    ips = {}
    for line in run("ip -4 -o addr show", timeout=2).splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[1] != "lo":
            addr = parts[3].split("/")[0]
            ips.setdefault(parts[1], []).append(addr)

    bt_on, bt_name = bluetooth_status()
    services = []
    for s in SERVICES:
        desc = s["desc"]
        if s["id"] == "bluetooth":
            st = "active" if bt_on else "inactive"
            desc = f"手机、音箱等设备连接（当前名称：{bt_name or 'armbian'}）"
        else:
            st = svc_active(s["id"])
        services.append({
            "id": s["id"], "name": s["name"], "desc": desc,
            "action": s["action"], "state": st, "active": st == "active",
        })

    return {
        "ok": True,
        "time": int(time.time()),
        "hostname": socket.gethostname(),
        "kernel": os.uname().release,
        "cpu_count": os.cpu_count() or 0,
        "load": [round(load1, 2), round(load5, 2), round(load15, 2)],
        "temp_c": temp_c,
        "uptime": pretty_uptime(uptime_sec),
        "uptime_sec": int(uptime_sec),
        "memory": {"total": mem_total, "used": mem_used, "available": mem_avail,
                   "percent": round(mem_used * 100 / mem_total, 1) if mem_total else 0},
        "disk": {"total": disk_total, "used": disk_used, "free": disk_free,
                 "percent": round(disk_used * 100 / disk_total, 1) if disk_total else 0},
        "ips": ips,
        "services": services,
        "bt_name": bt_name or "armbian",
        "bt_pair": bt_pair_state(),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "ArmbianPortal/2.0"

    def log_message(self, fmt, *args):
        # quiet access log
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/status":
            try:
                self.send_json(get_status())
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)}, 500)
            return

        # static
        if path == "/":
            path = "/index.html"
        rel = path.lstrip("/")
        target = (ROOT / rel).resolve()
        try:
            target.relative_to(ROOT.resolve())
        except ValueError:
            self.send_error(403)
            return
        if not target.is_file():
            self.send_error(404)
            return

        ctype, _ = mimetypes.guess_type(str(target))
        if target.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/bt-pair":
            self.do_POST_bt_pair()
            return
        if path in ("/api/action", "/api/restart"):
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = self.rfile.read(min(length, 4096)).decode("utf-8") if length else "{}"
                data = json.loads(body or "{}")
                svc = data.get("service", "")
                action = data.get("action", "restart")
            except Exception:
                self.send_json({"ok": False, "message": "请求格式错误"}, 400)
                return

            if svc not in ALLOWED_SERVICES:
                self.send_json({"ok": False, "message": "不支持的服务"}, 400)
                return
            if action not in ALLOWED_ACTIONS:
                self.send_json({"ok": False, "message": "不支持的操作"}, 400)
                return

            if svc == "bluetooth":
                try:
                    if action == "start":
                        subprocess.run(["systemctl", "start", "bluetooth"], capture_output=True, timeout=20)
                        p = subprocess.run(["bluetoothctl", "power", "on"], capture_output=True, text=True, timeout=15)
                    elif action == "stop":
                        bt_pair_close()
                        p = subprocess.run(["bluetoothctl", "power", "off"], capture_output=True, text=True, timeout=15)
                    else:
                        bt_pair_close()
                        subprocess.run(["bluetoothctl", "power", "off"], capture_output=True, text=True, timeout=15)
                        time.sleep(0.5)
                        p = subprocess.run(["bluetoothctl", "power", "on"], capture_output=True, text=True, timeout=15)
                    rc, out = p.returncode, (p.stderr or p.stdout).strip()
                except Exception as e:
                    rc, out = 1, str(e)
                verbs = {"start": "已开启", "stop": "已关闭", "restart": "已重新开启"}
                if rc == 0:
                    self.send_json({"ok": True, "message": f"蓝牙{verbs[action]}"})
                else:
                    self.send_json({"ok": False, "message": out[:200] or f"蓝牙{verbs[action]}失败"}, 500)
                return

            rc, out = 0, ""
            try:
                p = subprocess.run(["systemctl", action, svc], capture_output=True, text=True, timeout=40)
                rc, out = p.returncode, (p.stderr or p.stdout).strip()
            except Exception as e:
                rc, out = 1, str(e)

            verbs = {"start": "已启动", "stop": "已停止", "restart": "已重启"}
            if rc == 0:
                self.send_json({"ok": True, "message": f"{svc} {verbs[action]}"})
            else:
                self.send_json({"ok": False, "message": out[:200] or f"{verbs[action]}失败"}, 500)
            return

        self.send_error(404)

    def do_POST_bt_pair(self):
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(min(length, 4096)).decode("utf-8") if length else "{}"
            data = json.loads(body or "{}")
        except Exception:
            self.send_json({"ok": False, "message": "请求格式错误"}, 400)
            return

        action = str(data.get("action", "") or "").strip()
        if action == "open":
            try:
                seconds = int(data.get("seconds") or BT_PAIR_DEFAULT_SECONDS)
            except Exception:
                seconds = BT_PAIR_DEFAULT_SECONDS
            ok, detail = bt_pair_open(seconds)
            st = bt_pair_state()
            if ok:
                self.send_json({"ok": True, "message": f"已开启临时配对，{st['remain']} 秒内可被手机搜索",
                                "bt_pair": st})
            else:
                self.send_json({"ok": False, "message": "开启失败，请确认蓝牙已开启"},
                               500)
            return

        if action == "close":
            bt_pair_close()
            self.send_json({"ok": True, "message": "已关闭临时配对", "bt_pair": bt_pair_state()})
            return

        self.send_json({"ok": False, "message": "不支持的操作"}, 400)


if __name__ == "__main__":
    ThreadingHTTPServer.allow_reuse_address = True
    bt_pair_close()  # 开机/重启后默认不可配对
    threading.Thread(target=bt_pair_watchdog, daemon=True).start()
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"portal listening on {HOST}:{PORT}", flush=True)
    httpd.serve_forever()
