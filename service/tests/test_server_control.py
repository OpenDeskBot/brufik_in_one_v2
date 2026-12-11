"""Regression checks for process ownership and systemd dispatch."""

import importlib.util
import os
from pathlib import Path

import pytest

pytest.importorskip("fcntl")
pwd = pytest.importorskip("pwd")
SPEC = importlib.util.spec_from_file_location("server_control", Path(__file__).parents[1] / "scripts/server_control.py")
control = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(control)


def test_stale_pid_is_never_signalled(tmp_path, monkeypatch):
    pidfile = tmp_path / "server.pid"
    pidfile.write_text(str(os.getpid()))
    monkeypatch.setattr(control, "PID", pidfile)
    monkeypatch.setattr(os, "kill", lambda *args: pytest.fail("sent a signal for a stale pid"))
    assert control.active_pid() is None
    control.stop(os.getpid())


@pytest.mark.parametrize(
    ("action", "initial", "expected"),
    [
        ("start", "inactive", ["prepare", "start"]),
        ("start", "active", []),
        ("restart", "active", ["stop", "prepare", "start"]),
        ("stop", "active", ["stop"]),
        ("status", "active", []),
        ("status", "inactive", []),
    ],
)
def test_systemd_controls_existing_unit(monkeypatch, action, initial, expected):
    props = {"ActiveState": initial, "User": pwd.getpwuid(os.geteuid()).pw_name, "MainPID": "0"}
    ops = []

    def systemctl(args, *, check):
        assert check and args[0] == "systemctl" and args[2] == control.UNIT
        ops.append(args[1])
        props["ActiveState"] = {"start": "active", "stop": "inactive"}[args[1]]

    monkeypatch.setattr(control, "unit_property", props.__getitem__)
    monkeypatch.setattr(control, "prepare", lambda: ops.append("prepare"))
    monkeypatch.setattr(control.subprocess, "run", systemctl)
    monkeypatch.setattr(control, "address", lambda env: ("127.0.0.1", 9000))
    monkeypatch.setattr(control, "healthy", lambda host, port: True)
    rc = control.systemd_control(action)
    assert rc == (3 if action == "status" and initial == "inactive" else 0)
    assert ops == expected
