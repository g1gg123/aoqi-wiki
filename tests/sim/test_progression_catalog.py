"""养成条目清单的分类测试（合成配置）。"""
import types

from aoqi_sim.progression_catalog import CATEGORIES, catalog, summary, summary_text


def cfg(stargod=None, astrolabe=None, badge=None):
    return types.SimpleNamespace(stargod=stargod or {}, astrolabe=astrolabe or {}, badge=badge or {})


def star(name, desc, props="null"):
    return {"name": name, "levels": {8: {"desc": desc, "props": props}}}


def trace(did, name, kind="星灵", twinkle="", props=""):
    return did, {"name": name, "kind": kind, "basic": "", "twinkle_desc": twinkle, "twinkle_props": props}


def badge(did, name, effect="", props="", levels=None, kind=1):
    """kind=1 是专属元魂（觉醒），kind=0 是通用元魂。"""
    return did, {"name": name, "type": kind, "effect": effect, "props": props, "levels": levels or {}}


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


def test_astrolabe_core_is_panel_and_pre_lingchu_twinkle_is_ignored():
    # 只做「星灵·」前缀（灵初时代）；星迹/星运时代的星灵归「灵初前」，不做插件也不计未建模
    astrolabe = dict([trace(0, "星迹·核心", "核心", "", "全属性率+0.15"),
                      trace(30, "星迹·满血防御", "星灵", "满血时，受伤减少30%", ""),
                      trace(91, "星运·普攻伤害", "星灵", "普攻时，伤害提升20%", "")])
    items = catalog(cfg(astrolabe=astrolabe), {"星灵:星迹·满血防御"})
    assert find(items, "星灵", "星迹·核心")["category"] == "面板"
    for name in ("星迹·满血防御", "星运·普攻伤害"):
        it = find(items, "星灵", name)
        assert it["category"] == "灵初前" and it["plugin"] is None
    assert summary(items)["unmodeled"] == {}


def test_astrolabe_lit_from_props_is_panel():
    items = catalog(cfg(astrolabe=dict([trace(350, "星灵·暴击", "星灵", "暴击率+45%", "暴击率+0.45")])), {})
    assert find(items, "星灵", "星灵·暴击")["category"] == "面板"


def test_badge_levels_use_highest_level_and_exclusive_uses_top_level():
    badge_cfg = dict([badge(616, "神盾·锤炼技巧", levels={7: {"name": "7级", "effect": "暴击率+21%",
                                                              "props": "暴击率+0.21"}}, kind=0),
                      badge(403, "通灵师元魂-减伤速度", effect="减伤+5%，速度+10", props="速度+10")])
    items = catalog(cfg(badge=badge_cfg), {"元魂:觉醒减伤"})
    assert find(items, "元魂", "神盾·锤炼技巧")["category"] == "面板"
    it = find(items, "元魂", "通灵师元魂-减伤速度")
    assert it["category"] == "战斗效果" and it["shared"] == "元魂:觉醒减伤" and it["plugin"] is not None


def test_shared_text_entries_point_to_one_plugin():
    # 同文案的两条专属元魂觉醒指向同一份规范插件
    badge_cfg = dict([badge(403, "通灵师元魂-减伤速度", effect="减伤+5%，速度+10", props="速度+10"),
                      badge(647, "解神元魂-减伤速度", effect="减伤+5%，速度+10", props="速度+10")])
    items = catalog(cfg(badge=badge_cfg), {"元魂:觉醒减伤"})
    for name in ("通灵师元魂-减伤速度", "解神元魂-减伤速度"):
        assert find(items, "元魂", name)["shared"] == "元魂:觉醒减伤"


def test_pre_lingchu_badges_are_ignored():
    # 旧通用元魂（type=0，非夯实基础/锤炼技巧）与旧觉醒的 3% 增减伤都归「灵初前」
    badge_cfg = dict([badge(1, "神速·命闪", levels={8: {"name": "8级",
                                                    "effect": "命中率+15%，闪避率+5%，每次闪避后伤害提升10%",
                                                    "props": ""}}, kind=0),
                      badge(23, "女帝觉醒2", effect="减伤+3%，生命+3000", props="生命+3000")])
    items = catalog(cfg(badge=badge_cfg), {"元魂:觉醒减伤"})
    for name in ("神速·命闪", "女帝觉醒2"):
        it = find(items, "元魂", name)
        assert it["category"] == "灵初前" and it["plugin"] is None and it["shared"] is None


def test_catalog_sorted_by_source_and_summary_counts():
    items = catalog(cfg(stargod={77: star("弑戮无赦", "增加攻击伤害:12%-30%"),
                                 1: star("小碎片", "")},
                        astrolabe=dict([trace(30, "星迹·满血防御", "星灵", "满血时，受伤减少30%", "")]),
                        badge=dict([badge(403, "通灵师元魂-减伤速度", effect="减伤+5%，速度+10")])), {})
    assert [it["source"] for it in items] == ["星神", "星神", "星灵", "元魂"]
    s = summary(items)
    assert s["counts"] == {"星神": {"战斗效果": 1, "无效果": 1}, "星灵": {"灵初前": 1}, "元魂": {"战斗效果": 1}}
    assert s["total"] == 4 and s["modeled"] == {}
    text = summary_text(items)
    assert "养成条目清单：4 条" in text and "星神：战斗效果 1、无效果 1" in text
    assert "未建模的星神战斗效果：1 种" in text


def test_summary_dedupes_repeated_names():
    stargod = {77: star("弑戮无赦", "增加攻击伤害:12%-30%"), 87: star("诛敌不息", "增加攻击伤害:8%-20%")}
    text = summary_text(catalog(cfg(stargod=stargod), {}))
    assert "星神战斗效果：2 种" in text


def test_categories_constant_and_empty_cfg():
    assert CATEGORIES == ("面板", "战斗效果", "无效果", "BOSS 专用", "灵初前")
    assert catalog(types.SimpleNamespace(), {}) == []          # 残缺配置按空表处理


def test_boss_astrolabe_entries_have_their_own_category():
    # 克星·* 是 BOSS 专用：不做插件，也不计入未建模的战斗效果数
    astrolabe = dict([trace(50, "克星·超级伤害", "星灵", "攻击BOSS时，伤害上限提升至25万", ""),
                      trace(46, "星迹·团队格挡", "星灵", "全阵精灵格挡率+15%（不可叠加）", "")])
    items = catalog(cfg(astrolabe=astrolabe), {})
    boss = find(items, "星灵", "克星·超级伤害")
    assert boss["category"] == "BOSS 专用" and boss["plugin"] is None and "BOSS 专用" in boss["reason"]
    s = summary(items)
    assert s["counts"]["星灵"] == {"BOSS 专用": 1, "灵初前": 1}
    assert "星灵" not in s["unmodeled"]                       # BOSS 专用、灵初前都不进未建模
    assert "BOSS 专用" in summary_text(items)


def test_kept_old_star_is_still_assembled():
    # 星运·神盾克星是例外：神运时空、绝驭时空·龙尊仍常用，按战斗效果建模
    astrolabe = dict([trace(92, "星运·神盾克星", "星灵", "攻击神盾精灵时，伤害提升25%", ""),
                      trace(14, "星迹·神盾克星", "星灵", "攻击神盾精灵时，伤害提升25%", "")])
    items = catalog(cfg(astrolabe=astrolabe), {"星灵:星运·神盾克星"})
    assert find(items, "星灵", "星运·神盾克星")["plugin"] == "星灵:星运·神盾克星"
    assert find(items, "星灵", "星迹·神盾克星")["category"] == "灵初前"
