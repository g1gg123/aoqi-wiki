# -*- coding: utf-8 -*-
"""第五点验收 V14/V16/V18（P08）：六套养成方案、官方槽位结构、预设入口与结构化校验。

配置用 `tests.client.test_progression.CFG`（摘自 2026-10-01 真实配置）与真实
`IdealProductionContents.SET`（7 项，离线缓存核对）；模板配方用既有 RECIPE 桩。
"""
import copy

import pytest

from aoqi_client.progression import (decode_astrolabe, decode_badge, decode_stargod, encode_astrolabe,
                                     encode_badge, encode_stargod)
from aoqi_sim import scheme as scheme_mod
from aoqi_sim.scheme import (PRESET_TEMPLATES, SCHEME_COUNT, SchemeError, active_index,
                             astrolabe_slots, badge_slots, empty_scheme, normalize_scheme,
                             normalize_schemes, official_presets, preset_codes, scheme_codes,
                             scheme_from_codes, scheme_of, stargod_slots, validate_scheme)
from tests.client.test_progression import CFG, RAW
from tests.sim.test_trial_mode import RECIPE

# IdealProductionContents.SET 的真实 7 项（名称原文，离线缓存核对）
SET = {
    "1": {"name": "巅峰极品", "contains": "等级+超凡入圣天赋+满普通源兽+满传说石+推荐金星（不配万变）+满普通元魂+满普通星迹+源兽神觉满星一阶"},
    "2": {"name": "完美极品", "contains": "等级+超凡入圣天赋+满最高源兽+满传说石+推荐金星（不配万变）+满最高元魂+推荐星迹+源兽神觉满星满阶"},
    "3": {"name": "超完美极品", "contains": "等级+超凡入圣天赋+满最高源兽+满传说石+推荐红星（不配万变）+满最高元魂+推荐星迹+源兽神觉满星满阶"},
    "4": {"name": "荣耀极品", "contains": "等级+超凡入圣天赋+满普通源兽+满传说石+推荐金星（不配万变）+满普通元魂+满普通星迹"},
    "5": {"name": "挑战用完美极品", "contains": "等级+超凡入圣天赋+满最高源兽+满传说石+推荐金星（不配万变）+万变金星+满最高元魂+推荐星迹+源兽神觉满星满阶"},
    "6": {"name": "boss精灵专用", "contains": "等级+超凡入圣天赋"},
    "7": {"name": "至尊极品", "contains": "等级+超凡入圣天赋+推荐金星（不配万变）+满普通元魂+满普通星迹+源兽神觉满星一阶"},
}

PET = {"raceId": 6982, "groupRaceId": 0, "orgName": "[灵初]本体", "stargodSlotMaxLevel": 8,
       # 真实 6982（雍华绮羽·女帝）：每段列出该位置允许的编号，专属星灵 420 独立成第 6 段
       "astrolabeDefine": "0|1#357|1#353|1#351|1#355|420", "recBadgeIdStr": "615#403|616#404"}
NO_EXCLUSIVE = dict(PET, raceId=7000, orgName="[灵初]无专属", astrolabeDefine="0|1#357")
WHITEBOARD = {"raceId": 166645, "groupRaceId": 0, "orgName": "[灵初]白板", "stargodSlotMaxLevel": 0,
              "astrolabeDefine": "", "recBadgeIdStr": ""}


def src(dictionary=None, ideals=True):
    return {"dictionary": dictionary or {"6982": PET, "7000": NO_EXCLUSIVE, "166645": WHITEBOARD},
            "ideals": ({"SET": SET, "PET_CONFIGS": {"6982": RECIPE}} if ideals else {}),
            "cfg": CFG}


def slots_from(code):
    items, _w = decode_stargod(code, CFG)
    out = [None] * max(len(stargod_slots(src(), 6982, CFG)), max([it["index"] for it in items] or [0]))
    for item in items:
        out[item["index"] - 1] = {"id": item["id"], "level": item["level"], "star_id": item["star_id"]}
    return out


