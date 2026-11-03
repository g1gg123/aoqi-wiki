# -*- coding: utf-8 -*-
"""受击回气（非灵初单位被命中后 +50）的合成测试。

规则来源与取证见 `docs/research/2026-11-04-受击气势-证据与实现.md`：
官方词条「[灵初被动]」第 2、3 行 + 95 场真实战报（含真非灵初的 6248/4163 与白板 166645）。
引擎实现 `Engine._on_hit_vigour`，规则项 `scene.rules.hit_gain`（默认 50）。
"""
from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def make_engine(units=None, **scene):
    units = units or [make_unit(0, 1, 0), make_unit(1, 2, 0)]
    engine = Engine(make_input(units, **scene), {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def vigour_events(engine, uid):
    return [(e["source"], e["before"], e["after"]) for e in engine.log
            if e["type"] == "气势" and e["unit"] == uid]


def strike(engine, judgment=None):
    """打完这一段（不进退避、不免疫）：1.0 倍，1:2 面板防御 100、攻击方超物攻 600 → 500 伤害。"""
    return engine.strike("0:1", "1:2", 1.0, "测试", judgment=judgment)


def test_non_lingchu_target_gains_fifty_on_hit():
    """命中 +50：开战 50 → 100，日志记一条 source=受击 的气势事件。"""
    engine = make_engine()
    assert engine.units["1:2"].vigour == 50
    strike(engine)
    assert engine.units["1:2"].vigour == 100
    assert vigour_events(engine, "1:2") == [("受击", 50, 100)]


def test_lingchu_attacker_still_feeds_target_below_cap():
    """攻方带[灵初被动]、目标未满：照常 +50（第 3 行只限制「满气势的目标」）。"""
    engine = make_engine()
    engine.add_status("0:1", Status("灵初被动", "测试"), "测试")
    strike(engine)
    assert engine.units["1:2"].vigour == 100


def test_lingchu_passive_holder_skips_hit_gain():
    """目标带[灵初被动]：被攻击不增加自身气势（第 2 行）。"""
    engine = make_engine()
    engine.add_status("1:2", Status("灵初被动", "测试"), "测试")
    strike(engine)
    assert engine.units["1:2"].vigour == 50
    assert vigour_events(engine, "1:2") == []


def test_dodge_does_not_gain():
    """闪避不加：闪避分支在受击回气之前就返回了。"""
    engine = make_engine()
    hp = engine.units["1:2"].hp
    strike(engine, judgment={"dodge": True, "critical": False, "block": False})
    assert engine.units["1:2"].hp == hp
    assert engine.units["1:2"].vigour == 50
    assert vigour_events(engine, "1:2") == []


def test_immune_does_not_gain():
    """免疫不加：免疫命中不给受击方加气势（95 场里唯一一条非灵初免疫受击也没有 att_vgs）。"""
    engine = make_engine()
    engine.add_status("1:2", Status("免疫", "测试", tags=("正面",),
                                    duration={"unit": "受击", "left": 1}), "测试")
    strike(engine)
    assert engine.units["1:2"].vigour == 50
    assert vigour_events(engine, "1:2") == []


def test_multi_segment_grants_once_per_action():
    """多段只加一次（待验证口径）：一次出手两段打同一个目标，只 +50。

    95 场里非灵初目标的多段命中样本为 0，这里沿用仓库已定案的「受击按出手计」
    （RULE_STATUS「状态持续计数」l3nr-a1/c2），若要改成按段累加会先让本用例变红。
    """
    engine = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10000)])
    attacker = engine.units["0:1"]
    skill = attacker.spec["skills"]["normal"]
    engine.execute(attacker, "normal", skill, targets=["1:2", "1:2"])
    assert engine.units["1:2"].vigour == 100
    assert vigour_events(engine, "1:2") == [("受击", 50, 100)]
    assert len([e for e in engine.log if e["type"] == "伤害" and e["target"] == "1:2"]) == 2


def test_full_vigour_blocks_gain_for_lingchu_attacker_only():
    """满气势：灵初攻方不给目标加（第 3 行）；非灵初攻方仍然 +50，并且不设 100 硬顶。

    `start_vigour=50` + 开战基础 50 = 100，受击前就已经是满气势。
    """
    lingchu_attack = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10000, start_vigour=50)])
    lingchu_attack.add_status("0:1", Status("灵初被动", "测试"), "测试")
    assert lingchu_attack.units["1:2"].vigour == 100
    strike(lingchu_attack)
    assert lingchu_attack.units["1:2"].vigour == 100
    assert vigour_events(lingchu_attack, "1:2") == []

    engine = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10000, start_vigour=50)])
    strike(engine)
    assert engine.units["1:2"].vigour == 150         # 100 → 150：战报 191 条 100→150/150→200 同口径
    engine.prepare_action(engine.units["0:1"])       # 下一次出手
    strike(engine)
    assert engine.units["1:2"].vigour == 200
    assert vigour_events(engine, "1:2") == [("受击", 100, 150), ("受击", 150, 200)]


def test_lethal_hit_does_not_gain():
    """目标死亡边界：这一击打死它就不加（95 场 29 条被击杀的受击记录都没有 att_vgs）。"""
    engine = make_engine([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=300)])
    strike(engine)
    assert engine.units["1:2"].alive is False
    assert vigour_events(engine, "1:2") == []


def test_hit_gain_rule_can_be_disabled():
    """规则项 hit_gain：设 0 等于关掉受击回气（旧口径对照用）。"""
    engine = make_engine(rules={"hit_gain": 0})
    strike(engine)
    assert engine.units["1:2"].vigour == 50
    assert vigour_events(engine, "1:2") == []
