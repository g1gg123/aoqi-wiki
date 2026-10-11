# -*- coding: utf-8 -*-
"""第五点验收 V22（P11）：神使／携同候选来自官方 `CarryConfigXML`，与 SummonConfig 严格分开。

合成行覆盖精确匹配、本体归组与类型标签；真实表（离线缓存）覆盖终湮神 → 终湮灵等口径。
"""
import pytest

from aoqi_client.formation_code import base_race_of
from aoqi_sim.carry import (CARRY_KINDS, UNKNOWN_KIND_LABEL, build_carry, carry_candidates,
                            carry_kind, carry_rows_for, owner_has_carry)
from tests.client.test_fifth_review_config import (CACHE_REASON, NO_BATTLE_CONFIG,  # noqa: F401
                                                   offline_src)

# 100 本体 / 101 皮肤（groupRaceId 100）；200 本体 / 201 皮肤 / 202 二级皮肤（202 → 201 → 200）
DICTIONARY = {
    "100": {"raceId": 100, "groupRaceId": 0, "orgName": "[灵初]主人甲"},
    "101": {"raceId": 101, "groupRaceId": 100, "orgName": "[皮肤]主人甲皮肤"},
    "200": {"raceId": 200, "groupRaceId": 0, "orgName": "[灵初]携同甲"},
    "201": {"raceId": 201, "groupRaceId": 200, "orgName": "[皮肤]携同甲皮肤"},
    "202": {"raceId": 202, "groupRaceId": 201, "orgName": "[皮肤]携同甲二级皮肤"},
    "300": {"raceId": 300, "groupRaceId": 0, "orgName": "[灵初]主人乙"},
    "301": {"raceId": 301, "groupRaceId": 300, "orgName": "[皮肤]主人乙皮肤"},
    "400": {"raceId": 400, "groupRaceId": 0, "orgName": "[灵初]携同乙"},
}
ROWS = [
    {"c": "100#101", "ced": "200#201#202", "type": "4", "sdes": "携同说明", "gimmick": "玩法"},
    {"c": "300", "ced": "400", "type": "4", "sdes": "另一对"},
]


def src(carry="default", dictionary=None):
    return {"carry": build_carry(ROWS, DICTIONARY) if carry == "default" else carry,
            "dictionary": dictionary if dictionary is not None else DICTIONARY}


def test_合并本体候选保留每个皮肤实际携带类型():
    rows = [{"c": "100", "ced": "200", "type": "4"},
            {"c": "100", "ced": "201", "type": "8"},
            {"c": "100", "ced": "200", "type": "16"}]
    data = src(carry=build_carry(rows, DICTIONARY))
    candidate = carry_candidates(data, 100)[0]
    assert candidate["races"] == [200, 201]
    assert candidate["kinds"] == ["神使", "天觉召唤", "书灵"]
    assert candidate["race_kinds"] == {"200": "神使", "201": "天觉召唤"}
    for race in candidate["races"]:
        assert candidate["race_kinds"][str(race)] == carry_kind(data, 100, race)


def test_携带表缺失是_无法确认_而不是没有候选():
    assert build_carry(None, DICTIONARY) is None
    assert build_carry(None, None) is None
    assert carry_rows_for({}, 100) is None
    assert carry_rows_for({"carry": None}, 100) is None
    assert carry_candidates({"carry": None}, 100) is None
    assert owner_has_carry({"carry": None}, 100, 200) is None
    assert carry_kind({"carry": None}, 100, 200) is None
    # 空表是「已确认没有携带关系」：返回空列表／False，与 None 区分开
    assert build_carry([], DICTIONARY) == []
    empty = {"carry": []}
    assert carry_rows_for(empty, 100) == [] and carry_candidates(empty, 100) == []
    assert owner_has_carry(empty, 100, 200) is False


def test_合成行构建携带行并标记本体():
    rows = build_carry(ROWS, DICTIONARY)
    assert len(rows) == 2
    first = rows[0]
    assert first["type"] == "神使" and first["label"] == "携同" and first["type_id"] == "4"
    assert first["carriers"] == [100, 101] and first["carried"] == [200, 201, 202]
    assert first["carrier_bases"] == [100]                     # 皮肤与本体归到同一个本体
    assert first["carried_bases"] == [200]                     # 二级皮肤链也归到根
    assert first["desc"] == "携同说明" and first["gimmick"] == "玩法"
    assert build_carry([{"c": "100", "ced": "", "type": "4"}], DICTIONARY) == []   # 缺一侧的行跳过


@pytest.mark.parametrize("type_id, kind, label", [
    ("4", "神使", "携同"), ("8", "天觉召唤", "唤梦之湮"), ("16", "书灵", "不朽书灵")])
def test_类型标签取自官方_type(type_id, kind, label):
    item = build_carry([{"c": "100", "ced": "200", "type": type_id, "sdes": "说明"}], DICTIONARY)[0]
    assert item["type"] == kind and item["label"] == label and item["type_id"] == type_id
    assert CARRY_KINDS[type_id] == {"kind": kind, "label": label}


