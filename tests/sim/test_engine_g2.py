import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.handlers import HandlerAPI
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def battle():
    engine = Engine(make_input([make_unit(0, 1, 0, hp=10000),
                                make_unit(1, 2, 0, hp=10000)]), {}, handlers={})
    engine.halt_on_end = False
    engine.begin_round(1)
    return engine


def test_turn_actors_include_extras_and_clear_after_hooks_and_ticks():
    engine = battle()
    api = HandlerAPI(engine, "0:1")
    seen = []
    api.on("完整回合结束", lambda api, ctx: seen.append(
        (api.turn_actors(0), api.has_status("0:1", "测试状态"))))
    engine.handler_bindings.append(api)
    engine.add_status("0:1", Status("测试状态", "测试",
                                    duration={"unit": "完整回合", "left": 1}), "测试")
    owner = engine.units["0:1"]
    for extra in (None, "连击", "连携"):
        engine.execute(owner, "normal", owner.spec["skills"]["normal"], extra=extra)
    engine.turn_actors[1].append("1:2")
    copied = api.turn_actors(0)
    copied.clear()
    engine.end_turn(0)
    assert seen == [(["0:1"] * 3, True)]
    assert api.turn_actors(0) == [] and api.turn_actors(1) == ["1:2"]
    assert not api.has_status("0:1", "测试状态")


def test_turn_number_counts_regular_and_immediate_turns():
    engine = battle()
    api = HandlerAPI(engine, "0:1")
    assert api.turn_number(0) == 0
    assert engine.queue.take_turn() == (0, "0:1")
    engine.grant_extra_turn(0, "0:1", "完整回合后", "测试")
    assert engine.queue.take_turn() == (0, "0:1")
    assert api.turn_number(0) == 2 and api.turn_number(1) == 0


@pytest.mark.parametrize("kind", ["normal", "ultimate"])
def test_set_skill_changes_following_damage_and_defaults(kind):
    engine = battle()
    api = HandlerAPI(engine, "0:1")
    api.set_skill("0:1", kind, {"id": 999, "multiplier": 1.5}, "测试")
    owner = engine.units["0:1"]
    skill = owner.spec["skills"][kind]
    assert skill == {"id": 999, "multiplier": 1.5, "count": 1, "clauses": []}
    assert engine.execute(owner, kind, skill) == [750]
    event = next(event for event in engine.log if event["type"] == "换技能")
    assert (event["unit"], event["kind"], event["skill_id"], event["source"]) == (
        "0:1", kind, 999, "测试")


@pytest.mark.parametrize("hp, expected", [(-10, 1), (2000.9, 2000), (20000, 10000)])
def test_revive_clamps_hp_without_requeue_or_resetting_first_death(hp, expected):
    engine = battle()
    api = HandlerAPI(engine, "0:1")
    engine.destroy("1:2", "0:1", 100000, "测试")
    api.revive("0:1", hp, "测试")
    owner = engine.units["0:1"]
    assert owner.alive and owner.hp == expected and owner.died_once
    assert "0:1" not in engine.queue.queues[0] and not engine.queue.immediate
    count = len(engine.log)
    api.revive("0:1", 500, "测试")
    assert owner.hp == expected and len(engine.log) == count
    assert engine.log[-1]["type"] == "复生"


def test_when_dead_callbacks_and_target_owner_exception():
    engine = battle()
    api = HandlerAPI(engine, "0:1")
    seen = []
    api.on("完整回合结束", lambda api, ctx: seen.append("普通"))
    api.on("完整回合结束", lambda api, ctx: seen.append("死后"), when_dead=True)
    api.on("首次死亡", lambda api, ctx: seen.append("自身死亡"))
    engine.handler_bindings.append(api)
    engine.destroy("1:2", "0:1", 100000, "测试")
    engine.end_turn(1)
    assert seen == ["自身死亡", "死后"]


def test_souls_ignore_display_cap_but_other_resources_keep_caps():
    engine = battle()
    engine.resources[0] = {"通灵之魂": {"value": 13, "max": 14},
                           "其他": {"value": 13, "max": 14}}
    for name in ("通灵之魂", "其他"):
        engine.change_resource(0, name, 8, "测试")
    assert engine.resources[0]["通灵之魂"]["value"] == 21
    assert engine.resources[0]["其他"]["value"] == 14


def test_psychic_rule_status_records_verified_and_uncertain_rules():
    """RULE_STATUS["通灵"] 必须同时写明「已证实的部分」与「仍未定的部分」。

    Wave 2（2026-12-02）把 95 场 411 次触发的时点统计并进条目，断言因此改成按要点匹配；
    「双方同时满足的先后」仍未定，必须继续留在条目里，不能被写丢。
    """
    from aoqi_sim.rules import RULE_STATUS
    text = RULE_STATUS["通灵"]
    assert text.startswith("已验证（14 场")
    for key in ("完整回合末触发", "消耗全部", "额外完整回合", "形态整场持续", "411/411"):
        assert key in text, key
    assert "双方同时满足的先后待验证" in text
