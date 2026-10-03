"""养成编码 → 插件项的装配测试（合成配置）。"""
import types

from aoqi_sim.progression_plugins import progression_items, _params_from_spec


def cfg(stargod=None, astrolabe=None, badge=None):
    return types.SimpleNamespace(stargod=stargod or {}, astrolabe=astrolabe or {}, badge=badge or {})


def star(name, desc, props="null", levels=None):
    return {"name": name, "levels": levels or {8: {"desc": desc, "props": props}}}


KNIFE = star("弑戮无赦", "增加攻击伤害:12%-30%")
HATE = star("诛敌不息", "增加攻击伤害:8%-20%")
PLUGINS = {"星神:弑戮无赦": {"params": {"min": 0.12, "max": 0.30}},
           "星神:诛敌不息": {"params": {"min": 0.08, "max": 0.20}},
           "元魂:觉醒减伤": {"params": {"value": 0.05}}}


def test_level_params_from_description():
    # 6 级：6%-18%；8 级：12%-30%
    cfg6 = cfg(stargod={77: star("弑戮无赦", "", levels={
        6: {"desc": "增加攻击伤害:6%-18%", "props": "null"},
        8: {"desc": "增加攻击伤害:12%-30%", "props": "null"}})})
    items, unmodeled, warnings = progression_items({"stargod": "77:6:77"}, cfg6, PLUGINS)
    assert items == [{"id": "星神:弑戮无赦", "params": {"min": 0.06, "max": 0.18}}]
    assert unmodeled == [] and warnings == []
    items, _, _ = progression_items({"stargod": "77:8:77"}, cfg6, PLUGINS)
    assert items == [{"id": "星神:弑戮无赦", "params": {"min": 0.12, "max": 0.30}}]


def test_unparsable_level_keeps_default_and_is_listed():
    # 6 级说明被改坏：min 取不到就用默认值，并把这一项记进未建模
    cfg6 = cfg(stargod={77: star("弑戮无赦", "", levels={6: {"desc": "增加攻击伤害:很多", "props": "null"}})})
    items, unmodeled, warnings = progression_items({"stargod": "77:6:77"}, cfg6, PLUGINS)
    assert items == [{"id": "星神:弑戮无赦", "params": {"min": 0.12, "max": 0.30}}]
    assert unmodeled == ["星神：弑戮无赦（6级）"]
    assert any("参数 min 取不到" in w for w in warnings)


def test_two_random_plugins_keep_own_params():
    cfg8 = cfg(stargod={77: KNIFE, 87: HATE})
    items, unmodeled, _ = progression_items({"stargod": "77:8:77#87:8:87"}, cfg8, PLUGINS)
    assert items == [{"id": "星神:弑戮无赦", "params": {"min": 0.12, "max": 0.30}},
                     {"id": "星神:诛敌不息", "params": {"min": 0.08, "max": 0.20}}]
    assert unmodeled == []


def test_panel_and_no_effect_entries_not_listed():
    cfg8 = cfg(stargod={66: star("气贯星河", "增加起始气势:80", "起始气势+80"), 1: star("小碎片", "")})
    assert progression_items({"stargod": "66:8:66#1:8:1"}, cfg8, PLUGINS) == ([], [], [])


def test_inactive_astrolabe_item_is_skipped():
    # 合成的灵初时代星灵（「星灵·」前缀才装配，星迹/星运归灵初前）
    astrolabe = {30: {"name": "星灵·测试", "kind": "星灵", "basic": "", "twinkle_desc": "满血时，受伤减少30%",
                      "twinkle_props": ""}}
    plugins = {"星灵:星灵·测试": {"params": {"value": 0.3}}}
    items, _, _ = progression_items({"astrolabe": "30:1:1"}, cfg(astrolabe=astrolabe), plugins)
    assert items == [{"id": "星灵:星灵·测试", "params": {"value": 0.3}}]
    # 第二段是 0：未闪耀，不装配
    assert progression_items({"astrolabe": "30:1:0"}, cfg(astrolabe=astrolabe), plugins) == ([], [], [])