def test_未登记类型不猜名称():
    item = build_carry([{"c": "100", "ced": "200", "type": "32", "sdes": "说明"}], DICTIONARY)[0]
    assert item["type"].startswith(UNKNOWN_KIND_LABEL) and "32" in item["type"]
    assert item["label"] == UNKNOWN_KIND_LABEL
    blank = build_carry([{"c": "100", "ced": "200", "sdes": ""}], DICTIONARY)[0]
    assert blank["type_id"] is None and blank["desc"] == ""


def test_资格按原值精确匹配不按本体归并():
    """数据契约：配置里没写的皮肤不能通过（7588 不能携带 7607，只有 7580 能）。"""
    data = src()
    assert carry_kind(data, 100, 200) == "神使"
    assert carry_kind(data, 101, 202) == "神使"                # 表里写了的皮肤可以
    assert carry_kind(data, 300, 200) is None
    assert carry_kind(data, 100, 400) is None
    assert owner_has_carry(data, 101, 201) is True
    assert owner_has_carry(data, 101, 400) is False
    assert owner_has_carry(data, 999, 200) is False
    assert owner_has_carry(data, 100, "坏") is False and carry_kind(data, "坏", 200) is None


def test_不同主人过滤不同候选():
    data = src()
    assert [x["base_race_id"] for x in carry_candidates(data, 100, DICTIONARY)] == [200]
    assert [x["base_race_id"] for x in carry_candidates(data, 101, DICTIONARY)] == [200]   # 皮肤主人
    assert [x["base_race_id"] for x in carry_candidates(data, 300, DICTIONARY)] == [400]
    assert carry_candidates(data, 999, DICTIONARY) == []       # 表里没有这个主人：没有候选
    assert [row["type"] for row in carry_rows_for(data, 300)] == ["神使"]


def test_候选按本体合并多种皮肤并带名称():
    candidates = carry_candidates(src(), 100, DICTIONARY)
    assert len(candidates) == 1
    first = candidates[0]
    assert first["base_race_id"] == 200
    assert first["races"] == [200, 201, 202]                   # 皮肤逐个列出，供前端挑选可构建的皮肤
    assert first["kind"] == "神使" and first["label"] == "携同" and first["desc"] == "携同说明"
    assert first["name"] == "[灵初]携同甲"
    assert all(base_race_of({int(k): v for k, v in DICTIONARY.items()}, r) == 200
               for r in first["races"])
    assert carry_candidates({"carry": build_carry(ROWS, DICTIONARY)}, 100) is not None


@NO_BATTLE_CONFIG
def test_真实表里终湮神能携带终湮灵(offline_src):
    data = offline_src
    assert carry_kind(data, 7580, 7573) == "天觉召唤"
    assert carry_kind(data, 7588, 7573) == "天觉召唤"          # 7588 写在同一条 c 里（皮肤行）
    assert carry_kind(data, 7580, 7607) == "天觉召唤"
    assert carry_kind(data, 7588, 7607) is None                # 7607 那条行的 c 里没有 7588
    assert owner_has_carry(data, 7580, 7607) is True
    assert owner_has_carry(data, 7588, 7607) is False
    candidates = carry_candidates(data, 7580, data["dictionary"])
    assert candidates is not None and 7573 in [x["base_race_id"] for x in candidates]
    hit = [x for x in candidates if x["base_race_id"] == 7573][0]
    assert hit["kind"] == "天觉召唤" and hit["label"] == "唤梦之湮"
    assert "唤梦之湮" in hit["desc"] and 7573 in hit["races"]
    assert carry_candidates(data, 7573, data["dictionary"]) == []          # 被携带方不是主人


@NO_BATTLE_CONFIG
def test_真实表的携带类型分布(offline_src):
    from collections import Counter

    counts = Counter(row["type_id"] for row in offline_src["carry"])
    assert counts == {"4": 49, "8": 20, "16": 14}
    assert {row["type"] for row in offline_src["carry"]} == {"神使", "天觉召唤", "书灵"}


def test_天觉召唤缺少运行配置时拒绝而神使仍可构建():
    """官方配对仍需具备可执行配置；开放类型不能让不完整数据通过。"""
    from aoqi_sim import lineup
    from tests.sim.test_lineup import side, trial_src

    src = trial_src()
    src["dictionary"]["7001"] = {"raceId": 7001, "groupRaceId": 0, "orgName": "[灵初]主人丙",
                                 "norSkillNo": 0, "ultSkillNo": 0, "legendSkillNo": None}
    src["carry"] = build_carry([{"c": "7001", "ced": "6982", "type": "8", "sdes": "唤梦之湮"}],
                               src["dictionary"])
    errors = lineup.validate_side(src, side([{"p": 0, "r": 7001, "ar": 2, "a": {"p": 0, "r": 6982}}]), 0)
    assert any("超级英雄效果暂未支持" in e for e in errors)
    assert owner_has_carry(src, 7001, 6982) is True            # 候选与拒绝都按真实配置来
    src["carry"] = build_carry([{"c": "7001", "ced": "6982", "type": "4", "sdes": "携同"}],
                               src["dictionary"])
    assert lineup.validate_side(src, side([{"p": 0, "r": 7001, "ar": 2,
                                            "a": {"p": 0, "r": 6982}}]), 0) == []
