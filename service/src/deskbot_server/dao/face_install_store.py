"""Device-specific, atomically replaced archives; only compiled drawing data goes to ROM."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image

from deskbot_server.model.face_package import compile_editor_document, encode_package
from deskbot_server.service.device_data_paths import device_data_dir

MAX_UPLOAD = 4 * 1024 * 1024
MAX_EXPANDED = 8 * 1024 * 1024
SOURCE = "deskbot-face.json"
IMAGE_TYPES = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}


@dataclass
class FaceArchive:
    source: dict
    library: dict
    images: list[str]
    size: int
    digest: str


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"JSON 字段重复：{key}")
        obj[key] = value
    return obj


def _invalid_constant(value):
    raise ValueError(f"JSON 含有无效的数值：{value}")


def check_archive(blob: bytes) -> FaceArchive:
    if len(blob) > MAX_UPLOAD:
        raise ValueError("ZIP 最大为 4 MiB")
    images = []
    seen = set()
    source = None
    try:
        with zipfile.ZipFile(BytesIO(blob)) as archive:
            members = archive.infolist()
            if len(members) > 64 or sum(m.file_size for m in members) > MAX_EXPANDED:
                raise ValueError("ZIP 最多 64 项，解压总量上限 8 MiB")
            for member in members:
                name = member.filename.rstrip("/")
                if (not name or "\\" in name or any(p in {"", ".", ".."} for p in name.split("/"))
                        or name.casefold() in seen or stat.S_ISLNK(member.external_attr >> 16)
                        or member.flag_bits & 1 or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                    raise ValueError(f"ZIP 路径、重复条目或压缩方式无效：{name}")
                seen.add(name.casefold())
                if member.is_dir() and (name == "assets" or name.startswith("assets/")):
                    continue
                if name == SOURCE and not member.is_dir():
                    if member.file_size > 2 * 1024 * 1024:
                        raise ValueError("deskbot-face.json 最大为 2 MiB")
                    source = json.loads(archive.read(member).decode("utf-8"), object_pairs_hook=_unique_object,
                                        parse_constant=_invalid_constant)
                    continue
                fmt = IMAGE_TYPES.get(Path(name).suffix.lower())
                if not fmt or not name.startswith("assets/") or member.is_dir():
                    raise ValueError(f"不支持的文件：{name}")
                content = archive.read(member)
                try:
                    with Image.open(BytesIO(content), formats=[fmt]) as img:
                        if img.width * img.height > 8_000_000:
                            raise ValueError(f"参考图像素过多：{name}")
                        img.verify()
                    with Image.open(BytesIO(content), formats=[fmt]) as img:
                        img.load()
                except (OSError, EOFError, SyntaxError, Image.DecompressionBombError) as exc:
                    raise ValueError(f"参考图无法解码：{name}") from exc
                images.append(name)
    except (zipfile.BadZipFile, OSError, EOFError, zlib.error, RecursionError, Image.DecompressionBombError) as exc:
        raise ValueError("ZIP、JSON 或参考图损坏，无法读取") from exc
    if not isinstance(source, dict) or not {"emotions", "phonemes", "lipsync", "idle"} <= source.keys():
        raise ValueError("根目录 deskbot-face.json 必须包含 emotions、phonemes、lipsync、idle")
    if not isinstance(source["lipsync"], dict) or not {"closed_phoneme","open_phoneme"} <= source["lipsync"].keys():
        raise ValueError("lipsync 必须指定闭嘴和张嘴的口型 ID")
    try:
        library = compile_editor_document(source)
        size = len(encode_package(library))
    except (TypeError, KeyError, RecursionError) as exc:
        raise ValueError("表情、口型或待机配置含有无效的字段类型") from exc
    if not any("idle" in (entry["id"], *entry["aliases"]) for entry in library["assets"]):
        raise ValueError("需要名为 idle 的表情或别名，供设备默认播放")
    return FaceArchive(source, library, images, size, hashlib.sha256(blob).hexdigest())


@lru_cache(maxsize=4)
def _read(path: Path, inode: int, mtime: int) -> FaceArchive:
    return check_archive(path.read_bytes())


def installed(device_id: str | None) -> FaceArchive | None:
    if not device_id:
        return None
    path = device_data_dir(device_id) / "installed-face.zip"
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return _read(path, info.st_ino, info.st_mtime_ns)


def install(device_id: str, checked: FaceArchive, blob: bytes) -> None:
    if checked.digest != hashlib.sha256(blob).hexdigest():
        raise ValueError("文件已变更，请重新检查")
    folder = device_data_dir(device_id)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as output:
        name = Path(output.name)
        try:
            output.write(blob)
            output.flush()
            os.fsync(output.fileno())
            os.replace(name, folder / "installed-face.zip")
        finally:
            name.unlink(missing_ok=True)
