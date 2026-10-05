from aoqi_sim.assemble import UNMODELED_ENTRIES, assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


LEGEND = ("进入战斗时，若自身有[龙尊权能]状态，则获得[受伤降低·30%]，"
          "获得自身100%基础生命值上限的灵盾值，吞噬自身书灵获得3点[吞噬灵力]，"
          "并获得[噬神灵界]")


def _engine(attack, target_hp=4000000, shield=0):
    units = [make_unit(0, 1, 0, pa=attack + 100),
             make_unit(1, 2, 0, hp=target_hp)]
    engine = Engine(make_input(units), {}, handlers={}, scene_handlers={})
    engine.begin()
    engine.begin_round(1)
    engine.add_status("1:2", Status("噬神灵界", "测试"), "测试")
    if shield:
        engine.add_shield("1:2", shield, "测试")
    return engine


def _effects(engine, name):
    return [event for event in engine.log
            if event["type"] == "效果" and event.get("effect") == name]


def test_shenshen_spirit_domain_absorbs_submillion_hit_before_normal_shield():
    engine = _engine(500000, shield=200000)

    predicted = engine.strike("0:1", "1:2", 1.0, "测试",
                              judgment={"critical": False, "block": False})

    target = engine.units["1:2"]
    damage = [event for event in engine.log if event["type"] == "伤害"][-1]
    effect = _effects(engine, "噬神护盾")[0]
    assert predicted == 0
    assert (target.hp, target.shield) == (4000000, 200000)
    assert damage["predicted"] == 0
    assert (damage["shield_damage"], damage["hp_damage"]) == (0, 0)
    assert (effect["unit"], effect["absorbed"], effect["source"]) == ("1:2", 500000, "噬神灵界")
    assert engine.counter("1:2", "吞噬灵力") == 1


def test_shenshen_spirit_domain_absorbs_one_million_then_normal_shield():
    engine = _engine(1500000, target_hp=4000000, shield=200000)

    predicted = engine.strike("0:1", "1:2", 1.0, "测试",
                              judgment={"critical": False, "block": False})

    target = engine.units["1:2"]
    damage = [event for event in engine.log if event["type"] == "伤害"][-1]
    assert predicted == 500000
    assert (target.hp, target.shield) == (3700000, 0)
    assert damage["predicted"] == 500000
    assert (damage["shield_damage"], damage["hp_damage"]) == (200000, 300000)
    assert _effects(engine, "噬神护盾")[0]["absorbed"] == 1000000
    assert engine.counter("1:2", "吞噬灵力") == 0


def test_shenshen_spirit_domain_triggers_five_times_per_round_and_resets():
    engine = _engine(500000, target_hp=10000000)
    results = [engine.strike("0:1", "1:2", 1.0, "测试",
                             judgment={"critical": False, "block": False})
               for _ in range(6)]

    assert results == [0, 0, 0, 0, 0, 500000]
    assert engine.counter("1:2", "噬神灵界本回合次数") == 5
    assert engine.counter("1:2", "吞噬灵力") == 5
    assert len(_effects(engine, "噬神护盾")) == 5

    engine.begin_round(2)
    next_hit = engine.strike("0:1", "1:2", 1.0, "测试",
                             judgment={"critical": False, "block": False})

    assert next_hit == 0
    assert engine.counter("1:2", "噬神灵界本回合次数") == 1
    assert engine.counter("1:2", "吞噬灵力") == 6


def test_destroy_damage_does_not_trigger_shenshen_spirit_domain():
    engine = _engine(500000, target_hp=2000000, shield=200000)

    engine.destroy("0:1", "1:2", 500000, "测试")

    target = engine.units["1:2"]
    damage = [event for event in engine.log if event["type"] == "伤害"][-1]
    assert (target.hp, target.shield) == (1700000, 0)
    assert damage["damage_type"] == "毁灭"
    assert not _effects(engine, "噬神护盾")
    assert engine.counter("1:2", "噬神灵界本回合次数") == 0
    assert engine.counter("1:2", "吞噬灵力") == 0


def test_replay_applied_damage_is_already_after_shenshen_absorption():
    engine = _engine(1500000, target_hp=4000000, shield=200000)

    predicted = engine.strike("0:1", "1:2", 1.0, "测试",
                              judgment={"critical": False, "block": False},
                              applied_value=500000)

    target = engine.units["1:2"]
    damage = [event for event in engine.log if event["type"] == "伤害"][-1]
    assert predicted == 500000
    assert (target.hp, target.shield) == (3700000, 0)
    assert (damage["value"], damage["shield_damage"], damage["hp_damage"]) == (500000, 200000, 300000)
    assert damage["predicted"] == 500000


def test_assemble_shenshen_spirit_domain_for_base_race_with_dragon_power():
    plugins = load_dir("plugins")
    owner = make_unit(0, 1, 0, hp=4000, race_id=9001, base_race_id=6764, tags=["龙尊"])
    assembled = assemble_unit(owner, LEGEND, set(plugins), ())

    assert assembled["clauses"] == []
    assert assembled["entries"] == []
    assert "精灵:6764:薄伽丘" in owner["plugins"]
    engine = Engine(make_input([owner, make_unit(1, 2, 0)]), plugins,
                    handlers={}, scene_handlers={})
    engine.begin()

    assert engine.statuses.has("0:1", "龙尊权能")
    assert engine.statuses.has("0:1", "噬神灵界")
    assert engine.statuses.stacks("0:1", "受伤降低") == 1
    assert engine.units["0:1"].shield == 4000
    assert engine.counter("0:1", "吞噬灵力") == 3
    assert UNMODELED_ENTRIES["吞噬灵力"] == "[尘渊新界]与封印移除未建模"


def test_assemble_shenshen_spirit_domain_requires_dragon_power():
    plugins = load_dir("plugins")
    owner = make_unit(0, 1, 0, hp=4000, race_id=6764, tags=[])
    assemble_unit(owner, LEGEND, set(plugins), ())
    engine = Engine(make_input([owner, make_unit(1, 2, 0)]), plugins,
                    handlers={}, scene_handlers={})
    engine.begin()

    assert not engine.statuses.has("0:1", "龙尊权能")
    assert not engine.statuses.has("0:1", "噬神灵界")
    assert engine.counter("0:1", "吞噬灵力") == 0
    assert engine.units["0:1"].shield == 0
    assert not engine.statuses.has("0:1", "受伤降低")
