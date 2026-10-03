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
    assert CATEGORIES == ("面板", "战斗效果", "无效果", "BOSS 专用")
    assert catalog(types.SimpleNamespace(), {}) == []          # 残缺配置按空表处理


def test_boss_astrolabe_entries_have_their_own_category():
    # 克星·* 是 BOSS 专用：不做插件，也不计入未建模的战斗效果数
    astrolabe = dict([trace(50, "克星·超级伤害", "星灵", "攻击BOSS时，伤害上限提升至25万", ""),
                      trace(46, "星迹·团队格挡", "星灵", "全阵精灵格挡率+15%（不可叠加）", "")])
    items = catalog(cfg(astrolabe=astrolabe), {})
    boss = find(items, "星灵", "克星·超级伤害")
    assert boss["category"] == "BOSS 专用" and boss["plugin"] is None and "BOSS 专用" in boss["reason"]
    s = summary(items)
    assert s["counts"]["星灵"] == {"BOSS 专用": 1, "战斗效果": 1}
    assert s["unmodeled"]["星灵"] == ["星迹·团队格挡"]        # BOSS 专用不进未建模
    assert "BOSS 专用" in summary_text(items)


def test_panel_twinkle_entries_with_props_are_not_battle_effects():
    # 极限速度 / 舍命暴击的文字是面板属性，props 已计入面板 → 面板（不做插件）
    astrolabe = dict([trace(38, "星迹·极限速度", "星灵", "速度+40点，但全属性-20%", "速度+40#全属性率+-0.2"),
                      trace(49, "星迹·舍命暴击", "星灵", "暴击率+60%，但生命-50%", "暴击率+0.6#生命率+-0.5")])
    items = catalog(cfg(astrolabe=astrolabe), {})
    for name in ("星迹·极限速度", "星迹·舍命暴击"):
        it = find(items, "星灵", name)
        assert it["category"] == "面板" and "已由 props 计入面板" in it["reason"]


def test_unmodeled_battle_entry_gets_reason_from_table():
    # 未建模的条目在清单里写明缺什么
    from aoqi_sim.progression_catalog import NOT_MODELED

    astrolabe = dict([trace(29, "星迹·溅射免疫", "星灵", "受到的非直接伤害减少100%", "")])
    it = find(catalog(cfg(astrolabe=astrolabe), {}), "星灵", "星迹·溅射免疫")
    assert it["category"] == "战斗效果" and it["plugin"] is None
    assert it["reason"] == NOT_MODELED["星灵:星迹·溅射免疫"] and "非直接伤害" in it["reason"]


def test_first_ultimate_text_shared_by_many_exclusive_traces():
    astrolabe = dict([trace(110, "星迹·伊西多", "专属星灵", "首次超杀时，暴击率和伤害提升30%", ""),
                      trace(207, "星迹·梅尔", "专属星灵", "首次超杀时，暴击率和伤害提升30%", "")])
    items = catalog(cfg(astrolabe=astrolabe), {"星灵:星迹·伊西多"})
    assert find(items, "星灵", "星迹·伊西多")["plugin"] == "星灵:星迹·伊西多"
    assert find(items, "星灵", "星迹·梅尔")["shared"] == "星灵:星迹·伊西多"
