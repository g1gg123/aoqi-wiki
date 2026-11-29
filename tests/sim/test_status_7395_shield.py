# -*- coding: utf-8 -*-
"""[执辉圣骑]（7395 白起）的「3 次整场额度 + 3 份并行持续回合累加」。

真机 A 级证据（l3tg-b1-1，1v1）：
- 超杀 207395 在记录 6 / 12 / 18 各发一次 [执辉圣骑]（`ad_bfs = 1_31875_1`）；
- 记录 11/17/23/29/35/41/47/53/59 每次受击都 `ab_shps = -1_1784291_1`（= 自身 3,568,583 x 50%）；
- 记录 59 一次清掉 `0_31875_2/3/4` ⇒ 3 份并行、共覆盖 3+3+3 = 9 个完整回合。

2026-11-28 定案：原句的「可触发3次」是**整场只触发 3 次**，所以子句仍要生成
`limit.per_battle = 3`；「3 份并行、每份各持 3 个完整回合」由 status.StatusBook.add 的
到期型同源重挂**累加**负责（3 → 6 → 9）。两条口径必须并行：
- 只保留累加、去掉 per_battle（9f7aafb）⇒ 第 4 次之后无限续挂（l3tg-b1-1 从 round 11 起虚增
  15 次 1,784,291 灵盾，重放「灵盾获得」12/12 → 12/27、胜负 P=1.00 → 0.00）；
- 只保留 per_battle、去掉累加 ⇒ 3 次超杀后状态永久消失，记录 41/47/53/59 全丢。
"""
import io
import json
import os

import pytest

from aoqi_sim.clauses import translate
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CASE = os.path.join(ROOT, "tmp", "zhanyi", "regen_20261128", "l3tg-b1-1.json")
INSPECTION = os.path.join(ROOT, "output", "精灵试用", "auto", "l3-next-b1-rest2", "l3tg-b1-1.json")
PLUGIN_DIR = os.path.join(ROOT, "plugins")

requires_case = pytest.mark.skipif(
    not (os.path.exists(CASE) and os.path.exists(INSPECTION)),
    reason="缺少 l3tg-b1-1 试用输入（非版本化数据）")

CLAUSE = "出手后，获得[集中·全体]与[执辉圣骑]（持续3个敌阵完整回合，可触发3次）"
CLAUSE_ID = "子句:7395:ultimate:1"
SHIELD = 1784291                     # 真机每次给盾：自身 3,568,583 x 50%


def _clause_plugin(skill_id=None):
    """按当前 clauses.py 现场翻译 7395 的超杀子句（不读旧 JSON 里烘焙的那份）。

    7395 没有通灵形态，装配侧走的是不带 skill_id 的路径（条件按 skill.kind 判定）；
    带 skill_id 的路径（形态/技能簿）同样必须保留 limit.per_battle。
    """
    return translate(CLAUSE, "ultimate", CLAUSE_ID, origin=7395,
                     skill_id=skill_id, multiplier=2.0)


def test_clause_keeps_per_battle_limit():
    """「可触发3次」= 整场 3 次超杀额度，必须保留 limit.per_battle=3。"""
    trigger = _clause_plugin()["triggers"][0]
    assert trigger["limit"] == {"per_battle": 3}
    # 技能簿/形态路径（带 skill.id 条件）同样不能丢掉额度
    assert _clause_plugin(207395)["triggers"][0]["limit"] == {"per_battle": 3}
    names = [effect.get("name") for effect in trigger["do"]]
    assert names == ["集中·全体", "执辉圣骑"]
    # 每份状态的持续时间仍是原文的 3 个敌阵完整回合（整场额度与每份时长是两回事）
    assert all(effect["duration"] == {"unit": "对方完整回合", "left": 3}
               for effect in trigger["do"])


def test_non_whitelisted_clause_keeps_per_battle_limit():
    """非白名单句式仍保留 limit.per_battle（不误伤其它精灵的同句式）。"""
    plugin = translate("出手后，获得自身100%基础生命值上限的灵盾值（可触发3次）", "ultimate",
                       "子句:9999:ultimate:1", origin=9999, skill_id=209999, multiplier=1.0)
    trigger = plugin["triggers"][0]
    assert trigger["limit"]["per_battle"] == 3


def _stack_engine():
    units = [make_unit(0, 1, 0, hp=10 ** 6, race_id=7395), make_unit(1, 2, 0, hp=10 ** 6)]
    engine = Engine(make_input(units, rules={"restraint": "off"}), {})
    engine.begin()
    return engine


