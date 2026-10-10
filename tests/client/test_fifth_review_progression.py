# -*- coding: utf-8 -*-
"""第五点验收 P08/V16/V17：养成编码与既有一致口径、模板 5 → 方案的替换顺序、未建模条目标注。

配置与配方沿用既有测试证据（`tests.client.test_progression.CFG/RAW`、`tests.sim.test_trial_mode.RECIPE`）。
"""
from aoqi_client.panel import panel_from_codes, progression_props, template_codes
from aoqi_client.progression import (decode_astrolabe, decode_badge, decode_stargod, encode_astrolabe,
                                     encode_badge, encode_stargod)
from aoqi_sim.plugins import load_dir
from aoqi_sim.progression_plugins import progression_items
from aoqi_sim.scheme import scheme_codes, validate_scheme
from tests.client.test_panel import GIFT_NAMES
from tests.client.test_progression import CFG, RAW
from tests.sim.test_trial_mode import RECIPE, src_stub


def _stargod_slots(code):
    items, _w = decode_stargod(code, CFG)
    out = [None] * max([it["index"] for it in items] or [0])
    for item in items:
        out[item["index"] - 1] = {"id": item["id"], "level": item["level"], "star_id": item["star_id"]}
    return out


def _astrolabe_segments(code):
    groups = {}
    for item in decode_astrolabe(code, CFG)[0]:
        groups.setdefault(item["segment"], []).append(
            {"id": item["id"], "lit": item["lit"], "twinkle": item["twinkle"]})
    return [groups[k] for k in sorted(groups)]


def _badge_slots(code):
    groups = {}
    for item in decode_badge(code, CFG)[0]:
        entry = groups.setdefault(item["slot"], {"id": 0, "level": 0, "exclusive_id": 0,
                                                 "exclusive_active": False})
        if item["category"] == "元魂":
            entry["id"], entry["level"] = item["id"], item["level"]
        else:
            entry["exclusive_id"], entry["exclusive_active"] = item["id"], bool(item["active"])
    return [groups[k] for k in sorted(groups)]


def test_三类编码往返后面板与解码结果都不变():
    """V16/V17：保存重载必须复现（核心 0、万变第三段、专属元魂激活标记都不能在往返里丢）。"""
    stub = src_stub()
    base = template_codes(RECIPE, 5, GIFT_NAMES, wildcard_converted=False)
    codes = dict(base, stargod=RAW["sgs"], astrolabe=RAW["astrolabe"], badge=RAW["badge"],
                 sacred="1042#1#12")
    again = {"stargod": encode_stargod(_stargod_slots(RAW["sgs"])),
             "astrolabe": encode_astrolabe(_astrolabe_segments(RAW["astrolabe"])),
             "badge": encode_badge(_badge_slots(RAW["badge"])),
             "sacred": codes["sacred"]}
    assert again["astrolabe"] == RAW["astrolabe"]                  # 逐字相同（含核心 0:1）
    assert again["badge"] == RAW["badge"]                          # 逐字相同（含专属 0/1）
    assert again["stargod"].endswith("74:8:80")                    # 万变第三段保留

    base_panel, _w = panel_from_codes(codes, stub["base"][6982], CFG, stub["star_plans"],
                                      stub["stage_plans"], stub["equip_names"])
    new_panel, warnings = panel_from_codes(dict(codes, **again), stub["base"][6982], CFG,
                                           stub["star_plans"], stub["stage_plans"],
                                           stub["equip_names"])
    assert new_panel == base_panel and warnings == []
    assert new_panel["强化之力"] == base_panel["强化之力"] > 0      # 面板只算一次，不双加


def test_专属元魂激活标记沿用既有口径():
    plain = progression_props(None, "615:7", None, CFG)[0]
    active = progression_props(None, "615:7#403:1", None, CFG)[0]
    inactive = progression_props(None, "615:7#403:0", None, CFG)[0]
    assert active["速度"] == plain.get("速度", 0) + 10             # 激活：速度+10 计入
    assert inactive == plain                                       # 未激活：不计入，也不当成 0 级装备


