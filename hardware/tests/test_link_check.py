from io import StringIO
from pathlib import Path
import importlib.util
from unittest.mock import Mock

import pytest

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("link_check", root / "scripts/link_check.py")
link = importlib.util.module_from_spec(spec)
spec.loader.exec_module(link)


def status(time, session=1, sent=0):
    return f"DESKBOT_LINK version=0.0.4 uptime={time} session={session} ready=1 mic=1 sent={sent}\n".encode()


def run(*lines, authenticated=True):
    port = Mock()
    ticks = [0]
    def read(_):
        ticks[0] += 2
        return lines.pop(0) if lines else b""
    lines = list(lines)
    port.readline.side_effect = read
    return link.observe(port, StringIO(), lambda: authenticated, seconds=4, clock=lambda: ticks[0])


def test_requires_sustained_connection_and_audio():
    assert run(status(15000), status(17000, sent=10), status(19000, sent=20)) == 20
    with pytest.raises(TimeoutError):
        run(status(15000), status(17000), status(19000, sent=20), authenticated=False)
    with pytest.raises(RuntimeError, match="音频包"):
        run(status(15000), status(17000), status(19000))


@pytest.mark.parametrize("line", [status(18000, 2), status(100), b"DESKBOT_BOOT version=0.0.4 reset_reason=4"])
def test_reboot_or_reconnect_fails_even_after_handshake(line):
    with pytest.raises(RuntimeError):
        run(status(15000), line)


def test_log_omits_identity_and_retains_panic():
    log = StringIO()
    link.diagnostic(b"DESKBOT_KEY private-data", log)
    link.diagnostic(b"Backtrace: 0x1234", log)
    assert log.getvalue() == "Backtrace: 0x1234\n"


def test_ws_callbacks_defer_flash_operations_to_loop_task():
    fw = root / "firmware"
    ws = (fw / "ws_transport.cpp").read_text()
    identity = (fw / "device_identity.cpp").read_text()
    assert "device_identity_poll()" not in ws
    assert "device_identity_poll();" in (fw / "deskbot_rom.ino").read_text()
    assert "device_identity_poll();" in (fw / "boot_guide.cpp").read_text()
    for fn in ("device_server_connected", "device_reset_acknowledged"):
        assert fn in ws
        callback = identity.split(fn + "(", 1)[1].split("\n}", 1)[0]
        assert "event.store(" in callback
        assert "prefs." not in callback and "ESP.restart" not in callback


def test_usb_disconnect_recovers_reason_and_still_fails():
    from contextlib import nullcontext

    report = StringIO()
    original, after = Mock(), Mock()
    original.readline.side_effect = [status(19119, sent=26), OSError(6, "Device not configured")]
    after.readline.side_effect = [b"ESP-ROM:esp32s3", b"DESKBOT_BOOT version=0.0.4 reset_reason=4"]
    with pytest.raises(RuntimeError, match="reset_reason=4"):
        link.observe(original, report, reopen=lambda: nullcontext(after))
    original.close.assert_called_once()
    assert "Device not configured" in report.getvalue()
    assert "DESKBOT_BOOT version=0.0.4 reset_reason=4" in report.getvalue()


def test_reopening_waits_for_same_port_and_distinguishes_rollback():
    from contextlib import nullcontext

    for uptime, outcome in [(1000, "运行时间回退"), (21000, "未观察到")]:
        after = Mock()
        after.readline.return_value = status(uptime)
        reopen = Mock(side_effect=[OSError("not yet available"), nullcontext(after)])
        assert outcome in link._reconnect_diagnostic(reopen, StringIO(), 19119, sleep=lambda _: None)


def test_wait_for_boot_reason_even_when_bootloader_banner_seen_first():
    with pytest.raises(RuntimeError, match="reset_reason=9"):
        run(status(19119), b"ESP-ROM:esp32s3", b"DESKBOT_BOOT version=0.0.4 reset_reason=9")


def test_monitor_does_not_start_service_enroll_or_flash(monkeypatch, tmp_path):
    import subprocess
    import sys
    from types import SimpleNamespace

    board = SimpleNamespace(vid=0x303A, pid=0x1001, device="/dev/test", serial_number="board")
    port = Mock()
    port.__enter__ = Mock(return_value=port)
    port.__exit__ = Mock(return_value=False)
    serial = Mock(Serial=Mock(return_value=port), SerialException=OSError)
    monkeypatch.setitem(sys.modules, "serial", serial)
    monkeypatch.setitem(sys.modules, "serial.tools", Mock())
    monkeypatch.setitem(sys.modules, "serial.tools.list_ports", Mock(comports=lambda: [board]))
    monkeypatch.setitem(sys.modules, "enroll_device", Mock(register=Mock(side_effect=AssertionError)))
    observer = Mock(return_value=1500)
    monkeypatch.setitem(sys.modules, "link_check", Mock(observe=observer))
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=AssertionError))
    monkeypatch.setattr(sys, "argv", ["-", "--monitor"])
    monkeypatch.chdir(tmp_path)
    (tmp_path / "hardware").mkdir()
    script = (root / "scripts/test_local.command").read_text().split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    with pytest.raises(SystemExit) as result:
        exec(compile(script, "test_local.command", "exec"), {})
    assert result.value.code == 0
    observer.assert_called_once()
    assert port.dtr is False and port.rts is False
