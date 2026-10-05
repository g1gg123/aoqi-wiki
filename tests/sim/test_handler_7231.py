import math

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def battle(speed=400, break_rate=0):
    units = [make_unit(0, 1, 0, race_id=7231, handlers=["handler:7231"],
                       hp=100000, pa=601, ma=901, speed=speed, normal=2, ultimate=2),
             make_unit(0, 2, 3, hp=100000, speed=200),
             make_unit(1, 3, 0, hp=100000, speed=300),
             make_unit(1, 4, 3, hp=200000, speed=300),
             make_unit(1, 5, 1, hp=50000, speed=100)]
    units[0]["panel"]["破击率"] = break_rate
    engine = Engine(make_input(units), {})
    engine.halt_on_end = False
    engine.begin()
    return engine


@pytest.mark.parametrize("speed,extra", [(401, 2), (400, 0), (399, 0)])
def test_round_marks_speed_and_three_round_limit(speed, extra):
    engine = battle(speed)
    for number in range(1, 5):
        engine.begin_round(number)
        assert engine.statuses.get("1:4", "惊霆雷涌").charges == min(number, 3) * 2
        first = engine.statuses.get("1:3", "惊霆雷涌")
        assert (first.charges if first else 0) == min(number, 3) * extra
        assert not engine.statuses.has("1:5", "惊霆雷涌")
        engine.end_round()


def test_round_selection_uses_living_max_hp_and_slot_tie_break():
    engine = battle(speed=100)
    engine.units["1:4"].alive = False
    engine.units["1:4"].hp = 0
    engine.units["1:5"].max_hp = 100000
    engine.begin_round(1)
    assert engine.statuses.get("1:3", "惊霆雷涌").charges == 2
    assert not engine.statuses.has("1:4", "惊霆雷涌")
    assert not engine.statuses.has("1:5", "惊霆雷涌")


def test_marks_consume_before_action_and_after_attack_only():
    engine = battle()
    engine.begin_round(1)
    enemy, owner = engine.units["1:4"], engine.units["0:1"]
    engine.fire("出手前", actor=owner)
    assert engine.statuses.get(enemy.uid, "惊霆雷涌").charges == 2
    before = enemy.hp
    engine.fire("出手前", actor=enemy)
    assert before - enemy.hp == math.floor(901 * 1.2)
    assert engine.statuses.get(enemy.uid, "惊霆雷涌").charges == 1
    engine.strike(owner.uid, enemy.uid, 0, "测试", applied_value=0)
    assert before - enemy.hp == math.floor(901 * 1.2) * 2
    assert not engine.statuses.has(enemy.uid, "惊霆雷涌")
    engine.fire("出手前", actor=enemy)
    assert before - enemy.hp == math.floor(901 * 1.2) * 2


@pytest.mark.parametrize("kind,damage", [("normal", 0), ("ultimate", 901)])
def test_ultimate_destruction_uses_remaining_charges(kind, damage):
    engine = battle()
    engine.begin_round(1)
    owner, enemy = engine.units["0:1"], engine.units["1:4"]
    before = enemy.hp
    engine.execute(owner, kind, owner.spec["skills"][kind], targets=[enemy.uid], applied=[0])
    assert before - enemy.hp == math.floor(901 * 1.2) + damage
    assert engine.statuses.get(enemy.uid, "惊霆雷涌").charges == 1
    engine.fire("出手后", actor=engine.units["0:2"], target=enemy)
    assert before - enemy.hp == math.floor(901 * 1.2) + damage


def test_destroy_rate_marks_add_break_damage_for_each_multiplier():
    engine = battle(break_rate=1.62)
    engine.begin_round(1)
    owner, enemy = engine.units["0:1"], engine.units["1:4"]
    enemy.max_hp = enemy.hp = 1000000
    before = enemy.hp
    engine.execute(owner, "ultimate", owner.spec["skills"]["ultimate"],
                   targets=[enemy.uid], applied=[0])
    damages = [event["value"] for event in engine.log
               if event.get("damage_type") == "毁灭" and event.get("actor") == owner.uid]
    # 120% 与 100% 破击加伤分别是 120/100 × ceil(float32(1.62) × 1100)。
    assert damages == [215041, 179201]
    assert before - enemy.hp == sum(damages)


def test_empty_targets_foreign_marks_and_unsupported_once():
    engine = battle()
    owner, enemy = engine.units["0:1"], engine.units["1:3"]
    engine.add_status(enemy.uid, Status("惊霆雷涌", "其他来源", charges=2,
                                      params={"owner_uid": "其他来源"}), "测试")
    engine.fire("出手前", actor=enemy)
    assert engine.statuses.get(enemy.uid, "惊霆雷涌").charges == 2
    engine.execute(owner, "ultimate", owner.spec["skills"]["ultimate"], targets=[])
    messages = [item["message"] for item in engine.unsupported_list]
    assert len(messages) == len(set(messages))
    assert any("合计3次" in message for message in messages)


def test_mark_lethal_before_action_cancels_attack():
    engine = battle()
    engine.begin_round(1)
    enemy, owner = engine.units["1:4"], engine.units["0:1"]
    enemy.hp = 100
    before = owner.hp
    assert engine.execute(enemy, "normal", enemy.spec["skills"]["normal"]) == []
    assert not enemy.alive and owner.hp == before
    engine.fire("受击后", actor=owner, target=enemy)
    assert engine.statuses.get(enemy.uid, "惊霆雷涌").charges == 1


def test_no_marks_no_destroy_and_empty_enemy_round():
    engine = battle()
    owner, enemy = engine.units["0:1"], engine.units["1:3"]
    before = enemy.hp
    engine.execute(owner, "ultimate", owner.spec["skills"]["ultimate"], applied=[0])
    assert enemy.hp == before
    for unit in engine.units.values():
        if unit.team == 1:
            unit.alive, unit.hp = False, 0
    engine.begin_round(1)
    assert not any(item["type"] == "状态" for item in engine.log)


def test_damage_reads_current_double_attack_and_other_targets_do_not_consume():
    engine = battle()
    engine.begin_round(1)
    owner, enemy = engine.units["0:1"], engine.units["1:4"]
    engine.fire("受击后", actor=enemy, target=owner)
    assert engine.statuses.get(enemy.uid, "惊霆雷涌").charges == 2
    owner.flat["超物攻"] = 1000
    before = enemy.hp
    engine.fire("出手前", actor=enemy)
    assert before - enemy.hp == math.floor(1601 * 1.2)


def test_missing_attack_panel_is_unsupported_not_zero():
    from aoqi_sim.engine import Engine
    from tests.sim.simbuild import make_input, make_unit
    me = make_unit(0, 1, 0, race_id=7231, handlers=["handler:7231"], panel=None,
                   initial={"max_hp": 1000, "hp": 1000, "vigour": 50})
    eng = Engine(make_input([me, make_unit(1, 2, 0, hp=10 ** 6)]), {})
    eng.begin()
    owner, enemy = eng.units["0:1"], eng.units["1:2"]
    eng.add_status(enemy.uid, Status("惊霆雷涌", "测试", charges=1,
                                    params={"owner_uid": owner.uid}), "测试")
    eng.fire("出手前", actor=enemy)
    assert eng.units["1:2"].hp == 10 ** 6
    assert eng.unsupported_list[-1]["message"] == "毁灭伤害缺少攻击者双攻面板，无法计算"
