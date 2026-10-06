"""新增状态与抵抗之力效果的合成战斗测试。"""
import pytest

from aoqi_sim.clauses import translate
from aoqi_sim.effects import apply_effect, validate_effect, PluginError
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_plugin
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def _engine(units, plugins=None):
    return Engine(make_input(units), plugins or {}, handlers={}, scene_handlers={})


def test_vigour_reduction_can_be_resisted_per_target():
    effect = {"effect": "改气势", "value": -100,
              "cost": {"kind": "抵抗之力", "value": 165}}
    validate_effect(effect, "测试")
    for resistance, expected_vigour, expected_power in ((200, 130, 35), (100, 30, 100)):
        target = make_unit(1, 2, 0)
        target["panel"]["抵抗之力"] = resistance
        engine = _engine([make_unit(0, 1, 0), target])
        engine.begin()
        engine.units["1:2"].vigour = 130

        apply_effect(engine, effect, ["1:2"], {"owner": engine.units["0:1"]}, "测试降低气势")

        assert engine.units["1:2"].vigour == expected_vigour
        assert engine.powers[("1:2", "抵抗之力")] == expected_power


def test_vigour_reduction_cost_only_accepts_resistance_power():
    with pytest.raises(PluginError):
        validate_effect({"effect": "改气势", "value": -100,
                         "cost": {"kind": "强化之力", "value": 165}}, "测试")


def test_reserve_vigour_is_used_before_action_and_consumed():
    actor = make_unit(0, 1, 0)
    enemy = make_unit(1, 2, 0, hp=10 ** 8)
    engine = _engine([actor, enemy])
    engine.begin()
    unit = engine.units["0:1"]
    unit.vigour = 50
    engine.add_status(unit.uid, Status("回气储备", "测试", charges=1, tags=("灵初", "正面")), "测试")

    engine._act(unit)

    action = next(event for event in engine.log if event.get("type") == "出手")
    refill = next(event for event in engine.log if event.get("type") == "气势" and event.get("source") == "回气储备")
    assert action["kind"] == "ultimate"
    assert (refill["before"], refill["after"]) == (50, 100)
    assert not engine.statuses.has(unit.uid, "回气储备")
    assert any(event.get("type") == "状态结束" and event.get("name") == "回气储备"
               for event in engine.log)


def test_reserve_vigour_is_not_consumed_at_or_above_one_hundred():
    actor = make_unit(0, 1, 0)
    engine = _engine([actor, make_unit(1, 2, 0, hp=10 ** 8)])
    engine.begin()
    unit = engine.units["0:1"]
    unit.vigour = 130
    engine.add_status(unit.uid, Status("回气储备", "测试", charges=1), "测试")

    assert engine.choose_kind(unit) == "ultimate"
    assert engine.statuses.has(unit.uid, "回气储备")
    assert not any(event.get("type") == "气势" and event.get("source") == "回气储备"
                   for event in engine.log)


def test_superseal_forces_normal_attack_and_records_effect():
    actor = make_unit(0, 1, 0)
    engine = _engine([actor, make_unit(1, 2, 0, hp=10 ** 8)])
    engine.begin()
    unit = engine.units["0:1"]
    unit.vigour = 130
    engine.add_status(unit.uid, Status("超杀封印", "测试", tags=("灵初", "负面")), "测试")

    engine._act(unit)

    action = next(event for event in engine.log if event.get("type") == "出手")
    assert action["kind"] == "normal"
    assert any(event.get("type") == "效果" and event.get("effect") == "超杀封印"
               and event.get("unit") == unit.uid and event.get("note") == "只能释放普攻"
               for event in engine.log)


def test_concentration_replaces_only_same_team_concentration():
    engine = _engine([make_unit(0, 1, 0), make_unit(0, 3, 1), make_unit(1, 2, 0)])
    engine.add_status("0:1", Status("集中·全体", "A", tags=("正面",)), "A")
    engine.add_status("1:2", Status("集中·全体", "敌方", tags=("正面",)), "敌方")

    engine.add_status("0:3", Status("集中·全体", "B", tags=("正面",)), "B")

    assert not engine.statuses.has("0:1", "集中·全体")
    assert engine.statuses.has("0:3", "集中·全体")
    assert engine.statuses.has("1:2", "集中·全体")
    assert any(event.get("type") == "状态结束" and event.get("unit") == "0:1"
               and event.get("name") == "集中·全体" for event in engine.log)


def test_ignore_block_translates_loads_and_prevents_block_cost():
    plugin = translate("进入战斗时，获得[无视格挡]", "legend", "子句:ignore-block")
    assert plugin is not None
    load_plugin(plugin)
    actor = make_unit(0, 1, 0, plugins=[{"id": plugin["id"], "plugin": plugin}])
    target = make_unit(1, 2, 0, hp=10 ** 8)
    target["panel"]["格挡率"] = 1.0
    engine = _engine([actor, target])
    engine.begin()
    engine.add_counter("1:2", "格挡之力", 1000, "测试")
    before = engine.counter("1:2", "格挡之力")

    engine.execute(engine.units["0:1"], "normal", engine.units["0:1"].spec["skills"]["normal"],
                   targets=["1:2"])

    damage = next(event for event in reversed(engine.log) if event.get("type") == "伤害")
    assert engine.statuses.has("0:1", "无视格挡")
    assert damage["block"] is False
    assert engine.counter("1:2", "格挡之力") == before


def test_opponent_full_turn_duration_ticks_on_the_other_side():
    from aoqi_sim.engine import Engine
    from aoqi_sim.status import Status
    from tests.sim.simbuild import make_input, make_unit

    me, foe = make_unit(0, 1, 0), make_unit(1, 2, 0)
    eng = Engine(make_input([me, foe]), {})
    eng.add_status("0:1", Status("集中·全体", "测试", tags=("正面",),
                                 duration={"unit": "对方完整回合", "left": 2}), "测试")
    eng.end_turn(0)                               # 自己阵营的完整回合不递减
    assert eng.statuses.get("0:1", "集中·全体").duration["left"] == 2
    eng.end_turn(1)
    assert eng.statuses.get("0:1", "集中·全体").duration["left"] == 1
    eng.end_turn(1)
    assert not eng.statuses.has("0:1", "集中·全体")
