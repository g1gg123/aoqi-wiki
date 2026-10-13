"""伴生单位定义的纯函数（从 Engine.create_companion / create_summon 抽出，行为不变）。"""
import pytest

from aoqi_sim.companion import CompanionError, companion_spec, summon_spec


def owner(**more):
    spec = {"uid": "0:1", "team": 0, "slot": 4, "race_id": 6777, "name": "以撒", "element": "23",
            "panel": {"生命": 100, "超物攻": 50}, "plugins": ["养成:星神", "子句:6777:normal:0"],
            "tags": [], "relation": None}
    spec.update(more)
    return spec


def test_clone_copies_source_and_takes_owner_panel():
    source = {"uid": "1:3", "team": 1, "slot": 0, "race_id": 7000, "name": "被克隆",
              "panel": {"生命": 999}, "plugins": ["继承:契约天命", "子句:7000:ultimate:0"],
              "skills": {"normal": {"id": 1}}, "attack_kind": None}
    spec = companion_spec(owner(), "克隆", "0:1#克隆", 2, source_spec=source, virtual_contract=7396)
    assert spec["uid"] == "0:1#克隆" and spec["fighter_id"] == "0:1#克隆"
    assert spec["team"] == 0 and spec["slot"] == 2
    assert spec["panel"] == {"生命": 100, "超物攻": 50}
    assert spec["plugins"] == ["子句:7000:ultimate:0"]          # 去掉「继承:」
    assert spec["name"] == "以撒"
    assert spec["relation"] == {"kind": "克隆", "owner": "0:1", "source": "1:3"}
    assert spec["initial"] is None and spec["handlers"] == []
    assert spec["virtual_contract"] == 7396
    assert source["plugins"] == ["继承:契约天命", "子句:7000:ultimate:0"]   # 不改入参


def test_alien_uses_owner_template_and_inherits_plugins():
    template = {"race_id": 6856, "name": "异灵", "plugins": ["子句:6856:normal:0"], "tags": []}
    spec = companion_spec(owner(companion=template, race_id=6855), "异灵", "0:1#异灵", 4)
    assert spec["slot"] == 4 and spec["race_id"] == 6856
    assert spec["element"] == "23" and "异灵" in spec["tags"]
    assert spec["relation"] == {"kind": "异灵", "owner": "0:1"}
    assert "子句:6856:normal:0" in spec["plugins"]
    assert template["plugins"] == ["子句:6856:normal:0"]          # 不改入参


def test_alien_without_template_raises():
    with pytest.raises(CompanionError):
        companion_spec(owner(), "异灵", "0:1#异灵", 4)


def test_unknown_kind_raises():
    with pytest.raises(CompanionError):
        companion_spec(owner(), "神使", "x", 0)


def test_summon_spec():
    template = {"uid": "0:7573", "race_id": 7573, "plugins": [], "initial": {"max_hp": 1}}
    spec = summon_spec(owner(summon=template), "0:9", 8)
    assert spec["uid"] == "0:9" and spec["slot"] == 8 and spec["team"] == 0
    assert spec["relation"] == {"kind": "天觉契约", "owner": "0:1"}
    assert spec["_summon_hero_applied"] is True
    assert template["uid"] == "0:7573"
    with pytest.raises(CompanionError):
        summon_spec(owner(), "0:9", 8)
