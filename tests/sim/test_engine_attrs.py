"""特殊属性规则（仅合成数据）。"""
import math

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.model import InputError
from aoqi_sim.plugins import load_plugin
from aoqi_sim.rules import merge_rules
from aoqi_sim.rules.judge import Judge, _p
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def engine(block_rate=0, crit_rate=0, break_rate=0, rules=None, judge=None):
    a = make_unit(0, 1, 0, hp=10 ** 9)
    t = make_unit(1, 2, 0, hp=10 ** 9)
    a["panel"].update({"暴击率": crit_rate, "破击率": break_rate})
    t["panel"]["格挡率"] = block_rate
    e = Engine(make_input([a, t], rules=rules or {}), {}, judge=judge, handlers={}, scene_handlers={})
    e.begin()
    return e


@pytest.mark.parametrize("block,critical", [(False, False), (True, False), (True, True)])
def test_break_rate_fixed_damage(block, critical):
    j = {"critical": critical, "block": block}
    base = engine().strike("0:1", "1:2", 2, "测试", judgment=j)
    e = engine(break_rate=0.5)
    assert e.strike("0:1", "1:2", 2, "测试", judgment=j) == base + 1100
    assert "破击率加伤 1100.0" in e.log[-1]["notes"]


@pytest.mark.parametrize("rate", [0, None, 0.123, 2.18])
def test_block_power_initial(rate):
    assert engine(block_rate=rate).counter("1:2", "格挡之力") == math.floor((rate or 0) * 600)


def test_power_block_and_exhaustion():
    e = engine(block_rate=1)
    e.strike("0:1", "1:2", 3.33, "测试")
    assert e.log[-1]["block"] is True
    assert e.counter("1:2", "格挡之力") == 267
    e.strike("0:1", "1:2", 3.33, "测试")
    assert e.log[-1]["block"] is False
    assert e.counter("1:2", "格挡之力") == 267


@pytest.mark.parametrize("points,block,left", [(50, True, 0), (250, True, 50), (250, False, 250)])
def test_injected_block_consumes_min(points, block, left):
    e = engine()
    e.add_counter("1:2", "格挡之力", points, "测试")
    e.strike("0:1", "1:2", 2, "测试", judgment={"critical": False, "block": block})
    assert e.counter("1:2", "格挡之力") == left
    assert e.log[-1]["block"] is block


def test_judge_injection_consumes_power():
    e = engine(block_rate=0.1, judge=Judge(injected={("0:1", "1:2", 1): {"block": True}}))
    e.strike("0:1", "1:2", 2, "测试")
    assert e.log[-1]["block"] is True
    assert e.counter("1:2", "格挡之力") == 0


@pytest.mark.parametrize("injected", [False, True])
def test_zhongyan_does_not_consume(injected):
    e = engine(block_rate=1)
    e.add_status("0:1", Status("终湮灵力", "测试"), "测试")
    e.strike("0:1", "1:2", 2, "测试", judgment={"critical": False, "block": True} if injected else None)
    assert e.log[-1]["block"] is False
    assert e.counter("1:2", "格挡之力") == 600


@pytest.mark.parametrize("rate,points,block", [(1, 0, True), (0, 600, False)])
def test_chance_mode_ignores_power(rate, points, block):
    e = engine(block_rate=rate, rules={"block_mode": "chance"})
    e.add_counter("1:2", "格挡之力", points - e.counter("1:2", "格挡之力"), "测试")
    e.strike("0:1", "1:2", 2, "测试")
    assert e.log[-1]["block"] is block
    assert e.counter("1:2", "格挡之力") == points


def test_predict_never_consumes_power():
    e = engine(block_rate=1)
    for _ in range(2):
        assert e._predict(e.units["0:1"], e.units["1:2"], 2, "测试", None)[3]["block"] is True
    assert e.counter("1:2", "格挡之力") == 600
    e.strike("0:1", "1:2", 2, "测试")
    assert e.counter("1:2", "格挡之力") == 400


@pytest.mark.parametrize("rate,alive", [(1.5, True), (1.49, True), (1.5, False), (None, True)])
def test_crit_threshold_at_ten_and_twenty(rate, alive):
    e = engine(crit_rate=rate)
    u = e.units["0:1"]
    u.alive = alive
    for n in range(1, 22):
        e.end_turn(n % 2)
        expected = (0.2 * (int(n >= 10) + int(n >= 20))) if rate == 1.5 and alive else 0
        assert u.mod("暴击率") == pytest.approx(expected)
        assert _p(u, "暴击率") == pytest.approx((rate or 0) + expected)


def test_crit_threshold_uses_start_panel():
    e = engine(crit_rate=1.49)
    e.add_bonus("0:1", "暴击率", 0.5, "flat", "测试")
    for n in range(20):
        e.end_turn(n % 2)
    assert e.units["0:1"].mod("暴击率") == 0.5


def test_invalid_block_mode():
    with pytest.raises(InputError):
        merge_rules({"block_mode": "错误"})


def test_start_initializes_power_before_plugins_and_snapshots_threshold():
    p = load_plugin({"id": "start", "name": "开战检查", "status": "待验证", "triggers": [
        {"when": "开战", "target": "自身",
         "do": [{"effect": "改计数", "name": "开战标记", "value": 1}]}]})
    a = make_unit(0, 1, 0, plugins=["start"])
    a["panel"].update({"格挡率": 0.2, "暴击率": 1.49})
    e = Engine(make_input([a, make_unit(1, 2, 0)]), {"start": p}, handlers={}, scene_handlers={})
    e.begin()
    count_index = next(i for i, event in enumerate(e.log) if event["type"] == "计数" and event["name"] == "格挡之力")
    start_index = next(i for i, event in enumerate(e.log) if event["type"] == "计数" and event["name"] == "开战标记")
    assert count_index < start_index                  # 格挡之力在开战效果之前发放
    e.add_bonus("0:1", "暴击率", 0.5, "flat", "开战后加成")   # 开战之后才超过 150%，不算达到阈值
    assert e.units["0:1"].mod("暴击率") == 0.5
    for n in range(20):
        e.end_turn(n % 2)
    assert e.units["0:1"].mod("暴击率") == 0.5


def test_unknown_panel_replay_still_consumes_injected_power():
    e = engine(block_rate=1)
    e.units["1:2"].panel["超物防"] = None
    assert e.strike("0:1", "1:2", 2, "测试", judgment={"critical": False, "block": True}, applied_value=50) is None
    assert e.counter("1:2", "格挡之力") == 400


def test_missing_optional_attributes_and_destroy():
    e = engine(break_rate=0.5)
    e.destroy("0:1", "1:2", 100, "测试")
    assert e.log[-1]["value"] == 100
    for u in e.units.values():
        for key in ("暴击率", "格挡率", "破击率"):
            u.panel.pop(key)
    e.begin()
    assert e.strike("0:1", "1:2", 2, "测试") == 1000
