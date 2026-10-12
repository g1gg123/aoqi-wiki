import pytest

from aoqi_client.avm import Call
from aoqi_client.panel import (PanelError, compute_panel, parse_base_stats, progression_props,
                               sacred_plans, sacred_props, template_codes, template_key)
from aoqi_client.progression import decode_badge

from .test_progression import CFG, RAW

PROP_NAMES = ["物攻种族", "魔攻种族", "超攻种族", "物防种族", "魔防种族", "超防种族", "超物攻种族",
              "超魔攻种族", "超物防种族", "超魔防种族", "速度种族", "生命种族", "命中率", "闪避率",
              "破击率", "格挡率", "暴击率", "防暴率"]
GIFT_NAMES = ["生命", "物攻", "物防", "魔攻", "魔防", "超攻", "超防", "速度", "超物攻", "超物防", "超魔攻", "超魔防"]
EQUIP_NAMES = ["超物攻", "超魔攻", "超物防", "超魔防", "生命", "速度"]
# 雍华绮羽·女帝（raceId 6982）的官方基础数据
XML = ('<config><pet>'
       '<petdata BasicExp="20" growthValue="1.5" RaceId="6982" rankSub="1" BaseStatuses='
       '"0#0#0#0#0#0#0#22037#7087#8859#1401#176760#2.06#0.12#0.1#0.1#0.1#0.1" />'
       '<petdata growthValue="" RaceId="1" BaseStatuses="472#0#443" />'
       '</pet></config>')


def plan(levels):
    return Call(None, "SE_StarDefine", [1, "1", [Call(None, "SE_LevelDefine", [lv, vals]) for lv, vals in levels]])


STAR = {"1": plan([(7, [50400] * 5 + [340]), (8, [57600] * 5 + [350])])}
STAGE = {"12": plan([(6, [21600, 21600, 43200, 43200, 64800, 0]),
                     (7, [25200, 25200, 50400, 50400, 75600, 0])])}


def test_parse_base_stats_skips_malformed_records():
    base = parse_base_stats(XML, PROP_NAMES)
    assert list(base) == [6982]
    assert base[6982]["growth"] == 1.5
    assert base[6982]["stats"]["生命种族"] == 176760 and base[6982]["stats"]["防暴率"] == 0.1
    with pytest.raises(PanelError):
        parse_base_stats("<config/>", PROP_NAMES)


def test_sacred_props_uses_given_or_max_levels():
    stars, stages = sacred_plans(STAR), sacred_plans(STAGE)
    got = sacred_props("1042#1#12", 8, 7, stars, stages, EQUIP_NAMES)
    assert got == {"超物攻": 82800, "超魔攻": 82800, "超物防": 108000, "超魔防": 108000,
                   "生命": 133200, "速度": 350}
    assert sacred_props("1042#1#12", None, None, stars, stages, EQUIP_NAMES) == got
    with pytest.raises(PanelError):
        sacred_props("1042#1#12", 9, 7, stars, stages, EQUIP_NAMES)
    with pytest.raises(PanelError):
        sacred_props("1042#1", 8, 7, stars, stages, EQUIP_NAMES)


def test_inactive_exclusive_badge_is_not_counted():
    items, w = decode_badge("615:7#403:0|616:7#404:1", CFG)
    assert w == []
    assert [(x["id"], x["active"]) for x in items] == [(615, True), (403, False), (616, True), (404, True)]


