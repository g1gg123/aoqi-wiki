# -*- coding: utf-8 -*-
"""Phase 4：三套模式规则与禁选配置（纯函数 / 文件读写，不加载官方资源）单测。

覆盖：模式别名与规范键、5+1 严格主力上限、排位防御之力开关、禁选三类规范化、
皮肤→本体归并、持久化 JSON 原子读写、运行时临时覆写、规则视图与口径红线常量。
"""
import json
import os

import pytest

from aoqi_sim import arena_config as ac


# ---------------------------------------------------------------- 模式规则

@pytest.mark.parametrize("alias,expected", [
    ("arena_classic", "arena_classic"), ("classic", "arena_classic"),
    ("经典", "arena_classic"), ("经典竞技场", "arena_classic"),
    ("arena_legend", "arena_legend"), ("legend", "arena_legend"),
    ("5+1", "arena_legend"), ("传奇竞技场", "arena_legend"),
    ("ranked", "ranked"), ("rank", "ranked"), ("pvp_ranked", "ranked"),
    ("排位赛", "ranked"),
])
def test_mode_aliases(alias, expected):
    assert ac.normalize_mode(alias) == expected


def test_mode_unknown_raises_chinese():
    with pytest.raises(ac.ModeRuleError) as excinfo:
        ac.normalize_mode("duel")
    assert "未知模式" in str(excinfo.value)


def test_mode_empty_default():
    assert ac.normalize_mode(None) is None
    assert ac.normalize_mode("  ") is None
    assert ac.normalize_mode("", default="ranked") == "ranked"


def test_mode_presets_contract():
    classic = ac.MODE_PRESETS["arena_classic"]
    legend = ac.MODE_PRESETS["arena_legend"]
    ranked = ac.MODE_PRESETS["ranked"]
    assert (classic.lineup, classic.main_limit, classic.link_limit) == ("6+1", 6, 1)
    assert (legend.lineup, legend.main_limit, legend.link_limit) == ("5+1", 5, 1)
    assert (ranked.lineup, ranked.main_limit, ranked.link_limit) == ("6+1", 6, 1)
    assert classic.defense_buff_enabled is False
    assert legend.defense_buff_enabled is False
    assert ranked.defense_buff_enabled is True
    assert list(ranked.defense_buff_ids) == [22, 24, 25]
    assert classic.defense_buff_ids == ()


def test_scene_mapping_roundtrip():
    for mode in ac.MODE_KEYS:
        assert ac.mode_of_scene(ac.scene_of_mode(mode)) == mode
    assert ac.scene_of_mode("ranked") == "排位赛"
    with pytest.raises(ac.ModeRuleError):
        ac.mode_of_scene("切磋")


def test_mode_labels_and_presets_json():
    assert "传奇" in ac.mode_label("legend")
    presets = ac.mode_presets()
    assert [item["mode"] for item in presets] == list(ac.MODE_KEYS)
    assert presets[1]["main_limit"] == 5
    assert presets[2]["defense_buff_enabled"] is True


# ---------------------------------------------------------------- 禁选规范化

def test_banlist_normalizes_dedupes_and_sorts():
    bans = ac.BanList([7532, "7433", 7532.0], [307605], ["807648"])
    assert bans.banned_species == (7433, 7532)
    assert bans.banned_heroes == (307605,)
    assert bans.banned_psychics == (807648,)
    assert not bans.is_empty()


@pytest.mark.parametrize("value", [0, -1, "abc", True, 1.5, {}])
def test_banlist_rejects_bad_ids(value):
    with pytest.raises(ac.ModeRuleError):
        ac.BanList([value])


def test_banlist_merged_and_dict():
    first = ac.BanList([7532], [], [])
    merged = first.merged({"banned_species": [6874], "banned_heroes": [307605]})
    assert merged.banned_species == (6874, 7532)
    assert merged.banned_heroes == (307605,)
    assert first.banned_species == (7532,)          # 不改原对象
    assert ac.normalize_bans(merged) is merged
    assert ac.normalize_bans(None).is_empty()


def test_expand_banned_species_merges_skins():
    mapping = {7533: 7532, 7534: 7532, 7532: 7532, 6874: 6874}
    base_of = lambda race: mapping.get(int(race), int(race))
    expanded = ac.expand_banned_species({"banned_species": [7532]}, base_of)
    assert 7532 in expanded
    assert ac.species_is_banned(7533, expanded, base_of) is True
    # 禁用皮肤 → 本体与同本体形态一起被拦
    expanded_skin = ac.expand_banned_species({"banned_species": [7534]}, base_of)
    assert 7532 in expanded_skin
    assert ac.species_is_banned(7532, expanded_skin, base_of) is True
    assert ac.species_is_banned(7533, expanded_skin, base_of) is True
    assert ac.species_is_banned(6874, expanded_skin, base_of) is False


