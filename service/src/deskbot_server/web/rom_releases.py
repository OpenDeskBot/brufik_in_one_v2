"""Read complete, published Deskbot v2 USB installation bundles."""
import json
import re

from deskbot_server.utils.paths import ROM_RELEASES_DIR


def published_releases():
    releases = []
    for path in (ROM_RELEASES_DIR / "deskbot-v2").glob("*/manifest.json"):
        version = path.parent.name
        if not re.fullmatch(r"[0-9a-z][0-9a-z.-]*", version) or path.parent.is_symlink() or path.is_symlink():
            continue
        try:
            manifest = json.loads(path.read_bytes())
            build, = manifest["builds"]
            parts = build["parts"]
            if (manifest["version"] != version or build["chipFamily"] != "ESP32-S3"
                    or manifest.get("new_install_prompt_erase") is not True
                    or [p["offset"] for p in parts] != [0, 0x8000, 0xe000, 0x10000]):
                continue
            for part, limit in zip(parts, (0x8000, 0x9000, 0x10000, 0x700000), strict=True):
                name = part["path"]
                image = path.parent / name
                if (not re.fullmatch(r"[\w.-]+\.bin", name) or image.is_symlink()
                        or not image.is_file() or not 0 < image.stat().st_size <= limit - part["offset"]):
                    break
            else:
                if re.fullmatch(r"[0-9a-f]{64}", manifest["sha256"]):
                    releases.append(dict(version=version, directory=version, filename=parts[-1]["path"],
                                         sha256=manifest["sha256"], released_at=int(manifest.get("released_at", 0)),
                                         legacy_directory=manifest.get("legacy_directory", version)))
        except (KeyError, TypeError, ValueError, OSError):
            continue

    def sort_key(release):
        version = release["version"]
        if version == "0.0.5-0.0.1":
            version = "0.0.1"
        numeric = tuple(map(int, version.split("."))) if re.fullmatch(r"\d+\.\d+\.\d+", version) else ()
        return numeric, release["released_at"], release["version"]

    return sorted(releases, key=sort_key, reverse=True)


def release_directory(release):
    return ROM_RELEASES_DIR / "deskbot-v2" / release["version"]
