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
    assert e.strike("0:1", "1:2", 2, "测试", judgment=j) == base + 110000   # 0.5 × 200 × 1100
    assert "破击率加伤 110000" in e.log[-1]["notes"]


@pytest.mark.parametrize("rate,bonus,per_percent", [
    (1.94, 0, 2135),     # 单精度 1.9400000572… × 1100 向上取整多 1（末炎，精灵试用）
    (1.54, 0, 1694),     # 单精度 1.5399999618… 不多（末炎 反守为攻 + 星灵·破击）
    (1.50, 0, 1650),     # 单精度精确，不多（死令）
    (1.34, 0.2, 1695),   # 面板 1.34 单精度化后再加阵型 0.2，多 1（末炎 F3）
])
def test_break_extra_uses_float32_ceil(rate, bonus, per_percent):
    e = engine(break_rate=rate)
    if bonus:
        e.add_bonus("0:1", "破击率", bonus, "flat", "阵型加成")
    assert e._break_extra(e.units["0:1"], 4.0) == 400 * per_percent


def test_break_extra_exact_rule_keeps_old_formula():
    e = engine(break_rate=1.94, rules={"break_rounding": "exact"})
    assert e._break_extra(e.units["0:1"], 4.0) == pytest.approx(1.94 * 400 * 1100)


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


@pytest.mark.parametrize("points,block,left", [(50, True, 0), (250, True, 50), (250, False, 50), (150, False, 150)])
def test_injected_segment_consumes_power(points, block, left):
    """重放注入判定：格挡时扣到 0 为止；未格挡但点数够本次消耗时也自动扣（不够则不动）。"""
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


def test_war_spirit_boosts_multiplier_and_block_cost():
    """[战意激增·450%]：本次出手每段倍率 +4.5（伤害与格挡消耗都用加后的倍率），攻击段结算后移除。"""
    e = engine(block_rate=3)                       # 开战 1800 点格挡之力
    u, t = e.units["0:1"], e.units["1:2"]
    e.add_status(u.uid, Status("战意激增", "测试", params={"value": 4.5}), "测试")
    got = e.execute(u, "normal", u.spec["skills"]["normal"], targets=[t.uid],
                    judgments=[{"critical": False, "block": True}], applied=[0])
    assert got == [engine(block_rate=3).strike("0:1", "1:2", 5.5, "测试",
                                               judgment={"critical": False, "block": True})]
    assert e.counter(t.uid, "格挡之力") == 1250     # 消耗 round(5.5 × 100)
    assert [x for x in e.log if x["type"] == "伤害"][-1]["block"] is True
    assert not e.statuses.has(u.uid, "战意激增")


def test_war_spirit_not_consumed_without_target():
    e = engine(block_rate=3)
    u = e.units["0:1"]
    e.add_status(u.uid, Status("战意激增", "测试", params={"value": 4.5}), "测试")
    assert e.execute(u, "normal", u.spec["skills"]["normal"], targets=[]) == []
    assert e.statuses.has(u.uid, "战意激增")
    e.execute(u, "normal", u.spec["skills"]["normal"], targets=["1:2"],
              judgments=[{"critical": False, "block": False}], applied=[1])
    assert not e.statuses.has(u.uid, "战意激增")     # 下一次出手才有目标：这次消耗


def test_war_spirit_consumed_when_actor_dies_in_own_attack():
    """出手过程中被打死（受击钩子里的反击）也要消耗：状态只在本次出手的攻击段内生效。"""
    killer = load_plugin({"id": "kill", "name": "反击致死", "status": "待验证", "triggers": [
        {"when": "受击", "target": "行动者", "do": [{"effect": "毁灭伤害", "value": 10 ** 9}]}]})
    a = make_unit(0, 1, 0)
    t = make_unit(1, 2, 0, hp=10 ** 9, plugins=["kill"])
    e = Engine(make_input([a, t]), {"kill": killer}, handlers={}, scene_handlers={})
    e.halt_on_end = False
    e.begin()
    e.add_status("0:1", Status("战意激增", "测试", params={"value": 4.5}), "测试")
    e.execute(e.units["0:1"], "normal", e.units["0:1"].spec["skills"]["normal"], targets=["1:2"],
              judgments=[{"critical": False, "block": False}], applied=[1])
    assert not e.units["0:1"].alive
    assert not e.statuses.has("0:1", "战意激增")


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


def test_start_applies_plugins_before_block_power_and_snapshots_threshold():
    """开战钩子在格挡之力换算之前（团队格挡要算进格挡之力），暴击率阈值仍按开战面板快照。"""
    p = load_plugin({"id": "start", "name": "开战检查", "status": "待验证", "triggers": [
        {"when": "开战", "target": "自身",
         "do": [{"effect": "改计数", "name": "开战标记", "value": 1},
                {"effect": "属性加成", "stat": "格挡率", "value": 0.1}]}]})
    a = make_unit(0, 1, 0, plugins=["start"])
    a["panel"].update({"格挡率": 0.2, "暴击率": 1.49})
    e = Engine(make_input([a, make_unit(1, 2, 0)]), {"start": p}, handlers={}, scene_handlers={})
    e.begin()
    count_index = next(i for i, event in enumerate(e.log) if event["type"] == "计数" and event["name"] == "格挡之力")
    start_index = next(i for i, event in enumerate(e.log) if event["type"] == "计数" and event["name"] == "开战标记")
    assert start_index < count_index                  # 开战效果先结算，格挡之力再按加成后的格挡率换算
    assert e.counter("0:1", "格挡之力") == 180        # floor((0.2 + 0.1) × 600)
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
