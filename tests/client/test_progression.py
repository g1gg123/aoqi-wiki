from aoqi_client.progconfig import ProgConfig
from aoqi_client.progression import (decode_astrolabe, decode_badge, decode_pet, decode_shenjue,
                                     decode_stargod, parse_props)


def lv7(name, effect, props):
    return {7: {"name": "7级" + name, "effect": effect, "props": props}}


def trace(name, kind, desc, props, basic="全属性率+0.02"):
    return {"name": name, "kind": kind, "basic": basic, "twinkle_desc": desc, "twinkle_props": props}


def star(name, props, desc):
    return {"name": name, "levels": {8: {"props": props, "desc": desc}}}


# 摘自 2026-10-01 的真实配置（雍华绮羽·女帝用到的条目）
CFG = ProgConfig(
    badge={
        615: {"name": "神盾·夯实基础", "type": 0, "effect": "", "props": "",
              "levels": lv7("神盾·夯实基础", "超物攻、超魔攻+28800，超物防、超魔防+21600，生命+64800",
                            "超物攻+28800#超魔攻+28800#超物防+21600#超魔防+21600#生命+64800")},
        616: {"name": "神盾·锤炼技巧", "type": 0, "effect": "", "props": "",
              "levels": lv7("神盾·锤炼技巧",
                            "暴击率+21%，防暴率、命中率、闪避率、破击率、格挡率+28%，[抵抗之力]+84点，[强化之力]+100点",
                            "暴击率+0.21#防暴率+0.28#命中率+0.28#闪避率+0.28#破击率+0.28#格挡率+0.28"
                            "#抵抗之力+84#强化之力+100")},
        403: {"name": "通灵师元魂-减伤速度", "type": 1, "effect": "减伤+5%，速度+10", "props": "速度+10",
              "levels": {}},
        404: {"name": "通灵师元魂-小攻大防", "type": 1, "effect": "超物攻、超魔攻+3600，超物防、超魔防+7200",
              "props": "超物攻+3600#超魔攻+3600#超物防+7200#超魔防+7200", "levels": {}},
    },
    astrolabe={
        0: trace("星迹·核心", "核心", "", "", basic="全属性率+0.15"),
        1: trace("星迹·连结", "连结", "", "", basic="全属性率+0.03"),
        357: trace("星灵·生命", "星灵", "生命+20%", "生命率+0.2"),
        353: trace("星灵·闪避与强化", "星灵", "闪避率+60%，[强化之力]+150点", "闪避率+0.60#强化之力+150"),
        351: trace("星灵·防暴", "星灵", "防暴率+60%", "防暴率+0.60"),
        355: trace("星灵·格挡", "星灵", "格挡率+60%", "格挡率+0.60"),
        420: trace("星灵·女帝", "专属星灵", "生命+15%，防暴率+32%，格挡率+32%",
                   "生命率+0.15#防暴率+0.32#格挡率+0.32", basic="全属性率+0.05"),
    },
    stargod={
        66: star("气贯星河", "起始气势+80", "增加起始气势:80；大回合开始时（第一个大回合除外）自身额外获得20点气势"),
        65: star("神圣魔魂", "魔攻率+0.34#超魔攻率+0.17", "增加超魔攻值:17%,增加魔攻值:34%"),
        67: star("有如神助", "暴击率+0.66", "增加暴击率:66%"),
        69: star("天煞孤星", "null", "攻击1位目标后……"),
        76: star("戍御圣躯", "防暴率+0.88", "增加防暴率:88%"),
        86: star("守御圣印", "超物防率+0.24#超魔防率+0.24", "提升超物防和超魔防:24%"),
        70: star("神圣命魂", "生命率+0.36", "增加生命值:36%"),
        74: star("神罡霸体", "格挡率+0.88", "增加格挡率:88%"),
        80: star("万变红星", "null", "可以选择变成任意红色星神，只能装备在万变格"),
    },
    shenjue={1042: {"name": "神·通灵师源兽", "desc": "可由通灵师专属源兽突破，拥有疾风鸟的效果。"}},
)

RAW = {"id": 2102, "n": "雍华绮羽·女帝",
       "sgs": "66:8:66#65:8:65#67:8:67#69:8:69#76:8:76#86:8:86#70:8:70#74:8:80",
       "astrolabe": "0:1|1:1#357:1:1|1:1#353:1:0|1:1#351:1:1|1:1#355:1:0|420:1:1",
       "shenjue": "1042#1#12|8:7", "badge": "615:7#403:1|616:7#404:1",
       "sgep": "0.66#0.88#0.00#0.00#0.00#0.88", "bep": "0.21#0.28#0.28#0.28#0.28#0.28",
       "aep": "0.00#0.92#0.00#0.00#0.00#0.32", "lss": ""}


