"""Observe the ROM after authentication, including resets that occur before audio starts."""
import re
from contextlib import suppress
import time

STATUS = re.compile(r"DESKBOT_LINK version=(\S+) uptime=(\d+) session=(\d+) ready=([01]) mic=([01]) sent=(\d+)")
PANIC = ("Guru Meditation", "Backtrace:", "assert failed", "panic'ed", "abort() was called",
         "Brownout", "watchdog", "Cache disabled", "Stack canary", "rst:0x", "ESP-ROM:", "ELF file SHA256:", "Saved PC:", "stack overflow")


def diagnostic(raw, report):
    line = raw.decode("utf8", "replace").strip()
    if line.startswith(("DESKBOT_BOOT ", "DESKBOT_LINK ")) or any(marker in line for marker in PANIC):
        print(line, file=report, flush=True)
    return line


def _reconnect_diagnostic(reopen, report, prev, *, clock=time.monotonic, sleep=time.sleep):
    """Recover evidence only. A dropped serial connection never passes the test."""
    deadline = clock() + 15
    while clock() < deadline:
        sleep(.2)
        try:
            with reopen() as usb:
                next_poll = clock() + 3.5  # allow the ROM to report esp_reset_reason first
                while clock() < deadline:
                    if clock() >= next_poll:
                        usb.write(b"link_status\n")
                        next_poll = clock() + 2
                    line = diagnostic(usb.readline(512), report)
                    if line.startswith("DESKBOT_BOOT "):
                        return "捕获到新的启动记录，" + line
                    status = STATUS.fullmatch(line)
                    if status and prev is not None:
                        if int(status[2]) < prev:
                            return "重连后设备运行时间回退，设备已重启"
                        return "串口已恢复，未观察到运行时间回退"
        except OSError:
            continue
    return "未捕获到后续启动原因"


def observe(port, report, authenticated=None, *, seconds=60, clock=time.monotonic, reopen=None):
    deadline = clock() + 100 + seconds
    next_poll = 0
    first = prev = None
    sent = 0
    mic = False
    reboot = False
    while clock() < deadline:
        try:
            if clock() >= next_poll:
                port.write(b"link_status\n")
                next_poll = clock() + 2
            line = diagnostic(port.readline(512), report)
        except OSError as exc:
            if not reopen:
                raise
            print(time.strftime("%Y-%m-%d %H:%M:%S"), str(exc), file=report, flush=True)
            print("串口中断，等待同一块设备重新出现，采集启动原因…", flush=True)
            with suppress(OSError):
                port.close()
            detail = _reconnect_diagnostic(reopen, report, prev)
            raise RuntimeError("串口中断，" + detail) from exc
        if line.startswith("DESKBOT_BOOT "):
            raise RuntimeError("检测到设备重新启动，" + line)
        if line.startswith("ESP-ROM:"):
            # The bootloader banner precedes the application reset reason.
            reboot = True
            deadline = min(deadline, clock() + 12)
            continue
        if reboot:
            continue
        match = STATUS.fullmatch(line)
        if not match:
            continue
        version, uptime, session, ready, enabled, packets = match.groups()
        uptime, packets = int(uptime), int(packets)
        if first is None:
            if ready != "1" or (authenticated is not None and not authenticated()):
                continue
            print(f"ROM {version} 已收到服务端状态，继续观察 {seconds} 秒，可对机器人说话", flush=True)
            first = (clock(), uptime, session, packets)
        if ready != "1" or session != first[2] or (prev is not None and uptime < prev):
            raise RuntimeError("主连接中断、会话更换或设备运行时间回退")
        prev = uptime
        mic |= enabled == "1"
        sent = packets - first[3]
        if uptime - first[1] >= seconds * 1000 and clock() - first[0] >= seconds:
            if mic and not sent:
                raise RuntimeError("连接稳定，但麦克风开启后没有发出音频包")
            return sent
    if reboot:
        raise RuntimeError("检测到 ESP-ROM 启动信息，未捕获到重启原因")
    raise TimeoutError("未通过连续在线检查，请检查 Wi-Fi、启动地址及串口日志")