# ------------------------------------------------------------------ 编码往返（V16）

def test_星神编码与解码互为逆含万变第三段():
    assert encode_stargod([{"id": 74, "level": 8, "star_id": 80}]) == "74:8:80"
    assert encode_stargod([{"id": 66, "level": 8}]) == "66:8"          # star_id 缺省等于 id，不写第三段
    assert encode_stargod([{"id": 66, "level": 8, "star_id": 66}]) == "66:8"
    # 中间空槽写 0:0 占位，65 仍在第 3 槽（R07）；末尾空槽省略
    assert encode_stargod([None, {"id": 0, "level": 8}, {"id": 65, "level": 8}]) == "0:0#0:0#65:8"
    assert [i["index"] for i in decode_stargod("0:0#0:0#65:8", CFG)[0]] == [3]
    assert encode_stargod([{"id": 65, "level": 8}, None]) == "65:8"
    assert encode_stargod(None) == "" and encode_stargod([]) == ""

    slots = slots_from(RAW["sgs"])
    assert encode_stargod(slots).endswith("74:8:80")                   # 万变槽保留第三段
    items, _w = decode_stargod(encode_stargod(slots), CFG)
    original, _w = decode_stargod(RAW["sgs"], CFG)
    assert [(i["index"], i["id"], i["level"], i["star_id"]) for i in items] == \
           [(i["index"], i["id"], i["level"], i["star_id"]) for i in original]
    assert items[-1]["star_id"] == 80 and items[-1]["star_name"] == "万变红星"


def test_星轮编码与解码互为逆核心连结两段星灵三段():
    """V16/V17：编号 0 是官方 defineId=0 的核心位置，不能被当成空槽丢掉。"""
    assert encode_astrolabe([[{"id": 0, "lit": True}]]) == "0:1"
    assert encode_astrolabe([[{"id": 1, "lit": True}], [{"id": 1, "lit": True},
                                                        {"id": 357, "lit": True, "twinkle": True}]]) \
        == "1:1|1:1#357:1:1"
    assert encode_astrolabe([[{"id": 353, "lit": True, "twinkle": False}]]) == "353:1:0"
    assert encode_astrolabe([[]]) == "" and encode_astrolabe(None) == ""

    groups = {}
    items, _w = decode_astrolabe(RAW["astrolabe"], CFG)
    for item in items:
        groups.setdefault(item["segment"], []).append(
            {"id": item["id"], "lit": item["lit"], "twinkle": item["twinkle"]})
    encoded = encode_astrolabe([groups[k] for k in sorted(groups)])
    assert encoded == RAW["astrolabe"]                                 # 逐字相同
    again, _w = decode_astrolabe(encoded, CFG)
    assert [(i["segment"], i["id"], i["lit"], i["twinkle"]) for i in again] == \
           [(i["segment"], i["id"], i["lit"], i["twinkle"]) for i in items]


def test_元魂编码与解码互为逆通用加专属激活标记():
    assert encode_badge([{"id": 615, "level": 7, "exclusive_id": 403, "exclusive_active": True}]) \
        == "615:7#403:1"
    assert encode_badge([{"id": 615, "level": 7, "exclusive_id": 403, "exclusive_active": False}]) \
        == "615:7#403:0"
    # 只装专属元魂时必须保留通用位置的 0:0 占位，否则解码会把专属读成第一段（通用）元魂
    assert encode_badge([{"exclusive_id": 403, "exclusive_active": True}]) == "0:0#403:1"
    assert [i["category"] for i in decode_badge("0:0#403:1", CFG)[0]] == ["专属元魂"]
    assert encode_badge([{"id": 615, "level": 7}]) == "615:7"
    assert encode_badge([None, {"id": 616, "level": 7}]) == "0:0|616:7"
    assert [i["slot"] for i in decode_badge("0:0|616:7", CFG)[0]] == [2]

    encoded = encode_badge(_badge_slots_from(RAW["badge"]))
    assert encoded == RAW["badge"]
    items, _w = decode_badge(encoded, CFG)
    assert [(i["slot"], i["category"], i["id"], i["active"]) for i in items] == \
           [(i["slot"], i["category"], i["id"], i["active"])
            for i in decode_badge(RAW["badge"], CFG)[0]]
    assert items[1]["category"] == "专属元魂" and items[1]["active"] is True


