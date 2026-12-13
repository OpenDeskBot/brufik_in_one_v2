import importlib.util
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import threading
from unittest.mock import Mock

import pytest

spec = importlib.util.spec_from_file_location("enroll_device", Path(__file__).resolve().parents[1] / "scripts/enroll_device.py")
enroll = importlib.util.module_from_spec(spec)
spec.loader.exec_module(enroll)


def test_usb_to_local_server(monkeypatch):
    device, key = "brfk_012345abcdef", "04" + "ab" * 64
    port = Mock()
    port.readline.side_effect = [
        b"booting\n",
        f"DESKBOT_KEY {device} {key}\n".encode(),
        f"DESKBOT_USB {device}1234 {key} 0.0.7 0\n".encode(),
        f"DESKBOT_USB {device} {key} 0.0.6 0\n".encode(),
        f"DESKBOT_USB {device} {key} 0.0.7 0\r\n".encode(),
    ]
    assert enroll.read_identity(port) == (device, key)
    assert port.readline.call_count == 5
    port.write.assert_called_once_with(b"usb_info\n")
    monkeypatch.setenv(enroll.TOKEN_NAME, "test-token")
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_PUT(self):
            requests.append((self.command, self.path, self.headers["Authorization"],
                             self.rfile.read(int(self.headers.get("Content-Length", 0)))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(dict(ok=True, device_id=device, changed=True)).encode())

        do_DELETE = do_PUT

    with HTTPServer(("127.0.0.1", 0), Handler) as http:
        worker = threading.Thread(target=http.serve_forever, daemon=True)
        worker.start()
        try:
            for pub in [key, None]:
                assert enroll.register(f"http://127.0.0.1:{http.server_port}", device, pub)
        finally:
            http.shutdown()
            worker.join()
    path = f"/api/internal/devices/{device}/key"
    assert requests == [("PUT", path, "Bearer test-token", json.dumps({"public_key": key}).encode()),
                        ("DELETE", path, "Bearer test-token", b"")]
    for url in ["http://example.org", "https://foo@127.0.0.1", "https://example.org/foo"]:
        with pytest.raises(ValueError):
            enroll.register(url, device, key)
