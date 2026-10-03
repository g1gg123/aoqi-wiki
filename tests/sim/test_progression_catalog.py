"""养成条目清单的分类测试（合成配置）。"""
import types

from aoqi_sim.progression_catalog import CATEGORIES, catalog, summary, summary_text


def cfg(stargod=None, astrolabe=None, badge=None):
    return types.SimpleNamespace(stargod=stargod or {}, astrolabe=astrolabe or {}, badge=badge or {})


def star(name, desc, props="null"):
    return {"name": name, "levels": {8: {"desc": desc, "props": props}}}


def trace(did, name, kind="星灵", twinkle="", props=""):
    return did, {"name": name, "kind": kind, "basic": "", "twinkle_desc": twinkle, "twinkle_props": props}


def badge(did, name, effect="", props="", levels=None):
    return did, {"name": name, "type": 0, "effect": effect, "props": props, "levels": levels or {}}


def find(items, source, name):
    return [it for it in items if it["source"] == source and it["name"] == name][0]


def test_panel_entry_when_text_matches_props():
    # 「增加起始气势:80」的 props 已计入面板 → 面板
    items = catalog(cfg(stargod={66: star("气贯星河", "增加起始气势:80", "起始气势+80")}), {})
    it = find(items, "星神", "气贯星河")
    assert it["category"] == "面板" and it["plugin"] is None and it["reason"] == "面板属性"


def test_panel_entry_when_wording_differs_from_props():
    # 文字写「降低对手格挡率」，props 写破击率：仍属于面板
    items = catalog(cfg(stargod={27: star("破尽天下", "降低对手格挡率:40%", "破击率+0.40")}), {})
    assert find(items, "星神", "破尽天下")["category"] == "面板"


def test_panel_entry_with_joined_attributes():
    items = catalog(cfg(stargod={86: star("守御圣印", "提升超物防和超魔防:24%", "超物防率+0.24#超魔防率+0.24")}), {})
    assert find(items, "星神", "守御圣印")["category"] == "面板"


def test_battle_entry_when_props_empty():
    items = catalog(cfg(stargod={77: star("弑戮无赦", "增加攻击伤害:12%-30%")}), {})
    it = find(items, "星神", "弑戮无赦")
    assert it["category"] == "战斗效果" and it["plugin"] is None
    assert "面板以外" in it["reason"]


def test_battle_entry_when_text_has_more_than_attributes():
    # 气贯星河后半句不是面板属性
    items = catalog(cfg(stargod={66: star("气贯星河", "增加起始气势:80；大回合开始时自身额外获得20点气势",
                                          "起始气势+80")}), {})
    assert find(items, "星神", "气贯星河")["category"] == "战斗效果"


def test_battle_entry_when_props_has_more_than_text():
    items = catalog(cfg(stargod={70: star("神圣命魂", "增加生命值:36%", "生命率+0.36#暴击率+0.1")}), {})
    it = find(items, "星神", "神圣命魂")
    assert it["category"] == "战斗效果" and "没有写在文字里" in it["reason"]


def test_no_effect_entries():
    stargod = {1: star("小碎片", ""), 79: star("万变金星", "可以选择变成任意金色星神，只能装备在万变格"),
               90: star("微灵星元", "可增加星神槽经验值")}
    for it in catalog(cfg(stargod=stargod), {}):
        assert it["category"] == "无效果" and it["plugin"] is None


def test_modeled_battle_entry_gets_plugin_id():
    items = catalog(cfg(stargod={77: star("弑戮无赦", "增加攻击伤害:12%-30%")}), {"星神:弑戮无赦"})
    it = find(items, "星神", "弑戮无赦")
    assert it["plugin"] == "星神:弑戮无赦" and it["reason"] == "" and it["shared"] is None


def test_astrolabe_core_is_panel_and_twinkle_effect_is_battle():
    astrolabe = dict([trace(0, "星迹·核心", "核心", "", "全属性率+0.15"),
                      trace(30, "星迹·满血防御", "星灵", "满血时，受伤减少30%", "")])
    items = catalog(cfg(astrolabe=astrolabe), {})
    assert find(items, "星灵", "星迹·核心")["category"] == "面板"
    assert find(items, "星灵", "星迹·满血防御")["category"] == "战斗效果"


def test_astrolabe_lit_from_props_is_panel():
    items = catalog(cfg(astrolabe=dict([trace(350, "星灵·暴击", "星灵", "暴击率+45%", "暴击率+0.45")])), {})
    assert find(items, "星灵", "星灵·暴击")["category"] == "面板"


def test_badge_levels_use_highest_level_and_exclusive_uses_top_level():
    badge_cfg = dict([badge(616, "神盾·锤炼技巧", levels={7: {"name": "7级", "effect": "暴击率+21%",
                                                              "props": "暴击率+0.21"}}),
                      badge(403, "通灵师元魂-减伤速度", effect="减伤+5%，速度+10", props="速度+10")])
    items = catalog(cfg(badge=badge_cfg), {"元魂:减伤+5%"})
    assert find(items, "元魂", "神盾·锤炼技巧")["category"] == "面板"
    it = find(items, "元魂", "通灵师元魂-减伤速度")
    assert it["category"] == "战斗效果" and it["shared"] == "元魂:减伤+5%" and it["plugin"] is not None


def test_shared_text_entries_point_to_one_plugin():
    # 同文案的两条专属星灵指向同一份规范插件
    astrolabe = dict([trace(104, "星迹·诺亚", "专属星灵", "满血时，暴击率和伤害提升20%", ""),
                      trace(112, "星迹·超神", "专属星灵", "满血时，暴击率和伤害提升20%", "")])
    items = catalog(cfg(astrolabe=astrolabe), {"星灵:星迹·诺亚"})
    assert find(items, "星灵", "星迹·诺亚")["plugin"] == "星灵:星迹·诺亚"
    assert find(items, "星灵", "星迹·超神")["shared"] == "星灵:星迹·诺亚"


def test_catalog_sorted_by_source_and_summary_counts():
    items = catalog(cfg(stargod={77: star("弑戮无赦", "增加攻击伤害:12%-30%"),
                                 1: star("小碎片", "")},
                        astrolabe=dict([trace(30, "星迹·满血防御", "星灵", "满血时，受伤减少30%", "")]),
                        badge=dict([badge(403, "通灵师元魂-减伤速度", effect="减伤+5%，速度+10")])), {})
    assert [it["source"] for it in items] == ["星神", "星神", "星灵", "元魂"]
    s = summary(items)
    assert s["counts"] == {"星神": {"战斗效果": 1, "无效果": 1}, "星灵": {"战斗效果": 1}, "元魂": {"战斗效果": 1}}
    assert s["total"] == 4 and s["modeled"] == {}
    text = summary_text(items)
    assert "养成条目清单：4 条" in text and "星神：战斗效果 1、无效果 1" in text
    assert "未建模的星神战斗效果：1 种" in text


def test_summary_dedupes_repeated_names():
    astrolabe = dict([trace(104, "星迹·诺亚", "专属星灵", "满血时，暴击率和伤害提升20%", ""),
                      trace(112, "星迹·超神", "专属星灵", "满血时，暴击率和伤害伤害提升20%", "")])
    text = summary_text(catalog(cfg(astrolabe=astrolabe), {}))
    assert "星灵战斗效果：2 种" in text


def test_categories_constant_and_empty_cfg():
    assert CATEGORIES == ("面板", "战斗效果", "无效果")
    assert catalog(types.SimpleNamespace(), {}) == []          # 残缺配置按空表处理