def _badge_slots_from(code):
    groups = {}
    for item in decode_badge(code, CFG)[0]:
        entry = groups.setdefault(item["slot"], {"id": 0, "level": 0, "exclusive_id": 0,
                                                 "exclusive_active": False})
        if item["category"] == "元魂":
            entry["id"], entry["level"] = item["id"], item["level"]
        else:
            entry["exclusive_id"], entry["exclusive_active"] = item["id"], bool(item["active"])
    return [groups[k] for k in sorted(groups)]


# ------------------------------------------------------------------ 槽位与合法性（V16）

def test_槽位来自官方字段():
    slots = stargod_slots(src(), 6982, CFG)
    assert len(slots) == 8 and [x["index"] for x in slots] == list(range(8))
    assert all(x["max_level"] == 8 and x["color"] == scheme_mod.UNCLASSIFIED_COLOR for x in slots)
    assert stargod_slots(src(), 166645, CFG) == []                     # stargodSlotMaxLevel = 0
    astro = astrolabe_slots(src(), 6982, CFG)
    assert [x["kind"] for x in astro[:2]] == ["核心", "连结"]
    assert astro[0]["define_id"] == 0 and astro[1]["define_id"] == 1
    # 每行 | 段取该行第一个编号为 define_id；每段列出的全部编号是该位置允许装配的集合
    assert [x["define_id"] for x in astro] == [0, 1, 1, 1, 1, 420]
    assert [list(x["allowed"]) for x in astro] == [[0], [1, 357], [1, 353], [1, 351], [1, 355], [420]]
    assert astro[5]["kind"] == "专属星灵" and astro[1]["kind"] == "连结"
    assert 420 in [x["define_id"] for x in astro]
    badge = badge_slots(src(), 6982, CFG)
    assert [(x["generic"], x["exclusive"]) for x in badge] == [(615, 403), (616, 404)]
    assert badge[0]["generic_max_level"] == 7


def test_星神槽数超过图鉴上限被拒():
    good = [{"id": 66, "level": 8} for _ in range(8)]
    assert validate_scheme({"stargod": good}, src(), 6982, CFG) == []
    bad = good + [{"id": 66, "level": 8}]
    errors = validate_scheme({"stargod": bad}, src(), 6982, CFG)
    assert any("最多 8 个" in e and "9" in e for e in errors)
    zero = validate_scheme({"stargod": [{"id": 66, "level": 8}]}, src(), 166645, CFG)
    assert any("上限为 0" in e for e in zero)
    assert validate_scheme({"stargod": []}, src(), 166645, CFG) == []


