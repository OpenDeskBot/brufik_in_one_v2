"""Persist the provisioning credential before the internal route accepts requests."""

import os
import re
import secrets
import shlex
from pathlib import Path
from tempfile import mkstemp

from deskbot_server.utils.paths import ENV_FILE

TOKEN_NAME = "DESKBOT_FLECKET_PROVISIONING_TOKEN"
_ASSIGNMENT = re.compile(rf"^[ \t]*(?:export[ \t]+)?{TOKEN_NAME}[ \t]*=(.*)$", re.MULTILINE)


def _read(path: Path) -> tuple[str, str]:
    try:
        content = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return "", ""
    matches = _ASSIGNMENT.findall(content)
    if not matches:
        return content, ""
    # Match the last assignment, as the shell startup scripts do.
    raw = matches[-1]
    if raw[:1].isspace() and raw.lstrip().startswith("#"):
        return content, ""
    values = shlex.split(raw.strip())
    if len(values) > 1 and not values[1].startswith("#"):
        raise ValueError(f"Invalid {TOKEN_NAME} assignment in .env")
    return content, values[0].strip() if values else ""


def ensure_flecket_provisioning_token() -> None:
    _, saved = _read(ENV_FILE)
    if not saved:
        # Lock a stable file because the .env inode changes on atomic replacement.
        with ENV_FILE.with_name(".env.lock").open("a+b") as lock:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX)
            content, saved = _read(ENV_FILE)
            if not saved:
                saved = os.environ.get(TOKEN_NAME, "").strip() or secrets.token_urlsafe(32)
                if not saved.isprintable():
                    raise ValueError(f"Invalid {TOKEN_NAME} value")
                newline = "\r\n" if "\r\n" in content else "\n"
                # Strip empty placeholders before appending a single usable assignment.
                content = "".join(line for line in content.splitlines(keepends=True) if not _ASSIGNMENT.match(line))
                if content and not content.endswith("\n"):
                    content += newline
                fd, tmp_name = mkstemp(dir=ENV_FILE.parent, prefix=".env.")
                try:
                    with os.fdopen(fd, "wb") as tmp:
                        tmp.write(f"{content}{TOKEN_NAME}={shlex.quote(saved)}{newline}".encode())
                        tmp.flush()
                        os.fsync(tmp.fileno())
                    os.replace(tmp_name, ENV_FILE)
                finally:
                    Path(tmp_name).unlink(missing_ok=True)
    os.environ[TOKEN_NAME] = saved
