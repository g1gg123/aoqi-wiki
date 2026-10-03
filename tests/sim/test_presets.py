import copy
import json
from pathlib import Path

import pytest

from aoqi_sim.presets import PresetError, build_scene, load_presets, parse_team_item
from aoqi_sim.plugins import load_dir
from aoqi_sim.handlers import load_scene_handlers


def preset(scene=None, status="待验证"):
    return {"id": "测试", "name": "测试场景", "kind": "pve", "status": status,
            "scene": scene if scene is not None else {"lineup": "6+1"}}


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_load_presets(tmp_path):
    data = preset({"plugins": {"1": ["插件"]}})
    write(tmp_path / "a.json", data)
    nested = tmp_path / "子目录"
    nested.mkdir()
    (nested / "bad.json").write_text("无效", encoding="utf-8")
    assert load_presets(tmp_path) == {"测试": data}


@pytest.mark.parametrize("change", [
    {"extra": 1}, {"id": ""}, {"name": 1}, {"kind": "其他"}, {"status": "其他"},
    {"note": None}, {"source": []}, {"scene": None}, {"scene": {"seed": 1}},
    {"scene": {"extra": 1}}, {"scene": {"max_rounds": 0}},
    {"scene": {"pvp": "true"}},
    {"scene": {"plugins": {"2": []}}}, {"scene": {"handlers": {"1": ["无效"]}}},
    {"scene": {"resources": {"0": {"能量": {"value": -1}}}}},
])
def test_load_rejects_bad_fields(tmp_path, change):
    data = preset()
    data.update(change)
    path = tmp_path / "bad.json"
    write(path, data)
    with pytest.raises(PresetError) as exc:
        load_presets(tmp_path)
    assert str(path) in str(exc.value)


def test_load_duplicate(tmp_path):
    write(tmp_path / "a.json", preset())
    write(tmp_path / "b.json", preset())
    with pytest.raises(PresetError, match="b.json"):
        load_presets(tmp_path)


def test_load_invalid_json(tmp_path):
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    with pytest.raises(PresetError, match="bad.json"):
        load_presets(tmp_path)


def test_load_missing_directory(tmp_path):
    assert load_presets(tmp_path / "不存在") == {}


@pytest.mark.parametrize("text, expected", [
    ("1:scene.shenyunsiling-4", ("1", "scene.shenyunsiling-4")),
    ("1:scene:终湮降临", ("1", "scene:终湮降临")),
])
def test_parse_team_item(text, expected):
    assert parse_team_item(text) == expected


@pytest.mark.parametrize("text", ["2:插件", "0:", "插件", ":插件"])
def test_parse_bad_team_item(text):
    with pytest.raises(ValueError):
        parse_team_item(text)


def test_build_only_preset_deep_copies():
    data = preset({"rules": {"嵌套": [1]}}, "实战验证")
    scene, warnings = build_scene(data)
    assert scene == data["scene"] and warnings == []
    scene["rules"]["嵌套"].append(2)
    assert data["scene"]["rules"]["嵌套"] == [1]


def test_build_only_additions():
    scene, warnings = build_scene(None, [("0", "插件")], [("1", "scene:场景")])
    assert scene == {"plugins": {"0": ["插件"], "1": []},
                     "handlers": {"0": [], "1": ["scene:场景"]}}
    assert warnings == []


def test_build_merges_and_deduplicates():
    data = preset({"plugins": {"1": ["甲"]}, "lineup": "6+1"})
    original = copy.deepcopy(data)
    scene, _ = build_scene(data, [("1", "甲"), ("1", "乙"), ("1", "乙")])
    assert scene == {"plugins": {"0": [], "1": ["甲", "乙"]},
                     "handlers": {"0": [], "1": []}, "lineup": "6+1"}
    assert data == original


def test_build_lists_all_unknown_ids():
    data = preset({"plugins": {"1": ["甲", "乙"]}, "handlers": {"0": ["scene:丙"]}})
    with pytest.raises(PresetError) as exc:
        build_scene(data, known_plugins={}, known_handlers=set())
    assert all(item in str(exc.value) for item in ("甲", "乙", "scene:丙"))


@pytest.mark.parametrize("status, count", [("待验证", 2), ("文档确认", 2), ("实战验证", 1)])
def test_build_warnings(status, count):
    data = preset({"plugins": {"0": ["甲"], "1": ["甲", "乙"]}}, status)
    _, warnings = build_scene(data, known_plugins={
        "甲": {"name": "甲插件", "status": "待验证"},
        "乙": {"name": "乙插件", "status": "文档确认"}})
    assert len(warnings) == count
    assert "甲" in warnings[-1] and "甲插件" in warnings[-1]


def test_build_empty():
    assert build_scene(None) == (None, [])


def test_real_presets():
    root = Path(__file__).resolve().parents[2]
    data = load_presets(root / "presets")
    assert set(data) == {"光殒终章-路因加德", "神运死令-4", "排位赛", "经典竞技场", "传奇竞技场"}
    plugins = load_dir(root / "plugins")
    handlers = set(load_scene_handlers())
    for item in data.values():
        build_scene(item, known_plugins=plugins, known_handlers=handlers)
    assert all(data[name]["scene"]["pvp"] is True for name in ("排位赛", "经典竞技场", "传奇竞技场"))
    assert data["光殒终章-路因加德"]["scene"].get("pvp", False) is False
