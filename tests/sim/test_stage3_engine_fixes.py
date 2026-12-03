# -*- coding: utf-8 -*-
"""Stage 3（2026-12-02）引擎内核精度攻坚的回归锁。

本文件**不新增行为**，只把 Wave 2 用 95 场真实战报定标出来的四条口径钉死，防止后续改动把它们悄悄改回去：

1. `block_factor = 0.5` 且格挡只作用于乘区、定值（固伤提升/坚固防御）在格挡之后加减
   （612 条格挡样本中位 ratio 1.000、与非格挡同分布；4 条「格挡+坚固防御+瞬杀」样本逐位相等）。
2. 灵盾吸收的是**算完格挡/定值/最终减伤之后的最终值**（`absorbed = min(shield, dealt)`）。
3. 白板精英直接伤害 = max(核心链, 1) + floor(5% × (攻击 + 3600))。
4. 通灵只在**完整回合末**判定（411/411 条真实触发都落在完整回合边界），暴击率阈值只在第 10/20 个
   完整回合结束后发放 +20%，暴击概率是 clamp(暴击率 − 防暴率) 的线性截断。
"""
import pytest

from aoqi_sim.combat_math import whiteboard_floor_damage
from aoqi_sim.engine import Engine
from aoqi_sim.psychic import parse_psychic
from aoqi_sim.rules import DEFAULT_RULES
from aoqi_sim.rules.damage_pipeline import (DamageContext, LINGCHU_STAGES,
                                            LINGCHU_STAGED_PIPELINE)