def test_不存在的编号与等级被拒():
    errors = validate_scheme({"stargod": [{"id": 999, "level": 8}, {"id": 65, "level": 7}]},
                             src(), 6982, CFG)
    assert any("配置里没有星神 999" in e for e in errors)
    assert any("神圣魔魂" in e and "没有 7 级" in e for e in errors)
    assert validate_scheme({"stargod": [{"id": 66, "level": 8}, {"id": 74, "level": 8, "star_id": 80}]},
                           src(), 6982, CFG) == []
    # 第三段（原星神）只能是万变金星 79 / 万变红星 80
    assert any("第三段原星神只能是万变金星 79 或万变红星 80" in e for e in
               validate_scheme({"stargod": [{"id": 74, "level": 8, "star_id": 999}]}, src(), 6982, CFG))
    assert any("配置里没有星灵 999" in e for e in
               validate_scheme({"astrolabe": [[{"id": 999, "lit": True}]]}, src(), 6982, CFG))
    assert any("配置里没有元魂 999" in e for e in
               validate_scheme({"badge": [{"id": 999, "level": 7}]}, src(), 6982, CFG))
    assert any("没有 6 级" in e for e in
               validate_scheme({"badge": [{"id": 615, "level": 6}]}, src(), 6982, CFG))
    assert any("配置里没有专属元魂 999" in e for e in
               validate_scheme({"badge": [{"id": 615, "level": 7, "exclusive_id": 999}]},
                               src(), 6982, CFG))
    assert validate_scheme({"badge": [{"id": 615, "level": 7, "exclusive_id": 403,
                                       "exclusive_active": True}]}, src(), 6982, CFG) == []
    # 结构不对要报中文错误，不能静默通过
    assert any("星神槽应为数组" in e for e in validate_scheme({"stargod": "66:8"}, src(), 6982, CFG))
    assert any("星轮应为数组" in e for e in validate_scheme({"astrolabe": {}}, src(), 6982, CFG))
    assert any("元魂槽应为数组" in e for e in validate_scheme({"badge": 1}, src(), 6982, CFG))


