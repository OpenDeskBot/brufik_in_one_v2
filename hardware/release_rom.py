#!/usr/bin/env python3
"""Build a numbered Deskbot ROM and publish it to the local service catalog."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


HARDWARE = Path(__file__).resolve().parent
RELEASES = HARDWARE / "releases/deskbot-v2"
TARGET = "seeed_xiao_esp32s3"


def atomic_write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
    try:
        temp.write_bytes(data)
        temp.chmod(0o644)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def package(version, build, directory):
    app = (build / "firmware.bin").read_bytes()
    factory = (build / "firmware.factory.bin").read_bytes()
    if version.encode() + b"\0" not in app:
        raise ValueError("应用镜像中的版本与发布版本不一致")
    digest = hashlib.sha256(app).hexdigest()
    name = f"deskbot-v2-{version}.bin"
    # Match the v2 partition layout; keep the NVS sectors 0x9000..0xdfff intact.
    segments = [
        (0, 0x8000, "bootloader.bin", (build / "bootloader.bin").read_bytes()),
        (0x8000, 0x9000, "partitions.bin", (build / "partitions.bin").read_bytes()),
        (0xe000, 0x10000, "boot_app0.bin", factory[0xe000:0x10000]),
        (0x10000, 0x700000, name, app),
    ]
    parts = []
    for offset, end, filename, image in segments:
        if not image or offset + len(image) > end or factory[offset:offset + len(image)] != image:
            raise ValueError(f"分区镜像校验失败 {filename}")
        atomic_write(directory / filename, image)
        parts.append({"path": filename, "offset": offset})
    manifest = {"name": "小歪 Deskbot v2", "version": version, "new_install_improv_wait_time": 0,
                "sha256": digest, "released_at": int(time.time()),
                "new_install_prompt_erase": True, "builds": [{"chipFamily": "ESP32-S3", "parts": parts}]}
    atomic_write(directory / "manifest.json", json_bytes(manifest))
    return name, digest


def release():
    RELEASES.mkdir(parents=True, exist_ok=True)
    versions = [tuple(map(int, p.name.split("."))) for p in RELEASES.iterdir()
                if p.is_dir() and re.fullmatch(r"\d+\.\d+\.\d+", p.name)]
    if (RELEASES / "0.0.5-0.0.1").is_dir():
        versions.append((0, 0, 1))
    major, minor, patch = max(versions, default=(0, 0, 0))
    version = f"{major}.{minor}.{patch + 1}"
    header = HARDWARE / "firmware/utils/rom_version.h"
    original = header.read_bytes()
    env = dict(os.environ, OPEN_DESK_ROM_FW_DIR=str(HARDWARE), OPEN_DESK_ROM_PIO_ENV=TARGET)
    try:
        atomic_write(header, f'#pragma once\n#define VERSION "{version}"\n'.encode())
        subprocess.run([str(HARDWARE / "flash_rom.sh"), "build"], env=env, check=True)
        with tempfile.TemporaryDirectory(dir=RELEASES, prefix=".publishing-") as tmp:
            staged = Path(tmp) / version
            staged.mkdir()
            name, digest = package(version, HARDWARE / ".pio/build" / TARGET, staged)
            staged.rename(RELEASES / version)
    except BaseException:
        atomic_write(header, original)
        raise
    print(f"已发布 {version}  {name}\nSHA-256  {digest}")


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    lock = HARDWARE / ".pio/release.lock"
    lock.parent.mkdir(exist_ok=True)
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        release()