def test_compute_panel_matches_real_server_panel():
    """女帝 2102 的服务器最终面板，逐项精确相等。"""
    base = parse_base_stats(XML, PROP_NAMES)[6982]
    gifts = dict(zip(GIFT_NAMES, [120, 0, 0, 0, 0, 0, 0, 120, 100, 100, 100, 100]))
    equip = sacred_props("1042#1#12", 8, 7, sacred_plans(STAR), sacred_plans(STAGE), EQUIP_NAMES)
    props, w = progression_props(RAW["sgs"], RAW["badge"], RAW["astrolabe"], CFG)
    assert w == []
    panel = compute_panel(120, base["growth"], base["stats"], gifts, equip, props)
    assert {k: panel[k] for k in ["生命", "速度", "超物攻", "超魔攻", "超物防", "超魔防"]} == {
        "生命": 4461586, "速度": 1490, "超物攻": 170856, "超魔攻": 938921, "超物防": 480715, "超魔防": 543486}
    assert {k: panel[k] for k in ["暴击率", "防暴率", "命中率", "闪避率", "破击率", "格挡率"]} == {
        "暴击率": 0.97, "防暴率": 2.18, "命中率": 2.34, "闪避率": 0.4, "破击率": 0.38, "格挡率": 1.58}
    assert panel["强化之力"] == 100 and panel["抵抗之力"] == 84 and panel["起始气势"] == 80


def test_negative_rate_lowers_defence():
    base = parse_base_stats(XML, PROP_NAMES)[6982]
    gifts = dict(zip(GIFT_NAMES, [100] * 12))
    plain = compute_panel(120, 1.5, base["stats"], gifts, {}, {})
    lowered = compute_panel(120, 1.5, base["stats"], gifts, {}, {"超物防率": -0.06, "超魔防率": -0.06})
    assert lowered["超物防"] < plain["超物防"] and lowered["超物攻"] == plain["超物攻"]


def test_template_codes_for_challenge_template():
    recipe = ["120", "3#1#1#1#1#1#1#3#2#2#2#2", "", "", "", "51,61,54", "88", "66,71", "78",
              "613:7#479:0|614:7#480:0", "613:7#479:1|614:7#480:1", "x", "0:1|1:1#357:1:1",
              "1064#1#9|8:1", "1064#1#9", "y"]
    codes = template_codes(recipe, 5, GIFT_NAMES)
    assert codes["level"] == 120
    assert codes["gifts"]["生命"] == 120 and codes["gifts"]["物攻"] == 80 and codes["gifts"]["超物攻"] == 100
    assert codes["stargod"] == "51:8#61:8#54:8#88:8:79"
    assert codes["badge"] == "613:7#479:1|614:7#480:1"
    assert codes["astrolabe"] == "0:1|1:1#357:1:1" and codes["sacred"] == "1064#1#9"
    # 精灵试用的「完美」养成：万变金星保持原样（79），不变成推荐星神
    plain = template_codes(recipe, 5, GIFT_NAMES, wildcard_converted=False)
    assert plain["stargod"] == "51:8#61:8#54:8#79:8"
    assert {k: v for k, v in plain.items() if k != "stargod"} == \
        {k: v for k, v in codes.items() if k != "stargod"}
    # 模板 2「完美极品」：推荐金星各 8 级，不配万变
    c2 = template_codes(recipe, 2, GIFT_NAMES)
    assert c2["stargod"] == "51:8#61:8#54:8"
    assert c2["level"] == 120 and c2["badge"] == recipe[10] and c2["sacred"] == recipe[14]
    # 模板 3「超完美极品」：推荐红星各 8 级，不配万变
    c3 = template_codes(recipe, 3, GIFT_NAMES)
    assert c3["stargod"] == "66:8#71:8"
    assert c3["level"] == 120 and c3["badge"] == recipe[10] and c3["sacred"] == recipe[14]
    with pytest.raises(PanelError) as exc_info:
        template_codes(recipe, 6, GIFT_NAMES)
    assert "暂不支持养成模板 6，目前支持模板 2「完美极品」、3「超完美极品」、5「挑战用完美极品」" in str(exc_info.value)
    with pytest.raises(PanelError):
        template_codes(["120"], 5, GIFT_NAMES)


def test_template_key_prefers_group_race():
    d = {"9004": {"groupRaceId": 9002}, "9005": {"groupRaceId": 0}}
    assert template_key(9004, d) == "9002"
    assert template_key(9005, d) == "9005"
    assert template_key(9999, d) == "9999"