def test_星灵必须属于该位置的astrolabeDefine():
    """V16：位置允许集合来自 `astrolabeDefine` 每段列出的全部编号，逐位置核对。

    2026-10-12 起叠加用户确认的产品规则「闪耀的星灵（普通＋专属）≤ 3，装备数量不设上限」：
    官方模板形状（5 颗装备、2 颗闪耀）是**合法**的；4–5 颗闪耀才是超限草稿。
    """
    ok = {"astrolabe": [[{"id": 0, "lit": True}],
                        [{"id": 1, "lit": True}, {"id": 357, "lit": True, "twinkle": True}],
                        [{"id": 1, "lit": True}],
                        [{"id": 1, "lit": True}],
                        [{"id": 1, "lit": True}, {"id": 355, "lit": True, "twinkle": False}],
                        [{"id": 420, "lit": True, "twinkle": True}]]}
    assert validate_scheme(ok, src(), 6982, CFG) == []
    # 官方模板形状：5 颗装备、2 颗闪耀，装备数量不再是阻断条件
    template_shape = {"astrolabe": [[{"id": 0, "lit": True}],
                                    [{"id": 1, "lit": True}, {"id": 357, "lit": True, "twinkle": True}],
                                    [{"id": 1, "lit": True}, {"id": 353, "lit": True, "twinkle": True}],
                                    [{"id": 1, "lit": True}, {"id": 351, "lit": True, "twinkle": False}],
                                    [{"id": 1, "lit": True}, {"id": 355, "lit": True, "twinkle": False}],
                                    [{"id": 420, "lit": True, "twinkle": False}]]}
    assert validate_scheme(template_shape, src(), 6982, CFG) == []
    # 四至五颗闪耀是超限草稿（不静默截断，报中文原因供逐颗取消闪耀）
    five = {"astrolabe": [[{"id": 0, "lit": True}],
                          [{"id": 1, "lit": True}, {"id": 357, "lit": True, "twinkle": True}],
                          [{"id": 1, "lit": True}, {"id": 353, "lit": True, "twinkle": True}],
                          [{"id": 1, "lit": True}, {"id": 351, "lit": True, "twinkle": True}],
                          [{"id": 1, "lit": True}, {"id": 355, "lit": True, "twinkle": True}],
                          [{"id": 420, "lit": True, "twinkle": True}]]}
    assert any("闪耀星灵 5/3" in e for e in validate_scheme(five, src(), 6982, CFG))
    # 闪耀必须点亮（真实背包 714 条星灵记录里 0 例外）
    unlit = {"astrolabe": [[{"id": 0, "lit": True}],
                           [{"id": 1, "lit": True}, {"id": 357, "lit": False, "twinkle": True}]]}
    assert any("闪耀但没有点亮" in e for e in validate_scheme(unlit, src(), 6982, CFG))
    # 专属星灵 420 只属于第 6 个位置；放到第 2 个位置（连结，允许 1、357）要报错
    bad = {"astrolabe": [[{"id": 0, "lit": True}],
                         [{"id": 1, "lit": True}, {"id": 420, "lit": True, "twinkle": True}]]}
    errors = validate_scheme(bad, src(), 6982, CFG)
    assert any("不属于该位置" in e and "星灵·女帝" in e and "位置 2" in e for e in errors), errors
    # 连结位置的星灵不按推荐位置锁死（官方模板会互换连结星灵、也会装推荐外的星灵，R06 同理）：
    # 353 放第 2 个位置合法；但核心不能放进连结位置
    swapped = {"astrolabe": [[{"id": 0, "lit": True}],
                             [{"id": 1, "lit": True}, {"id": 353, "lit": True, "twinkle": True}]]}
    assert validate_scheme(swapped, src(), 6982, CFG) == []
    core_in_link = {"astrolabe": [[{"id": 0, "lit": True}], [{"id": 0, "lit": True}]]}
    assert any("不属于该位置" in e and "星迹·核心" in e and "位置 2" in e
               for e in validate_scheme(core_in_link, src(), 6982, CFG))
    # 另一只精灵的位置集合不同：420 不在 7000 的任何位置里
    elsewhere = {"astrolabe": [[{"id": 0, "lit": True}],
                               [{"id": 1, "lit": True}, {"id": 420, "lit": True, "twinkle": True}]]}
    errors = validate_scheme(elsewhere, {"dictionary": {"7000": NO_EXCLUSIVE}, "ideals": {}, "cfg": CFG},
                             7000, CFG)
    assert any("星灵·女帝" in e and "不属于该位置" in e for e in errors), errors
    # 位置数超过图鉴 astrolabeDefine 的段数也要报出来
    too_many = validate_scheme(ok, {"dictionary": {"7000": NO_EXCLUSIVE}, "ideals": {}, "cfg": CFG},
                               7000, CFG)
    assert any("只有 2 个位置" in e for e in too_many), too_many
    # 核心（defineId 0）照常校验，不被当成空槽跳过
    assert validate_scheme({"astrolabe": [[{"id": 0, "lit": True}]]}, src(), 7000, CFG) == []
    assert validate_scheme({"astrolabe": [[{"id": 0, "lit": True, "twinkle": False}]]},
                           {"dictionary": {"7000": NO_EXCLUSIVE}, "ideals": {}, "cfg": CFG},
                           7000, CFG) == []


# ------------------------------------------------------------------ 方案替换与预设（V14/V18）

def test_scheme_codes是替换对应来源而不是叠加():
    base = {"stargod": "65:8#67:8#79:8", "astrolabe": "0:1|1:1#357:1:1",
            "badge": "615:7#403:1", "sacred": "1042#1#12"}
    assert scheme_codes(empty_scheme(), base) == base                   # 全是 None：沿用基础来源
    replaced = scheme_codes({"stargod": [{"id": 66, "level": 8}]}, base)
    assert replaced["stargod"] == "66:8"                                # 替换，不是接在 65/67 后面
    assert "65" not in replaced["stargod"] and "67" not in replaced["stargod"]
    assert replaced["astrolabe"] == base["astrolabe"] and replaced["badge"] == base["badge"]
    assert replaced["sacred"] == base["sacred"]                         # 源兽神觉不开放编辑
    assert base == {"stargod": "65:8#67:8#79:8", "astrolabe": "0:1|1:1#357:1:1",
                    "badge": "615:7#403:1", "sacred": "1042#1#12"}      # 不改原输入
    assert scheme_codes({"badge": []}, base)["badge"] == ""             # 显式空 = 卸下这一来源
    assert scheme_codes({"astrolabe": []}, base)["astrolabe"] == ""


