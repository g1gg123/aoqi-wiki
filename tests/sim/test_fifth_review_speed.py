# -*- coding: utf-8 -*-
"""第五点验收 P09/V20：全阵速度只计主体（先手判定同口径），缺速度标未知而不是 0。

2026-11-29 真实 PVP 复核：战报玩家层 `sp` 不含克隆，16 场 32 个阵营按「只计主体」重算后 32/32
相差 ≤2；旧口径（主体＋克隆）会让 7 个阵营的先手翻转。
"""
import pytest

from aoqi_sim import lineup
from aoqi_sim.engine import Engine
from aoqi_sim.lineup import TEAM_SPEED_KINDS, team_speed, team_speed_detail
from tests.sim.test_lineup import side, trial_src


def src():
    src = trial_src()
    src["dictionary"]["6982"] = dict(src["dictionary"]["6982"], stargodSlotMaxLevel=8)
    src["dictionary"]["7577"] = dict(src["dictionary"]["7577"], stargodSlotMaxLevel=8)
    return src


def build(owner=None, link=None, right=None):
    """左阵：0 号格 6982 主体 + 8 号格 7577 契约精灵；右阵：0 号格 7577 主体。"""
    left = side([{"p": 0, "r": 6982, "a": {"p": 8, "r": 7577}}],
                {"p0": {"panel_override": owner or {}}, "a8": {"panel_override": link or {}}})
    right_side = side([{"p": 0, "r": 7577}], {"p0": {"panel_override": right or {"速度": 300}}})
    inp, _w = lineup.trial_input(src(), left, right_side, "精灵试用", {}, {})
    return inp


def test_全阵速度只计主体():
    inp = build(owner={"速度": 100}, link={"速度": 9999})
    units = inp["units"]
    assert TEAM_SPEED_KINDS == (None,)
    assert team_speed(units) == {0: 100, 1: 300}                     # 契约精灵的 9999 不计
    detail = team_speed_detail(units)
    assert [x["uid"] for x in detail[0]["contributors"]] == ["0:100"]
    assert detail[0]["contributors"][0]["relation"] is None
    assert [x["uid"] for x in detail[0]["contributors"]] == ["0:100"]
    assert "0:208" not in [x["uid"] for x in detail[0]["contributors"]]      # 契约精灵不参与
    assert detail[0]["unknown"] == [] and detail[1]["unknown"] == []
    assert sum(x["speed"] for x in detail[0]["contributors"]) == detail[0]["total"] == 100
    assert set(detail) == {0, 1}


def test_召唤兽速度变化不改变全阵速度与先手():
    slow = build(owner={"速度": 100}, link={"速度": 10})
    fast = build(owner={"速度": 100}, link={"速度": 99999})
    assert team_speed(slow["units"]) == team_speed(fast["units"]) == {0: 100, 1: 300}
    assert team_speed_detail(slow["units"]) == team_speed_detail(fast["units"])
    first = []
    for inp in (slow, fast):
        engine = Engine(inp, {})
        engine.run()
        first.append(engine.first_team)
    assert first == [1, 1]                                           # 右阵 300 > 左阵 100，先手不变


def test_主体速度变化能改变全阵速度与先手():
    slow = build(owner={"速度": 100}, link={"速度": 10})
    quick = build(owner={"速度": 500}, link={"速度": 10})
    assert team_speed(slow["units"])[0] == 100 and team_speed(quick["units"])[0] == 500
    teams = []
    for inp in (slow, quick):
        engine = Engine(inp, {})
        engine.run()
        teams.append(engine.first_team)
    assert teams == [1, 0]                                           # 左阵 500 > 右阵 300，先手翻转


