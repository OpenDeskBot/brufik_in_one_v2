"""POSIX lifecycle controller. The server holds an advisory lock until exit."""

import contextlib
import fcntl
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / ".run"
PID = RUN / "server.pid"
LOG = RUN / "server.log"
PYTHON = ROOT / ".venv/bin/python"


def active_pid():
    with PID.open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.seek(0)
            pid = int(handle.read())
            if pid <= 1:
                raise ValueError("无效的服务 PID") from None
            return pid
    return None


def stop(pid):
    for sig, grace in ((signal.SIGTERM, 90), (signal.SIGKILL, 5)):
        if active_pid() != pid:
            return
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            if active_pid() != pid:
                return
            time.sleep(0.2)
    raise RuntimeError(f"无法停止 PID {pid}")


def healthy(host, port):
    conn = http.client.HTTPConnection(host, port, timeout=1)
    try:
        conn.request("GET", "/health")
        response = conn.getresponse()
        return response.status == 200 and json.loads(response.read(4096)).get("status") == "ok"
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def save_pid(handle, pid):
    handle.seek(0)
    handle.truncate()
    handle.write(str(pid))
    handle.flush()


def prepare():
    if not Path(".env").exists():
        with tempfile.NamedTemporaryFile(dir=ROOT) as target:
            target.write(Path(".env.example").read_bytes())
            target.flush()
            with contextlib.suppress(FileExistsError):
                os.link(target.name, ".env")
    if os.environ.get("SKIP_SETUP") != "1" and os.environ.get("FAST_START") != "1":
        subprocess.run(["bash", "scripts/bootstrap_server.sh"], check=True)


def address(env=None):
    raw = subprocess.check_output([PYTHON, "scripts/prepare_runtime.py", "address"], env=env)
    host, port = json.loads(raw)
    host = {"0.0.0.0": "127.0.0.1", "::": "::1", "": "127.0.0.1"}.get(host, host)
    return host, port


def exec_server(handle):
    save_pid(handle, os.getpid())
    os.set_inheritable(handle.fileno(), True)
    os.execv(PYTHON, [str(PYTHON), "-m", "deskbot_server"])


def launch(foreground):
    prepare()
    host, port = address()
    # Reject a listener from another checkout before probing its health.
    try:
        conn = socket.create_connection((host, port), timeout=1)
    except ConnectionRefusedError:
        pass
    else:
        conn.close()
        raise RuntimeError(f"{host}:{port} 已有进程监听")

    with PID.open("a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if foreground:
            exec_server(handle)
        handle.truncate(0)
        with LOG.open("ab") as log:
            child = subprocess.Popen(
                [sys.executable, __file__, "serve", str(handle.fileno())],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                pass_fds=(handle.fileno(),),
                start_new_session=True,
            )

    deadline = time.monotonic() + 90
    try:
        while time.monotonic() < deadline:
            if child.poll() is not None:
                raise RuntimeError(f"服务启动退出（{child.returncode}），详见 {LOG}")
            if healthy(host, port) and child.poll() is None:
                print(f"服务已启动，PID {child.pid}，端口 {port}")
                return
            time.sleep(0.25)
        raise RuntimeError(f"健康检查超时，详见 {LOG}")
    except BaseException:
        if child.poll() is None:
            stop(child.pid)
        raise


UNIT = "deskbot-server.service"


def unit_property(key):
    return subprocess.check_output(["systemctl", "show", UNIT, "-p", key, "--value"], text=True).strip()


def has_matching_unit():
    if not Path("/run/systemd/system").is_dir() or not shutil.which("systemctl"):
        return False
    result = subprocess.run(
        ["systemctl", "show", UNIT, "-p", "WorkingDirectory", "--value"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    directory = result.stdout.strip()
    if result.returncode != 0 or not directory or Path(directory).resolve() != ROOT:
        return False
    invocation = os.environ.get("INVOCATION_ID")
    return not invocation or invocation != unit_property("InvocationID")


def systemd_control(action):
    def call(verb):
        subprocess.run(["systemctl", verb, UNIT], check=True)

    if action == "status":
        active = unit_property("ActiveState")
        print(f"{UNIT} {active}，PID {unit_property('MainPID')}")
        return 0 if active == "active" else 3
    if action in ("stop", "restart"):
        call("stop")
        if action == "stop":
            print("服务已停止")
            return 0
    if unit_property("ActiveState") != "active":
        # Create the environment under the same account that runs the application.
        import pwd

        user = unit_property("User") or "root"
        if user in (str(os.geteuid()), pwd.getpwuid(os.geteuid()).pw_name):
            prepare()
        else:
            subprocess.run(["sudo", "-H", "-u", user, sys.executable, __file__, "prepare"], check=True)
        call("start")
    pid = unit_property("MainPID")
    env = os.environ.copy()
    try:
        items = Path(f"/proc/{int(pid)}/environ").read_bytes().split(b"\0")
        for entry in items:
            key, _, value = os.fsdecode(entry).partition("=")
            if key.startswith("DESKBOT_SERVER_"):
                env[key] = value
    except OSError:
        pass
    host, port = address(env)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and unit_property("ActiveState") in ("active", "activating"):
        if healthy(host, port):
            print(f"{UNIT} 已启动，PID {unit_property('MainPID')}，端口 {port}")
            return 0
        time.sleep(0.5)
    raise RuntimeError(f"{UNIT} 未通过健康检查，请查看 journalctl -u {UNIT}")


def control(action):
    os.chdir(ROOT)
    if action == "serve":
        with os.fdopen(int(sys.argv[2]), "a+") as handle:
            exec_server(handle)
    if action == "prepare":
        prepare()
        return 0
    if action != "foreground" and has_matching_unit():
        # A unit can itself run start.sh in foreground; use a separate controller lock.
        fd = os.open(ROOT, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            return systemd_control(action)
        finally:
            os.close(fd)
    RUN.mkdir(mode=0o700, exist_ok=True)
    # This descriptor is closed by exec; the pid lock alone survives in the server.
    with (RUN / "control.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pid = active_pid()
        if action == "status":
            print(f"服务运行中，PID {pid}" if pid else "服务已停止")
            return 0 if pid else 3
        if action in ("stop", "restart") and pid:
            stop(pid)
            pid = None
        if action == "stop":
            print("服务已停止")
        elif pid:
            print(f"服务已在运行，PID {pid}")
            return 1 if action == "foreground" else 0
        else:
            launch(action == "foreground")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(control(sys.argv[1]))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f"服务控制失败：{exc}")
