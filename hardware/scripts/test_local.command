#!/usr/bin/env bash
# macOS local smoke test. Keep NVS, Wi-Fi, account ownership and upstream settings.
set -euo pipefail
cd "$(dirname "$0")/../.."
export PYTHONPATH="$PWD/hardware/scripts:$PWD/service/src"
exec hardware/.venv/bin/python -B - "$@" <<'PY'
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from urllib.request import urlopen

import serial
from serial.tools.list_ports import comports
from enroll_device import read_identity, register
from link_check import diagnostic, observe

base = "http://127.0.0.1:9000"
if sys.argv[1:] not in ([], ["--monitor"]):
    sys.exit("用法：test_local.command [--monitor]")
monitor = bool(sys.argv[1:])
ports = [p for p in comports() if p.vid == 0x303A and p.pid == 0x1001]
if len(ports) != 1:
    sys.exit("请只连接一块 ESP32-S3 的 USB JTAG 串口，再重新运行")
board = ports[0]
port = board.device


def open_usb():
    for dev in comports():
        if (dev.vid, dev.pid) != (board.vid, board.pid):
            continue
        if board.serial_number:
            if dev.serial_number != board.serial_number:
                continue
        elif dev.device != port:
            continue
        usb = serial.Serial(port=None, baudrate=115200, timeout=.25, write_timeout=2, exclusive=True)
        usb.dtr = usb.rts = False
        usb.port = dev.device
        usb.open()
        return usb
    raise OSError("设备串口尚未出现")


report_path = Path("hardware/link-check.log")


def check(usb, report, handshake=None):
    try:
        packets = observe(usb, report, handshake, reopen=open_usb)
    except (OSError, RuntimeError) as exc:
        print(str(exc), file=report)
        sys.exit(f"检查失败，{exc}。诊断记录见 {report_path.resolve()}")
    if packets:
        print(f"连续在线 60 秒，已发送 {packets} 个音频包")
    else:
        print("连续在线 60 秒，麦克风未开启，语音尚未验证")


try:
    with open_usb() as probe:
        if monitor:
            print(f"只监测当前设备，诊断记录 {report_path.resolve()}", flush=True)
            with report_path.open("a", encoding="utf8") as report:
                print(time.strftime("%Y-%m-%d %H:%M:%S monitor"), file=report, flush=True)
                check(probe, report)
            sys.exit(0)
except OSError as exc:
    sys.exit(f"无法打开串口 {port}，{exc}")

try:
    with urlopen(base + "/api/device/bootstrap", timeout=5) as response:
        current = json.load(response)["data"]["realtime"]["protocol"]
except (OSError, KeyError, ValueError):
    current = None
if current != "deskbot.pb.v2.auth2":
    subprocess.run(["./service/run.sh", "restart"], env=dict(os.environ, SKIP_SETUP="1"), check=True)
with urlopen(base + "/health", timeout=5) as response:
    assert json.load(response)["status"] == "ok"
with urlopen(base + "/api/device/bootstrap", timeout=5) as response:
    if json.load(response)["data"]["realtime"]["protocol"] != "deskbot.pb.v2.auth2":
        sys.exit("9000 端口服务协议不匹配，停止烧录")
print("本机服务就绪，使用独立分区烧录并保留 NVS", flush=True)
subprocess.run(["./hardware/flash_rom.sh", "upload", port], check=True)
# Take paths from the same configuration as the running local server.
paths = subprocess.check_output([".venv/bin/python", "-B", "-c", """
import os,json
from deskbot_server.utils.env import load_dotenv
from deskbot_server.db.engine import default_db_path
load_dotenv()
print(json.dumps([str(default_db_path()),os.getenv("DESKBOT_SERVER_LOG_FILE") or "app.log"]))
"""], cwd="service")
db, log = json.loads(paths)
log = Path("service") / log
offset = log.stat().st_size if log.exists() else 0
for retry in range(40):
    try:
        usb = open_usb()
        break
    except OSError:
        time.sleep(.25)
else:
    sys.exit("烧录结束，但 USB 串口未重新出现")
def local_handshake():
    if not log.is_file():
        return False
    with log.open("rb") as stream:
        if log.stat().st_size >= offset:
            stream.seek(offset)
        recent = stream.read().decode("utf8", "replace")
    return any("[DeviceWsService]" in line and f"设备 device_id={device} 设备数=" in line
               for line in recent.splitlines())


print(f"串口诊断记录 {report_path.resolve()}", flush=True)
with usb, report_path.open("a", encoding="utf8") as report:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), file=report, flush=True)
    device, public_key = read_identity(usb, timeout=75, on_line=lambda raw: diagnostic(raw, report))
    with sqlite3.connect(Path(db).as_uri() + "?mode=ro", uri=True) as conn:
        saved = conn.execute("SELECT public_key FROM device_keys WHERE device_id=?", (device,)).fetchone()
    if saved and saved[0] != public_key:
        sys.exit("该设备已有不同公钥，已停止，未覆盖原登记")
    if not saved:
        register(base, device, public_key)
    print(f"{device} 公钥已核对，等待本地签名握手", flush=True)
    usb.write(b"continue_boot\n")
    check(usb, report, local_handshake)
PY
