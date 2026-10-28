"""白板精英直接伤害（默认口径 whiteboard_floor=additive）。

每段 = max(标准核心链（攻击取设定 + 3600、按图鉴职业算魔攻）, 1) + floor(5% × (设定 + 3600))，额外项不吃格挡；
之后照常减固伤降低、乘最终减伤。数值取自精灵试用 dz-zy/zy-d（2026-10-28）：白板设定攻击 300 万。
"""
from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

WHITEBOARD = 166645          # [灵初]御界次元·龙尊（白板精英），图鉴 job 32 → 魔法


def build(pa=3000000, ma=3000000, pd=386618, md=330760, rules=None):
    """白板打一只防御固定的普通单位（默认是超凡无双·超能的双防），返回已开战的引擎。"""
    attacker = make_unit(0, 1, 0, hp=10000000, pa=pa, ma=ma, pd=0, md=0, race_id=WHITEBOARD, job="32")
    target = make_unit(1, 2, 0, hp=1000000000, pa=100, ma=50, pd=pd, md=md)
    result = Engine(make_input([attacker, target], max_rounds=1, rules=rules or {}), {})
    result.begin()
    return result


def strike(result, block=False, multiplier=1.0):
    return result.strike("0:1", "1:2", multiplier, "测试", judgment={"critical": False, "block": block})


def test_unblocked_hit_matches_trial():
    """超能（魔防 330760）不格挡：(3003600 − 330760) + 150180 = 2823020（dz-zy 实测 5 次）。"""
    assert strike(build()) == 2823020


def test_block_halves_core_only():
    """格挡只减半核心：floor(2672840 × 0.5) + 150180 = 1486600（dz-zy 实测 6 次）。"""
    assert strike(build(), block=True) == 1486600


def test_magic_attack_by_job_even_when_affix_makes_attacks_differ():
    """阵型加成让超物攻变成 315 万时仍按图鉴职业取超魔攻、减魔防（殛灭战神·雷：格挡 1473105）。"""
    result = build(pa=3150000, ma=3000000, pd=420346, md=357749)
    assert strike(result, block=True) == 1473105


def test_low_attack_reduces_to_old_floor():
    """攻击低于防御时核心取 1：攻击 10 万打 42 万魔防 = 1 + 5180 = 5181，格挡时同样（trial-9）。"""
    result = build(pa=100000, ma=100000, pd=487000, md=422000)
    assert strike(result) == 5181
    assert strike(result, block=True) == 5181


def test_taken_down_applies_to_core_not_extra():
    """[受伤降低·30%] 只作用于核心：floor(2672839 × 0.7) + 150180 = 1870987 + 150180。

    魔防取 330761，避开 2672840 × 0.7 正好落在整数上的浮点边界。
    """
    result = build(md=330761)
    result.add_status("1:2", Status("受伤降低", "测试", params={"value": 0.3}), "测试")
    assert strike(result) == 1870987 + 150180


def test_fixed_down_applies_after_extra():
    """[固伤降低·2500] 在额外项加完后整减：2823020 − 250000（100% 倍率 × 2500 × 100）。"""
    result = build()
    result.add_status("1:2", Status("固伤降低", "测试", params={"value": 2500}), "测试")
    assert strike(result) == 2823020 - 250000


def test_components_carry_extra():
    result = build()
    strike(result)
    event = [item for item in result.log if item["type"] == "伤害"][-1]
    assert event["components"]["whiteboard_extra"] == 150180
    assert event["components"]["whiteboard_attack"] == 3003600
    assert event["kind"] == "魔"


def test_rule_on_keeps_old_floor():
    """旧口径 on 仍可选：与目标无关，floor(5% × 3003600) + 1。"""
    assert strike(build(rules={"whiteboard_floor": "on"})) == 150181