from aoqi_sim.rules.judge import Judge, _clamp, _p
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def _engine(units, resources=None):
    engine = Engine(make_input(units, resources=resources or {"0": {}, "1": {}}), {},
                    handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


# ---- 1. 格挡倍率与「定值在格挡之后」 ----

def test_block_factor_default_is_half():
    assert DEFAULT_RULES["block_factor"] == 0.5


def test_damage_pipeline_applies_block_after_critical_and_last():
    names = [stage.name for stage in LINGCHU_STAGES]
    assert names.index("critical") < names.index("block")
    assert names[-1] == "block"          # 格挡在所有乘区之后（定值由 engine 在管线外加减）


def test_block_stage_halves_value_and_floors():
    ctx = DamageContext(attack=80001, defense=1, multiplier=1.0, damage_up=0.0,
                        damage_taken_down=0.0, critical=False, block=True, rules={})
    value, notes = LINGCHU_STAGED_PIPELINE.run(ctx)
    assert value == 40000               # floor(80000 × 0.5)
    assert "格挡倍率 ×0.5（612 条样本实证）" in notes


def test_fixed_terms_are_added_after_block():
    """定值在格挡之后加减：block 只作用乘区，固伤提升 +1000、坚固防御 −5000 不受格挡影响。"""
    attacker = make_unit(0, 1, 0, hp=10 ** 9, pa=100000, pd=1000)
    target = make_unit(1, 2, 0, hp=10 ** 9, pa=1000, pd=20000)
    engine = _engine([attacker, target])
    engine.add_status("0:1", Status("固伤提升", "测试", params={"value": 10}), "测试")
    engine.add_status("1:2", Status("坚固防御", "测试", params={"value": 5000}), "测试")
    blocked = engine.strike("0:1", "1:2", 1.0, "测试", judgment={"critical": False, "block": True})
    plain = engine.strike("0:1", "1:2", 1.0, "测试", judgment={"critical": False, "block": False})
    # 核心 80000：格挡 → 40000，再 +1000（倍率 100% × 10）、−5000
    assert blocked == 36000
    # 不格挡：80000 + 1000 − 5000；两种口径相差正好是一半乘区
    assert plain == 76000


# ---- 2. 灵盾吸收最终值 ----

def test_shield_absorbs_final_dealt_value():
    attacker = make_unit(0, 1, 0, hp=10 ** 9, pa=100000, pd=1000)
    target = make_unit(1, 2, 0, hp=10 ** 9, pa=1000, pd=20000)
    engine = _engine([attacker, target])
    engine.add_shield("1:2", 30000, "测试")
    dealt = engine.strike("0:1", "1:2", 1.0, "测试",
                          judgment={"critical": False, "block": False})
    assert dealt == 80000
    assert engine.units["1:2"].shield == 0
    assert engine.units["1:2"].hp == 10 ** 9 - 50000      # 灵盾吸收 30000，其余进生命


# ---- 3. 白板精英保底公式 ----

def test_whiteboard_floor_extra_is_five_percent_of_attack_plus_base():
    assert whiteboard_floor_damage(100000) == 1 + (100000 + 3600) * 5 // 100
    assert whiteboard_floor_damage(0) == 1 + 3600 * 5 // 100


# ---- 4. 概率与阈值口径 ----

def test_crit_probability_is_linear_then_clamped():
    """暴击率 = clamp(攻方暴击率 − 守方防暴率, 0, 1)：5530 段真实样本 z=-1.42。"""
    engine = _engine([make_unit(0, 1, 0, pa=1000), make_unit(1, 2, 0, pa=1000)])
    attacker, target = engine.units["0:1"], engine.units["1:2"]

    def crit_probability(crit_rate, guard_rate):
        attacker.panel["暴击率"] = crit_rate
        target.panel["防暴率"] = guard_rate
        return _clamp(_p(attacker, "暴击率") - _p(target, "防暴率"))

    assert crit_probability(0.6, 0.2) == pytest.approx(0.4)
    assert crit_probability(0.1, 0.5) == 0.0          # 下截断
    assert crit_probability(2.0, 0.0) == 1.0          # 上截断

    # 概率 0 / 1 两端必须确定（不依赖随机数种子）
    crit_probability(0.1, 0.5)
    judge = Judge(seed=7)
    assert all(judge.decide(attacker, target, skip_dodge=True)["critical"] is False
               for _ in range(200))
    crit_probability(2.0, 0.0)
    judge = Judge(seed=7)
    assert all(judge.decide(attacker, target, skip_dodge=True)["critical"] is True
               for _ in range(200))

    # 中间值按比例（二项分布 sd≈0.028，[0.28, 0.52] 约 ±4sd）
    crit_probability(0.6, 0.2)
    judge = Judge(seed=7)
    hits = sum(1 for _ in range(300) if judge.decide(attacker, target, skip_dodge=True)["critical"])
    assert 0.28 <= hits / 300.0 <= 0.52


PSYCHIC_DESC = ("每集齐5点通灵之魂，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，"
                "获得30%生命值上限的灵盾值（若自身死亡，则改为恢复20%生命值），然后立刻出手1次；\n"
                "通灵之魂收集方式：\n1.进入战斗时，获得0点通灵之魂")


def test_psychic_triggers_only_at_full_round_end():
    """411/411 条真实触发都落在「己阵完整回合末」：中段攒满魂不触发，回合末才触发。"""
    spec, unmodeled = parse_psychic(PSYCHIC_DESC)
    assert spec is not None and unmodeled == []
    owner = make_unit(0, 1, 0, hp=100000,
                      psychic={"skill_id": 806521, "spec": spec, "form": None})
    ally = make_unit(0, 2, 1, hp=100000)
    foe = make_unit(1, 3, 0, hp=100000)
    engine = _engine([owner, ally, foe])
    engine.change_resource(0, "通灵之魂", 10, "测试")
    assert not [e for e in engine.log if e.get("type") == "通灵"]
    engine.end_turn(0)
    assert [e for e in engine.log if e.get("type") == "通灵"]


def test_crit_rate_threshold_bonus_at_10th_and_20th_complete_turn():
    owner = make_unit(0, 1, 0, hp=100000)
    owner["panel"]["暴击率"] = 1.5
    foe = make_unit(1, 2, 0, hp=100000)
    engine = _engine([owner, foe])
    assert "0:1" in engine.crit_threshold_units
    for _ in range(9):
        engine.end_turn(0)
    assert engine.units["0:1"].mod("暴击率") == pytest.approx(0.0)
    engine.end_turn(0)
    assert engine.units["0:1"].mod("暴击率") == pytest.approx(0.2)
    for _ in range(9):
        engine.end_turn(0)
    assert engine.units["0:1"].mod("暴击率") == pytest.approx(0.2)
    engine.end_turn(0)
    assert engine.units["0:1"].mod("暴击率") == pytest.approx(0.4)