def test_parse_props():
    assert parse_props("暴击率+0.21#强化之力+100#暴击率+0.04") == {"暴击率": 0.25, "强化之力": 100.0}
    assert parse_props("null") == {} and parse_props("") == {} and parse_props(None) == {}
    assert parse_props("速度+-5#坏片段") == {"速度": -5.0}
    # 官方配置用减号表示降低，例如星神「反守为攻」：不能静默丢弃
    assert parse_props("超物攻率+0.09#超物防率-0.06") == {"超物攻率": 0.09, "超物防率": -0.06}


def test_decode_stargod():
    items, w = decode_stargod(RAW["sgs"], CFG)
    assert w == [] and len(items) == 8
    assert (items[2]["name"], items[2]["level"], items[2]["props"]) == ("有如神助", 8, {"暴击率": 0.66})
    assert items[7]["star_id"] == 80 and items[7]["star_name"] == "万变红星"
    assert items[0]["star_name"] == "" and items[0]["effect"].startswith("增加起始气势:80")
    assert items[3]["props"] == {}                                   # 天煞孤星只有特效


def test_decode_stargod_empty_slot_and_unknown():
    items, w = decode_stargod("0:0:0#999:8:999#67:3:67", CFG)
    assert [it["index"] for it in items] == [2, 3]
    assert items[0]["name"] == "未知(999)" and items[1]["props"] == {}
    assert any("999" in x for x in w) and any("没有 3 级" in x for x in w)


def test_mutable_gold_star_uses_transformed_effect_once_and_retains_origin():
    cfg = ProgConfig(badge={}, astrolabe={}, shenjue={}, stargod={
        54: star("命魂", "生命率+0.20", "增加生命值:20%"),
        79: star("万变金星", "null", "可以选择变成任意金色星神，只能装备在万变格"),
    })
    items, warnings = decode_stargod("54:8:79", cfg)
    assert warnings == []
    assert len(items) == 1
    assert items[0]["id"] == 54 and items[0]["name"] == "命魂"
    assert items[0]["star_id"] == 79 and items[0]["star_name"] == "万变金星"
    assert items[0]["props"] == {"生命率": 0.20}
    assert items[0]["effect"] == "增加生命值:20%"


def test_decode_astrolabe():
    items, w = decode_astrolabe(RAW["astrolabe"], CFG)
    assert w == [] and len(items) == 10           # 核心 + 4×(连结+星灵) + 专属星灵
    core = items[0]
    assert (core["kind"], core["twinkle"], core["active"], core["effect"]) == ("核心", None, True, "全属性率+0.15")
    life = items[2]
    assert (life["name"], life["segment"], life["twinkle"], life["props"]) == ("星灵·生命", 2, True, {"生命率": 0.2})
    dodge = items[4]
    assert (dodge["name"], dodge["lit"], dodge["twinkle"], dodge["active"], dodge["props"]) == \
        ("星灵·闪避与强化", True, False, False, {})
    assert dodge["effect"] == "闪避率+60%，[强化之力]+150点"
    assert items[-1]["kind"] == "专属星灵" and items[-1]["segment"] == 6


def test_decode_badge():
    items, w = decode_badge(RAW["badge"], CFG)
    assert w == []
    assert [(it["slot"], it["category"], it["name"], it["level"]) for it in items] == [
        (1, "元魂", "神盾·夯实基础", 7), (1, "专属元魂", "通灵师元魂-减伤速度", None),
        (2, "元魂", "神盾·锤炼技巧", 7), (2, "专属元魂", "通灵师元魂-小攻大防", None)]
    assert items[2]["props"]["强化之力"] == 100 and items[1]["props"] == {"速度": 10.0}
    items, _ = decode_badge("616:7#0:0|0:0", CFG)
    assert [it["name"] for it in items] == ["神盾·锤炼技巧"]


def test_decode_shenjue():
    info, w = decode_shenjue(RAW["shenjue"], CFG)
    assert w == [] and info["name"] == "神·通灵师源兽"
    assert (info["star_plan"], info["stage_plan"], info["star_level"], info["stage_level"]) == (1, 12, 8, 7)
    assert decode_shenjue("", CFG) == (None, [])
    info, w = decode_shenjue("7#1#1|1:1", CFG)
    assert info["name"] == "未知(7)" and w


