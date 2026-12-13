"""Register the USB device's public key, or revoke an existing enrollment."""
import argparse
import http.client
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

TOKEN_NAME = "DESKBOT_FLECKET_PROVISIONING_TOKEN"
USB_INFO = re.compile(rb"DESKBOT_USB (brfk_[0-9a-f]{12}) (04[0-9a-f]{128}) (\d+\.\d+\.\d+) [01]")


def read_identity(port, timeout=30, *, on_line=None):
    deadline = time.monotonic() + timeout
    next_poll = 0
    while time.monotonic() < deadline:
        if time.monotonic() >= next_poll:
            port.write(b"usb_info\n")
            next_poll = time.monotonic() + 1
        raw = port.readline(512)
        if on_line:
            on_line(raw)
        match = USB_INFO.fullmatch(raw.strip())
        if match and tuple(map(int, match[3].split(b"."))) >= (0, 0, 7):
            return match[1].decode("ascii"), match[2].decode("ascii")
    raise TimeoutError("未读到设备公钥，请检查串口并使用 0.0.7 及以上固件，必要时按板上的复位键")


def register(server, device, key):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", device):
        raise ValueError("无效的设备 ID")
    url = urlsplit(server)
    local = url.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not url.hostname or url.username is not None or url.path not in {"", "/"} or
            url.query or url.fragment or url.scheme not in ({"http", "https"} if local else {"https"})):
        raise ValueError("只接受 HTTPS 服务地址或本机 HTTP 地址，不含路径、凭证和查询参数")
    token = os.getenv(TOKEN_NAME, "").strip()
    if not token and local:
        env = Path(__file__).resolve().parents[2] / "service/.env"
        if env.is_file():
            for line in env.read_text().splitlines():
                name, _, value = line.partition("=")
                if name.strip() == TOKEN_NAME:
                    token = value.strip().strip("\"'")
    if not token or not token.isascii() or not token.isprintable():
        raise ValueError(f"请设置环境变量 {TOKEN_NAME}")
    connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    client = connection(url.hostname, url.port, timeout=10)
    try:
        body = json.dumps({"public_key": key}) if key else None
        client.request("PUT" if key else "DELETE", f"/api/internal/devices/{device}/key", body,
                       {"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError(f"服务端返回 HTTP {response.status}")
        result = json.loads(response.read(4096))
        if not isinstance(result, dict) or result.get("ok") is not True or result.get("device_id") != device:
            raise ValueError("服务端未确认操作")
        return result["changed"]
    finally:
        client.close()


def main():
    parser = argparse.ArgumentParser(description="从 USB 串口读取并登记本机设备公钥，或吊销指定设备凭证")
    parser.add_argument("--server", default="http://127.0.0.1:9000")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--port", help="USB 串口路径，重复登记同一 ID 会替换原公钥")
    action.add_argument("--revoke", metavar="DEVICE_ID")
    args = parser.parse_args()
    try:
        device, key = args.revoke, None
        if args.port:
            import serial
            with serial.Serial(args.port, 115200, timeout=.25, write_timeout=2) as port:
                device, key = read_identity(port)
        changed = register(args.server, device, key)
    except (OSError, ValueError, http.client.HTTPException, ImportError) as exc:
        parser.exit(1, f"操作失败，{exc}\n")
    print(device, "已登记" if key else "已吊销", "" if changed else "（状态未变）")


if __name__ == "__main__":
    main()
