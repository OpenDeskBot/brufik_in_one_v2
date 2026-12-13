"""跨帧 face_id + 人脸相似性 re-id（鼻尖+特征联合跟踪）。"""

from __future__ import annotations

import math
import weakref
from dataclasses import dataclass
from typing import Any

from deskbot_server.service.face_profile_service import get_version, load_face_profiles, resolve_profile_match
from deskbot_server.vision.face_identity import (
    descriptor_cosine_similarity,
    ema_update_descriptor,
    is_embedding_vector,
    match_threshold_for_descriptor,
)


def _nose_xy(face: dict[str, Any]) -> tuple[float, float] | None:
    landmarks = face.get("landmarks") or []
    for p in landmarks:
        if isinstance(p, dict) and p.get("name") == "nose":
            try:
                return float(p["x"]), float(p["y"])
            except (TypeError, ValueError, KeyError):
                return None
    return None


@dataclass
class _Track:
    face_id: int
    nose: tuple[float, float]
    descriptor: list[float]
    profile_id: int | None = None
    person_name: str | None = None
    lost: int = 0


_active_trackers = weakref.WeakSet()


def _register_tracker(tracker: FaceTracker) -> None:
    _active_trackers.add(tracker)


def reload_all_trackers() -> None:
    for tracker in list(_active_trackers):
        tracker.reload_profiles()


