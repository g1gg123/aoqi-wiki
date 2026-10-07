"""精灵插件登记的校验、排序与目录约定。"""
import json
from pathlib import Path

import pytest

from aoqi_sim import assemble
from aoqi_sim.effects import PluginError
from aoqi_sim.plugins import load_plugin


def plugin(pid="精灵:1:测试", **fields):
    data = {"id": pid, "name": "测试", "status": "待验证", "triggers": [
        {"when": "开战", "target": "自身", "do": [
            {"effect": "属性加成", "stat": "双攻", "value": 1}]}]}
    data.update(fields)
    return data


@pytest.mark.parametrize("entry, message", [
    ({"text": "原句"}, "races"),
    ({"races": [], "text": "原句"}, "races"),
    ({"races": [1], "text": ""}, "text"),
    ({"races": [1]}, "text"),
    ({"races": [1], "text": "原句", "attach": "其他"}, "attach"),
    ({"races": [1], "text": "原句", "order": 1.5}, "order"),
    ({"races": [1], "text": "原句", "order": True}, "order"),
    ({"races": [True], "text": "原句"}, "races"),
    ({"races": ["1"], "text": "原句"}, "races"),
    ({"races": 1, "text": "原句"}, "races"),
    ({"races": [1], "text": 1}, "text"),
    (None, "对象"),
])
def test_register_rejects_invalid_entry(entry, message):
    with pytest.raises(PluginError, match=message):
        load_plugin(plugin(register=[entry]), "测试文件")


@pytest.mark.parametrize("value", [None, {}, "登记"])
def test_register_requires_list(value):
    with pytest.raises(PluginError, match="register.*列表"):
        load_plugin(plugin(register=value))


def test_register_normalizes_defaults_and_preserves_text():
    entry = {"races": [1, 2], "text": "原句\n第二行"}
    explicit = {"races": [3], "text": "另一句", "order": -1, "attach": "on_clause"}
    assert load_plugin(plugin(register=[entry, explicit]))["register"] == [
        dict(entry, order=0, attach="always"), explicit]
    assert load_plugin(plugin())["register"] == []
    assert load_plugin(plugin(register=[]))["register"] == []
    assert entry == {"races": [1, 2], "text": "原句\n第二行"}


def test_registry_generation_sorts_order_path_and_index(tmp_path):
    entries = [
        ("SSS/z.json", "精灵:1:后", [
            {"races": [1], "text": "优先", "order": -1, "attach": "on_clause"},
            {"races": [1], "text": "最后"}]),
        ("SP/b.json", "精灵:2:中", [{"races": [1], "text": "中间"}]),
        ("SP/a.json", "精灵:3:前", [
            {"races": [1, 2], "text": "第一句"},
            {"races": [1], "text": "第二句", "attach": "always"}]),
    ]
    for name, pid, register in entries:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(plugin(pid, register=register)), encoding="utf-8")
    (tmp_path / "README.md").write_text("目录说明", encoding="utf-8")
    registry, on_clause = assemble.build_spirit_registry(tmp_path)
    assert registry == {
        1: [("精灵:1:后", "优先"), ("精灵:3:前", "第一句"),
            ("精灵:3:前", "第二句"), ("精灵:2:中", "中间"), ("精灵:1:后", "最后")],
        2: [("精灵:3:前", "第一句")],
    }
    assert on_clause == {"精灵:1:后"}


def test_real_spirit_registry_and_filenames():
    pids = [pid for pid, text in assemble.SPIRIT_PLUGINS[7397]]
    assert pids.index("精灵:7397:圣盾形态") < pids.index("精灵:7397:阿瑞斯")
    assert assemble.ON_CLAUSE_PLUGINS == {"精灵:7319:克制降魂"}
    root = Path(__file__).resolve().parents[2] / "plugins" / "spirits"
    assert not list(root.glob("*.json"))
    paths = list(root.rglob("*.json"))
    assert paths
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        assert path.name.startswith(data["id"].split(":")[1] + "-")
