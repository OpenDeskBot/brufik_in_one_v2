"""设备人脸与声纹识别设置。"""

from __future__ import annotations

import copy
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from deskbot_server.config import load_config, save_config
from deskbot_server.service.camera_face_service import CameraFaceService, build_camera_face_runtime
from deskbot_server.service.voiceprint_service import VoiceprintService, build_voiceprint_runtime

logger = logging.getLogger("deskbot-server")


class CapabilityError(RuntimeError):
    """能力切换失败（参数非法 / env 覆盖 / 构建失败已回滚）。"""


@dataclass(frozen=True)
class CapabilityCandidate:
    id: str
    name: str
    description: str
    requires_service: str | None = None  # 依赖的外部服务名（externals/*/service.yaml 的目录名）
    experimental: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "requires_service": self.requires_service,
            "experimental": self.experimental,
        }


FACE_CANDIDATES = [
    CapabilityCandidate("none", "不识别", "关闭人脸识别：不检测人脸、不跟踪、不注册档案（推流画面照常）"),
    CapabilityCandidate(
        "insightface",
        "独立服务 insightface",
        "InsightFace + MediaPipe 独立进程（HTTP 9103，多 worker 并行），需先安装并启动该服务",
        requires_service="insightface-engine",
    ),
]
VOICEPRINT_CANDIDATES = [
    CapabilityCandidate("none", "不识别", "关闭声纹识别：VAD 出句后不调用声纹引擎（注册工具将提示先开启）"),
    CapabilityCandidate(
        "vpr",
        "独立服务 wespeaker",
        "WeSpeaker ResNet34 本地声纹引擎（HTTP 9104，256 维 speaker embedding），需先安装并启动该服务",
        requires_service="wespeaker-resnet34",
    ),
]

_CANDIDATES = {"face": FACE_CANDIDATES, "voiceprint": VOICEPRINT_CANDIDATES}


def _candidate(cap: str, provider: str) -> CapabilityCandidate:
    for item in _CANDIDATES[cap]:
        if item.id == provider:
            return item
    raise CapabilityError(f"未知的 {cap.upper()} 能力: {provider}")


class RobotCapabilityService:
    """读取和切换设备感知能力。"""

    def __init__(self, config_path: str | Path | None = None) -> None:
        self._config_path = config_path
        self._face_lock = threading.Lock()  # apply_face 为同步方法（config 落盘 + 重建），用线程锁
        self._voiceprint_lock = threading.Lock()  # apply_voiceprint 同上

    # ---------- 状态读取 ----------

    def _load_cfg(self) -> dict[str, Any]:
        return load_config(self._config_path)

    def get_external_status(self, device_id: str | None = None) -> dict[str, Any]:
        """当前设备控制面：语音能力由外部 Agent 配置，仅单列独立感知服务。"""
        cfg = self._load_cfg()
        return {
            "device_id": device_id,
            "capabilities": {"face": self._face_status(cfg), "voiceprint": self._voiceprint_status(cfg)},
        }

    def _face_status(self, cfg: dict[str, Any]) -> dict[str, Any]:
        """人脸识别为 config.yaml 真源（camera_face.mode: none | insightface）。"""
        current = str((cfg.get("camera_face") or {}).get("mode") or "insightface")
        warning = None
        return {"current": current, "candidates": [c.to_dict() for c in FACE_CANDIDATES], "warning": warning}

    def _voiceprint_status(self, cfg: dict[str, Any]) -> dict[str, Any]:
        """声纹识别为 config.yaml 真源（voiceprint.mode: none | vpr）。"""
        current = str((cfg.get("voiceprint") or {}).get("mode") or "none")
        warning = None
        return {"current": current, "candidates": [c.to_dict() for c in VOICEPRINT_CANDIDATES], "warning": warning}

    def apply_face(self, mode: str) -> dict[str, Any]:
        """切换人脸识别能力：none=不识别；insightface=外部独立服务（config.yaml 真源）。

        写 config → 重建 CameraFaceRuntime 并 re-configure CameraFaceService 单例；
        重建失败回滚 config，单例保持旧能力。
        """
        _candidate("face", mode)
        with self._face_lock:
            cfg = self._load_cfg()
            old = str((cfg.get("camera_face") or {}).get("mode") or "insightface")
            if mode == old:
                return self.get_external_status()  # 幂等
            new_cfg = copy.deepcopy(cfg)
            new_cfg.setdefault("camera_face", {})["mode"] = mode
            save_config(new_cfg, self._config_path)
            try:
                runtime = build_camera_face_runtime(new_cfg)
                CameraFaceService().configure(runtime)
            except Exception as exc:
                try:
                    save_config(cfg, self._config_path)
                except Exception:
                    logger.exception("[robot-settings] 回滚 config 失败")
                raise CapabilityError(f"切换失败，已回滚（仍为 {old}）：{exc}") from exc
            logger.info("[robot-settings] 人脸识别切换生效 mode=%s", mode)
            return self.get_external_status()

    # ---------- 声纹识别 ----------

    def apply_voiceprint(self, mode: str) -> dict[str, Any]:
        """切换声纹识别能力：none=不识别；vpr=外部独立服务（config.yaml 真源）。

        写 config → 重建 VoiceprintRuntime 并 re-configure VoiceprintService 单例
        （mode=none 时清空全部设备快照与样本）；重建失败回滚 config。
        """
        _candidate("voiceprint", mode)
        with self._voiceprint_lock:
            cfg = self._load_cfg()
            old = str((cfg.get("voiceprint") or {}).get("mode") or "none")
            if mode == old:
                return self.get_external_status()  # 幂等
            new_cfg = copy.deepcopy(cfg)
            new_cfg.setdefault("voiceprint", {})["mode"] = mode
            save_config(new_cfg, self._config_path)
            try:
                runtime = build_voiceprint_runtime(new_cfg)
                VoiceprintService().configure(runtime)
            except Exception as exc:
                try:
                    save_config(cfg, self._config_path)
                except Exception:
                    logger.exception("[robot-settings] 回滚 config 失败")
                raise CapabilityError(f"切换失败，已回滚（仍为 {old}）：{exc}") from exc
            logger.info("[robot-settings] 声纹识别切换生效 mode=%s", mode)
            return self.get_external_status()