def test_模板五作为基础来源方案替换对应来源():
    """V14/V15/V18：基础来源（模板 5）→ 方案替换它对应来源，不叠加、不双加。"""
    stub = src_stub()
    base = template_codes(RECIPE, 5, GIFT_NAMES, wildcard_converted=False)
    assert base["stargod"] == "65:8#67:8#79:8" and base["badge"] and base["astrolabe"]
    base_panel, _w = panel_from_codes(base, stub["base"][6982], CFG, stub["star_plans"],
                                      stub["stage_plans"], stub["equip_names"])
    replaced = scheme_codes({"stargod": [{"id": 66, "level": 8}]}, base)
    assert replace_items(replaced["stargod"]) == [(66, 8, 66)]     # 只剩方案里的那一个星神
    assert replaced["badge"] == base["badge"] and replaced["astrolabe"] == base["astrolabe"]
    new_panel, _w = panel_from_codes(replaced, stub["base"][6982], CFG, stub["star_plans"],
                                     stub["stage_plans"], stub["equip_names"])
    assert base_panel["起始气势"] == 0 and new_panel["起始气势"] == 80
    assert new_panel["强化之力"] == base_panel["强化之力"]          # 只换星神：强化之力不重复叠加
    assert validate_scheme({"stargod": [{"id": 66, "level": 8}]}, scheme_src(), 6982, CFG) == []


def replace_items(code):
    return [(it["id"], it["level"], it["star_id"]) for it in decode_stargod(code, CFG)[0]]


def scheme_src():
    """src_stub 的图鉴记录缺 stargodSlotMaxLevel/astrolabeDefine：补上官方槽位字段再校验方案。"""
    src = src_stub()
    src["dictionary"]["6982"] = dict(src["dictionary"]["6982"], stargodSlotMaxLevel=8,
                                     astrolabeDefine="0|1#357|1#353|1#351|1#355|420",
                                     recBadgeIdStr="615#403|616#404")
    return src


def test_未建模的战斗条目被标为未建模且不冒充插件():
    codes = {"stargod": "69:8", "badge": "", "astrolabe": ""}       # 69 天煞孤星：战斗效果
    coding = scheme_codes({"stargod": [{"id": 69, "level": 8}]}, {})
    assert coding["stargod"] == codes["stargod"]
    assert validate_scheme({"stargod": [{"id": 69, "level": 8}]}, scheme_src(), 6982, CFG) == []  # 允许保存
    items, unmodeled, _w = progression_items(codes, CFG, {})
    assert items == [] and unmodeled == ["星神：天煞孤星（8级）"]     # 没有插件：不能冒充已建模
    items, unmodeled, warnings = progression_items(codes, CFG, load_dir("plugins"))
    assert [x["id"] for x in items] == ["星神:天煞孤星"]             # 有插件就装配（参数取不到用默认值）
    assert unmodeled == ["星神：天煞孤星（8级）"] and any("取不到" in w for w in warnings)


def test_面板条目与无效果条目不挂插件也不记未建模():
    plugins = load_dir("plugins")
    # 65 神圣魔魂属「面板」（属性已计入面板）、80 万变红星属「无效果」
    items, unmodeled, _w = progression_items({"stargod": "65:8#80:8:80", "badge": "", "astrolabe": ""},
                                             CFG, plugins)
    assert items == [] and unmodeled == []
    # 气贯星河既有面板也有战斗效果：只挂战斗插件，参数按等级说明取值
    items, unmodeled, _w = progression_items({"stargod": "66:8", "badge": "", "astrolabe": ""},
                                             CFG, plugins)
    assert items == [{"id": "星神:气贯星河", "params": {"gain": 20.0}}] and unmodeled == []