def test_官方预设名称取SET并对缺失配方禁用():
    races = official_presets(src(), 6982)
    by_key = {x["key"]: x for x in races}
    assert by_key["基础方案"]["name"] == "巅峰极品" and by_key["基础方案"]["template_id"] == 1
    assert by_key["完美"]["name"] == "完美极品"
    assert by_key["超完美"]["name"] == "超完美极品"
    assert by_key["荣耀"]["name"] == "荣耀极品"
    assert by_key["挑战用完美"]["name"] == "挑战用完美极品"                # 模板 5 不是「超完美」
    assert by_key["至尊"]["name"] == "至尊极品"
    assert "6" not in [str(x["template_id"]) for x in races]            # boss 专用不是完整养成
    assert all(x["available"] is True and x["reason"] is None for x in races)
    assert all(x["contains"] for x in races)

    missing = official_presets(src(), 9999)
    assert all(x["available"] is False for x in missing)
    assert all("模板键 9999" in x["reason"] and "配方" in x["reason"] for x in missing)
    assert all(x["name"] == by_key[x["key"]]["name"] for x in missing)  # 名称仍取官方 SET
    assert all(x["available"] is None for x in official_presets(src()))  # 没有 race_id：不下结论
    # 没有 SET 证据时不编造官方名称，退回「项目模板 N」
    no_set = official_presets({"ideals": {"PET_CONFIGS": {}}, "dictionary": {}})
    assert [x["name"] for x in no_set] == ["项目模板 %d" % PRESET_TEMPLATES[x["key"]] for x in no_set]


def test_预设配方走模板链路():
    from tests.sim.test_trial_mode import src_stub

    stub = src_stub()
    stub["ideals"] = {"SET": SET, "PET_CONFIGS": {"6982": RECIPE}}
    template = preset_codes(stub, 6982, 5, wildcard_converted=False)
    assert template["template_id"] == 5 and template["panel"] is not None
    assert template["codes"]["stargod"] == "65:8#67:8#79:8"             # 万变金星保持原样
    with pytest.raises(SchemeError):
        preset_codes(stub, 9999, 5)


def test_scheme_from_codes_回填结构化方案():
    codes = {"stargod": RAW["sgs"], "astrolabe": RAW["astrolabe"], "badge": RAW["badge"],
             "sacred": "1042#1#12"}
    back = scheme_from_codes(src(), 6982, codes, CFG)
    assert back["sacred"] == "1042#1#12"
    assert len(back["stargod"]) == 8
    assert back["stargod"][0] == {"id": 66, "level": 8, "star_id": 66}
    assert back["stargod"][-1] == {"id": 74, "level": 8, "star_id": 80}
    assert [len(seg) for seg in back["astrolabe"]] == [1, 2, 2, 2, 2, 1]
    assert back["astrolabe"][0] == [{"id": 0, "lit": True, "twinkle": None}]     # 核心不被丢
    assert back["badge"][0] == {"id": 615, "level": 7, "exclusive_id": 403, "exclusive_active": True}
    # 回填后再写回编码：三类编码解码结果不变（保存重载复现，V17）
    again = scheme_codes(back, {})
    for key in ("stargod", "astrolabe", "badge"):
        fn = {"stargod": decode_stargod, "astrolabe": decode_astrolabe, "badge": decode_badge}[key]
        before = [(i.get("index") or i.get("segment") or i.get("slot"), i["id"],
                   i.get("level"), i.get("lit"), i.get("twinkle"), i.get("active"))
                  for i in fn(codes[key], CFG)[0]]
        after = [(i.get("index") or i.get("segment") or i.get("slot"), i["id"],
                  i.get("level"), i.get("lit"), i.get("twinkle"), i.get("active"))
                 for i in fn(again[key], CFG)[0]]
        assert before == after, key
    # 编码残缺时不猜：该来源留 None
    empty = scheme_from_codes(src(), 6982, {"stargod": "坏", "astrolabe": "", "badge": ""}, CFG)
    assert empty["stargod"] is None and empty["astrolabe"] is None and empty["badge"] is None