def test_缺速度标未知且不计入总数():
    units = [
        {"uid": "0:100", "team": 0, "slot": 0, "name": "甲", "panel": {"速度": 120}, "relation": None},
        {"uid": "0:208", "team": 0, "slot": 8, "name": "乙", "panel": {"速度": 5000},
         "relation": {"kind": "契约", "owner": "0:100"}},
        {"uid": "0:102", "team": 0, "slot": 2, "name": "丙", "panel": {}, "relation": None},
        {"uid": "0:103", "team": 0, "slot": 3, "name": "丁", "panel": {"速度": float("nan")},
         "relation": None},
        {"uid": "0:104", "team": 0, "slot": 4, "name": "死", "panel": {"速度": 999}, "relation": None,
         "alive": False},
        {"uid": "1:1", "team": 1, "slot": 0, "name": "神使", "panel": {"速度": 700},
         "relation": {"kind": "神使", "owner": "1:2"}},
    ]
    detail = team_speed_detail(units)
    assert detail[0]["total"] == 120                                 # 未知与阵亡都不计入
    assert [x["uid"] for x in detail[0]["contributors"]] == ["0:100"]
    unknown = {x["uid"]: x for x in detail[0]["unknown"]}
    assert sorted(unknown) == ["0:102", "0:103"]
    assert unknown["0:102"]["speed"] is None and "缺少面板速度" in unknown["0:102"]["reason"]
    assert "不是有限数值" in unknown["0:103"]["reason"]
    assert detail[1] == {"total": 0, "contributors": [], "unknown": []}     # 神使不参与也不标未知
    assert team_speed(units) == {0: 120, 1: 0}                       # 汇总与明细同一口径


def test_克隆神使异灵都不计入全阵速度():
    units = [
        {"uid": "0:100", "team": 0, "slot": 0, "name": "主体", "panel": {"速度": 100}, "relation": None},
        {"uid": "0:101", "team": 0, "slot": 0, "name": "克隆", "panel": {"速度": 20},
         "relation": {"kind": "克隆", "owner": "0:100"}},
        {"uid": "0:102", "team": 0, "slot": 0, "name": "神使", "panel": {"速度": 30},
         "relation": {"kind": "神使", "owner": "0:100"}},
        {"uid": "0:103", "team": 0, "slot": 0, "name": "异灵", "panel": {"速度": 40},
         "relation": {"kind": "异灵", "owner": "0:100"}},
    ]
    assert team_speed(units) == {0: 100, 1: 0}
    assert [x["uid"] for x in team_speed_detail(units)[0]["contributors"]] == ["0:100"]
    # 不靠名称/种族排除：名字与主体相同的关联单位照样按 relation 判定
    same_name = [dict(u, name="主体") for u in units]
    assert team_speed(same_name) == {0: 100, 1: 0}


def test_克隆速度再高也不翻转先手():
    """引擎第一个大回合的先手求和只数主体：给左阵塞两只高速克隆，先手仍由主体总和决定。

    变异思路：把 `engine.begin_round` 的谓词改回 `in (None, "克隆")`，本测试立刻红。
    """
    inp = build(owner={"速度": 100}, link={"速度": 10}, right={"速度": 300})
    owner = next(u for u in inp["units"] if u["uid"] == "0:100")
    for index in (1, 2):
        clone = dict(owner, uid="0:100#克隆%d" % index, relation={"kind": "克隆", "owner": "0:100"},
                     panel=dict(owner.get("panel") or {}, 速度=9999))
        inp["units"].append(clone)
    assert team_speed(inp["units"]) == {0: 100, 1: 300}
    engine = Engine(inp, {})
    engine.run()
    assert engine.first_team == 1                                  # 克隆 19998 不参与，先手仍是右阵
    assert [x["uid"] for x in team_speed_detail(inp["units"])[0]["contributors"]] == ["0:100"]


def test_页面贡献与先手同口径():
    """页面显示的总速度就是引擎第一个大回合用来判先手的求和。"""
    inp = build(owner={"速度": 260}, link={"速度": 9999}, right={"速度": 240})
    engine = Engine(inp, {})
    engine.run()
    front = team_speed(inp["units"])
    assert engine.first_team == (0 if front[0] > front[1] else 1)
    assert front == {0: 260, 1: 240}