def test_repeated_gain_accumulates_duration():
    """同源重挂累加持续回合（3 → 6 → 9），不是取 max（3）。"""
    engine = _stack_engine()
    for expected in (3, 6, 9):
        engine.add_status("0:1", Status("执辉圣骑", "测试",
                                       duration={"unit": "对方完整回合", "left": 3}), "测试")
        status = engine.statuses.get("0:1", "执辉圣骑")
        assert status.duration["left"] == expected
    assert len(engine.statuses.get_all("0:1", "执辉圣骑")) == 1


def test_other_status_keeps_max_semantics():
    """非白名单状态仍取 max（不把累加口径扩散到全部状态）。"""
    engine = _stack_engine()
    for _ in range(2):
        engine.add_status("0:1", Status("灵力迷惑", "测试",
                                       duration={"unit": "对方完整回合", "left": 3}), "测试")
    assert engine.statuses.get("0:1", "灵力迷惑").duration["left"] == 3


def _inject_clause(inp, plugin):
    """把现场翻译的子句插件塞给持有 7395 的单位（旧 JSON 里那份可能已过期）。"""
    for unit in inp["units"]:
        kept = []
        for item in unit.get("plugins") or []:
            pid = item if isinstance(item, str) else item.get("id")
            if pid != CLAUSE_ID:
                kept.append(item)
        if unit.get("race_id") == 7395 or unit["uid"] == "1:3359":
            kept.append({"id": CLAUSE_ID, "plugin": plugin})
        unit["plugins"] = kept
    return inp


def test_fourth_ultimate_does_not_add_new_status():
    """合成对战：4 次以上超杀只有前 3 次挂状态，累加后共覆盖 9 个完整回合。"""
    units = [make_unit(0, 1, 0, hp=10 ** 6, pa=10 ** 6, speed=999, race_id=7395),
             make_unit(1, 2, 0, hp=10 ** 9, pa=1, speed=1)]
    inp = make_input(units, rules={"restraint": "off"}, max_rounds=40)
    inp["units"][0]["plugins"] = [{"id": CLAUSE_ID, "plugin": _clause_plugin()}]
    inp["units"][0]["skills"]["ultimate"]["id"] = 207395
    result = Engine(inp, {}).run()
    ults = [event for event in result["log"]
            if event.get("type") == "出手" and event.get("actor") == "0:1"
            and event.get("skill_id") == 207395]
    # 是本场真的打了 4 次以上超杀（否则这条测试证明不了额度生效）
    assert len(ults) >= 4, len(ults)
    grants = [event for event in result["log"]
              if event.get("type") == "状态" and event.get("name") == "执辉圣骑"
              and event.get("outcome") in ("added", "stacked")]
    assert len(grants) == 3, [(g.get("outcome"), g.get("seq")) for g in grants]
    # 三份并行：持续回合数逐次累加（3 份各 3 个完整回合 ⇒ 合计覆盖 9 个完整回合），不是取 max
    lefts = [g["duration"]["left"] for g in grants]
    assert lefts[0] == 3 and lefts[1] > lefts[0] and lefts[2] > lefts[1], lefts


@requires_case
def test_real_case_gives_shield_only_three_times():
    """真机 l3tg-b1-1（现场翻译的子句）：只给 3 份状态、共 9 次 1,784,291 的盾。"""
    with io.open(CASE, encoding="utf-8-sig") as stream:
        inp = json.load(stream)
    _inject_clause(inp, _clause_plugin())
    inp.setdefault("scene", {})["seed"] = 0
    inp["scene"]["max_rounds"] = 100
    result = Engine(inp, load_dir(PLUGIN_DIR)).run()
    shields = [event for event in result["log"]
               if event.get("type") == "灵盾" and event.get("unit") == "1:3359"]
    # 必须恰好 9 次（= 3 份 x 3 个完整回合）：多 1 次就是「第 4 次超杀无限续挂」回归
    assert len(shields) == 9, [(e.get("seq"), e.get("value")) for e in shields]
    assert all(event.get("value") == SHIELD for event in shields)
    # 胜负不再翻错：真机队 0 胜、28 回合内结束
    assert result.get("winner") == 0
    assert result.get("rounds") is not None and result["rounds"] <= 29


@requires_case
def test_real_case_clause_matches_translation():
    """16 场输入里烘焙的 7395 子句必须与现场翻译一致（防止基准目录再漂移）。"""
    with io.open(CASE, encoding="utf-8-sig") as stream:
        inp = json.load(stream)
    baked = None
    for unit in inp["units"]:
        for item in unit.get("plugins") or []:
            if isinstance(item, dict) and item.get("id") == CLAUSE_ID:
                baked = item.get("plugin")
    assert baked is not None, "l3tg-b1-1 输入里没有 %s" % CLAUSE_ID
    fresh = _clause_plugin()
    assert baked["triggers"] == fresh["triggers"]
    assert baked["triggers"][0]["limit"] == {"per_battle": 3}