def test_exclusive_badge_second_segment_zero_is_skipped():
    badge = {615: {"name": "神盾·夯实基础", "type": 0, "effect": "", "props": "",
                   "levels": {7: {"name": "7级", "effect": "超物攻、超魔攻+28800",
                                  "props": "超物攻+28800#超魔攻+28800"}}},
             403: {"name": "通灵师元魂-减伤速度", "type": 1, "effect": "减伤+5%，速度+10", "props": "速度+10",
                   "levels": {}}}
    items, _, _ = progression_items({"badge": "615:7#403:1"}, cfg(badge=badge), PLUGINS)
    assert items == [{"id": "元魂:觉醒减伤", "params": {"value": 0.05}}]
    # 专属元魂第二段是 0：未激活，不装配
    assert progression_items({"badge": "615:7#403:0"}, cfg(badge=badge), PLUGINS) == ([], [], [])


def test_unmodeled_battle_entry_named_with_level():
    cfg8 = cfg(stargod={84: star("福虎佑灵", "首次受到攻击时，提升超物防和超魔防:0%。提升双防：48%")})
    items, unmodeled, _ = progression_items({"stargod": "84:8:84"}, cfg8, PLUGINS)
    assert items == [] and unmodeled == ["星神：福虎佑灵（8级）"]


def test_unmodeled_battle_entries_dedupe_in_order():
    cfg8 = cfg(stargod={84: star("福虎佑灵", "首次受到攻击时，提升超物防和超魔防:0%。提升双防：48%")})
    items, unmodeled, _ = progression_items({"stargod": "84:8:84#84:8:84"}, cfg8, PLUGINS)
    assert unmodeled == ["星神：福虎佑灵（8级）"]


def test_missing_and_broken_codes_are_tolerated():
    assert progression_items(None, cfg(), PLUGINS) == ([], [], [])
    assert progression_items({}, cfg(), PLUGINS) == ([], [], [])
    items, unmodeled, warnings = progression_items({"stargod": "坏编码"}, cfg(), PLUGINS)
    assert items == [] and unmodeled == [] and any("星神编码" in w for w in warnings)


def test_unknown_number_not_silently_dropped():
    items, unmodeled, _ = progression_items({"stargod": "999:8:999"}, cfg(), PLUGINS)
    assert items == [] and unmodeled == ["星神：未知(999)（8级）"]


def test_params_spec_skips_unknown_defaults():
    # 插件没有声明的参数不参与解析
    params, reasons = _params_from_spec("星神:弑戮无赦", "增加攻击伤害:12%-30%", {"min": 0.12})
    assert params == {"min": 0.12} and reasons == []


def test_new_stargod_plugins_parse_their_level_params():
    plugins = {"星神:乘胜追击": {"params": {"crit": 0.4, "times": 2}},
               "星神:福虎佑灵": {"params": {"value": 0.48}}}
    cfg7 = cfg(stargod={
        81: star("乘胜追击", "", levels={7: {"desc": "超杀或超必杀后，下次出手增加暴击率:0%（可触发2次）。"
                                                  "己阵任意精灵释放超杀后，自身获得:暴击率提升20%"
                                                  "（持续2次完整出手，可叠加；可触发2次）",
                                            "props": "null"}}),
        84: star("福虎佑灵", "", levels={7: {"desc": "首次受到攻击时，提升超物防和超魔防:0%。"
                                                  "提升双防：42%（持续1个大回合）", "props": "null"}})})
    items, unmodeled, warnings = progression_items({"stargod": "81:7:81#84:7:84"}, cfg7, plugins)
    assert items == [{"id": "星神:乘胜追击", "params": {"crit": 0.2, "times": 2}},
                     {"id": "星神:福虎佑灵", "params": {"value": 0.42}}]
    assert unmodeled == [] and warnings == []