class FaceTracker:
    """为每帧人脸分配 ``face_id``，并通过 embedding/几何特征匹配已注册人名。

    改进点（相对纯鼻尖跟踪）：

    - 鼻尖距离 + 特征相似度**联合**关联 track，转头/抖动时不易丢号
    - ``profile_id`` 绑定后使用**滞回阈值**（保持阈值 < 匹配阈值），减少闪烁
    - ``face_id`` 单调递增、不在 1–32 间循环复用
    - 档案向量仅在注册时写入 DB；运行时**不** EMA 污染持久化数据
    - 人名匹配走 ``face_profile_service``
    """

    def __init__(
        self,
        *,
        device_id: str | None = None,
        max_dist_px: float = 90.0,
        max_lost_frames: int = 18,
        max_ids: int = 32,
        identity_similarity_threshold: float = 0.40,
        identity_geometry_threshold: float = 0.88,
        descriptor_ema_alpha: float = 0.1,
        identity_keep_margin: float = 0.12,
    ) -> None:
        self.max_dist_px = max(16.0, float(max_dist_px))
        self.max_lost_frames = max(3, int(max_lost_frames))
        self.max_ids = max(4, int(max_ids))
        self.identity_embedding_threshold = max(0.25, min(0.99, float(identity_similarity_threshold)))
        self.identity_geometry_threshold = max(0.75, min(0.99, float(identity_geometry_threshold)))
        self.descriptor_ema_alpha = max(0.05, min(0.35, float(descriptor_ema_alpha)))
        self.identity_keep_margin = max(0.05, min(0.25, float(identity_keep_margin)))
        self._device_id = str(device_id or "").strip() or None
        self._next_face_id = 1
        self._tracks: dict[int, _Track] = {}
        self._profiles_version: int = 0
        self._profiles: list[dict[str, Any]] = load_face_profiles(device_id=self._device_id)
        self._profiles_version = get_version()
        _register_tracker(self)

    def _match_threshold(self, desc: list[float]) -> float:
        return match_threshold_for_descriptor(
            desc,
            embedding_threshold=self.identity_embedding_threshold,
            geometry_threshold=self.identity_geometry_threshold,
        )

    def _keep_threshold(self, desc: list[float]) -> float:
        return max(0.25 if is_embedding_vector(desc) else 0.70, self._match_threshold(desc) - self.identity_keep_margin)

    def _maybe_reload_profiles(self) -> None:
        ver = get_version()
        if ver == self._profiles_version:
            return
        self._profiles_version = ver
        self._profiles = load_face_profiles(device_id=self._device_id)

    def reload_profiles(self) -> None:
        self._profiles_version = get_version()
        self._profiles = load_face_profiles(device_id=self._device_id)

    def _alloc_face_id(self) -> int:
        fid = self._next_face_id
        self._next_face_id += 1
        return fid

    def _scaled_max_dist(self, image_w: int) -> float:
        w = max(160, int(image_w or 320))
        return self.max_dist_px * (w / 320.0)

    def _track_match_cost(
        self, track: _Track, nose: tuple[float, float], desc: list[float], *, max_dist_px: float
    ) -> float:
        tx, ty = track.nose
        nd = math.hypot(nose[0] - tx, nose[1] - ty)
        if nd > max_dist_px:
            return float("inf")
        sim = descriptor_cosine_similarity(desc, track.descriptor)
        # A new face occupying the same position must not inherit the old track.
        if len(desc) != len(track.descriptor) or sim < self._keep_threshold(desc):
            return float("inf")
        spatial = nd / max_dist_px
        feat = 1.0 - max(-1.0, sim)
        return spatial * 0.35 + feat * 0.65

    def _resolve_person(
        self, desc: list[float], *, locked_profile_id: int | None
    ) -> tuple[dict[str, Any] | None, float]:
        return resolve_profile_match(
            self._profiles,
            desc,
            match_threshold=self._match_threshold(desc),
            keep_threshold=self._keep_threshold(desc),
            locked_profile_id=locked_profile_id,
        )

    def assign_ids(self, faces: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self._maybe_reload_profiles()
        if not faces:
            for tid, track in list(self._tracks.items()):
                track.lost += 1
                if track.lost > self.max_lost_frames:
                    self._tracks.pop(tid, None)
            return []

        detections: list[tuple[int, tuple[float, float], list[float], dict[str, Any], int]] = []
        for idx, face in enumerate(faces):
            # 主服务不推理：descriptor 由外部服务 /detect 算好随 faces 返回
            desc = face.get("embedding") or face.get("face_descriptor")
            nose = _nose_xy(face)
            if nose is None or desc is None:
                continue
            image_w = int(face.get("image_w") or 0) or 320
            detections.append((idx, nose, desc, face, image_w))

        if not detections:
            for tid, track in list(self._tracks.items()):
                track.lost += 1
                if track.lost > self.max_lost_frames:
                    self._tracks.pop(tid, None)
            return []

        max_dist = self._scaled_max_dist(max(d[4] for d in detections))

        assigned_track: dict[int, int] = {}
        used_tracks: set[int] = set()
        pairs: list[tuple[float, int, int]] = []
        for det_idx, nose, desc, _face, _iw in detections:
            for tid, track in self._tracks.items():
                cost = self._track_match_cost(track, nose, desc, max_dist_px=max_dist)
                if math.isfinite(cost):
                    pairs.append((cost, det_idx, tid))
        pairs.sort(key=lambda x: x[0])

        for _cost, det_idx, tid in pairs:
            if det_idx in assigned_track or tid in used_tracks:
                continue
            assigned_track[det_idx] = tid
            used_tracks.add(tid)

        out: list[dict[str, Any]] = []
        for det_idx, nose, desc, face, _iw in detections:
            tagged = {k: v for k, v in face.items() if k not in ("person_name", "id", "identity_score", "match_source")}
            tid = assigned_track.get(det_idx)
            source = "spatial_track"
            if tid is None:
                # Permit large movements only on a strong descriptor match.
                candidates = [
                    (descriptor_cosine_similarity(desc, tr.descriptor), key)
                    for key, tr in self._tracks.items()
                    if key not in used_tracks and len(desc) == len(tr.descriptor)
                ]
                similarity, key = max(candidates, default=(-1, None))
                if similarity >= self._match_threshold(desc):
                    tid, source = key, "descriptor_track"
                else:
                    tid, source = self._alloc_face_id(), "new"
                    self._tracks[tid] = _Track(tid, nose, list(desc))
                used_tracks.add(tid)
            track = self._tracks[tid]
            profile, score = self._resolve_person(desc, locked_profile_id=track.profile_id)
            track.nose, track.lost = nose, 0
            track.descriptor = ema_update_descriptor(track.descriptor, desc, alpha=self.descriptor_ema_alpha)
            track.profile_id = int(profile["id"]) if profile else None
            track.person_name = str(profile["name"]) if profile else None
            if profile:
                tagged.update(id=track.profile_id, person_name=track.person_name, identity_score=round(score, 3))
                source = "person_profile"
            tagged.update(face_id=tid, face_id_source=source, match_source=source, descriptor_dim=len(desc))
            out.append(tagged)

        for tid, track in list(self._tracks.items()):
            if tid in used_tracks:
                continue
            track.lost += 1
            if track.lost > self.max_lost_frames:
                self._tracks.pop(tid, None)

        if len(self._tracks) > self.max_ids:
            stale = sorted(
                ((tid, tr.lost) for tid, tr in self._tracks.items() if tid not in used_tracks), key=lambda x: -x[1]
            )
            for tid, _lost in stale:
                if len(self._tracks) <= self.max_ids:
                    break
                self._tracks.pop(tid, None)

        out.sort(key=lambda f: int(f.get("face_id") or 0))
        return out