def test_bad_formats_only_warn():
    assert decode_stargod("66:x", CFG)[0] == [] and "星神编码格式不对" in decode_stargod("66:x", CFG)[1][0]
    assert decode_astrolabe("0:1:1:1", CFG)[0] == []
    assert decode_badge("615:7#403:1#404:1", CFG)[0] == []
    assert decode_shenjue("1042#1|8:7", CFG)[0] is None


def test_decode_pet_powers_and_self_check():
    prog, w = decode_pet(RAW, CFG)
    assert w == []
    assert (prog["strengthen_power"], prog["resist_power"]) == (100, 84)
    assert prog["shenjue"]["name"] == "神·通灵师源兽" and len(prog["stargod"]) == 8


def test_decode_pet_self_check_mismatch():
    prog, w = decode_pet(dict(RAW, aep="0.00#0.50#0.00#0.00#0.00#0.32", sgep="坏"), CFG)
    assert len(w) == 1 and "天迹星轮特殊属性与服务器不一致" in w[0] and "雍华绮羽·女帝（实例 2102）" in w[0]


def test_equipment_variant_counts_and_floor():
    cfg = ProgConfig(badge={}, astrolabe={}, shenjue={},
                     stargod={6: star("星星之火", "闪避率+0.03#强化之力装备+8.6#抵抗之力装备+0.5", "")})
    prog, _ = decode_pet({"sgs": "6:8:6", "badge": "", "astrolabe": ""}, cfg)
    assert (prog["strengthen_power"], prog["resist_power"]) == (8, 0)


def test_decode_pet_warnings_prefixed_and_lss():
    prog, w = decode_pet(dict(RAW, badge="999:1#0:0", lss="1:2"), CFG)
    assert any(x.startswith("雍华绮羽·女帝（实例 2102）：元魂编号 999") for x in w)
    assert any("传说石" in x for x in w)
    assert prog["resist_power"] is None          # 元魂编号查不到，强化/抵抗不可信


def test_summary():
    s = decode_pet(RAW, CFG)[0]["summary"]
    assert s["stargod"] == ("气贯星河8、神圣魔魂8、有如神助8、天煞孤星8、戍御圣躯8、守御圣印8、神圣命魂8、"
                            "神罡霸体8(万变红星)")
    assert s["astrolabe"] == "闪耀：星灵·生命、星灵·防暴、星灵·女帝；未闪耀：星灵·闪避与强化、星灵·格挡"
    assert s["shenjue"] == "神·通灵师源兽 星8 阶7"
    assert s["badge"] == "神盾·夯实基础7+通灵师元魂-减伤速度；神盾·锤炼技巧7+通灵师元魂-小攻大防"


def test_summary_partial():
    raw = {"sgs": "", "astrolabe": "1:1#357:1:1", "shenjue": "", "badge": "0:0#403:1"}
    s = decode_pet(raw, CFG)[0]["summary"]
    assert s == {"stargod": "", "astrolabe": "闪耀：星灵·生命", "shenjue": "", "badge": "通灵师元魂-减伤速度"}


def test_shenjue_zero_is_empty():
    # 审查 Important 1：编号 0 表示没有源兽
    assert decode_shenjue("0#0#0|0:0", CFG) == (None, [])


def test_powers_none_when_source_unreliable():
    # 审查 Important 2/3：来源解码出问题时强化/抵抗不可信，留空；该来源不再做自检，避免重复 warning
    prog, w = decode_pet(dict(RAW, badge="615:7:1|616:7:1"), CFG)
    assert prog["strengthen_power"] is None and prog["resist_power"] is None
    assert len(w) == 1 and "元魂编码格式不对" in w[0]
    prog, w = decode_pet(dict(RAW, sgs="999:8:999"), CFG)
    assert prog["strengthen_power"] is None and not any("特殊属性与服务器不一致" in x for x in w)


def test_non_string_fields_do_not_crash():
    # 审查 Minor 3（上调为 Important）：AMF3 字段类型意外时只记 warning
    prog, w = decode_pet(dict(RAW, sgs=123, badge=["x"], astrolabe={"a": 1}, shenjue=5), CFG)
    assert prog["stargod"] == [] and prog["strengthen_power"] is None
    assert sum("格式不对" in x for x in w) == 4
