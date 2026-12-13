"""face_design_store 单元测试。"""

from __future__ import annotations

import json

import pytest

from deskbot_server.dao.face_design_store import (
    find_emotion_expression,
    find_phoneme_expression,
    merged_emotion_expressions,
    normalize_face_design_doc,
    pick_expression_elements,
)


def test_merged_emotion_expressions_includes_builtin():
    doc = normalize_face_design_doc({"phonemes": [], "emotions": []})
    merged = merged_emotion_expressions(doc)
    names = {e["name"] for e in merged}
    assert "angry" in names
    assert "sad" in names
    assert len(names) == len(merged)  # 默认表情名称不得重复；不固定素材数量。


def test_merged_emotion_expressions_file_overrides_builtin():
    doc = normalize_face_design_doc(
        {
            "phonemes": [],
            "emotions": [
                {
                    "name": "angry",
                    "title": "自定义生气",
                    "frames": [
                        {"ms": 100, "elements": {"mouth": [], "nose": [], "eye_l": [], "eye_r": [], "extra": []}}
                    ],
                }
            ],
        }
    )
    merged = merged_emotion_expressions(doc)
    angry = next(e for e in merged if e["name"] == "angry")
    assert angry["title"] == "自定义生气"
    assert len([e for e in merged if e["name"] == "angry"]) == 1


def test_find_emotion_expression_resolves_builtin():
    doc = normalize_face_design_doc({"phonemes": [], "emotions": []})
    angry = find_emotion_expression(doc, "angry")
    assert angry is not None
    assert angry["title"] == "生气"


def test_reject_legacy_field_names():
    with pytest.raises(ValueError, match="phonemes"):
        normalize_face_design_doc({"phoneme_expressions": [], "emotion_expressions": []})


def test_normalize_current_expression_aliases():
    doc = normalize_face_design_doc(
        {
            "name": "test",
            "phonemes": [
                {
                    "name": "a",
                    "alias": ["AA"],
                    "title": "a",
                    "frames": [
                        {"ms": 100, "elements": {"mouth": [], "nose": [], "eye_l": [], "eye_r": [], "extra": []}}
                    ],
                }
            ],
            "emotions": [
                {
                    "name": "idle",
                    "alias": ["default"],
                    "title": "idle",
                    "frames": [
                        {"ms": 100, "elements": {"mouth": [], "nose": [], "eye_l": [], "eye_r": [], "extra": []}}
                    ],
                }
            ],
        }
    )
    assert doc["phonemes"][0]["name"] == "a"
    assert find_phoneme_expression(doc, "AA") is not None
    assert find_emotion_expression(doc, "default") is not None


def test_pick_expression_elements_multi_frame():
    doc = normalize_face_design_doc(
        {
            "phonemes": [
                {
                    "name": "ai",
                    "frames": [
                        {"ms": 400, "elements": {"mouth": [{"shape": "rect", "x": 1, "y": 2, "w": 3, "h": 4}]}},
                        {"ms": 400, "elements": {"mouth": [{"shape": "rect", "x": 9, "y": 9, "w": 9, "h": 9}]}},
                    ],
                }
            ],
            "emotions": [],
        }
    )
    expr = doc["phonemes"][0]
    assert pick_expression_elements(expr, at_ms=0)["mouth"][0]["x"] == 1
    assert pick_expression_elements(expr, at_ms=450)["mouth"][0]["x"] == 9


def test_save_emotions_to_design_file(tmp_path, monkeypatch):
    global_dir = tmp_path / "global"
    global_dir.mkdir()
    design_path = global_dir / "deskbot-face.json"
    design_path.write_text(
        json.dumps(
            {
                "name": "test",
                "phonemes": [],
                "emotions": [
                    {
                        "name": "idle",
                        "alias": ["default"],
                        "title": "idle",
                        "frames": [
                            {"ms": 100, "elements": {"mouth": [], "nose": [], "eye_l": [], "eye_r": [], "extra": []}}
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("deskbot_server.service.device_data_paths.DATA_DIR", tmp_path)
    from deskbot_server.dao.face_design_store import clear_face_design_cache
    from deskbot_server.dao.face_expr_scenes_store import load_face_expr_scenes_file, save_face_expr_scenes_file

    clear_face_design_cache()
    rows = save_face_expr_scenes_file(
        [
            {
                "name": "happy",
                "title": "开心",
                "frames": [{"ms": 200, "elements": {"mouth": [], "nose": [], "eye_l": [], "eye_r": [], "extra": []}}],
            }
        ]
    )
    assert rows[0]["name"] == "happy"
    assert rows[0]["frames"][0]["ms"] == 200
    reloaded = load_face_expr_scenes_file(seed_if_missing=False)
    assert reloaded is not None
    assert {"happy", "angry", "sad"} <= {r["name"] for r in reloaded}
    assert next(r for r in reloaded if r["name"] == "happy")["frames"] == rows[0]["frames"]


def test_resolve_face_design_path_uses_global(tmp_path, monkeypatch):
    global_dir = tmp_path / "global"
    global_dir.mkdir()
    global_path = global_dir / "deskbot-face.json"
    global_path.write_text('{"name":"g","phonemes":[],"emotions":[]}', encoding="utf-8")
    device_dir = tmp_path / "device" / "dev1"
    device_dir.mkdir(parents=True)
    (device_dir / "deskbot-face.json").write_text('{"name":"d","phonemes":[],"emotions":[]}', encoding="utf-8")
    monkeypatch.setattr("deskbot_server.service.device_data_paths.DATA_DIR", tmp_path)
    from deskbot_server.dao.face_design_store import resolve_face_design_path

    assert resolve_face_design_path(device_id="dev1") == str(global_path)


def test_current_template_preserves_idle_and_lipsync():
    from deskbot_server.dao.face_design_store import resolve_face_design_path

    with open(resolve_face_design_path(), encoding="utf-8") as f:
        source = json.load(f)
    doc = normalize_face_design_doc(source)
    assert doc["idle"] == source["idle"]
    assert doc["lipsync"] == source["lipsync"]
    source["lipsync"]["classifier"] = "mfcc-vowel-v1"
    with pytest.raises(ValueError, match="lipsync"):
        normalize_face_design_doc(source)
