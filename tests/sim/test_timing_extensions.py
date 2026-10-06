"""新增攻击前时机与插件触发条件的合成战斗测试。"""

from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def inline_plugin(plugin_id, trigger):
    return {"id": plugin_id, "plugin": {
        "id": plugin_id, "name": "合成测试", "status": "待验证", "triggers": [trigger]}}


def test_attack_before_clears_block_power_before_prediction():
    attacker_plugin = inline_plugin("test.attack-before.clear-block", {
        "when": "攻击前", "if": {"actor.is_owner": True}, "target": "目标",
        "do": [{"effect": "改计数", "name": "格挡之力", "value": -200}],
    })
    attacker = make_unit(0, 1, 0, plugins=[attacker_plugin])
    target = make_unit(1, 2, 0, hp=100000)
    engine = Engine(make_input([attacker, target]), {}, handlers={}, scene_handlers={})
    engine.begin()
    engine.add_counter("1:2", "格挡之力", 200, "测试")

    engine.strike("0:1", "1:2", 2.0, "测试")

    hit = [item for item in engine.log if item["type"] == "伤害"][-1]
    assert hit["block"] is False
    assert engine.counter("1:2", "格挡之力") == 0


def test_attack_before_fires_for_each_target_and_unknown_multiplier_segment():
    attacker_plugin = inline_plugin("test.attack-before.count", {
        "when": "攻击前", "if": {"actor.is_owner": True}, "target": "自身",
        "do": [{"effect": "改计数", "name": "攻击前次数", "value": 1}],
    })
    attacker = make_unit(0, 1, 0, plugins=[attacker_plugin])
    targets = [make_unit(1, 2, 0), make_unit(1, 3, 1)]
    engine = Engine(make_input([attacker] + targets), {}, handlers={}, scene_handlers={})
    engine.begin()

    engine.execute(engine.units["0:1"], "normal", attacker["skills"]["normal"],
                   targets=["1:2", "1:3"])
    assert engine.counter("0:1", "攻击前次数") == 2

    engine.strike("0:1", "1:2", None, "重放未知倍率", applied_value=1)
    assert engine.counter("0:1", "攻击前次数") == 3


def test_team_turn_mod_counts_only_the_bound_side_and_fires_on_thirds():
    periodic = inline_plugin("test.team-turns.mod", {
        "when": "完整回合结束后",
        "if": {"event.side": "己阵", "event.team_turns_mod": 3},
        "target": "自身", "do": [{"effect": "改计数", "name": "周期触发", "value": 1}],
    })
    owner = make_unit(0, 1, 0, plugins=[periodic])
    enemy = make_unit(1, 2, 0)
    engine = Engine(make_input([owner, enemy]), {}, handlers={}, scene_handlers={})

    for side in (0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1):
        engine.end_turn(side)

    assert engine.team_turns == {0: 6, 1: 6}
    assert engine.counter("0:1", "周期触发") == 2


def test_psychic_eq_one_condition_only_fires_on_first_event():
    first_psychic = inline_plugin("test.psychic.first", {
        "when": "通灵", "if": {"actor.is_owner": True, "owner.psychic_nth": {"eq": 1}},
        "target": "自身", "do": [{"effect": "改计数", "name": "首次通灵触发", "value": 1}],
    })
    owner = make_unit(0, 1, 0, plugins=[first_psychic])
    enemy = make_unit(1, 2, 0)
    engine = Engine(make_input([owner, enemy]), {}, handlers={}, scene_handlers={})

    engine.trigger_psychic(0, "0:1", "测试", consumed=1)
    engine.trigger_psychic(0, "0:1", "测试", consumed=1)

    assert engine.unit_counters[("0:1", "通灵次数")] == 2
    assert engine.counter("0:1", "首次通灵触发") == 1