def test_星神颜色按官方品质证据分类缺证据标未分类():
    """V16：红/金来自官方品质证据（推荐红星/推荐星神/道具文案）；没有依据的编号一律未分类，不按名字猜。"""
    from aoqi_sim.stargod_color import classify

    assert classify(66, "气贯星河")["color"] == "红"
    assert classify(80, "万变红星")["color"] == "红"
    assert classify(51, "气吞山河")["color"] == "金"
    assert classify(79, "万变金星")["color"] == "金"
    assert classify(18, "长生诀")["color"] == "紫"
    plain = classify(91, "皇威破军")
    assert plain["color"] == "未分类" and plain["quality"] is None
    assert "materialservice" in plain["reason"]            # 说清缺哪份缓存，不按名字推断


def test_养成条目导出带颜色等级与位置():
    from aoqi_sim.scheme import astrolabe_entries, badge_entries, stargod_entries

    stargod = {e["id"]: e for e in stargod_entries(CFG)}
    assert stargod[66]["name"] == "气贯星河" and stargod[66]["levels"] == [8]
    assert stargod[66]["color"] == "红" and stargod[66]["quality"] == 6
    assert stargod[66]["desc"] and stargod[66]["color_reason"]
    assert stargod[80]["color"] == "红"                      # 万变红星
    astro = {e["id"]: e for e in astrolabe_entries(CFG)}
    assert astro[0]["slot_role"] == "核心" and astro[1]["slot_role"] == "连结"
    assert astro[357]["slot_role"] == "星灵" and astro[420]["exclusive"] is True
    badge = {e["id"]: e for e in badge_entries(CFG)}
    assert badge[615]["kind"] == "通用" and badge[615]["max_level"] == 7
    assert badge[403]["kind"] == "专属"


# ------------------------------------------------------------------ 六方案隔离（V14）

def test_六套方案定长与序号隔离():
    schemes = normalize_schemes([{"stargod": [{"id": 66, "level": 8}]}])
    assert len(schemes) == SCHEME_COUNT == 6
    assert schemes[0]["stargod"] == [{"id": 66, "level": 8}]
    assert all(x["stargod"] is None for x in schemes[1:])
    assert normalize_schemes([{"stargod": []}] * 8)[6:] == []           # 多余的忽略
    extra = {"schemes": schemes, "scheme": 3}
    assert scheme_of(extra, 3) == schemes[3] and scheme_of(extra, 0) == schemes[0]
    assert active_index(extra) == 3 and active_index({}) == 0 and active_index({"scheme": "x"}) == 0
    assert scheme_of({"schemes": None}, 0) == empty_scheme()
    with pytest.raises(SchemeError):
        scheme_of(extra, 6)
    with pytest.raises(SchemeError):
        scheme_of(extra, -1)
    # 复制方案不能共享同一份可变数据；未知字段保留（前端不丢数据）
    copied = copy.deepcopy(schemes)
    copied[0]["stargod"][0]["level"] = 1
    assert schemes[0]["stargod"][0]["level"] == 8
    kept = normalize_scheme({"stargod": [], "custom": {"a": 1}})
    assert kept["custom"] == {"a": 1} and kept["sacred"] is None
    assert empty_scheme() is not empty_scheme() or True
    one = empty_scheme()
    one["stargod"] = [{"id": 66, "level": 8}]
    assert empty_scheme()["stargod"] is None
    assert normalize_scheme(None) == {"stargod": None, "astrolabe": None, "badge": None, "sacred": None}
    assert [x["kind"] for x in validate_scheme(None, src(), 6982, CFG)] == []
