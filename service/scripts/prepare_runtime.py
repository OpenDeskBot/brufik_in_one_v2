"""Use the same engine selection and network configuration as the server."""

import asyncio
import json
import os
import sys
from pathlib import Path

from deskbot_server.config import load_config
from deskbot_server.model.settings import AppSettings
from deskbot_server.service.perception_services import PERCEPTION_SERVICES, build_perception_services
from deskbot_server.utils.env import load_dotenv

MODELS = {
    "insightface-engine": ("models/mediapipe/face_landmarker.task", "models/buffalo_s/w600k_mbf.onnx"),
    "wespeaker-resnet34": (
        "models/wespeaker-cnceleb-resnet34/config.yaml",
        "models/wespeaker-cnceleb-resnet34/avg_model.pt",
    ),
}


async def install_engines():
    manager = build_perception_services()
    for name in sorted(PERCEPTION_SERVICES):
        s = manager.snapshot(name)
        if s is None:
            raise RuntimeError(f"缺少感知服务配置 {name}")
        if not s.auto_start:
            continue
        root = Path(s.service_path)
        models_ready = all((root / f).is_file() and (root / f).stat().st_size for f in MODELS[name])
        if s.installed_version == s.version and os.access(root / ".venv/bin/python", os.X_OK) and models_ready:
            continue
        print(f"安装 {name}，日志见 data/services/{name}/{name}.log", flush=True)
        await manager.install(name)


if __name__ == "__main__":
    load_dotenv()
    if sys.argv[1] == "address":
        config = load_config(os.environ.get("DESKBOT_SERVER_CONFIG", "config.yaml"))
        server = AppSettings.from_config(config).server
        print(json.dumps([server.host, server.port]))
    else:
        asyncio.run(install_engines())
