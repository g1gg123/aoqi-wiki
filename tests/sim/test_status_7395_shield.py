# -*- coding: utf-8 -*-
"""[执辉圣骑]（7395 白起）的「3 份状态并行」（Phase 2 项 3）。

真机 A 级证据（l3tg-b1-1，1v1）：
- 超杀 207395 在记录 6 / 12 / 18 各发一次 [执辉圣骑]（`ad_bfs = 1_31875_1`）；
- 记录 11/17/23/29/35/41/47/53/59 每次受击都 `ab_shps = -1_1784291_1`（= 自身 3,568,583 x 50%）；
- 记录 59 一次清掉 `0_31875_2/3/4` ⇒ 3 份并行、共覆盖 3+3+3 = 9 个完整回合。

旧口径：clauses 把「可触发3次」翻成 `limit.per_battle=3`，3 次超杀后状态永久消失，
之后受击不再给盾（记录 41/47/53/59 全丢）。
"""
import json
import os

import pytest

from aoqi_sim.clauses import translate
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CASE = os.path.join(ROOT, "tmp", "zhanyi", "regen_20261125", "l3tg-b1-1.json")
INSPECTION = os.path.join(ROOT, "output", "精灵试用", "auto", "l3-next-b1-rest2", "l3tg-b1-1.json")
PLUGIN_DIR = os.path.join(ROOT, "plugins")

requires_case = pytest.mark.skipif(
    not (os.path.exists(CASE) and os.path.exists(INSPECTION)),
    reason="缺少 l3tg-b1-1 试用输入（非版本化数据）")

CLAUSE = "出手后，获得[集中·全体]与[执辉圣骑]（持续3个敌阵完整回合，可触发3次）"


def test_clause_does_not_cap_execution_count():
    """白名单状态的「可触发N次」不再翻成 limit.per_battle（否则第 3 次后状态永久消失）。"""
    plugin = translate(CLAUSE, "ultimate", "子句:7395:ultimate:1", origin=7395,
                       skill_id=207395, multiplier=2.0)
    trigger = plugin["triggers"][0]
    assert "limit" not in trigger or "per_battle" not in trigger["limit"]
    names = [effect.get("name") for effect in trigger["do"]]
    assert names == ["集中·全体", "执辉圣骑"]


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


@requires_case
def test_real_case_gives_shield_every_round():
    """真机 l3tg-b1-1：9 个完整回合每次受击都给 1,784,291 的盾（旧口径只给 5 次）。"""
    inp = json.load(open(CASE, encoding="utf-8-sig"))
    inp.setdefault("scene", {})["seed"] = 0
    inp["scene"]["max_rounds"] = 100
    plugins = load_dir(PLUGIN_DIR)
    result = Engine(inp, plugins).run()
    shields = [event for event in result["log"]
               if event.get("type") == "灵盾" and event.get("unit") == "1:3359"]
    assert len(shields) >= 9, [e.get("seq") for e in shields]
    assert all(event.get("value") == 1784291 for event in shields)