def test_get_mode_rule_merges_bans_without_file_io(tmp_path):
    rule = ac.get_mode_rule("legend", bans={"banned_species": [7532]})
    assert rule.mode == "arena_legend" and rule.main_limit == 5
    assert rule.bans.banned_species == (7532,)
    assert rule.to_dict()["bans"]["banned_species"] == [7532]


# ---------------------------------------------------------------- 持久化

def test_load_missing_file_returns_empty(tmp_path):
    path = str(tmp_path / "nope.json")
    rules = ac.load_mode_rules(path)
    assert rules["version"] == ac.RULES_VERSION
    assert set(rules["modes"]) == set(ac.MODE_KEYS)
    assert all(not any(rules["modes"][key].values()) for key in ac.MODE_KEYS)


def test_save_and_update_one_mode(tmp_path):
    path = str(tmp_path / "rules.json")
    ac.save_mode_bans("arena_legend", [7532, 7433], [307605], [], path=path)
    rules = ac.load_mode_rules(path)
    assert rules["modes"]["arena_legend"]["banned_species"] == [7433, 7532]
    assert rules["modes"]["arena_classic"]["banned_species"] == []
    # 更新其它模式不覆盖已存模式
    ac.save_mode_bans("ranked", [6874], [], [807648], path=path)
    rules = ac.load_mode_rules(path)
    assert rules["modes"]["arena_legend"]["banned_heroes"] == [307605]
    assert rules["modes"]["ranked"]["banned_psychics"] == [807648]
    assert not os.path.exists(path + ".tmp")


def test_malformed_file_raises_chinese(tmp_path):
    path = str(tmp_path / "rules.json")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("{bad json")
    with pytest.raises(ac.ModeRuleError) as excinfo:
        ac.load_mode_rules(path)
    assert "禁选配置读取失败" in str(excinfo.value)


def test_normalize_rules_skips_unknown_mode_with_warning():
    warnings = []
    rules = ac.normalize_rules({"modes": {"duel": {"banned_species": [1]},
                                          "legend": {"banned_species": [7532]}}}, warnings)
    assert rules["modes"]["arena_legend"]["banned_species"] == [7532]
    assert any("未知模式" in text for text in warnings)


def test_runtime_override_beats_file(tmp_path):
    path = str(tmp_path / "rules.json")
    ac.save_mode_bans("arena_legend", [7532], [], [], path=path)
    try:
        assert ac.get_mode_bans("legend", path=path).banned_species == (7532,)
        ac.override_mode_bans("legend", [6874], [307605], [])
        assert ac.get_mode_bans("legend", path=path).banned_species == (6874,)
        assert ac.get_mode_rule("legend").bans.banned_heroes == (307605,)
        cleared = ac.clear_mode_overrides("legend")
        assert cleared == ["arena_legend"]
        assert ac.get_mode_bans("legend", path=path).banned_species == (7532,)
    finally:
        ac.clear_mode_overrides()


def test_rules_view_contract(tmp_path):
    path = str(tmp_path / "rules.json")
    ac.save_mode_bans("ranked", [7532], [307605], [807648], path=path)
    view = ac.rules_view(path=path)
    assert view["ok"] is True and view["path"] == path
    assert view["wilson_reference_only"] is True
    assert view["redlines"] == list(ac.REDLINES)
    ranked = [item for item in view["modes"] if item["mode"] == "ranked"][0]
    assert ranked["bans"]["banned_species"] == [7532]
    assert ranked["persisted_bans"]["banned_heroes"] == [307605]
    assert ranked["overridden"] is False
    assert view["reference_note"] == ac.WILSON_REFERENCE_NOTE


def test_redline_texts_are_frozen():
    assert ac.REDLINE_SIM == "模拟参考，不承诺真实胜率"
    assert ac.REDLINE_PROGRESSION == "星灵/星神/养成方案不随阵型代码自动同步"
    assert ac.REDLINES == (ac.REDLINE_SIM, ac.REDLINE_PROGRESSION)
    assert ac.WILSON_REFERENCE_ONLY is True
